"""노트북: 추가 학습한 KcELECTRA를 백업한 모델과 비교 (학습하지 않음, 추론만. 2026-12-06 검토 뒤 준비).

python -m train.compare                                    # 이전: models/backup-2026-12-06, 새: models
python -m train.compare --old models/backup-2026-12-06 --new models
python -m train.compare --old models --new models/candidate-2026-12-07-laworder --rule either   # 추가 학습 2

모델마다 자기 기준값(threshold.json)으로 셉니다. 모든 글은 서비스와 같은 mask로 가립니다.
  새 시험 글  data/eval/hard_eval.jsonl   추가 학습의 종류를 정한 뒤 따로 쓴 글 (학습·기준값에 쓰지 않음, --final이
                                           비슷한 학습 글을 뺌). 헷갈리는 정상의 오경보, 같은 겉모양 사기의 재현율
  시험 쪽     data/processed/test.jsonl   재현율, 오경보 (그중 data/split/t2.csv의 글이 T2)
  참고        정상 50건(기준값을 정한 글), T1 시나리오(종류를 정할 때 본 글)라 판단에 쓰지 않음

채택 기준 (제안, 팀이 정함): 새 시험 글·시험 쪽·T2의 재현율이 줄지 않고 시험 쪽·T2의 오경보가 늘지 않으며,
--rule fa(12/6)는 새 시험 글의 정상 오경보가 줄어야, --rule either(12/7 추가 학습 2)는 새 시험 글의 재현율이 늘거나
정상 오경보가 줄고 둘 다 나빠지지 않아야 합니다. 맞지 않으면 쓰지 않습니다 (README '학습').
결과는 {새 모델 폴더}/compare.json에도 적습니다 (--out으로 다른 곳에). 글마다의 확률(probs)도 함께 적어, 문서에 적은
글별 확률을 파일로 다시 확인할 수 있게 합니다 (2026-12-07 검토).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from agent.privacy import mask
from train.kcelectra import DATA, MODELS, read_jsonl, scores, t2_ids

BACKUP = MODELS / "backup-2026-12-06"
# (이름, 판단에 씀). 판단에 쓰는 묶음은 decide가 봄
SETS = (("hard", True), ("test", True), ("t2", True), ("normal50", False), ("t1", False), ("tune", False))
NAMES = {"hard": "새 시험 글", "test": "시험 쪽", "t2": "T2", "normal50": "정상 50건 (참고)", "t1": "T1 (참고)",
         "tune": "조정용 시나리오 20건 (참고)"}


def texts(data: Path = DATA) -> dict[str, list[dict]]:
    """묶음마다 {id, label, text(가린 글)}."""
    hard = [{"id": r["id"], "label": int(r["label"]), "text": mask(r["text"])["masked_text"]}
            for r in read_jsonl(data / "eval" / "hard_eval.jsonl")]
    if not hard:
        raise SystemExit("data/eval/hard_eval.jsonl이 없습니다 (추가 학습의 효과를 잴 새 시험 글)")
    test = read_jsonl(data / "processed" / "test.jsonl")
    if not test:
        raise SystemExit("data/processed/test.jsonl이 없습니다 (python -m train.split)")
    t2 = t2_ids(data / "split" / "t2.csv")
    scenarios = read_jsonl(data / "eval" / "scenarios.jsonl")

    def scenario_set(name: str) -> list[dict]:
        return [{"id": s["id"], "label": int(s["gold"]["scam"]), "text": mask(s["text"], s.get("inputs"))["masked_text"]}
                for s in scenarios if s.get("set") == name]
    return {
        "hard": hard,
        "test": test,
        "t2": [r for r in test if r["id"] in t2],
        "normal50": [{"id": r["id"], "label": 0, "text": mask(r["text"])["masked_text"]}
                     for r in read_jsonl(data / "eval" / "normal50.jsonl")],
        "t1": scenario_set("t1"),
        "tune": scenario_set("tune"),  # 규칙·문장을 조정한 글 (참고, 2026-12-07: 문서의 '조정용 사기 12건 중 3건'을 파일로)
    }


def measure(prob, threshold: float, sets: dict[str, list[dict]]) -> dict:
    """묶음마다 재현율·오경보, 기준값 이상이었던 글 id (무엇이 바뀌었는지 보려고), 글마다의 확률."""
    out = {"threshold": threshold}
    for name, rows in sets.items():
        probs = [prob(r["text"]) for r in rows]
        out[name] = {**scores(probs, [r["label"] for r in rows], threshold),
                     "flagged": sorted(r["id"] for r, p in zip(rows, probs) if p >= threshold),
                     "probs": {r["id"]: round(float(p), 6) for r, p in zip(rows, probs)}}
    return out


RULES = {"fa": "새 시험 글의 정상 오경보가 줄어듦 (12/6 추가 학습)",
         "either": "새 시험 글의 재현율이 늘거나 정상 오경보가 줄고, 둘 다 나빠지지 않음 (12/7 추가 학습 2)"}


def decide(old: dict, new: dict, rule: str = "fa") -> tuple[bool, list[str]]:
    """채택 기준 (제안, 기획서 6.1). 맞지 않는 조건을 이유로 돌려줌. 두 규칙 모두 재현율이 줄지 않고 시험 쪽·T2의
    오경보가 늘지 않아야 하고, rule이 새 시험 글에서 무엇이 나아져야 하는지 정함 (RULES)."""
    why = []
    o, n = old["hard"]["false_alarm"], new["hard"]["false_alarm"]
    if o is None or n is None:
        why.append("새 시험 글에 정상이 없음")
    elif rule == "fa" and not n < o:
        why.append(f"새 시험 글의 정상 오경보가 줄지 않음 ({o:.1%} → {n:.1%})")
    elif rule == "either":
        if n > o:
            why.append(f"새 시험 글의 정상 오경보가 늘어남 ({o:.1%} → {n:.1%})")
        ro, rn = old["hard"]["recall"], new["hard"]["recall"]
        if not (n < o or (ro is not None and rn is not None and rn > ro)):
            why.append("새 시험 글에서 재현율도 정상 오경보도 나아지지 않음")
    for name in ("hard", "test", "t2"):
        o, n = old[name]["recall"], new[name]["recall"]
        if o is not None and (n is None or n < o):
            why.append(f"{NAMES[name]}의 재현율이 줄어듦 ({o:.1%} → {n:.1%})")
    for name in ("test", "t2"):
        o, n = old[name]["false_alarm"], new[name]["false_alarm"]
        if o is not None and (n is None or n > o):
            why.append(f"{NAMES[name]}의 오경보가 늘어남 ({o:.1%} → {n:.1%})")
    return not why, why


def pct(x) -> str:
    return "-" if x is None else f"{x:.1%}"


def table(old: dict, new: dict) -> str:
    lines = ["| 묶음 | 사기 / 정상 | 재현율 (이전 → 새) | 오경보 (이전 → 새) |", "|---|---|---|---|"]
    for name, _ in SETS:
        o, n = old[name], new[name]
        lines.append(f"| {NAMES[name]} | {n['n_scam']} / {n['n_normal']} | {pct(o['recall'])} → {pct(n['recall'])} "
                     f"| {pct(o['false_alarm'])} → {pct(n['false_alarm'])} |")
    lines.append(f"\n기준값: 이전 {old['threshold']:.10f}, 새 {new['threshold']:.10f}")
    return "\n".join(lines)


def load(model_dir: Path):
    from agent.models import KcElectra, load_threshold

    model = KcElectra(model_dir / "kcelectra")
    return model.prob, load_threshold(model_dir / "threshold.json")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--old", type=Path, default=BACKUP)
    parser.add_argument("--new", type=Path, default=MODELS)
    parser.add_argument("--rule", choices=sorted(RULES), default="fa",
                        help="새 시험 글에서 나아져야 하는 것: " + ", ".join(f"{k}={v}" for k, v in RULES.items()))
    parser.add_argument("--out", type=Path, help="결과 파일 (기본: {새 모델 폴더}/compare.json)")
    args = parser.parse_args()
    if args.old.resolve() == args.new.resolve():
        raise SystemExit("--old와 --new가 같은 폴더입니다")
    for d in (args.old, args.new):
        if not (d / "kcelectra").exists() or not (d / "threshold.json").exists():
            raise SystemExit(f"{d}에 kcelectra/와 threshold.json이 없습니다")
    sets = texts()
    old, new = (measure(*load(d), sets) for d in (args.old, args.new))
    ok, why = decide(old, new, args.rule)
    print(table(old, new))
    for name in ("hard", "t1"):
        print(f"{NAMES[name]}에서 기준값 이상: 이전 {old[name]['flagged']}, 새 {new[name]['flagged']}")
    print(f"채택 기준 ({RULES[args.rule]}): " + ("맞음" if ok else "맞지 않음\n- " + "\n- ".join(why)))
    out = args.out or args.new / "compare.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"old": str(args.old), "new": str(args.new), "old_result": old, "new_result": new,
                    "rule": args.rule, "meets_criteria": ok, "why_not": why}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
