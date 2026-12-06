# References and Evidence Register

This file is the evidence register for the Human–Prosthetic Digital Twin. It lists the sources behind
each model component, how much of each source was actually read, and which items still need
verification before they are cited in a report.

## How to use this file

- **IDs:** `R01…` retrieved sources, `B01…` background references recalled without retrieval,
  `S01…` software. The README and the code comments cite these IDs.
- **Evidence level**
  - **E1** – bibliographic data and an excerpt/abstract were seen during a web search (retrieved 2026-12-06). **Full text was NOT reviewed.**
  - **E2** – recalled from background knowledge, never retrieved. Treat as unverified.
  - **E3** – seen only as an entry inside another source's reference list.
- **Rule:** before citing a source in a report, open the full text, confirm the claim, the population
  (lower vs. upper limb) and the units, then change its status to *verified*. Items marked **VERIFY**
  have incomplete bibliographic data (authors, title, year or pages were not visible in the excerpt).
- Page numbers and years not shown in the excerpts were left out or flagged instead of guessed.

---

## 1. Retrieved sources (E1)

### 1.1 Residual limb tissue, interface loading and damage

| ID | Reference | Used for | Notes |
|---|---|---|---|
| R01 | Tönük E, Silver-Thorn MB. Nonlinear viscoelastic material property estimation of lower extremity residual limb tissues. *J Biomech Eng*. 2004;126(2):289–300. doi:10.1115/1.1695575. https://epublications.marquette.edu/bioengin_fac/200 | Two-term Prony form for soft-tissue relaxation | Reports that a two-term Prony series explains most indentation data, but coefficients vary with site and subject. |
| R02 | Sengeh DM, Moerman KM, Petron A, Herr H. Multi-material 3-D viscoelastic model of a transtibial residuum from in-vivo indentation and MRI data. *J Mech Behav Biomed Mater*. 2016. doi:10.1016/j.jmbbm.2016.02.020. arXiv:1602.08956. https://arxiv.org/abs/1602.08956 | Skin–adipose and muscle viscoelastic parameter sets (`config.VISCOELASTIC`) | Second-order Ogden + quasi-linear viscoelasticity, inverse FEA. **Parameter conventions must be confirmed in the full text.** Volume/issue/pages: VERIFY. |
| R03 | Bramley JL. *Investigating the mechanisms of soft tissue damage at the residual limb–socket interface*. PhD thesis, University of Southampton; 2020. doi:10.5258/SOTON/D1672. https://eprints.soton.ac.uk/449009/ | Background on tissue tolerance, ischemia and inflammatory markers | Lower-limb cohort; reports large between-person variation. |
| R04 | Residual limb soft-tissue morphology, composition and response to prosthetic loading. *Ann Biomed Eng*. PMC8671271 (https://pmc.ncbi.nlm.nih.gov/articles/PMC8671271). Possibly the same work as doi:10.1007/s10439-021-02858-0 (https://link.springer.com/doi/10.1007/s10439-021-02858-0). **VERIFY authors, title, year, and that the two links are the same paper.** | Interface pressure and shear ranges; DTI mechanism; individual tolerance | Source of the 0.5–125 kPa and 1–52 kPa ranges (as reported there from other studies). |
| R05 | Finite-element model of a residual limb coupled with a contemporary prosthetic socket. PMC5999538 (https://pmc.ncbi.nlm.nih.gov/articles/PMC5999538). **VERIFY authors, title, year.** | FE reference peaks 98 kPa pressure / 50 kPa shear | Compared by the authors with published interface measurements; transtibial. |
| R06 | Bruton S. *Design, development, and validation of a residual limb evaluation system for the real-time data mapping of the trans-tibial amputee socket–limb interface for prosthetic fitment*. Thesis, University of Cape Town. https://open.uct.ac.za/bitstreams/9030b4bb-da46-43ff-9051-52b0899d0e5f/download (degree and year: VERIFY) | 100 kPa pressure guideline | Based on pressure sores observed in 24 limb regions of a transtibial cohort. |
| R20 | Bramley JL, Worsley PR, Bostan LE, Bader DL, Dickinson AS. Establishing a measurement array to assess tissue tolerance during loading representative of prosthetic use. Preprint. https://eprints.soton.ac.uk/437445/ (journal and year: VERIFY) | Tissue-tolerance measures; ischemia and inflammation markers | Notes elevated temperature and humidity at the interface reduce tolerance. |
| R24 | Devin K, Tang J, Moser D, Jiang L. Assessing socket fit effects on pressure and shear at a transtibial residuum/socket interface. *Appl Bionics Biomech*. 2023;3257059. doi:10.1155/2023/3257059. https://eprints.soton.ac.uk/480479/ | Effect of fit level on interface pressure and shear | Small fit changes alter site-specific pressure and shear. |

### 1.2 Finite-element modeling practice

| ID | Reference | Used for | Notes |
|---|---|---|---|
| R18 | Steer JW, Worsley PR, Browne M, Dickinson AS. Key considerations for finite element modelling of the residuum–prosthetic socket interface. Preprint, engrXiv. https://engrxiv.org/preprint/download/858/1864/1289 (published version: VERIFY) | Planned FEA phase; choice of tissue models | Compares tissue material models from the literature. |
| R19 | Steer JW, Worsley PR, Dickinson AS (and co-authors: VERIFY). Review on finite-element modelling of the residuum–prosthesis interface (title: VERIFY). https://eprints.soton.ac.uk/405822/ | Overview of modeling, time-dependent tissue properties, pain thresholds | Table of contents lists sections on interface modeling and time-dependent tissue properties. |

### 1.3 Thermal behavior and liners

| ID | Reference | Used for | Notes |
|---|---|---|---|
| R07 | Mathur N, Glesk I, Buis A. Skin temperature prediction in lower limb prostheses. *IEEE J Biomed Health Inform*. 2016;20(1):158–165. doi:10.1109/JBHI.2014.2368774. https://strathprints.strath.ac.uk/50368/ | Liner and socket conductivities (PU 0.19, thermoset 0.14 W/m·K) | Conductivity values appear in the accepted-manuscript text (Glasgow eprints 197286). |
| R08 | Mathur N, Glesk I, Buis A. Thermal time constant: optimising the skin temperature predictive modelling in lower limb prostheses using Gaussian processes. *Healthc Technol Lett*. 2016;3(2):98–104. doi:10.1049/htl.2015.0023. https://strathprints.strath.ac.uk/55367/ | Thermal time constant of a 5 mm PU liner (3.1 min) | Also supports the idea that liner temperature tracks skin temperature. |
| R09 | Peery JT, Klute GK, Blevins JJ, et al. A three-dimensional finite element model of the transtibial residual limb and prosthetic socket to predict skin temperatures. *IEEE Trans Neural Syst Rehabil Eng*. 2006;14:336–343. doi:10.1109/TNSRE.2006.881532 | Thermal validation target (mean within ≈0.3 °C) | Resting, no mechanical loading; five subjects; silicone liner + wool sock + carbon socket. |
| R10 | Williams et al. The effect of liner design and materials selection on prosthesis interface heat dissipation. *Prosthet Orthot Int*. doi:10.1177/0309364617729923. https://journals.sagepub.com/doi/abs/10.1177/0309364617729923 (full author list, year: VERIFY) | Statement that liner material alone is unlikely to fix heat dissipation | Phantom experiments, not on limbs. |

### 1.4 Friction and blisters

| ID | Reference | Used for | Notes |
|---|---|---|---|
| R25 | Klaassen M. Static friction behaviour of skin with relevance to pressure ulcer prevalence. PhD thesis, University of Twente, 2018 (title as seen in the search result: VERIFY). https://www.utwente.nl/en/events/2018/9/132842/phd-defence-michel-klaassen | IL-1α shear threshold; temperature and humidity effects on friction; silicone liner surfaces | Threshold varies between individuals. |
| R26 | Friction blister causation: repetitive shear deformation (not surface rubbing). PMC10783477. https://pmc.ncbi.nlm.nih.gov/articles/PMC10783477 (**VERIFY authors, title, year**) | Blister model built on shear cycles | Foot-focused. |
| R27 | Review of skin friction at the skin–textile interface. PMC8948776. https://pmc.ncbi.nlm.nih.gov/articles/PMC8948776 (**VERIFY**) | Humidity and moisture effects on friction | Review. |
| R28 | Skin friction modeling and the role of layered skin structure. PMC6961497. https://pmc.ncbi.nlm.nih.gov/articles/PMC6961497 (**VERIFY**) | Humidity softens the stratum corneum and raises friction | Cautions about assigning friction coefficients in simulations. |
| R29 | Franklin et al. Comparison of the friction behaviour of occluded human skin and synthetic skin in dry and moist conditions. *Tribol Trans*. 2016. https://eprints.whiterose.ac.uk/112503/ (authors, volume, pages: VERIFY) | Dry vs. moist skin friction | Forearm skin; useful for upper-limb relevance. |
| R30 | Finite-element model of an existing friction blister (effects of friction coefficient and material stiffness). eScholarship. https://escholarship.org/uc/item/6bj343h8 (**VERIFY**) | Context: friction coefficient does not map monotonically to stress | Not used numerically. |

### 1.5 Bone adaptation and osseointegrated implants

| ID | Reference | Used for | Notes |
|---|---|---|---|
| R11 | Huiskes R, Weinans H, Grootenboer HJ, Dalstra M, Fudala B, Slooff TJ. Adaptive bone-remodeling theory applied to prosthetic-design analysis. *J Biomech*. 1987:1135–1150 (volume/issue: VERIFY). https://repub.eur.nl/pub/15267/ | SED-driven remodeling rule | Stress shielding and resorption depend on implant rigidity and bonding. |
| R12 | Huiskes R, Weinans H, van Rietbergen B. The relationship between stress shielding and bone resorption around total hip stems and the effects of flexible materials. *Clin Orthop Relat Res*. 1992;(274). https://repub.eur.nl/pub/15376/ (pages: VERIFY) | Flexible stems reduce stress shielding | Hip stems; trend transfers qualitatively. |
| R13 | Huiskes R. Computational theories of bone modeling and remodeling. In: *AMAS Workshop on Modelling in Biomechanics (MIB'03)*, Warsaw; 2003:53–97. https://rcin.org.pl//Content/67627/PDF/WA727_25777_56149_Huiskes-Computational.pdf | General form `dM/dt = f·(u − k·u₀)` | Lecture-style review. |
| R14 | van Lenthe GH, de Waal Malefijt MC, Huiskes R. Stress shielding after total knee replacement may cause bone resorption in the distal femur. *J Bone Joint Surg Br*. https://core.ac.uk/download/16113898.pdf (year, volume, pages: VERIFY) | Carter–Hayes relation `E = 3790 ρ³` MPa as used in remodeling | The relation originates elsewhere (see B04). |
| R15 | Piccinini M, Cugnoni J, Botsis J, et al. Numerical prediction of peri-implant bone adaptation: comparison of mechanical stimuli and sensitivity to modeling parameters. *Med Eng Phys*. 2016;38(11):1348–1359. https://infoscience.epfl.ch/entities/publication/45f6bd0d-3dd3-4a65-8661-5019985bf6d0 | Alternative stimuli (octahedral shear strain); lazy-zone sensitivity | Rat tibia data. |
| R16 | Comparative finite-element analysis of bone failure and load transfer of osseointegrated prostheses fixations. *Ann Biomed Eng*. 2010;38(7):2418–2427. doi:10.1007/s10439-010-9966-9. PMC2882037 (authors: VERIFY) | Effect of percutaneous implants on bone stress and SED | Transfemoral. |
| R17 | Implant stem stiffness and periprosthetic bone strain (validated in silico model, ITAP design). *Ann Biomed Eng*. doi:10.1007/s10439-020-02456-6 (authors, year: VERIFY) | Stem flexibility vs. apposition/resorption | Transfemoral. |

### 1.6 Residual limb volume and fit

| ID | Reference | Used for | Notes |
|---|---|---|---|
| R21 | Review on residual limb volume management. PMC4423813. https://pmc.ncbi.nlm.nih.gov/articles/PMC4423813 (**VERIFY authors, title, year**) | Daily volume fluctuation in mature limbs; sources of volume change | Fluctuation magnitude varies between individuals. |
| R22 | Study/review on socks and volume accommodation. PMC4431546. https://pmc.ncbi.nlm.nih.gov/articles/PMC4431546 (**VERIFY**) | Adding socks can raise interstitial pressure and reduce volume further | Basis of the sock-related recommendation. |
| R23 | Study of daily fluid volume change and accommodation methods. PMC7447528. https://pmc.ncbi.nlm.nih.gov/articles/PMC7447528 (**VERIFY**) | Temporary doffing may outperform adding socks | Lower-limb cohort. |
| R31 | Modular adjustable prosthetic volume compensation system. US patent publication 11986403. (grey literature) | Statement that volume loss depends on pressure and time under pressure | **Not peer reviewed.** Use only as supporting context. |

---

## 2. Background references (E2, not retrieved: verify before citing)

| ID | Reference | Used for | Status |
|---|---|---|---|
| B01 | Pennes HH. Analysis of tissue and arterial blood temperatures in the resting human forearm. *J Appl Physiol*. 1948;1(2):93–122. | Bioheat equation | Recalled; verify. |
| B02 | Landis EM. Micro-injection studies of capillary blood pressure in human skin. *Heart*. 1930;15:209–228. | Capillary closing pressure (~32 mmHg) | Recalled; verify. **The value is only recalled, not confirmed.** |
| B03 | Reswick JB, Rogers JE. Experience at Rancho Los Amigos Hospital with devices and techniques to prevent pressure sores. In: Kenedi RM, Cowden JM, eds. *Bedsore Biomechanics*. 1976:301–310. | Pressure–time tolerance concept | Recalled; verify. |
| B04 | Carter DR, Hayes WC. The compressive behavior of bone as a two-phase porous structure. *J Bone Joint Surg Am*. 1977;59(7):954–962. | Origin of the modulus–density relation | Recalled; verify. |
| B05 | Fung YC. Biomechanics: Mechanical Properties of Living Tissues. Springer (quasi-linear viscoelasticity). Mentioned in the retrieved indentation literature (core.ac.uk/download/357562552.pdf). | QLV theory | Edition and year: VERIFY. |
| B06 | Frost HM. The mechanostat concept. | Lazy zone / mechanostat | Mentioned in R15; original not seen. |
| B07 | Tissue thermal properties (density, conductivity, specific heat, metabolic heat, perfusion) and blood properties in `config.TISSUES`, `BLOOD_*`. | Pennes model inputs | Textbook/IT'IS-type values recalled; **identify and cite the source database.** |

---

## 3. Software

| ID | Reference | Notes |
|---|---|---|
| S01 | Harris CR, et al. Array programming with NumPy. *Nature*. 2020;585:357–362. | Verify before citing. |
| S02 | Virtanen P, et al. SciPy 1.0: fundamental algorithms for scientific computing in Python. *Nat Methods*. 2020;17:261–272. | Verify before citing. |
| S03 | FastAPI (S. Ramírez) and Pydantic documentation; cite the exact versions from `requirements.lock`. | No paper; use version and URL. |

---

## 4. Evidence matrix: model component → constants → sources

| Model component | Parameter (module) | Value | Refs | Status | Validation target / remark |
|---|---|---|---|---|---|
| Interface pressure range | `INTERFACE_PRESSURE_MIN/MAX` (config) | 0.5 / 125 kPa | R04 | literature | A1; a range reported across studies, not a limit |
| Interface shear range | `INTERFACE_SHEAR_MIN/MAX` | 1 / 52 kPa | R04 | literature | A1 |
| Pressure guideline | `PRESSURE_SAFE_GUIDELINE` | 100 kPa | R06 | literature | Transtibial cohort |
| FE reference | `FE_VALIDATION_PEAK_*` | 98 kPa / 50 kPa | R05 | literature | A2; like-for-like only with matched geometry |
| Capillary closing pressure | `CAPILLARY_CLOSING_PRESSURE` | ≈32 mmHg | B02 | **background** | Verify the original source |
| Viscoelastic sets | `VISCOELASTIC` | see README §6 | R02 | literature | Convention unverified; not used in a constitutive law yet |
| Prony form | `PRONY_*` (biomechanics) | g₁ 0.35, g₂ 0.25, τ₂ 60 s | R01 (form only) | **assumed** | A5 |
| Fast Prony time constant | `PRONY_TAU_FAST` | 0.34 s | R02 | assumed | Borrowed value, unverified convention |
| Liner conductivity (PU) | `LINER_CONDUCTIVITY_PU` | 0.19 W/m·K | R07 | literature | A3 |
| Socket conductivity | `SOCKET_CONDUCTIVITY_THERMOSET` | 0.14 W/m·K | R07 | literature | A3 |
| Liner time constant | `LINER_THERMAL_TIME_CONSTANT_PU_5MM` | 3.1 min | R08 | literature | A4 |
| Thermal tolerance | `THERMAL_MODEL_VALIDATION_TOLERANCE` | ≈0.3 °C | R09 | literature | A3 |
| Tissue thermal properties | `TISSUES[*]` | — | B07 | background / assumed | Cite a property database |
| Bone modulus relation | `BONE_MODULUS_*` | 3790 · ρ³ MPa | R14, B04 | literature | Original not read |
| Remodeling rule | `BONE_REMODEL_RATE`, `BONE_LAZY_ZONE_HALF_WIDTH` | placeholders | R11–R13, R15 | **assumed** | A6 (trend only) |
| Ischemia / DTI tolerance | `ISCHEMIA_TOLERANCE_TIME`, `DTI_*` | placeholders | R03, R04 (mechanism) | **assumed** | Needs calibration |
| Blister model | `BLISTER_*` | placeholders | R25, R26 | **assumed** | Person-specific threshold |
| Friction vs. humidity | `FRICTION_*` | placeholders | R25, R27–R29 | **assumed** | Direction supported, magnitude not |
| Volume dynamics | `VOLUME_*` | placeholders | R21–R23, R31 | **assumed** | A7 |
| Attachment parameters | `ATTACHMENTS` (prosthetic) | placeholders | — | **assumed** | Use device data |
| Aggregation weights, caps, grades | `CATEGORY_WEIGHTS`, … (compatibility) | placeholders | — | **assumed** | Choose by stakeholder or data; report sensitivity |

---

## 5. Verification checklist (open items)

- [ ] Resolve all **VERIFY** bibliographic fields (R02, R04, R05, R06, R10, R12, R14, R17–R23, R26–R30).
- [ ] Confirm that PMC8671271 and doi:10.1007/s10439-021-02858-0 are the same paper (R04).
- [ ] Read R02 in full: Ogden/QLV conventions for `c, m, γ, τ`.
- [ ] Verify the capillary closing pressure and its original source (B02).
- [ ] Identify the source database for tissue thermal properties (B07).
- [ ] Find upper-limb (transradial / transhumeral) data for interface pressure, tissue stiffness, volume change and skin temperature.
- [ ] Replace each `assumed` constant that drives the score with sourced or calibrated values.
- [ ] Add BibTeX entries once the bibliographic data are verified.

## 6. Suggested reading order for new contributors

1. R04, R03 – what tissue damage at the interface looks like and how tolerance varies.
2. R01, R02 – tissue mechanics and how the viscoelastic parameters were obtained.
3. R07–R09 – thermal behavior and the validation target for the thermal model.
4. R11–R13, R15 – bone remodeling rules and stimulus choices.
5. R21–R23 – limb volume change and fit management.
6. R18, R19 – before moving from analytical models to finite-element analysis.