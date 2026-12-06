"""
simulation/biological.py
Biological response of the body to an attached prosthetic arm.

Consumes the output of biomechanics.simulate() and computes:
    1. Ischemia          : capillary-occlusion dose (pressure above closing pressure x time).
    2. Deep tissue injury: muscle-strain dose (literature: large deformation over short time
                        is the key factor in DTI, which starts in muscle).      [PMC8671271]
    3. Thermal           : Pennes bioheat, 1-D radial finite volumes through muscle, fat, skin,
                        liner and socket wall with convection to ambient.       [Peery 2006;
                        Mathur et al. 2016: PU liner k = 0.19, thermoset socket k = 0.14 W/m/K]
    4. Friction blister  : cyclic-shear fatigue damage, amplified by skin temperature
                        (repetitive shear deformation is the cause, not surface rubbing;
                        humidity enters through the friction coefficient).
    5. Volume change     : pressure- and time-dependent fluid loss with slower recovery;
                        solved in closed loop with the biomechanics (volume -> pressure -> volume).
    6. Bone adaptation   : strain-energy-density driven remodeling with a lazy zone
                        (Huiskes 1987) + Carter-Hayes E = 3790 rho^3; models stress shielding
                        by a bone-anchored implant.

Risk scores are saturating indices 1 - exp(-dose) in [0, 1]. They are RELATIVE indicators,
not clinical probabilities.

LIMITATIONS (read before trusting numbers):
- Almost all literature behind these models is LOWER-limb (transtibial); upper-limb transfer
    is an assumption.
- Every tolerance time, threshold, exponent and rate marked ASSUMED below is a placeholder.
    Calibrate against published data or subject data before drawing conclusions.
- Not modeled yet: thermoregulatory vasodilation, sweating, ischemia-reduced perfusion,
    infection / immune response around implants, edema.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Optional

import numpy as np
from scipy.integrate import cumulative_trapezoid
from scipy.linalg import solve_banded

import config as cfg
from simulation.anatomy import ResidualLimb, bone_modulus_from_density
from simulation.biomechanics import BiomechanicsResult, LoadProfile, SocketFit, simulate

# ----------------------------------------------------------------------------
# Parameters (ASSUMED unless noted)
# ----------------------------------------------------------------------------
# Tissue damage
ISCHEMIA_TOLERANCE_TIME = cfg.asm(2.0 * 3600.0, "s", "placeholder: order of the clinical repositioning interval; verify")
DTI_STRAIN_THRESHOLD = cfg.asm(0.30, "-", "placeholder compressive strain threshold for muscle damage")
DTI_TOLERANCE_TIME = cfg.asm(1800.0, "s", "placeholder time scale of strain-driven damage")

# Blister
BLISTER_EXPONENT = cfg.asm(3.0, "-", "placeholder fatigue exponent (Basquin-type)")
BLISTER_TEMP_REF = cfg.asm(33.0, "degC", "placeholder reference skin temperature")
BLISTER_TEMP_GAIN = cfg.asm(0.10, "1/degC", "placeholder damage amplification per degC above reference")

# Volume
VOLUME_REFERENCE_PRESSURE = cfg.asm(10.0 * cfg.KPA, "Pa", "placeholder pressure giving ~63% of the max fluid loss")

# Bone
BONE_LOSS_ALERT = cfg.asm(0.15, "fraction", "placeholder density loss mapped to risk score 1")
IMPLANT_MODULUS_TI = cfg.bg(110.0e9, "Pa", "titanium alloy, typical value - verify")

# Thermal
SOCKET_WALL_THICKNESS = cfg.asm(0.004, "m", "placeholder")
SOCKET_DENSITY = cfg.asm(1500.0, "kg/m3", "placeholder composite socket")
SOCKET_CP = cfg.asm(1200.0, "J/kg/K", "placeholder")
LINER_DENSITY = cfg.asm(1100.0, "kg/m3", "placeholder polyurethane liner")
LINER_CP = cfg.asm(1500.0, "J/kg/K", "placeholder")
H_BARE = cfg.asm(10.0, "W/m2/K", "placeholder convection, bare skin")
H_SOCKET_OUTER = cfg.asm(8.0, "W/m2/K", "placeholder convection, socket outer wall")
H_CONTACT = cfg.asm(300.0, "W/m2/K", "placeholder skin-liner contact conductance at full contact")
THERMAL_CELLS = {"muscle": 8, "fat": 3, "skin": 3, "liner": 3, "socket": 3}


def _saturate(dose):
    """Map a non-negative dose to a risk index in [0, 1]."""
    return 1.0 - np.exp(-np.asarray(dose, dtype=float))


def _downsample_idx(n: int, max_points: int) -> np.ndarray:
    return np.unique(np.linspace(0, n - 1, min(n, max_points)).astype(int))


# ============================================================================
# 1-2. Ischemia and deep tissue injury
# ============================================================================
def tissue_damage(bio: BiomechanicsResult) -> dict:
    """
    Ischemia: dose = integral of max(0, p_peak / p_capillary - 1) dt / T_tol   (magnitude weighted)
            site index = 1 - exp(-time_above_capillary / T_tol)               (duration based)
    DTI     : dose = integral of max(0, strain / strain_threshold - 1) dt / T_dti
    """
    t = bio.time_s
    p_cap = cfg.CAPILLARY_CLOSING_PRESSURE.value

    excess_p = np.clip(bio.pressure_peak_pa / p_cap - 1.0, 0.0, None)
    isch_dose = cumulative_trapezoid(excess_p, t, initial=0.0) / ISCHEMIA_TOLERANCE_TIME.value
    isch_site = _saturate(bio.time_above_capillary_s / ISCHEMIA_TOLERANCE_TIME.value)

    excess_e = np.clip(bio.muscle_strain_peak / DTI_STRAIN_THRESHOLD.value - 1.0, 0.0, None)
    dti_dose = cumulative_trapezoid(excess_e, t, initial=0.0) / DTI_TOLERANCE_TIME.value

    i, j = np.unravel_index(int(np.argmax(isch_site)), isch_site.shape)
    return {
        "ischemia_dose": isch_dose,
        "ischemia_risk_series": _saturate(isch_dose),
        "ischemia_site_index": isch_site,
        "ischemia_peak_site": {
            "theta_deg": float(np.degrees(bio.theta_rad[i])),
            "z_mm": float(bio.z_m[j] * 1e3),
            "index": float(isch_site[i, j]),
        },
        "dti_dose": dti_dose,
        "dti_risk_series": _saturate(dti_dose),
    }


# ============================================================================
# 3. Thermal: Pennes bioheat, radial finite volumes
# ============================================================================
@dataclass
class ThermalResult:
    time_s: np.ndarray
    skin_temp_c: np.ndarray          # outermost skin cell (proxy for skin surface)
    muscle_temp_c: np.ndarray
    liner_temp_c: np.ndarray         # innermost liner cell
    bare_skin_temp_c: float          # steady skin temperature before donning
    peak_skin_temp_c: float
    mean_skin_temp_c: float
    time_above_warning_s: float


def _thermal_cells(limb: ResidualLimb, liner_thickness_m: float, with_socket: bool) -> dict:
    ri, ro = limb.inner_radii(), limb.outer_radii()
    rho_b, c_b = cfg.BLOOD_DENSITY.value, cfg.BLOOD_SPECIFIC_HEAT.value

    r_in, r_out, k, rho, cp, wb, q, kind = [], [], [], [], [], [], [], []

    def add(a, b, k_, rho_, cp_, wb_, q_, kind_):
        r_in.append(a); r_out.append(b); k.append(k_); rho.append(rho_)
        cp.append(cp_); wb.append(wb_); q.append(q_); kind.append(kind_)

    for idx, layer in enumerate(limb.layers):
        if layer.tissue == "bone":
            continue                                  # bone core: adiabatic inner boundary (assumption)
        tis = limb.tissue(layer.tissue)
        edges = np.linspace(ri[idx], ro[idx], THERMAL_CELLS[layer.tissue] + 1)
        for a, b in zip(edges[:-1], edges[1:]):
            add(a, b, tis.k, tis.density, tis.cp, tis.perfusion * rho_b * c_b, tis.q_met, layer.tissue)
    n_soft = len(r_in)

    if with_socket:
        r0 = limb.outer_radius_m
        edges = np.linspace(r0, r0 + liner_thickness_m, THERMAL_CELLS["liner"] + 1)
        for a, b in zip(edges[:-1], edges[1:]):
            add(a, b, cfg.LINER_CONDUCTIVITY_PU.value, LINER_DENSITY.value, LINER_CP.value, 0.0, 0.0, "liner")
        r1 = r0 + liner_thickness_m
        edges = np.linspace(r1, r1 + SOCKET_WALL_THICKNESS.value, THERMAL_CELLS["socket"] + 1)
        for a, b in zip(edges[:-1], edges[1:]):
            add(a, b, cfg.SOCKET_CONDUCTIVITY_THERMOSET.value, SOCKET_DENSITY.value, SOCKET_CP.value, 0.0, 0.0, "socket")

    r_in, r_out, k = np.array(r_in), np.array(r_out), np.array(k)
    rho, cp, wb, q = np.array(rho), np.array(cp), np.array(wb), np.array(q)
    kind = np.array(kind)

    vol = math.pi * (r_out ** 2 - r_in ** 2)          # per unit length
    rc = 0.5 * (r_in + r_out)
    res_a = np.log(r_out[:-1] / rc[:-1]) / (2.0 * math.pi * k[:-1])
    res_b = np.log(rc[1:] / r_in[1:]) / (2.0 * math.pi * k[1:])
    h_out = H_SOCKET_OUTER.value if with_socket else H_BARE.value
    res_out = np.log(r_out[-1] / rc[-1]) / (2.0 * math.pi * k[-1]) + 1.0 / (h_out * 2.0 * math.pi * r_out[-1])

    return {
        "n": len(r_in),
        "n_soft": n_soft,
        "C": rho * cp * vol,
        "perf": wb * vol,
        "qv": q * vol,
        "G": 1.0 / (res_a + res_b),
        "G_out": 1.0 / res_out,
        "muscle": kind == "muscle",
        "ic": (n_soft - 1) if with_socket else None,   # conductance index between skin and liner
        "r_contact": limb.outer_radius_m,
    }


def _thermal_solve(sys: dict, t_old: Optional[np.ndarray], dt: Optional[float],
                t_amb: float, t_art: float, activity: float, f_contact: float) -> np.ndarray:
    """One implicit-Euler step (dt given) or the steady state (dt None)."""
    n = sys["n"]
    g = sys["G"].copy()
    if sys["ic"] is not None:
        g_c = H_CONTACT.value * 2.0 * math.pi * sys["r_contact"] * f_contact
        g[sys["ic"]] = 1.0 / (1.0 / g[sys["ic"]] + 1.0 / g_c)

    qv = sys["qv"].copy()
    qv[sys["muscle"]] *= activity                      # exercise raises muscle heat generation only

    diag = sys["perf"].copy()
    rhs = sys["perf"] * t_art + qv
    if dt is not None:
        diag += sys["C"] / dt
        rhs += sys["C"] / dt * t_old
    diag[:-1] += g
    diag[1:] += g
    diag[-1] += sys["G_out"]
    rhs[-1] += sys["G_out"] * t_amb

    ab = np.zeros((3, n))
    ab[1] = diag
    ab[0, 1:] = -g
    ab[2, :-1] = -g
    return solve_banded((1, 1), ab, rhs)


def simulate_thermal(limb: ResidualLimb, socket: SocketFit, bio: BiomechanicsResult,
                    ambient_c: Optional[float] = None, activity: Optional[np.ndarray] = None,
                    dt_s: float = 2.0) -> ThermalResult:
    """
    Initial state: steady bare-limb temperature (before donning); liner and socket start at ambient.
    `activity` is a multiplier on muscle heat generation (1 = rest), same length as bio.time_s.
    Contact conductance to the liner is scaled by (1 - contact loss) from the biomechanics.
    """
    t_amb = cfg.AMBIENT_TEMPERATURE_DEFAULT.value if ambient_c is None else float(ambient_c)
    t_art = cfg.ARTERIAL_TEMPERATURE.value
    t = bio.time_s
    act_in = np.ones_like(t) if activity is None else np.asarray(activity, dtype=float)
    if act_in.shape != t.shape:
        raise ValueError("activity must have the same length as the biomechanics time vector")

    tt = np.unique(np.append(np.arange(t[0], t[-1], dt_s), t[-1]))
    loss = np.interp(tt, t, bio.contact_loss_fraction)
    act = np.interp(tt, t, act_in)

    full = _thermal_cells(limb, socket.liner_thickness_m, with_socket=True)
    bare = _thermal_cells(limb, 0.0, with_socket=False)

    t_bare = _thermal_solve(bare, None, None, t_amb, t_art, float(act[0]), 1.0)
    state = np.concatenate([t_bare, np.full(full["n"] - full["n_soft"], t_amb)])

    nt = tt.size
    skin, muscle, liner = np.empty(nt), np.empty(nt), np.empty(nt)
    i_skin, i_liner = full["n_soft"] - 1, full["n_soft"]
    i_mus = int(np.flatnonzero(full["muscle"])[len(np.flatnonzero(full["muscle"])) // 2])

    def record(k: int) -> None:
        skin[k], muscle[k], liner[k] = state[i_skin], state[i_mus], state[i_liner]

    record(0)
    for k in range(1, nt):
        f_c = float(np.clip(1.0 - loss[k], 0.05, 1.0))
        state = _thermal_solve(full, state, float(tt[k] - tt[k - 1]), t_amb, t_art, float(act[k]), f_c)
        record(k)

    above = float(np.sum(np.diff(tt) * (skin[1:] > cfg.SKIN_TEMPERATURE_WARNING.value)))
    return ThermalResult(tt, skin, muscle, liner, float(t_bare[-1]), float(skin.max()), float(skin.mean()), above)


# ============================================================================
# 4. Friction blister risk
# ============================================================================
def blister_risk(bio: BiomechanicsResult, thermal: Optional[ThermalResult]) -> dict:
    """
    damage = cycles * (shear_range / shear_threshold)^m / N_ref * temperature_factor
    Per-cycle shear range is taken as max - min of the peak interface shear history.
    The shear threshold is person-specific in the literature (IL-1a response); the default is a placeholder.
    """
    s = bio.shear_peak_pa
    shear_range = float(s.max() - s.min())
    cycles = int(bio.shear_cycles)
    thr = cfg.BLISTER_SHEAR_THRESHOLD.value
    base = cycles * (shear_range / thr) ** BLISTER_EXPONENT.value / cfg.BLISTER_CYCLES_REFERENCE.value

    temp_factor = 1.0
    if thermal is not None:
        temp_factor += BLISTER_TEMP_GAIN.value * max(0.0, thermal.mean_skin_temp_c - BLISTER_TEMP_REF.value)
    damage = base * temp_factor
    return {
        "shear_range_pa": shear_range,
        "cycles": cycles,
        "temperature_factor": temp_factor,
        "damage": float(damage),
        "risk": float(_saturate(damage)),
    }


# ============================================================================
# 5. Residual limb volume change (closed loop with biomechanics)
# ============================================================================
def simulate_volume_change(time_s: np.ndarray, pressure_pa: np.ndarray,
                        doffed: Optional[np.ndarray] = None, v0: float = 0.0) -> np.ndarray:
    """
    First-order fluid loss/recovery:
        target(p) = -V_fluct * (1 - exp(-p / p_ref))
        dv/dt     = (target - v) / tau,  tau = tau_loss if losing volume else tau_recovery
    Loss depends on pressure AND time under pressure; recovery is faster only when pressure is removed.
    Returns the fractional soft-tissue volume change (negative = loss).
    """
    t = np.asarray(time_s, dtype=float)
    p = np.asarray(pressure_pa, dtype=float)
    off = np.zeros(t.size, dtype=bool) if doffed is None else np.asarray(doffed, dtype=bool)
    v = np.empty(t.size)
    v[0] = v0
    v_max = cfg.VOLUME_DAILY_FLUCTUATION.value
    for k in range(1, t.size):
        p_k = 0.0 if off[k] else max(p[k], 0.0)
        target = -v_max * (1.0 - math.exp(-p_k / VOLUME_REFERENCE_PRESSURE.value))
        tau = cfg.VOLUME_LOSS_TIME_CONSTANT.value if target < v[k - 1] else cfg.VOLUME_RECOVERY_TIME_CONSTANT.value
        v[k] = v[k - 1] + (target - v[k - 1]) * (1.0 - math.exp(-(t[k] - t[k - 1]) / tau))
    return v


def simulate_coupled_biomechanics(limb: ResidualLimb, socket: SocketFit, load: LoadProfile,
                                n_iter: int = 4, relax: float = 0.6, tol: float = 1e-4):
    """
    Fixed-point iteration: pressure -> fluid loss -> smaller limb -> lower pressure -> ...
    Returns (BiomechanicsResult, dynamic_volume_change). Externally prescribed `load.volume_change`
    (e.g. edema) is kept and the dynamic part is added on top.
    """
    base = load.volume_change.copy()
    dyn = np.zeros_like(base)
    for _ in range(n_iter):
        bio = simulate(limb, socket, replace(load, volume_change=base + dyn))
        dyn_new = simulate_volume_change(bio.time_s, bio.pressure_mean_pa, v0=float(dyn[0]))
        change = float(np.max(np.abs(dyn_new - dyn)))
        dyn = relax * dyn_new + (1.0 - relax) * dyn
        if change < tol:
            break
    bio = simulate(limb, socket, replace(load, volume_change=base + dyn))
    return bio, dyn


# ============================================================================
# 6. Bone adaptation (Huiskes strain-energy-density remodeling)
# ============================================================================
@dataclass(frozen=True)
class ImplantSpec:
    """Bone-anchored intramedullary stem (cylindrical, fully bonded)."""
    radius_m: float
    modulus_pa: float = IMPLANT_MODULUS_TI.value


@dataclass
class BoneScenario:
    """
    ref_axial_n / ref_moment_nm : representative daily load on the intact bone (homeostatic reference).
    load_scale : multiplier on that load in the simulated condition (<1 models disuse).
    """
    ref_axial_n: float
    ref_moment_nm: float
    implant: Optional[ImplantSpec] = None
    load_scale: float = 1.0
    days: float = 365.0
    dt_days: float = 1.0


@dataclass
class BoneAdaptationResult:
    days: np.ndarray
    density_g_cm3: np.ndarray
    modulus_gpa: np.ndarray
    stimulus_ratio: np.ndarray        # U / U_ref (1 = homeostasis; <1 = under-loaded)
    initial_shielding: float          # 1 - U0/U_ref right after implantation
    density_loss_fraction: float
    final_limb: ResidualLimb


def _bone_stimulus(r_bone: float, rho: float, force_n: float, moment_nm: float,
                implant: Optional[ImplantSpec]):
    """Outer-fiber stress (axial + bending) in bone and SED per unit mass [J/g]."""
    e_b = bone_modulus_from_density(rho)
    if implant is None:
        area, inertia = math.pi * r_bone ** 2, math.pi * r_bone ** 4 / 4.0
        share_ax = share_bend = 1.0
    else:
        ri = implant.radius_m
        area = math.pi * (r_bone ** 2 - ri ** 2)
        inertia = math.pi * (r_bone ** 4 - ri ** 4) / 4.0
        ea_b, ea_i = e_b * area, implant.modulus_pa * math.pi * ri ** 2
        ei_b, ei_i = e_b * inertia, implant.modulus_pa * math.pi * ri ** 4 / 4.0
        share_ax, share_bend = ea_b / (ea_b + ea_i), ei_b / (ei_b + ei_i)   # parallel load sharing
    sigma = share_ax * abs(force_n) / area + share_bend * abs(moment_nm) * r_bone / inertia
    u = sigma ** 2 / (2.0 * e_b) / (rho * 1.0e6)          # J/m3 -> J/g  (rho in g/cm3 = 1e6 g/m3)
    return e_b, sigma, u


def simulate_bone_adaptation(limb: ResidualLimb, scenario: BoneScenario,
                            rate: Optional[float] = None) -> BoneAdaptationResult:
    """
    Remodeling rule (Huiskes 1987, with lazy zone):
        drho/dt = B * (U - (1 + s) U_ref)   if U > (1 + s) U_ref
                = B * (U - (1 - s) U_ref)   if U < (1 - s) U_ref
                = 0                         otherwise
    E = 3790 * rho^3 [MPa] (Carter & Hayes). The rate B is an ASSUMED placeholder (calibrate!).
    """
    r_b = limb.bone_radius_m
    if scenario.implant is not None and scenario.implant.radius_m >= r_b:
        raise ValueError("implant radius must be smaller than the bone radius")
    rho0 = limb.bone_apparent_density_g_cm3
    _, _, u_ref = _bone_stimulus(r_b, rho0, scenario.ref_axial_n, scenario.ref_moment_nm, None)
    if u_ref <= 0.0:
        raise ValueError("reference loads must be non-zero")

    b = cfg.BONE_REMODEL_RATE.value if rate is None else float(rate)
    s = cfg.BONE_LAZY_ZONE_HALF_WIDTH.value
    dt = scenario.dt_days
    n = int(round(scenario.days / dt)) + 1
    f, m = scenario.load_scale * scenario.ref_axial_n, scenario.load_scale * scenario.ref_moment_nm

    rho = np.empty(n)
    ratio = np.empty(n)
    rho[0] = rho0
    for i in range(n):
        _, _, u = _bone_stimulus(r_b, rho[i], f, m, scenario.implant)
        ratio[i] = u / u_ref
        if i == n - 1:
            break
        if u > (1.0 + s) * u_ref:
            d = b * (u - (1.0 + s) * u_ref)
        elif u < (1.0 - s) * u_ref:
            d = b * (u - (1.0 - s) * u_ref)
        else:
            d = 0.0
        rho[i + 1] = float(np.clip(rho[i] + d * dt, cfg.BONE_DENSITY_MIN.value, cfg.BONE_DENSITY_MAX.value))

    modulus = np.array([bone_modulus_from_density(r) for r in rho]) / 1e9
    return BoneAdaptationResult(
        days=np.arange(n) * dt, density_g_cm3=rho, modulus_gpa=modulus, stimulus_ratio=ratio,
        initial_shielding=float(1.0 - ratio[0]),
        density_loss_fraction=float((rho0 - rho[-1]) / rho0),
        final_limb=limb.with_bone_density(float(rho[-1])),
    )


# ============================================================================
# Orchestration
# ============================================================================
@dataclass
class BiologicalResult:
    biomech: BiomechanicsResult
    volume_change: np.ndarray
    damage: dict
    thermal: ThermalResult
    blister: dict
    bone: Optional[BoneAdaptationResult]
    risk_scores: dict
    warnings: list

    def summary(self) -> dict:
        th = self.thermal
        out = {
            "risk_scores": {k: round(float(v), 4) for k, v in self.risk_scores.items()},
            "ischemia_peak_site": self.damage["ischemia_peak_site"],
            "skin_temp_bare_c": th.bare_skin_temp_c,
            "skin_temp_peak_c": th.peak_skin_temp_c,
            "skin_temp_rise_c": th.peak_skin_temp_c - th.bare_skin_temp_c,
            "time_above_skin_warning_min": th.time_above_warning_s / 60.0,
            "blister_cycles": self.blister["cycles"],
            "blister_shear_range_kpa": self.blister["shear_range_pa"] / 1e3,
            "volume_change_final_pct": float(self.volume_change[-1] * 100.0),
            "volume_change_min_pct": float(self.volume_change.min() * 100.0),
            "preload_start_kpa": float(self.biomech.preload_pressure_pa[0] / 1e3),
            "preload_end_kpa": float(self.biomech.preload_pressure_pa[-1] / 1e3),
            "warnings": list(self.warnings),
        }
        if self.bone is not None:
            out["bone_density_loss_pct"] = self.bone.density_loss_fraction * 100.0
            out["bone_initial_shielding"] = self.bone.initial_shielding
        return out

    def to_dict(self, max_points: int = 500) -> dict:
        """JSON-friendly output for the frontend."""
        bio, th = self.biomech, self.thermal
        i = _downsample_idx(bio.time_s.size, max_points)
        j = _downsample_idx(th.time_s.size, max_points)
        out = {
            "time_s": bio.time_s[i].tolist(),
            "ischemia_risk_series": self.damage["ischemia_risk_series"][i].tolist(),
            "dti_risk_series": self.damage["dti_risk_series"][i].tolist(),
            "volume_change_pct": (self.volume_change[i] * 100.0).tolist(),
            "thermal_time_s": th.time_s[j].tolist(),
            "skin_temp_c": th.skin_temp_c[j].tolist(),
            "muscle_temp_c": th.muscle_temp_c[j].tolist(),
            "liner_temp_c": th.liner_temp_c[j].tolist(),
            "ischemia_site_map": self.damage["ischemia_site_index"].tolist(),
            "theta_deg": np.degrees(bio.theta_rad).tolist(),
            "z_mm": (bio.z_m * 1e3).tolist(),
            "summary": self.summary(),
        }
        if self.bone is not None:
            k = _downsample_idx(self.bone.days.size, max_points)
            out["bone_days"] = self.bone.days[k].tolist()
            out["bone_density"] = self.bone.density_g_cm3[k].tolist()
            out["bone_stimulus_ratio"] = self.bone.stimulus_ratio[k].tolist()
        return out


def evaluate(limb: ResidualLimb, socket: SocketFit, load: LoadProfile,
            ambient_c: Optional[float] = None, activity: Optional[np.ndarray] = None,
            dt_thermal_s: float = 2.0, couple_volume: bool = True,
            bone: Optional[BoneScenario] = None) -> BiologicalResult:
    """Run biomechanics (optionally coupled with volume change) and every biological model."""
    if couple_volume:
        bio, dyn = simulate_coupled_biomechanics(limb, socket, load)
        volume = load.volume_change + dyn
    else:
        bio = simulate(limb, socket, load)
        volume = load.volume_change.copy()

    damage = tissue_damage(bio)
    thermal = simulate_thermal(limb, socket, bio, ambient_c, activity, dt_thermal_s)
    blister = blister_risk(bio, thermal)
    bone_res = simulate_bone_adaptation(limb, bone) if bone is not None else None

    duration = float(bio.time_s[-1] - bio.time_s[0])
    isch = float(damage["ischemia_risk_series"][-1])
    dti = float(damage["dti_risk_series"][-1])
    scores = {
        "ischemia": isch,
        "deep_tissue_injury": dti,
        "pressure_ulcer": 1.0 - (1.0 - isch) * (1.0 - dti),      # union of the two mechanisms
        "friction_blister": blister["risk"],
        "thermal_discomfort": thermal.time_above_warning_s / duration if duration > 0 else 0.0,
    }
    if bone_res is not None:
        scores["bone_loss"] = min(bone_res.density_loss_fraction / BONE_LOSS_ALERT.value, 1.0)

    warnings = list(bio.warnings)
    if float(bio.muscle_strain_peak.max()) > 0.5:
        warnings.append("Muscle strain > 50%: the linear small-strain law is invalid here; "
                        "DTI numbers are only indicative.")
    if thermal.peak_skin_temp_c > cfg.SKIN_TEMPERATURE_WARNING.value:
        warnings.append("Skin temperature exceeded the warning threshold (placeholder value).")
    if float(volume.min()) < -cfg.VOLUME_DAILY_FLUCTUATION.value * 1.5:
        warnings.append("Volume loss exceeds 1.5x the nominal daily fluctuation: refit the socket.")

    return BiologicalResult(bio, volume, damage, thermal, blister, bone_res, scores, warnings)


if __name__ == "__main__":
    import json
    from simulation.anatomy import default_transradial_limb
    from simulation.biomechanics import Hotspot

    limb = default_transradial_limb()
    socket = SocketFit.from_interference(
        limb, hotspots=(Hotspot(theta_rad=math.pi / 2, z_frac=-0.8, factor=1.8),)
    )
    load = LoadProfile.cyclic(
        duration_s=1800.0, dt_s=0.2,
        axial_mean_n=20.0, axial_amp_n=10.0,
        moment_mean_nm=3.0, moment_amp_nm=2.0,
        freq_hz=0.5, relative_humidity=0.5,
    )
    scenario = BoneScenario(
        ref_axial_n=100.0, ref_moment_nm=3.0,
        implant=ImplantSpec(radius_m=0.006), days=365.0,
    )
    res = evaluate(limb, socket, load, ambient_c=22.0, bone=scenario)
    print(json.dumps(res.summary(), indent=2))