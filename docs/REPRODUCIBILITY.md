# Reproducibility package

Git holds the code and every file that defines the experiments. What it does not hold is the published runs, the response cache that replays them, and the claim labels. These three are packed into one zip, `finqa-repro.zip`, and attached to the GitHub release of the submitted commit. With that zip, `uv run finqa report` regenerates every results table without a GPU.

The tool is `src/finqa/repro.py`. Its tests are in `tests/test_repro.py`.

## What is in the zip

| Folder in the zip | What | Goes to |
|---|---|---|
| `runs/<run_id>/` | Every published run (list below): `run_meta.json`, drafts, every verifier's results, scores, agent traces | `runs/` |
| `runs/labels/ai_double/final_labels.jsonl` | The claim labels behind the grid's claim-level error types. AI labels with no human validation (`docs/DECISIONS.md`, 2026-11-27). Its md5 is checked against the reported file (`cf11e4beaa7e6fb69a379d95fdbfc085`) | `runs/labels/` |
| `.cache/llm/` | The response cache: every model and judge call, keyed on model, settings and messages | `.cache/llm/` |
| `repo/` | Copies of the files that define the experiments, as at the release commit: `configs/`, the frozen prompts (`src/finqa/prompts/`), `schemas.py`, `data/splits.json`, `data/midterm_subset.json`, `data/SCOPE.md`, the FinanceBench audit and gold errata, `metric_map.yaml`, the RQ2 question sets and tiers, `docs/DECISIONS.md`, `docs/LABELING_PROTOCOL.md` | Read only; the same files are in git at the release tag |
| `MANIFEST.json` | The release commit, the run list, and a SHA-256 for every file | |

The search index, chunks, XBRL facts and FinanceBench download are not in this zip. They are the data zips described in the [README](../README.md#data-get-it-or-build-it).

## Using it

From a clone of the release tag, with the data in place:

```bash
uv run python -m finqa.repro check  finqa-repro.zip     # every checksum
uv run python -m finqa.repro unpack finqa-repro.zip     # runs/ and .cache/llm/; never overwrites a different file
uv run finqa report                                     # needs VLLM_BASE_URL set; no server is called
git status                                              # no results file should change
```

`finqa report` does not cover RQ2b. Rerun its analysis from the unpacked runs with the `perturb_analysis` commands in the [README](../README.md#path-b-rerun-the-experiments-gpu).

## The published runs

The list lives in `PUBLISHED` in `src/finqa/repro.py`. A test checks that it matches the run IDs named in the results files. `build` refuses if a required run is missing, or lacks a file its report reads.

| Run | Behind | Where it is now |
|---|---|---|
| `2026-11-08_s0_closed_book_835b8b8`, `2026-11-08_r0_v0_835b8b8` | `docs/RESULTS.md` (midterm tables) | *to collect: placeholder, owner to confirm* |
| `2026-11-22_{r0_v0, r0_calc_v0, r1_nocalc_v0, r1_v0}_7309952` | `docs/RESULTS_P3.md`, `docs/RESULTS_GRID.md` | Explorer, `/scratch/karthikeyan.pr/finqa-verify/runs` |
| `2026-11-30_r1_v0_nocache_e2d6c18_rep{1,2,3}` | `docs/RESULTS_VARIANCE.md` | *to collect: placeholder, owner to confirm* |
| `2026-12-02_restatement_{v0,v2}_ed6bae0` | `docs/RESULTS_RQ2.md` | Explorer, `/scratch/karthikeyan.pr/finqa-verify/runs` |
| `2026-12-01_{r0_perturbed, r0_original, s0}_a90997c_generated` | `reports/rq2_perturbation.md` | *to collect: placeholder, owner to confirm* |
| `2026-12-01_{r0_perturbed, r0_original, s0}_6ccae40_generated_calc` | `reports/rq2_perturbation_calc.md` | *to collect: placeholder, owner to confirm* |
| `2026-12-04_{r0_perturbed, r0_original, s0}_9d1ced8_financebench` | `reports/rq2_perturbation_financebench.md` | *to collect: placeholder, owner to confirm* |
| Optional: `2026-11-07_{s0_closed_book, r0_v0}_876a8ae` | `docs/RESULTS_midterm_subset.md` (Groq-served) | *to collect if available* |
| Optional: `pilot/2026-10-30_pilot_6de325e` | `docs/PILOT.md` (Groq-served) | Pratosh's laptop, `runs/pilot/` |

Optional runs that are not found are listed in the manifest as `missing_optional`; they do not stop the build.

The response cache is split the same way: each machine that ran a published run or report holds part of it. That includes the 62 midterm closed-book verdicts judged again on Explorer (`docs/DECISIONS.md`, 2026-12-02). `build` merges every cache folder it is given. It refuses if two copies of the same request disagree, because then it cannot tell which one the published report read.

## Building it

Whoever assembles the package:

1. **Collect.** Gather every run folder above into one `runs/` folder, and each contributor's `.cache/llm/` folder as a separate folder. Copy the labels from `/scratch/karthikeyan.pr/shared_labels/final_labels.jsonl`.
2. **Build** from a clean checkout of `main` at the commit to be released. The copies in `repo/` must match that commit, so `build` refuses a dirty tree or another branch.

   ```bash
   uv run python -m finqa.repro build --runs-dir <collected runs> --cache-dir <cache 1> --cache-dir <cache 2> --cache-dir <cache 3> --labels <final_labels.jsonl> --out finqa-repro.zip
   uv run python -m finqa.repro check finqa-repro.zip
   ```

   The same inputs always give a byte-identical zip. `build` refuses if any file looks like it holds an API key.
3. **Test it** in a fresh clone (the *Using it* steps above). `finqa report` should change no file.
4. **Release.** Tag the commit and attach the zip to a GitHub release. The tag and release are made by a person, not the AI assistant.
