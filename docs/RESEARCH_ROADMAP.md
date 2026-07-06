# Research Roadmap — Applying the State of the Art to AquaBro

Status: **analysis + plan.** No fusion/vision code has been changed. Per the
rulebook's data appendix, changes to the fusion logic, confidence scoring, or
data schema are high-scrutiny and need explicit sign-off — this document
proposes them; it does not apply them.

The goal: take what the leading precision-aquaculture companies and recent
research actually do, and map it onto AquaBro's specific code, ordered by
value-to-effort. AquaBro's species is **tilapia (Oreochromis niloticus)** in a
**RAS** — which happens to be exactly where several 2024–2026 papers focus.

---

## Who's doing what, and what's transferable

| Player | What they do | The transferable idea |
|---|---|---|
| **Tidal (Alphabet X, now independent)** | 360° underwater cameras + machine perception to model fish behaviour over time and automate feeding to hunger level | Behaviour is a *control input*, not just a readout — close the loop from vision → feed rate |
| **Aquabyte** | Biomass/weight estimation + lice counting from stereo vision; 2-week forecasts | Estimate biomass, don't hard-code it; forecast, don't just alarm on the present |
| **ReelData / Manolin** | RAS-focused analytics; health/appetite prediction; moving from single tools to decision-support ecosystems | Population baselines across tanks; predictive health, not reactive alarms |
| **UMITRON** | Fish Appetite Index — real-time appetite score from video, robust across camera positions | Turn the raw activity index into a calibrated, decision-grade index |

Sources are listed at the bottom.

---

## Where AquaBro is today (grounding the gaps)

- **Vision** (`vision/detector.py`): the default `MotionDetector` is
  frame-differencing — foreground-ratio → activity index, blob count → fish
  count. It emits **point estimates with no uncertainty**, and `fish_count` is
  "moving blobs above min_area," which double-counts and drops still fish. A
  `YoloDetector` drop-in exists but ships no weights.
- **Sensor fusion** (`agents/telemetry.py`): a good, cheap heuristic —
  DO≈0 + stable pH + no lethargy ⇒ sensor fault, substitute
  **last-known-good**. But "last-known-good" is a step function; it doesn't
  model drift or quantify how much to trust the reading.
- **Ammonia** (`math_models.py`): correct textbook chemistry, but a single
  global 0.05 mg/L threshold regardless of species, life-stage, or acclimation.
- **TAN** (`agents/context.py`): a linear feed→ammonia proxy, not a biofilter
  model.

---

## Prioritized improvements

### P1 — Replace last-known-good with an Extended Kalman Filter + uncertainty
**Why:** this is the moat logic, and the state of the art is directly
applicable. A March 2026 framework fuses low-cost and high-precision DO sensors
using **Gaussian Process Regression for nonlinear bias modelling + Extended
Kalman Filtering** for recursive state estimation, giving adaptive sensor
weighting and *principled uncertainty quantification* under environmental
variability. Commercial optical probes with auto-wipers hold drift < 0.05 mg/L
over 30 days — so drift is real, slow, and modellable.

**On AquaBro:** replace the step-function substitution in `telemetry.verify`
with a small EKF over `(DO, pH, temp)` that (a) tracks slow drift, (b) outputs
a variance, and (c) makes the sensor-fault decision a likelihood test instead
of a hard `DO ≤ 0.5` threshold. The variance becomes the confidence score the
data-architecture doc wants to version. **High-scrutiny — needs sign-off.**

### P2 — Give the vision assessment a confidence, and count fish properly
**Why:** every leading player treats vision output as a *calibrated* signal.
AquaBro's activity index is a decision-grade input (it gates hypoxia
confirmation) but carries no confidence, and blob-counting is not fish-counting.

**On AquaBro:**
- Train/ship real `YoloDetector` weights on the Zenodo tilapia clips; add a
  lightweight tracker (ByteTrack/SORT) so `fish_count` is tracked identities,
  not per-frame blobs.
- Emit a confidence/variance alongside `activity_index` (schema change —
  coordinate with the lineage work in the data-architecture doc).
