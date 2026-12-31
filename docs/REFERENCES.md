# References and acknowledgements

## Related research

- R. Jordaney et al., *Transcend: Detecting Concept Drift in Malware Classification Models*, USENIX Security 2017. [PDF](https://kclpure.kcl.ac.uk/ws/files/112249971/Transcend_Detecting_Concept_Drift_JORDANEY_Published16August2017_GREEN_AAM.pdf). Rejects predictions on samples that no longer resemble the training data.
- F. Barbero et al., *Transcending Transcend: Revisiting Malware Classification in the Presence of Concept Drift*, IEEE S&P 2022. [arXiv:2010.03856](https://arxiv.org/abs/2010.03856). Puts rejection on firmer statistical ground.
- N. Morshed, *ML-based Intrusion Detection on UNSW-NB15*, International Journal of Computer Applications 187(155), 2026. [PDF](https://ijcaonline.org/archives/volume187/number155/morshed-ijca-2026-e04de6503f89.pdf). Measures detectors under lost features, without abstention.
- F. T. Liu, K. M. Ting, Z.-H. Zhou, *Isolation Forest*, IEEE ICDM 2008.
- L. Breiman, *Random Forests*, Machine Learning 45, 2001.

## Related practice

- [ChaoSlingr](https://github.com/optum/ChaoSlingr): an early open-source security chaos engineering tool.
- [Injecting chaos experiments into security log pipelines](https://opensource.com/article/18/9/injecting-chaos-experiments-security-log-pipelines), Opensource.com.
- [A quiet SIEM isn't a healthy SIEM](https://www.elastic.co/blog/observability-for-SIEM), Elastic: log-source health monitoring in a commercial product.

## Software used in Phase 2

- [FastAPI](https://fastapi.tiangolo.com/), [React](https://react.dev/) and [Vite](https://vite.dev/).
- The B612 typeface, designed for cockpit displays, bundled through [Fontsource](https://fontsource.org/).

## Inspiration

[CarterPerez-dev/Cybersecurity-Projects](https://github.com/CarterPerez-dev/Cybersecurity-Projects) (AGPL-3.0): *AI Threat Detection* classifies nginx logs with an ML ensemble, and *Chaos Engineering Security Tool* checks whether security controls keep working during faults. The READMEs were read for context. **No code was copied.** Copying code from it would mean releasing this project under the AGPL as well, including offering the source to people who use it over a network.

## What is different here

Abstention, missing-feature studies, chaos engineering and log health monitoring all existed before. This project combines them in one small experiment and tests health-based abstention against controls at equal coverage. It does not claim to be the first to do so.
