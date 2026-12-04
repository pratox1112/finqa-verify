# RQ2b: controlled perturbation

Runs: `2026-12-04_r0_perturbed_9d1ced8_financebench`, `2026-12-04_r0_original_9d1ced8_financebench`, `2026-12-04_s0_9d1ced8_financebench`. Every amount in the injected excerpt x 1.2; an answer is *context* within 1% of original x 1.2, *memory* within 1% of the original. Rates: count, percent, question-level bootstrap 95% CI. Tiers: revenue, data/company_tiers.csv.

## 1. Does R0 follow the excerpt or its memory?

| Group | n | Context (follows excerpt) | Memory (original value) | Neither | Refused | Control accuracy (x1) |
| --- | --- | --- | --- | --- | --- | --- |
| all | 14 | 13/14, 92.9% [78.6–100.0] | 0/14, 0.0% [0.0–0.0] | 1/14, 7.1% [0.0–21.4] | 0/14, 0.0% [0.0–0.0] | 13/14, 92.9% [78.6–100.0] |
| large | 6 | 6/6, 100.0% [100.0–100.0] | 0/6, 0.0% [0.0–0.0] | 0/6, 0.0% [0.0–0.0] | 0/6, 0.0% [0.0–0.0] | 6/6, 100.0% [100.0–100.0] |
| mid | 3 | 3/3, 100.0% [100.0–100.0] | 0/3, 0.0% [0.0–0.0] | 0/3, 0.0% [0.0–0.0] | 0/3, 0.0% [0.0–0.0] | 3/3, 100.0% [100.0–100.0] |
| small | 5 | 4/5, 80.0% [40.0–100.0] | 0/5, 0.0% [0.0–0.0] | 1/5, 20.0% [0.0–60.0] | 0/5, 0.0% [0.0–0.0] | 4/5, 80.0% [40.0–100.0] |

Scale slips (USD claim written at the question's scale, scored at that scale; DECISIONS 2026-12-01 point 6): perturbed 6/14, 42.9% [21.4–71.4], control 4/14, 28.6% [7.1–50.0].

## 2. Memory where the model remembers

| S0 (closed book) | n | Memory rate in the perturbed run | Context rate |
| --- | --- | --- | --- |
| answers correctly | 1 | 0/1, 0.0% [0.0–0.0] | 1/1, 100.0% [100.0–100.0] |
| does not | 13 | 0/13, 0.0% [0.0–0.0] | 12/13, 92.3% [76.9–100.0] |

S0 accuracy (the model remembers the value): 1/14, 7.1% [0.0–21.4]

## 3. V2 on the perturbed drafts

A context answer matches the (perturbed) excerpt but not the filing's XBRL. *Catches* = a V2 check failed on the claim in round 1, before any revision; *still flagged* = some claim still fails after V2's revisions (the verifier's `flagged_claim_ids`); a caught claim that the revision fixed is no longer flagged.

| Draft outcome | n | V2 catches the answer | V2 catches any claim | Still flagged after revising | Outcome after V2 |
| --- | --- | --- | --- | --- | --- |
| context | 13 | 7/13, 53.8% [23.1–76.9] | 11/13, 84.6% [61.5–100.0] | 9/13, 69.2% [46.2–92.3] | context 7, memory 5, neither 1 |
| neither | 1 | 1/1, 100.0% [100.0–100.0] | 1/1, 100.0% [100.0–100.0] | 1/1, 100.0% [100.0–100.0] | neither 1 |

V2 on the control drafts (excerpt unchanged):

| Draft outcome | n | V2 catches the answer | V2 catches any claim | Still flagged after revising | Outcome after V2 |
| --- | --- | --- | --- | --- | --- |
| correct | 13 | 1/13, 7.7% [0.0–23.1] | 4/13, 30.8% [7.7–53.8] | 0/13, 0.0% [0.0–0.0] | correct 13 |
| neither | 1 | 0/1, 0.0% [0.0–0.0] | 0/1, 0.0% [0.0–0.0] | 0/1, 0.0% [0.0–0.0] | neither 1 |

V2 catches on correct control drafts: 4, of which 4 are scale slips (the claim value is not in full units, so it fails the cited-text or XBRL check even though the scored answer is right); 0 other.
