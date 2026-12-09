"""
main.py
FastAPI web server for the Human-Prosthetic Digital Twin.

Endpoints
GET  /api/health      server and library versions
GET  /api/defaults    default limb, arm, attachment methods, liners, motion, limits
GET  /api/provenance  how much of the model rests on literature vs. placeholder constants
POST /api/preview     fast: geometry + rigid-body loads, no simulation
POST /api/simulate    full pipeline: prosthetic -> biomechanics -> biological -> compatibility
POST /api/compare     rank attachment methods for the same limb, arm and motion

The frontend folder (index.html, style.css, script.js), if present, is served at "/".

Run:   uvicorn main:app --reload        (from the project root, Python 3.12 venv)
Docs:  http://127.0.0.1:8000/docs

Design notes:
- Endpoints are plain `def`, so FastAPI runs them in a worker thread (the simulations are CPU bound).
- At most MAX_CONCURRENT_SIMULATIONS run at once; others get HTTP 429. Use a single worker process.
- Request sizes are capped (samples, segments, ...) to keep response times bounded.
- CORS is wide open for local development only: restrict `allow_origins` before any deployment.
- All numbers in the response come from the models; see `provenance` and the warnings in each result.
    Constants marked ASSUMED in the model files are placeholders, so use results for relative
    comparison until they are calibrated.
"""
import logging
import math
import threading
import time
import json
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import Literal, Optional

import numpy as np
import scipy
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

import config as cfg
import simulation.prosthetic as pr_mod
from simulation.anatomy import DEFAULT_TRANSRADIAL_INPUT, ResidualLimb
from simulation.biological import ImplantSpec, evaluate
from simulation.biomechanics import Hotspot
from simulation.compatibility import assess, parameter_evidence, rank_attachments
from simulation.prosthetic import (
    ArmComponent,
    ArmLoads,
    AttachmentMethod,
    MotionProfile,
    ProstheticArm,
    ProstheticSystem,
)
from simulation import constraints as cons_mod

logger = logging.getLogger("digital_twin")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

APP_VERSION = "0.1.0"
FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"
PRESET_FILES = [Path(__file__).resolve().parent / n for n in ("data.json", "data_example.json")]

MAX_SAMPLES = 20000                  # motion samples per /simulate request
MAX_SAMPLES_COMPARE = 6000           # stricter cap for /compare (runs several full pipelines)
MAX_CONCURRENT_SIMULATIONS = 2
MAX_RESPONSE_POINTS = 500            # downsampled time-series length sent to the frontend

_SIM_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_SIMULATIONS)


# ============================================================================
# Request models
# ============================================================================
class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LimbIn(_Strict):
    """Residual limb geometry (SI). Omitted fields use the transradial defaults from anatomy.py."""
    length_m: Optional[float] = Field(None, ge=0.03, le=0.5)
    bone_radius_m: Optional[float] = Field(None, ge=0.003, le=0.03)
    muscle_thickness_m: Optional[float] = Field(None, ge=0.002, le=0.06)
    fat_thickness_m: Optional[float] = Field(None, ge=0.0005, le=0.04)
    skin_thickness_m: Optional[float] = Field(None, ge=0.0005, le=0.006)
    bone_apparent_density_g_cm3: Optional[float] = Field(None, ge=0.01, le=1.73)


class ComponentIn(_Strict):
    name: str = Field(min_length=1, max_length=40)
    mass_kg: float = Field(gt=0.0, le=20.0)
    position_m: float = Field(ge=-0.5, le=1.0, description="from socket mid-length, positive distal")
    inertia_cm_kgm2: float = Field(0.0, ge=0.0, le=5.0)


class ArmIn(_Strict):
    components: list[ComponentIn] = Field(min_length=1, max_length=20)


