# Limitations

# Phase 2

## What was not solved

- **Partial damage still lowers detection.** With half of all values missing, recall is 66.9% for every approach.
- **Confidence still chooses better** what to withhold under partial faults. The hybrid lost that comparison in all five sessions for most of them.
- **A gateway outage remains mostly blind.** Only login attacks leave a trace in the auth log. Scraping and content discovery were never detected, and neither was `password_spray`, which the backup model had not been trained on.
- **The backup models raise more false alarms.** Precision fell from 90.6% to 86.5% during an auth outage.
- **Two rules earn little.** Of the verdicts withheld because evidence was in a silent log, 0.8% were attacks; for fields that were always missing, 1.5%. For borderline scores it was 20.8%.
- **Grouping does not reduce uncertainty.** It turns thousands of reviews into one incident, but those clients are still unjudged.

## New limits of the design

- **New or irregular clients can vanish unnoticed.** Only steadily active clients are missed when they disappear.
- **The engine knows this service.** The rule that only `/login` matters to the auth log is written by hand. Another service would need its own rule.
- **Typical volume is fixed.** Real traffic changes by hour and weekday, and would trigger false incidents.
- **Mild record loss goes unnoticed.** At 10%, most sessions opened no incident.
- **Live figures are noisy.** A few minutes contain few attacks. Use the recorded experiments for conclusions.
- **One laboratory at a time.** Everyone connected to a server shares the same session.

# Phase 1

These still apply unless Phase 2 is mentioned.

## Of the evidence

- **One small lab.** Thirty scripted clients and one service. Nothing here shows how the method behaves on production traffic.
- **I wrote both the traffic and the detector features.** That makes detection easier than in reality, so the accuracy numbers say little in absolute terms. The comparisons between systems matter more.
- **Only five test sessions**, all from the same generator with the same client mix.
- **Limits were calibrated with the same kinds of fault used in testing** (different sessions and seeds). A new kind of fault may be handled worse.
- **Faults hit all clients evenly and one at a time.** Real failures often combine or affect one region.
- **Faults stay fixed for the whole period**, except outages. Slow degradation was not tested.

## Of the method

- **It never detects an additional attack.** It turns "looks normal" into "cannot tell".
- **It is blunt.** (Phase 2 is more selective.) Health is judged per window, so one bad window withholds every client. During moderate faults nearly all legitimate activity is withheld, up to roughly 10,000 client-windows an hour. A real deployment should raise one monitoring incident, not thousands of reviews.
- **It is weaker than a simple confidence rule for most faults**, as the results show.
- **The Phase 1 forest did not use its backup source.** (Phase 2 adds backup models.) In a full gateway outage the auth log still showed failed logins, yet the forest raised no alerts, because it had never been trained with the gateway missing.
- **Light faults go mostly unnoticed.** Losing 10% of records barely moves the volume reading above normal variation.
- **Drift is not measured.** A change in normal behaviour would not be recognised.

## Security

- **An attacker could cause degradation on purpose**, either to hide among withheld verdicts or to exhaust analysts. Degradation should itself be investigated as a possible attack.
- **An attacker who knows the limits could stay just below them.**
- **Telemetry is trusted.** Events are not signed, so a compromised source could send healthy-looking lies.
- **The lab service is not hardened.** It accepts connections only from the local machine and trusts its client-name header. Do not expose it.
- **The API has no user accounts.** Anyone who can reach it can control the laboratory. By default that is only your own machine. See [DEPLOYMENT.md](DEPLOYMENT.md) before changing that.
- **`joblib` model files can run code when opened.** Load only bundles you trained yourself.
