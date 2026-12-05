"""데이터 정리와 한 번 나누기 (기획서 5장 전처리 1~3·7, 부록 B.2, 부록 D 2단계).

공개 데이터(Law&Order 구인구직 문자, 잡알리오 공고)를 가린 뒤 묶고, 처음에 한 번만
학습 80 / 조정 10 / 시험 10으로 나눕니다. 글 ID만 data/split/에 적고(git에 올림),
가린 글은 data/processed/에 적습니다(git에 올리지 않음, RunPod에 올리는 것).

- 묶음: mask 뒤 group_key가 같은 글. 한 묶음에서 최대 3건 (전처리 3)
- 나누는 단위: 묶음끼리 group_key가 85% 이상 비슷하면 한 덩이 (rapidfuzz fuzz.ratio).
  같은 틀에 이름과 ID만 바꾼 글이 많아서, 묶음만으로 나누면 시험 쪽과 비슷한 글이 학습 쪽에 남습니다.
- 데이터마다 따로 나눕니다. 잡알리오 공고가 나중에 들어와도 Law&Order의 나눔은 바뀌지 않습니다.
- 출처 보도 목록(data/reports.txt)은 반으로 나눠 수법 카드 쪽 / T1 쪽으로 정합니다 (전처리 7).

python -m train.split
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from rapidfuzz import fuzz, process

from agent.privacy import group_key, mask

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
SPLIT_DIR = DATA / "split"
PROCESSED_DIR = DATA / "processed"
LAWORDER_DIR = DATA / "laworder" / "Law&Order Dataset" / "Deceptive Message Analysis"
JOBALIO_FILE = DATA / "jobalio" / "postings.jsonl"
REPORTS_FILE = DATA / "reports.txt"

SEED = 20261205
SIDES = ("train", "tune", "test")
SHARE = {"tune": 0.1, "test": 0.1}  # 나머지는 train
MAX_PER_GROUP = 3  # Law&Order만 (전처리 3). 같은 틀에 이름·ID만 바꾼 글이 많음
SIMILAR = 85  # 비슷한 글 기준 (부록 B.2, 7단계와 같음)
T2_MAX = 100
JOB_LABEL = "구인구직 스팸신고 내역"
REPORT_SIDES = ("카드", "T1")


def rank(*parts) -> str:
    """시드를 섞은 순서. 같은 입력이면 늘 같음."""
    return hashlib.sha256(":".join([str(SEED), *map(str, parts)]).encode()).hexdigest()


def short(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:10]


# ── 전처리 1: 신고 흔적 지우기 ───────────────────────────

TAIL = re.compile(r"\s*(?:MMS|SMS|LMS)/([^\n]*)\s*$")  # 줄바꿈 없이 글 끝에 붙은 것도 (2건)


def clean(raw: str) -> str:
    """신고 흔적(_x000D_, 'MMS 스팸신고', 끝 줄의 'MMS/제목')을 지우고 줄바꿈을 띄어쓰기로 바꿉니다.

    끝 줄의 제목이 비어 있지 않으면(예: 'MMS/프리랜서 모집') 글 앞에 붙입니다. 발신 표시는 mask가 지웁니다.
    """
    text = raw.replace("_x000D_", "")
    subject = ""
    if m := TAIL.search(text):
        subject = m.group(1).strip()
        text = text[: m.start()]
        if subject in ("", "-") or subject.lower() == "null" or "제목없음" in subject:
            subject = ""
    text = re.sub(r"[MS]MS 스팸신고", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if subject and subject not in text:
        text = f"{subject} {text}"
    return text


# ── 데이터 읽기 ──────────────────────────────────────────


def load_laworder(directory: Path = LAWORDER_DIR) -> list[dict]:
    """문자 종류 과제의 '구인구직 스팸신고 내역'만. 원래 나눔(train/dev/test)은 쓰지 않음."""
    rows = {}
    for f in sorted(directory.glob("Deceptive_Message_Analysis_*.json")):
        for key, value in json.loads(f.read_text(encoding="utf-8")).items():
            if value.get("output") == JOB_LABEL:
                rows[f"laworder:{key}"] = value["conversation"]
    return [{"id": k, "source": "laworder", "label": 1, "raw": v} for k, v in sorted(rows.items())]


def load_jobalio(path: Path = JOBALIO_FILE) -> list[dict]:
    """train/jobalio.py가 만든 정상 공고. 없으면 빈 목록."""
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    # named: 기관 이름이 든 글. T2의 B·C에만 씀 (eval.run.t2_cases). 나누기·학습은 이름을 지운 raw만
    return [{"id": f"jobalio:{r['id']}", "source": "jobalio", "label": 0, "raw": r["text"], "inst": r.get("inst", ""),
             "named": r.get("text_named", "")} for r in rows]


# ── 전처리 2·3: 가리고 묶기 ──────────────────────────────


def prepare(rows: list[dict]) -> list[dict]:
    """정리 → mask → 묶음 키. 띄어쓰기만 다른 같은 글은 하나만, Law&Order는 묶음마다 최대 3건만 남김."""
    out, seen = [], set()
    for r in sorted(rows, key=lambda r: rank(r["id"])):
        cleaned = clean(r["raw"])
        same = re.sub(r"\s", "", cleaned)
        if cleaned and same not in seen:
            seen.add(same)
            text = mask(cleaned)["masked_text"]
            out.append({**r, "text": text, "key": group_key(text)})
    groups = defaultdict(list)
    for r in out:
        groups[r["key"]].append(r)
    kept = []
    for members in groups.values():
        cap = MAX_PER_GROUP if members[0]["source"] == "laworder" else None
        kept += sorted(members, key=lambda r: rank(r["id"]))[:cap]
    return sorted(kept, key=lambda r: r["id"])


def similar_pairs(a: list[str], b: list[str] | None = None) -> list[tuple[int, int]]:
    """fuzz.ratio가 SIMILAR 이상인 (i, j). b가 없으면 a 안에서."""
    if not a or (b is not None and not b):
        return []
    m = process.cdist(a, a if b is None else b, scorer=fuzz.ratio, score_cutoff=SIMILAR,
                      dtype=np.uint8, workers=-1)
    return list(zip(*map(lambda x: x.tolist(), np.nonzero(m))))


def clusters(rows: list[dict]) -> dict[str, str]:
    """묶음 키 → 덩이 이름 (덩이에서 가장 작은 글 ID). 비슷한 묶음은 한 덩이."""
    keys = sorted({r["key"] for r in rows})
    parent = list(range(len(keys)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j in similar_pairs(keys):
        if i < j:
            parent[find(i)] = find(j)
    first_id = {}
    index = {k: i for i, k in enumerate(keys)}
    for r in rows:
        root = find(index[r["key"]])
        first_id[root] = min(first_id.get(root, r["id"]), r["id"])
    return {k: first_id[find(i)] for k, i in index.items()}


# ── 나누기 ───────────────────────────────────────────────


def assign(rows: list[dict]) -> list[dict]:
    """데이터 하나를 덩이 단위로 나눔. 덩이를 시드 순서로 보며 시험 → 조정 쪽을 목표 수까지 채우고 나머지는 학습."""
    cluster_of = clusters(rows)
    members = defaultdict(list)
    for r in rows:
        members[cluster_of[r["key"]]].append(r)
    target = {side: round(len(rows) * share) for side, share in SHARE.items()}
    filled = Counter()
    out = []
    for name in sorted(members, key=rank):
        size = len(members[name])
        side = next((s for s in ("test", "tune") if filled[s] + size <= target[s]), "train")
        filled[side] += size
        out += [{**r, "side": side, "cluster": name} for r in members[name]]
    return sorted(out, key=lambda r: r["id"])


def split(sources: list[list[dict]]) -> list[dict]:
    """데이터마다 따로 정리·나누기."""
    out = []
    for rows in sources:
        if rows:
            out += assign(prepare(rows))
    return out


def leaks(rows: list[dict]) -> int:
    """시험 쪽 글 중 학습·조정 쪽에 85% 이상 비슷한 글이 있는 수 (완료 기준: 0)."""
    test = sorted({r["key"] for r in rows if r["side"] == "test"})
    rest = sorted({r["key"] for r in rows if r["side"] != "test"})
    return len({i for i, _ in similar_pairs(test, rest)})


def t2(rows: list[dict]) -> list[dict]:
    """T2: 시험 쪽 사기 최대 100건과 같은 수의 정상 (정상이 모자라면 그만큼)."""
    test = [r for r in rows if r["side"] == "test"]
    scam = sorted((r for r in test if r["label"] == 1), key=lambda r: rank("t2", r["id"]))[:T2_MAX]
    normal = sorted((r for r in test if r["label"] == 0), key=lambda r: rank("t2", r["id"]))[: len(scam)]
    return sorted(scam + normal, key=lambda r: r["id"])


# ── 출처 보도 나누기 (전처리 7) ──────────────────────────


def split_reports(urls: list[str], existing: dict[str, str]) -> dict[str, str]:
    """이미 정한 보도는 그대로 두고, 새 보도는 시드 순서로 적은 쪽에 넣음 (같으면 카드)."""
    out = dict(existing)
    count = Counter(out.values())
    for url in sorted({u for u in urls if u not in out}, key=rank):
        side = min(REPORT_SIDES, key=lambda s: (count[s], REPORT_SIDES.index(s)))
        out[url] = side
        count[side] += 1
    return out


def read_reports(path: Path = REPORTS_FILE) -> list[str]:
    if not path.exists():
        return []
    lines = (line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line]


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


# ── 쓰기 ─────────────────────────────────────────────────


def write(rows: list[dict], split_dir: Path = SPLIT_DIR, processed_dir: Path = PROCESSED_DIR) -> None:
    split_dir.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)
    with open(split_dir / "split.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["id", "source", "label", "side", "group", "cluster"])
        for r in rows:
            w.writerow([r["id"], r["source"], r["label"], r["side"], short(r["key"]), short(r["cluster"])])
    with open(split_dir / "t2.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["id", "label"])
        for r in t2(rows):
            w.writerow([r["id"], r["label"]])
    for side in SIDES:
        with open(processed_dir / f"{side}.jsonl", "w", encoding="utf-8") as f:
            for r in rows:
                if r["side"] == side:
                    keep = {k: r[k] for k in ("id", "source", "label", "text")}
                    if r.get("inst"):
                        keep["inst"] = r["inst"]
                    f.write(json.dumps(keep, ensure_ascii=False) + "\n")


def write_reports(path: Path = SPLIT_DIR / "reports.csv", reports: Path = REPORTS_FILE) -> dict[str, str]:
    existing = {r["url"]: r["side"] for r in read_csv(path)}
    out = split_reports(read_reports(reports), existing)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["url", "side"])
        for url in sorted(out):
            w.writerow([url, out[url]])
    return out


def summary(rows: list[dict]) -> str:
    count = Counter((r["source"], r["side"]) for r in rows)
    lines = [f"{source:9} " + "  ".join(f"{side} {count[(source, side)]}" for side in SIDES)
             for source in sorted({r["source"] for r in rows})]
    lines.append(f"T2 {len(t2(rows))}건, 시험 쪽과 비슷한 학습·조정 글 {leaks(rows)}건")
    return "\n".join(lines)


def main() -> None:
    laworder, jobalio = load_laworder(), load_jobalio()
    rows = split([laworder, jobalio])
    write(rows)
    reports = write_reports()
    print(summary(rows))
    if not jobalio:
        print("잡알리오 공고 없음: 정상 쪽은 비어 있음 (python -m train.jobalio로 받은 뒤 다시 돌림)")
    print(f"출처 보도 {len(reports)}건: " + ", ".join(f"{s} {list(reports.values()).count(s)}" for s in REPORT_SIDES))


if __name__ == "__main__":
    main()