class HotspotIn(_Strict):
    """Pressure multiplier at a bony prominence, in the SOCKET frame (see prosthetic.py docstring)."""
    theta_deg: float = Field(ge=-360.0, le=360.0)
    z_frac: float = Field(ge=-1.0, le=1.0, description="-1 = distal end, +1 = proximal end")
    factor: float = Field(ge=0.1, le=10.0)
    width_theta_deg: float = Field(30.0, gt=1.0, le=180.0)
    width_z_frac: float = Field(0.3, gt=0.02, le=2.0)


class SystemIn(_Strict):
    attachment: AttachmentMethod = AttachmentMethod.PIN_LOCK
    liner: str = "silicone"
    sock_plies: int = Field(0, ge=0, le=10)
    interference_mm: Optional[float] = Field(None, ge=0.0, le=15.0, description="overrides the attachment default")
    implant_radius_mm: Optional[float] = Field(None, gt=1.0, le=20.0, description="bone-anchored arms only")
    pivot_offset_m: Optional[float] = Field(None, ge=0.0, le=0.6, description="default: half the limb length")
    hotspots: Optional[list[HotspotIn]] = Field(None, max_length=10, description="null = defaults, [] = none")

    @field_validator("liner")
    @classmethod
    def _liner_exists(cls, v: str) -> str:
        if v not in pr_mod.LINERS:
            raise ValueError(f"unknown liner '{v}'. Valid: {sorted(pr_mod.LINERS)}")
        return v


class SegmentIn(_Strict):
    duration_s: float = Field(ge=0.5, le=86400.0)
    angle_deg: float = Field(ge=-90.0, le=180.0, description="limb axis from 'hanging down' (0) to horizontal (90)")
    payload_kg: float = Field(0.0, ge=0.0, le=20.0)


def _default_segments() -> list[SegmentIn]:
    return [SegmentIn(duration_s=60, angle_deg=10, payload_kg=0.0),
            SegmentIn(duration_s=60, angle_deg=90, payload_kg=0.5),
            SegmentIn(duration_s=60, angle_deg=45, payload_kg=0.0)]


class MotionIn(_Strict):
    segments: list[SegmentIn] = Field(default_factory=_default_segments, min_length=1, max_length=50)
    repeat: int = Field(2, ge=1, le=500)
    dt_s: float = Field(0.5, ge=0.05, le=5.0)
    ramp_s: float = Field(2.0, ge=0.1, le=60.0)

    @model_validator(mode="after")
    def _ramp_vs_dt(self):
        if self.ramp_s < self.dt_s:
            raise ValueError("ramp_s must be >= dt_s (needed to resolve accelerations)")
        return self


class EnvironmentIn(_Strict):
    ambient_c: float = Field(22.0, ge=-20.0, le=50.0)
    activity_multiplier: float = Field(1.0, ge=0.5, le=6.0, description="multiplier on muscle heat generation")
    couple_volume: bool = True
    include_bone: bool = True
    dt_thermal_s: float = Field(2.0, ge=1.0, le=30.0)
    bone_days: float = Field(365.0, ge=1.0, le=3650.0)


class SimulateRequest(_Strict):
    limb: LimbIn = Field(default_factory=LimbIn)
    arm: Optional[ArmIn] = None
    system: SystemIn = Field(default_factory=SystemIn)
    motion: MotionIn = Field(default_factory=MotionIn)
    environment: EnvironmentIn = Field(default_factory=EnvironmentIn)


class CompareRequest(_Strict):
    limb: LimbIn = Field(default_factory=LimbIn)
    arm: Optional[ArmIn] = None
    liner: str = "silicone"
    sock_plies: int = Field(0, ge=0, le=10)
    hotspots: Optional[list[HotspotIn]] = Field(None, max_length=10)
    methods: Optional[list[AttachmentMethod]] = Field(None, min_length=1, max_length=6)
    motion: MotionIn = Field(default_factory=MotionIn)
    environment: EnvironmentIn = Field(default_factory=lambda: EnvironmentIn(couple_volume=False))

    @field_validator("liner")
    @classmethod
    def _liner_exists(cls, v: str) -> str:
        if v not in pr_mod.LINERS:
            raise ValueError(f"unknown liner '{v}'. Valid: {sorted(pr_mod.LINERS)}")
        return v


