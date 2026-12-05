"""RunPod에 올리고 받는 묶음 (기획서 부록 D.1의 '지키는 것', README '학습').

저장소가 비공개라 RunPod에서 git clone 대신 이 묶음 하나를 올립니다. 올리는 것은 git이 관리하는 코드와
아래의 가린 데이터뿐이고, 원래 글(data/laworder, data/jobalio, data/eval 등)과 .env는 넣지 않습니다.

  올림 (노트북 → RunPod): git 파일(data/split/ 포함) + data/processed/, data/upload/, data/cards.jsonl,
                          data/synthetic/ (만든 합성 글과 사람이 표시한 check.csv, 있으면)
  받음 (RunPod → 노트북): data/synthetic/, models/

python -m train.bundle            # 노트북: data/bundle/runpod_upload.tar.gz
python -m train.bundle --back     # RunPod: data/bundle/runpod_back.tar.gz
"""

from __future__ import annotations

import argparse
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "bundle"
UPLOAD_DATA = ("data/processed", "data/upload", "data/cards.jsonl", "data/synthetic")
BACK = ("data/synthetic", "models")
NEED = {  # 없으면 알림 (그 단계에서 필요)
    "data/processed": "학습 (python -m train.split)",
    "data/cards.jsonl": "합성 글 (수법 카드)",
    "data/upload": "기준값의 정상 50건과 --final (python -m train.kcelectra --prepare)",
}
NEVER = (".env", "data/laworder", "data/jobalio", "data/eval", "data/t3", "data/nps", "data/rag")


def tracked(root: Path = ROOT) -> list[str]:
    """git이 관리하는 파일 (지금 작업 폴더의 내용). .env와 data/의 원래 글은 .gitignore로 빠져 있음."""
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p and (root / p).is_file()]


def files_under(paths, root: Path = ROOT) -> list[str]:
    out = []
    for p in paths:
        full = root / p
        if full.is_file():
            out.append(p)
        elif full.is_dir():
            out += sorted(str(f.relative_to(root)) for f in full.rglob("*") if f.is_file() and f.name != ".DS_Store")
    return out


def check(names: list[str]) -> None:
    bad = [n for n in names if any(n == x or n.startswith(x + "/") for x in NEVER)]
    if bad:
        raise SystemExit(f"올리면 안 되는 파일이 묶음에 있습니다: {bad[:5]}")


def pack(names: list[str], out: Path, root: Path = ROOT) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out, "w:gz") as tar:
        for n in names:
            tar.add(root / n, arcname=n)
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--back", action="store_true", help="RunPod에서: 합성 글과 모델을 노트북으로 가져갈 묶음")
    args = parser.parse_args()
    if args.back:
        names = files_under(BACK)
        if not names:
            raise SystemExit("가져갈 것이 없습니다 (data/synthetic/, models/)")
        path = pack(names, OUT / "runpod_back.tar.gz")
    else:
        for p, why in NEED.items():
            if not (ROOT / p).exists():
                print(f"알림: {p} 없음 → {why}에 필요")
        names = sorted(set(tracked()) | set(files_under(UPLOAD_DATA)))
        check(names)
        path = pack(names, OUT / "runpod_upload.tar.gz")
    size = path.stat().st_size / 1e6
    print(f"{path.relative_to(ROOT)}: 파일 {len(names)}개, {size:.1f}MB")


if __name__ == "__main__":
    main()
