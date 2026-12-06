"""
simulation/biomechanics.py
First-order biomechanics of the residual limb <-> socket interface.

What it computes (per time step, on a (theta, z) grid on the limb surface):
    1. Fit preload pressure  : radial interference between limb and socket, passed through a
                            two-term Prony (viscoelastic) relaxation of the soft tissue,
                            in series with an elastic liner.            [Tonuk & Silver-Thorn 2004;
                                                                        Sengeh et al. 2016 (tau)]
    2. Load-induced pressure : bending moment from the payload resisted by a two-point (proximal /
                            distal) pressure couple. Winkler-foundation statics give
                                dp(theta, z) = 6 M / (pi R L^2) * (2z/L) * cos(theta),
                            independent of tissue stiffness. Moment equilibrium is re-solved if
                            parts of the interface lose contact.
    3. Interface shear       : axial load / interface area, capped locally by Coulomb friction
                             mu * p (humidity raises mu).  [skin friction / blister literature]
    4. Tissue metrics        : quasi-static muscle strain (p / E_muscle), strain rate, superficial
                            shear strain, shear-cycle count, and time-above-threshold maps
                            that biological.py uses for ischemia / ulcer / blister models.

Sign / geometry conventions:
theta = 0 is the direction in which the bending moment compresses the limb (for M > 0).
z is measured along the limb axis from mid-length (z in [-L/2, +L/2]).

LIMITATIONS (read before trusting numbers):
- Linear, small-strain tissue law. The nonlinear Ogden/QLV parameters (Sengeh 2016) are NOT
    used directly because their exact convention must be confirmed in the full paper.
- Prony weights, slow time constant, liner properties, confinement factor and all soft-tissue
    stiffnesses are ASSUMED placeholders (see config.py provenance). Calibrate per subject.
- Most literature is lower-limb (transtibial); upper-limb transfer is an assumption.
- Axisymmetric preload; local geometry (bony prominences) enters only through `Hotspot`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

import config as cfg
from simulation.anatomy import ResidualLimb

# ----------------------------------------------------------------------------
# Module-level parameters (all ASSUMED unless stated). Move to config.py if preferred.
# ----------------------------------------------------------------------------
PRONY_G_FAST = cfg.asm(0.35, "-", "placeholder weight of the fast relaxation term")
PRONY_G_SLOW = cfg.asm(0.25, "-", "placeholder weight of the slow relaxation term")
PRONY_TAU_FAST = cfg.Param(
    cfg.VISCOELASTIC["muscle"]["tau"].value, "s",
    "Sengeh 2016 muscle tau; convention unverified - confirm in the full text",
    cfg.Status.ASSUMED,
)
PRONY_TAU_SLOW = cfg.asm(60.0, "s", "placeholder long-term relaxation time")
CONFINEMENT_FACTOR = cfg.asm(1.0, "-", "multiplier on effective radial modulus (>1 = laterally confined tissue)")
LINER_THICKNESS = cfg.asm(0.003, "m", "placeholder elastomeric liner thickness")
LINER_MODULUS = cfg.asm(0.5 * cfg.MPA, "Pa", "placeholder elastomeric liner modulus")
DEFAULT_INTERFERENCE = cfg.asm(0.003, "m", "placeholder radial interference at donning")
GRID_N_THETA = 24
GRID_N_Z = 9
_EPS_PA = 1.0  # pressures below 1 Pa are treated as "no contact"


# ----------------------------------------------------------------------------
# Inputs
# ----------------------------------------------------------------------------
@dataclass(frozen=True)
class Hotspot:
    """Gaussian pressure multiplier representing a bony prominence / thin-tissue site."""
    theta_rad: float
    z_frac: float            # position along the limb, -1 (one end) .. +1 (other end)
    factor: float            # pressure multiplier at the centre (>1 = hotspot)
    width_theta_rad: float = 0.5
    width_z_frac: float = 0.3


@dataclass
class SocketFit:
    """
    inner_radius_m : radius of the UNLOADED liner inner surface. The radial interference
                    (limb outer radius - inner_radius_m) is shared by tissue and liner.
    """
    inner_radius_m: float
    contact_length_m: float
    liner_thickness_m: float = LINER_THICKNESS.value
    liner_modulus_pa: float = LINER_MODULUS.value
    suspension_share: float = 0.0     # fraction of axial load carried by mechanical suspension (pin, harness)
    hotspots: tuple[Hotspot, ...] = ()

    def __post_init__(self) -> None:
        if self.inner_radius_m <= 0 or self.contact_length_m <= 0:
            raise ValueError("inner_radius_m and contact_length_m must be > 0")
        if self.liner_thickness_m < 0 or self.liner_modulus_pa <= 0:
            raise ValueError("liner thickness must be >= 0 and liner modulus > 0")
        if not 0.0 <= self.suspension_share <= 1.0:
            raise ValueError("suspension_share must be in [0, 1]")

    @classmethod
    def from_interference(
        cls,
        limb: ResidualLimb,
        interference_m: float = DEFAULT_INTERFERENCE.value,
        **kwargs,
    ) -> "SocketFit":
        return cls(
            inner_radius_m=limb.outer_radius_m - interference_m,
            contact_length_m=limb.length_m,
            **kwargs,
        )


@dataclass
class LoadProfile:
    """Time histories driving the simulation (all arrays share the same length)."""
    time_s: np.ndarray
    axial_force_n: np.ndarray          # force pulling the socket off the limb (magnitude used)
    bending_moment_nm: np.ndarray      # signed moment at the socket from payload / arm weight
    relative_humidity: np.ndarray | None = None   # 0..1 inside the socket
    volume_change: np.ndarray | None = None       # soft-tissue volume fraction change, e.g. -0.04

    def __post_init__(self) -> None:
        self.time_s = np.asarray(self.time_s, dtype=float)
        self.axial_force_n = np.asarray(self.axial_force_n, dtype=float)
        self.bending_moment_nm = np.asarray(self.bending_moment_nm, dtype=float)
        n = self.time_s.size
        if n < 2:
            raise ValueError("need at least 2 time points")
        if np.any(np.diff(self.time_s) <= 0):
            raise ValueError("time_s must be strictly increasing")
        self.relative_humidity = (
            np.full(n, 0.4) if self.relative_humidity is None
            else np.clip(np.asarray(self.relative_humidity, dtype=float), 0.0, 1.0)
        )
        self.volume_change = (
            np.zeros(n) if self.volume_change is None else np.asarray(self.volume_change, dtype=float)
        )
        for name in ("axial_force_n", "bending_moment_nm", "relative_humidity", "volume_change"):
            if getattr(self, name).shape != (n,):
                raise ValueError(f"{name} must have shape ({n},)")
        if np.any(self.volume_change <= -1.0):
            raise ValueError("volume_change must be > -1")

    @classmethod
    def constant(cls, duration_s: float, dt_s: float, axial_n: float, moment_nm: float,
                relative_humidity: float = 0.4) -> "LoadProfile":
        t = np.arange(0.0, duration_s + 1e-9, dt_s)
        return cls(t, np.full_like(t, axial_n), np.full_like(t, moment_nm), np.full_like(t, relative_humidity))

    @classmethod
    def cyclic(cls, duration_s: float, dt_s: float, axial_mean_n: float, axial_amp_n: float,
            moment_mean_nm: float, moment_amp_nm: float, freq_hz: float,
            relative_humidity: float = 0.4, volume_change: np.ndarray | None = None) -> "LoadProfile":
        """Sinusoidal loading. Use dt_s <= 1 / (10 * freq_hz) to resolve the cycle."""
        t = np.arange(0.0, duration_s + 1e-9, dt_s)
        w = np.sin(2.0 * math.pi * freq_hz * t)
        return cls(t, axial_mean_n + axial_amp_n * w, moment_mean_nm + moment_amp_nm * w,
                np.full_like(t, relative_humidity), volume_change)


# ----------------------------------------------------------------------------
# Outputs
# ----------------------------------------------------------------------------
@dataclass
class BiomechanicsResult:
    time_s: np.ndarray
    preload_pressure_pa: np.ndarray
    pressure_mean_pa: np.ndarray
    pressure_peak_pa: np.ndarray
    shear_mean_pa: np.ndarray
    shear_peak_pa: np.ndarray
    slip_ratio: np.ndarray               # 1 - (transmitted / applied axial load); >0 means pistoning
    contact_loss_fraction: np.ndarray
    muscle_strain_peak: np.ndarray       # quasi-static estimate p_peak / E_muscle
    shear_strain_peak: np.ndarray        # tau_peak / G_effective (superficial)
    friction_coefficient: np.ndarray
    theta_rad: np.ndarray
    z_m: np.ndarray
    peak_pressure_map_pa: np.ndarray     # (n_theta, n_z)
    final_pressure_map_pa: np.ndarray
    pressure_time_integral_pa_s: np.ndarray
    time_above_capillary_s: np.ndarray   # time spent above capillary closing pressure
    time_above_guideline_s: np.ndarray   # time spent above the 100 kPa guideline
    shear_cycles: int
    peak_strain_rate_per_s: float
    equilibrium_error: float
    warnings: list[str]

    def peak_site(self) -> dict:
        i, j = np.unravel_index(int(np.argmax(self.peak_pressure_map_pa)), self.peak_pressure_map_pa.shape)
        return {
            "theta_deg": float(np.degrees(self.theta_rad[i])),
            "z_mm": float(self.z_m[j] * 1e3),
            "pressure_kpa": float(self.peak_pressure_map_pa[i, j] / 1e3),
        }

    def summary(self) -> dict:
        return {
            "peak_pressure_kpa": float(self.pressure_peak_pa.max() / 1e3),
            "mean_pressure_kpa_max": float(self.pressure_mean_pa.max() / 1e3),
            "preload_start_kpa": float(self.preload_pressure_pa[0] / 1e3),
            "preload_end_kpa": float(self.preload_pressure_pa[-1] / 1e3),
            "peak_shear_kpa": float(self.shear_peak_pa.max() / 1e3),
            "max_slip_ratio": float(self.slip_ratio.max()),
            "max_contact_loss_fraction": float(self.contact_loss_fraction.max()),
            "peak_muscle_strain": float(self.muscle_strain_peak.max()),
            "peak_strain_rate_per_s": self.peak_strain_rate_per_s,
            "peak_shear_strain": float(self.shear_strain_peak.max()),
            "shear_cycles": self.shear_cycles,
            "max_time_above_capillary_min": float(self.time_above_capillary_s.max() / 60.0),
            "peak_site": self.peak_site(),
            "equilibrium_error": self.equilibrium_error,
            "warnings": list(self.warnings),
        }

    def to_dict(self, max_points: int = 500) -> dict:
        """JSON-friendly output for the frontend (time series downsampled, pressures in kPa)."""
        n = self.time_s.size
        idx = np.unique(np.linspace(0, n - 1, min(n, max_points)).astype(int))
        k = 1.0e3
        return {
            "time_s": self.time_s[idx].tolist(),
            "preload_pressure_kpa": (self.preload_pressure_pa[idx] / k).tolist(),
            "pressure_mean_kpa": (self.pressure_mean_pa[idx] / k).tolist(),
            "pressure_peak_kpa": (self.pressure_peak_pa[idx] / k).tolist(),
            "shear_mean_kpa": (self.shear_mean_pa[idx] / k).tolist(),
            "shear_peak_kpa": (self.shear_peak_pa[idx] / k).tolist(),
            "slip_ratio": self.slip_ratio[idx].tolist(),
            "contact_loss_fraction": self.contact_loss_fraction[idx].tolist(),
            "muscle_strain_peak": self.muscle_strain_peak[idx].tolist(),
            "shear_strain_peak": self.shear_strain_peak[idx].tolist(),
            "friction_coefficient": self.friction_coefficient[idx].tolist(),
            "theta_deg": np.degrees(self.theta_rad).tolist(),
            "z_mm": (self.z_m * 1e3).tolist(),
            "peak_pressure_map_kpa": (self.peak_pressure_map_pa / k).tolist(),
            "final_pressure_map_kpa": (self.final_pressure_map_pa / k).tolist(),
            "time_above_capillary_s": self.time_above_capillary_s.tolist(),
            "summary": self.summary(),
        }


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def count_cycles(signal: np.ndarray, low_frac: float = 0.25, high_frac: float = 0.75) -> int:
    """Count load cycles with hysteresis (low -> high -> low thresholds as fractions of the range)."""
    x = np.asarray(signal, dtype=float)
    rng = float(x.max() - x.min())
    if rng <= 1e-12:
        return 0
    lo = x.min() + low_frac * rng
    hi = x.min() + high_frac * rng
    cycles, armed = 0, x[0] <= lo
    for v in x:
        if armed and v >= hi:
            cycles += 1
            armed = False
        elif (not armed) and v <= lo:
            armed = True
    return cycles


def _hotspot_multiplier(theta: np.ndarray, zf: np.ndarray, hotspots: Sequence[Hotspot]) -> np.ndarray:
    h = np.ones_like(theta)
    for hs in hotspots:
        dth = np.arctan2(np.sin(theta - hs.theta_rad), np.cos(theta - hs.theta_rad))
        g = np.exp(-(dth ** 2) / (2 * hs.width_theta_rad ** 2) - ((zf - hs.z_frac) ** 2) / (2 * hs.width_z_frac ** 2))
        h = h * (1.0 + (hs.factor - 1.0) * g)
    return h


def _preload_pressure(t: np.ndarray, u: np.ndarray, t_s: float, e_eff: float,
                    t_l: float, e_l: float, warnings: list[str]) -> np.ndarray:
    """
    Viscoelastic fit pressure p(t) for a prescribed radial closure u(t).
    Soft tissue: relaxation G(t) = g_inf + g1 exp(-t/tau1) + g2 exp(-t/tau2)  (two-term Prony),
    integrated exactly for piecewise-linear strain (recursive exponential update).
    Liner: elastic, in series with the tissue (closure u = eps*t_s + p*t_l/E_l).
    """
    g = np.array([PRONY_G_FAST.value, PRONY_G_SLOW.value])
    tau = np.array([PRONY_TAU_FAST.value, PRONY_TAU_SLOW.value])
    g_inf = 1.0 - g.sum()
    if g_inf <= 0:
        raise ValueError("Prony weights must sum to < 1")

    c = e_eff * t_l / e_l
    h = np.zeros(2)
    eps_prev = 0.0
    p = np.zeros(t.size)
    for n in range(t.size):
        dt = t[n] - t[n - 1] if n > 0 else t[1] - t[0]   # donning is ramped over the first step
        lam = np.exp(-dt / tau)
        kap = g * (tau / dt) * (1.0 - lam)
        a = g_inf + kap.sum()
        b = float(np.dot(lam, h) - eps_prev * kap.sum())
        eps = (u[n] - c * b) / (t_s + c * a)
        ratio = a * eps + b
        if ratio < 0.0:                                  # contact lost: tissue relaxes freely
            ratio, eps = 0.0, -b / a
        p[n] = e_eff * ratio
        h = lam * h + kap * (eps - eps_prev)
        eps_prev = eps
    if u[0] <= 0:
        warnings.append("No initial contact: limb radius <= socket inner radius (increase interference).")
    return p


# ----------------------------------------------------------------------------
# Main simulation
# ----------------------------------------------------------------------------
def simulate(limb: ResidualLimb, socket: SocketFit, load: LoadProfile,
            n_theta: int = GRID_N_THETA, n_z: int = GRID_N_Z, chunk: int = 1000) -> BiomechanicsResult:
    warnings: list[str] = [
        "Constants marked ASSUMED in config.py / biomechanics.py are placeholders; "
        "calibrate with subject data before drawing conclusions."
    ]
    t = load.time_s
    T = t.size

    # ---- limb / tissue properties
    r_b, r_o = limb.bone_radius_m, limb.outer_radius_m
    t_s = r_o - r_b
    e_eff = limb.effective_radial_modulus_pa() * CONFINEMENT_FACTOR.value
    muscle = limb.tissue("muscle")
    g_eff = e_eff / (2.0 * (1.0 + muscle.poisson))
    R, L = socket.inner_radius_m, socket.contact_length_m

    # ---- 1) viscoelastic fit preload (axisymmetric)
    r_out_t = np.sqrt(r_b ** 2 + (1.0 + load.volume_change) * (r_o ** 2 - r_b ** 2))
    u = r_out_t - R
    p_fit = _preload_pressure(t, u, t_s, e_eff, socket.liner_thickness_m, socket.liner_modulus_pa, warnings)

    # ---- grid and shape functions
    theta = (np.arange(n_theta) + 0.5) * 2.0 * math.pi / n_theta
    z = (np.arange(n_z) + 0.5) / n_z * L - 0.5 * L
    TH, Z = np.meshgrid(theta, z, indexing="ij")
    shape = (2.0 * Z / L) * np.cos(TH)
    lever = np.cos(TH) * Z
    d_area_r = R * (2.0 * math.pi / n_theta) * (L / n_z)       # R * dtheta * dz
    hot = _hotspot_multiplier(TH, 2.0 * Z / L, socket.hotspots)

    # ---- load-induced quantities
    amp = 6.0 * load.bending_moment_nm / (math.pi * R * L ** 2)  # Pa, signed
    interface_area = 2.0 * math.pi * R * L
    tau_demand = (1.0 - socket.suspension_share) * np.abs(load.axial_force_n) / interface_area
    mu = cfg.FRICTION_COEFFICIENT_DRY.value * (1.0 + cfg.FRICTION_HUMIDITY_GAIN.value * load.relative_humidity)

    # time weights (trapezoidal durations)
    w = np.empty(T)
    w[0], w[-1] = 0.5 * (t[1] - t[0]), 0.5 * (t[-1] - t[-2])
    w[1:-1] = 0.5 * (t[2:] - t[:-2])

    cap = cfg.CAPILLARY_CLOSING_PRESSURE.value
    guide = cfg.PRESSURE_SAFE_GUIDELINE.value

    p_mean, p_peak = np.zeros(T), np.zeros(T)
    s_mean, s_peak = np.zeros(T), np.zeros(T)
    slip, loss = np.zeros(T), np.zeros(T)
    peak_map = np.zeros((n_theta, n_z))
    pti = np.zeros((n_theta, n_z))
    t_cap = np.zeros((n_theta, n_z))
    t_guide = np.zeros((n_theta, n_z))
    final_map = np.zeros((n_theta, n_z))
    eq_err = 0.0

    for start in range(0, T, chunk):
        sl = slice(start, min(start + chunk, T))
        M = load.bending_moment_nm[sl]
        amp_c = amp[sl]
        pf = p_fit[sl][:, None, None]
        active = np.abs(M) > 1e-9

        # moment equilibrium with contact clipping (fixed-point on the load amplitude scale)
        s = np.ones(M.size)
        for _ in range(4):
            p0 = np.clip(pf + (s * amp_c)[:, None, None] * shape[None], 0.0, None)
            m_res = (p0 * lever[None]).sum(axis=(1, 2)) * d_area_r
            safe = np.abs(m_res) > 1e-12
            ratio = np.where(active & safe, M / np.where(safe, m_res, 1.0), 1.0)
            s = np.clip(s * np.clip(ratio, 0.5, 4.0), 0.5, 20.0)
        p0 = np.clip(pf + (s * amp_c)[:, None, None] * shape[None], 0.0, None)
        m_res = (p0 * lever[None]).sum(axis=(1, 2)) * d_area_r
        if active.any():
            eq_err = max(eq_err, float(np.max(np.abs(m_res[active] - M[active]) / np.abs(M[active]))))

        p_loc = p0 * hot[None]
        flat = p_loc.reshape(p_loc.shape[0], -1)
        p_mean[sl], p_peak[sl] = flat.mean(axis=1), flat.max(axis=1)
        loss[sl] = (flat < _EPS_PA).mean(axis=1)

        # friction-limited shear
        td = tau_demand[sl]
        tau_loc = np.minimum(td[:, None, None], mu[sl][:, None, None] * p_loc)
        tflat = tau_loc.reshape(tau_loc.shape[0], -1)
        s_mean[sl], s_peak[sl] = tflat.mean(axis=1), tflat.max(axis=1)
        slip[sl] = np.clip(1.0 - np.where(td > 1e-9, s_mean[sl] / np.where(td > 1e-9, td, 1.0), 1.0), 0.0, 1.0)

        # maps / exposure
        peak_map = np.maximum(peak_map, p_loc.max(axis=0))
        pti += np.tensordot(w[sl], p_loc, axes=(0, 0))
        t_cap += np.tensordot(w[sl], (p_loc >= cap).astype(float), axes=(0, 0))
        t_guide += np.tensordot(w[sl], (p_loc >= guide).astype(float), axes=(0, 0))
        if sl.stop == T:
            final_map = p_loc[-1]

    # ---- tissue metrics
    muscle_strain = p_peak / muscle.youngs_modulus
    strain_rate = float(np.max(np.abs(np.gradient(muscle_strain, t))))
    shear_strain = s_peak / g_eff
    cycles = count_cycles(s_peak)

    # ---- warnings
    if loss.max() > 0.25:
        warnings.append(f"Contact loss up to {loss.max():.0%} of the interface: socket too loose for this load.")
    if eq_err > 0.05:
        warnings.append(f"Moment equilibrium error {eq_err:.0%}: preload too low for this moment; peak pressures unreliable.")
    if p_peak.max() > cfg.INTERFACE_PRESSURE_MAX.value:
        warnings.append("Peak pressure exceeds the published interface range (125 kPa).")
    elif p_peak.max() > guide:
        warnings.append("Peak pressure exceeds the 100 kPa guideline from the literature.")
    if s_peak.max() > cfg.INTERFACE_SHEAR_MAX.value:
        warnings.append("Peak shear exceeds the published interface range (52 kPa).")
    if slip.max() > 0.05:
        warnings.append("Axial load exceeds friction capacity somewhere: macroscopic slip (pistoning) expected.")

    return BiomechanicsResult(
        time_s=t, preload_pressure_pa=p_fit, pressure_mean_pa=p_mean, pressure_peak_pa=p_peak,
        shear_mean_pa=s_mean, shear_peak_pa=s_peak, slip_ratio=slip, contact_loss_fraction=loss,
        muscle_strain_peak=muscle_strain, shear_strain_peak=shear_strain, friction_coefficient=mu,
        theta_rad=theta, z_m=z, peak_pressure_map_pa=peak_map, final_pressure_map_pa=final_map,
        pressure_time_integral_pa_s=pti, time_above_capillary_s=t_cap, time_above_guideline_s=t_guide,
        shear_cycles=cycles, peak_strain_rate_per_s=strain_rate, equilibrium_error=eq_err, warnings=warnings,
    )


def check_against_literature(result: BiomechanicsResult) -> dict:
    """Compare outputs with published ranges (sanity check, not a validation)."""
    p_kpa = result.pressure_peak_pa.max() / 1e3
    s_kpa = result.shear_peak_pa.max() / 1e3
    return {
        "peak_pressure_kpa": p_kpa,
        "published_pressure_range_kpa": (cfg.INTERFACE_PRESSURE_MIN.value / 1e3, cfg.INTERFACE_PRESSURE_MAX.value / 1e3),
        "pressure_in_range": cfg.INTERFACE_PRESSURE_MIN.value / 1e3 <= p_kpa <= cfg.INTERFACE_PRESSURE_MAX.value / 1e3,
        "peak_shear_kpa": s_kpa,
        "published_shear_range_kpa": (cfg.INTERFACE_SHEAR_MIN.value / 1e3, cfg.INTERFACE_SHEAR_MAX.value / 1e3),
        "shear_in_range": cfg.INTERFACE_SHEAR_MIN.value / 1e3 <= s_kpa <= cfg.INTERFACE_SHEAR_MAX.value / 1e3,
        "fe_reference_peak_pressure_kpa": cfg.FE_VALIDATION_PEAK_PRESSURE.value / 1e3,
        "fe_reference_peak_shear_kpa": cfg.FE_VALIDATION_PEAK_SHEAR.value / 1e3,
    }


if __name__ == "__main__":
    from simulation.anatomy import default_transradial_limb

    limb = default_transradial_limb()
    socket = SocketFit.from_interference(
        limb,
        hotspots=(Hotspot(theta_rad=math.pi / 2, z_frac=-0.8, factor=1.8),),
    )
    load = LoadProfile.cyclic(
        duration_s=600.0, dt_s=0.1,
        axial_mean_n=20.0, axial_amp_n=10.0,
        moment_mean_nm=3.0, moment_amp_nm=2.0,
        freq_hz=1.0, relative_humidity=0.5,
    )
    res = simulate(limb, socket, load)
    import json
    print(json.dumps(res.summary(), indent=2))
    print(json.dumps(check_against_literature(res), indent=2))