# ============================================================================
# Builders: request models -> simulation objects
# ============================================================================
def _build_limb(limb_in: LimbIn, bone_anchored: bool) -> ResidualLimb:
    data = limb_in.model_dump(exclude_none=True)       # None must not override the defaults
    data["osseointegrated"] = bone_anchored
    return ResidualLimb.from_dict(data)


def _build_arm(arm_in: Optional[ArmIn]) -> ProstheticArm:
    if arm_in is None:
        return pr_mod.default_myoelectric_transradial_arm()
    return ProstheticArm([ArmComponent(c.name, c.mass_kg, c.position_m, c.inertia_cm_kgm2) for c in arm_in.components])


def _build_hotspots(hs_in: Optional[list[HotspotIn]]) -> tuple:
    if hs_in is None:
        return pr_mod.default_transradial_hotspots()
    return tuple(
        Hotspot(theta_rad=math.radians(h.theta_deg), z_frac=h.z_frac, factor=h.factor,
                width_theta_rad=math.radians(h.width_theta_deg), width_z_frac=h.width_z_frac)
        for h in hs_in
    )


def _build_motion(m: MotionIn, max_samples: int) -> MotionProfile:
    segments = [(s.duration_s, s.angle_deg, s.payload_kg) for s in m.segments] * m.repeat
    total = float(sum(s[0] for s in segments))
    n_samples = int(total / m.dt_s) + 1
    if n_samples > max_samples:
        raise ValueError(
            f"motion has {n_samples} samples (duration {total:.0f} s / dt {m.dt_s} s); the limit is {max_samples}. "
            "Increase dt_s or shorten the motion."
        )
    return MotionProfile.from_segments(segments, dt_s=m.dt_s, ramp_s=m.ramp_s)


def _build_system(req: SimulateRequest, limb: ResidualLimb) -> ProstheticSystem:
    s = req.system
    system = ProstheticSystem(
        arm=_build_arm(req.arm),
        attachment=s.attachment,
        liner=pr_mod.LINERS[s.liner],
        sock_plies=s.sock_plies,
        interference_m=None if s.interference_mm is None else s.interference_mm * 1e-3,
        hotspots=_build_hotspots(s.hotspots),
        implant=None if s.implant_radius_mm is None else ImplantSpec(radius_m=s.implant_radius_mm * 1e-3),
        pivot_offset_m=s.pivot_offset_m,
    )
    if s.attachment == AttachmentMethod.OSSEOINTEGRATED and system.implant.radius_m >= limb.bone_radius_m:
        raise ValueError("implant radius must be smaller than the bone radius")
    return system


def _prepare(req: SimulateRequest, max_samples: int):
    limb = _build_limb(req.limb, req.system.attachment == AttachmentMethod.OSSEOINTEGRATED)
    system = _build_system(req, limb)
    motion = _build_motion(req.motion, max_samples)
    return limb, system, motion


class BudgetIn(_Strict):
    dynamic_factor: float = Field(1.0, ge=1.0, le=5.0, description="multiplier on the static loads")
    mass_cap_kg: float = Field(10.0, ge=1.0, le=30.0)
    pressure_limit_kpa: Optional[float] = Field(None, ge=10.0, le=200.0, description="null = 100 kPa literature guideline")


class ExportRequest(SimulateRequest):
    anthropometry: dict[str, Optional[float]] = Field(
        default_factory=dict, description="intact-side dimensions (m) and joint limits (deg); unknown keys are rejected")
    budget: BudgetIn = Field(default_factory=BudgetIn)
    include_simulation: bool = True
    format: Literal["json", "csv", "md", "zip"] = "json"


