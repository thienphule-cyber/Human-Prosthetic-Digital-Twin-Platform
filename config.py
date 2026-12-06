"""
config.py
Central configuration for the Human-Prosthetic Digital Twin.

Every physical constant is a `Param` carrying its unit, source and a reliability status:
- LITERATURE : value found in a published source during the literature search
- BACKGROUND : standard textbook value from prior knowledge; VERIFY before relying on it
- ASSUMED    : placeholder chosen by the developer; MUST be calibrated or replaced

All values are SI (Pa, m, s, kg, W, K/degC) unless the unit field says otherwise.
NOTE: most published data come from LOWER-limb (transtibial) studies. Transfer to the
upper limb (transradial/transhumeral) is an assumption and must be validated.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict


class Status(str, Enum):
    LITERATURE = "literature"
    BACKGROUND = "background"
    ASSUMED = "assumed"


@dataclass(frozen=True)
class Param:
    value: float
    unit: str
    source: str
    status: Status


def lit(value: float, unit: str, source: str) -> Param:
    return Param(value, unit, source, Status.LITERATURE)


def bg(value: float, unit: str, source: str = "textbook / prior knowledge - verify") -> Param:
    return Param(value, unit, source, Status.BACKGROUND)


def asm(value: float, unit: str, source: str = "developer placeholder - calibrate") -> Param:
    return Param(value, unit, source, Status.ASSUMED)


# ----------------------------------------------------------------------------
# Unit helpers
# ----------------------------------------------------------------------------
MMHG_TO_PA = 133.322
KPA = 1.0e3
MPA = 1.0e6

# ----------------------------------------------------------------------------
# 1. Interface mechanics (limb-socket) - used by biomechanics.py / biological.py
# ----------------------------------------------------------------------------
INTERFACE_PRESSURE_MIN = lit(0.5 * KPA, "Pa", "Reported residual limb-socket pressure range, PMC8671271")
INTERFACE_PRESSURE_MAX = lit(125.0 * KPA, "Pa", "Reported residual limb-socket pressure range, PMC8671271")
INTERFACE_SHEAR_MIN = lit(1.0 * KPA, "Pa", "Reported interface shear range, PMC8671271")
INTERFACE_SHEAR_MAX = lit(52.0 * KPA, "Pa", "Reported interface shear range, PMC8671271")

# Guideline threshold proposed from pressure-sore detection in a transtibial cohort
PRESSURE_SAFE_GUIDELINE = lit(100.0 * KPA, "Pa", "Bruton, UCT thesis (residual limb evaluation system)")

# FE validation targets (peak values from a validated socket FE model)
FE_VALIDATION_PEAK_PRESSURE = lit(98.0 * KPA, "Pa", "PMC5999538 (FE limb-socket model)")
FE_VALIDATION_PEAK_SHEAR = lit(50.0 * KPA, "Pa", "PMC5999538 (FE limb-socket model)")

# Capillary closing pressure (~32 mmHg). NOT retrieved in the search -> verify the original source.
CAPILLARY_CLOSING_PRESSURE = bg(32.0 * MMHG_TO_PA, "Pa", "Landis-type value (~32 mmHg) - verify")

# ----------------------------------------------------------------------------
# 2. Soft-tissue viscoelasticity (large-strain, nonlinear, time dependent)
# ----------------------------------------------------------------------------
# Values as reported by Sengeh et al. 2016 (arXiv:1602.08956): inverse FEA of in-vivo indentation,
# 2nd-order Ogden hyperelasticity + quasi-linear viscoelasticity (QLV).
# The abstract reports only c, m, gamma, tau per tissue. Confirm their exact meaning
# (Ogden/QLV conventions) in the full text before using them in a constitutive law.
VISCOELASTIC: Dict[str, Dict[str, Param]] = {
    "skin_adipose": {
        "c": lit(5.22 * KPA, "Pa", "Sengeh 2016, arXiv:1602.08956"),
        "m": lit(4.79, "-", "Sengeh 2016, arXiv:1602.08956"),
        "gamma": lit(3.57 * MPA, "Pa", "Sengeh 2016, arXiv:1602.08956"),
        "tau": lit(0.32, "s", "Sengeh 2016, arXiv:1602.08956"),
    },
    "muscle": {
        "c": lit(5.20 * KPA, "Pa", "Sengeh 2016, arXiv:1602.08956"),
        "m": lit(4.78, "-", "Sengeh 2016, arXiv:1602.08956"),
        "gamma": lit(3.47 * MPA, "Pa", "Sengeh 2016, arXiv:1602.08956"),
        "tau": lit(0.34, "s", "Sengeh 2016, arXiv:1602.08956"),
    },
}
# Tonuk & Silver-Thorn 2004: a two-term Prony series explains >90% of indentation data,
# but coefficients vary with test site and subject -> keep them per-subject calibratable.
VISCOELASTIC_SUBJECT_VARIABILITY_NOTE = "Coefficients vary by site and person (Tonuk & Silver-Thorn 2004)."

# ----------------------------------------------------------------------------
# 3. Tissue property table (small-strain / thermal), indexed by tissue name
# ----------------------------------------------------------------------------
# Keys: density [kg/m3], youngs_modulus [Pa] (bone modulus is derived from density, see below),
#       poisson [-], k [W/m/K], cp [J/kg/K], perfusion [1/s], q_met [W/m3]
TISSUES: Dict[str, Dict[str, Param]] = {
    "skin": {
        "density": bg(1109.0, "kg/m3"),
        "youngs_modulus": asm(60.0 * KPA, "Pa"),
        "poisson": asm(0.48, "-"),
        "k": bg(0.37, "W/m/K"),
        "cp": bg(3391.0, "J/kg/K"),
        "perfusion": asm(2.0e-3, "1/s"),
        "q_met": asm(368.0, "W/m3"),
    },
    "fat": {
        "density": bg(911.0, "kg/m3"),
        "youngs_modulus": asm(25.0 * KPA, "Pa"),
        "poisson": asm(0.49, "-"),
        "k": bg(0.21, "W/m/K"),
        "cp": bg(2348.0, "J/kg/K"),
        "perfusion": asm(5.0e-4, "1/s"),
        "q_met": asm(58.0, "W/m3"),
    },
    "muscle": {
        "density": bg(1090.0, "kg/m3"),
        "youngs_modulus": asm(40.0 * KPA, "Pa"),
        "poisson": asm(0.49, "-"),
        "k": bg(0.49, "W/m/K"),
        "cp": bg(3421.0, "J/kg/K"),
        "perfusion": asm(5.0e-4, "1/s"),
        "q_met": asm(684.0, "W/m3"),
    },
    "bone": {
        "density": bg(1900.0, "kg/m3"),
        "youngs_modulus": asm(17.0e9, "Pa", "overridden by Carter-Hayes from apparent density"),
        "poisson": bg(0.30, "-"),
        "k": bg(0.32, "W/m/K"),
        "cp": bg(1313.0, "J/kg/K"),
        "perfusion": asm(0.0, "1/s"),
        "q_met": asm(0.0, "W/m3"),
    },
}

# Maps anatomical layer -> viscoelastic parameter set
VISCOELASTIC_MAP = {"skin": "skin_adipose", "fat": "skin_adipose", "muscle": "muscle"}

# ----------------------------------------------------------------------------
# 4. Thermal (socket / liner / blood) - used by biological.py
# ----------------------------------------------------------------------------
LINER_CONDUCTIVITY_PU = lit(0.19, "W/m/K", "Mathur et al., polyurethane liner (Glasgow eprints 197286)")
SOCKET_CONDUCTIVITY_THERMOSET = lit(0.14, "W/m/K", "Mathur et al., thermoset socket (Glasgow eprints 197286)")
LINER_THERMAL_TIME_CONSTANT_PU_5MM = lit(3.1 * 60.0, "s", "Mathur et al., PU liner 5 mm (3.1 min)")
THERMAL_MODEL_VALIDATION_TOLERANCE = lit(0.3, "degC", "Peery et al. 2006, FE thermal model vs 5 subjects")

BLOOD_DENSITY = bg(1060.0, "kg/m3")
BLOOD_SPECIFIC_HEAT = bg(3770.0, "J/kg/K")
ARTERIAL_TEMPERATURE = bg(37.0, "degC")
AMBIENT_TEMPERATURE_DEFAULT = asm(22.0, "degC")
SKIN_TEMPERATURE_WARNING = asm(35.0, "degC")

# ----------------------------------------------------------------------------
# 5. Friction / blister risk - used by biological.py
# ----------------------------------------------------------------------------
# Literature: blisters come from repetitive shear deformation (not surface rubbing);
# humidity raises skin friction; the shear threshold for inflammatory response (IL-1a)
# exists but differs between individuals. Numeric values below are placeholders.
FRICTION_COEFFICIENT_DRY = asm(0.40, "-", "placeholder skin-silicone liner COF")
FRICTION_HUMIDITY_GAIN = asm(0.50, "-", "placeholder: fractional COF increase at 100% RH")
BLISTER_SHEAR_THRESHOLD = asm(10.0 * KPA, "Pa", "placeholder; person-specific per literature")
BLISTER_CYCLES_REFERENCE = asm(5.0e3, "cycles", "placeholder repetition count")

# ----------------------------------------------------------------------------
# 6. Bone adaptation (Wolff's law) - used by biological.py
# ----------------------------------------------------------------------------
# Carter & Hayes relation as used in van Lenthe/Huiskes models: E[MPa] = 3790 * rho[g/cm3]^3
BONE_MODULUS_COEFF_MPA = lit(3790.0, "MPa", "Carter & Hayes via van Lenthe, de Waal Malefijt, Huiskes")
BONE_MODULUS_EXPONENT = lit(3.0, "-", "Carter & Hayes via van Lenthe, de Waal Malefijt, Huiskes")
BONE_DENSITY_MIN = bg(0.01, "g/cm3")
BONE_DENSITY_MAX = bg(1.73, "g/cm3")
BONE_DENSITY_DEFAULT = bg(1.73, "g/cm3", "cortical-like apparent density - verify")
# Remodeling rule (Huiskes 1987): dM/dt = f * (U - k*U0), SED-driven with a "lazy zone".
BONE_REMODEL_RATE = asm(1.0, "g/cm3 per (J/g) per day")
BONE_LAZY_ZONE_HALF_WIDTH = asm(0.35, "-")

# ----------------------------------------------------------------------------
# 7. Residual limb volume fluctuation
# ----------------------------------------------------------------------------
# Literature: even mature limbs fluctuate daily; loss depends on pressure AND time under
# pressure; adding socks can raise interstitial pressure and cause further loss.
VOLUME_DAILY_FLUCTUATION = asm(0.04, "fraction", "placeholder; varies widely between people")
VOLUME_LOSS_TIME_CONSTANT = asm(4.0 * 3600.0, "s", "placeholder")
VOLUME_RECOVERY_TIME_CONSTANT = asm(2.0 * 3600.0, "s", "placeholder")

# ----------------------------------------------------------------------------
# 8. Simulation numerics
# ----------------------------------------------------------------------------
DEFAULT_TIME_STEP = asm(1.0, "s")
DEFAULT_WEAR_DURATION = asm(8.0 * 3600.0, "s")


# ----------------------------------------------------------------------------
# Provenance utilities
# ----------------------------------------------------------------------------
def _walk(prefix: str, obj):
    if isinstance(obj, Param):
        yield prefix, obj
    elif isinstance(obj, dict):
        for key, val in obj.items():
            yield from _walk(f"{prefix}.{key}" if prefix else key, val)


def all_params() -> Dict[str, Param]:
    """Return every Param defined in this module, keyed by dotted name."""
    out: Dict[str, Param] = {}
    for name, obj in list(globals().items()):
        if name.isupper():
            out.update(dict(_walk(name, obj)))
    return out


def provenance_report(status: Status | None = None) -> str:
    """Human-readable table of parameters, optionally filtered by status."""
    lines = []
    for name, p in sorted(all_params().items()):
        if status is None or p.status == status:
            lines.append(f"[{p.status.value:10s}] {name} = {p.value:g} {p.unit}  <- {p.source}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(provenance_report(Status.ASSUMED))