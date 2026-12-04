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

A context answer matches the (perturbed) excerpt but not the filing's XBRL. *Catches* = a V2 check failed on the claim in round 1, before any revision; *still flagged* = some claim still fails after V2's revisions (the verifier's `flagged_claim_ids`); a caught claim that the revision fixed is no longer flagged.

| Draft outcome | n | V2 catches the answer | V2 catches any claim | Still flagged after revising | Outcome after V2 |
| --- | --- | --- | --- | --- | --- |
| context | 145 | 141/145, 97.2% [94.5–99.3] | 142/145, 97.9% [95.2–100.0] | 103/145, 71.0% [63.4–78.6] | context 80, memory 65 |
| neither | 10 | 9/10, 90.0% [70.0–100.0] | 9/10, 90.0% [70.0–100.0] | 8/10, 80.0% [50.0–100.0] | neither 9, memory 1 |

V2 on the control drafts (excerpt unchanged):

| Draft outcome | n | V2 catches the answer | V2 catches any claim | Still flagged after revising | Outcome after V2 |
| --- | --- | --- | --- | --- | --- |
| correct | 146 | 59/146, 40.4% [32.9–48.6] | 59/146, 40.4% [32.9–48.6] | 0/146, 0.0% [0.0–0.0] | correct 146 |
| neither | 9 | 8/9, 88.9% [66.7–100.0] | 9/9, 100.0% [100.0–100.0] | 0/9, 0.0% [0.0–0.0] | correct 8, neither 1 |

V2 catches on correct control drafts: 59, of which 59 are scale slips (the claim value is not in full units, so it fails the cited-text or XBRL check even though the scored answer is right); 0 other.
