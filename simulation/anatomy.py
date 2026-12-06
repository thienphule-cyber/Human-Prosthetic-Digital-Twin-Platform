"""
simulation/anatomy.py
Anatomical model of a residual limb as concentric cylindrical layers
(bone core -> muscle -> fat -> skin) with per-tissue properties.

This module only describes geometry and material properties.
Mechanics, thermal and biological responses are computed in the other modules.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List

import numpy as np

import config as cfg

LAYER_ORDER = ("bone", "muscle", "fat", "skin")  # inner -> outer


@dataclass(frozen=True)
class TissueProps:
    name: str
    density: float          # kg/m3
    youngs_modulus: float   # Pa (small-strain, placeholder for soft tissue)
    poisson: float          # -
    k: float                # W/m/K
    cp: float               # J/kg/K
    perfusion: float        # 1/s (blood perfusion rate, Pennes)
    q_met: float            # W/m3 (metabolic heat)
    viscoelastic: Dict[str, float] | None = None  # c, m, gamma, tau (SI) if available


def bone_modulus_from_density(rho_g_cm3: float) -> float:
    """Carter-Hayes: E[MPa] = 3790 * rho^3 (rho in g/cm3). Returns Pa."""
    rho = float(np.clip(rho_g_cm3, cfg.BONE_DENSITY_MIN.value, cfg.BONE_DENSITY_MAX.value))
    return cfg.BONE_MODULUS_COEFF_MPA.value * (rho ** cfg.BONE_MODULUS_EXPONENT.value) * cfg.MPA


def get_tissue(name: str, bone_density_g_cm3: float | None = None) -> TissueProps:
    """Build TissueProps for a layer name from config."""
    if name not in cfg.TISSUES:
        raise KeyError(f"Unknown tissue '{name}'. Valid: {list(cfg.TISSUES)}")
    t = cfg.TISSUES[name]

    youngs = t["youngs_modulus"].value
    if name == "bone":
        rho = cfg.BONE_DENSITY_DEFAULT.value if bone_density_g_cm3 is None else bone_density_g_cm3
        youngs = bone_modulus_from_density(rho)

    visco = None
    set_name = cfg.VISCOELASTIC_MAP.get(name)
    if set_name:
        visco = {key: p.value for key, p in cfg.VISCOELASTIC[set_name].items()}

    return TissueProps(
        name=name,
        density=t["density"].value,
        youngs_modulus=youngs,
        poisson=t["poisson"].value,
        k=t["k"].value,
        cp=t["cp"].value,
        perfusion=t["perfusion"].value,
        q_met=t["q_met"].value,
        viscoelastic=visco,
    )


@dataclass(frozen=True)
class Layer:
    tissue: str
    thickness_m: float  # for "bone" this is the core RADIUS


@dataclass
class ResidualLimb:
    """Concentric-cylinder residual limb. Layers are ordered inner -> outer."""
    length_m: float
    layers: List[Layer]
    bone_apparent_density_g_cm3: float = field(default_factory=lambda: cfg.BONE_DENSITY_DEFAULT.value)
    osseointegrated: bool = False

    def __post_init__(self) -> None:
        self.validate()

    # ---------------------------------------------------------------- validation
    def validate(self) -> None:
        if self.length_m <= 0:
            raise ValueError("length_m must be > 0")
        names = [l.tissue for l in self.layers]
        if tuple(names) != LAYER_ORDER:
            raise ValueError(f"layers must be exactly {LAYER_ORDER} (inner -> outer), got {tuple(names)}")
        if any(l.thickness_m <= 0 for l in self.layers):
            raise ValueError("all layer thicknesses must be > 0")
        if not (cfg.BONE_DENSITY_MIN.value <= self.bone_apparent_density_g_cm3 <= cfg.BONE_DENSITY_MAX.value):
            raise ValueError("bone_apparent_density_g_cm3 outside allowed range")

    # ---------------------------------------------------------------- geometry
    def outer_radii(self) -> np.ndarray:
        """Outer radius of each layer [m], inner -> outer."""
        return np.cumsum([l.thickness_m for l in self.layers])

    def inner_radii(self) -> np.ndarray:
        outer = self.outer_radii()
        inner = np.empty_like(outer)
        inner[0] = 0.0
        inner[1:] = outer[:-1]
        return inner

    @property
    def outer_radius_m(self) -> float:
        return float(self.outer_radii()[-1])

    @property
    def bone_radius_m(self) -> float:
        return float(self.outer_radii()[0])

    @property
    def interface_area_m2(self) -> float:
        """Lateral skin surface area facing the socket liner."""
        return 2.0 * math.pi * self.outer_radius_m * self.length_m

    def layer_volumes_m3(self) -> Dict[str, float]:
        ro, ri = self.outer_radii(), self.inner_radii()
        vols = math.pi * self.length_m * (ro ** 2 - ri ** 2)
        return {l.tissue: float(v) for l, v in zip(self.layers, vols)}

    @property
    def total_volume_m3(self) -> float:
        return float(sum(self.layer_volumes_m3().values()))

    @property
    def soft_tissue_volume_m3(self) -> float:
        v = self.layer_volumes_m3()
        return float(v["muscle"] + v["fat"] + v["skin"])

    # ---------------------------------------------------------------- properties
    def tissue(self, name: str) -> TissueProps:
        return get_tissue(name, self.bone_apparent_density_g_cm3)

    def mass_kg(self) -> float:
        return float(sum(self.tissue(n).density * v for n, v in self.layer_volumes_m3().items()))

    def effective_radial_modulus_pa(self) -> float:
        """Crude series (harmonic) estimate of the soft-tissue radial stiffness. Not a FE result."""
        soft = [l for l in self.layers if l.tissue != "bone"]
        total_t = sum(l.thickness_m for l in soft)
        compliance = sum(l.thickness_m / self.tissue(l.tissue).youngs_modulus for l in soft)
        return float(total_t / compliance)

    def radial_thermal_resistance_k_per_w(self) -> float:
        """Conductive resistance from bone surface to skin surface (cylindrical shells), K/W."""
        ro, ri = self.outer_radii(), self.inner_radii()
        r_total = 0.0
        for layer, r_in, r_out in zip(self.layers, ri, ro):
            if layer.tissue == "bone":
                continue
            k = self.tissue(layer.tissue).k
            r_total += math.log(r_out / r_in) / (2.0 * math.pi * k * self.length_m)
        return r_total

    # ---------------------------------------------------------------- volume change
    def with_soft_tissue_volume_change(self, fraction: float) -> "ResidualLimb":
        """
        Return a new limb whose soft-tissue volume changed by `fraction`
        (e.g. -0.04 = 4% volume loss). Bone is unchanged; soft layers scale uniformly.
        """
        if fraction <= -1.0:
            raise ValueError("fraction must be > -1")
        r_bone = self.bone_radius_m
        r_out = self.outer_radius_m
        r_out_new = math.sqrt(r_bone ** 2 + (1.0 + fraction) * (r_out ** 2 - r_bone ** 2))
        scale = (r_out_new - r_bone) / (r_out - r_bone)
        new_layers = [
            l if l.tissue == "bone" else Layer(l.tissue, l.thickness_m * scale) for l in self.layers
        ]
        return ResidualLimb(
            length_m=self.length_m,
            layers=new_layers,
            bone_apparent_density_g_cm3=self.bone_apparent_density_g_cm3,
            osseointegrated=self.osseointegrated,
        )

    def with_bone_density(self, rho_g_cm3: float) -> "ResidualLimb":
        """Return a copy with updated bone density (used by the bone-remodeling model)."""
        return ResidualLimb(self.length_m, list(self.layers), rho_g_cm3, self.osseointegrated)

    # ---------------------------------------------------------------- (de)serialization
    @classmethod
    def from_dict(cls, data: dict) -> "ResidualLimb":
        """Build from a flat dict (e.g. the JSON body sent by the frontend). Missing keys use defaults."""
        d = {**DEFAULT_TRANSRADIAL_INPUT, **data}
        layers = [
            Layer("bone", float(d["bone_radius_m"])),
            Layer("muscle", float(d["muscle_thickness_m"])),
            Layer("fat", float(d["fat_thickness_m"])),
            Layer("skin", float(d["skin_thickness_m"])),
        ]
        return cls(
            length_m=float(d["length_m"]),
            layers=layers,
            bone_apparent_density_g_cm3=float(d["bone_apparent_density_g_cm3"]),
            osseointegrated=bool(d["osseointegrated"]),
        )

    def to_dict(self) -> dict:
        t = {l.tissue: l.thickness_m for l in self.layers}
        return {
            "length_m": self.length_m,
            "bone_radius_m": t["bone"],
            "muscle_thickness_m": t["muscle"],
            "fat_thickness_m": t["fat"],
            "skin_thickness_m": t["skin"],
            "bone_apparent_density_g_cm3": self.bone_apparent_density_g_cm3,
            "osseointegrated": self.osseointegrated,
        }

    def summary(self) -> dict:
        """Derived quantities for the dashboard."""
        return {
            "outer_radius_mm": self.outer_radius_m * 1e3,
            "interface_area_cm2": self.interface_area_m2 * 1e4,
            "total_volume_ml": self.total_volume_m3 * 1e6,
            "soft_tissue_volume_ml": self.soft_tissue_volume_m3 * 1e6,
            "mass_kg": self.mass_kg(),
            "effective_radial_modulus_kpa": self.effective_radial_modulus_pa() / 1e3,
            "radial_thermal_resistance_k_per_w": self.radial_thermal_resistance_k_per_w(),
            "bone_modulus_gpa": self.tissue("bone").youngs_modulus / 1e9,
        }


# Default transradial (forearm) residual limb. ALL geometry values are ASSUMED placeholders:
# replace with subject-specific measurements (MRI/CT/3D scan) whenever available.
DEFAULT_TRANSRADIAL_INPUT = {
    "length_m": 0.15,
    "bone_radius_m": 0.010,
    "muscle_thickness_m": 0.020,
    "fat_thickness_m": 0.005,
    "skin_thickness_m": 0.002,
    "bone_apparent_density_g_cm3": cfg.BONE_DENSITY_DEFAULT.value,
    "osseointegrated": False,
}


def default_transradial_limb() -> ResidualLimb:
    return ResidualLimb.from_dict({})


if __name__ == "__main__":
    limb = default_transradial_limb()
    print("Baseline:", limb.summary())
    shrunk = limb.with_soft_tissue_volume_change(-0.04)
    print("After -4% soft-tissue volume:", shrunk.summary())