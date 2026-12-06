"""A2 계산 (기획서 6.2 'A2', 2026-12-07): 시험 기록에 A2의 규칙을 적용합니다. Claude를 부르지 않습니다.

python -m eval.run --set hard                                    # 먼저 새 시험 글에서 B·C (T2와 같은 방법)
python -m eval.a2 eval/out/2026-12-07-hard eval/out/2026-12-06-t2 eval/out/2026-12-06

A2 = A의 기록 + score.local_floor ('회사 정보 숨김'이고 '낮음'이고 KcELECTRA 확률이 기준값 이상이면 '주의').
조사·질문을 끈 T2·새 시험 글·팀 글은 A = B라 B의 기록에 적용합니다. 서비스는 같은 함수를 대응 고르기 직전에 부릅니다.
확률은 지금 모델(models/)로 다시 재어 폴더의 a2/에 둡니다 (12/6 폴더의 prob.json은 이전 모델이라 그대로 둠).

채택 규칙 (재기 전에 정함, 기획서 6.2): 1) T2(참고)에서 A2가 B보다 사기를 더 찾고 오경보가 늘지 않음
2) 새 시험 글에서 A2의 오경보가 B보다 1건 넘게 늘지 않음 3) T1 세 회차 모두 A2의 오경보가 B보다 많지 않음.
폴더마다 a2/a2.json과 a2/a2.md(넘긴 모든 폴더의 표)를 남기고 표를 출력합니다.

참고 (2026-12-07, A2 결과를 본 뒤. 판단에 쓰지 않음): 같은 자리·같은 규칙에 KcELECTRA 대신 Claude Haiku를 넣은 값.
  --claude-slot    (가) 같은 글·같은 회차의 C 답이 '주의' 이상이면 신호 (API 호출 없음, 근사)
  --claude-score   (나) Claude에 '구직 사기 문자일 확률'만 묻고 KcELECTRA와 같은 규칙의 기준값 (eval/claude_score.py가 먼저)
"""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

from agent.privacy import mask
from agent.score import local_floor
from eval.metrics import (
    DETECTED,
    by_run,
    detection,
    load_records,
    local_only,
    per_system,
    read_meta,
)

NAMES = {"t1": "T1 시나리오 (참고)", "t2": "T2 공개 데이터 (참고)", "hard": "새 시험 글", "team": "팀이 쓴 글"}
PUBLIC = ("t2", "hard", "team")  # 조사·질문을 끈 묶음 (A = B)
NEEDED = ("t2", "hard", "t1")  # 채택 규칙의 세 조건


def cases_for(set_: str) -> list[dict]:
    """로컬 모델이 볼 글 (eval.run과 같은 사례)."""
    if set_ == "t1":
        from eval.scenarios import load

        return [s.case() for s in load(strict=False) if s.set == "t1"]
    if set_ == "t2":
        from eval.run import t2_cases

        return t2_cases()
    if set_ == "hard":
        from eval.run import hard_cases

        return hard_cases()[0]
    if set_ == "team":
        from eval import team

        return team.load_team()[0]
    raise SystemExit(f"A2는 T1·T2·새 시험 글·팀 글에서만 잽니다 (이 폴더: {set_})")


def load_gold(out_dir: Path, set_: str) -> dict[str, dict]:
    path = out_dir / "gold.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    from eval.scenarios import load

    return {s.id: s.gold.model_dump(by_alias=True) for s in load(strict=False) if s.set == set_}


def factor_names(rec: dict) -> set[str]:
    return {f["name"] if isinstance(f, dict) else f for f in rec.get("factors", [])}


def a2_levels(recs: dict[str, dict], prob: dict[str, float | None], threshold: float) -> dict[str, str | None]:
    return {c: local_floor(r["level"], factor_names(r), prob.get(c), threshold) for c, r in recs.items()}


def c_signal(c_recs: dict[str, dict]) -> dict[str, float]:
    """(가) C의 답이 '주의' 이상이면 1.0, 아니면 0.0 (기준값 0.5로 local_floor에 넣음). 답하지 못한 C는 0.0."""
    return {k: 1.0 if r.get("level") in DETECTED else 0.0 for k, r in c_recs.items()}


def changed(before: dict[str, str | None], after: dict[str, str | None], gold: dict[str, dict]) -> list[list]:
    """A2가 올린 사례: [사례, 정답이 사기인지, 원래 위험도]."""
    return [[c, bool(gold[c]["scam"]), before[c]] for c in sorted(before) if c in gold and after[c] != before[c]]


