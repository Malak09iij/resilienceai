# Phase 2 findings

This page explains the results. The complete generated tables are in [results/phase2/RESULTS_PHASE2.md](../results/phase2/RESULTS_PHASE2.md). Figures are means over five held-out sessions, during the fault.

## Did the hybrid approach work?

**Partly.** It detects more attacks when a log goes silent and withholds far less legitimate activity than Phase 1. It does not improve detection under partial damage, and its rules for *what to withhold* are usually worse than plain model confidence.

## 1. Detection improved only when a log was silent

| Fault | Conventional recall | Hybrid recall | Conventional FPR | Hybrid FPR |
|---|---|---|---|---|
| Auth log silent | 73.8% | 85.1% | 0.8% | 1.3% |
| Gateway log silent | 0.0% | 27.0% | 0.0% | 0.8% |
| Auth silent, 50% of other records lost | 44.4% | 63.9% | 0.3% | 1.5% |
| 50% of values missing | 66.9% | 66.9% | 1.1% | 1.1% |
| 50% of events delayed | 67.9% | 67.9% | 1.5% | 1.5% |

The gain comes from the backup models. In an auth outage, detection of slow brute-force attacks rose from 29.7% to 76.2%.

In a gateway outage the auth-only model found 91.2% of fast and 47.5% of slow brute-force windows. It found no password spraying: it had never seen that attack, and one failure each for many users probably looks like an office with several people. Scraping and content discovery leave nothing in the auth log, so no model could find them there.

## 2. Far less was withheld than in Phase 1

| Fault | Phase 1: legitimate withheld | Hybrid |
|---|---|---|
| 30% of values missing | 97.2% | 11.2% |
| 50% of values missing | 98.9% | 17.7% |
| Auth log silent | 99.2% | 46.3% |
| Gateway log silent | 97.3% | 96.5% |

This has a cost. With half the values missing, Phase 1 had no silent misses because it judged almost nobody. The hybrid had 5.8%.

## 3. Confidence remains the better withholding rule under partial faults

Everyone withholds the same number of verdicts. Lower is better.

| Fault | Phase 1 health | Confidence | Hybrid | Hybrid models + confidence |
|---|---|---|---|---|
| 50% of values missing | 26.9% | 3.9% | 5.8% | 3.9% |
| 70% of events delayed | 33.5% | 7.0% | 14.3% | 7.0% |
| Auth log silent | 14.4% | 0.4% | 1.2% | 0.8% |
| Gateway log silent for half the period | 6.8% | 15.1% | 3.9% | 15.1% |
| Auth silent, 50% of other records lost | 30.9% | 6.4% | 5.6% | 5.9% |

**Why.** Damage usually lowers an attack's score without erasing it, so the attack ends up just below the threshold, exactly where a confidence rule looks. The hybrid spends part of its budget on clients with missing evidence, and most of those are harmless:

| Reason for withholding | Share that were attacks |
|---|---|
| Score close to the threshold | 20.8% |
| Steady client disappeared | 3.7% |
| Needed field always missing | 1.5% |
| Evidence is in a silent log | 0.8% |

**Where health helps.** When the gateway log is silent for part of the period, many clients leave no score at all. The hybrid won in 5 of 5 sessions there.

## 4. A promising idea that failed

Training on deliberately damaged copies of the data seemed the natural way to improve partial faults. On validation data it lowered recall on damaged data from 69.8% to 65.2% and on clean data from 86.4% to 74.1%. The likely reason is that damaged attack windows look like quiet legitimate ones, so the model needed a higher threshold (0.93 instead of 0.75) to keep false alarms at the target. It was rejected under a rule fixed beforehand.

## 5. Noticing and recovering

- A silent log opened an incident 12 s after the fault began, at the first decision after it.
- Degraded logs took 22 s, because two bad windows in a row are required.
- At 10% intensity most sessions opened no incident at all.
- Clean sessions averaged 0.2 false incidents per 10 minutes: one in five sessions.
- After faults of 30% or more, telemetry was healthy again within 7 to 32 s, longest after delays, because late events keep arriving.

## What to try next

Keep the backup models. Replace the withholding rules with confidence, and keep health only for clients that have no score. The *Hybrid models + confidence* column suggests this would do better in most cases, but it was not chosen in advance, so it needs new test sessions before it can be claimed.