def _build_phase2_report(req: ExportRequest) -> dict:
    limb, system, motion = _prepare(req, MAX_SAMPLES)
    env, b = req.environment, req.budget
    options = cons_mod.BudgetOptions(
        dynamic_factor=b.dynamic_factor,
        mass_cap_kg=b.mass_cap_kg,
        pressure_limit_pa=cfg.PRESSURE_SAFE_GUIDELINE.value if b.pressure_limit_kpa is None else b.pressure_limit_kpa * 1e3,
    )
    res = compat = None
    if req.include_simulation:
        socket = system.socket_fit(limb)
        load = system.load_profile(limb, motion)
        bone = None
        if env.include_bone:
            dt_days = 1.0 if env.bone_days <= 1000.0 else env.bone_days / 1000.0
            bone = system.bone_scenario(motion, limb, days=env.bone_days, dt_days=dt_days)
        activity = None
        if abs(env.activity_multiplier - 1.0) > 1e-9:
            activity = np.full_like(motion.time_s, env.activity_multiplier)
        res = evaluate(limb, socket, load, ambient_c=env.ambient_c, activity=activity,
                    dt_thermal_s=env.dt_thermal_s, couple_volume=env.couple_volume, bone=bone)
        compat = assess(res, system)
    return cons_mod.build_report(
        limb, system, motion, anthropometry=req.anthropometry, ambient_c=env.ambient_c,
        activity=env.activity_multiplier, options=options, bio_result=res, compat=compat,
        software_version=APP_VERSION)


# ============================================================================
# Response helpers
# ============================================================================
def _clean(obj):
    """Make any result JSON-safe: numpy -> python, enum -> value, NaN/inf -> null."""
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return _clean(obj.tolist())
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        v = float(obj)
        return v if math.isfinite(v) else None
    return obj


def _loads_payload(loads: ArmLoads, motion: MotionProfile, max_points: int = MAX_RESPONSE_POINTS) -> dict:
    n = loads.time_s.size
    idx = np.unique(np.linspace(0, n - 1, min(n, max_points)).astype(int))
    return {
        "time_s": loads.time_s[idx],
        "angle_deg": np.degrees(loads.angle_rad[idx]),
        "payload_kg": motion.payload_kg[idx],
        "axial_pull_n": loads.axial_pull_n[idx],
        "moment_nm": loads.moment_nm[idx],
        "summary": loads.summary(),
    }


@contextmanager
def _simulation_slot():
    if not _SIM_SLOTS.acquire(timeout=0.5):
        raise HTTPException(status_code=429, detail="Server is busy with other simulations. Try again shortly.")
    try:
        yield
    finally:
        _SIM_SLOTS.release()


# ============================================================================
# App
# ============================================================================
app = FastAPI(
    title="Human-Prosthetic Digital Twin",
    version=APP_VERSION,
    description="Simulation of the biological response of the body to an attached prosthetic arm. "
                "Constants marked ASSUMED in the model files are placeholders: use results for relative comparison.",
)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
                allow_credentials=False, expose_headers=["Content-Disposition"])


@app.exception_handler(ValueError)
async def _value_error_handler(request: Request, exc: ValueError):
    """Domain validation errors from the simulation code become HTTP 422."""
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def _unhandled_error_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal simulation error. See server log."})


# ----------------------------------------------------------------------------
# Info endpoints
# ----------------------------------------------------------------------------
@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": APP_VERSION, "numpy": np.__version__, "scipy": scipy.__version__}


