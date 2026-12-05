"""A/B/C 시험 돌리기 (기획서 6.2, 구현 상세 명세 9.2~9.3).

회차마다, 사례마다 같은 프로세스에서: B → B-정해진 순서 (B의 첫 choose에서 이어 감)
→ A (B의 마지막 choose에서 이어 감) → C. 기록은 eval/out/{날짜}/records.jsonl에 바로 덧붙입니다.

python -m eval.run --runs 3                      # T1 (data/eval/scenarios.jsonl의 t1)
python -m eval.run --set tune --runs 1 --fake    # 가짜 모델로 흐름만 확인
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import date
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agent import baseline
from agent.graph import build, run_config
from agent.models import FakeClaude, FakeKcElectra, load_claude, load_kcelectra
from agent.privacy import mask
from agent.score import evidence_ok
from agent.tools import Tools

OUT_DIR = Path(__file__).resolve().parent / "out"


# ── 기록 한 줄 (명세 9.3) ────────────────────────────────


def record(values: dict, system: str, case_id: str, run: int, prob, threshold, elapsed: float,
           same_as_b: bool = False) -> dict:
    analysis = values.get("analysis") or {}
    masked = values.get("masked_text", "")
    return {
        "run": run, "system": system, "case": case_id, "prob": prob, "threshold": threshold,
        "level": values.get("level"), "score": values.get("score"), "level_reason": values.get("level_reason", []),
        "type": analysis.get("유형") if values.get("analysis") else None,
        "factors": [{k: f[k] for k in ("name", "grade", "sources", "tools", "evidence")}
                    for f in values.get("factors", {}).values()],
        "raw_factors": [{"name": f["이름"], "evidence": f["근거"], "passed": evidence_ok(f["근거"], masked)}
                        for f in analysis.get("위험요소", [])],
        "actions": [d for d in values.get("done", []) if d["action"] != "analyze"],
        "answers": values.get("answers", {}),
        "results": {k: v.get("result") for k, v in values.get("results", {}).items()},
        "counts": values.get("counts", {}),
        "guidance": [{"cell": g["cell"], "step": g["step"],
                      "contacts": [c["phone"] or c["url"] for c in g["contacts"]],
                      "basis_url": [s["url"] for s in g["sources"]]} for g in values.get("guidance", [])],
        "notes": values.get("notes", []), "same_as_b": same_as_b, "elapsed_s": round(elapsed, 2),
    }


def c_record(case: dict, run: int, claude) -> dict:
    t0 = time.monotonic()
    out = baseline.run(case, claude=claude, timeout=30)
    return {"run": run, "case": case["id"], **{k: out[k] for k in
            ("system", "level", "type", "raw_factors", "response", "parse_ok", "counts", "notes")},
            "elapsed_s": round(time.monotonic() - t0, 2)}


def finish_graph(graph, start, cfg, answers: dict):
    """끝까지 돌림. 질문에서 멈추면 시나리오의 답 (없으면 모르겠음)."""
    graph.invoke(start, cfg)
    while (snap := graph.get_state(cfg)).next:
        qid = snap.interrupts[0].value["qid"]
        graph.invoke(Command(resume=answers.get(qid, ["모르겠음"])), cfg)
    return graph.get_state(cfg).values


def choose_points(graph, cfg):
    """(first_choose, last_choose). next가 ("choose",)인 체크포인트가 없으면 (None, None)."""
    chooses = [s for s in graph.get_state_history(cfg) if s.next == ("choose",)]  # 새 것부터
    return (chooses[-1], chooses[0]) if chooses else (None, None)


# ── 사례 하나 (명세 9.2) ─────────────────────────────────


def run_case(case: dict, run: int, claude, prob: float | None, threshold: float | None,
             systems=("B", "B-fixed", "A", "C")) -> list[dict]:
    graph = build(claude=claude, kcelectra=None, tools=Tools(mode="fixed", claude=claude),
                  checkpointer=InMemorySaver())
    cfg = run_config(f"{case['id']}-{run}", live=False, fixed_results=case["fixed_results"], threshold=threshold)
    start = {"raw_text": case["text"], "inputs": case["inputs"], "situations": case["situations"],
             "mode": "B", "choose_mode": "claude"}
    out = []

    t0 = time.monotonic()
    b = finish_graph(graph, start, cfg, case["answers"])
    b_rec = record(b, "B", case["id"], run, prob, threshold, time.monotonic() - t0)
    first, last = choose_points(graph, cfg)  # 갈라지기 전에 저장
    out.append(b_rec)

    if "B-fixed" in systems:
        if first is None:
            out.append({**b_rec, "system": "B-fixed", "same_as_b": True})
        else:
            t0 = time.monotonic()
            fork = graph.update_state(first.config, {"choose_mode": "fixed"}, as_node="score")
            bf = _continue(graph, fork, cfg, case)
            out.append(record(bf, "B-fixed", case["id"], run, prob, threshold, time.monotonic() - t0))

    if "A" in systems:
        b_finished = bool(b.get("done")) and b["done"][-1]["action"] == "finish"
        if prob is not None and threshold is not None and prob >= threshold and b_finished and last is not None:
            t0 = time.monotonic()
            fork = graph.update_state(last.config, {"mode": "A", "prob": prob}, as_node="score")
            a = _continue(graph, fork, cfg, case)
            out.append(record(a, "A", case["id"], run, prob, threshold, time.monotonic() - t0))
        else:
            out.append({**b_rec, "system": "A", "same_as_b": True})

    if "C" in systems:
        out.append(c_record(case, run, claude))
    return out


def _continue(graph, fork: dict, cfg: dict, case: dict) -> dict:
    """갈라진 지점에서 이어 감. 이어 간 뒤는 thread 설정으로 읽음 (명세 9.2).

    update_state가 돌려준 설정에는 thread·checkpoint id만 있으므로 실행 설정(기준값, 고정 결과, 시간 제한)을 다시 넣음.
    """
    graph.invoke(None, {"configurable": {**cfg["configurable"], **fork["configurable"]}})
    while (snap := graph.get_state(cfg)).next:
        qid = snap.interrupts[0].value["qid"]
        graph.invoke(Command(resume=case["answers"].get(qid, ["모르겠음"])), cfg)
    return graph.get_state(cfg).values


# ── 확률 (글마다 한 번) ──────────────────────────────────


def probs(cases: list[dict], kcelectra, path: Path) -> dict[str, float]:
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for case in cases:
        if case["id"] not in saved:
            saved[case["id"]] = float(kcelectra.prob(mask(case["text"], case["inputs"])["masked_text"]))
    path.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
    return saved


def done_keys(path: Path) -> set[tuple[int, str]]:
    if not path.exists():
        return set()
    keys = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            if r["system"] == "C":  # C까지 적었으면 그 사례는 끝남
                keys.add((r["run"], r["case"]))
    return keys


def run_all(cases: list[dict], runs: int, out_dir: Path, claude, kcelectra) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    records_path = out_dir / "records.jsonl"
    prob = probs(cases, kcelectra, out_dir / "prob.json")
    threshold = kcelectra.threshold
    skip = done_keys(records_path)
    for run in range(1, runs + 1):
        for case in cases:
            if (run, case["id"]) in skip:
                continue
            rows = run_case(case, run, claude, prob[case["id"]], threshold)
            with open(records_path, "a", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"회차 {run} {case['id']}: " + ", ".join(f"{r['system']} {r['level']}" for r in rows))
    return records_path


def main() -> None:
    from eval.scenarios import DEFAULT_PATH, load

    parser = argparse.ArgumentParser()
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--set", default="t1", choices=["t1", "tune"])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--limit", type=int, default=0, help="앞에서 n건만 (흐름 확인용)")
    parser.add_argument("--out", type=Path, default=OUT_DIR / date.today().isoformat())
    parser.add_argument("--fake", action="store_true", help="가짜 Claude와 가짜 KcELECTRA")
    args = parser.parse_args()

    scenarios = load(args.path, strict=args.limit == 0 and not args.fake)
    cases = [s.case() for s in scenarios if s.set == args.set]
    if args.limit:
        cases = cases[: args.limit]
    claude = FakeClaude() if args.fake else load_claude()
    kcelectra = FakeKcElectra() if args.fake else load_kcelectra()
    print(run_all(cases, args.runs, args.out, claude, kcelectra))


if __name__ == "__main__":
    main()
