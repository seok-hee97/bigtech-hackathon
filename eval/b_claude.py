"""B (에이전트 + Claude 판정 보조) 시험 (기획서 6.2 'B', 2026-12-07 팀 결정).

B는 A2의 로컬 모델 자리에 Claude Haiku 5.5의 '구직 사기 문자일 확률'을 씁니다 (같은 두 역할: 기준값 이상이면 조사를
일찍 끝내지 못함, 끝난 뒤 '회사 정보 숨김'인 '낮음'을 '주의'로). 확률은 분석과 같은 가린 글로 분석과 동시에 묻습니다.

python -m eval.b_claude run                 # T2: 실제 Claude로 B를 처음부터 끝까지 1번 (조사·질문 끔), 건당 시간
python -m eval.b_claude run --limit 3       # 앞 3건만 (eval/out/{날짜}-t2-bclaude-limit3)
python -m eval.b_claude report eval/out/t2-bclaude --base eval/out/t2

report는 두 가지를 적습니다.
- 실측: 이번에 처음부터 끝까지 돌린 B (분석도 새로 함). 같은 회차의 '규칙만'(올리기 전 위험도)도 함께.
- 같은 기록 비교: 12/6 T2의 B 기록(규칙만, A2도 이 기록으로 계산함) + 이번 Claude 확률. A2와 신호만 다름.
A2·C는 12/6 기록 그대로입니다 (A2 = 12/6 B 기록 + KcELECTRA, 시간은 B 기록 + 로컬 추론).
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import threading
import time
from datetime import date
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from agent.graph import build, run_config
from agent.score import local_floor
from agent.tools import Tools
from eval.metrics import DETECTED as CAUGHT
from eval.metrics import by_run, detection, load_records, per_system, read_meta
from eval.run import (OUT_DIR, ApiTrouble, check_fake, check_texts, done_keys, finish_graph, log_error, record,
                      t2_cases, t2_gold, with_limit, with_retry, write_meta)

SYSTEM = "B"  # 기록의 구성 이름 (이 폴더에는 새 B만 있음)


class TimedClaude:
    """Claude 호출마다 걸린 시간을 적음 (분석과 판정 보조가 동시에 돌아 따로 재야 함). 나머지는 그대로 넘김."""

    def __init__(self, claude):
        self._claude = claude
        self._lock = threading.Lock()
        self.log: list[tuple[str, float]] = []

    def __getattr__(self, name):
        return getattr(self._claude, name)

    def _timed(self, name, *args, **kwargs):
        t0 = time.perf_counter()
        try:
            return getattr(self._claude, name)(*args, **kwargs)
        finally:
            with self._lock:
                self.log.append((name, time.perf_counter() - t0))

    def analyze(self, *args, **kwargs):
        return self._timed("analyze", *args, **kwargs)

    def score(self, *args, **kwargs):
        return self._timed("score", *args, **kwargs)


def b_record(values: dict, case_id: str, elapsed: float, threshold: float, log: list[tuple[str, float]]) -> dict:
    rec = record(values, SYSTEM, case_id, 1, None, None, elapsed)
    raised = bool(values.get("claude_raised"))
    secs = {}
    for name, s in log:
        secs[name] = round(secs.get(name, 0.0) + s, 3)
    return {**rec, "claude_prob": values.get("claude_prob"), "claude_threshold": threshold,
            "claude_raised": raised, "level_rules": "낮음" if raised else values.get("level"), "call_s": secs}


def run(limit: int = 0, out: Path | None = None) -> Path:
    from agent.models import load_claude

    check_fake(False, {"claude"})
    claude = TimedClaude(load_claude())
    threshold = claude.score_threshold
    gold = t2_gold()
    cases = t2_cases()[: limit or None]
    day = date.today().isoformat()
    out = out or OUT_DIR / (f"{day}-t2-bclaude" + (f"-limit{limit}" if limit else ""))
    write_meta(out, with_limit({"set": "t2", "system": "B (에이전트 + Claude 판정 보조)", "fake": False,
                                "claude_threshold": threshold}, limit))
    records_path = out / "records.jsonl"
    (out / "gold.json").write_text(json.dumps(gold, ensure_ascii=False, indent=1), encoding="utf-8")
    check_texts(cases, out, records_path)
    skip = done_keys(records_path, last=SYSTEM)
    graph = build(claude=claude, kcelectra=None, tools=Tools(mode="off", claude=claude),
                  checkpointer=InMemorySaver(), claude_signal=True)

    def attempt(case: dict, n: int) -> list[dict]:
        cfg = run_config(f"bclaude-{case['id']}" + (f"-retry{n}" if n else ""), live=False)
        start = {"raw_text": case["text"], "inputs": case["inputs"], "situations": case["situations"],
                 "mode": "B", "choose_mode": "claude"}
        claude.log = []
        t0 = time.monotonic()
        values = finish_graph(graph, start, cfg, case["answers"])
        return [b_record(values, case["id"], time.monotonic() - t0, threshold, claude.log)]

    for i, case in enumerate(cases, 1):
        if (1, case["id"]) in skip:
            continue
        try:
            rows = with_retry(lambda n: attempt(case, n), case["id"])
        except (ValueError, ApiTrouble) as e:
            log_error(out, 1, case["id"], e)
            continue
        with open(records_path, "a", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        r = rows[0]
        print(f"{i}/{len(cases)} {case['id']}: {r['level']}" + (" (Claude로 올림)" if r["claude_raised"] else "")
              + f" p={r['claude_prob']} {r['elapsed_s']}초", flush=True)
    return records_path


# ── 결과 정리 ────────────────────────────────────────────


def time_stats(values: list[float]) -> dict | None:
    if not values:
        return None
    v = sorted(values)
    return {"n": len(v), "median": round(statistics.median(v), 2), "mean": round(statistics.mean(v), 2),
            "p90": round(v[min(len(v) - 1, int(0.9 * len(v)))], 2), "max": round(v[-1], 2),
            "total_min": round(sum(v) / 60, 1)}


def names(rec: dict) -> set[str]:
    return {f["name"] if isinstance(f, dict) else f for f in rec.get("factors", [])}


def report(folder: Path, base: Path) -> dict:
    gold = json.loads((folder / "gold.json").read_text(encoding="utf-8"))
    meta = read_meta(folder)
    thr = meta["claude_threshold"]
    recs = {r["case"]: r for r in load_records(folder / "records.jsonl") if r["system"] == SYSTEM}
    gold = {k: v for k, v in gold.items() if k in recs}  # --limit이면 돈 사례만
    prob = {k: r.get("claude_prob") for k, r in recs.items()}

    # 같은 글인지: 12/6 기록 뒤 T2 글이 바뀌었으면 같은 기록 비교를 믿을 수 없음
    old_marks = json.loads((base / "case_text.json").read_text(encoding="utf-8"))
    new_marks = json.loads((folder / "case_text.json").read_text(encoding="utf-8"))
    moved = sorted(k for k in gold if old_marks.get(k) != new_marks.get(k))

    runs = by_run(load_records(base / "records.jsonl"))
    old_b = per_system(runs, "B")[0]
    old_c = per_system(runs, "C")[0]
    a2 = json.loads((base / "a2" / "a2.json").read_text(encoding="utf-8"))
    kc_prob = json.loads((base / "a2" / "prob_service.json").read_text(encoding="utf-8"))
    local_s = a2["local_s"]["s"]

    lv = lambda d: {k: d[k] for k in gold}  # noqa: E731
    new_final = {k: r["level"] for k, r in recs.items()}
    new_rules = {k: r["level_rules"] for k, r in recs.items()}
    same_b = {k: local_floor(old_b[k]["level"], names(old_b[k]), prob.get(k), thr) for k in gold}
    a2_levels = {k: local_floor(old_b[k]["level"], names(old_b[k]), kc_prob.get(k), a2["threshold"]) for k in gold}
    score_only = {k: ("주의" if (prob.get(k) or 0) >= thr else "낮음") for k in gold}
    # 같은 실행의 A2: 이번 기록(올리기 전 위험도, 위험 요소)에 KcELECTRA 확률 (2026-12-07 검토: 12/6 기록의 A2와 12/7 실측 B를
    # 견주면 분석 날짜의 차이가 섞임. 같은 기록이면 A2와 B는 신호만 다름)
    a2_same_run = {k: local_floor(recs[k]["level_rules"], names(recs[k]), kc_prob.get(k), a2["threshold"]) for k in gold}

    def raised(before: dict, after: dict) -> dict:
        ups = [k for k in gold if after[k] != before[k]]
        return {"scam": sum(gold[k]["scam"] for k in ups), "normal": [k for k in ups if not gold[k]["scam"]]}

    old_levels = {k: old_b[k]["level"] for k in gold}

    calls = [(r.get("counts") or {}).get("claude", 0) for r in recs.values()]
    call_s = {name: time_stats([r["call_s"][name] for r in recs.values() if name in r.get("call_s", {})])
              for name in ("analyze", "score")}
    slower = sum(1 for r in recs.values()
                 if r.get("call_s", {}).get("score", 0) > r.get("call_s", {}).get("analyze", 0))
    out = {
        "folder": str(folder), "base": str(base), "claude_threshold": thr, "cases": len(gold),
        "texts_changed_since_base": moved,
        "measured": {
            "B": detection(lv(new_final), gold), "B_rules_only_same_run": detection(lv(new_rules), gold),
            "raised": raised(lv(new_rules), lv(new_final)),
            "high_only": detection(lv(new_final), gold, high_only=True),
            "time": time_stats([r["elapsed_s"] for r in recs.values()]),
            "time_scam": time_stats([recs[k]["elapsed_s"] for k in gold if gold[k]["scam"]]),
            "time_normal": time_stats([recs[k]["elapsed_s"] for k in gold if not gold[k]["scam"]]),
            "call_s": call_s, "score_slower_than_analysis": slower,
            "claude_calls_per_case": round(sum(calls) / len(calls), 3) if calls else None,
            "score_failed": sorted(k for k in gold if prob.get(k) is None),
            "analysis_failed": sorted(k for k, r in recs.items() if r["level"] == "확인 부족"),
            "over_40s": sum(r["elapsed_s"] > 40 for r in recs.values()),
            "A2_same_run": detection(lv(a2_same_run), gold),
            "A2_same_run_differs_from_B": sorted(k for k in gold if (a2_same_run[k] in CAUGHT) != (new_final[k] in CAUGHT)),
        },
        "same_records": {  # 12/6 B 기록에 신호만 바꿈
            "B_claude": detection(same_b, gold), "B_claude_raised": raised(old_levels, same_b),
            "A2_kcelectra": detection(a2_levels, gold), "A2_raised": raised(old_levels, a2_levels),
            "rules_only": detection(old_levels, gold),
        },
        "reference": {
            "C": detection({k: old_c[k]["level"] for k in gold}, gold),
            "C_time": time_stats([old_c[k]["elapsed_s"] for k in gold]),
            "rules_only_time": time_stats([old_b[k]["elapsed_s"] for k in gold]),
            "A2_time": time_stats([old_b[k]["elapsed_s"] + local_s for k in gold]),
            "A2_local_s": local_s,
            "claude_score_only": detection(score_only, gold),
        },
    }
    (folder / "report.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "report.md").write_text(markdown(out), encoding="utf-8")
    return out


def pct(x) -> str:
    return "-" if x is None else f"{x * 100:.1f}%"


def row(name: str, d: dict, extra: str = "") -> str:
    return (f"| {name} | {pct(d['precision'])} | {pct(d['recall'])} | {pct(d['f1'])} | {pct(d['fpr'])} "
            f"| {d['TP']} / {d['FN']} / {d['FP']} |{extra}")


def tcell(t: dict | None) -> str:
    return "-" if not t else f" {t['median']}초 · {t['mean']}초 · {t['p90']}초 · {t['max']}초 · {t['total_min']}분 |"


def score_floor(thr: float) -> int:
    """정수 % 점수에서 기준값 이상이 되는 가장 작은 점수 (0.720000001 → 73, 0.73 → 73). 서비스와 같이 점수/100을 기준값과 견줌
    (Claude.score). 2026-12-07: ceil(round(thr*100, 6))은 0.720000001의 작은 차이를 반올림으로 지워 72가 됐음. 없으면 101."""
    return next((k for k in range(101) if k / 100 >= thr), 101)


def markdown(o: dict) -> str:
    m, s, ref = o["measured"], o["same_records"], o["reference"]
    bn = Path(o["base"]).name  # 같은 기록 비교의 기준 폴더 (T2 규칙만 기록, README 순서면 t2)
    head = ("| 구성 | 정밀도 | 재현율 | F1 | 오경보율 | 찾은 사기 / 놓친 사기 / 오경보 | 건당 시간 (중간 · 평균 · 상위 10% · 최대 · 합계) |\n"
            "|---|---|---|---|---|---|---|")
    scam, normal = m["B"]["TP"] + m["B"]["FN"], m["B"]["FP"] + m["B"]["TN"]
    lines = [
        f"## T2 {o['cases']}건 (주 벤치마크, 실제 데이터): B (에이전트 + Claude 판정 보조) 실측과 A2·C 비교", "",
        f"T2는 실제 데이터입니다: 사기 {scam}건은 Law&Order 구인구직 신고 문자, 정상 {normal}건은 잡알리오 공공기관 채용공고. "
        "이 프로젝트의 주 성능 지표이고, 공개 데이터라 조회 결과와 사용자 답이 없어 조사·질문을 끄고 쟀습니다. "
        "최종 구성은 A2입니다 (2026-12-07 팀 결정).", "",
        f"기준값: Claude 확률 {o['claude_threshold']} 이상 (정수 점수라 {score_floor(o['claude_threshold'])} 이상). '주의' 이상을 사기로 셈.", "",
        f"### 실측 (이번에 처음부터 끝까지 돌림) 과 {bn} 기록", "", head,
        row("**B: 에이전트 + Claude 판정 보조 (실측)**", m["B"], tcell(m["time"])),
        row(f"A2: 에이전트 + 로컬 모델 ({bn}의 규칙만 기록 + KcELECTRA)", s["A2_kcelectra"],
            tcell(ref["A2_time"])),
        row(f"C: Claude만 ({bn})", ref["C"], tcell(ref["C_time"])),
        row("참고: A2, 같은 실행의 기록 + KcELECTRA (B와 같은 분석, 신호만 다름)", m["A2_same_run"], " - |"),
        row("참고: 같은 실행의 규칙만 (B에서 올리기 전)", m["B_rules_only_same_run"], " - |"),
        row(f"참고: 규칙만 ({bn})", s["rules_only"], tcell(ref["rules_only_time"])),
        row("참고: Claude 확률만", ref["claude_score_only"], " - |"),
        "",
        f"### 같은 기록 비교 ({bn}의 규칙만 기록에 신호만 바꿈: A2와 B의 차이가 신호에서만 옴)", "",
        "| 구성 | 정밀도 | 재현율 | F1 | 오경보율 | 찾은 사기 / 놓친 사기 / 오경보 |", "|---|---|---|---|---|---|",
        row(f"B: {bn} 기록 + Claude 확률", s["B_claude"]),
        row(f"A2: {bn} 기록 + KcELECTRA 확률", s["A2_kcelectra"]),
        "",
        "### 그 밖의 값", "",
        f"- 같은 실행의 기록에서 A2와 B의 판단이 갈린 글: {len(m['A2_same_run_differs_from_B'])}건"
        + (f" ({', '.join(m['A2_same_run_differs_from_B'][:10])})" if m["A2_same_run_differs_from_B"] else ""),
        f"- 실측 B가 '주의'로 올린 글: 사기 {m['raised']['scam']}건, 정상 {len(m['raised']['normal'])}건"
        + (f" ({', '.join(m['raised']['normal'])})" if m["raised"]["normal"] else ""),
        f"- 같은 기록 비교에서 올린 글: B 사기 {s['B_claude_raised']['scam']}건·정상 {len(s['B_claude_raised']['normal'])}건, "
        f"A2 사기 {s['A2_raised']['scam']}건·정상 {len(s['A2_raised']['normal'])}건",
        f"- '높음'만 사기로 세면 실측 B: 재현율 {pct(m['high_only']['recall'])}, 오경보율 {pct(m['high_only']['fpr'])}",
        f"- 건당 Claude 호출 {m['claude_calls_per_case']}번 (분석 1 + 판정 보조 1, 다시 시도 포함)",
        f"- 호출마다 걸린 시간 (중간 · 상위 10%): 분석 {m['call_s']['analyze']['median']}초 · {m['call_s']['analyze']['p90']}초, "
        f"판정 보조 {m['call_s']['score']['median']}초 · {m['call_s']['score']['p90']}초. 둘은 동시에 돌고, "
        f"판정 보조가 분석보다 늦은 글 {m['score_slower_than_analysis']}건"
        if m["call_s"]["analyze"] and m["call_s"]["score"] else "- 호출 시간 없음",
        f"- 사기 글 / 정상 글의 건당 시간 중간값: {m['time_scam']['median'] if m['time_scam'] else '-'}초 / "
        f"{m['time_normal']['median'] if m['time_normal'] else '-'}초. 40초를 넘은 글 {m['over_40s']}건",
        f"- 판정 보조 실패 {len(m['score_failed'])}건, 분석 실패('확인 부족') {len(m['analysis_failed'])}건",
        f"- A2의 시간은 {bn}의 규칙만 기록의 시간에 로컬 추론 {ref['A2_local_s']:.3f}초(중간값)를 더한 값입니다 (따로 돌리지 않음).",
        f"- 실측 B는 분석을 새로 하므로 답이 {bn}의 기록과 조금 다를 수 있습니다. 신호만의 차이는 '같은 기록 비교'와 '같은 실행의 A2'로 봅니다.",
    ]
    if o["texts_changed_since_base"]:
        lines.append(f"- 주의: {bn} 기록 뒤 글이 바뀐 사례 {len(o['texts_changed_since_base'])}건 "
                     f"({', '.join(o['texts_changed_since_base'][:5])})")
    return "\n".join(lines) + "\n"


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--out", type=Path)
    q = sub.add_parser("report")
    q.add_argument("folder", type=Path)
    q.add_argument("--base", type=Path, default=OUT_DIR / "t2")  # README의 T2 폴더
    return p


def main() -> None:
    args = parser().parse_args()
    if args.cmd == "run":
        print(run(args.limit, args.out))
    else:
        report(args.folder, args.base)
        print((args.folder / "report.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