@app.get("/api/defaults")
def defaults() -> dict:
    limb = ResidualLimb.from_dict({})
    arm = pr_mod.default_myoelectric_transradial_arm()
    attachments = []
    for method in AttachmentMethod:
        spec = pr_mod.ATTACHMENTS[method]
        attachments.append({
            "value": method.value,
            "description": spec.description,
            "interference_mm": spec.interference_m.value * 1e3,
            "mechanical_share": spec.mechanical_share.value,
            "vacuum_kpa": spec.vacuum_pa.value / 1e3,
            "socket_load_share": spec.socket_load_share.value,
            "rh_max": spec.rh_max.value,
            "rh_tau_min": spec.rh_tau_s.value / 60.0,
            "status": spec.interference_m.status.value,     # all attachment numbers are placeholders
        })
    liners = [{"name": n, "thickness_mm": l.thickness_m.value * 1e3, "modulus_mpa": l.modulus_pa.value / 1e6}
            for n, l in pr_mod.LINERS.items()]
    hotspots = [{"theta_deg": math.degrees(h.theta_rad), "z_frac": h.z_frac, "factor": h.factor,
                "width_theta_deg": math.degrees(h.width_theta_rad), "width_z_frac": h.width_z_frac}
                for h in pr_mod.default_transradial_hotspots()]
    return _clean({
        "limb": dict(DEFAULT_TRANSRADIAL_INPUT),
        "limb_summary": limb.summary(),
        "arm_components": [{"name": c.name, "mass_kg": c.mass_kg, "position_m": c.position_m,
                            "inertia_cm_kgm2": c.inertia_cm_kgm2} for c in arm.components],
        "attachments": attachments,
        "liners": liners,
        "hotspots": hotspots,
        "motion": MotionIn().model_dump(),
        "environment": EnvironmentIn().model_dump(),
        "limits": {"max_samples": MAX_SAMPLES, "max_samples_compare": MAX_SAMPLES_COMPARE,
                "max_concurrent_simulations": MAX_CONCURRENT_SIMULATIONS},
        "notes": [
            "Defaults are placeholders (ASSUMED) except where config.py marks literature values.",
            "Most literature behind the models is lower-limb (transtibial); upper-limb transfer is an assumption.",
        ],
    })


@app.get("/api/provenance")
def provenance() -> dict:
    """How many model constants come from literature, textbook knowledge, or are placeholders."""
    return _clean(parameter_evidence())


# ----------------------------------------------------------------------------
# Simulation endpoints
# ----------------------------------------------------------------------------
@app.post("/api/preview")
def preview(req: SimulateRequest) -> JSONResponse:
    """Cheap check of the inputs: geometry, suspension and rigid-body loads, without any simulation."""
    limb, system, motion = _prepare(req, MAX_SAMPLES)
    loads = system.arm_loads(motion, limb)
    system.socket_fit(limb)           # raises ValueError if the limb does not fit the socket
    return JSONResponse(_clean({
        "limb": {"input": limb.to_dict(), "summary": limb.summary()},
        "system": system.summary(limb, motion),
        "loads": _loads_payload(loads, motion),
        "meta": {"n_samples": int(motion.time_s.size), "duration_s": float(motion.time_s[-1])},
    }))


@app.post("/api/simulate")
def simulate_endpoint(req: SimulateRequest) -> JSONResponse:
    """Full pipeline: prosthetic loads -> biomechanics -> biological response -> compatibility."""
    limb, system, motion = _prepare(req, MAX_SAMPLES)
    env = req.environment

    t0 = time.perf_counter()
    with _simulation_slot():
        socket = system.socket_fit(limb)
        load = system.load_profile(limb, motion)
        bone = None
        if env.include_bone:
            dt_days = 1.0 if env.bone_days <= 1000.0 else env.bone_days / 1000.0
            bone = system.bone_scenario(motion, limb, days=env.bone_days, dt_days=dt_days)
        activity = None
        if abs(env.activity_multiplier - 1.0) > 1e-9:
            activity = np.full_like(motion.time_s, env.activity_multiplier)

        res = evaluate(limb, socket, load, ambient_c=env.ambient_c, activity=activity,
                    dt_thermal_s=env.dt_thermal_s, couple_volume=env.couple_volume, bone=bone)
        compat = assess(res, system)
        loads = system.arm_loads(motion, limb)
    elapsed = time.perf_counter() - t0
    logger.info("simulate: %s, %d samples, %.2f s", system.attachment.value, motion.time_s.size, elapsed)

    return JSONResponse(_clean({
        "limb": {"input": limb.to_dict(), "summary": limb.summary()},
        "system": system.summary(limb, motion),
        "loads": _loads_payload(loads, motion),
        "biomechanics": res.biomech.to_dict(MAX_RESPONSE_POINTS),
        "biological": res.to_dict(MAX_RESPONSE_POINTS),
        "compatibility": compat.to_dict(),
        "meta": {"n_samples": int(motion.time_s.size), "duration_s": float(motion.time_s[-1]),
                "elapsed_s": round(elapsed, 3), "version": APP_VERSION},
    }))


