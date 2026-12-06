"""팀이 Claude 없이 직접 쓴 시험 글 10건 (2026-12-06 검토 뒤 준비).

T1 시나리오, 정상 50건, 추가 학습의 새 시험 글은 모두 Claude 초안이라 Claude를 쓰는 구성(B)의 점수가 실제보다
높게 나올 수 있습니다 (기획서 부록 B.4). 그래서 팀이 실제 보도·공식 안내·실제 공고를 보고 직접 쓴 글로
'B는 오경보가 적고 C는 많다'는 차이가 그대로인지 봅니다. 글에는 조사 결과와 사용자 답이 없으므로 T1이 아니라
T2와 같은 방법입니다: B는 조사·질문을 끄고 분석과 규칙만, C는 그대로, 1번씩. 로컬 모델만의 값도 적습니다.

python -m eval.team --template      # data/eval/team.jsonl에 빈 줄 10개 (파일이 있으면 만들지 않음)
python -m eval.team                 # 확인만: 빈칸, 쓴 사람, T1·정상 50건·새 시험 글과 85% 이상 비슷한 글
python -m eval.run --set team       # B·C·로컬 모델만, eval/out/{날짜}-team
python -m eval.metrics eval/out/{날짜}-team

한 줄: {"id": "tm01", "scam": true 또는 false, "text": "받은 글 그대로",
        "source": "보고 쓴 보도·공식 안내·공고의 주소", "writer": "쓴 사람 (Claude 같은 AI가 아님)"}
상황은 모두 '연락만 받음'입니다 (조사·질문을 끄므로 피해 상황의 대응은 재지 않음).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from rapidfuzz import fuzz, process

from agent.privacy import group_key, mask

DATA = Path(__file__).resolve().parents[1] / "data"
TEAM_PATH = DATA / "eval" / "team.jsonl"
TEMPLATE_SIZE = 10
AI_NAMES = ("claude", "gpt", "gemini", "gemma", "llm")  # 쓴 사람 칸에 이 말이나 낱말 'AI'가 있으면 팀이 쓴 글이 아님
SIMILAR = 85  # train.split과 같은 기준 (group_key의 비슷한 정도)


def read_rows(path: Path = TEAM_PATH) -> list[dict]:
    if not path.exists():
        raise SystemExit(f"{path}가 없습니다. python -m eval.team --template으로 빈 줄을 만든 뒤 팀이 채웁니다")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def template(path: Path = TEAM_PATH, n: int = TEMPLATE_SIZE) -> Path:
    if path.exists():
        raise SystemExit(f"{path}가 이미 있습니다 (채운 글을 지키려고 덮어쓰지 않음)")
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"id": f"tm{i:02d}", "scam": None, "text": "", "source": "", "writer": ""} for i in range(1, n + 1)]
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def other_texts(data: Path = DATA) -> list[tuple[str, str]]:
    """(id, 가린 글): Claude가 쓴 T1·조정 시나리오, 정상 50건, 새 시험 글. 팀의 글이 이것과 겹치면 새 글이 아님."""
    def read(name: str) -> list[dict]:
        p = data / "eval" / name
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []

    out = [(s["id"], mask(s["text"], s.get("inputs"))["masked_text"]) for s in read("scenarios.jsonl")]
    return out + [(r["id"], mask(r["text"])["masked_text"]) for r in read("normal50.jsonl") + read("hard_eval.jsonl")]


def train_texts(data: Path = DATA) -> list[tuple[str, str]]:
    """(id, 가린 글): KcELECTRA 학습 쪽 글 (data/processed/train.jsonl). 팀이 실제 공고를 옮겨 쓰면 로컬 모델이 본 글이라
    '로컬 모델만'과 A2의 값이 높게 나옴 (2026-12-07 검토)."""
    p = data / "processed" / "train.jsonl"
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []
    return [(r["id"], r["text"]) for r in rows]


def ai_writer(writer: str) -> bool:
    low = writer.lower()
    return "ai" in low.replace("/", " ").replace(",", " ").split() or any(w in low for w in AI_NAMES)


def problems(rows: list[dict], others: list[tuple[str, str]] | None = None,
             train: list[tuple[str, str]] | None = None) -> list[str]:
    """돌리기 전에 고칠 것. 빈 목록이면 돌릴 수 있음. others를 넘기면(시험) train도 넘긴 것만 봄."""
    out = []
    ids = [r.get("id") for r in rows]
    if len(set(ids)) != len(ids) or not all(ids):
        out.append("id가 비었거나 겹침")
    for r in rows:
        rid = r.get("id") or "?"
        text = (r.get("text") or "").strip()
        if not 10 <= len("".join(text.split())) <= 4000:
            out.append(f"{rid}: 글이 비었거나 너무 짧거나 김 (띄어쓰기를 뺀 10자 이상, 4,000자 이하)")
        if not isinstance(r.get("scam"), bool):
            out.append(f"{rid}: scam은 true(사기) 또는 false(정상)")
        writer = (r.get("writer") or "").strip()
        if not writer or ai_writer(writer):
            out.append(f"{rid}: writer에 쓴 사람을 적음 (Claude 같은 AI가 쓴 글은 이 시험의 뜻이 없음)")
        if not (r.get("source") or "").strip():
            out.append(f"{rid}: source에 보고 쓴 보도·공식 안내·공고의 주소 (기획서 6.2: 실제 수법으로만 씀)")
    labels = {r.get("scam") for r in rows if isinstance(r.get("scam"), bool)}
    if labels != {True, False}:
        out.append("사기와 정상이 모두 있어야 합니다 (오경보율을 재려면 정상도)")
    if train is None:
        train = train_texts() if others is None else []
    if others is None:
        others = other_texts()
    basic_ok = not out  # 빈칸·라벨 문제가 없을 때만 비슷한 글을 봄
    for group, why in ((others, "Claude가 쓴 시험 글과 {:.0f}% 비슷함 (새로 써야 이 시험의 뜻이 있음)"),
                       (train, "로컬 모델의 학습 글과 {:.0f}% 비슷함 (로컬 모델이 본 글이라 '로컬 모델만'·A2 값이 높게 나옴)")):
        if not group or not basic_ok:
            continue
        keys = sorted({group_key(t) for _, t in group})
        for r in rows:
            hit = process.extractOne(group_key(mask(r["text"])["masked_text"]), keys, scorer=fuzz.ratio,
                                     score_cutoff=SIMILAR)
            if hit:
                out.append(f"{r['id']}: " + why.format(hit[1]))
    return out


def load_team(path: Path = TEAM_PATH) -> tuple[list[dict], dict[str, dict]]:
    """eval.run --set team이 읽는 사례와 정답 (T2와 같은 모양)."""
    rows = read_rows(path)
    if bad := problems(rows):
        raise SystemExit("팀 시험 글을 먼저 고칩니다:\n- " + "\n- ".join(bad))
    cases = [{"id": r["id"], "text": r["text"].strip(), "inputs": {}, "situations": [{"name": "연락만 받음"}],
              "answers": {}, "fixed_results": {}} for r in rows]
    gold = {r["id"]: {"scam": r["scam"], "type": None, "factors": []} for r in rows}
    return cases, gold


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--template", action="store_true", help=f"빈 줄 {TEMPLATE_SIZE}개를 만듦")
    parser.add_argument("--path", type=Path, default=TEAM_PATH)
    args = parser.parse_args()
    if args.template:
        print(f"채울 파일: {template(args.path)}")
        return
    rows = read_rows(args.path)
    bad = problems(rows)
    print("\n".join(bad) if bad else f"{len(rows)}건 (사기 {sum(r['scam'] for r in rows)}): 돌릴 수 있음 "
          "→ python -m eval.run --set team")
    if bad:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
