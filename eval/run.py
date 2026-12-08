"""A/B/C 시험 돌리기 (기획서 6.2, 구현 상세 명세 9.2~9.3).

회차마다, 사례마다 같은 프로세스에서: B → B-정해진 순서 (B의 첫 choose에서 이어 감)
→ A (B의 마지막 choose에서 이어 감) → C. 기록은 eval/out/{날짜}/records.jsonl에 바로 덧붙입니다.
폴더는 묶음마다 따로 (T1 {날짜}, 조정용 {날짜}-tune, T2 {날짜}-t2, T3 {날짜}-t3-…, 가짜 모델이면 끝에 -fake)이고,
폴더마다 run.json에 설정(묶음, 가짜 모델인지, 기준값)을 적어 다른 설정의 기록이 섞이면 멈춥니다 (명세 9.3).

python -m eval.run --runs 3                      # T1 (data/eval/scenarios.jsonl의 t1)
python -m eval.run --set tune --runs 1           # 조정용 20건, B만 (위험도 규칙 맞추기. 보고에 쓰지 않음. KcELECTRA 없이 돎)
python -m eval.run --runs 3 --no-a               # KcELECTRA가 12/6 12:00까지 없을 때: A를 빼고 B, B-정해진 순서, C (기획서 7.2)
python -m eval.run --set t2 --no-a               # 같은 때 T2: B·C만 ('로컬 모델만' 행 없음)
python -m eval.run --timing 5 --base eval/out/2026-12-07-noa --no-a   # 같은 때 시간: B·B-정해진 순서만
python -m eval.run --runs 3 --half               # 30건 대안 (T1 30, 개수를 절반으로 확인, 기획서 7.3)
python -m eval.run --runs 1 --limit 5 --fake     # 가짜 모델로 흐름만 확인 (eval/out/{날짜}-limit5-fake)
python -m eval.run --runs 1 --limit 5            # 실제 API로 건당 시간 어림 (eval/out/{날짜}-limit5, T1 폴더와 따로)
python -m eval.run --set t2                      # T2: B(조사·질문 끔)와 C를 1번 (기획서 6.2)
python -m eval.run --set t3                      # T3: SCAMBENCH Employment (--source emscad), 한국 보수 계산도 끔
python -m eval.run --set team                    # 팀이 Claude 없이 쓴 글 (data/eval/team.jsonl, eval/team.py): T2와 같은 방법
python -m eval.run --set hard                    # 새 시험 글 60건 (data/eval/hard_eval.jsonl): T2와 같은 방법, A2를 잴 곳 (eval/a2.py)
python -m eval.run --timing 5 --base eval/out/2026-12-07   # 실제 API로 A·B·B-정해진 순서 시간, 구성마다 40초 넘은 건수 (명세 9.7)

고정 결과가 없는 도구가 열리면 그 사례는 errors.jsonl에 적고 다음 사례로 갑니다 (조용히 넘어가지 않음).
Claude API 오류(과부하, 한도, 연결)가 난 사례는 '확인 부족' 결과로 적지 않고 기다렸다 그 사례를 다시 돌리며,
그래도 나면 errors.jsonl에 적고 다음 사례로 갑니다. 다시 돌리면 그 사례만 다시 합니다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from datetime import date
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agent import baseline
from agent.graph import LIVE_CONFIG, build, run_config
from agent.models import FakeClaude, FakeKcElectra, fake_names, load_claude, load_kcelectra, load_tfidf
from agent.privacy import mask
from agent.score import evidence_ok
from agent.tools import FixedResultMissing, Tools, now_kst
from eval.metrics import META, read_meta

OUT_DIR = Path(__file__).resolve().parent / "out"
ALL_SYSTEMS = ("B", "B-fixed", "A", "C")
SET_SYSTEMS = {"t1": ALL_SYSTEMS, "tune": ("B",)}  # 조정용은 B만 (기획서 6.2)
NO_A_SYSTEMS = ("B", "B-fixed", "C")  # --no-a: KcELECTRA가 준비되지 않았을 때 (기획서 7.2의 12/6 12:00 마감선)


def out_name(day: str, set_: str, fake: bool = False, source: str = "scambench", rewrite: bool = False,
             no_a: bool = False, limit: int = 0) -> str:
    """묶음마다 다른 폴더 (조정용·가짜·A 없는 결과·앞 n건만 돌린 결과가 T1 비교표에 섞이지 않게).

    --limit은 -limit{n} 폴더: 기획서 C.3의 '--runs 1 --limit 5'(건당 시간 어림)가 실제 T1 폴더에 적히면, T1이 그 사례의
    1회차를 이미 한 것으로 보고 건너뜀 (2026-12-06 검토)."""
    name = {"t1": day, "tune": f"{day}-tune", "t2": f"{day}-t2", "team": f"{day}-team", "hard": f"{day}-hard"}.get(set_) or (
        f"{day}-t3-{source}" + ("-rewrite" if rewrite else ""))
    return name + ("-noa" if no_a else "") + (f"-limit{limit}" if limit else "") + ("-fake" if fake else "")


def with_limit(meta: dict, limit: int) -> dict:
    """--limit이면 run.json에도 적음 (--out으로 같은 폴더를 골라도 전체 실행과 섞이면 write_meta가 멈추게)."""
    return {**meta, "limit": limit} if limit else meta


def write_meta(out_dir: Path, meta: dict) -> None:
    """폴더마다 한 설정. 이미 다른 설정(묶음, 가짜 모델, 기준값)으로 돌린 기록이 있으면 이어 쓰지 않고 멈춤.
    이어 돌리기는 C까지 적은 사례를 건너뛰고 prob.json의 확률을 다시 쓰므로, 섞이면 조용히 틀어지기 때문."""
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {**meta, **llm_meta(meta), **({"wait": WAIT} if WAIT else {})}
    old = read_meta(out_dir)
    if old and old != meta:
        raise SystemExit(f"{out_dir}에는 다른 설정으로 돌린 기록이 있습니다: {old} (지금 {meta}). --out으로 다른 폴더를 쓰세요")
    (out_dir / META).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def llm_meta(meta: dict) -> dict:
    """Claude가 아닌 언어 모델(LLM_PROVIDER=gpt·gemma, 2026-12-07)로 돌리면 run.json에 모델을 적음: 같은 폴더에 Claude 기록과
    섞이면 멈추게. Claude는 적지 않음 (전에 돌린 폴더의 run.json과 같게). 가짜 모델이면 적지 않음."""
    from agent.models import gemma_temperature, llm_model, llm_provider

    provider = llm_provider()
    if meta.get("fake") or provider == "claude":
        return {}
    temperature = gemma_temperature() if provider == "gemma" else None  # 정했을 때만 (2026-12-08)
    return {"llm": f"{provider}:{llm_model(provider)}", **({"temperature": temperature} if temperature is not None else {})}


def check_fake(fake: bool, needed: set[str]) -> None:
    """.env의 FAKE_MODELS가 실제 시험에 쓰이면 멈춤 (학습 뒤 빼는 것을 잊으면 가짜 확률로 결과가 나옴)."""
    names = needed & fake_names()
    if not fake and names:
        raise SystemExit(f".env의 FAKE_MODELS에 {sorted(names)}가 있습니다. 실제 시험에는 이 값을 빼고, "
                         "흐름만 볼 때는 --fake로 돌립니다 (결과는 -fake 폴더)")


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


# --wait: 언어 모델 호출 한 번의 대기 (기본은 EVAL_CONFIG와 C의 30초). 로컬 Gemma 4처럼 느린 모델에서 시간 초과가
# 정확도로 섞이지 않게 (2026-12-08). 주면 run.json에 적어 다른 대기의 기록과 섞이지 않게 함
WAIT: float | None = None


def wait_conf() -> dict:
    return {"claude_timeout": WAIT, "analyze_timeout": WAIT} if WAIT else {}


def c_record(case: dict, run: int, claude) -> dict:
    t0 = time.monotonic()
    out = baseline.run(case, claude=claude, timeout=WAIT or 30)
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
             systems=ALL_SYSTEMS) -> list[dict]:
    graph = build(claude=claude, kcelectra=None, tools=Tools(mode="fixed", claude=claude),
                  checkpointer=InMemorySaver())
    cfg = run_config(f"{case['id']}-{run}", live=False, fixed_results=case["fixed_results"], threshold=threshold,
                     **wait_conf())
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
            fork = fork_at(graph, first, cfg, {"choose_mode": "fixed"})
            bf = _continue(graph, fork, cfg, case)
            out.append(record(bf, "B-fixed", case["id"], run, prob, threshold, time.monotonic() - t0))

    if "A" in systems:
        b_finished = bool(b.get("done")) and b["done"][-1]["action"] == "finish"
        if prob is not None and threshold is not None and prob >= threshold and b_finished and last is not None:
            t0 = time.monotonic()
            fork = fork_at(graph, last, cfg, {"mode": "A", "prob": prob})
            a = _continue(graph, fork, cfg, case)
            out.append(record(a, "A", case["id"], run, prob, threshold, time.monotonic() - t0))
        else:
            out.append({**b_rec, "system": "A", "same_as_b": True})

    if "C" in systems:
        out.append(c_record(case, run, claude))
    return out


def fork_at(graph, point, cfg: dict, values: dict) -> dict:
    """체크포인트 point에서 갈라짐 (B-정해진 순서는 첫 choose, A는 마지막 choose).

    update_state(as_node="score")는 그 자리에서 after_score를 다시 돌리므로 실행 설정을 같이 넘김. 넘기지 않으면
    time_limit이 기본 40초가 되어, B가 시작한 지 40초가 지난 사례는 갈라지자마자 respond로 가서 조사 없이 B와 같게 끝났음
    (기록은 갈라진 것처럼 남음. 2026-12-06 검토)."""
    return graph.update_state({"configurable": {**cfg["configurable"], **point.config["configurable"]}}, values,
                              as_node="score")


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


def probs(cases: list[dict], model, path: Path) -> dict[str, float]:
    """KcELECTRA(prob.json) 또는 TF-IDF(prob_tfidf.json)의 확률. 이미 잰 글은 다시 재지 않음.
    잰 글과 모델의 지문은 옆 파일(prob_text.json 등)에 두어, 시나리오 글을 고치거나 모델을 바꾸면 그 글을 다시 잼
    (2026-12-07 검토: 전에는 글의 지문만 봐서, 모델을 바꾼 뒤에도 옛 모델의 확률에 새 기준값을 붙였음)."""
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    marks_path = path.with_name(f"{path.stem}_text.json")
    marks = json.loads(marks_path.read_text(encoding="utf-8")) if marks_path.exists() else {}
    for case in cases:  # model_text: T2 잡알리오는 학습 글처럼 기관 이름을 지운 글 (B·C는 이름이 든 글)
        text = mask(case.get("model_text", case["text"]), case["inputs"])["masked_text"]
        mark = hashlib.sha256(f"{text}\n{getattr(model, 'fingerprint', '')}".encode()).hexdigest()[:16]
        if case["id"] not in saved or marks.get(case["id"]) != mark:
            saved[case["id"]], marks[case["id"]] = float(model.prob(text)), mark
    path.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
    marks_path.write_text(json.dumps(marks, indent=1), encoding="utf-8")
    return saved


def local_probs(cases: list[dict], out_dir: Path, kcelectra, tfidf=None) -> dict[str, float]:
    """두 로컬 모델의 확률과 기준값 (thresholds.json). '로컬 모델만' 행에 씀 (기획서 6.2)."""
    prob = probs(cases, kcelectra, out_dir / "prob.json")
    thresholds = {"kcelectra": kcelectra.threshold}
    if tfidf is not None:
        probs(cases, tfidf, out_dir / "prob_tfidf.json")
        thresholds["tfidf"] = tfidf.threshold
    (out_dir / "thresholds.json").write_text(json.dumps(thresholds, indent=1), encoding="utf-8")
    return prob


def done_keys(path: Path, last: str = "C") -> set[tuple[int, str]]:
    if not path.exists():
        return set()
    keys = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            if r["system"] == last:  # 마지막 구성(보통 C)까지 적었으면 그 사례는 끝남
                keys.add((r["run"], r["case"]))
    return keys


# Claude API 오류(529 과부하, 429 한도, 연결 끊김)는 시스템의 답이 아니라 그때의 서버 사정 (2026-12-06 검토).
# 기록에 '분석 실패 (API 오류 …)'의 '확인 부족'으로 남으면 지표가 흔들리므로 그 사례를 기다렸다 다시 돌림.
# 시간 초과(시험 30초)와 모양 오류는 시스템이 그렇게 도는 것이므로 그대로 적음
RETRY_WAITS = (30, 60)  # 초. 다시 돌리기 전 기다림 (두 번 다시, 그래도 나면 errors.jsonl)


class ApiTrouble(Exception):
    """다시 돌려도 Claude API 오류가 남은 사례."""


def api_trouble(rows: list[dict]) -> str:
    """기록 줄의 notes에서 API 오류 하나 ('B: 분석 실패 (API 오류 (OverloadedError))'). 없으면 빈 문자열."""
    return next((f"{r['system']}: {n}" for r in rows for n in r.get("notes", []) if "(API 오류" in n), "")


def with_retry(attempt, label: str) -> list[dict]:
    """attempt(n)이 돌려준 기록 줄에 API 오류가 있으면 RETRY_WAITS만큼 기다렸다 다시. 끝까지 나면 ApiTrouble."""
    for n, wait in enumerate((*RETRY_WAITS, None)):
        rows = attempt(n)
        trouble = api_trouble(rows)
        if not trouble:
            return rows
        if wait is None:
            raise ApiTrouble(f"{len(RETRY_WAITS)}번 다시 돌려도 {trouble}")
        print(f"{label}: {trouble} → {wait}초 뒤 이 사례를 다시 돌림")
        time.sleep(wait)


def log_error(out_dir: Path, run: int, case_id: str, error: Exception) -> None:
    with open(out_dir / "errors.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"run": run, "case": case_id, "error": f"{type(error).__name__}: {error}"},
                           ensure_ascii=False) + "\n")
    print(f"회차 {run} {case_id}: 실패 ({error}) → errors.jsonl")


CASE_FIELDS = ("inputs", "situations", "answers", "fixed_results", "result_source")


def text_mark(case: dict) -> str:
    """사례의 지문: 가린 글과 함께 입력·상황·답·고정 결과·결과 출처 (2026-12-06 코드 검토: 글만 보면 고정 결과나
    근무 국가를 고친 뒤 이어 돌려도 멈추지 않아 회차마다 다른 사례의 기록이 섞였음)."""
    rest = {k: case.get(k) for k in CASE_FIELDS}
    body = mask(case["text"], case["inputs"])["masked_text"] + "\n" + json.dumps(rest, ensure_ascii=False, sort_keys=True,
                                                                                 default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def check_texts(cases: list[dict], out_dir: Path, records_path: Path) -> None:
    """기록이 있는 사례의 글이 바뀌었으면 멈춤 (옛 글의 기록과 새 글의 기록·확률이 한 폴더에 섞이지 않게).
    처음 돌릴 때 글의 지문을 case_text.json에 적음."""
    path = out_dir / "case_text.json"
    marks = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    done = {json.loads(line)["case"] for line in records_path.read_text(encoding="utf-8").splitlines()
            if line.strip()} if records_path.exists() else set()
    now = {c["id"]: text_mark(c) for c in cases}
    changed = sorted(i for i in done & now.keys() if i in marks and marks[i] != now[i])
    if changed:
        raise SystemExit(f"기록이 있는 사례의 글·입력·답·고정 결과가 바뀌었습니다: {changed[:5]}. --out으로 새 폴더에 돌리세요")
    path.write_text(json.dumps({**marks, **now}, indent=1), encoding="utf-8")


def run_all(cases: list[dict], runs: int, out_dir: Path, claude, kcelectra, tfidf=None,
            systems=ALL_SYSTEMS) -> Path:
    """kcelectra가 None이면 (조정용, --no-a) 확률을 재지 않음. A는 확률이 있어야 돌므로 systems에 A가 없어야 함."""
    if kcelectra is None and "A" in systems:
        raise ValueError("A에는 KcELECTRA가 필요합니다 (없으면 --no-a)")
    out_dir.mkdir(parents=True, exist_ok=True)
    records_path = out_dir / "records.jsonl"
    check_texts(cases, out_dir, records_path)
    prob = local_probs(cases, out_dir, kcelectra, tfidf) if kcelectra is not None else {}
    threshold = kcelectra.threshold if kcelectra is not None else None
    skip = done_keys(records_path, systems[-1])
    for run in range(1, runs + 1):
        for case in cases:
            if (run, case["id"]) in skip:
                continue
            try:
                rows = with_retry(lambda n: run_case(case, run, claude, prob.get(case["id"]), threshold, systems),
                                  f"회차 {run} {case['id']}")
            except (FixedResultMissing, ApiTrouble) as e:  # 시나리오를 고치거나 API가 돌아온 뒤 다시 돌리면 이 사례만
                log_error(out_dir, run, case["id"], e)
                continue
            with open(records_path, "a", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"회차 {run} {case['id']}: " + ", ".join(f"{r['system']} {r['level']}" for r in rows))
    return records_path


# ── 공개 벤치마크 T2·T3 (기획서 6.2, 명세 9.2) ────────────


def t2_gold(path: Path | None = None) -> dict[str, dict]:
    from train.split import SPLIT_DIR, read_csv

    rows = read_csv(path or SPLIT_DIR / "t2.csv")
    return {r["id"]: {"scam": r["label"] == "1", "type": None, "factors": []} for r in rows}


def t2_cases(path: Path | None = None) -> list[dict]:
    """data/split/t2.csv의 글 ID → 원래 글을 다시 읽어 정리 (가리기는 그래프와 C가 함).

    잡알리오 공고는 B·C에 기관 이름이 든 글(실제 공고처럼, 없으면 '회사 정보 숨김'이 붙음)을 주고,
    로컬 모델에는 학습 글과 같이 이름을 지운 글(model_text)을 줌."""
    from train.split import clean, load_jobalio, load_laworder

    ids = list(t2_gold(path))
    rows = {r["id"]: r for r in load_laworder() + load_jobalio()}
    missing = [i for i in ids if i not in rows]
    if missing:
        raise SystemExit(f"원래 글이 없는 T2 글 {len(missing)}건 (data/laworder, data/jobalio 확인): {missing[:3]}")
    out = []
    for i in ids:
        r = rows[i]
        case = {"id": i, "text": clean(r.get("named") or r["raw"]), "inputs": {},
                "situations": [{"name": "연락만 받음"}], "answers": {}, "fixed_results": {}}
        if r.get("named"):
            case["model_text"] = clean(r["raw"])
        out.append(case)
    return out


HARD_PATH = Path(__file__).resolve().parents[1] / "data" / "eval" / "hard_eval.jsonl"


def hard_cases(path: Path = HARD_PATH) -> tuple[list[dict], dict[str, dict]]:
    """새 시험 글 60건 (정상 40 / 사기 20, 추가 학습의 효과를 잰 글. Claude 초안, 팀 확인 전): T2와 같은 모양.
    A2의 규칙을 정할 때 보지 않은 글이라 A2를 여기서 잼 (기획서 6.2 'A2', 2026-12-07)."""
    if not path.exists():
        raise SystemExit(f"{path}가 없습니다")
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    cases = [{"id": r["id"], "text": r["text"].strip(), "inputs": {}, "situations": [{"name": "연락만 받음"}],
              "answers": {}, "fixed_results": {}} for r in rows]
    gold = {r["id"]: {"scam": int(r["label"]) == 1, "type": None, "factors": []} for r in rows}
    return cases, gold


def run_public(cases: list[dict], gold: dict[str, dict], out_dir: Path, claude, kcelectra=None, tfidf=None,
               pay_check: bool = True, summary: dict | None = None) -> Path:
    """B는 조사와 질문을 끄고(TOOL_MODE=off) 분석과 규칙만, C는 그대로. 1번만.

    T2는 로컬 모델 확률도 적고(A 대신 '로컬 모델만'), T3는 영어라 로컬 모델 없이 한국 보수 계산(pay_check)을 끔.
    정답은 gold.json에 적어 `python -m eval.metrics {폴더} --public`이 읽음.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    records_path = out_dir / "records.jsonl"
    (out_dir / "gold.json").write_text(json.dumps(gold, ensure_ascii=False, indent=1), encoding="utf-8")
    if summary:
        (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    check_texts(cases, out_dir, records_path)  # 잡알리오 글을 다시 만들었으면 옛 기록과 섞지 않음
    prob = local_probs(cases, out_dir, kcelectra, tfidf) if kcelectra is not None else {}
    threshold = kcelectra.threshold if kcelectra is not None else None
    skip = done_keys(records_path)
    graph = build(claude=claude, kcelectra=None, tools=Tools(mode="off", claude=claude), checkpointer=InMemorySaver())
    def attempt(case: dict, n: int) -> list[dict]:
        # 다시 돌릴 때는 새 스레드 (같은 스레드면 앞 시도의 notes·counts에 덧붙음)
        cfg = run_config(f"public-{case['id']}" + (f"-retry{n}" if n else ""), live=False, threshold=threshold,
                         pay_check=pay_check, **wait_conf())
        start = {"raw_text": case["text"], "inputs": case["inputs"], "situations": case["situations"],
                 "mode": "B", "choose_mode": "claude"}
        t0 = time.monotonic()
        b = finish_graph(graph, start, cfg, case["answers"])
        return [record(b, "B", case["id"], 1, prob.get(case["id"]), threshold, time.monotonic() - t0),
                c_record(case, 1, claude)]

    for case in cases:
        if (1, case["id"]) in skip:
            continue
        try:
            rows = with_retry(lambda n: attempt(case, n), case["id"])
        except (ValueError, ApiTrouble) as e:  # 글 확인에 걸림 (너무 짧거나 김), API 오류. 지표에서 빠지므로 적어 둠
            log_error(out_dir, 1, case["id"], e)
            continue
        with open(records_path, "a", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"{case['id']}: " + ", ".join(f"{r['system']} {r['level']}" for r in rows))
    return records_path


# ── 걸린 시간 (명세 9.7) ─────────────────────────────────


def timing_cases(cases: list[dict], base: Path, n: int) -> list[dict]:
    """1회차에서 A가 B와 갈라진 사례를 먼저, 나머지는 시나리오 순서대로 n건."""
    from eval.metrics import load_records

    recs = load_records(base / "records.jsonl")
    forked = {r["case"] for r in recs if r["run"] == 1 and r["system"] == "A" and not r.get("same_as_b")}
    return ([c for c in cases if c["id"] in forked] + [c for c in cases if c["id"] not in forked])[:n]


TIMING_SYSTEMS = ("A", "B", "B-fixed")


def over_limit(rows: list[dict], limit: float = LIVE_CONFIG["time_limit"]) -> dict[str, int]:
    """구성마다 40초를 넘은 건수 (A 먼저. 기획서 6.2: A의 건수를 결정과 함께 적음). 잰 구성만."""
    return {s: sum(r["elapsed_s"] > limit for r in rows if r["system"] == s) for s in TIMING_SYSTEMS
            if any(r["system"] == s for r in rows)}


def run_timing(cases: list[dict], out_dir: Path, claude, kcelectra, force: bool = False) -> Path:
    """실제 API (TOOL_MODE=live, 40초, Claude 대기 8초)로 A, B, B-정해진 순서를 처음부터. 답 기다린 시간은 뺌.
    kcelectra가 None이면 (--no-a) B와 B-정해진 순서만. 있던 timing.json이 다른 모델(지문)로 잰 것이면 멈춤 (force면 덮어씀).
    2026-12-07 세 번째 검토: 모델을 바꾼 뒤 다시 재면 옛 결과를 말없이 덮어쓰고, timing.jsonl에는 두 모델의 줄이 섞였음."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "timing.jsonl"
    mark = getattr(kcelectra, "fingerprint", None) if kcelectra is not None else None
    old = out_dir / "timing.json"
    if old.exists() and not force:
        before = json.loads(old.read_text(encoding="utf-8")).get("fingerprint", "모름")
        if before != mark:
            raise SystemExit(f"{old}는 다른 모델로 잰 시간입니다 (지문 {before} → 지금 {mark}). "
                             "덮어쓰려면 --force, 남기려면 --out으로 다른 폴더")
    tools = Tools(mode="live", claude=claude)
    rows = []
    plan = (("A", "A", "claude"), ("B", "B", "claude"), ("B-fixed", "B", "fixed"))
    if kcelectra is None:
        plan = plan[1:]
    for case in cases:
        for system, mode, choose in plan:
            graph = build(claude=claude, kcelectra=kcelectra if mode == "A" else None, tools=tools,
                          checkpointer=InMemorySaver())
            cfg = run_config(f"timing-{case['id']}-{system}", live=True,
                             threshold=kcelectra.threshold if kcelectra is not None else None)
            start = {"raw_text": case["text"], "inputs": case["inputs"], "situations": case["situations"],
                     "mode": mode, "choose_mode": choose}
            t0 = time.monotonic()
            values = finish_graph(graph, start, cfg, case["answers"])
            elapsed = time.monotonic() - t0 - values.get("waited", 0.0)
            row = {"case": case["id"], "system": system, "elapsed_s": round(elapsed, 2), "level": values.get("level"),
                   "fingerprint": mark, "at": now_kst(),
                   "actions": [d["action"] for d in values.get("done", []) if d["action"] != "analyze"],
                   "counts": values.get("counts", {}), "notes": values.get("notes", [])}
            rows.append(row)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"시간 {case['id']} {system}: {row['elapsed_s']}초")
    over = over_limit(rows)
    print("40초를 넘은 건수: " + ", ".join(f"{s} {n} / {len(cases)}" for s, n in over.items()))
    # eval.metrics가 metrics.json에 함께 적음 (기획서 6.2: A의 건수를 결정과 함께)
    (out_dir / "timing.json").write_text(json.dumps({"over_40s": over, "cases": len(cases),
                                                     "limit_s": LIVE_CONFIG["time_limit"], "fingerprint": mark,
                                                     "at": now_kst()}, indent=1), encoding="utf-8")
    return path


def main() -> None:
    from eval.scenarios import DEFAULT_PATH, load

    parser = argparse.ArgumentParser()
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--set", default="t1", choices=["t1", "tune", "t2", "t3", "team", "hard"])
    parser.add_argument("--source", default="scambench", choices=["scambench", "emscad"], help="--set t3의 데이터")
    parser.add_argument("--rewrite", action="store_true", help="--set t3: SCAMBENCH 사기 쪽에 단서를 지운 글")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--limit", type=int, default=0, help="앞에서 n건만 (흐름 확인용)")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--fake", action="store_true", help="가짜 Claude와 가짜 로컬 모델")
    parser.add_argument("--timing", type=int, default=0, help="실제 API로 시간을 잴 사례 수 (명세 9.7)")
    parser.add_argument("--base", type=Path, help="--timing: A가 B와 갈라진 사례를 고를 T1 결과 폴더")
    parser.add_argument("--force", action="store_true", help="--timing: 다른 모델로 잰 timing.json도 덮어씀")
    parser.add_argument("--no-a", action="store_true",
                        help="KcELECTRA 없이 (기획서 7.2의 12/6 12:00 마감선): T1은 B, B-정해진 순서, C, "
                             "T2는 B·C만, --timing은 B·B-정해진 순서만")
    parser.add_argument("--half", action="store_true", help="30건 대안: 개수를 절반으로 확인 (기획서 7.3)")
    parser.add_argument("--wait", type=float, help="언어 모델 호출 한 번의 대기 초 (기본 30. 느린 로컬 모델용, run.json에 적음)")
    args = parser.parse_args()
    global WAIT
    WAIT = args.wait

    if args.no_a and args.set not in ("t1", "t2", "team", "hard"):
        raise SystemExit("--no-a는 T1·T2·팀 글·새 시험 글과 --timing에만 씁니다")
    if args.timing and args.fake:  # 가짜 시간이 실제 T1 폴더의 timing.json에 적히지 않게
        raise SystemExit("--timing은 실제 API로 잽니다. --fake와 같이 쓰지 않습니다")
    local = args.set in ("t1", "t2", "team", "hard") and not args.no_a  # 로컬 모델이 필요한 묶음 (조정용은 B만이라 필요 없음)
    check_fake(args.fake, {"claude", "kcelectra"} if local else {"claude"})
    claude = FakeClaude() if args.fake else load_claude()
    day = date.today().isoformat()
    if args.set == "t3":  # 영어: 로컬 모델(한국어)은 빼고, 한국 보수 계산을 끔
        from eval import t3

        cases, gold, summary = t3.emscad() if args.source == "emscad" else t3.scambench(rewrite=args.rewrite)
        cases = cases[: args.limit or None]
        out = args.out or OUT_DIR / out_name(day, "t3", args.fake, args.source, args.rewrite, limit=args.limit)
        write_meta(out, with_limit({"set": "t3", "source": args.source, "rewrite": args.rewrite, "fake": args.fake},
                                   args.limit))
        print(run_public(cases, gold, out, claude, pay_check=False, summary=summary))
        return
    kcelectra = (FakeKcElectra() if args.fake else load_kcelectra()) if local else None
    tfidf = load_tfidf() if local and not args.fake else None
    thresholds = {"kcelectra": kcelectra.threshold, "tfidf": tfidf.threshold if tfidf is not None else None} \
        if kcelectra is not None else {}
    if args.set in ("team", "hard"):  # 팀이 Claude 없이 쓴 글 (eval/team.py), 새 시험 글: T2와 같은 방법
        if args.set == "team":
            from eval import team

            cases, gold = team.load_team()
        else:
            cases, gold = hard_cases()
        cases = cases[: args.limit or None]
        out = args.out or OUT_DIR / out_name(day, args.set, args.fake, no_a=args.no_a, limit=args.limit)
        write_meta(out, with_limit({"set": args.set, "fake": args.fake, "thresholds": thresholds}, args.limit))
        print(run_public(cases, gold, out, claude, kcelectra, tfidf))
        return
    if args.set == "t2":
        gold = t2_gold()
        if not any(not g["scam"] for g in gold.values()):  # 오경보율을 잴 수 없음 (기획서 6.2: 정상도 같은 수)
            raise SystemExit("T2에 정상 글이 없습니다 (잡알리오 공고를 받아 python -m train.split을 다시 돌린 뒤)")
        cases = t2_cases()[: args.limit or None]
        out = args.out or OUT_DIR / out_name(day, "t2", args.fake, no_a=args.no_a, limit=args.limit)
        write_meta(out, with_limit({"set": "t2", "fake": args.fake, "thresholds": thresholds}, args.limit))
        print(run_public(cases, gold, out, claude, kcelectra, tfidf))
        return
    # 개수 확인은 돌리는 묶음만 (조정용을 돌릴 때 T1이 덜 써져도 됨). --limit·--fake·--timing이면 하지 않음
    scenarios = load(args.path, strict=args.limit == 0 and not args.fake and not args.timing,
                     size="half" if args.half else "full", sets=(args.set,))
    cases = [s.case() for s in scenarios if s.set == args.set]
    if args.timing:
        if args.base is None:
            raise SystemExit("--timing에는 --base (T1 결과 폴더)가 필요합니다")
        base = read_meta(args.base)
        if not base or base.get("set") != "t1" or base.get("fake"):
            raise SystemExit(f"--base는 실제 모델로 돌린 T1 폴더여야 합니다 ({args.base}: {base or 'run.json 없음'})")
        if "A" not in base.get("systems", ["A"]) and not args.no_a:  # A 기록이 없어 갈라진 사례를 고를 수 없음
            raise SystemExit(f"--base는 A 없이 돌린 폴더입니다 ({args.base}). 시간도 --no-a로 잽니다")
        print(run_timing(timing_cases(cases, args.base, args.timing), args.out or args.base, claude, kcelectra,
                         force=args.force))
        return
    if args.limit:
        cases = cases[: args.limit]
    systems = NO_A_SYSTEMS if args.no_a else SET_SYSTEMS[args.set]
    out = args.out or OUT_DIR / out_name(day, args.set, args.fake, no_a=args.no_a, limit=args.limit)
    write_meta(out, with_limit({"set": args.set, "fake": args.fake, "thresholds": thresholds,
                                "systems": list(systems)}, args.limit))
    print(run_all(cases, args.runs, out, claude, kcelectra, tfidf, systems))


if __name__ == "__main__":
    main()
