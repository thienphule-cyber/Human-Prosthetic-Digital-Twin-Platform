# Human–Prosthetic Digital Twin

A physics-based simulation platform that estimates how the **body responds biologically** to an attached
prosthetic arm: tissue loading at the limb–socket interface, ischemia and deep-tissue-injury risk, skin
temperature, friction-blister risk, residual-limb volume change, bone adaptation, and an aggregate
compatibility index for comparing designs.

> **Status:** Phase 1 research prototype (v0.1.0). **Not validated. Not a medical device.**
> Outputs are relative design-comparison indices, not clinical predictions, and must not be used for
> clinical or fitting decisions. Many model constants are placeholders (see [Parameters and evidence](#6-parameters-and-evidence)).

Part of the larger *Bio-Adaptive Mechatronic Prosthetic Arm* project. This repository is the Phase 1
digital twin: a verifiable computational core with a web dashboard. Design rule for Phase 1: every
model is explicit, every constant carries a provenance label, and nothing is hidden inside a black box
(no database, no 3D engine, no machine learning).

---

## Contents

1. [Purpose and scope](#1-purpose-and-scope)
2. [Quick start](#2-quick-start)
3. [Architecture](#3-architecture)
4. [Conventions](#4-conventions)
5. [Mathematical models](#5-mathematical-models)
6. [Parameters and evidence](#6-parameters-and-evidence)
7. [Verification, validation and uncertainty plan](#7-verification-validation-and-uncertainty-plan)
8. [Limitations and assumptions](#8-limitations-and-assumptions)
9. [API reference](#9-api-reference)
10. [Extending the platform](#10-extending-the-platform)
11. [Reproducibility](#11-reproducibility)
12. [Using this repository in a research report](#12-using-this-repository-in-a-research-report)
13. [Roadmap](#13-roadmap)
14. [Repository layout](#14-repository-layout)
15. [License, citation, disclaimer](#15-license-citation-disclaimer)

---

## 1. Purpose and scope

**Research question.** Given a residual limb, a prosthetic arm, and an attachment method, how does the
limb's tissue respond over a wear period, and which design choices reduce biological risk?

**In scope (Phase 1)**
- Rigid-body loads from arm mass, posture, motion and payload.
- Limb–socket interface pressure and shear, including viscoelastic loss of fit.
- Tissue-level risk indices (ischemia, deep tissue injury, friction blister, thermal discomfort).
- Closed-loop residual-limb volume change (pressure → fluid loss → looser fit → pressure).
- Bone adaptation around a bone-anchored implant (stress shielding).
- Comparison and ranking of attachment methods; literature range checks; evidence accounting.

**Out of scope (Phase 1)**
- Patient-specific geometry (MRI/CT), 3-D finite-element analysis, nonlinear hyperelastic tissue laws.
- Thermoregulation (vasodilation, sweating), perfusion reduction under pressure, edema.
- Implant skin penetration site, infection, immune response, implant loosening.
- Prosthesis control, myoelectric signals, actuation dynamics.
- Any clinical decision support.

---

## 2. Quick start

**Requirements:** Python 3.12, macOS / Linux / WSL2 (Windows PowerShell works for the server; the shell scripts need bash).

```bash
python3.12 -m venv .venv            # a folder named "venv" also works with start.sh
source .venv/bin/activate
pip install -r requirements.txt
```

**Run (background, survives closing the terminal)**

```bash
chmod +x start.sh stop.sh
./start.sh            # finds a free port starting at 8000 and prints the links
./start.sh --open     # also opens the dashboard in the default browser
./start.sh --port 9000
./stop.sh             # stops only this project's server (PID in .run/)
tail -f .run/server.log
```

**Run (foreground, for development)**

```bash
uvicorn main:app --reload
```

| URL | Content |
|---|---|
| `http://127.0.0.1:<port>/` | Dashboard |
| `http://127.0.0.1:<port>/docs` | Interactive API documentation (OpenAPI) |
| `http://127.0.0.1:<port>/api/provenance` | Evidence accounting of all model constants |

**Run the model without the web server**

```bash
python -m simulation.biomechanics    # interface mechanics demo
python -m simulation.biological      # full biological pipeline demo
python -m simulation.compatibility   # compatibility assessment + attachment ranking
python config.py                     # list every ASSUMED (placeholder) constant
```

Run these from the repository root (modules import `config` and `simulation.*`).

---

## 3. Architecture

```mermaid
flowchart TD
    UI["Frontend<br/>HTML / CSS / JS"] -->|JSON| API["FastAPI (main.py)<br/>validation, limits, serialization"]
    API --> PR["prosthetic.py<br/>arm, attachment, loads, humidity"]
    PR --> BM["biomechanics.py<br/>fit preload, pressure, shear"]
    AN["anatomy.py<br/>layered limb, tissue properties"] --> BM
    AN --> BIO
    BM --> BIO["biological.py<br/>ischemia, DTI, thermal, blister,<br/>volume, bone"]
    BIO -->|volume feedback| BM
    BIO --> CP["compatibility.py<br/>risk aggregation, checks, advice"]
    CFG["config.py<br/>constants + provenance"] -.-> AN
    CFG -.-> BM
    CFG -.-> BIO
    CFG -.-> CP
    CP --> API
```

| Module | Responsibility | Main outputs |
|---|---|---|
| `config.py` | Single source of constants; every value is a `Param` with unit, source and status | `Param`, `provenance_report()` |
| `simulation/anatomy.py` | Concentric-cylinder limb (bone → muscle → fat → skin), tissue properties, volume change | `ResidualLimb` |
| `simulation/prosthetic.py` | Arm mass model, motion → loads, attachment methods, liners, socks, humidity | `ProstheticSystem`, `ArmLoads` |
| `simulation/biomechanics.py` | Viscoelastic preload, load-induced pressure, friction-limited shear, exposure maps | `BiomechanicsResult` |
| `simulation/biological.py` | Tissue damage, Pennes thermal, blister, volume feedback, bone remodeling | `BiologicalResult` |
| `simulation/compatibility.py` | Category risks, p-norm score, literature checks, recommendations, evidence | `CompatibilityResult` |
| `main.py` | HTTP API, request validation, concurrency and size limits, static frontend | JSON |

**Data flow of one simulation:** request → `ResidualLimb` + `ProstheticSystem` + `MotionProfile` →
`ArmLoads` → `SocketFit` + `LoadProfile` → `biomechanics.simulate` (iterated with the volume model) →
`biological.evaluate` → `compatibility.assess` → JSON.

---

## 4. Conventions

- **Units:** SI inside the code (Pa, m, s, kg, W, K/°C). The API and dashboard report kPa, mm, min where stated.
- **Limb axis `z`:** measured from socket mid-length; **negative = distal, positive = proximal** in the interface grid. In `prosthetic.py`, component positions are positive **distal**. These are two different frames; the docstrings state which applies.
- **Angle `θ`:** around the limb; `θ = 0` is the side compressed by a positive bending moment at the proximal end. Hotspots are defined in this socket frame.
- **Limb angle `φ`:** limb axis from "hanging down" (0°) to horizontal (90°).
- **Moment sign:** the static gravity moment is positive. Axial force is pull-off tension (negative = compression).
- **Risk indices:** saturating, `R = 1 − exp(−dose) ∈ [0, 1]`; relative, not probabilities.
- **Provenance status:** `literature` / `background` / `assumed` (see §6).

---

## 5. Mathematical models

Symbols: `R` socket inner radius, `L` contact length, `r_b`, `r_o` bone and outer limb radius,
`t_s = r_o − r_b` soft-tissue thickness, `E_eff` effective radial modulus.

### 5.1 Anatomy (`anatomy.py`)

- Limb = four concentric cylinders (bone, muscle, fat, skin) of length `L`.
- Bone modulus from apparent density (Carter–Hayes form used in remodeling studies, [R14]):
  `E_bone [MPa] = 3790 · ρ³`, `ρ` in g/cm³.
- Effective radial soft-tissue stiffness, layers in series:
  `E_eff = Σtᵢ / Σ(tᵢ / Eᵢ)`.
- Radial conductive resistance (per layer, cylindrical shell): `R_th = ln(r_out/r_in) / (2π k L)`.
- Volume change `ΔV` scales the soft layers uniformly at fixed bone:
  `r_o' = sqrt(r_b² + (1 + ΔV)(r_o² − r_b²))`.

### 5.2 Prosthetic loads (`prosthetic.py`)

The arm is a set of point masses (socket, electronics, wrist, hand). With total mass `m` (arm + payload),
centre-of-mass distance `d` from the socket centre, pivot offset `a`, `r = a + d`, limb angle `φ(t)`,
`ω = φ̇`, `α = φ̈`:

$$F_{pull} = m\,(g\cos\varphi + r\,\omega^{2})$$

$$M = (I_{cm} + m\,d\,r)\,\alpha + m\,g\,d\,\sin\varphi$$

**Suspension share** (fraction of pull-off load not carried by the soft tissue):

$$s = 1 - (1 - s_{mech})\,(1 - s_{vac}),\qquad s_{vac} = \min\!\left(1,\ \frac{\Delta p_{vac}\,\pi R^{2}}{m_{arm}\,g}\right)$$

Liner and sock plies form a series stack (total thickness and effective modulus). Humidity inside the
socket builds up as `RH(t) = RH₀ + (RH_max − RH₀)(1 − e^{−t/τ_RH})`.

### 5.3 Interface mechanics (`biomechanics.py`)

**(a) Fit preload with viscoelastic relaxation.** Radial closure `u(t) = r_o'(t) − R` is shared by the
soft tissue (strain `ε`) and an elastic liner in series: `u = ε·t_s + p·t_l/E_l`. Tissue stress uses a
two-term Prony relaxation function (form motivated by [R01]):

$$p(t) = E_{eff}\int_0^t G(t-s)\,\dot\varepsilon(s)\,ds,\quad G(t) = g_\infty + g_1 e^{-t/\tau_1} + g_2 e^{-t/\tau_2},\quad g_\infty = 1 - g_1 - g_2$$

The integral is evaluated exactly for piecewise-linear strain by a recursive exponential update; loss of
contact clamps `p ≥ 0`.

**(b) Load-induced pressure.** A bending moment `M` is resisted by a proximal/distal pressure couple.
For a Winkler-type contact the amplitude is independent of tissue stiffness:

$$\Delta p(\theta, z) = \frac{6M}{\pi R L^{2}}\cdot\frac{2z}{L}\cos\theta,\qquad p = \max\!\big(0,\ p_{fit} + \Delta p\big)\cdot h(\theta, z)$$

`h` is the product of Gaussian hotspot multipliers (bony prominences). Moment equilibrium is re-solved
(fixed-point scaling) when part of the interface loses contact.

**(c) Shear.** Demand `τ_d = (1 − s)|F_pull| / (2πRL)`, limited locally by Coulomb friction:

$$\tau = \min(\tau_d,\ \mu p),\qquad \mu = \mu_0\,(1 + k_h\,RH)$$

`slip ratio = 1 − mean(τ)/τ_d` is a proxy for pistoning.

**(d) Tissue metrics and exposure.** Quasi-static muscle strain `p_peak/E_muscle`, shear strain
`τ_peak/G_eff` (`G_eff = E_eff / 2(1+ν)`), strain rate, shear cycle count (hysteresis counter), and for
every grid point: peak pressure, pressure–time integral, time above the capillary closing pressure and
above the 100 kPa guideline.

### 5.4 Biological responses (`biological.py`)

**Ischemia and deep tissue injury** (dose models; tolerance times are placeholders):

$$D_{isch} = \frac{1}{T_{isch}}\int \max\!\Big(0,\ \frac{p_{peak}}{p_{cap}} - 1\Big)\,dt,\qquad D_{DTI} = \frac{1}{T_{dti}}\int \max\!\Big(0,\ \frac{\varepsilon_{m}}{\varepsilon_{thr}} - 1\Big)\,dt$$

`R = 1 − e^{−D}`; combined pressure-ulcer index `1 − (1 − R_isch)(1 − R_DTI)`. The literature indicates
that large deformation over short time is the key factor in DTI, which starts in muscle [R04].

**Thermal (Pennes bioheat, 1-D radial finite volumes, implicit Euler):**

$$\rho c\,\frac{\partial T}{\partial t} = \nabla\!\cdot(k\nabla T) + w_b\,\rho_b c_b\,(T_a - T) + q_{met}$$

Layers: muscle, fat, skin, liner, socket wall; convection to ambient at the outer wall; skin–liner contact
conductance scaled by `(1 − contact loss)`; bone core adiabatic (assumption). Liner and socket
conductivities come from [R07]; the model of record for validation is [R09].

**Friction blister** (cyclic-shear fatigue; blisters follow repetitive shear deformation [R26]):

$$D_{bl} = \frac{N_{cycles}}{N_{ref}}\Big(\frac{\Delta\tau}{\tau_{thr}}\Big)^{m}\big(1 + \gamma\,\max(0,\ \bar T_{skin} - T_{ref})\big)$$

**Residual-limb volume** (closed loop with §5.3; loss depends on pressure *and* time under pressure [R21, R31]):

$$v_{target}(p) = -V_{fl}\big(1 - e^{-p/p_{ref}}\big),\qquad \frac{dv}{dt} = \frac{v_{target} - v}{\tau},\quad \tau = \tau_{loss}\ \text{or}\ \tau_{recovery}$$

Solved by fixed-point iteration (relaxed) between pressure and volume.

**Bone adaptation** (strain-energy-density feedback with lazy zone, Huiskes family [R11, R12, R13]):

$$\frac{d\rho}{dt} = \begin{cases} B\,(U - (1+s)U_{ref}) & U > (1+s)U_{ref}\\ B\,(U - (1-s)U_{ref}) & U < (1-s)U_{ref}\\ 0 & \text{otherwise}\end{cases},\qquad U = \frac{\sigma^{2}}{2E_{bone}\,\rho}$$

The stem and bone share axial and bending load in parallel (stiffness ratio), which produces stress
shielding for stiff implants. Alternative stimuli (e.g. octahedral shear strain) are discussed in [R15].

### 5.5 Compatibility index (`compatibility.py`)

Six category risks in `[0, 1]`: tissue damage, fit stability, skin friction, thermal comfort, volume
stability, bone health (bone-anchored arms only). Aggregation by weighted p-norm (`p = 3`):

$$R_{agg} = \Big(\sum_i w_i\,R_i^{\,p}\Big)^{1/p},\qquad \text{score} = 100\,(1 - R_{agg})$$

A category risk ≥ 0.8 caps the score (45). The index also reports the limiting factor, literature range
checks, rule-based design recommendations (each tied to a reference), and an evidence-confidence label
derived from the share of placeholder constants. Weights, caps and grade bounds are placeholders.

---

## 6. Parameters and evidence

Every constant is a `Param(value, unit, source, status)`:

| Status | Meaning | Required action before relying on it |
|---|---|---|
| `literature` | Value taken from a source retrieved during the literature search | Check against the full text (convention, population, units) |
| `background` | Standard textbook value recalled without retrieving the source | Verify the original source |
| `assumed` | Developer placeholder | Calibrate with data or replace; include in sensitivity analysis |

```bash
python config.py            # prints all ASSUMED parameters
curl http://127.0.0.1:8000/api/provenance
```

**Literature-derived constants (see `references.md` for the matrix)**

| Constant | Value | Ref |
|---|---|---|
| Reported interface pressure range | 0.5–125 kPa | [R04] |
| Reported interface shear range | 1–52 kPa | [R04] |
| Pressure guideline from a transtibial cohort | 100 kPa | [R06] |
| FE reference peaks (pressure / shear) | 98 / 50 kPa | [R05] |
| Skin–adipose viscoelastic set (c, m, γ, τ) | 5.22 kPa, 4.79, 3.57 MPa, 0.32 s | [R02] |
| Muscle viscoelastic set (c, m, γ, τ) | 5.20 kPa, 4.78, 3.47 MPa, 0.34 s | [R02] |
| Liner (PU) / socket (thermoset) conductivity | 0.19 / 0.14 W/m·K | [R07] |
| PU liner (5 mm) thermal time constant | 3.1 min | [R08] |
| Thermal FE model agreement with experiment | within ≈0.3 °C (mean) | [R09] |
| Bone modulus–density relation | `E = 3790 ρ³` MPa | [R14] |

The parameters of [R02] are stored as published; their exact meaning (Ogden / quasi-linear
viscoelastic convention) must be confirmed in the full paper before use in a constitutive law.
Currently only the time constant is borrowed (as an *assumed* fast Prony time constant).

---

## 7. Verification, validation and uncertainty plan

**Status: no automated test suite exists yet.** The following is the plan; items are numbered for
reference in reports.

**Verification (does the code solve the equations correctly?)**

| ID | Test | Expected |
|---|---|---|
| V1 | Static posture: `F = m g cos φ`, `M = m g d sin φ` | exact |
| V2 | Elastic limit of the preload (`g₁ = g₂ = 0`): `p = u / (t_s/E_eff + t_l/E_l)` | exact |
| V3 | Moment equilibrium residual of the pressure field | below tolerance (already reported as `equilibrium_error`) |
| V4 | Pennes steady state vs. analytical 1-D cylinder solution (no perfusion, no source) | log-profile match |
| V5 | Zero load change → bone density constant (inside lazy zone) | exact |
| V6 | Time-step and grid refinement (`dt`, `n_theta`, `n_z`, thermal cells) | converged outputs |
| V7 | Unit consistency of every `Param` | no unit errors |

**Validation (does the model represent reality?)** — sanity checks exist, true validation does not.

| ID | Output | Target | Ref | Note |
|---|---|---|---|---|
| A1 | Peak pressure / shear | inside 0.5–125 / 1–52 kPa | [R04] | range check only |
| A2 | Peak pressure / shear vs FE | 98 / 50 kPa | [R05] | only like-for-like if geometry and load are matched |
| A3 | In-socket skin temperature | mean within ≈0.3 °C | [R09] | transtibial, rest, specific materials |
| A4 | Liner temperature response | time constant ≈ 3.1 min | [R08] | 5 mm PU liner |
| A5 | Tissue relaxation | reproduces indentation creep/relaxation | [R01], [R02] | requires site-specific fit |
| A6 | Bone loss vs stem stiffness | qualitative trend | [R12], [R17] | trend only |
| A7 | Volume fluctuation | magnitude and time scale | [R21], [R23] | large between-person variation |

**Calibration and uncertainty**
1. Rank `assumed` parameters by one-at-a-time sensitivity of the score and of each category risk.
2. Global sensitivity (Morris screening, then Sobol indices) on the top-ranked parameters.
3. Propagate parameter distributions by Monte Carlo; report score intervals and **rank stability** of
   attachment methods (the ranking is more defensible than the absolute score).
4. Calibrate with subject data (interface pressure, skin temperature, limb volume) when available; keep
   the fitted values as new `Param`s with their dataset as the source.

---

## 8. Limitations and assumptions

1. **Population mismatch.** Most published data are transtibial (lower limb). Transfer to the upper limb is an assumption.
2. **Geometry.** Axisymmetric layered cylinder; bony prominences enter only through user-defined Gaussian hotspots.
3. **Tissue law.** Linear small-strain tissue with a two-term Prony relaxation; the nonlinear Ogden/QLV parameters of [R02] are not used directly. Muscle strain above ~0.5 invalidates the small-strain assumption (the code warns).
4. **Dimensionality.** Planar arm motion; only axial force and bending moment reach the interface model; transverse force is not transmitted.
5. **Placeholders.** Prony weights, liner and sock stiffness, attachment parameters, tolerance times, blister and volume constants, remodeling rate, convection coefficients, aggregation weights and grade bounds are `assumed`.
6. **Capillary closing pressure** (≈32 mmHg) is a background value, not yet verified against its original source.
7. **Thermal.** No thermoregulation, sweating or reduced perfusion under pressure; liner conductivity in the thermal model is fixed to polyurethane regardless of the selected liner.
8. **Bone-anchored arms.** Only bone and implant loading is modeled; the skin penetration site, infection and loosening are not, so their score is overstated. They are also the only option with a bone-health category, so comparing them with socket-only methods is approximate.
9. **Vacuum / suction.** Suspension share is sized against the static hanging weight; dynamic loads may exceed it.
10. **Scores.** The compatibility score is a relative index; its weights are placeholders and it has no clinical calibration.
11. **Concurrency.** Intended for one local user: single worker, at most two concurrent simulations, CORS open for development only.

---

## 9. API reference

Base URL `http://127.0.0.1:<port>`. All bodies are JSON; omitted fields use defaults from `/api/defaults`.
Validation errors return HTTP 422, a busy server returns 429.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Server and library versions |
| GET | `/api/defaults` | Default limb, arm, attachments, liners, hotspots, motion, limits |
| GET | `/api/provenance` | Count and list of constants by evidence status |
| POST | `/api/preview` | Geometry, suspension and rigid-body loads (no simulation) |
| POST | `/api/simulate` | Full pipeline → biomechanics, biology, compatibility |
| POST | `/api/compare` | Rank attachment methods for the same limb, arm and motion |

**`POST /api/simulate` request (all fields optional)**

```json
{
  "limb": { "length_m": 0.15, "bone_radius_m": 0.010, "muscle_thickness_m": 0.020,
            "fat_thickness_m": 0.005, "skin_thickness_m": 0.002, "bone_apparent_density_g_cm3": 1.73 },
  "arm": { "components": [ { "name": "hand", "mass_kg": 0.45, "position_m": 0.20, "inertia_cm_kgm2": 0.0 } ] },
  "system": { "attachment": "pin_lock", "liner": "silicone", "sock_plies": 0,
              "interference_mm": null, "implant_radius_mm": null, "pivot_offset_m": null,
              "hotspots": null },
  "motion": { "segments": [ { "duration_s": 60, "angle_deg": 90, "payload_kg": 0.5 } ],
              "repeat": 2, "dt_s": 0.5, "ramp_s": 2.0 },
  "environment": { "ambient_c": 22, "activity_multiplier": 1.0, "couple_volume": true,
                   "include_bone": true, "dt_thermal_s": 2.0, "bone_days": 365 }
}
```

Attachment methods: `self_suspending`, `harness`, `suction_liner`, `pin_lock`, `vacuum`, `osseointegrated`.
Liners: `silicone`, `polyurethane`, `tpe`. `hotspots: null` = defaults, `[]` = none.

**Response (top-level keys of `/api/simulate`):** `limb`, `system`, `loads`, `biomechanics`, `biological`,
`compatibility`, `meta`. Time series are downsampled to ≤ 500 points; pressures in kPa. Limits:
20 000 samples per `/simulate`, 6 000 per `/compare`.

---

## 10. Extending the platform

- **New attachment method:** add a value to `AttachmentMethod` and an entry in `ATTACHMENTS` (`prosthetic.py`); use `cfg.lit(...)` only with a source, otherwise `cfg.asm(...)`.
- **New liner:** add to `LINERS` (thickness and modulus as `Param`s).
- **New tissue property or constant:** add it to `config.py` as a `Param` with source and status, so it appears in the provenance report automatically.
- **New biological model:** add a function in `biological.py` returning a dose or index, include it in `evaluate()` (`risk_scores`), add a category and weight in `compatibility.py`, and add a recommendation rule with its reference.
- **Replace a placeholder with data:** change the `Param` to `cfg.lit(value, unit, "citation")`, add the source to `references.md`, and note the validation test it enables.

---

## 11. Reproducibility

- The simulations are deterministic (no random numbers). Future Monte Carlo work must fix and log seeds.
- Record the git commit, the Python and package versions (`pip freeze > requirements.lock`), and the full request JSON with each reported result.
- Reported figures should include the `compatibility.evidence` block (counts of literature / background / assumed constants) so that readers can see how much of a result rests on placeholders.

---

## 12. Using this repository in a research report

Suggested mapping of report sections to repository parts:

| Report section | Source in the repository |
|---|---|
| Introduction and rationale | §1, `references.md` (topics) |
| Methods: system and load model | §5.1–5.2 |
| Methods: interface and tissue models | §5.3–5.4 |
| Methods: risk aggregation | §5.5 |
| Parameters and data sources | §6, evidence matrix in `references.md` |
| Verification and validation | §7 (report the tests actually run, with results) |
| Results | `/api/simulate` output; cite the request JSON |
| Discussion and limitations | §8 |
| Future work | §13 |

Report rules that keep the work defensible: present the score as a *relative* index; show the
evidence breakdown next to every result; report sensitivity to the placeholder parameters; never
describe results as clinical predictions.

---

## 13. Roadmap

Candidate directions (not commitments):

1. **Evidence:** read the flagged references in full, verify background constants, replace placeholders with upper-limb or subject data.
2. **Verification suite:** implement V1–V7 with `pytest`; add regression tests on stored outputs.
3. **Uncertainty:** sensitivity analysis and Monte Carlo (§7), rank-stability reporting.
4. **Models:** nonlinear tissue law (Ogden/QLV with a confirmed convention), 3-D FEA of the interface, thermoregulation and perfusion loss, edema, implant–skin interface.
5. **Geometry:** patient-specific limb from scans; non-axisymmetric socket.
6. **Bio-adaptive link:** use the digital twin to design and test sensing and adaptive-fit strategies (e.g. adjustable socket volume or pressure) for the mechatronic arm, in simulation first.

---

## 14. Repository layout

```text
human-prosthetic-digital-twin/
├── main.py                  FastAPI server
├── config.py                constants with provenance (Param)
├── simulation/
│   ├── anatomy.py           layered limb model
│   ├── prosthetic.py        arm, attachment, loads, humidity
│   ├── biomechanics.py      interface pressure and shear
│   ├── biological.py        tissue, thermal, blister, volume, bone
│   └── compatibility.py     aggregation, checks, advice, evidence
├── frontend/
│   ├── index.html
│   ├── style.css
│   └── script.js
├── start.sh / stop.sh       background server control (state in .run/)
├── requirements.txt
├── README.md  references.md  LICENSE.md  .gitignore
```

---

## 15. License, citation, disclaimer

- **License:** see `LICENSE.md` (code only; cited publications remain under their own copyright).
- **Citing this software** (adapt after choosing a version and archive, e.g. a tagged release):

  > [Phill Le]. *Human–Prosthetic Digital Twin* (version 0.1.0) [software]. 2026. [repository URL]

- **Disclaimer:** research prototype for modeling studies. It is not a medical device, has not been
  validated against patient data, and must not be used to make or support clinical or prosthetic fitting
  decisions.