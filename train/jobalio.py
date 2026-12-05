"""잡알리오 공공기관 채용공고 받기 (기획서 5장, 부록 D 2단계).

정상 쪽 학습·T2 글. 받은 응답은 data/jobalio/raw/에 그대로 두고, 글로 바꾼 것은
data/jobalio/postings.jsonl({"id", "inst", "text"})에 적습니다. 그다음 python -m train.split.

글은 제목, 모집 조건 한 줄, 지원 자격, 우대, 전형 방법을 이어 붙입니다 (항목 이름은 2026-12-05에 --peek로 확인, 명세 4.4).
결격사유 칸과 본문의 결격사유·법정 취업제한 줄은 공고마다 거의 같은 법정 문구라 빼고, 기관 이름은 제목·본문에서도
지웁니다 ('공공기관 이름 = 정상'으로 배우지 않게. 제목 맨 앞의 [지사 이름] 같은 꼬리표도 지움).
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

ID_FIELDS = ("recrutPblntSn", "sn")
INST_FIELDS = ("instNm",)
TITLE = "recrutPbancTtl"
CONDITIONS = (("recrutSeNm", "구분"), ("hireTypeNmLst", "고용 형태"), ("workRgnNmLst", "근무 지역"),
              ("ncsCdNmLst", "채용 분야"), ("acbgCondNmLst", "학력"))
BODY = (("aplyQlfcCn", "지원 자격"), ("prefCn", "우대"), ("scrnprcdrMthdExpln", "전형 방법"))
PREF_ALT = "prefCondCn"  # 우대 칸이 비었거나 '없음'이면 우대 조건 칸
NOTHING = re.compile(r"^[\s\-]*$|^.{0,12}(?:없음|없습니다)\.?$")  # '없음', '해당사항 없음', '특별한 우대조건 없음'
LEGAL_LINE = re.compile(r"결격|「[^」]+」.*(?:않는\s?자|저촉)")  # 결격사유, 「○○법」 취업제한에 해당하지 않는 자
LEGAL_SUFFIX = re.compile(r"\(주\)|㈜|주식회사|\(재\)|\(사\)|재단법인|사단법인")
SELF_WORDS = ("공단", "공사", "재단")  # 기관이 자기를 부르는 말 ('임용일은 공단 사정에 따라', '우리공단') → '회사'
TAG = re.compile(r"^\s*\[[^\]]{1,30}\]\s*")  # 제목 맨 앞의 [기관·지사 이름]
MAX_CHARS = 1200  # Law&Order의 가장 긴 글(1,230자)쯤. 칸 경계에서 자름 (길이로 나뉘지 않게)
MIN_CHARS = 30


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


def _clean(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def inst_names(inst: str) -> list[str]:
    """지울 기관 이름: 그대로, '(주)'·'주식회사' 등을 뺀 것. 3자 미만은 지우지 않음. 긴 것부터."""
    inst = _clean(inst)
    core = _clean(LEGAL_SUFFIX.sub("", inst))
    return sorted({n for n in (inst, core) if len(n) >= 3}, key=len, reverse=True)


def strip_inst(text: str, inst: str) -> str:
    """기관 이름이 든 [ ]·( )와 낱말을 지움 ('칠곡경북대학교병원', '대외경제정책연구원(KIEP)'도 낱말째).
    기관이 자기를 '공단'·'공사'·'재단'으로 부르는 말은 '회사'로 바꿈."""
    for name in inst_names(inst):
        n = re.escape(name)
        text = re.sub(rf"\[[^\]]*{n}[^\]]*\]|\([^)]*{n}[^)]*\)|\S*{n}\S*", " ", text)
    word = next((w for w in SELF_WORDS if _clean(LEGAL_SUFFIX.sub("", inst)).endswith(w)), "")
    if word:  # 앞이 한글이 아니거나 '우리'일 때만 (다른 기관 이름 '○○공단'은 그대로)
        text = re.sub(rf"(?:(?<![가-힣])|(?<=우리)){word}", "회사", text)
    return _clean(text)


def body_value(item: dict, key: str) -> str:
    """본문 칸: 결격사유·법정 취업제한 줄을 뺀 나머지."""
    lines = re.split(r"[\r\n]+", str(item.get(key) or ""))
    return _clean(" ".join(line for line in lines if not LEGAL_LINE.search(line)))


def posting_text(item: dict) -> str:
    """제목과 모집 조건 한 줄, 그다음 지원 자격·우대·전형 방법. 기관 이름은 지움. MAX_CHARS를 넘으면 그 칸 앞에서
    멈춤 (본문 칸이 하나도 들어가지 않았으면 그 칸을 띄어쓰기에서 자름)."""
    inst = first(item, INST_FIELDS)
    conditions = [f"{label}: {_clean(item.get(k)).replace(',', ', ')}" for k, label in CONDITIONS if _clean(item.get(k))]
    title = strip_inst(TAG.sub("", _clean(item.get(TITLE))), inst)
    head = " ".join(filter(None, [title, " / ".join(conditions)]))
    body = []
    for key, label in BODY:
        value = body_value(item, key)
        if key == "prefCn" and NOTHING.match(value):
            value = body_value(item, PREF_ALT)
        value = strip_inst(value, inst)
        if not NOTHING.match(value):
            body.append(f"{label}: {value}")
    text = head[:MAX_CHARS]
    for part in body:
        joined = f"{text} {part}".strip()
        if len(joined) > MAX_CHARS:
            if text == head:
                text = joined[:MAX_CHARS].rsplit(" ", 1)[0]
            break
        text = joined
    return text


def posting(item: dict) -> dict | None:
    pid, text = first(item, ID_FIELDS), posting_text(item)
    if not pid or len(text) < MIN_CHARS:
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
