"""T3: 영어 공개 벤치마크 (기획서 6.2, 부록 D 12단계). 참고 값으로만 씁니다.

- SCAMBENCH Employment (Hugging Face `Shouninger/ScamBench`, CC BY-NC 4.0, 동의 뒤 자동 승인):
  `Scam/Employment.csv` (사기 566, 열 description·rewrite_description·…·category)와
  `Non-scam/Employment.csv` (정상 899, Indeed 공고, 열 description·category). 표 열이 없어 파일로 정합니다.
- EMSCAD (선택): Kaggle 복사본 `fake_job_postings.csv` (17,880건, 표 열 fraudulent). 원본에 라이선스 표시가 없어
  시험에만 쓰고 다시 배포하지 않습니다. 같은 틀의 공고는 한 건만 씁니다.

둘 다 시드 순서로 사기·정상 각 200건 (모자라면 있는 만큼). 글은 서비스 한도(4,000자)에 맞춰 자릅니다.
정상 공고(Indeed)가 사기 글보다 훨씬 길어 길이로도 갈릴 수 있으므로, 잘린 건수를 함께 적습니다.

python -m eval.t3 --download            # .env의 HF_TOKEN으로 SCAMBENCH 전체(약 10MB)를 받음. 시험은 Employment만
python -m eval.run --set t3             # B(조사·질문 끔, 한국 보수 계산 끔)와 C를 1번
python -m eval.run --set t3 --source emscad
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
import sys
from pathlib import Path

from rapidfuzz import fuzz

from agent.state import MAX_TEXT

ROOT = Path(__file__).resolve().parents[1]
T3_DIR = ROOT / "data" / "t3"
SCAMBENCH_REPO = "Shouninger/ScamBench"
SCAMBENCH_FILES = {"scam": "Scam/Employment.csv", "normal": "Non-scam/Employment.csv"}
EMSCAD_FILE = T3_DIR / "fake_job_postings.csv"
EMSCAD_FIELDS = ("title", "company_profile", "description", "requirements", "benefits")
PER_LABEL = 200
SEED = 20261207
SIMILAR = 85  # 같은 틀 (부록 B.2와 같은 기준)

csv.field_size_limit(sys.maxsize)  # 공고 본문이 기본 한도(128KB)를 넘을 수 있음


def rank(*parts) -> str:
    return hashlib.sha256(":".join([str(SEED), *map(str, parts)]).encode()).hexdigest()


def fit(text: str) -> tuple[str, bool]:
    """서비스 한도에 맞춤. (글, 잘렸는지)."""
    text = re.sub(r"[ \t]+", " ", text).strip()
    return (text[:MAX_TEXT], True) if len(text) > MAX_TEXT else (text, False)


def case(case_id: str, text: str) -> dict:
    return {"id": case_id, "text": text, "inputs": {}, "situations": [{"name": "연락만 받음"}],
            "answers": {}, "fixed_results": {}}


def read_rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


# ── SCAMBENCH ────────────────────────────────────────────


def download(token: str | None = None, out: Path = T3_DIR / "scambench") -> list[Path]:
    """저장소 전체(파일 14개, 약 10MB)를 받습니다. LICENSE와 데이터 카드(README.md)는 출처 표시의 근거로 두고,
    시험에는 SCAMBENCH_FILES의 Employment 두 파일만 씁니다."""
    from dotenv import load_dotenv
    from huggingface_hub import snapshot_download

    load_dotenv(ROOT / ".env")
    token = token or os.getenv("HF_TOKEN") or None
    if not token:
        raise SystemExit("HF_TOKEN이 없습니다. Hugging Face에서 ScamBench의 이용 조건에 동의한 계정의 토큰을 .env에 넣어 주세요")
    root = Path(snapshot_download(SCAMBENCH_REPO, repo_type="dataset", token=token, local_dir=out))
    return sorted(p for p in root.rglob("*") if p.is_file() and ".cache" not in p.parts)


def scambench(directory: Path = T3_DIR / "scambench", per_label: int = PER_LABEL,
              rewrite: bool = False) -> tuple[list[dict], dict[str, dict], dict]:
    """(사례, 정답, 요약). rewrite면 사기 쪽에 단서를 지운 글(rewrite_description, 논문의 cue-removed)을 씀.
    이때 사기 쪽은 rewrite_description이 있는 줄에서만 뽑고, 없어서 뺀 줄 수를 요약에 적음 (원래 글로 바꿔 넣지 않음)."""
    cases, gold, cut, no_rewrite = [], {}, 0, 0
    for label, name in SCAMBENCH_FILES.items():
        path = directory / name
        if not path.exists():
            raise SystemExit(f"{path}가 없습니다 (python -m eval.t3 --download)")
        column = "rewrite_description" if rewrite and label == "scam" else "description"
        rows = [(i, r) for i, r in enumerate(read_rows(path)) if (r.get("description") or "").strip()]
        if column == "rewrite_description":
            usable = [(i, r) for i, r in rows if (r.get(column) or "").strip()]
            no_rewrite, rows = len(rows) - len(usable), usable
        picked = sorted(rows, key=lambda x: rank(name, x[0]))[:per_label]
        for i, r in sorted(picked):
            text, was_cut = fit(r[column])
            cid = f"scambench:{label}:{i}"
            cases.append(case(cid, text))
            gold[cid] = {"scam": label == "scam", "type": None, "factors": []}
            cut += was_cut
    summary = {"source": "scambench", "rewrite": rewrite, "cases": len(cases), "cut_to_limit": cut}
    if rewrite:
        summary["no_rewrite_skipped"] = no_rewrite
    return cases, gold, summary


# ── EMSCAD (선택) ────────────────────────────────────────


def posting_text(r: dict) -> str:
    return "\n".join(r[k].strip() for k in EMSCAD_FIELDS if (r.get(k) or "").strip())


def squash(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())[:400]


def emscad(path: Path = EMSCAD_FILE, per_label: int = PER_LABEL) -> tuple[list[dict], dict[str, dict], dict]:
    """같은 틀(앞 400자를 비교해 85% 이상 비슷)은 먼저 뽑힌 한 건만."""
    if not path.exists():
        raise SystemExit(f"{path}가 없습니다 (Kaggle의 fake_job_postings.csv를 받아 data/t3/에 둠)")
    rows = [r for r in read_rows(path) if posting_text(r)]
    cases, gold, cut, skipped = [], {}, 0, 0
    for label in ("1", "0"):
        kept: list[str] = []
        for r in sorted((r for r in rows if r["fraudulent"] == label), key=lambda r: rank("emscad", r["job_id"])):
            if len(kept) >= per_label:
                break
            key = squash(posting_text(r))
            if any(fuzz.ratio(key, k) >= SIMILAR for k in kept):
                skipped += 1
                continue
            kept.append(key)
            text, was_cut = fit(posting_text(r))
            cid = f"emscad:{r['job_id']}"
            cases.append(case(cid, text))
            gold[cid] = {"scam": label == "1", "type": None, "factors": []}
            cut += was_cut
    summary = {"source": "emscad", "cases": len(cases), "cut_to_limit": cut, "same_template_skipped": skipped}
    return sorted(cases, key=lambda c: c["id"]), gold, summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    if args.download:
        for p in download():
            print(p)


if __name__ == "__main__":
    main()