- Calibrate the raw activity index into a UMITRON-style **appetite/behaviour
  index** that's stable across lighting and camera position.

### P3 — Behaviour-driven feeding (close the Tidal/UMITRON loop)
**Why:** feed is the dominant operating cost and the dominant ammonia source.
AquaBro already *locks* the feeder reactively on toxicity; the SOTA is to
*modulate* feed proactively from appetite + water quality. A 2024
Oreochromis-niloticus RAS study drives feeding from a **feed-conversion-ratio
(FCR) ML model**; an arXiv tilapia study integrates CV + IoT for optimized
feeding.

**On AquaBro:** add an FCR/appetite-aware feed-rate policy in `agents/action.py`
that sets rate from `(appetite_index, NH₃ slope, DO headroom)` — not just the
binary LOCK it does now. Track realized FCR as a headline KPI.

### P4 — Species/life-stage-aware thresholds + short-horizon forecasting
**Why:** Aquabyte sells *2-week forecasts*; AquaBro alarms only on the present.
And a single 0.05 mg/L NH₃ limit ignores that tolerance is species- and
stage-specific.

**On AquaBro:**
- Make `NH3_THRESHOLD`, DO, pH, and temp bands a per-species/per-stage config
  profile (tilapia is hardy — its real limits differ from salmonids).
- The system already computes an NH₃ least-squares slope (`toxicity_slope`);
  extend it to a short-horizon forecast ("toxic in ~4 min at current climb")
  so the FSM can pre-empt, not just react.

### P5 — Cross-tank population baselines (the network effect)
**Why:** ReelData/Manolin's advantage is fleet data. Anomaly detection that
learns a per-(tank-type, bioload, water-param) baseline improves with every
customer.

**On AquaBro:** once multi-tenant storage exists (data-architecture doc #2),
compute population baselines and flag per-tank deviations. This is where the
captured drift×variance dataset pays off.

---

## Sequencing vs. the data architecture

P1 and P2 *produce* the confidence scores; the data-architecture doc's lineage
capture (#3) *versions* them; P5 *consumes* the fleet dataset. So the order is:
start lineage capture now (cheap, additive) → P1/P2 behind sign-off → P3/P4 →
P5 once multi-tenant storage lands.

---

## Sources

- [Machine Vision for Welfare Monitoring in Aquaculture (Wiley, 2025)](https://onlinelibrary.wiley.com/doi/full/10.1002/aff2.70036)
- [Aquabyte — biomass, lice, forecasts](https://www.aquabyte.ai/about-us)
- [Tidal — Google X moonshot, behaviour modelling & feeding](https://x.company/projects/tidal/) · [TidalX](https://www.tidalx.ai/en)
- [Hybrid ML + Extended Kalman Filter for DO sensor fusion (ScienceDirect, Mar 2026)](https://www.sciencedirect.com/science/article/abs/pii/S0263224126007426)
- [Data fusion in aquaculture WSNs (PMC)](https://pmc.ncbi.nlm.nih.gov/articles/PMC6263631/)
- [Aquaculture DO monitoring: optical sensors, RAS, drift (WizSensor)](https://wizsensor.com/aquaculture-dissolved-oxygen-monitoring-guide/)
- [UMITRON Fish Appetite Index](https://www.prnewswire.com/news-releases/aquaculture-technology-provider-umitron-launches-fish-appetite-index-fai-the-worlds-first-real-time-ocean-based-fish-appetite-detection-system-300897720.html)
- [Intelligent RAS for Oreochromis niloticus — FCR-based ML (IJISAE)](https://www.ijisae.org/index.php/IJISAE/article/view/4573)
- [Precision Aquaculture: CV + IoT for tilapia feeding (arXiv)](https://arxiv.org/html/2409.08695v3)
- [How real-time monitoring transforms feed efficiency (Global Seafood Alliance)](https://www.globalseafood.org/advocate/how-real-time-monitoring-transforms-feed-efficiency-in-precision-aquaculture/)
