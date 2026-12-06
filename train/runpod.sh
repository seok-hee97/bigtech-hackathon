#!/usr/bin/env bash
# RunPod에서만 돌립니다 (기획서 부록 D 7단계, README '학습'). 노트북에서는 학습하지 않습니다.
#
# 노트북: python -m train.bundle → data/bundle/runpod_upload.tar.gz를 RunPod의 /workspace에 올림
# RunPod:  mkdir -p /workspace/app && tar xzf /workspace/runpod_upload.tar.gz -C /workspace/app && cd /workspace/app
#
#   bash train/runpod.sh setup        # 패키지, GPU 확인, Ollama와 Gemma 4 (처음 한 번. 시스템 pip가 막혀 있으면 /workspace/venv)
#   bash train/runpod.sh first        # 합성 글 100건 → data/synthetic/check.csv를 노트북에서 표시
#   bash train/runpod.sh synth        # 표시한 check.csv를 올린 뒤 600건까지
#   bash train/runpod.sh extra        # 추가 학습: 헷갈리는 정상 100건 → data/synthetic/check_extra.csv를 노트북에서 모두 표시
#   bash train/runpod.sh train        # 1차 학습 (TF-IDF + KcELECTRA)
#   bash train/runpod.sh final        # 최종 학습 (--prepare로 만든 data/upload/의 시나리오가 있어야 함)
#   bash train/runpod.sh final-laworder  # 추가 학습 2: Law&Order 다른 분류의 글을 더해 models/candidate-2026-12-07-laworder/로
#   bash train/runpod.sh back         # data/bundle/runpod_back.tar.gz (합성 글 + models/)를 노트북으로
#   bash train/runpod.sh clean        # 끝나면 RunPod의 데이터와 올린 묶음 지우기 (기획서 5장 개인정보 처리)
#                                     # 묶음을 /workspace가 아닌 곳에 올렸으면 UPLOAD=경로 bash train/runpod.sh clean
#
# GEMMA=gemma4:26b bash train/runpod.sh first   # 메모리가 모자라면 26B (ollama list로 이름 확인)
set -euo pipefail
cd "$(dirname "$0")/.."
GEMMA="${GEMMA:-gemma4:31b}"
# 기본 문맥 32,768토큰이면 KV 캐시가 커져 24GB GPU에서 모델 일부가 CPU로 내려가 매우 느려짐 (3090에서 4토큰/초).
# 글 한 편은 1,000토큰 안이라 4,096이면 충분함
CTX="${CTX:-4096}"
VENV="${VENV:-/workspace/venv}"

# Ubuntu 24.04 이미지(Python 3.12)는 시스템 pip 설치를 막음 (PEP 668 'externally-managed-environment', 3090, 2026-12-06).
# 그때 setup이 이미지의 CUDA torch가 보이는 가상 환경(--system-site-packages)을 만들고, 모든 단계가 그것을 씀
if [ -z "${VIRTUAL_ENV:-}" ]; then
  if [ ! -f "$VENV/bin/activate" ] && [ "${1:-}" = setup ] && python3 -c "import os, sys, sysconfig; \
sys.exit(not os.path.exists(os.path.join(sysconfig.get_path('stdlib'), 'EXTERNALLY-MANAGED')))"; then
    python3 -m venv --system-site-packages "$VENV"
  fi
  if [ -f "$VENV/bin/activate" ]; then
    set +u
    # shellcheck disable=SC1091
    . "$VENV/bin/activate"
    set -u
  fi
fi

ollama_up() {
  if ! curl -sf http://localhost:11434/api/tags >/dev/null; then
    OLLAMA_CONTEXT_LENGTH="$CTX" nohup ollama serve >/tmp/ollama.log 2>&1 &
    for _ in $(seq 1 30); do curl -sf http://localhost:11434/api/tags >/dev/null && return 0; sleep 1; done
    echo "Ollama가 켜지지 않았습니다 (/tmp/ollama.log)" >&2; exit 1
  fi
}

# 학습 전에 Gemma를 GPU에서 내림: 합성 글 뒤 Ollama가 Gemma를 21GB 붙잡고 있어 학습이 메모리 부족으로 멈춤 (3090, 2026-12-06)
gemma_down() {
  if command -v ollama >/dev/null && curl -sf http://localhost:11434/api/tags >/dev/null; then
    ollama stop "$GEMMA" 2>/dev/null || true
    sleep 3
  fi
}

case "${1:-}" in
  setup)
    # 이미지의 torch(CUDA 판)를 지키려고, torch가 있으면 requirements의 torch 줄은 빼고 깖 (README '학습')
    if python -c "import torch" 2>/dev/null; then
      grep -v '^torch==' requirements.txt > /tmp/requirements-runpod.txt
      pip install -q -r /tmp/requirements-runpod.txt
    else
      pip install -q -r requirements.txt
    fi
    python -c "import torch; print('torch', torch.__version__, 'GPU', torch.cuda.is_available()); assert torch.cuda.is_available(), 'GPU 없음'"
    command -v ollama >/dev/null || curl -fsSL https://ollama.com/install.sh | sh
    ollama_up
    ollama pull "$GEMMA"
    ollama list
    ;;
  first)
    ollama_up
    python -m train.synth --model "$GEMMA" --first 100
    echo "→ data/synthetic/check.csv를 노트북으로 받아 '틀림(o)' 칸을 모두 표시한 뒤 다시 올리고: bash train/runpod.sh synth"
    ;;
  synth)
    ollama_up
    python -m train.synth --model "$GEMMA"
    ;;
  extra)
    ollama_up
    python -m train.synth --model "$GEMMA" --extra
    echo "→ data/synthetic/check_extra.csv를 노트북으로 받아 '틀림(o)' 칸을 모두 표시한 뒤 다시 올리고: bash train/runpod.sh final"
    ;;
  train)
    gemma_down
    python -m train.kcelectra
    ;;
  final)
    test -f data/upload/refs.json || { echo "data/upload/refs.json 없음: 노트북에서 python -m train.kcelectra --prepare 뒤 다시 올림" >&2; exit 1; }
    gemma_down
    python -m train.kcelectra --final
    ;;
  final-laworder)
    # 기획서 6.1 '추가 학습 2'. 노트북에서 python -m train.laworder_extra와 check_laworder.csv 표시 뒤 올림
    test -f data/upload/refs.json || { echo "data/upload/refs.json 없음: 노트북에서 python -m train.kcelectra --prepare 뒤 다시 올림" >&2; exit 1; }
    test -f data/processed/laworder_extra.jsonl || { echo "data/processed/laworder_extra.jsonl 없음: 노트북에서 python -m train.laworder_extra" >&2; exit 1; }
    gemma_down
    python -m train.kcelectra --final --laworder-extra --out models/candidate-2026-12-07-laworder
    ;;
  back)
    python -m train.bundle --back
    ;;
  clean)
    rm -rf data/processed data/upload data/cards.jsonl data/synthetic data/bundle models
    # 올린 묶음(가린 학습 데이터, 정상 50건, 시나리오 refs)은 풀어 둔 폴더 밖(/workspace)에 남으므로 따로 지움
    rm -f "${UPLOAD:-/workspace/runpod_upload.tar.gz}"
    echo "RunPod의 데이터, 모델, 올린 묶음을 지웠습니다 (노트북에 받아 두었는지 먼저 확인)"
    ;;
  *)
    sed -n '2,19p' "$0"
    exit 1
    ;;
esac
