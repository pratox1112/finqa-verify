#!/bin/bash
# Serves the frozen model on a rented A100 80 GB (NVIDIA Brev; DECISIONS 2026-11-30 point 5),
# with exactly the Explorer settings: versions, revision and flags come from
# scripts/slurm/common.sh (docs/DECISIONS.md 2026-11-08), sourced here, never copied.
#
# Only the model runs on the GPU machine. The runs themselves (index, XBRL cache, questions)
# stay on the laptop and reach the server through a port forward:
#   laptop$  brev copy scripts/slurm/common.sh scripts/brev/serve_vllm.sh <instance>:finqa/
#   laptop$  brev shell <instance>      then:   bash finqa/serve_vllm.sh
#   laptop$  brev port-forward <instance> -p 8000:8000
#   laptop$  VLLM_BASE_URL=http://127.0.0.1:8000/v1 uv run python -m finqa.rq2.run draft ...
# First start: about 55 GB download plus env setup; later starts reuse both.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export FINQA_ROOT="${FINQA_ROOT:-$HOME/finqa}"
# shellcheck source=../slurm/common.sh
source "$HERE/common.sh"
PORT="${PORT:-8000}"
mkdir -p "$FINQA_ROOT/envs" "$FINQA_ROOT/logs" "$HF_HOME"

nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
# FlashInfer compiles its sampling kernel at startup: it needs nvcc and a g++ matching gcc
# (DECISIONS 2026-12-01 point 7). The Brev image has neither, so install them once.
export CUDA_HOME="${CUDA_HOME:-/usr/local/cuda-12.9}"
export PATH="$CUDA_HOME/bin:$PATH"
if ! command -v nvcc >/dev/null || ! g++-12 --version >/dev/null 2>&1; then
    log "installing nvcc 12.9 + g++-12 for FlashInfer"
    sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 install -y -q cuda-nvcc-12-9 \
        cuda-cudart-dev-12-9 cuda-cccl-12-9 libcurand-dev-12-9 g++-12
fi
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh

if [[ ! -x "$VLLM_ENV/bin/vllm" ]]; then
    log "installing vllm $VLLM_VERSION+$TORCH_BACKEND, torch==$TORCH_VERSION into $VLLM_ENV"
    uv venv --python "$VLLM_PYTHON" "$VLLM_ENV"
    VIRTUAL_ENV="$VLLM_ENV" uv pip install --python "$VLLM_ENV/bin/python" \
        --torch-backend "$TORCH_BACKEND" "vllm @ $VLLM_WHEEL" "torch==$TORCH_VERSION"
fi
"$VLLM_ENV/bin/python" -c "import vllm, torch; print('vllm', vllm.__version__, 'torch', torch.__version__, 'CUDA', torch.version.cuda)"

snapshot="$HF_HOME/hub/models--${MODEL//\//--}/snapshots/$MODEL_REVISION"
if [[ ! -f "$snapshot/config.json" ]]; then
    log "downloading $MODEL at $MODEL_REVISION"
    "$VLLM_ENV/bin/hf" download "$MODEL" --revision "$MODEL_REVISION"
fi

log "serving on 127.0.0.1:$PORT (log: $FINQA_ROOT/logs/vllm.log); Ctrl-C stops it"
PATH="$VLLM_ENV/bin:$PATH" HF_HUB_OFFLINE=1 "$VLLM_ENV/bin/vllm" serve "$MODEL" \
    --revision "$MODEL_REVISION" --tokenizer-revision "$MODEL_REVISION" \
    --dtype bfloat16 --max-model-len "$MAX_MODEL_LEN" \
    --enable-auto-tool-choice --tool-call-parser qwen3_coder \
    --host 127.0.0.1 --port "$PORT" 2>&1 | tee "$FINQA_ROOT/logs/vllm.log"
