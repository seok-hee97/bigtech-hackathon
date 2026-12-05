"""공식 자료 검색 확인 (기획서 3장 선택 3순위): 질문 20개 중 18개에서 맞는 문서가 3위 안.

질문은 팀이 data/eval/rag_questions.jsonl에 씁니다 (가린 글 모양, 목록을 보지 않은 사람이 쓰는 것이 좋음):
  {"id": "r01", "question": "고수익 알바라며 현금을 받아 전달하래요 [전화1]", "answers": ["g03", "g07"]}
answers는 rules/guides.csv의 id 중 맞는 문서 (하나라도 3위 안이면 맞음).
화면은 분석의 유형도 함께 쓰지만, 이 확인은 글만으로 찾습니다 (유형이 틀리거나 '모름'일 때의 값).
`--kind`이면 질문의 "kind"(유형 이름)도 씁니다.

python -m eval.rag
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from agent.rag import TOP, Index, guides

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = ROOT / "data" / "eval" / "rag_questions.jsonl"
NEED = (18, 20)


def check(index: Index, questions: list[dict], top: int = TOP, use_kind: bool = False) -> list[dict]:
    known = {g["id"] for g in guides()}
    rows = []
    for q in questions:
        unknown = set(q["answers"]) - known
        if unknown:
            raise SystemExit(f"{q['id']}의 answers가 guides.csv에 없음: {sorted(unknown)}")
        got = [r["id"] for r in index.search(q["question"], top, kind=q.get("kind") if use_kind else None)]
        rows.append({"id": q["id"], "got": got, "answers": q["answers"], "hit": bool(set(got) & set(q["answers"]))})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("questions", type=Path, nargs="?", default=QUESTIONS)
    parser.add_argument("--kind", action="store_true", help="질문의 kind(유형)도 씀")
    args = parser.parse_args()
    index = Index.load()
    if index is None:
        raise SystemExit("data/rag/docs.jsonl이 없습니다 (python -m agent.rag --fetch)")
    questions = [json.loads(line) for line in args.questions.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = check(index, questions, use_kind=args.kind)
    for r in rows:
        print(f"{r['id']}: {'맞음' if r['hit'] else '틀림'}  찾은 것 {r['got']}  정답 {r['answers']}")
    print(f"3위 안: {sum(r['hit'] for r in rows)} / {len(rows)} (완료 기준: {NEED[0]} / {NEED[1]})")


if __name__ == "__main__":
    main()
