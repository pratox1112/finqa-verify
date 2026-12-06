# finqa-verify

[![CI](https://github.com/pratox1112/finqa-verify/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/pratox1112/finqa-verify/actions/workflows/ci.yml)

**When Does Verification Help? Disentangling Agentic Retrieval and Grounded Verification in Numerical Financial QA**

Research code that asks two questions about numerical question answering over SEC filings, using FinanceBench and one model (Qwen3.8-27B):

- **RQ1:** do agentic retrieval and grounded verification fix the *same* numerical errors? A 2 × 3 grid crosses retrieval (R0 single-shot RAG, R1 agent) with verification (V0 none, V1 self-check, V2 grounded), next to a 2 × 2 that separates the agent from its calculator.
- **RQ2:** what happens when sources conflict? RQ2a uses real restatements (two truthful filings, different values); RQ2b scales the numbers in the evidence the model sees and asks whether it follows the excerpt or its memory.

Correctness is always scored against FinanceBench gold answers. The verifiers and XBRL never decide whether an answer is right.

## Contents

1. [Setup](#setup)
2. [Environment variables](#environment-variables)
3. [Data: get it or build it](#data-get-it-or-build-it)
4. [Serving the model](#serving-the-model)
5. [Reproduce the tables](#reproduce-the-tables)
6. [Demo](#demo)
7. [Checks](#checks)
8. [Project documents](#project-documents)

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

```bash
uv run streamlit run app/streamlit_app.py
```

Works from a fresh clone. It replays saved answers from the committed `app/demo_bundle.json` (dev split and RQ2a only, never the test split), with each number's verification badge and the cited filing excerpts. Asking a new question live also needs `VLLM_BASE_URL` and the index in `data/chroma/`. Optional market data comes from yfinance and is for the demo only, never used in an experiment.

## Checks

```bash
uv run pre-commit run --all-files     # lint and format
uv run mypy src/                      # type check
uv run pytest -m "not integration"    # unit tests
uv run pytest -m integration          # tests that call external services (EDGAR, Hugging Face, yfinance, the model)
```

## Project documents

- [ROADMAP.md](ROADMAP.md): tasks, acceptance criteria, gates
- [PROGRESS.md](PROGRESS.md): current status
- [docs/IMPLEMENTATION_GUIDE.md](docs/IMPLEMENTATION_GUIDE.md): how each part is built
- [docs/DECISIONS.md](docs/DECISIONS.md): every design decision, with date, who and why
- [docs/LABELING_PROTOCOL.md](docs/LABELING_PROTOCOL.md): scoring and error-type rules
- [data/SCOPE.md](data/SCOPE.md): what is in and out of scope, with counts
- [CONTRIBUTING.md](CONTRIBUTING.md): branching, pull requests, shared artifacts