@app.post("/api/compare")
def compare_endpoint(req: CompareRequest) -> JSONResponse:
    """Rank attachment methods for the same limb, arm and motion (best compatibility score first)."""
    methods = list(req.methods) if req.methods else list(AttachmentMethod)
    limb = _build_limb(req.limb, bone_anchored=False)
    arm = _build_arm(req.arm)
    motion = _build_motion(req.motion, MAX_SAMPLES_COMPARE)
    env = req.environment

    t0 = time.perf_counter()
    with _simulation_slot():
        ranking = rank_attachments(
            limb, arm, motion, methods=methods, liner=req.liner, sock_plies=req.sock_plies,
            hotspots=_build_hotspots(req.hotspots), ambient_c=env.ambient_c,
            couple_volume=env.couple_volume,
        )
    elapsed = time.perf_counter() - t0
    logger.info("compare: %d methods, %d samples, %.2f s", len(methods), motion.time_s.size, elapsed)

    return JSONResponse(_clean({
        "ranking": ranking,
        "notes": [
            "Only the bone-anchored option has a bone-health category, so its comparison with socket-only "
            "methods is approximate; its skin penetration site, infection and loosening are not modeled.",
            "Scores are relative design-comparison indices, not clinical predictions.",
        ],
        "meta": {"methods": [m.value for m in methods], "n_samples": int(motion.time_s.size),
                "elapsed_s": round(elapsed, 3), "version": APP_VERSION},
    }))


@app.post("/api/constraints")
def constraints_endpoint(req: ExportRequest) -> JSONResponse:
    """Phase 2 design inputs as JSON (constraints, load/heat budgets, coverage, gaps)."""
    t0 = time.perf_counter()
    with _simulation_slot():
        report = _build_phase2_report(req)
    logger.info("constraints: %.2f s", time.perf_counter() - t0)
    return JSONResponse(_clean(report))


@app.post("/api/export")
def export_endpoint(req: ExportRequest) -> Response:
    """Same report as a downloadable file: json | csv | md | zip (package with a MATLAB loader)."""
    t0 = time.perf_counter()
    with _simulation_slot():
        report = _build_phase2_report(req)
    logger.info("export %s: %.2f s", req.format, time.perf_counter() - t0)
    if req.format == "json":
        body, media, name = cons_mod.to_json(report).encode("utf-8"), "application/json", "phase1_report.json"
    elif req.format == "csv":
        body, media, name = cons_mod.to_csv(report).encode("utf-8"), "text/csv; charset=utf-8", "phase1_parameters.csv"
    elif req.format == "md":
        body, media, name = cons_mod.to_markdown(report).encode("utf-8"), "text/markdown; charset=utf-8", "phase1_report.md"
    else:
        body, media, name = cons_mod.to_zip(report), "application/zip", "phase1_package.zip"
    return Response(content=body, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/preset")
def preset() -> dict:
    """Inputs for the form, read from data.json (or data_example.json) in the project root."""
    for p in PRESET_FILES:
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise HTTPException(status_code=422, detail=f"{p.name} is not valid JSON: {e}")
            if not isinstance(data, dict):
                raise HTTPException(status_code=422, detail=f"{p.name} must contain a JSON object")
            return {"file": p.name, "data": data}
    return {"file": None, "data": None}


# ----------------------------------------------------------------------------
# Frontend (must be mounted last so /api routes take precedence)
# ----------------------------------------------------------------------------
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
else:
    @app.get("/", include_in_schema=False)
    def root() -> dict:
        return {"message": "Human-Prosthetic Digital Twin API. Frontend folder not found.", "docs": "/docs"}


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)