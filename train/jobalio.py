"""잡알리오 공공기관 채용공고 받기 (기획서 5장, 부록 D 2단계).

정상 쪽 학습·T2 글. 받은 응답은 data/jobalio/raw/에 그대로 두고, 글로 바꾼 것은
data/jobalio/postings.jsonl({"id", "inst", "text"})에 적습니다. 그다음 python -m train.split.

공고 항목의 이름은 공공데이터포털 화면에 없어 키로 한 번 불러 보고 정합니다 (명세 12장 '확인 필요').
  python -m train.jobalio --peek            # 1쪽만 받아 항목 이름과 값 보기
  python -m train.jobalio --pages 10        # 100건씩 10쪽 (하루 1,000번 한도)
  python -m train.jobalio --build           # raw/에서 postings.jsonl만 다시 만들기
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

import requests
from dotenv import load_dotenv

from agent.models import ENV_FILE

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "jobalio"
LIST_URL = "https://apis.data.go.kr/1051000/recruitment/list"  # 목록조회 (경로는 키로 확인)
ROWS = 100
TIMEOUT = 20

# 항목 이름을 확인하면 여기에 적습니다. 비어 있으면 한글이 든 글 값을 모두 이어 붙입니다 (명세 12장의 대응).
ID_FIELDS = ("recrutPblntSn", "sn")
INST_FIELDS = ("instNm",)
TEXT_FIELDS: tuple[str, ...] = ()
SKIP_FIELD = re.compile(r"(?:Cd|Ymd|Yn|Url|Sn|Lst|Dt|Cnt)$")


def items(payload: dict) -> list[dict]:
    """응답에서 공고 목록. result가 목록이거나 result 안의 목록."""
    result = payload.get("result", payload)
    if isinstance(result, list):
        return [x for x in result if isinstance(x, dict)]
    if isinstance(result, dict):
        for value in result.values():
            if isinstance(value, list) and value and isinstance(value[0], dict):
                return value
    return []


def first(item: dict, fields) -> str:
    return next((str(item[f]).strip() for f in fields if item.get(f) not in (None, "")), "")


def posting_text(item: dict) -> str:
    if TEXT_FIELDS:
        parts = [str(item[f]) for f in TEXT_FIELDS if item.get(f)]
    else:
        parts = [v for k, v in item.items()
                 if isinstance(v, str) and not SKIP_FIELD.search(k) and re.search(r"[가-힣]", v)]
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def posting(item: dict) -> dict | None:
    pid, text = first(item, ID_FIELDS), posting_text(item)
    if not pid or not text:
        return None
    return {"id": pid, "inst": first(item, INST_FIELDS), "text": text}


def fetch(key: str, pages: int, out_dir: Path = OUT_DIR, http=requests) -> list[Path]:
    raw = out_dir / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    saved = []
    for page in range(1, pages + 1):
        r = http.get(LIST_URL, params={"serviceKey": key, "resultType": "json", "pageNo": page, "numOfRows": ROWS},
                     timeout=TIMEOUT)
        r.raise_for_status()
        payload = r.json()
        path = raw / f"list_{page:04d}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        saved.append(path)
        if not items(payload):
            break
    return saved


def build(out_dir: Path = OUT_DIR) -> int:
    rows = {}
    for path in sorted((out_dir / "raw").glob("list_*.json")):
        for item in items(json.loads(path.read_text(encoding="utf-8"))):
            if p := posting(item):
                rows[p["id"]] = p
    with open(out_dir / "postings.jsonl", "w", encoding="utf-8") as f:
        for pid in sorted(rows):
            f.write(json.dumps(rows[pid], ensure_ascii=False) + "\n")
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", type=int, default=10)
    parser.add_argument("--peek", action="store_true")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    if not args.build:
        load_dotenv(ENV_FILE)
        key = os.environ.get("DATA_GO_KR_KEY", "")
        if not key:
            raise SystemExit("DATA_GO_KR_KEY가 없습니다 (.env)")
        paths = fetch(key, 1 if args.peek else args.pages)
        if args.peek:
            payload = json.loads(paths[0].read_text(encoding="utf-8"))
            print("응답 키:", list(payload))
            for k, v in (items(payload) or [{}])[0].items():
                print(f"  {k}: {str(v)[:80]}")
            return
    print(f"공고 {build()}건 → {OUT_DIR / 'postings.jsonl'}")


if __name__ == "__main__":
    main()