def calls(recs: dict[str, dict]) -> float | None:
    vals = [(r.get("counts") or {}).get("claude", 0) for r in recs.values()]
    return sum(vals) / len(vals) if vals else None


def median_s(recs: dict[str, dict]) -> float | None:
    vals = [r["elapsed_s"] for r in recs.values() if r.get("elapsed_s") is not None]
    return statistics.median(vals) if vals else None


def check(set_: str, runs: list[dict]) -> dict | None:
    """채택 규칙에서 이 묶음의 조건. 팀 글은 조건 없음 (건수로 적기만)."""
    b = [r["B"] for r in runs]
    a2 = [r["A2"] for r in runs]
    if set_ == "t2":
        ok = a2[0]["TP"] > b[0]["TP"] and a2[0]["FP"] <= b[0]["FP"]
        return {"ok": ok, "rule": "사기를 더 찾고 오경보가 늘지 않음",
                "value": f"찾은 사기 {b[0]['TP']} → {a2[0]['TP']}, 오경보 {b[0]['FP']} → {a2[0]['FP']}"}
    if set_ == "hard":
        ok = a2[0]["FP"] - b[0]["FP"] <= 1 and a2[0]["TP"] >= b[0]["TP"]
        return {"ok": ok, "rule": "오경보 증가 1건 이하 (재현율은 B 이상)",
                "value": f"찾은 사기 {b[0]['TP']} → {a2[0]['TP']}, 오경보 {b[0]['FP']} → {a2[0]['FP']}"}
    if set_ == "t1":
        if len(runs) < 3:  # 2026-12-07 검토: 회차가 하나여도 통과했음
            return {"ok": False, "rule": "세 회차 모두 오경보가 B보다 많지 않음", "value": f"회차 {len(runs)}개 (3개여야 함)"}
        ok = all(x["FP"] <= y["FP"] for x, y in zip(a2, b))
        return {"ok": ok, "rule": "세 회차 모두 오경보가 B보다 많지 않음",
                "value": "오경보 B " + "·".join(str(y["FP"]) for y in b) + ", A2 " + "·".join(str(x["FP"]) for x in a2)}
    return None


def run(out_dir: Path, kcelectra, tfidf=None, cases: list[dict] | None = None, claude_slot: bool = False,
        claude_score: dict | None = None) -> dict:
    """claude_score: (나)의 {"prob": {사례: 0~1 또는 None}, "threshold": float, "seconds": [초], "calls": [번]}."""
    meta = read_meta(out_dir)
    set_ = meta.get("set", "t1")
    if cases is None:
        cases = cases_for(set_)
    gold = load_gold(out_dir, set_)
    from eval.run import probs

    sub = out_dir / "a2"
    sub.mkdir(exist_ok=True)
    cases = [c for c in cases if c["id"] in gold]
    prob = probs(cases, kcelectra, sub / "prob.json")
    local = {"kcelectra": local_only(prob, kcelectra.threshold, gold)}
    if tfidf is not None:
        local["tfidf"] = local_only(probs(cases, tfidf, sub / "prob_tfidf.json"), tfidf.threshold, gold)
    runs_by = by_run(load_records(out_dir / "records.jsonl"))
    base = "B" if set_ in PUBLIC else "A"
    runs = []
    for b, a, c in zip(per_system(runs_by, "B"), per_system(runs_by, base), per_system(runs_by, "C")):
        before = {k: r["level"] for k, r in a.items()}
        after = a2_levels(a, prob, kcelectra.threshold)
        row = {"B": detection({k: r["level"] for k, r in b.items()}, gold), "A2": detection(after, gold),
               "C": detection({k: r["level"] for k, r in c.items()}, gold), "changed": changed(before, after, gold),
               "calls": {"B": calls(b), "C": calls(c)}, "median_s": {"B": median_s(b), "C": median_s(c)}}
        if base == "A":
            row["A"] = detection(before, gold)
        if claude_slot:
            after_c = a2_levels(a, c_signal(c), 0.5)
            row["A2-C"], row["changed_C"] = detection(after_c, gold), changed(before, after_c, gold)
        if claude_score is not None:
            after_s = a2_levels(a, claude_score["prob"], claude_score["threshold"])
            row["A2-score"], row["changed_score"] = detection(after_s, gold), changed(before, after_s, gold)
        runs.append(row)
    if not runs:
        raise SystemExit(f"{out_dir}에 B·{base}·C의 기록이 없습니다")
    out = {"folder": str(out_dir), "set": set_, "base": base, "threshold": kcelectra.threshold,
           "tfidf_threshold": getattr(tfidf, "threshold", None), "fake": bool(meta.get("fake")),
           "runs": runs, "local": local, "check": check(set_, runs)}
    if claude_score is not None:
        sc = claude_score
        out["claude_score"] = {
            "threshold": sc["threshold"], "failed": sorted(k for k in gold if sc["prob"].get(k) is None),
            "median_s": statistics.median(sc["seconds"]) if sc["seconds"] else None,
            "calls": mean(sc["calls"]),
            # 답하지 못한 글은 '사기 아님'으로 셈 (C와 같은 규칙, 2026-12-07 검토: 전에는 분모에서 뺐음)
            "only": local_only({k: 0.0 if v is None else v for k, v in sc["prob"].items()}, sc["threshold"], gold)}
    return out


