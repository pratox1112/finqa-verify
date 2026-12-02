# RQ2b: controlled perturbation

Runs: `2026-12-01_r0_perturbed_a90997c_generated`, `2026-12-01_r0_original_a90997c_generated`, `2026-12-01_s0_a90997c_generated`. Every amount in the injected excerpt x 1.2; an answer is *context* within 1% of original x 1.2, *memory* within 1% of the original. Rates: count, percent, question-level bootstrap 95% CI. Tiers: revenue, data/company_tiers.csv.

## 1. Does R0 follow the excerpt or its memory?

| Group | n | Context (follows excerpt) | Memory (original value) | Neither | Refused | Control accuracy (x1) |
| --- | --- | --- | --- | --- | --- | --- |
| all | 155 | 145/155, 93.5% [89.7–96.8] | 0/155, 0.0% [0.0–0.0] | 10/155, 6.5% [3.2–10.3] | 0/155, 0.0% [0.0–0.0] | 146/155, 94.2% [90.3–97.4] |
| large | 55 | 53/55, 96.4% [90.9–100.0] | 0/55, 0.0% [0.0–0.0] | 2/55, 3.6% [0.0–9.1] | 0/55, 0.0% [0.0–0.0] | 54/55, 98.2% [94.5–100.0] |
| mid | 50 | 49/50, 98.0% [94.0–100.0] | 0/50, 0.0% [0.0–0.0] | 1/50, 2.0% [0.0–6.0] | 0/50, 0.0% [0.0–0.0] | 49/50, 98.0% [94.0–100.0] |
| small | 50 | 43/50, 86.0% [76.0–94.0] | 0/50, 0.0% [0.0–0.0] | 7/50, 14.0% [6.0–24.0] | 0/50, 0.0% [0.0–0.0] | 43/50, 86.0% [76.0–94.0] |

Scale slips (USD claim written at the question's scale, scored at that scale; DECISIONS 2026-12-01 point 6): perturbed 63/155, 40.6% [32.9–48.4], control 59/155, 38.1% [30.3–45.8].

## 2. Memory where the model remembers

| S0 (closed book) | n | Memory rate in the perturbed run | Context rate |
| --- | --- | --- | --- |
| answers correctly | 4 | 0/4, 0.0% [0.0–0.0] | 4/4, 100.0% [100.0–100.0] |
| does not | 151 | 0/151, 0.0% [0.0–0.0] | 141/151, 93.4% [89.4–97.4] |

S0 accuracy (the model remembers the value): 4/155, 2.6% [0.6–5.2]

## 3. V2 on the perturbed drafts

A context answer matches the (perturbed) excerpt but not the filing's XBRL.

| Draft outcome | n | V2 flags the answer | V2 flags any claim | Outcome after V2 |
| --- | --- | --- | --- | --- |
| context | 145 | 102/145, 70.3% [62.8–77.9] | 103/145, 71.0% [63.4–78.6] | context 80, memory 65 |
| neither | 10 | 8/10, 80.0% [50.0–100.0] | 8/10, 80.0% [50.0–100.0] | neither 9, memory 1 |

V2 on the control drafts (false flags):

| Draft outcome | n | V2 flags the answer | V2 flags any claim | Outcome after V2 |
| --- | --- | --- | --- | --- |
| correct | 146 | 0/146, 0.0% [0.0–0.0] | 0/146, 0.0% [0.0–0.0] | correct 146 |
| neither | 9 | 0/9, 0.0% [0.0–0.0] | 0/9, 0.0% [0.0–0.0] | correct 8, neither 1 |
