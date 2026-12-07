"""의미 분석 구성요소만 따로 평가 (2026-12-07): 글 하나 → '구직 사기 문자일 확률' 하나를 내는 둘을 규칙·조사 없이 견줌.

A2의 로컬 모델 자리(B는 Claude 판정 보조)에 들어가는 구성요소만 잽니다. 에이전트의 분석·규칙·조사는 쓰지 않습니다.

- 로컬 모델: KcELECTRA (노트북 안에서 돎)
- Claude: Claude Haiku 5.5에 '구직 사기 문자일 확률(0~100)'을 물음 (B의 판정 보조, 참고 (나)와 같은 질문)

같게 맞춘 것:
- 같은 글: 시험 폴더의 사례를 KcELECTRA와 같이 가린 글 (model_text가 있으면 그것, eval.claude_score.folder_items)
- 같은 기준값 규칙: 조정 쪽 정상(잡알리오 99건)과 정상 50건 각각에서 5% 이하만 의심하는 값 중 높은 값을 시험 글을 재기 전에 정함
  (KcELECTRA는 models/threshold.json, Claude는 eval/out/claude-score/threshold.json)

적는 값: 기준값에서의 정밀도·재현율·F1·오경보율, 기준값과 상관없는 AUROC·AP(평균 정밀도), 글 하나의 시간(중간·상위 10%),
답하지 못한 글. 답하지 못한 글은 '사기 아님'으로 셈 (서비스에서 판정 보조가 실패하면 규칙만으로 감). 로컬 모델은 여기서 모든 글을
다시 재어 시간도 적음 (모델을 올리는 시간과 첫 한 번은 뺌). Claude 점수와 시간은 eval.claude_score score가 적은 값
(a2/prob_claude.json, API 왕복 포함).

python -m eval.signal eval/out/2026-12-06-t2 eval/out/2026-12-07-hard eval/out/2026-12-06 --out eval/out/2026-12-07-signal
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from eval.b_claude import pct, time_stats
from eval.metrics import detection, read_meta

SET_NAMES = {"t2": "T2 실제 신고·공고 (주 벤치마크)", "hard": "새 시험 글 (보조, Claude 초안)",
             "t1": "T1 시나리오 (보조, Claude 초안)", "team": "팀 글"}
SET_NOTES = {
    "t2": "사기는 KcELECTRA 학습 데이터와 같은 출처(Law&Order)이고 정상은 공공기관 공고뿐이라 로컬 모델에 유리한 쉬운 시험입니다.",
    "hard": "헷갈리는 정상(사기 문자와 비슷한 정상 연락)이 든 묶음입니다. 12/6 추가 학습의 채택과 A2에 이미 쓴 글입니다.",
    "t1": "정상 글에만 '계약서'가 나오고 정상 글이 더 깁니다 (기획서 '한계').",
}


def local_scores(model, items: list[tuple[str, str]]) -> dict[str, dict]:
    """로컬 모델로 모든 글을 재고 글마다 시간도 적음. 첫 한 번은 준비 시간이 들어 따로 한 번 돌리고 뺌."""
    if items:
        model.prob(items[0][1])
    out = {}
    for i, text in items:
        t0 = time.perf_counter()
        p = float(model.prob(text))
        out[i] = {"prob": p, "s": time.perf_counter() - t0, "calls": 0}
    return out


def claude_scores(out_dir: Path) -> tuple[dict[str, dict] | None, float | None, str]:
    """eval.claude_score가 적은 Claude 점수와 기준값 (지금 질문 문장·모델로 잰 것인지 load가 확인). 없으면 (None, None, 이유)."""
    from eval import claude_score

    try:
        loaded = claude_score.load(out_dir)
    except SystemExit as e:
        return None, None, str(e)
    saved = json.loads((out_dir / "a2" / "prob_claude.json").read_text(encoding="utf-8"))
    return saved, loaded["threshold"], ""


def evaluate(scores: dict[str, dict], threshold: float, gold: dict) -> dict:
    from sklearn.metrics import average_precision_score, roc_auc_score

    ids = list(gold)
    missing = [k for k in ids if k not in scores]
    failed = sorted(k for k in ids if k in scores and scores[k]["prob"] is None)
    prob = {k: (scores.get(k) or {}).get("prob") for k in ids}
    levels = {k: ("주의" if (prob[k] or 0) >= threshold else "낮음") for k in ids}
    det = detection(levels, gold)
    scored = [k for k in ids if prob[k] is not None]
    y = [int(bool(gold[k]["scam"])) for k in scored]
    p = [prob[k] for k in scored]
    both = len(set(y)) == 2
    seconds = [scores[k]["s"] for k in scored]
    calls = [scores[k].get("calls", 0) for k in ids if k in scores]
    return {"threshold": threshold, **det,
            "auroc": roc_auc_score(y, p) if both else None, "ap": average_precision_score(y, p) if both else None,
            "time": time_stats(seconds), "failed": failed, "missing": missing,
            "calls_per_text": round(sum(calls) / len(calls), 3) if calls else None,
            "missed": sorted(k for k in ids if gold[k]["scam"] and levels[k] == "낮음"),
            "false_alarms": sorted(k for k in ids if not gold[k]["scam"] and levels[k] == "주의")}


def run(out_dirs: list[Path], out: Path, local=None) -> dict:
    from agent.models import CLAUDE_MODEL, load_kcelectra
    from eval.a2 import load_gold
    from eval.claude_score import folder_items

    local = local or load_kcelectra()
    result = {"claude_model": CLAUDE_MODEL,
              "local_threshold": local.threshold, "sets": []}
    for d in out_dirs:
        set_ = read_meta(d).get("set", "t1")
        gold = load_gold(d, set_)
        items = folder_items(d)
        gold = {k: v for k, v in gold.items() if k in dict(items)}
        rows = {}
        kc = local_scores(local, items)
        rows["local"] = {"name": "로컬 모델 (KcELECTRA)", **evaluate(kc, local.threshold, gold)}
        # 같은 글을 eval.a2가 잰 확률(a2/prob.json)과 같은지: 다르면 모델이나 글이 바뀐 것
        old = d / "a2" / "prob.json"
        if old.exists():
            saved = json.loads(old.read_text(encoding="utf-8"))
            diff = [abs(saved[k] - kc[k]["prob"]) for k in kc if k in saved]
            rows["local"]["max_diff_from_a2_prob"] = max(diff) if diff else None
        scores, threshold, why = claude_scores(d)
        name = f"Claude ({CLAUDE_MODEL})"
        rows["claude"] = {"name": name, **evaluate(scores, threshold, gold)} if scores else {"name": name, "absent": why}
        result["sets"].append({"folder": str(d), "set": set_, "cases": len(gold),
                               "scam": sum(bool(v["scam"]) for v in gold.values()),
                               "normal": sum(not v["scam"] for v in gold.values()), "rows": rows})
    out.mkdir(parents=True, exist_ok=True)
    (out / "signal.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "signal.md").write_text(markdown(result), encoding="utf-8")
    return result


def _num(x, digits: int = 3) -> str:
    return "-" if x is None else f"{x:.{digits}f}"


def _time(t: dict | None) -> str:
    return "-" if not t else f"{t['median']}초 · {t['p90']}초"


def _threshold(key: str, thr: float) -> str:
    if key == "local":
        return f"{thr:.5f}"
    from eval.b_claude import score_floor

    return f"{thr:.2f} ({score_floor(thr)}점 이상)"  # 정수 점수 (0.720000001 → 73점 이상)


def markdown(r: dict) -> str:
    lines = ["## 의미 분석 구성요소만 따로 평가 (규칙·조사 없이 확률 하나)", "",
             "두 구성요소가 같은 가린 글을 보고, 같은 규칙(조정 쪽 정상 99건과 정상 50건에서 5% 이하만 의심)으로 시험 글을 재기 전에 "
             "정한 기준값 이상이면 사기로 셉니다. AUROC·AP는 기준값과 상관없이 사기 글에 더 높은 확률을 주는지입니다. "
             "시간은 글 하나의 확률을 받는 데 걸린 시간 (로컬은 노트북 CPU 추론, Claude는 API 왕복)입니다.", ""]
    head = ("| 구성요소 | 기준값 | 정밀도 | 재현율 | F1 | 오경보율 | 찾은 사기 / 놓친 사기 / 오경보 | AUROC | AP "
            "| 글 하나 시간 (중간 · 상위 10%) | 답 못 함 |\n|---|---|---|---|---|---|---|---|---|---|---|")
    for s in r["sets"]:
        lines += [f"### {SET_NAMES.get(s['set'], s['set'])}: {s['cases']}건 (사기 {s['scam']} / 정상 {s['normal']}, "
                  f"`{Path(s['folder']).name}`)", ""]
        if s["set"] in SET_NOTES:
            lines += [f"> {SET_NOTES[s['set']]}", ""]
        lines.append(head)
        for key in ("local", "claude"):
            row = s["rows"][key]
            if "absent" in row:
                lines.append(f"| {row['name']} | 아직 없음 | | | | | | | | | |")
                continue
            lines.append(
                f"| {row['name']} | {_threshold(key, row['threshold'])} | {pct(row['precision'])} | {pct(row['recall'])} "
                f"| {pct(row['f1'])} | {pct(row['fpr'])} | {row['TP']} / {row['FN']} / {row['FP']} | {_num(row['auroc'])} "
                f"| {_num(row['ap'])} | {_time(row['time'])} | {len(row['failed'])} |")
        lines.append("")
        for key in ("local", "claude"):
            row = s["rows"][key]
            if "absent" in row:
                lines.append(f"- {row['name']}: 기준값이나 점수가 아직 없습니다 (python -m eval.claude_score threshold와 "
                             "score를 먼저 돌림. 자세히는 signal.json)")
                continue
            parts = [f"놓친 사기 {len(row['missed'])}건" + (f" ({', '.join(row['missed'][:8])})" if row["missed"] else ""),
                     f"오경보 {len(row['false_alarms'])}건" + (f" ({', '.join(row['false_alarms'][:8])})" if row["false_alarms"] else "")]
            if row.get("calls_per_text"):
                parts.append(f"글 하나에 API 호출 {row['calls_per_text']}번 (다시 시도 포함)")
            if row.get("max_diff_from_a2_prob") is not None:
                parts.append(f"eval.a2의 확률과 최대 차이 {row['max_diff_from_a2_prob']:.2e}")
            lines.append(f"- {row['name']}: " + ", ".join(parts))
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    import argparse
    from datetime import date

    from eval.run import check_fake

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out_dirs", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    check_fake(False, {"kcelectra"})
    out = args.out or Path(__file__).resolve().parent / "out" / f"{date.today().isoformat()}-signal"
    run(args.out_dirs, out)
    print((out / "signal.md").read_text(encoding="utf-8"))
    print(f"→ {out / 'signal.md'}")


if __name__ == "__main__":
    main()