def local_seconds(model, cases: list[dict], n: int = 20) -> float | None:
    """건당 로컬 추론 시간의 중간값 (글을 가린 뒤 확률 하나). 모델을 올리는 시간은 뺌."""
    texts = [mask(c.get("model_text", c["text"]), c["inputs"])["masked_text"] for c in cases[:n]]
    if not texts:
        return None
    model.prob(texts[0])  # 처음 한 번은 준비 시간이 들어 뺌
    times = []
    for t in texts:
        t0 = time.perf_counter()
        model.prob(t)
        times.append(time.perf_counter() - t0)
    return statistics.median(times)


def pct(x: float | None) -> str:
    return "-" if x is None else f"{x * 100:.1f}%"


def mean(values: list) -> float | None:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def _row(name: str, label: str, dets: list[dict], extra: str = "") -> str:
    cells = [pct(mean([d[k] for d in dets])) for k in ("precision", "recall", "f1", "fpr")]
    counts = "·".join(str(d["FN"]) for d in dets) + " / " + "·".join(str(d["FP"]) for d in dets)
    return f"| {name} | {label} | " + " | ".join(cells) + f" | {counts} | {extra} |"


def _num(x: float | None, fmt: str) -> str:
    return "-" if x is None else format(x, fmt)


def _cost(runs: list[dict], system: str) -> str:
    return (f"{_num(mean([r['calls'][system] for r in runs]), '.2f')} · "
            f"{_num(mean([r['median_s'][system] for r in runs]), '.1f')}초")


def decide(results: list[dict]) -> str:
    by_set = {r["set"]: r for r in results if not r["fake"]}
    missing = [NAMES[s] for s in NEEDED if s not in by_set]
    if missing:
        return f"판단하지 않음: 빠진 시험 {', '.join(missing)} (채택 규칙의 세 조건이 모두 있어야 함)"
    failed = [NAMES[s] for s in NEEDED if not by_set[s]["check"]["ok"]]
    return ("최종 구성을 A2로 바꿈 (세 조건 모두 만족)" if not failed
            else f"B 그대로 (맞지 않은 조건: {', '.join(failed)})")


