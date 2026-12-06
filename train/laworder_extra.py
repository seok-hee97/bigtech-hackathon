"""Law&Order의 다른 분류에서 신고된 구인·부업·계좌 매입 글을 학습 쪽에 더할 후보로 뽑기 (기획서 6.1 '추가 학습 2').

Law&Order 문자 종류 과제에는 '구인구직 스팸신고 내역' 말고도 불법대출·지인사칭·해외결제 등의 분류가 있고, 그 안에
구인·부업 글과 계좌 매입 글이 섞여 있습니다 (신고한 사람이 고른 분류). 이 글을 뽑아 서비스와 같은 mask로 가리고,
모두 본 뒤 '틀림(o)'이 아닌 글만 학습 쪽에 사기(1)로 더합니다 (train/kcelectra.py). 조정·시험 쪽과 T2는 그대로입니다.

- 고르는 규칙: 구인 말(JOB)이나 계좌·통장 대여·매입 말(ACCOUNT)이 있고 대출 광고 말(LOAN)이 없는 글.
  은행 알림('통장 발급되었습니다'), 가족 명의 사칭, 대출 광고는 구직 사기가 아니라 고르지 않음
- 구인구직 분류와 같은 글(띄어쓰기만 다른 것 포함)은 뺌. 묶음(group_key)마다 최대 3건 (train/split.py와 같음)
- 조정·시험 쪽과 85% 이상 비슷한 글은 뺌 (--final이 시나리오·새 시험 글과 비슷한 글도 다시 뺌)

python -m train.laworder_extra   # 노트북: data/processed/laworder_extra.jsonl과 표시할 check_laworder.csv
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from agent.privacy import group_key, mask
from train.split import (
    JOB_LABEL,
    LAWORDER_DIR,
    MAX_PER_GROUP,
    PROCESSED_DIR,
    clean,
    rank,
    similar_pairs,
)
from train.synth import WRONG_MARKS

OUT = PROCESSED_DIR / "laworder_extra.jsonl"
CHECK = PROCESSED_DIR / "check_laworder.csv"
JOB = re.compile(r"알바|부업|채용|구인|모집|재택|면접|일당|수당|아르바이트|직원")
ACCOUNT = re.compile(r"(계좌|통장|체크카드).{0,6}(대여|임대|매입|구매|삽니다|팝니다)|(대여|임대|매입|구매).{0,6}(계좌|통장|체크카드)")
LOAN = re.compile(r"대출|대부|금리|이자|한도|신용|햇살론|서민금융|저신용|무직자|연체|채무|상환")


def load_other(directory: Path = LAWORDER_DIR) -> tuple[list[dict], set[str]]:
    """구인구직 밖 분류의 글 (id, 분류, 원래 글)과 구인구직 분류 글의 띄어쓰기 뺀 모양."""
    rows, job_same = {}, set()
    for f in sorted(directory.glob("Deceptive_Message_Analysis_*.json")):
        for key, value in json.loads(f.read_text(encoding="utf-8")).items():
            if value.get("output") == JOB_LABEL:
                job_same.add(re.sub(r"\s", "", clean(value["conversation"])))
            else:
                rows[f"laworder:{key}"] = {"cat": value.get("output", ""), "raw": value["conversation"]}
    return [{"id": k, **v} for k, v in sorted(rows.items())], job_same


def pick(text: str) -> bool:
    return bool((JOB.search(text) or ACCOUNT.search(text)) and not LOAN.search(text))


def select(rows: list[dict], job_same: set[str], refs: list[str]) -> tuple[list[dict], dict]:
    """고르기 → 같은 글 빼기 → 가리기 → 묶음마다 3건 → 조정·시험 쪽과 비슷한 글 빼기. (남은 글, 단계마다 뺀 건수)."""
    out, seen, counts = [], set(), Counter()
    for r in sorted(rows, key=lambda r: rank(r["id"])):
        text = clean(r["raw"])
        same = re.sub(r"\s", "", text)
        if not text or not pick(text):
            continue
        counts["picked"] += 1
        if same in job_same or same in seen:
            counts["same_text"] += 1
            continue
        seen.add(same)
        masked = mask(text)["masked_text"]
        out.append({"id": r["id"], "cat": r["cat"], "text": masked, "key": group_key(masked)})
    groups = defaultdict(list)
    for r in out:
        groups[r["key"]].append(r)
    capped = []
    for members in groups.values():
        capped += sorted(members, key=lambda r: rank(r["id"]))[:MAX_PER_GROUP]
    counts["group_cap"] = len(out) - len(capped)
    near = {i for i, _ in similar_pairs([r["key"] for r in capped], sorted({group_key(t) for t in refs}))}
    counts["near_tune_test"] = len(near)
    kept = sorted((r for i, r in enumerate(capped) if i not in near), key=lambda r: r["id"])
    counts["kept"] = len(kept)
    return [{"id": r["id"], "source": "laworder_extra", "label": 1, "cat": r["cat"], "text": r["text"]} for r in kept], \
        dict(counts)


def write(rows: list[dict], out: Path = OUT, check: Path = CHECK) -> None:
    """가린 글과 표시할 표. 표가 이미 있으면 표시를 지키고 새 글만 덧붙임.
    '틀림(o)'으로 표시한 글은 학습에 쓰지 않으므로 jsonl에서 빼고 표의 글 칸도 비움 (2026-12-07 검토: 뺀 글 하나에
    가리지 못한 이름이 남아 있었음). 표시를 x로 바꾸면 다시 뽑을 때 원본에서 글을 채움."""
    out.parent.mkdir(parents=True, exist_ok=True)
    old = {}
    if check.exists():
        with open(check, encoding="utf-8-sig", newline="") as f:
            old = {r["id"]: r for r in csv.DictReader(f)}
    wrong = {i for i, r in old.items() if (r.get("틀림(o)") or "").strip().lower() in WRONG_MARKS}
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows if r["id"] not in wrong),
                   encoding="utf-8")
    with open(check, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "label", "type", "card", "form", "text", "틀림(o)", "이유"])
        for r in rows:
            prev = old.get(r["id"], {})
            text = "" if r["id"] in wrong else r["text"]
            w.writerow([r["id"], r["label"], r["cat"], "", "문자", text, prev.get("틀림(o)", ""), prev.get("이유", "")])


def main() -> None:
    from train.kcelectra import read_jsonl

    refs = [r["text"] for side in ("tune", "test") for r in read_jsonl(PROCESSED_DIR / f"{side}.jsonl")]
    if not refs:
        raise SystemExit("data/processed/의 조정·시험 쪽이 없습니다 (python -m train.split 먼저)")
    rows, job_same = load_other()
    kept, counts = select(rows, job_same, refs)
    write(kept)
    print(json.dumps(counts, ensure_ascii=False), dict(Counter(r["cat"] for r in kept)))
    print(f"→ {CHECK}의 '틀림(o)' 칸을 모두 표시 (구직 사기·불법 부업·계좌 모집이 아니면 o, 맞으면 x)")


if __name__ == "__main__":
    main()
