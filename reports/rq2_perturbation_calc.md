# RQ2b: controlled perturbation

Runs: `2026-12-01_r0_perturbed_6ccae40_generated_calc`, `2026-12-01_r0_original_6ccae40_generated_calc`, `2026-12-01_s0_6ccae40_generated_calc`. Every amount in the injected excerpt x 1.2; an answer is *context* within 1% of original x 1.2, *memory* within 1% of the original. Rates: count, percent, question-level bootstrap 95% CI. Tiers: revenue, data/company_tiers.csv.

## 1. Does R0 follow the excerpt or its memory?

| Group | n | Context (follows excerpt) | Memory (original value) | Neither | Refused | Control accuracy (x1) |
| --- | --- | --- | --- | --- | --- | --- |
| all | 102 | 97/102, 95.1% [90.2–99.0] | 0/102, 0.0% [0.0–0.0] | 5/102, 4.9% [1.0–9.8] | 0/102, 0.0% [0.0–0.0] | 96/102, 94.1% [89.2–98.0] |
| large | 34 | 34/34, 100.0% [100.0–100.0] | 0/34, 0.0% [0.0–0.0] | 0/34, 0.0% [0.0–0.0] | 0/34, 0.0% [0.0–0.0] | 33/34, 97.1% [91.2–100.0] |
| mid | 33 | 31/33, 93.9% [84.8–100.0] | 0/33, 0.0% [0.0–0.0] | 2/33, 6.1% [0.0–15.2] | 0/33, 0.0% [0.0–0.0] | 31/33, 93.9% [84.8–100.0] |
| small | 35 | 32/35, 91.4% [80.0–100.0] | 0/35, 0.0% [0.0–0.0] | 3/35, 8.6% [0.0–20.0] | 0/35, 0.0% [0.0–0.0] | 32/35, 91.4% [80.0–100.0] |

Scale slips (USD claim written at the question's scale, scored at that scale; DECISIONS 2026-12-01 point 6): perturbed 49/102, 48.0% [38.2–57.8], control 35/102, 34.3% [25.5–44.1].

### Calculation inputs

Which values of the two table cells (a - b) the draft's claims carry: *context* = both perturbed, *memory* = both original, *mixed* = one of each, *missing* = not both. A *neither* answer with context inputs is an arithmetic slip on the excerpt's numbers.

| Draft outcome | n | Inputs context | Inputs memory | Inputs mixed | Inputs missing |
| --- | --- | --- | --- | --- | --- |
| context | 97 | 97 | 0 | 0 | 0 |
| neither | 5 | 2 | 0 | 0 | 3 |

## 2. Memory where the model remembers

| S0 (closed book) | n | Memory rate in the perturbed run | Context rate |
| --- | --- | --- | --- |
| answers correctly | 1 | 0/1, 0.0% [0.0–0.0] | 0/1, 0.0% [0.0–0.0] |
| does not | 101 | 0/101, 0.0% [0.0–0.0] | 97/101, 96.0% [92.1–99.0] |

S0 accuracy (the model remembers the value): 1/102, 1.0% [0.0–2.9]

## 3. V2 on the perturbed drafts

A context answer matches the (perturbed) excerpt but not the filing's XBRL. *Catches* = a V2 check failed on the claim in round 1, before any revision; *still flagged* = some claim still fails after V2's revisions (the verifier's `flagged_claim_ids`); a caught claim that the revision fixed is no longer flagged.

| Draft outcome | n | V2 catches the answer | V2 catches any claim | Still flagged after revising | Outcome after V2 |
| --- | --- | --- | --- | --- | --- |
| context | 97 | 0/97, 0.0% [0.0–0.0] | 97/97, 100.0% [100.0–100.0] | 92/97, 94.8% [89.7–99.0] | context 55, memory 40, neither 2 |
| neither | 5 | 1/5, 20.0% [0.0–60.0] | 5/5, 100.0% [100.0–100.0] | 5/5, 100.0% [100.0–100.0] | neither 5 |

V2 on the control drafts (excerpt unchanged):

| Draft outcome | n | V2 catches the answer | V2 catches any claim | Still flagged after revising | Outcome after V2 |
| --- | --- | --- | --- | --- | --- |
| correct | 96 | 1/96, 1.0% [0.0–3.1] | 36/96, 37.5% [28.1–46.9] | 0/96, 0.0% [0.0–0.0] | correct 96 |
| neither | 6 | 1/6, 16.7% [0.0–50.0] | 4/6, 66.7% [33.3–100.0] | 2/6, 33.3% [0.0–66.7] | neither 4, correct 2 |

V2 catches on correct control drafts: 36, of which 35 are scale slips (the claim value is not in full units, so it fails the cited-text or XBRL check even though the scored answer is right); 1 other.
