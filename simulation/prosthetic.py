"""
simulation/prosthetic.py
Prosthetic arm model and its mechanical coupling to the residual limb.

What it does:
1. Describes the arm as point masses (socket shell, electronics, wrist, hand, ...), giving
    total mass, centre of mass (CoM) and inertia about the socket centre.
2. Converts arm posture/motion (and payload) into the loads the limb must carry:
        pull-off axial force and bending moment at the socket, including inertial terms.
3. Maps an attachment method (self-suspension, harness, suction liner, pin lock, vacuum,
    osseointegration) + liner + sock plies into biomechanics.SocketFit
    (interference, liner stack stiffness, suspension share).
4. Builds the biomechanics.LoadProfile (with a humidity history inside the socket) and,
    for bone-anchored arms, a biological.BoneScenario.

Frames and conventions (must match biomechanics.py):
- Positions along the limb axis are in metres from the socket mid-length, positive DISTAL.
- phi is the limb-axis angle from "hanging straight down": 0 = down, 90 deg = horizontal.
    The limb rotates about a proximal joint (e.g. the elbow) located `pivot_offset_m`
    proximal of the socket centre.
- Axial load = pull-off tension (clipped at 0; compression is carried by the distal end /
    implant and does not drive slip in biomechanics.py).
- Bending moment M > 0 is the static gravity moment (m*g*d*sin(phi)). In the socket frame,
    theta = 0 is the side compressed by M > 0 at the PROXIMAL end (z_frac > 0 = proximal,
    z_frac < 0 = distal). Hotspot angles are defined in this socket frame.

Rigid-body result used for the loads (limb -> prosthesis), with m total mass, d = CoM distance
from the socket centre, r = pivot_offset + d, omega/alpha = angular velocity/acceleration:
    F_pull = m * (g*cos(phi) + r*omega^2)
    M      = (I_cm + m*d*r) * alpha + m*g*d*sin(phi)

LIMITATIONS (read before trusting numbers):
- Planar motion only; transverse force is not passed on to biomechanics.py (only F_pull, M).
- Every mass, position, interference, liner/sock stiffness, vacuum level, suspension share,
    humidity parameter and load share marked ASSUMED below is a placeholder. Replace with
    datasheet / measured values.
- Vacuum and suction suspension share is computed from the sealed cross-section against the
    STATIC hanging weight; dynamic loads can exceed it.
- The thermal model in biological.py always uses polyurethane liner conductivity, and sock
    plies are lumped into the liner thickness for it.
- Osseointegration: only the bone/implant loading is modeled. The skin penetration site
    (stoma), infection and implant loosening are NOT modeled.
- Literature behind the interface models is mostly lower-limb (transtibial).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

import config as cfg
from simulation.anatomy import ResidualLimb
from simulation.biomechanics import Hotspot, LoadProfile, SocketFit
from simulation.biological import BoneScenario, ImplantSpec

# ----------------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------------
GRAVITY = cfg.bg(9.80665, "m/s2", "standard gravity")
SOCK_PLY_THICKNESS = cfg.asm(0.0006, "m", "placeholder thickness of one sock ply")
SOCK_MODULUS = cfg.asm(0.05 * cfg.MPA, "Pa", "placeholder compressive modulus of a sock ply")
RH_AMBIENT = cfg.asm(0.40, "-", "placeholder relative humidity before donning")
REF_BONE_AXIAL_N = cfg.asm(100.0, "N", "placeholder daily axial load on the intact bone")
REF_BONE_MOMENT_NM = cfg.asm(3.0, "N*m", "placeholder daily bending moment on the intact bone")
DEFAULT_IMPLANT_RADIUS = cfg.asm(0.006, "m", "placeholder intramedullary stem radius")
DEFAULT_PIVOT_FRACTION = cfg.asm(0.5, "-", "pivot offset as a fraction of limb length when not given")


# ============================================================================
# Arm geometry and mass distribution
# ============================================================================
@dataclass(frozen=True)
class ArmComponent:
    name: str
    mass_kg: float
    position_m: float                 # from socket mid-length, positive distal
    inertia_cm_kgm2: float = 0.0      # inertia about the component's own CoM (optional)

    def __post_init__(self) -> None:
        if self.mass_kg <= 0:
            raise ValueError(f"component '{self.name}': mass must be > 0")
        if self.inertia_cm_kgm2 < 0:
            raise ValueError(f"component '{self.name}': inertia must be >= 0")


@dataclass
class ProstheticArm:
    components: List[ArmComponent]

    def __post_init__(self) -> None:
        if not self.components:
            raise ValueError("arm needs at least one component")

    @property
    def total_mass_kg(self) -> float:
        return float(sum(c.mass_kg for c in self.components))

    @property
    def com_m(self) -> float:
        """CoM distance from the socket centre [m], positive distal."""
        return float(sum(c.mass_kg * c.position_m for c in self.components) / self.total_mass_kg)

    @property
    def inertia_cm_kgm2(self) -> float:
        """Inertia of the whole arm about its own CoM (parallel-axis theorem)."""
        x = self.com_m
        return float(sum(c.inertia_cm_kgm2 + c.mass_kg * (c.position_m - x) ** 2 for c in self.components))

    @property
    def inertia_socket_kgm2(self) -> float:
        """Inertia about the socket centre."""
        return float(self.inertia_cm_kgm2 + self.total_mass_kg * self.com_m ** 2)

    @property
    def grip_position_m(self) -> float:
        """Where a payload acts: the 'hand' component if present, otherwise the most distal component."""
        for c in self.components:
            if c.name.lower() == "hand":
                return c.position_m
        return max(c.position_m for c in self.components)


def default_myoelectric_transradial_arm() -> ProstheticArm:
    """Generic myoelectric forearm prosthesis. ALL values are ASSUMED placeholders (order of magnitude only)."""
    return ProstheticArm([
        ArmComponent("socket_shell", 0.25, 0.00),
        ArmComponent("electronics_battery", 0.20, 0.04),
        ArmComponent("wrist_rotator", 0.15, 0.10),
        ArmComponent("hand", 0.45, 0.20),
    ])


# ============================================================================
# Motion and payload
# ============================================================================
def _smooth(x: np.ndarray, n: int) -> np.ndarray:
    """Moving average with edge padding (n samples)."""
    if n <= 1:
        return x
    pad = n // 2
    xp = np.pad(x, (pad, pad), mode="edge")
    return np.convolve(xp, np.ones(n) / n, mode="valid")[: x.size]


@dataclass
class MotionProfile:
    """Limb-axis angle phi(t) from 'hanging down' [rad] and the payload mass held in the hand [kg]."""
    time_s: np.ndarray
    angle_rad: np.ndarray
    payload_kg: np.ndarray

    def __post_init__(self) -> None:
        self.time_s = np.asarray(self.time_s, dtype=float)
        self.angle_rad = np.asarray(self.angle_rad, dtype=float)
        self.payload_kg = np.asarray(self.payload_kg, dtype=float)
        n = self.time_s.size
        if n < 3:
            raise ValueError("need at least 3 time points")
        if np.any(np.diff(self.time_s) <= 0):
            raise ValueError("time_s must be strictly increasing")
        if self.angle_rad.shape != (n,) or self.payload_kg.shape != (n,):
            raise ValueError("angle_rad and payload_kg must match time_s")
        if np.any(self.payload_kg < 0):
            raise ValueError("payload_kg must be >= 0")

    @classmethod
    def hold(cls, angle_deg: float, duration_s: float, dt_s: float = 1.0, payload_kg: float = 0.0) -> "MotionProfile":
        t = np.arange(0.0, duration_s + 1e-9, dt_s)
        return cls(t, np.full_like(t, math.radians(angle_deg)), np.full_like(t, payload_kg))

    @classmethod
    def periodic(cls, angle_mean_deg: float, angle_amp_deg: float, freq_hz: float,
                duration_s: float, dt_s: float, payload_kg: float = 0.0) -> "MotionProfile":
        """Sinusoidal swing. Use dt_s <= 1 / (20 * freq_hz) so alpha is resolved."""
        t = np.arange(0.0, duration_s + 1e-9, dt_s)
        ang = np.radians(angle_mean_deg + angle_amp_deg * np.sin(2.0 * math.pi * freq_hz * t))
        return cls(t, ang, np.full_like(t, payload_kg))

    @classmethod
    def from_segments(cls, segments: Sequence[Tuple[float, float, float]],
                    dt_s: float = 0.1, ramp_s: float = 1.0) -> "MotionProfile":
        """
        segments: (duration_s, angle_deg, payload_kg) per step, e.g. [(60, 10, 0.0), (60, 90, 0.5)].
        Transitions are smoothed (double moving average over ramp_s) to avoid unphysical
        acceleration spikes.
        """
        seg = list(segments)
        if not seg:
            raise ValueError("segments must not be empty")
        durations = np.array([s[0] for s in seg], dtype=float)
        if np.any(durations <= 0):
            raise ValueError("segment durations must be > 0")
        edges = np.cumsum(durations)
        t = np.arange(0.0, edges[-1] + 1e-9, dt_s)
        idx = np.minimum(np.searchsorted(edges, t, side="right"), len(seg) - 1)
        angle = np.radians(np.array([s[1] for s in seg], dtype=float))[idx]
        payload = np.array([s[2] for s in seg], dtype=float)[idx]
        n = max(1, int(round(ramp_s / dt_s)))
        for _ in range(2):
            angle, payload = _smooth(angle, n), _smooth(payload, n)
        return cls(t, angle, payload)


# ============================================================================
# Rigid-body loads on the limb
# ============================================================================
@dataclass
class ArmLoads:
    time_s: np.ndarray
    angle_rad: np.ndarray
    omega_rad_s: np.ndarray
    alpha_rad_s2: np.ndarray
    mass_kg: np.ndarray               # arm + payload
    com_m: np.ndarray                 # CoM distance from socket centre
    axial_pull_n: np.ndarray          # signed: tension > 0, compression < 0
    moment_nm: np.ndarray             # signed, static gravity moment positive

    def summary(self) -> dict:
        return {
            "peak_axial_pull_n": float(self.axial_pull_n.max()),
            "peak_compression_n": float(max(0.0, -self.axial_pull_n.min())),
            "peak_moment_nm": float(np.abs(self.moment_nm).max()),
            "peak_angular_velocity_rad_s": float(np.abs(self.omega_rad_s).max()),
            "peak_angular_acceleration_rad_s2": float(np.abs(self.alpha_rad_s2).max()),
        }


def compute_arm_loads(arm: ProstheticArm, motion: MotionProfile, pivot_offset_m: float = 0.0) -> ArmLoads:
    t, phi = motion.time_s, motion.angle_rad
    omega = np.gradient(phi, t)
    alpha = np.gradient(omega, t)
    g = GRAVITY.value

    m_a, x_a = arm.total_mass_kg, arm.com_m
    m_p, x_p = motion.payload_kg, arm.grip_position_m
    m = m_a + m_p
    d = (m_a * x_a + m_p * x_p) / m
    i_cm = arm.inertia_cm_kgm2 + m_a * (x_a - d) ** 2 + m_p * (x_p - d) ** 2
    r = pivot_offset_m + d

    f_pull = m * (g * np.cos(phi) + r * omega ** 2)
    moment = (i_cm + m * d * r) * alpha + m * d * g * np.sin(phi)
    return ArmLoads(t, phi, omega, alpha, m, d, f_pull, moment)


# ============================================================================
# Attachment methods, liners
# ============================================================================
class AttachmentMethod(str, Enum):
    SELF_SUSPENDING = "self_suspending"    # anatomical lock of the socket shape
    HARNESS = "harness"                    # shoulder harness
    SUCTION_LINER = "suction_liner"        # sealed liner, passive suction
    PIN_LOCK = "pin_lock"                  # liner with a locking pin
    VACUUM = "vacuum"                      # elevated (pump-driven) vacuum
    OSSEOINTEGRATED = "osseointegrated"    # bone-anchored implant


@dataclass(frozen=True)
class AttachmentSpec:
    """ALL numeric fields are ASSUMED placeholders unless replaced with device data."""
    method: AttachmentMethod
    interference_m: cfg.Param          # radial limb-socket closure at donning
    mechanical_share: cfg.Param        # share of the pull-off load carried mechanically (pin, harness, anatomy)
    vacuum_pa: cfg.Param               # sealed negative pressure (0 = none)
    socket_load_share: cfg.Param       # fraction of the arm load transmitted through the soft tissue
    rh_max: cfg.Param                  # asymptotic relative humidity inside the socket
    rh_tau_s: cfg.Param                # time constant of the humidity build-up
    description: str


def _spec(method, interf_mm, mech, vac_kpa, share, rh_max, tau_min, text) -> AttachmentSpec:
    return AttachmentSpec(
        method=method,
        interference_m=cfg.asm(interf_mm * 1e-3, "m"),
        mechanical_share=cfg.asm(mech, "-"),
        vacuum_pa=cfg.asm(vac_kpa * 1e3, "Pa"),
        socket_load_share=cfg.asm(share, "-"),
        rh_max=cfg.asm(rh_max, "-"),
        rh_tau_s=cfg.asm(tau_min * 60.0, "s"),
        description=text,
    )


ATTACHMENTS: Dict[AttachmentMethod, AttachmentSpec] = {
    AttachmentMethod.SELF_SUSPENDING: _spec(AttachmentMethod.SELF_SUSPENDING, 4.0, 0.30, 0.0, 1.0, 0.70, 20, "anatomical self-suspension"),
    AttachmentMethod.HARNESS:         _spec(AttachmentMethod.HARNESS,         2.0, 0.70, 0.0, 1.0, 0.65, 20, "shoulder harness suspension"),
    AttachmentMethod.SUCTION_LINER:   _spec(AttachmentMethod.SUCTION_LINER,   3.0, 0.00, 20.0, 1.0, 0.90, 15, "sealed liner, passive suction"),
    AttachmentMethod.PIN_LOCK:        _spec(AttachmentMethod.PIN_LOCK,        3.0, 0.90, 0.0, 1.0, 0.90, 15, "liner with locking pin"),
    AttachmentMethod.VACUUM:          _spec(AttachmentMethod.VACUUM,          2.0, 0.00, 30.0, 1.0, 0.90, 15, "elevated vacuum"),
    AttachmentMethod.OSSEOINTEGRATED: _spec(AttachmentMethod.OSSEOINTEGRATED, 0.5, 1.00, 0.0, 0.05, 0.50, 30, "bone-anchored implant, soft sleeve only"),
}


@dataclass(frozen=True)
class LinerSpec:
    name: str
    thickness_m: cfg.Param
    modulus_pa: cfg.Param

    def __post_init__(self) -> None:
        if self.thickness_m.value <= 0 or self.modulus_pa.value <= 0:
            raise ValueError("liner thickness and modulus must be > 0 (the thermal model needs a non-zero liner)")


LINERS: Dict[str, LinerSpec] = {
    "silicone": LinerSpec("silicone", cfg.asm(0.003, "m"), cfg.asm(0.5 * cfg.MPA, "Pa")),
    "polyurethane": LinerSpec("polyurethane", cfg.asm(0.003, "m"), cfg.asm(0.8 * cfg.MPA, "Pa")),
    "tpe": LinerSpec("tpe", cfg.asm(0.003, "m"), cfg.asm(0.3 * cfg.MPA, "Pa")),
}


def default_transradial_hotspots() -> Tuple[Hotspot, ...]:
    """
    Bony-prominence pressure multipliers in the SOCKET frame (see module docstring).
    Positions and factors are ASSUMED; replace with scan/MRI-based sites.
    """
    return (
        Hotspot(theta_rad=math.pi / 2, z_frac=-0.85, factor=1.8),         # distal styloid-like
        Hotspot(theta_rad=3 * math.pi / 2, z_frac=0.80, factor=1.4),      # proximal olecranon-like
    )


def humidity_profile(time_s: np.ndarray, spec: AttachmentSpec, rh0: Optional[float] = None) -> np.ndarray:
    """
    Relative humidity inside the socket:  RH(t) = RH0 + (RH_max - RH0) * (1 - exp(-t / tau)).
    The closed socket creates a warm, damp microclimate; humidity strongly affects skin friction.
    """
    start = RH_AMBIENT.value if rh0 is None else rh0
    rh_max = max(spec.rh_max.value, start)
    t = np.asarray(time_s, dtype=float) - float(time_s[0])
    return np.clip(start + (rh_max - start) * (1.0 - np.exp(-t / spec.rh_tau_s.value)), 0.0, 1.0)


# ============================================================================
# Complete prosthetic system
# ============================================================================
@dataclass
class ProstheticSystem:
    arm: ProstheticArm
    attachment: AttachmentMethod
    liner: LinerSpec = field(default_factory=lambda: LINERS["silicone"])
    sock_plies: int = 0
    interference_m: Optional[float] = None          # overrides the attachment default
    hotspots: Tuple[Hotspot, ...] = ()
    implant: Optional[ImplantSpec] = None           # only used for OSSEOINTEGRATED
    pivot_offset_m: Optional[float] = None          # default: DEFAULT_PIVOT_FRACTION * limb length

    def __post_init__(self) -> None:
        if self.sock_plies < 0:
            raise ValueError("sock_plies must be >= 0")
        if self.attachment == AttachmentMethod.OSSEOINTEGRATED and self.implant is None:
            self.implant = ImplantSpec(radius_m=DEFAULT_IMPLANT_RADIUS.value)

    # ----------------------------------------------------------------- helpers
    @property
    def spec(self) -> AttachmentSpec:
        return ATTACHMENTS[self.attachment]

    def design_pull_n(self) -> float:
        """Static hanging weight of the arm: the reference pull-off load for suspension sizing."""
        return self.arm.total_mass_kg * GRAVITY.value

    def _interference(self) -> float:
        return self.spec.interference_m.value if self.interference_m is None else float(self.interference_m)

    def _pivot(self, limb: Optional[ResidualLimb]) -> float:
        if self.pivot_offset_m is not None:
            return float(self.pivot_offset_m)
        return DEFAULT_PIVOT_FRACTION.value * limb.length_m if limb is not None else 0.0

    def _liner_stack(self) -> Tuple[float, float, float]:
        """(total thickness, effective modulus, sock thickness) of liner + socks in series."""
        t_l, e_l = self.liner.thickness_m.value, self.liner.modulus_pa.value
        t_s = self.sock_plies * SOCK_PLY_THICKNESS.value
        t_tot = t_l + t_s
        compliance = t_l / e_l + t_s / SOCK_MODULUS.value
        return t_tot, t_tot / compliance, t_s

    def suspension_share(self, limb: ResidualLimb) -> float:
        """Share of the pull-off load carried by suspension: 1 - (1 - mechanical) * (1 - vacuum)."""
        interf = self._interference()
        _, _, t_s = self._liner_stack()
        r_in = limb.outer_radius_m - interf - t_s
        vac_share = min(1.0, self.spec.vacuum_pa.value * math.pi * r_in ** 2 / self.design_pull_n())
        mech = self.spec.mechanical_share.value
        return float(1.0 - (1.0 - mech) * (1.0 - vac_share))

    # ----------------------------------------------------------------- builders
    def socket_fit(self, limb: ResidualLimb) -> SocketFit:
        interf = self._interference()
        t_tot, e_eff, t_s = self._liner_stack()
        r_in = limb.outer_radius_m - interf - t_s          # socks fill the gap: tissue sees less room
        if r_in <= limb.bone_radius_m:
            raise ValueError("interference + sock thickness leaves no room for the limb (inner radius <= bone radius)")
        return SocketFit(
            inner_radius_m=r_in,
            contact_length_m=limb.length_m,
            liner_thickness_m=t_tot,
            liner_modulus_pa=e_eff,
            suspension_share=self.suspension_share(limb),
            hotspots=self.hotspots,
        )

    def arm_loads(self, motion: MotionProfile, limb: Optional[ResidualLimb] = None) -> ArmLoads:
        return compute_arm_loads(self.arm, motion, self._pivot(limb))

    def load_profile(self, limb: ResidualLimb, motion: MotionProfile) -> LoadProfile:
        """Soft-tissue load history for biomechanics.simulate() / biological.evaluate()."""
        loads = self.arm_loads(motion, limb)
        share = self.spec.socket_load_share.value
        return LoadProfile(
            time_s=motion.time_s,
            axial_force_n=np.clip(loads.axial_pull_n, 0.0, None) * share,
            bending_moment_nm=loads.moment_nm * share,
            relative_humidity=humidity_profile(motion.time_s, self.spec),
        )

    def bone_scenario(self, motion: MotionProfile, limb: Optional[ResidualLimb] = None,
                    ref_axial_n: float = REF_BONE_AXIAL_N.value,
                    ref_moment_nm: float = REF_BONE_MOMENT_NM.value,
                    days: float = 365.0, dt_days: float = 1.0) -> Optional[BoneScenario]:
        """
        Bone-anchored arms only (otherwise None). The full arm load passes through the implant;
        load_scale is the mean of the RMS axial and RMS bending ratios against the intact-bone
        reference loads (a one-number simplification; muscle forces are not modeled).
        """
        if self.attachment != AttachmentMethod.OSSEOINTEGRATED:
            return None
        if ref_axial_n <= 0 or ref_moment_nm <= 0:
            raise ValueError("reference bone loads must be > 0")
        loads = self.arm_loads(motion, limb)
        f_rms = float(np.sqrt(np.mean(loads.axial_pull_n ** 2)))
        m_rms = float(np.sqrt(np.mean(loads.moment_nm ** 2)))
        scale = 0.5 * (f_rms / ref_axial_n + m_rms / ref_moment_nm)
        return BoneScenario(
            ref_axial_n=ref_axial_n, ref_moment_nm=ref_moment_nm, implant=self.implant,
            load_scale=scale, days=days, dt_days=dt_days,
        )

    def summary(self, limb: ResidualLimb, motion: Optional[MotionProfile] = None) -> dict:
        t_tot, e_eff, t_s = self._liner_stack()
        out = {
            "attachment": self.attachment.value,
            "arm_mass_kg": self.arm.total_mass_kg,
            "arm_com_from_socket_cm": self.arm.com_m * 100.0,
            "arm_inertia_about_socket_kgm2": self.arm.inertia_socket_kgm2,
            "design_pull_n": self.design_pull_n(),
            "static_moment_horizontal_nm": self.arm.total_mass_kg * GRAVITY.value * self.arm.com_m,
            "interference_mm": self._interference() * 1e3,
            "sock_plies": self.sock_plies,
            "liner_stack_thickness_mm": t_tot * 1e3,
            "liner_stack_modulus_kpa": e_eff / 1e3,
            "suspension_share": self.suspension_share(limb),
            "socket_load_share": self.spec.socket_load_share.value,
            "rh_max": self.spec.rh_max.value,
        }
        if motion is not None:
            out["load_summary"] = self.arm_loads(motion, limb).summary()
        return out


if __name__ == "__main__":
    import json
    from simulation.anatomy import default_transradial_limb
    from simulation.biological import evaluate

    limb = default_transradial_limb()
    system = ProstheticSystem(
        arm=default_myoelectric_transradial_arm(),
        attachment=AttachmentMethod.PIN_LOCK,
        liner=LINERS["silicone"],
        sock_plies=0,
        hotspots=default_transradial_hotspots(),
    )
    # 3 x (rest, lift 0.5 kg to horizontal, hold at 45 deg), 60 s each, repeated 5 times
    motion = MotionProfile.from_segments([(60, 10, 0.0), (60, 90, 0.5), (60, 45, 0.0)] * 5, dt_s=0.2, ramp_s=1.0)

    print(json.dumps(system.summary(limb, motion), indent=2))

    socket = system.socket_fit(limb)
    load = system.load_profile(limb, motion)
    res = evaluate(limb, socket, load, ambient_c=22.0, bone=system.bone_scenario(motion, limb))
    print(json.dumps(res.summary(), indent=2))