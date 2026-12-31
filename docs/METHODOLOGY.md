# Experiment methodology

Part 1 describes Phase 1 and is unchanged. [Part 2](#part-2-phase-2) describes what Phase 2 does differently.

# Part 1: Phase 1

**Question.** Does taking telemetry health into account make a detector more reliable when infrastructure fails?

**Success criterion, set before the test sessions were scored.** The health-aware system must have fewer silent misses than the conventional detector **and** fewer than control strategies that withhold the same number of verdicts. *Outcome: the first part holds from moderate fault levels up; the second fails against the confidence control for most faults.*

## Data splits

| Split | Sessions | Used for |
|---|---|---|
| Train | 1 × 15 min | Fitting models, typical log volumes |
| Validation | 1 × 15 min | Alert thresholds, health limits |
| Test | 5 × 10 min | Final measurement only |

Each session is a separate recording with its own seed and clients. Code refuses to run if two sessions share a client or event. `password_spray` appears only in the test sessions.

## Unit and labels

One unit is one client in one 10-second window. It counts as an attack if at least one attack request happened in it. Units come from the *undamaged* recording, so clients that vanish in an outage still count; the report shows how many.

## Fair comparison

- All detectors use the same threshold rule: the 99th percentile of their own benign validation scores.
- Each system sees the same damaged data.
- Rates are computed only over known values, and unknown averages use the training median. The conventional detector is a reasonable one, not a straw man.

## Faults

Active from second 120 to 480 of each 600-second session. Five seeds per setting; outages contain no randomness, so they run once per session.

| Fault | Intensity means |
|---|---|
| Missing fields | Share of values blanked |
| Delayed events | Share arriving 5-30 s late, which also reorders them |
| Missing records | Share of events lost |
| Source outage | Share of the fault period with one source silent |
| Duplicates | Share of events delivered twice |

## Metrics

| Metric | Definition |
|---|---|
| Recall (strict) | Attacks alerted ÷ all attacks. **A withheld attack counts as undetected.** |
| Silent miss rate | Attacks labelled NORMAL ÷ all attacks |
| Legitimate units withheld | Benign units withheld ÷ all benign units |
| Withheld per hour | Verdicts an analyst would face, and the share that are attacks |
| Coverage | Units that received a verdict ÷ all units |

`runs.csv` also has selective recall and F1 (decided units only). Do not quote them without coverage.

## Controls at equal coverage

All strategies keep exactly the same alerts and withhold exactly the same number of NORMAL verdicts.

- **Confidence:** the scores closest to the threshold. Unseen clients have no score and rank last.
- **Random:** computed as an exact expected value, not sampled.
- **Health, then confidence:** worst telemetry first, score as tie-break.

All rankings look at the whole session at once, which a live system could not do. This applies equally to every strategy in section 3b. In 3a it favours the confidence control, because the layer itself decides window by window.

## Variability

Seeds are averaged within a session first, then the mean and standard deviation are taken over the five sessions. Counting 25 session-seed runs as independent would overstate certainty. No significance test is reported: five sessions from one generator are too few to support one.

## Reproducibility

Training and all experiments were run twice from the published dataset and produced byte-identical result files on the same machine. Other platforms or library versions may differ in small ways. Recording new traffic will **not** reproduce the dataset exactly, because the timings are real; only the traffic plan is seeded.

The test sessions have now been seen. Anyone who changes the method in response to these results should record new test sessions before claiming an improvement.

# Part 2: Phase 2

**Question.** Can a more selective design keep the warning without withholding almost everyone, and can it detect attacks that the conventional detector misses?

## Fresh data

Reading the Phase 1 results shaped the Phase 2 design, so those test sessions can no longer give an unbiased answer. Six new sessions were recorded before the design was finished.

| Session | Used for |
|---|---|
| `train` (Phase 1) | Training the backup models |
| `val` (Phase 1) | Unchanged Phase 1 threshold and health limits |
| `p2val` (new) | Every Phase 2 design choice and limit |
| `p2test1` to `p2test5` (new) | Final measurement only |

What was changed after looking at `p2val`:

1. Clients that are often idle are no longer expected to be present.
2. The "too incomplete" rule became "a needed field is missing from all of at least three events".
3. During an auth outage, only clients that used `/login` are withheld.

After the first full test run, two things changed: the "incident closed" time no longer counts incidents that ended before the fault did, and a crash during total silence of both logs was fixed. No threshold or rule changed, and both runs were made with the same models.

## Ground truth stays outside

1. `replay()` feeds events to the live engine in arrival order. It has no parameter for labels.
2. `score_table()` joins the verdicts with labels afterwards.

The scored set is every client-window with real activity, plus every one the engine judged. Real activity the engine never knew about is kept as NO_VERDICT, and for an attack that is a silent miss.

Tests check that changing every label changes no verdict, and that the engine module does not refer to labels.

## Where limits come from

| Limit | Rule |
|---|---|
| Main alert threshold | Unchanged from Phase 1 |
| Backup alert thresholds | 99th percentile of benign scores in `p2val` with the other log removed |
| Borderline band | Withholds a further 2% of benign validation units when healthy, 10% when degraded |
| Confidence baseline | Withholds a further 10% of benign validation units |

The budgets (2%, 10%) are choices about acceptable workload, not results. That is why the matched comparison matters.

## Matched comparison

Within each run, every strategy withholds exactly as many verdicts as the hybrid did.

- *Random*, *Phase 1 health* and *Confidence* keep the Phase 1 model's alerts.
- *Hybrid* keeps its own.
- *Hybrid models + confidence* keeps the hybrid's alerts but withholds by plain confidence. If the hybrid does not beat this, its gain comes from the models and not from its withholding rules.

The controls rank all windows of the fault period at once, which a live system could not do, so they are somewhat favoured. The confidence results in section 1 of the tables have no such advantage.

## Faults and repeats

Three seeds per setting, averaged within each session before the spread across the five sessions is computed. Two combined faults were added: missing fields with delays, and an auth outage with lost records.
