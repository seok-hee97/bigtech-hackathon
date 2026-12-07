"""사후 실험: 로컬 모델의 다른 역할을 기존 기록으로 계산합니다 (기획서 6.2 '사후 실험'). API를 부르지 않습니다.

python -m eval.posthoc eval/out/2026-12-06 eval/out/2026-12-06-t2

역할 '최소 주의': KcELECTRA 확률이 기준값 이상이면 B의 위험도를 '주의' 아래로 내리지 않습니다. 에이전트가 끝난 뒤에
적용하므로 조사·질문은 B와 같고, 그래서 B의 기록과 prob.json만으로 계산됩니다. T1·T2 결과를 본 뒤 정한 역할이라
최종 구성 결정 규칙(6.2)에는 쓰지 않고, 서비스에도 넣지 않습니다 (결과를 본 뒤의 계산이라는 것을 함께 적음).
폴더마다 posthoc.json과 posthoc.md를 남기고 표를 출력합니다.
"""

from __future__ import annotations

import json
from pathlib import Path

from eval.metrics import DETECTED, by_run, detection, load_records, per_system, read_local, read_meta

FLOOR = "주의"
NAMES = {"t1": "T1 시나리오", "t2": "T2 공개 데이터", "t3": "T3 SCAMBENCH"}


def floor(level: str | None, prob: float | None, threshold: float) -> str | None:
    """확률이 기준값 이상이고 B가 '주의' 아래(낮음·확인 부족·답 없음)면 '주의'. 확률이 없으면 그대로."""
    if prob is not None and prob >= threshold and level not in DETECTED:
        return FLOOR
    return level


def compare(levels: dict[str, str | None], prob: dict[str, float], threshold: float, gold: dict[str, dict]) -> dict:
    """한 회차의 B와 B + 최소 주의. 바뀐 사례는 (사례, 정답이 사기인지, B의 위험도)."""
    floored = {c: floor(lv, prob.get(c), threshold) for c, lv in levels.items()}
    changed = [(c, bool(gold[c]["scam"]), levels[c]) for c in sorted(levels)
               if c in gold and floored[c] != levels[c]]
    return {"B": detection(levels, gold), "floor": detection(floored, gold), "changed": changed}


def load_gold(out_dir: Path, meta: dict) -> dict[str, dict]:
    if meta.get("set") in ("t2", "t3"):
        return json.loads((out_dir / "gold.json").read_text(encoding="utf-8"))
    from eval.scenarios import load

    run_set = meta.get("set", "t1")
    return {s.id: s.gold.model_dump(by_alias=True) for s in load(strict=False) if s.set == run_set}


def run(out_dir: Path) -> dict:
    meta = read_meta(out_dir)
    records = load_records(out_dir / "records.jsonl")
    threshold = next((r["threshold"] for r in records if r.get("threshold") is not None), None)
    local = read_local(out_dir, threshold if threshold is not None else 0.5)
    if "kcelectra" not in local:
        raise SystemExit(f"{out_dir}에 KcELECTRA 확률(prob.json)이 없습니다 (T3처럼 로컬 모델을 쓰지 않은 시험)")
    prob, threshold = local["kcelectra"]
    gold = load_gold(out_dir, meta)
    per = per_system(by_run(records), "B")
    runs = [compare({c: r["level"] for c, r in recs.items()}, prob, threshold, gold) for recs in per]
    return {"folder": str(out_dir), "set": meta.get("set", "t1"), "threshold": threshold, "runs": runs,
            "fake": bool(meta.get("fake"))}


def pct(x: float | None) -> str:
    return "-" if x is None else f"{x * 100:.1f}%"


def mean(values: list[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def table(results: list[dict]) -> str:
    lines = ["| 시험 | 구성 | 정밀도 | 재현율 | F1 | 오경보율 | 놓친 사기 / 오경보 (회차마다) |",
             "|---|---|---|---|---|---|---|"]
    for res in results:
        name = NAMES.get(res["set"], res["set"]) + (" (가짜 모델)" if res["fake"] else "")
        for key, label in (("B", "B: 규칙만 (12/7 전의 B)"), ("floor", "규칙만 + 로컬 모델 '최소 주의' (사후)")):
            dets = [r[key] for r in res["runs"]]
            cells = [pct(mean([d[k] for d in dets])) for k in ("precision", "recall", "f1", "fpr")]
            counts = "·".join(str(d["FN"]) for d in dets) + " / " + "·".join(str(d["FP"]) for d in dets)
            lines.append(f"| {name if key == 'B' else ''} | {label} | " + " | ".join(cells) + f" | {counts} |")
    lines.append("")
    for res in results:
        changed = {c: (scam, lv) for r in res["runs"] for c, scam, lv in r["changed"]}
        if changed:
            found = sorted(c for c, (scam, _) in changed.items() if scam)
            alarms = sorted(c for c, (scam, _) in changed.items() if not scam)
            lines.append(f"- {NAMES.get(res['set'], res['set'])}: '주의'로 올라간 사기 {len(found)}건, "
                         f"새 오경보 {len(alarms)}건" + (f" ({', '.join(alarms)})" if alarms else ""))
    lines.append("- T1·T2 결과를 본 뒤 정한 역할의 계산입니다. 결정 규칙에 쓰지 않고, T2는 KcELECTRA 학습과 같은 출처라 "
                 "로컬 모델에 유리합니다 (기획서 6.2).")
    return "\n".join(lines) + "\n"


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out_dirs", type=Path, nargs="+")
    args = parser.parse_args()
    results = [run(d) for d in args.out_dirs]
    text = table(results)
    for res, d in zip(results, args.out_dirs):
        (d / "posthoc.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        (d / "posthoc.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