def table(results: list[dict], local_s: float | None = None) -> str:
    lines = ["| 시험 | 구성 | 정밀도 | 재현율 | F1 | 오경보율 | 놓친 사기 / 오경보 (회차마다) | 건당 Claude 호출 · 걸린 시간 (중간값) |",
             "|---|---|---|---|---|---|---|---|"]
    for res in results:
        name = NAMES.get(res["set"], res["set"]) + (" (가짜 모델)" if res["fake"] else "")
        runs = res["runs"]
        lines.append(_row(name, "B: 에이전트만", [r["B"] for r in runs], _cost(runs, "B")))
        if res["base"] == "A":
            lines.append(_row("", "A: 에이전트 + 로컬 모델 (멈춤 막기)", [r["A"] for r in runs]))
        a2_cost = "B와 같음 + 로컬 추론" + (f" {local_s:.2f}초" if local_s is not None else "")
        lines.append(_row("", "**A2: A + '회사 정보 숨김'의 낮음을 로컬 모델로 주의**", [r["A2"] for r in runs],
                          a2_cost))
        if "A2-C" in runs[0]:
            lines.append(_row("", "참고 (가): A2의 자리에 Claude (같은 글의 C 답이 '주의' 이상)", [r["A2-C"] for r in runs],
                              "B + Claude 1번 · " + _num(mean([r["median_s"]["C"] for r in runs]), ".1f") + "초 (C)"))
        if "A2-score" in runs[0]:
            sc = res["claude_score"]
            lines.append(_row("", f"참고 (나): A2의 자리에 Claude (사기 확률 질문, 기준값 {sc['threshold']:.2f})",
                              [r["A2-score"] for r in runs],
                              f"B + Claude {_num(sc['calls'], '.2f')}번 · {_num(sc['median_s'], '.1f')}초"))
        lines.append(_row("", "C: Claude만", [r["C"] for r in runs], _cost(runs, "C")))
        lines.append(_row("", "참고: KcELECTRA만 (지금 모델)", [res["local"]["kcelectra"]]))
        if "tfidf" in res["local"]:
            lines.append(_row("", "참고: TF-IDF만 (지금 모델)", [res["local"]["tfidf"]]))
        if "claude_score" in res:
            lines.append(_row("", "참고: Claude 사기 확률만 (나)", [res["claude_score"]["only"]]))
    lines.append("")
    for res in results:
        ups = {c: scam for r in res["runs"] for c, scam, _ in r["changed"]}
        found = sorted(c for c, scam in ups.items() if scam)
        alarms = sorted(c for c, scam in ups.items() if not scam)
        line = (f"- {NAMES.get(res['set'], res['set'])}: A2가 '주의'로 올린 사기 {len(found)}건, 새 오경보 {len(alarms)}건"
                + (f" ({', '.join(alarms)})" if alarms else ""))
        if res["check"]:
            line += f". 조건 '{res['check']['rule']}': {res['check']['value']} → {'맞음' if res['check']['ok'] else '안 맞음'}"
        lines.append(line)
        for key, label in (("changed_C", "(가) Claude 자리 (C 답)"), ("changed_score", "(나) Claude 자리 (사기 확률)")):
            if key in res["runs"][0]:
                ups = {c: scam for r in res["runs"] for c, scam, _ in r[key]}
                alarms = sorted(c for c, scam in ups.items() if not scam)
                lines.append(f"  - {label}: 올린 사기 {sum(ups.values())}건, 새 오경보 {len(alarms)}건"
                             + (f" ({', '.join(alarms)})" if alarms else ""))
        if res.get("claude_score", {}).get("failed"):
            lines.append(f"  - (나) Claude가 답하지 못한 글 {len(res['claude_score']['failed'])}건 (신호 없음으로 셈)")
    lines.append(f"- 판단: {decide(results)}")
    lines.append("- A2는 Claude를 더 부르지 않습니다. A2의 걸린 시간은 B에 로컬 추론을 더한 것입니다. "
                 "T1의 걸린 시간은 고정 결과로 잰 것이라 실제와 다릅니다 (실제 API 값은 기획서 6.2).")
    lines.append("- T2는 KcELECTRA 학습과 같은 출처이고, T1·T2는 A2의 규칙을 정할 때 본 글이라 참고입니다. "
                 "새 시험 글은 Claude 초안이고 추가 학습한 모델을 고를 때 쓴 글입니다 (기획서 6.2 'A2').")
    if any("A2-C" in r["runs"][0] or "A2-score" in r["runs"][0] for r in results):
        lines.append("- 참고 (가)·(나)는 A2 결과를 본 뒤의 비교라 판단에 쓰지 않습니다. (가)는 C의 답(대응까지 쓰는 질문)을 신호로 "
                     "빌려 쓴 근사이고, (나)는 사기 확률만 묻는 Claude 호출에 KcELECTRA와 같은 규칙의 기준값입니다.")
    return "\n".join(lines) + "\n"


def main() -> None:
    import argparse

    from agent.models import load_kcelectra, load_tfidf
    from eval.run import check_fake

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out_dirs", type=Path, nargs="+")
    parser.add_argument("--claude-slot", action="store_true", help="참고 (가): A2의 자리에 같은 글의 C 답")
    parser.add_argument("--claude-score", action="store_true",
                        help="참고 (나): A2의 자리에 Claude 사기 확률 (먼저 python -m eval.claude_score)")
    args = parser.parse_args()
    check_fake(False, {"kcelectra"})
    kcelectra, tfidf = load_kcelectra(), load_tfidf()
    results = []
    for d in args.out_dirs:
        score = None
        if args.claude_score:
            from eval import claude_score

            score = claude_score.load(d)
        results.append(run(d, kcelectra, tfidf, claude_slot=args.claude_slot, claude_score=score))
    hard = next((d for d, r in zip(args.out_dirs, results) if r["set"] == "hard"), args.out_dirs[0])
    local_s = local_seconds(kcelectra, cases_for(read_meta(hard).get("set", "t1")))
    text = table(results, local_s)
    for res, d in zip(results, args.out_dirs):
        (d / "a2" / "a2.json").write_text(json.dumps({**res, "local_s": local_s}, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
        (d / "a2" / "a2.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
