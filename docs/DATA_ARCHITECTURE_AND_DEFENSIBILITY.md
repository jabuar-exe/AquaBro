# Data Architecture & Defensibility — Past-Demo Roadmap

Status: **design, not yet built.** This is the plan for when AquaBro graduates
from a single-tank demo to a real, multi-tank deployment. Nothing here is
implemented yet; it is deliberately scoped so the current demo keeps working
untouched while these land incrementally.

The thesis: **the architecture is copyable; the calibration history is not.**
Anyone can rebuild the FastAPI loop, the FSM, and the ammonia math (it's a
1975 textbook formula — see `math_models.py`). What competitors cannot copy is
the correlation, captured from real deployments, between *probe drift*, *photo
variance*, and *vision misreads* on your specific tanks. That dataset is the
moat. Today the system computes a final state and throws the evidence away.
The single most important change below is #3: start capturing that evidence,
versioned, from day one.

---

## 1. Make critical state recoverable

**Today:** FSM state, hardware state, the cumulative energy meter, and the NH₃
history all live in memory on the `Engine` instance (`engine.py`). Postgres is
used only for append-only logs (`TelemetryLog`, `AutoFeedLog`, `AgentEvent`).
A process restart resets the tank's world to `NORMAL` / all-clear — during a
real incident that is a safety regression, not just an inconvenience.

**Plan:**
- Persist a compact `EngineState` row (FSM, hardware, energy_wh, last N NH₃
  samples, active manual-holds) on every tick or every state transition.
- On startup, rehydrate from the last row before starting the loop.
- Keep it write-behind so a DB stall never blocks the control loop (the loop
  already treats persistence as best-effort — preserve that).

This is the smallest change and the highest safety value; do it first.

## 2. Move telemetry to a time-series-native store

**Today:** telemetry goes into a generic relational `TelemetryLog` table with
no retention or downsampling policy. At one tank every 2 s that's ~1.3M rows a
month; at a fleet it does not hold.

**Plan (matches the rulebook's data appendix):**
- Hot path: a time-series-native store (TimescaleDB hypertable, or QuestDB) for
  recent high-resolution probe streams, with a continuous-aggregate rollup
  (1 s → 1 min → 1 h) and a retention policy set *up front*.
- Cold path: roll old high-res data to object storage (S3/R2) as Parquet.
- Use delta/differential encoding — probe values move slowly; storing full
  precision every tick is wasteful.
- **Multi-tenant partitioning by tank/customer from day one.** Retrofitting
  isolation later is an expensive rewrite. Every row carries `tank_id` already;
  make it a partition key, not just a column.

> ⚠️ This changes a core dependency (Postgres → Timescale/QuestDB) and the
> deployment (`docker-compose`). Per rulebook §5 that's a decision, not a
> detail — get explicit sign-off before switching the datastore.

## 3. Capture the moat: drift × vision-variance × misread, with lineage

This is the defensible asset. Everything above is table stakes; this is the
part no competitor can copy.

**What to capture, per tick, per tank:**
- Raw probe reading **and** the verified/corrected value (the delta is *drift*).
- The vision assessment **and** a confidence/variance estimate (see the
  research roadmap — the motion detector currently emits a point estimate with
  no uncertainty).
- The verification verdict from `agents/telemetry.py` (sensor-fault vs.
  confirmed-hypoxia vs. accepted) — this is the label.
- Whether a human later *corrected* that verdict (feedback loop).

**Lineage — non-negotiable for defensibility and debugging:**
- Every vision confidence score must be traceable to a specific model version
  and calibration dataset. Wire DVC or MLflow so a score is never a bare float
  — it's `(value, model_version, calibration_ref)`.
- Version the *calibration history itself*, not just the final model. The
  correlation between probe drift and vision misreads on real tanks is the
  training signal that makes anomaly detection improve with every customer —
  the closest thing this product has to a network effect. Design that schema
  now (tank type, bioload, water params as dimensions) rather than bolting it
  on.

**Keep the fusion logic closed and versioned.** Ingestion protocols stay open
and standard (MQTT for probes, standard image upload for vision) so hardware
partners are easy to onboard — *open at the edges, locked at the core*. The
confidence-scoring / sensor-reconciliation logic in `agents/telemetry.py` and
`agents/causal.py` should sit behind a versioned internal API and never be
exposed as a swappable generic component, even internally.

## 4. Event-driven backbone

**Today:** ingestion and fusion are in one process; adding a sensor type means
editing the tick. **Plan:** put an event bus (Kafka, or lighter Redpanda)
between ingestion and fusion so new sensor modalities don't require
re-architecting the pipeline. Edge-side pre-filtering / quantized on-device
vision cuts bandwidth before frames ever reach the cloud.

---

## Sequencing

1. **State recovery (#1)** — small, safety-critical, no new infra.
2. **Lineage capture (#3, capture only)** — start logging drift/variance/verdict
   tuples into the *existing* Postgres now, even before the time-series
   migration. You cannot backfill a moat; every day not capturing is lost data.
3. **Time-series migration (#2)** — needs sign-off (datastore + deploy change).
4. **Event backbone (#4)** — only once a second sensor modality is real.

See [`RESEARCH_ROADMAP.md`](RESEARCH_ROADMAP.md) for the ML/CV work that
produces the confidence scores this architecture is built to version.
