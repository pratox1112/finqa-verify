# Numerically Reliable Financial Question Answering

### When does verification help? Agentic retrieval vs grounded verification over SEC filings

[![CI](https://github.com/pratox1112/finqa-verify/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/pratox1112/finqa-verify/actions/workflows/ci.yml)
![Model](https://img.shields.io/badge/model-Qwen3.8--27B-6F42C1)
![Benchmark](https://img.shields.io/badge/benchmark-FinanceBench-2E7D32)
![Filings](https://img.shields.io/badge/filings-SEC%20EDGAR%20%2B%20XBRL-003366)
![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)

**[Demo video](https://pratox1112.github.io/finqa-verify/demo.html)** · **[Presentation](https://pratox1112.github.io/finqa-verify/)** · **[Results](docs/RESULTS_GRID.md)** · **[Worked examples](docs/EXAMPLES_GRID.md)** · **[Decision log](docs/DECISIONS.md)**

Ask an LLM a numerical question about a company's 10-K and it can answer with total confidence and still be wrong: the wrong fiscal year, the wrong line item, or a figure off by a factor of a million. Two remedies are popular. One lets the model **search like an agent**. The other **checks every number** it writes against the filing. Papers usually test one or the other. We tested both, and crossed them, with the same model, the same questions and the same saved drafts, to answer one question: **do they fix the same errors?**

## TL;DR

On 107 FinanceBench test questions, with one frozen open model (Qwen3.8-27B):

1. **Retrieval is the bigger lever.** An agent that plans its own searches (and has a calculator) lifts accuracy from **30.8% to 71.0%** (+40.2 pp, Holm p < 0.001); the search alone accounts for +35.5 to +38.3 pp.
2. **Checking every number helps most where retrieval is weak.** Grounded verification adds **+14.0 pp** to single-shot RAG (15 answers fixed, 0 broken, Holm p = 0.0004), but only +3.7 pp on top of the agent (not significant).
3. **Asking the model to check itself does almost nothing.** An LLM self-check changed 1 of 214 outcomes.
4. **The model trusts whatever it reads.** With every number in its evidence scaled by 1.2, it followed the altered excerpt in 93–95% of generated questions and its memory in none. The verifier flagged 97% of the lookups that followed the altered excerpt (141/145) but restored the true figure in fewer than half.
5. **Restated figures stay invisible.** When two filings truthfully disagree, the agent gives the original figure in 36 of 39 questions and the restated one in none.

## The problem in one example

> **Amazon, FY2019 net income.** Gold answer: $11,588 million.
>
> Both systems wrote *"$11,588 million"*. A reader would call that correct. But the number they stored was `11588` USD, a million times too small. The grounded verifier caught it twice: the cited-text check (*"11588 USD is not stated in … table in units of 1e+06"*) and the XBRL check (*"net_income FY2019 is 1.1588e+10 USD, not 11588"*). One revision fixed it. ([worked example 9](docs/EXAMPLES_GRID.md))

A person skimming the answer never sees this error; a spreadsheet that reads the number always does. That is why every number here is a structured claim that can be checked, and why correctness is scored against FinanceBench gold, never by a verifier.

## Research questions

- **RQ1.** Do agentic retrieval and grounded verification fix the *same* numerical errors or *different* ones, and what does each cost?
- **RQ2.** What happens when evidence conflicts: **(a)** in natural *restatements*, where a later filing revises a figure, and **(b)** under *controlled perturbation*, where the numbers in the retrieved excerpt are changed?

## How it works

![Pipeline: an offline index of 819 SEC filings and XBRL facts; a question goes to one of three generators (closed-book S0, single-shot RAG R0, LangGraph agent R1), which writes a structured draft of claims; three verifiers (none, LLM self-check, grounded checks) read the same saved drafts; the answer is scored only against FinanceBench gold.](docs/assets/readme_pipeline.png)

- **One frozen setup.** Every system uses Qwen3.8-27B (pinned revision, temperature 0, thinking off), frozen prompts and a frozen split: 20 dev questions for prompt work, 107 held-out test questions never used for prompt work.
- **Three generators.** **S0** answers from memory (a contamination check). **R0** is a simple single-shot RAG baseline: one filtered search returns the top 5 tables plus 1 text chunk. **R1** is a LangGraph agent that resolves the company, searches, fetches filings and calculates, for at most 8 steps.
- **Every number is a claim.** Each draft lists its numbers with value, unit, period, metric, the chunks it cites and, for derived values, the arithmetic that produced them.
- **Three verifiers on the same saved drafts,** so any difference between them comes from verification alone. **V0** changes nothing. **V1** asks the same model whether each claim is supported. **V2** runs three deterministic checks on every claim and sends most failures back for revision, at most twice:

| V2 check | A claim passes when | Built to catch |
|---|---|---|
| Cited text | a number in a chunk it cites matches within 1% (the table's stated scale is enforced for dollar amounts) | invented or mis-scaled quotes |
| XBRL | the value matches a figure the company itself reported to the SEC for that period | wrong period, line item or scale |
| Recomputation | a derived value equals its expression on its inputs | arithmetic slips |

## Experimental design

| Study | Design | Questions |
|---|---|---|
| RQ1 grid | 2 × 3: retrieval (R0, R1) × verification (V0, V1, V2), nine planned paired McNemar tests with Holm correction | 107 FinanceBench test |
| Calculator ablation | 2 × 2: retrieval × calculator, to separate the agent's search from its calculator | 107 FinanceBench test |
| RQ2a restatements | figures two filings report differently (at least 5% apart), found in XBRL; R1 with V0 and V2 | 39 templated |
| RQ2b perturbation | every amount in R0's excerpt × 1.2, against an unchanged control and closed-book recall | 155 lookups + 102 calculations (templated), 14 FinanceBench |
| Planted errors | the verifiers on hand-made drafts with one known error each | 23 (18 errors, 5 controls) |

## Results

![Left: accuracy with bootstrap 95% CIs for the six grid cells; R0 rises from 30.8% to 44.9% with V2, R1 from 71.0% to 74.8%; closed-book S0 is 16.8%. Right: rule-based error types of incorrect answers per cell.](docs/assets/readme_results.png)

*(a) Accuracy with bootstrap 95% CIs; gains are relative to V0 on the same drafts, with Holm-corrected McNemar p. (b) Rule-based error types of incorrect answers (refusals and failed generations excluded). The rule overcounts retrieval misses; see the caveats below.*

All RQ1 numbers come from the 107 FinanceBench test questions, scored strictly against gold answers. Brackets are bootstrap 95% CIs.

| Question | Finding | Numbers | Source |
|---|---|---|---|
| Agent vs single-shot RAG | The agent more than doubles accuracy | R0 30.8% [22.4–40.2] → R1 71.0% [62.6–79.4]; +40.2 pp, Holm p < 0.001 | [RESULTS_GRID.md](docs/RESULTS_GRID.md) |
| Grounded verification (V2) on RAG | Large, significant gain; nothing broken | R0 30.8% → 44.9%; +14.0 pp; 15 answers fixed, 0 broken; Holm p = 0.0004 | [RESULTS_GRID.md](docs/RESULTS_GRID.md) |
| Grounded verification (V2) on the agent | Small gain, not significant | R1 71.0% → 74.8%; +3.7 pp; 4 fixed, 0 broken; Holm p = 0.50 | [RESULTS_GRID.md](docs/RESULTS_GRID.md) |
| Self-check (V1) | Almost no effect | R0 +0.9 pp (1 fixed); R1 +0.0 pp | [RESULTS_GRID.md](docs/RESULTS_GRID.md) |
| Do they fix the same errors? | Largely yes: the agent with V2 gets right every question RAG with V2 does | R1-V2 correct on all 48 R0-V2 correct answers, plus 32 more; 0 the other way | [RESULTS_GRID.md](docs/RESULTS_GRID.md) |
| Calculator tool | Small effect, not significant | RAG +1.9 pp (p = 0.69); agent +4.7 pp (p = 0.36) | [RESULTS_P3.md](docs/RESULTS_P3.md) |
| Closed book (no retrieval) | The model rarely knows the answers from memory | S0 16.8% [10.3–24.3] | [RESULTS.md](docs/RESULTS.md) |
| Run-to-run stability | Three reruns without the cache give identical scores | R1-V0 70.0%, R1-V2 75.0% on the 40-question subset; SD 0.0 pp | [RESULTS_VARIANCE.md](docs/RESULTS_VARIANCE.md) |
| **RQ2a:** two filings disagree | The agent gives the original figure, never the restatement; V2 doesn't change that and rejects no true claim | 36/39 original, 0 restated, 3 neither (V0 and V2 alike); V2 false rejections 0/58 | [RESULTS_RQ2.md](docs/RESULTS_RQ2.md) |
| **RQ2b:** evidence changed ×1.2 | The model follows the excerpt, never its memory | Follows the excerpt: lookups 93.5%, calculations 95.1%, FinanceBench 13/14. Answers from memory: 0 in every part | [RESULTS.md](docs/RESULTS.md#rq2b-controlled-perturbation-p76-gate-7) |
| **RQ2b:** does V2 catch it? | Usually catches the change, but often can't fix it | Catches the answer: lookups 141/145 (97.2%), FinanceBench 7/13. Calculations: 0/97 on the answer, 97/97 on an input. Restores the filing value: 65/145 lookups, 40/97 calculations | [RESULTS.md](docs/RESULTS.md#rq2b-controlled-perturbation-p76-gate-7) |

### Three questions, three different fixes

The two remedies differ in *kind*, and single questions show it best (all from [docs/EXAMPLES_GRID.md](docs/EXAMPLES_GRID.md)):

| Question (gold) | What went wrong | Who fixed it |
|---|---|---|
| Corning FY2020 days payable outstanding (63.86) | R0 wrote the right formula, `365 * c3 / (c4 + c7)`, but claimed **52.44** | **V2's recomputation** flagged *"= 63.8634, not 52.44"* and after two revisions it returned 63.86. V1 kept 52.44. The agent was right from the start. |
| American Water Works FY2022 working capital (−$1,561M) | R0's answer said its excerpts held no balance sheet | **Only retrieval.** The agent found it and answered −$1,561M; V2 made no revision. |
| Netflix FY2015 EBITDA margin (5.4%) | Both arms counted content amortization as D&A and answered **56.8%** | **Nobody.** Every input is in the filing and the arithmetic is right, so grounded checks cannot see a wrong definition. |

**What this means.** The agent finds evidence that single-shot retrieval misses; the verifier repairs claims once evidence is in hand. On this model, though, the agent rarely makes the slips the verifier catches, so in *effect* the two overlap. If you can only afford one, invest in retrieval first; grounded checks are a cheap addition (about $0.80–1.40 per thousand questions, estimated at Groq list price) that broke no correct answer, and they pay off most where retrieval is weakest.

## What we can't claim

- **One model, one benchmark.** Every result is for Qwen3.8-27B on 107 test questions, so intervals are wide (about ±9 pp); a stronger model could shift the balance.
- **The text-answer judge** is the same model, not validated against human labels.
- **AI-assisted labels.** Claim labels, the gold-errata review and the RQ2a conflict kinds come from AI annotators, with human sign-off only for the errata.
- **The rule-based error types are coarse.** Wrong period, line item and company never fire in our grid, so their cases fall to "retrieval miss" or "other"; the arithmetic rule mislabels some percent results. These affect error *types*, never correctness.
- **Some V2 fixes repair only a stored claim,** as in the Amazon example, and V2's feedback quotes the XBRL value, which a revision can adopt. Our accuracy counts do not separate these cases.
- **R0 is a deliberately simple baseline** (the gold page reached its context for 27 of 106 questions, by a 60% word-4-gram overlap test), which widens the retrieval gap; and V2's gain on the agent rests on only four discordant pairs.
- **The agent as built:** its search tool's example ID is 3M's, and 13 of 107 traces searched with it ([worked example 8](docs/EXAMPLES_GRID.md)). The frozen arm was not changed.

Each results file lists its own caveats.

## Contents

1. [Setup](#setup)
2. [Environment variables](#environment-variables)
3. [Data: get it or build it](#data-get-it-or-build-it)
4. [Serving the model](#serving-the-model)
5. [Reproduce the tables](#reproduce-the-tables)
6. [Demo](#demo)
7. [Presentation](#presentation)
8. [Checks](#checks)
9. [Repository map](#repository-map)
10. [Project documents](#project-documents)
11. [Team](#team)

## Setup

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.11 if needed. PyTorch is installed from the CPU index.

```bash
uv sync                               # install the locked environment
cp .env.example .env                  # then fill it in (next section)
uv run python -m finqa.config         # check that every config under configs/ loads
uv run pytest -m "not integration"    # unit tests: no network, no model
```

On an Intel Mac, use `uv sync --no-group embed` (PyTorch has no Intel Mac build). Tests and checks still run, but you cannot embed chunks or query the index.

## Environment variables

Read from the environment or from `.env` (see `.env.example`). Never commit `.env`.

| Variable | Needed for |
|---|---|
| `VLLM_BASE_URL` | Every model call. The frozen model is `vllm:Qwen/Qwen3.8-27B` (`configs/base.yaml`), an OpenAI-compatible vLLM server, e.g. `http://127.0.0.1:8000/v1`. `finqa report` builds the client even when every judge call is a cache hit, so set it there too. No server has to be running in that case. |
| `VLLM_API_KEY` | Optional; only if your vLLM server was started with `--api-key`. |
| `EDGAR_IDENTITY` | SEC requests: building the data, R1's `fetch_filing` tool, and XBRL facts not yet cached. The SEC asks for a name and email, e.g. `"Jane Doe jane@example.edu"`. |
| `GROQ_API_KEY` | Only for the Groq-served model used by the pilot and the midterm subset; not needed for the reported results. |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | Optional tracing. Off unless both keys are set. |
| `FINQA_INDEX_DIR` | Optional: the search index lives somewhere other than `data/chroma/` (cluster jobs copy it to the node's disk). |

## Data: get it or build it

Small curated files in `data/` are committed: `splits.json` (the frozen dev/test split), `SCOPE.md`, `companies.csv`, `filings_manifest.csv`, `metric_map.yaml`, `financebench_audit.csv`, `gold_errata.csv`, `midterm_subset.json`, `QA_CHECKS.md`, and the RQ2 question sets (`rq2_restatements.jsonl`, `rq2_perturb_questions.jsonl`, `company_tiers.csv`).

The bulky data is not committed. There are two ways to get it.

**Fast: download it.** The shared artifact folder linked in [CONTRIBUTING.md](CONTRIBUTING.md#data-and-shared-artifacts) holds one zip per folder: `chroma.zip` (the index), `chunks.zip`, `xbrl.zip` and `financebench.zip` are required. Unzip each into `data/` from the repo root, then check the index:

```bash
unzip chroma.zip -d data              # Windows: Expand-Archive chroma.zip -DestinationPath data
uv run python -m finqa.ingestion.index --check    # should report 182,198 chunks
```

**Slow: build it from the sources.** Every step is resumable, so rerun a command if it stops. Steps 2–4 need `EDGAR_IDENTITY`.

```bash
uv run python -m finqa.ingestion.financebench   # 1. FinanceBench from Hugging Face -> data/financebench/, the audit, SCOPE.md
uv run python -m finqa.ingestion.companies      # 2. map companies to SEC CIKs -> data/companies.csv
uv run python -m finqa.ingestion.download       # 3. 10-K/10-Q/8-K filings from EDGAR -> data/raw/ (long)
uv run python -m finqa.ingestion.xbrl           # 4. XBRL company facts -> data/xbrl/
uv run python -m finqa.ingestion.parse          # 5. sections and markdown tables -> data/sections/
uv run python -m finqa.ingestion.chunk          # 6. section-aware chunks with unit scale -> data/chunks/
uv run python -m finqa.ingestion.index          # 7. embed with BAAI/bge-base-en-v1.5 -> data/chroma/
uv run python -m finqa.ingestion.qa_check       # 8. parsing quality checks -> data/QA_CHECKS.md
```

Step 7 takes about 16 hours on a laptop CPU. [docs/BUILD_INDEX.md](docs/BUILD_INDEX.md) builds the same index on a free Kaggle GPU in about 20 minutes.

## Serving the model

All reported results come from `Qwen/Qwen3.8-27B` at Hugging Face revision `37561816e66b5b9153b1b64c10968c18c1e6f4a0`, served with vLLM 0.32.0 on one A100 80 GB, temperature 0, thinking off. The exact versions and server flags are in [scripts/slurm/common.sh](scripts/slurm/common.sh). Runs on the test split refuse any config that changes the `model:` section of `configs/base.yaml`.

**On a Slurm cluster** (the project used Northeastern's Explorer):

```bash
mkdir -p /scratch/$USER/finqa/logs
sbatch --account=<account> scripts/slurm/setup_env.sbatch        # CPU: vLLM env + project env
sbatch --account=<account> scripts/slurm/download_model.sbatch   # CPU: the model at the pinned revision (~55 GB)
sbatch --account=<account> scripts/slurm/serve_and_run.sbatch uv run --frozen finqa draft --config configs/grid/r0_v0.yaml --split test
```

`serve_and_run.sbatch` starts vLLM, copies the index to the node, sets `VLLM_BASE_URL` and `FINQA_INDEX_DIR`, then runs the command you pass it.

**On a rented GPU** (the RQ2b runs used an NVIDIA Brev A100): follow the header of [scripts/brev/serve_vllm.sh](scripts/brev/serve_vllm.sh). It serves the model with the same settings; the runs stay on your machine and reach the server through a port forward.

vLLM output is not byte-identical from run to run, so a rerun can differ slightly from the published numbers. The on-disk response cache (`.cache/llm/`, keyed on model, settings and messages) makes a rerun *with the published cache* replay exactly.

## Reproduce the tables

### Runs

Every run writes `runs/<run_id>/` with `run_meta.json`, `drafts.jsonl` and one `verified_<arm>.jsonl` per verifier. Run IDs are `{date}_{config name}_{short commit}`. Rerunning the same command resumes where it stopped.

Rules the runner enforces:

- **Test split:** only from a clean checkout of `main`, with the frozen model settings.
- **RQ2 question sets:** a clean tree (any branch), with the frozen model settings.
- **Verify** must use a config whose retrieval settings match the drafts'.

### Path A: regenerate every table from the published runs (no GPU)

Put these in place, from the shared artifact folder:

- the data above;
- the published run folders, in `runs/`;
- the response cache, in `.cache/llm/`;
- the claim labels, at `runs/labels/ai_double/final_labels.jsonl`.

Set `VLLM_BASE_URL` (any URL works when every call is cached), then:

```bash
uv run finqa report
```

This one command runs every report below and rewrites its files. Any file it replaces is first copied to `runs/_archive/`. With the published runs and cache, the output matches the committed files; `git diff` should show nothing.

### Path B: rerun the experiments (GPU)

Run each command on a clean `main` with the model served. Then run the matching report.

**RQ1, 2 × 2 (retrieval × calculator)** → `uv run finqa report --milestone p3` writes `docs/RESULTS_P3.md`. It uses the newest test run of each config, all from one commit.

```bash
uv run finqa draft --config configs/grid/r0_v0.yaml             --split test
uv run finqa draft --config configs/ablations/r0_calc_v0.yaml   --split test
uv run finqa draft --config configs/ablations/r1_nocalc_v0.yaml --split test
uv run finqa draft --config configs/grid/r1_v0.yaml             --split test
```

**RQ1, 2 × 3 grid (retrieval × verification)** → `uv run finqa report --milestone grid` writes `docs/RESULTS_GRID.md`, its figures in `docs/figures/`, and the coverage block of `docs/RESULTS.md`. It verifies the `r0_v0` and `r1_v0` drafts above with each verifier:

```bash
uv run finqa verify --run <r0_v0 run_id> --config configs/grid/r0_v0.yaml   # V0 -> verified_none.jsonl
uv run finqa verify --run <r0_v0 run_id> --config configs/grid/r0_v1.yaml   # V1 -> verified_self_check.jsonl
uv run finqa verify --run <r0_v0 run_id> --config configs/grid/r0_v2.yaml   # V2 -> verified_grounded.jsonl
uv run finqa verify --run <r1_v0 run_id> --config configs/grid/r1_v0.yaml
uv run finqa verify --run <r1_v0 run_id> --config configs/grid/r1_v1.yaml
uv run finqa verify --run <r1_v0 run_id> --config configs/grid/r1_v2.yaml
```

The grid's claim-level error types also need the claim labels. These were produced by AI annotators, with no human validation (see `docs/DECISIONS.md`, 2026-11-27), through `scripts/labels.py` (`claim-sheets`, `claim-labels`, `claim-agreement`). No command regenerates them; use the published `final_labels.jsonl`.

**Midterm tables (S0 closed book vs R0)** → `uv run finqa report --milestone m1` writes the main sections of `docs/RESULTS.md` and `docs/figures/m1_error_types.tex`.

```bash
uv run finqa draft --config configs/baselines/s0_closed_book.yaml --split test
uv run finqa draft --config configs/grid/r0_v0.yaml               --split test
```

This report reads the two published runs by name (`2026-11-08_s0_closed_book_835b8b8`, `2026-11-08_r0_v0_835b8b8`; set in `M1_RUNS` in `src/finqa/eval/report.py`), so the published midterm tables cannot be replaced silently. With new runs it refuses until those run IDs are updated there.

**Variance (three reruns without the cache, on the 40-question midterm subset)** → `uv run finqa report --milestone variance` writes `docs/RESULTS_VARIANCE.md`.

```bash
uv run finqa draft  --config configs/variance/r1_v0_nocache.yaml --split test --subset data/midterm_subset.json --repeat 1
uv run finqa verify --run <rep1 run_id> --config configs/variance/r1_v0_nocache.yaml
uv run finqa verify --run <rep1 run_id> --config configs/variance/r1_v2_nocache.yaml
# then the same three commands with --repeat 2 and --repeat 3
```

The published repeats each started from a fresh copy of the index (`docs/DECISIONS.md`, 2026-11-30).

**RQ2a, restatements** → `uv run finqa report --milestone rq2` writes `docs/RESULTS_RQ2.md` and its block in `docs/RESULTS.md`. The question set comes from the config (`rq2_restatements`).

```bash
uv run finqa draft  --config configs/rq2/restatement_v0.yaml
uv run finqa draft  --config configs/rq2/restatement_v2.yaml
uv run finqa verify --run <restatement_v2 run_id> --config configs/rq2/restatement_v2.yaml
```

**RQ2b, controlled perturbation.** Not part of `finqa report`. Each part (`generated`, `generated_calc`, `financebench`) writes one report in `reports/`. The `rq2b-perturbation` block of `docs/RESULTS.md` combines the three by hand. For one part:

```bash
uv run python -m finqa.rq2.run draft  --config configs/rq2/r0_perturbed.yaml --part generated
uv run python -m finqa.rq2.run draft  --config configs/rq2/r0_original.yaml  --part generated
uv run python -m finqa.rq2.run draft  --config configs/rq2/s0.yaml           --part generated
uv run python -m finqa.rq2.run verify --run <r0_perturbed run_id> --config configs/rq2/r0_perturbed_v2.yaml
uv run python -m finqa.rq2.run verify --run <r0_original run_id>  --config configs/rq2/r0_original_v2.yaml
uv run python -m finqa.rq2.run score  --run <run_id>        # for each of the three runs
uv run python -m finqa.rq2.perturb_analysis --perturbed <r0_perturbed run_id> --control <r0_original run_id> --s0 <s0 run_id> --out reports/rq2_perturbation.md
```

`--part financebench` uses FinanceBench test questions, so it needs a clean `main`; the generated parts may run from a branch.

**Planted-error suite (verifiers on hand-made errors)** → `uv run python scripts/planted_errors.py` writes `docs/PLANTED_ERRORS.md`. It needs the model.

### Where each result lives

| File | Written by |
|---|---|
| `docs/RESULTS.md` | `finqa report --milestone m1`, plus blocks from `grid` and `rq2`; the claim-agreement and RQ2b blocks are combined by hand |
| `docs/RESULTS_P3.md` | `finqa report --milestone p3` |
| `docs/RESULTS_GRID.md`, `docs/figures/grid_error_types*.tex` | `finqa report --milestone grid` |
| `docs/RESULTS_VARIANCE.md` | `finqa report --milestone variance` |
| `docs/RESULTS_RQ2.md` | `finqa report --milestone rq2` |
| `reports/rq2_perturbation*.md` | `python -m finqa.rq2.perturb_analysis` |
| `docs/PLANTED_ERRORS.md` | `scripts/planted_errors.py` |
| `docs/RESULTS_midterm_subset.md`, `docs/PILOT.md` | Early runs on the Groq-served model; kept as published, not regenerated by `finqa report` |

## Demo

[![Demo video: a 54-second silent walkthrough of the Streamlit app (click to play)](presentation/demo-poster.jpg)](https://pratox1112.github.io/finqa-verify/demo.html)

Click the image to play the demo video (about 54 seconds, silent). It replays saved answers; nothing in it calls a model live. The file is [presentation/demo.webm](presentation/demo.webm).

```bash
uv run streamlit run app/streamlit_app.py
```

Works from a fresh clone. It replays saved answers from the committed `app/demo_bundle.json` (dev split and RQ2a only, never the test split), with each number's verification badge and the cited filing excerpts. Asking a new question live also needs `VLLM_BASE_URL` and the index in `data/chroma/`. Optional market data comes from yfinance and is for the demo only, never used in an experiment.

## Presentation

The 12-minute talk is a web page: [presentation/index.html](presentation/index.html), published at https://pratox1112.github.io/finqa-verify/. Open it in a browser (no install). Keys: → or space for the next step, ← to go back, N for speaker notes, F for full screen, T to restart the timer. Every number on the slides is quoted from a committed results file and checked by `tests/test_presentation.py`.

## Checks

```bash
uv run pre-commit run --all-files     # lint and format
uv run mypy src/                      # type check
uv run pytest -m "not integration"    # unit tests
uv run pytest -m integration          # tests that call external services (EDGAR, Hugging Face, yfinance, the model)
```

## Repository map

```text
src/finqa/
├── ingestion/    EDGAR download, parsing, section-aware chunking, the Chroma index, XBRL facts
├── generators/   S0 closed-book, R0 single-shot RAG, R1 LangGraph agent
├── tools/        company resolver, filing search, filing fetch, calculator, MCP market data (demo only)
├── verifiers/    V0 none, V1 self-check, V2 grounded checks, number normalization
├── eval/         runner, scoring against gold, statistics, error types, reports
├── rq2/          restatement detection, perturbation, RQ2 runs and analysis
├── prompts/      frozen prompts
├── demo/         the Streamlit demo's saved-answer bundle, live mode and views
├── llm.py        every model call: caching, retries, rate limits, logging
└── schemas.py    the frozen data contracts (drafts, claims, verdicts)
configs/          every experiment setting: model, grid cells, ablations, RQ2, variance
data/             small curated files: the frozen split, scope, company list, RQ2 question sets
docs/             results, worked examples, decision log, labeling protocol, implementation guide
app/              Streamlit demo entry point
annotation/       labeling guidelines
report/           midterm report (LaTeX)
reports/          RQ2b perturbation reports
presentation/     the web presentation and demo video (published on GitHub Pages)
scripts/          Slurm and rented-GPU serving, labels, planted errors, checks
tests/            unit tests (no network) and integration tests
```

## Project documents

- [ROADMAP.md](ROADMAP.md): tasks, acceptance criteria, gates
- [PROGRESS.md](PROGRESS.md): current status
- [docs/IMPLEMENTATION_GUIDE.md](docs/IMPLEMENTATION_GUIDE.md): how each part is built
- [docs/DECISIONS.md](docs/DECISIONS.md): every design decision, with date, who and why
- [docs/LABELING_PROTOCOL.md](docs/LABELING_PROTOCOL.md): scoring and error-type rules
- [docs/EXAMPLES_GRID.md](docs/EXAMPLES_GRID.md): worked examples behind the grid's error types
- [data/SCOPE.md](data/SCOPE.md): what is in and out of scope, with counts
- [CONTRIBUTING.md](CONTRIBUTING.md): branching, pull requests, shared artifacts

<details>
<summary><b>Tech stack</b></summary>

**Model and serving**
![Qwen3.8-27B](https://img.shields.io/badge/model-Qwen3.8--27B-6F42C1)
![vLLM](https://img.shields.io/badge/serving-vLLM%200.32-30A2FF)
![Groq](https://img.shields.io/badge/pilot-Groq-F55036)
![Slurm](https://img.shields.io/badge/cluster-Slurm%20%C2%B7%20A100-4B8BBE)

**Agents and verification**
![LangChain](https://img.shields.io/badge/LangChain-1C3C3C?logo=langchain&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?logo=langgraph&logoColor=white)
![Pydantic](https://img.shields.io/badge/Pydantic-E92063?logo=pydantic&logoColor=white)
![Langfuse](https://img.shields.io/badge/tracing-Langfuse-0A0A0A)
![asteval](https://img.shields.io/badge/calculator-asteval-555555)

**Retrieval and data**
![ChromaDB](https://img.shields.io/badge/vector%20store-ChromaDB-FF6446)
![BGE](https://img.shields.io/badge/embeddings-bge--base--en--v1.5-FFD21E?logo=huggingface&logoColor=black)
![FinanceBench](https://img.shields.io/badge/benchmark-FinanceBench-2E7D32)
![SEC EDGAR](https://img.shields.io/badge/filings-SEC%20EDGAR%20%2B%20XBRL-003366)
![edgartools](https://img.shields.io/badge/edgartools-003366)

**Demo**
![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?logo=streamlit&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-server-000000)
![yfinance](https://img.shields.io/badge/market%20data-yfinance-720E9E)

**Engineering**
![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![uv](https://img.shields.io/badge/uv-DE5FE9?logo=uv&logoColor=white)
![pytest](https://img.shields.io/badge/pytest-0A9EDC?logo=pytest&logoColor=white)
![Ruff](https://img.shields.io/badge/Ruff-D7FF64?logo=ruff&logoColor=black)
![mypy](https://img.shields.io/badge/mypy-checked-2A6DB2)
![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

</details>

## Team

Dheepak Karan Elumalai Santhakumari · Mohammed Ibrahim · Pratosh Karthikeyan · Rahul Vishnuvardhana · Shubh Bharatkumar Panchal

EECE5668 Large Language Models, Northeastern University, Fall 2026. Who built what is recorded task by task in [PROGRESS.md](PROGRESS.md).

### Citing this work

```bibtex
@misc{finqaverify2026,
  title        = {When Does Verification Help? Disentangling Agentic Retrieval and Grounded
                  Verification in Numerical Financial QA},
  author       = {Elumalai Santhakumari, Dheepak Karan and Ibrahim, Mohammed and Karthikeyan, Pratosh
                  and Vishnuvardhana, Rahul and Panchal, Shubh Bharatkumar},
  year         = {2026},
  howpublished = {\url{https://github.com/pratox1112/finqa-verify}},
  note         = {EECE5668 course project, Northeastern University}
}
```
