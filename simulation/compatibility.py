"""
simulation/compatibility.py
Turns the biological simulation results into a compatibility assessment.

What it does:
1. Collapses the biological/biomechanical outputs into six category risks in [0, 1]:
        tissue_damage     <- pressure-ulcer index (ischemia + deep tissue injury)
        fit_stability     <- slip (pistoning) and loss of contact
        skin_friction     <- friction-blister index
        thermal_comfort   <- time above the skin-temperature warning
        volume_stability  <- residual limb volume change
        bone_health       <- bone density loss (bone-anchored arms only)
2. Aggregates them with a weighted p-norm (p = 3), which sits between the weighted mean and
    the worst case, so one severe failure cannot be hidden by several good categories.
    A critical category risk caps the score.
3. Checks key outputs against published ranges (interface pressure/shear) and tolerances.
4. Produces rule-based design recommendations tied to literature findings.
5. Reports how much of the evidence behind the numbers is literature vs. placeholder.
6. Convenience pipelines: assess one system, compare systems, rank attachment methods.

The score is a RELATIVE design-comparison index (0-100), NOT a clinical prediction.

LIMITATIONS (read before trusting numbers):
- Weights, aggregation exponent, grade bounds, critical thresholds and the fit/volume
    normalizations are ASSUMED placeholders (see `evidence` in the result).
- Most literature behind the models is LOWER-limb (transtibial); upper-limb transfer is assumed.
- If bone_health is absent (non-bone-anchored arms) the weights are renormalized over the other
    categories, so comparing bone-anchored vs. socket-only systems is only approximate.
- Bone-anchored arms: skin penetration site, infection and implant loosening are NOT modeled,
    so their score is overstated.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np

import config as cfg
import simulation.biological as bio_mod
import simulation.biomechanics as bm_mod
import simulation.prosthetic as pr_mod
from simulation.anatomy import ResidualLimb
from simulation.biological import BiologicalResult, evaluate
from simulation.prosthetic import AttachmentMethod, MotionProfile, ProstheticArm, ProstheticSystem

# ----------------------------------------------------------------------------
# Parameters (all ASSUMED placeholders)
# ----------------------------------------------------------------------------
CATEGORY_WEIGHTS: Dict[str, cfg.Param] = {
    "tissue_damage": cfg.asm(0.30, "-", "placeholder weight"),
    "fit_stability": cfg.asm(0.20, "-", "placeholder weight"),
    "skin_friction": cfg.asm(0.15, "-", "placeholder weight"),
    "bone_health": cfg.asm(0.15, "-", "placeholder weight"),
    "thermal_comfort": cfg.asm(0.10, "-", "placeholder weight"),
    "volume_stability": cfg.asm(0.10, "-", "placeholder weight"),
}
CATEGORY_LABELS = {
    "tissue_damage": "Tissue damage (ischemia / deep tissue injury)",
    "fit_stability": "Socket fit stability (slip, contact loss)",
    "skin_friction": "Skin friction / blister",
    "bone_health": "Bone health (stress shielding)",
    "thermal_comfort": "Thermal comfort",
    "volume_stability": "Limb volume stability",
}
AGG_EXPONENT = cfg.asm(3.0, "-", "p of the weighted p-norm (1 = mean, inf = worst case)")
CRITICAL_RISK = cfg.asm(0.80, "-", "any category risk at or above this caps the score")
CRITICAL_SCORE_CAP = cfg.asm(45.0, "score", "maximum score when a category is critical")
SLIP_CRITICAL = cfg.asm(0.20, "-", "slip ratio mapped to fit risk 1")
LOSS_CRITICAL = cfg.asm(0.50, "-", "contact-loss fraction mapped to fit risk 1")
VOLUME_CRITICAL_CHANGE = cfg.asm(2.0 * cfg.VOLUME_DAILY_FLUCTUATION.value, "fraction",
                                "volume change mapped to volume risk 1 (2x nominal daily fluctuation)")
REC_THRESHOLD = cfg.asm(0.30, "-", "category risk above which a recommendation is produced")
HIGH_RISK = cfg.asm(0.60, "-", "category risk above which a recommendation is high priority")
GRADE_BOUNDS = {
    "A": cfg.asm(85.0, "score", "minimum score for grade A"),
    "B": cfg.asm(70.0, "score", "minimum score for grade B"),
    "C": cfg.asm(50.0, "score", "minimum score for grade C"),
}
GRADE_LABELS = {"A": "excellent", "B": "acceptable", "C": "marginal", "D": "poor"}
CONF_ASSUMED_LOW = cfg.asm(0.50, "fraction", "assumed-parameter fraction above which confidence is 'low'")
CONF_ASSUMED_MODERATE = cfg.asm(0.25, "fraction", "assumed-parameter fraction above which confidence is 'moderate'")

NOTES = (
    "The score is a RELATIVE design-comparison index (0-100), not a clinical prediction.",
    "Most literature behind the models is lower-limb; transfer to the upper limb is an assumption.",
    "Weights, thresholds and many tolerances are placeholders: see 'evidence' for the exact counts.",
)


# ----------------------------------------------------------------------------
# Result container
# ----------------------------------------------------------------------------
@dataclass
class CompatibilityResult:
    score: float
    grade: str
    rating: str
    category_risks: Dict[str, float]
    category_scores: Dict[str, float]
    weights: Dict[str, float]
    contribution_share: Dict[str, float]
    limiting_factor: str
    critical_cap_applied: bool
    checks: List[dict]
    recommendations: List[dict]
    evidence: dict
    confidence: str
    warnings: List[str]
    notes: List[str]

    def summary(self) -> dict:
        return {
            "score": round(self.score, 1),
            "grade": self.grade,
            "rating": self.rating,
            "limiting_factor": self.limiting_factor,
            "category_scores": {k: round(v, 1) for k, v in self.category_scores.items()},
            "critical_cap_applied": self.critical_cap_applied,
            "confidence": self.confidence,
            "assumed_parameter_fraction": round(self.evidence["fractions"]["assumed"], 3),
            "n_high_priority_recommendations": sum(1 for r in self.recommendations if r["priority"] == "high"),
            "warnings": list(self.warnings),
        }

    def to_dict(self) -> dict:
        """JSON-friendly output for the frontend."""
        return {
            **self.summary(),
            "category_risks": self.category_risks,
            "category_labels": {k: CATEGORY_LABELS[k] for k in self.category_risks},
            "weights": self.weights,
            "contribution_share": self.contribution_share,
            "checks": self.checks,
            "recommendations": self.recommendations,
            "evidence": self.evidence,
            "notes": self.notes,
        }


# ----------------------------------------------------------------------------
# Evidence / provenance
# ----------------------------------------------------------------------------
def _walk_params(prefix: str, obj) -> Iterable[Tuple[str, cfg.Param]]:
    if isinstance(obj, cfg.Param):
        yield prefix, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_params(f"{prefix}.{getattr(k, 'value', k)}", v)
    elif dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        for f in dataclasses.fields(obj):
            yield from _walk_params(f"{prefix}.{f.name}", getattr(obj, f.name))


def parameter_evidence() -> dict:
    """Count every Param in the project by evidence status (literature / background / assumed)."""
    found: Dict[str, cfg.Param] = {f"config.{k}": p for k, p in cfg.all_params().items()}
    scopes = (
        ("biomechanics", vars(bm_mod)),
        ("biological", vars(bio_mod)),
        ("prosthetic", vars(pr_mod)),
        ("compatibility", globals()),
    )
    for label, ns in scopes:
        for name, obj in list(ns.items()):
            if name.isupper() and not name.startswith("_"):
                for key, p in _walk_params(name, obj):
                    found[f"{label}.{key}"] = p

    counts = {s.value: 0 for s in cfg.Status}
    names: Dict[str, List[str]] = {s.value: [] for s in cfg.Status}
    for key, p in found.items():
        counts[p.status.value] += 1
        names[p.status.value].append(key)
    total = max(len(found), 1)
    return {
        "n_parameters": len(found),
        "counts": counts,
        "fractions": {k: v / total for k, v in counts.items()},
        "literature": sorted(names["literature"]),
        "background": sorted(names["background"]),
        "assumed": sorted(names["assumed"]),
    }


def confidence_label(evidence: dict) -> str:
    """Evidence-based label (how much of the model rests on published values). Not a statistical interval."""
    frac = evidence["fractions"]["assumed"]
    if frac > CONF_ASSUMED_LOW.value:
        return "low"
    if frac > CONF_ASSUMED_MODERATE.value:
        return "moderate"
    return "high"


# ----------------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------------
def category_risks(res: BiologicalResult) -> Dict[str, float]:
    rs, bio = res.risk_scores, res.biomech
    slip = float(bio.slip_ratio.max())
    loss = float(bio.contact_loss_fraction.max())
    fit = max(slip / SLIP_CRITICAL.value, loss / LOSS_CRITICAL.value)
    vol = float(np.abs(res.volume_change).max()) / VOLUME_CRITICAL_CHANGE.value

    risks = {
        "tissue_damage": rs["pressure_ulcer"],
        "fit_stability": fit,
        "skin_friction": rs["friction_blister"],
        "thermal_comfort": rs["thermal_discomfort"],
        "volume_stability": vol,
    }
    if "bone_loss" in rs:
        risks["bone_health"] = rs["bone_loss"]
    return {k: float(np.clip(v, 0.0, 1.0)) for k, v in risks.items()}


def aggregate(risks: Dict[str, float]) -> Tuple[Dict[str, float], Dict[str, float], float]:
    """Weighted p-norm over the categories present. Returns (normalized weights, contributions, aggregate risk)."""
    raw = {k: CATEGORY_WEIGHTS[k].value for k in risks}
    total = sum(raw.values())
    w = {k: v / total for k, v in raw.items()}
    p = AGG_EXPONENT.value
    contrib = {k: w[k] * risks[k] ** p for k in risks}
    return w, contrib, float(sum(contrib.values()) ** (1.0 / p))


def grade_for(score: float) -> Tuple[str, str]:
    for g in ("A", "B", "C"):
        if score >= GRADE_BOUNDS[g].value:
            return g, GRADE_LABELS[g]
    return "D", GRADE_LABELS["D"]


# ----------------------------------------------------------------------------
# Literature / tolerance checks
# ----------------------------------------------------------------------------
def _check(name: str, value: float, unit: str, ok_limit: float, caution_limit: Optional[float],
        source: str, limit_basis: str) -> dict:
    if value <= ok_limit:
        status = "ok"
    elif caution_limit is not None and value <= caution_limit:
        status = "caution"
    else:
        status = "exceeds"
    return {
        "name": name, "value": float(value), "unit": unit,
        "ok_limit": float(ok_limit),
        "caution_limit": None if caution_limit is None else float(caution_limit),
        "status": status, "source": source, "limit_basis": limit_basis,
    }


def literature_checks(res: BiologicalResult) -> List[dict]:
    bio, th = res.biomech, res.thermal
    nominal = cfg.VOLUME_DAILY_FLUCTUATION.value
    return [
        _check("Peak interface pressure", bio.pressure_peak_pa.max() / 1e3, "kPa",
            cfg.PRESSURE_SAFE_GUIDELINE.value / 1e3, cfg.INTERFACE_PRESSURE_MAX.value / 1e3,
            "100 kPa guideline (Bruton, UCT thesis); 125 kPa = highest reported (PMC8671271)", "literature"),
        _check("Peak interface shear", bio.shear_peak_pa.max() / 1e3, "kPa",
            cfg.INTERFACE_SHEAR_MAX.value / 1e3, None,
            "Highest reported interface shear, 52 kPa (PMC8671271); a range, not a safe limit", "literature"),
        _check("Time above capillary closing pressure", float(bio.time_above_capillary_s.max()) / bio_mod.ISCHEMIA_TOLERANCE_TIME.value,
            "x tolerance time", 0.25, 1.0,
            "Closing pressure ~32 mmHg (background, verify); tolerance time is a placeholder", "assumed"),
        _check("Peak skin temperature", th.peak_skin_temp_c, "degC",
            cfg.SKIN_TEMPERATURE_WARNING.value, cfg.SKIN_TEMPERATURE_WARNING.value + 2.0,
            "Warning threshold is a placeholder", "assumed"),
        _check("Peak muscle strain", float(bio.muscle_strain_peak.max()), "-",
            bio_mod.DTI_STRAIN_THRESHOLD.value, 0.5,
            "DTI threshold is a placeholder; above 0.5 the small-strain law is invalid", "assumed"),
        _check("Peak limb volume change", float(np.abs(res.volume_change).max()) * 100.0, "%",
               nominal * 100.0, 1.5 * nominal * 100.0,
            "Nominal daily fluctuation is a placeholder (PMC4423813: varies between people)", "assumed"),
    ]


# ----------------------------------------------------------------------------
# Recommendations (rule-based)
# ----------------------------------------------------------------------------
def recommend(res: BiologicalResult, risks: Dict[str, float],
            system: Optional[ProstheticSystem] = None) -> List[dict]:
    recs: List[dict] = []
    thr = REC_THRESHOLD.value
    bio = res.biomech

    def add(cat: str, action: str, basis: str) -> None:
        r = risks.get(cat, 0.0)
        recs.append({"priority": "high" if r >= HIGH_RISK.value else "medium",
                    "category": cat, "risk": round(r, 3), "action": action, "basis": basis})

    if risks.get("tissue_damage", 0.0) >= thr:
        site, ps = res.damage["ischemia_peak_site"], bio.peak_site()
        add("tissue_damage",
            f"Relieve or redistribute load at the highest-risk site (theta={site['theta_deg']:.0f} deg, "
            f"z={site['z_mm']:.0f} mm in the socket frame, positive = proximal; ischemia index {site['index']:.2f}). "
            f"Peak pressure {ps['pressure_kpa']:.0f} kPa at theta={ps['theta_deg']:.0f} deg, z={ps['z_mm']:.0f} mm. "
            "Spread the load over a larger area rather than concentrating it.",
            "Interface pressure literature (PMC8671271); 100 kPa guideline (Bruton, UCT thesis)")
        if float(bio.time_above_capillary_s.max()) > 0.0:
            add("tissue_damage",
                "Add pressure-relief breaks (temporary doffing): damage depends on pressure AND time under pressure.",
                "Pressure-time dependence; large short-duration deformation drives DTI (PMC8671271)")

    if risks.get("fit_stability", 0.0) >= thr:
        slip = float(bio.slip_ratio.max()) / SLIP_CRITICAL.value
        loss = float(bio.contact_loss_fraction.max()) / LOSS_CRITICAL.value
        if slip >= thr:
            if system is not None and system.attachment in (AttachmentMethod.SELF_SUSPENDING, AttachmentMethod.HARNESS):
                add("fit_stability",
                    "Axial load exceeds friction capacity: add positive suspension (pin lock or vacuum).",
                    "Friction-limited shear model; suspension share in prosthetic.py")
            else:
                add("fit_stability",
                    "Axial load exceeds friction capacity: raise the suspension share, check the seal or lock, "
                    "or reduce distal mass and motion speed (inertial load).",
                    "Friction-limited shear model; rigid-body load model in prosthetic.py")
        if loss >= thr:
            add("fit_stability",
                "The socket is loose under this load: tighten the fit or refit. Adding socks can raise interstitial "
                "fluid pressure and cause further volume loss; temporary doffing may be a better accommodation.",
                "Residual limb volume literature (PMC4431546, PMC7447528)")

    if risks.get("skin_friction", 0.0) >= thr:
        add("skin_friction",
            "Reduce repetitive shear deformation (fewer or smaller shear cycles) and keep the socket dry: "
            "humidity raises skin friction, and liner surface roughness and compliance change it.",
            "Blisters come from repetitive shear (PMC10783477); humidity and liner effects (Klaassen thesis; PMC6961497)")

    if risks.get("thermal_comfort", 0.0) >= thr:
        add("thermal_comfort",
            "Changing liner material alone is unlikely to dissipate enough heat: also plan activity pacing, breaks, "
            "or active cooling/ventilation.",
            "Liner-material heat dissipation study (Williams et al., SAGE 2017)")

    if risks.get("volume_stability", 0.0) >= thr:
        add("volume_stability",
            "Large limb volume change: use an adjustable-volume socket or scheduled doffing, and refit if the change "
            "persists. Volume loss depends on applied pressure and time under pressure.",
            "Residual limb volume fluctuation (PMC4423813); volume vs. pressure and time (patent literature)")

    if risks.get("bone_health", 0.0) >= thr:
        add("bone_health",
            "Bone loss indicates stress shielding or disuse: use a more flexible implant stem or reduce the stiffness "
            "mismatch with bone, and check that load transfer is not too low.",
            "Huiskes et al. 1992 (flexible stems reduce stress shielding); implant stem flexibility (Springer, ITAP model)")

    order = {"high": 0, "medium": 1}
    recs.sort(key=lambda r: (order[r["priority"]], -r["risk"]))
    if not recs:
        recs.append({"priority": "info", "category": "overall", "risk": 0.0,
                    "action": "No category exceeds the recommendation threshold in this scenario.",
                    "basis": "Thresholds are placeholders"})
    return recs


# ----------------------------------------------------------------------------
# Main assessment
# ----------------------------------------------------------------------------
def assess(res: BiologicalResult, system: Optional[ProstheticSystem] = None) -> CompatibilityResult:
    risks = category_risks(res)
    weights, contrib, agg = aggregate(risks)

    score = 100.0 * (1.0 - agg)
    capped = False
    if max(risks.values()) >= CRITICAL_RISK.value and score > CRITICAL_SCORE_CAP.value:
        score, capped = CRITICAL_SCORE_CAP.value, True
    score = float(np.clip(score, 0.0, 100.0))

    total_c = sum(contrib.values())
    shares = {k: (v / total_c if total_c > 0 else 0.0) for k, v in contrib.items()}
    limiting = max(shares, key=shares.get) if total_c > 0 else "none"
    grade, rating = grade_for(score)

    evidence = parameter_evidence()
    confidence = confidence_label(evidence)

    warnings = list(res.warnings)
    if capped:
        warnings.append("A category risk is critical: the overall score was capped.")
    if system is not None and system.attachment == AttachmentMethod.OSSEOINTEGRATED:
        warnings.append("Not modeled for bone-anchored arms: skin penetration site, infection and implant loosening. "
                        "The score overstates this option.")
    if confidence == "low":
        warnings.append("Most model constants are placeholders (low evidence confidence): use the score for relative "
                        "comparison only, and calibrate before drawing conclusions.")
    warnings = list(dict.fromkeys(warnings))

    return CompatibilityResult(
        score=score, grade=grade, rating=rating,
        category_risks=risks,
        category_scores={k: 100.0 * (1.0 - v) for k, v in risks.items()},
        weights=weights, contribution_share=shares, limiting_factor=limiting,
        critical_cap_applied=capped,
        checks=literature_checks(res),
        recommendations=recommend(res, risks, system),
        evidence=evidence, confidence=confidence,
        warnings=warnings, notes=list(NOTES),
    )


# ----------------------------------------------------------------------------
# Pipelines
# ----------------------------------------------------------------------------
def assess_system(limb: ResidualLimb, system: ProstheticSystem, motion: MotionProfile,
                ambient_c: float = 22.0, activity: Optional[np.ndarray] = None,
                couple_volume: bool = True, include_bone: bool = True,
                dt_thermal_s: float = 2.0) -> Tuple[CompatibilityResult, BiologicalResult]:
    """Run the full pipeline (prosthetic -> biomechanics -> biological) and assess the result."""
    socket = system.socket_fit(limb)
    load = system.load_profile(limb, motion)
    bone = system.bone_scenario(motion, limb) if include_bone else None
    res = evaluate(limb, socket, load, ambient_c=ambient_c, activity=activity,
                dt_thermal_s=dt_thermal_s, couple_volume=couple_volume, bone=bone)
    return assess(res, system), res


def compare(results: Dict[str, BiologicalResult],
            systems: Optional[Dict[str, ProstheticSystem]] = None) -> List[dict]:
    """Rank named biological results by compatibility score (best first)."""
    rows = []
    for name, res in results.items():
        a = assess(res, systems.get(name) if systems else None)
        rows.append({
            "name": name, "score": round(a.score, 1), "grade": a.grade,
            "limiting_factor": a.limiting_factor,
            "categories": sorted(a.category_risks),
            "category_risks": {k: round(v, 3) for k, v in a.category_risks.items()},
        })
    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows


def rank_attachments(limb: ResidualLimb, arm: ProstheticArm, motion: MotionProfile,
                    methods: Optional[Iterable[AttachmentMethod]] = None, liner: str = "silicone",
                    sock_plies: int = 0, hotspots: Optional[tuple] = None,
                    ambient_c: float = 22.0, couple_volume: bool = True) -> List[dict]:
    """
    Evaluate each attachment method for the same limb, arm and motion, and rank them.
    NOTE: only the bone-anchored option has a bone_health category, so weights are renormalized
    differently for it: its comparison with socket-only methods is approximate.
    """
    chosen = list(methods) if methods else list(AttachmentMethod)
    hot = pr_mod.default_transradial_hotspots() if hotspots is None else hotspots
    results, systems = {}, {}
    for m in chosen:
        system = ProstheticSystem(arm=arm, attachment=m, liner=pr_mod.LINERS[liner],
                                sock_plies=sock_plies, hotspots=hot)
        _, res = assess_system(limb, system, motion, ambient_c=ambient_c, couple_volume=couple_volume)
        results[m.value], systems[m.value] = res, system
    return compare(results, systems)


if __name__ == "__main__":
    import json
    from simulation.anatomy import default_transradial_limb
    from simulation.prosthetic import default_myoelectric_transradial_arm

    limb = default_transradial_limb()
    arm = default_myoelectric_transradial_arm()
    motion = MotionProfile.from_segments([(60, 10, 0.0), (60, 90, 0.5), (60, 45, 0.0)] * 2, dt_s=0.2, ramp_s=1.0)

    system = ProstheticSystem(arm=arm, attachment=AttachmentMethod.PIN_LOCK, liner=pr_mod.LINERS["silicone"],
                            hotspots=pr_mod.default_transradial_hotspots())
    result, _ = assess_system(limb, system, motion)
    print(json.dumps(result.summary(), indent=2))
    for rec in result.recommendations:
        print(f"[{rec['priority']}] {rec['category']}: {rec['action']}")

    print("\nAttachment ranking:")
    for row in rank_attachments(limb, arm, motion):
        print(f"{row['name']:16s} score={row['score']:5.1f} grade={row['grade']} limiting={row['limiting_factor']}")