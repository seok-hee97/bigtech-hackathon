"""자동 지표 (기획서 6.2, 구현 상세 명세 9.4~9.6).

python -m eval.metrics eval/out/2026-12-07
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path

from agent import rules
from agent.score import decide, failed
from agent.state import TEXT_FACTORS, TOOLS

SYSTEMS = ("A", "B", "B-fixed", "C")
AGENTS = ("A", "B", "B-fixed")
DETECTED = ("주의", "높음")
HIDDEN = "회사 정보 숨김"
OTHER_FROM = {"답", "상황", "도구"}  # 글 밖에서 생긴 요소 (A·B만 따로 적음)
DEPENDS = {
    "피싱 주소": ["check_url"], "새로 만든 도메인": ["check_url"],
    "폐업·휴업 사업자": ["check_company"], "회사 실체 확인 안 됨": ["check_company", "search_web"],
    "공식과 다른 주소": ["search_web"], "사기 보도": ["search_web"],
    "여행경보 3단계 이상": ["check_overseas"],
}
META = "run.json"  # eval.run이 폴더마다 적는 설정 (묶음, 가짜 모델, 기준값). 명세 9.2
NOTES = {
    "rates": "분모가 0이면 None (예: 정상 글이 없으면 오경보율을 0으로 적지 않음)",
    "branches_reference": "참고 값. A·B는 대응 표의 칸, C는 낱말(CELL_WORDS)로 셈. 본 값은 사람 채점 (부록 C.2)",
    "c_failed": "C가 답하지 못한 사례는 위험도가 없어 사기 아님으로 셈. 회차마다 건수 (shape_error는 그중 모양 오류)",
    "random_block": "p = n / total. total은 기록된 사례 수 (errors.jsonl의 사례는 빠짐)",
    "analysis_failed": "Claude 분석이 실패해(시간 초과, 모양 오류 등) 위험 요소 없이 '확인 부족'이 된 사례. 회차마다 건수. "
                       "API 오류는 eval.run이 다시 돌리거나 errors.jsonl로 빼므로 여기에 없음",
    "stability": "모든 회차에 기록된 사례만 셈 (errors.jsonl로 한 회차에만 있는 사례는 뺌)",
    "factor_f1_other": "'높음'으로 멈춘 기록은 하지 않은 질문·조사에서만 나오는 정답 요소를 놓침으로 세지 않음 "
                       "(찾았으면 맞힘으로 셈). 상황 요소는 늘 셈. 답 요소는 물은 질문(묻지 않았으면 고른 유형의 질문)으로 "
                       "나올 수 있을 때만 셈",
}
T1_RUNS = 3  # 기획서 6.2: T1은 3회차 (평균·가장 나쁜 값·결정 규칙의 '3번 중 2번')


def det(level: str | None, high_only: bool = False) -> bool:
    return level == "높음" if high_only else level in DETECTED


def load_records(path: Path) -> list[dict]:
    return [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]


def by_run(records: list[dict]) -> dict[int, dict[str, dict[str, dict]]]:
    """{run: {system: {case: record}}}"""
    out: dict = defaultdict(lambda: defaultdict(dict))
    for r in records:
        out[r["run"]][r["system"]][r["case"]] = r
    return out


def case_sets_warning(runs) -> str | None:
    """회차마다 구성 사이의 사례 묶음이 다르면 알림 (2026-12-07 검토: 구성끼리 다른 글 위에서 비교될 수 있었음)."""
    for r in sorted(runs):
        sizes = {system: frozenset(recs) for system, recs in runs[r].items() if recs}
        if len(set(sizes.values())) > 1:
            return (f"{r}회차: 구성마다 사례 묶음이 다름 (" + ", ".join(f"{s} {len(v)}건" for s, v in sizes.items())
                    + "). 구성끼리 비교(결정 규칙 등)는 모두에 있는 사례로만 셈")
    return None


def changed_texts(out_dir: Path, set_: str, warnings: list[str] | None = None) -> list[str]:
    """기록할 때의 글·입력·답·고정 결과 지문(case_text.json)과 지금 파일이 다른 사례 (2026-12-07 검토: 팀 확인 뒤
    글을 고치고 지표만 다시 돌리면 옛 기록에 새 정답이 붙었음)."""
    path = out_dir / "case_text.json"
    if not path.exists():
        return []
    from eval.a2 import cases_for
    from eval.run import text_mark

    marks = json.loads(path.read_text(encoding="utf-8"))
    if set_ not in ("t1", "t2", "hard", "team"):  # T3 등 A2가 다루지 않는 묶음: 글 지문을 견주지 않음
        return []
    try:
        cases = cases_for(set_)
    except SystemExit as e:  # 글 파일을 읽지 못함 (2026-12-07 세 번째 검토: 전에는 말없이 '바뀐 글 없음'으로 봤음)
        message = f"기록 뒤 바뀐 글을 확인하지 못함 ({e})"
        if warnings is None:
            raise
        warnings.append(message)
        return []
    return sorted(c["id"] for c in cases if c["id"] in marks and marks[c["id"]] != text_mark(c))


def per_system(runs, system: str) -> list[dict[str, dict]]:
    """회차 순서로 그 구성의 {case: record}."""
    return [runs[r][system] for r in sorted(runs) if system in runs[r]]


# ── 탐지 ─────────────────────────────────────────────────


def confusion(levels: dict[str, str | None], gold: dict[str, dict], high_only=False) -> dict:
    c = {"TP": 0, "FP": 0, "FN": 0, "TN": 0}
    for case, g in gold.items():
        if case not in levels:
            continue
        hit = det(levels[case], high_only)
        c[("TP" if hit else "FN") if g["scam"] else ("FP" if hit else "TN")] += 1
    return c


def rates(tp: float, fp: float, fn: float, tn: float) -> dict:
    """분모가 0이면 None. F1 = 2TP / (2TP + FP + FN) (정밀도·재현율의 조화 평균과 같고, TP가 0이면 0)."""
    div = lambda a, b: a / b if b else None
    return {"precision": div(tp, tp + fp), "recall": div(tp, tp + fn), "f1": div(2 * tp, 2 * tp + fp + fn),
            "fpr": div(fp, fp + tn)}


def detection(levels, gold, high_only=False) -> dict:
    c = confusion(levels, gold, high_only)
    return {**c, **rates(c["TP"], c["FP"], c["FN"], c["TN"])}


# ── 위험 요소 F1 (micro) ─────────────────────────────────


def predicted_factors(rec: dict) -> set[str]:
    if rec["system"] == "C":
        return {f["name"] for f in rec.get("raw_factors", []) if f["passed"] or f["name"] == HIDDEN} & set(TEXT_FACTORS)
    return {f["name"] for f in rec.get("factors", [])
            if f["name"] in TEXT_FACTORS and ({"글", "코드"} & set(f["sources"]))}


@cache
def _question_factors() -> dict[str, set[str]]:
    """질문마다 답으로 생길 수 있는 요소, 유형마다 그 유형의 질문 (questions.csv)."""
    return {q["qid"]: {b["factor"] for b in q["buttons"] if b["factor"]} for q in rules.questions().values()}


def _type_question(kind: str | None) -> str | None:
    return next((q["qid"] for q in rules.questions().values() if q["type"] == kind), None)


def reachable(f: dict, rec: dict) -> bool:
    """정답 요소가 이 기록이 간 단계에서 나올 수 있는지 (명세 9.4).
    - 상황 요소는 늘 셈.
    - 조사 요소: '높음'이면 그래프가 멈추므로(명세 3.3) 하지 않은 조사의 결과에서만 나오는 요소는 놓침이 아님.
      '높음'이 아니면 멈춘 이유가 위험도가 아니므로 늘 셈.
    - 답 요소: 그래프는 고른 유형의 질문 하나만 묻으므로, 물은 질문(묻지 않았으면 고른 유형의 질문)으로 그 요소가
      나올 수 있을 때만 셈 (2026-12-06 코드 검토: 예전에는 아무 질문이나 물었으면 모든 답 요소를 셈).
      '높음'으로 멈춰 묻지 않았으면 빼고 셈."""
    src = OTHER_FROM & set(f["from"])
    high = rec.get("level") == "높음"
    done = {a["action"] if isinstance(a, dict) else a for a in rec.get("actions", [])}  # 시간 기록은 이름만
    if "상황" in src:
        return True
    if "도구" in src and (not high or set(DEPENDS.get(f["name"], TOOLS)) <= done):
        return True
    if "답" in src:
        asked = set(rec.get("answers") or {})
        if not asked and (not high or "ask_user" in done):  # 묻지 않았거나 건너뜀: 고른 유형의 질문
            asked = {_type_question(rec.get("type"))}
        return any(f["name"] in _question_factors().get(q, set()) for q in asked)
    return False


def factor_f1(recs: dict[str, dict], gold: dict[str, dict], text: bool = True) -> dict:
    """text면 글에서 찾는 14개 (세 구성 같은 기준), 아니면 답·상황·조사에서 생긴 요소 (A·B만, 21개 중).
    답·상황·조사 쪽 정답은 시나리오에 나올 수 있는 요소를 모두 적고, 기록이 가지 않은 단계의 요소는 빼고 셈 (reachable)."""
    tp = fp = fn = 0
    for case, rec in recs.items():
        if text:
            want = {f["name"] for f in gold[case]["factors"] if "글" in f["from"] and f["name"] in TEXT_FACTORS}
            got = predicted_factors(rec)
        else:
            got = {f["name"] for f in rec.get("factors", []) if OTHER_FROM & set(f["sources"])}
            want = {f["name"] for f in gold[case]["factors"]
                    if OTHER_FROM & set(f["from"]) and (f["name"] in got or reachable(f, rec))}
        tp, fp, fn = tp + len(got & want), fp + len(got - want), fn + len(want - got)
    r = rates(tp, fp, fn, 0)
    return {"TP": tp, "FP": fp, "FN": fn, "precision": r["precision"], "recall": r["recall"], "f1": r["f1"]}


def factor_row(per: list[dict], gold, text: bool = True) -> dict:
    fs = [factor_f1(recs, gold, text) for recs in per]
    return {**{k: spread([f[k] for f in fs]) for k in ("precision", "recall", "f1")}, "runs": fs}


def evidence_rate(recs: dict[str, dict]) -> float | None:
    """근거 원문 일치 (거르기 전). '회사 정보 숨김'은 근거 문장이 없어 세지 않음 (C만 냄)."""
    raw = [f["passed"] for r in recs.values() for f in r.get("raw_factors", []) if f["name"] != HIDDEN]
    return sum(raw) / len(raw) if raw else None


def type_accuracy(recs, gold) -> float | None:
    """사기 글만. 정답 유형이 없는 공개 벤치마크(T2·T3)는 None."""
    scam = [c for c in recs if gold[c]["scam"] and gold[c].get("type")]
    return sum(recs[c]["type"] == gold[c]["type"] for c in scam) / len(scam) if scam else None


# ── 대응: 상황의 자동 참고 값 (기획서 6.2) ───────────────

# C의 답(할일·연락처·근거)에서 칸을 찾는 낱말. rules/guide.csv의 할 일 문장에서 그 칸을 가르는 말
CELL_WORDS = {
    "추가 확인 사항": r"공식\s*(홈페이지|채용)|근로\s*계약서",
    "추가 확인 사항: 회사 정보 없음": r"(회사\s*(이름|명)|사업자\s*(등록)?\s*번호).{0,40}(물어|요구|요청|알려\s*달)",
    "거래 중단 및 검증: 공통": r"1350|1394|거짓\s*구인",
    "거래 중단 및 검증: 부업·팀미션": r"미션|추가\s*(입금|송금)",
    "거래 중단 및 검증: 선입금": r"교육비|장비비|보증금|직업안정법",
    "거래 중단 및 검증: 채용 사칭·정보 탈취": r"앱.{0,5}설치|인증\s*번호",
    "거래 중단 및 검증: 명의 대여": r"명의\s*대여|(통장|카드|유심).{0,10}(넘기지|빌려주지|만들지|양도하지|팔지)",
    "거래 중단 및 검증: 현금 수거·전달": r"공동\s*정범|방조|일을 시작하지|(수거|전달).{0,10}(하지 말|맡지)",
    "거래 중단 및 검증: 해외 고수익 취업": r"출국|취업\s*비자|현지\s*회사",
    "긴급: 개인정보를 보냄": r"개인정보\s*노출자|사고\s*예방\s*시스템|엠세이퍼|명의\s*도용|분실\s*신고|재발급",
    "긴급: 돈을 보냄 (일·수익)": r"거래\s*정지|가압류|민사|사건\s*접수",
    "긴급: 돈을 보냄 (대출·수사기관·가족 사칭 등)": r"지급\s*정지|피해\s*구제",
    "긴급: 통장·카드·유심을 넘김": r"이용\s*정지|해지|회선",
    "긴급: 수거·전달 일을 함": r"감경|면제|범죄\s*규명|자수|바로 멈추|그대로 두",
    "긴급: 해외에 있음": r"영사\s*콜센터|0404|대사관",
}


def cells_found(rec: dict) -> set[str]:
    """A·B는 대응 표의 칸, C는 답 글에 칸의 낱말이 있으면 그 칸."""
    if rec["system"] != "C":
        return {g["cell"] for g in rec.get("guidance", [])}
    text = " ".join(answer_lines(rec))
    return {cell for cell, words in CELL_WORDS.items() if re.search(words, text)}


def branches_rate(recs: dict[str, dict], gold) -> float | None:
    """정답 branches의 칸이 모두 나온 사례의 비율 (참고 값. 본 값은 사람 채점)."""
    cases = [c for c in recs if gold[c].get("branches")]
    return sum(set(gold[c]["branches"]) <= cells_found(recs[c]) for c in cases) / len(cases) if cases else None


# ── 무작위 막기와 결정 규칙 (명세 9.5) ───────────────────


def random_block(levels_b, levels_bf, gold, prob, threshold, only: set[str] | None = None,
                 nt: tuple[int, int] | None = None, high_only: bool = False) -> dict:
    """무작위 막기 기대값 (명세 9.5). p = n / total, total은 기록된 사례 수.
    only는 사례 묶음('연락만 받음' 40건), nt는 전체에서 구한 (n, total)을 그대로 씀."""
    every = [c for c in gold if c in levels_b and c in levels_bf]  # 두 구성 모두에 있는 사례 (2026-12-07 세 번째 검토)
    n, total = nt or (sum((prob.get(c) or 0) >= threshold for c in every), len(every))
    p = n / total if total else 0.0
    cases = [c for c in every if only is None or c in only]
    levels_b = {c: levels_b[c] for c in cases}
    gain = lambda scam: sum(det(levels_bf[c], high_only) and not det(levels_b[c], high_only)
                            for c in cases if gold[c]["scam"] == scam)
    b = confusion(levels_b, {c: gold[c] for c in cases}, high_only)
    e_tp, e_fp = b["TP"] + p * gain(True), b["FP"] + p * gain(False)
    e_fn, e_tn = b["TP"] + b["FN"] - e_tp, b["FP"] + b["TN"] - e_fp
    return {"p": p, "n": n, "total": total, "gain_scam": gain(True), "gain_fp": gain(False),
            "FP_B": b["FP"], "E_TP": e_tp, "E_FP": e_fp, **rates(e_tp, e_fp, e_fn, e_tn)}


def decision(runs: dict[int, dict], gold, prob, threshold) -> dict:
    """회차마다 ①과 ②, 2번 이상이면 A (기획서 6.2). ②는 p = n / total을 곱해 정수로 비교."""
    per_run = {}
    for run, systems in runs.items():
        # 모든 구성에 있는 사례로만 (2026-12-07 세 번째 검토: 구성마다 사례가 다르면 KeyError로 멈췄음. 다르면 case_sets_warning이 알림)
        common = set.intersection(*(set(systems.get(s, {})) for s in AGENTS))
        systems = {s: {c: r for c, r in systems.get(s, {}).items() if c in common} for s in AGENTS}
        la, lb, lbf = ({c: r["level"] for c, r in systems[s].items()} for s in AGENTS)
        extra_scam = sum(det(la[c]) and not det(lb[c]) for c in la if gold[c]["scam"])
        extra_fp = sum(det(la[c]) and not det(lb[c]) for c in la if not gold[c]["scam"])
        extra = {k: sum(_count(systems["A"], k)) - sum(_count(systems["B"], k)) for k in ("lookups", "claude", "web_search")}
        fp_a, fp_b = confusion(la, gold)["FP"], confusion(lb, gold)["FP"]
        rb = random_block(lb, lbf, gold, prob, threshold)
        n, total = rb["n"], rb["total"] or 1
        one = extra_scam >= 1 and fp_a <= fp_b
        # extra_scam > p * gain_scam, 같으면 FP_A < E_FP = FP_B + p * gain_fp
        two = (extra_scam * total > n * rb["gain_scam"]
               or (extra_scam * total == n * rb["gain_scam"] and fp_a * total < fp_b * total + n * rb["gain_fp"]))
        per_run[run] = {"extra_scam": extra_scam, "extra_fp": extra_fp, "FP_A": fp_a, "FP_B": fp_b,
                        "n": rb["n"], "total": rb["total"], "p": rb["p"], "gain_scam": rb["gain_scam"],
                        "expected": rb["p"] * rb["gain_scam"], "E_FP": rb["E_FP"], "rule1": one, "rule2": two,
                        **{f"extra_{k}": v for k, v in extra.items()}}
    passed = sum(r["rule1"] and r["rule2"] for r in per_run.values())
    return {"runs": per_run, "passed": passed, "choice": "A" if passed >= 2 else "B"}


# ── 팀이 정한 결과를 뺀 다시 계산 (명세 9.6) ─────────────


def without_written(rec: dict, written: set[str]) -> dict:
    """출처가 도구인 요소 중 만든 도구가 written이면 도구 출처를 빼고, 출처가 없으면 지움."""
    factors = {}
    for f in rec.get("factors", []):
        f = dict(f)
        if "도구" in f["sources"] and set(f.get("tools", [])) & written:
            f["sources"] = [s for s in f["sources"] if s != "도구"]
        if f["sources"]:
            factors[f["name"]] = f
    results = {k: {"result": v} for k, v in (rec.get("results") or {}).items()}
    score, level, _ = decide(factors, failed({} if rec.get("type") else None, results))
    return {**rec, "factors": list(factors.values()), "score": score, "level": level}


def recompute(runs, sources: dict[str, dict[str, str]]) -> dict:
    """{run: {system: {case: 다시 계산한 기록}}}. sources는 사례마다 result_source."""
    out: dict = defaultdict(lambda: defaultdict(dict))
    for run, systems in runs.items():
        for system, recs in systems.items():
            for case, rec in recs.items():
                written = {t for t, v in sources.get(case, {}).items() if v == "written"}
                out[run][system][case] = rec if system == "C" else without_written(rec, written)
    return out


# ── 그 밖의 지표 ─────────────────────────────────────────


def question_effect(recs: dict[str, dict]) -> int:
    return sum(any(a["action"] == "ask_user" and a["level_before"] != a["level_after"] for a in r.get("actions", []))
               for r in recs.values())


def _count(recs: dict[str, dict], key: str) -> list[int]:
    return [(r.get("counts") or {}).get(key, 0) for r in recs.values()]


def agent_cost(recs: dict[str, dict]) -> dict:
    """건당 조회 수 (웹 검색 포함), 건당 웹 검색 수, 질문한 비율, 건당 Claude 호출 수, 정해진 순서로 대체한 수."""
    n = len(recs) or 1
    return {
        "lookups_per_case": sum(_count(recs, "lookups")) / n,
        "web_search_per_case": sum(_count(recs, "web_search")) / n,
        "asked_rate": sum(any(a["action"] == "ask_user" for a in r.get("actions", [])) for r in recs.values()) / n,
        "claude_per_case": sum(_count(recs, "claude")) / n,
        "fallback": sum(_count(recs, "fallback")),
    }


def local_only(prob: dict[str, float], threshold: float, gold: dict, only: set[str] | None = None) -> dict:
    """'로컬 모델만' 행: 확률이 기준값 이상이면 사기로 셈 (기획서 6.2). 1번."""
    levels = {c: ("주의" if (prob.get(c) or 0) >= threshold else "낮음") for c in gold
              if c in prob and (only is None or c in only)}
    return detection(levels, gold)


def same_cases(local: dict[str, tuple[dict, float]] | None, base: set[str], warnings: list[str]) -> dict:
    """'로컬 모델만' 행도 B 1회차에 기록된 사례로만 셈 (2026-12-06 코드 검토: prob.json에는 errors.jsonl로 빠진 사례도
    있어 이 행만 다른 사례 묶음이 됨). 뺀 것이 있으면 경고."""
    out = {}
    for name, (p, t) in (local or {}).items():
        kept = {c: v for c, v in p.items() if not base or c in base}
        if base and len(kept) < len(p):
            warnings.append(f"로컬 모델만({name}): B 1회차에 기록이 없는 사례 {len(p) - len(kept)}건은 뺌")
        out[name] = (kept, t)
    return out


def spread(values: list, worst=min) -> dict:
    """회차마다의 값 → 평균과 가장 나쁜 값 (비교표 1)."""
    vals = [v for v in values if v is not None]
    return {"mean": sum(vals) / len(vals) if vals else None, "worst": worst(vals) if vals else None, "runs": values}


def table_row(per: list[dict[str, dict]], gold, system: str, only: set[str] | None = None,
              high_only: bool = False) -> dict:
    """비교표 1의 한 줄 (60건, '연락만 받음' 40건, '높음'만, 다시 계산한 표, T2·T3가 같은 모양).

    정밀도·재현율·F1·오경보율, 유형 정확도, 건당 조회 수·질문한 비율·Claude 호출 수·웹 검색 수, '확인 부족' 건수.
    회차마다의 값과 평균, 가장 나쁜 값 (오경보율·비용·'확인 부족'은 가장 큰 값, 나머지는 가장 작은 값).
    C는 도구와 질문이 없어 조회 수·질문한 비율·웹 검색 수·대체 수가 None.
    """
    per = [{c: r for c, r in recs.items() if c in gold and (only is None or c in only)} for recs in per]
    dets = [detection({c: r["level"] for c, r in recs.items()}, gold, high_only) for recs in per]
    row = {k: spread([d[k] for d in dets], max if k == "fpr" else min) for k in ("precision", "recall", "f1", "fpr")}
    row["type_accuracy"] = spread([type_accuracy(recs, gold) for recs in per])
    costs = [agent_cost(recs) for recs in per]
    for k in ("lookups_per_case", "asked_rate", "claude_per_case", "web_search_per_case", "fallback"):
        row[k] = None if system == "C" and k != "claude_per_case" else spread([c[k] for c in costs], max)
    row["unsure"] = spread([sum(r["level"] == "확인 부족" for r in recs.values()) for recs in per], max)
    row["cases"] = [len(recs) for recs in per]
    row["runs"] = dets
    return row


def random_row(runs, gold, prob, threshold, only: set[str] | None = None, high_only: bool = False) -> dict:
    """비교표 1의 '무작위 막기' 행: 회차마다 기대값의 정밀도·재현율·F1·오경보율, 평균과 가장 나쁜 값.
    p는 회차마다 전체 기록에서 구한 n / total을 묶음에도 그대로 씀."""
    rows = []
    for r in sorted(runs):
        lb = {c: x["level"] for c, x in runs[r]["B"].items()}
        lbf = {c: x["level"] for c, x in runs[r]["B-fixed"].items()}
        base = random_block(lb, lbf, gold, prob, threshold)
        rows.append(random_block(lb, lbf, gold, prob, threshold, only, (base["n"], base["total"]), high_only))
    return {**{k: spread([x[k] for x in rows], max if k == "fpr" else min) for k in ("precision", "recall", "f1", "fpr")},
            "runs": rows}


def _fail_reason(rec: dict) -> str:
    """baseline.run의 note 'C 실패 (까닭)'에서 까닭."""
    found = [m.group(1) for n in rec.get("notes", []) if (m := re.fullmatch(r"C 실패 \((.*)\)", n))]
    return found[0] if found else "모름"


def c_failures(per: list[dict[str, dict]]) -> dict:
    """회차마다 C가 답하지 못한 수 (위험도 없음 → 사기 아님으로 셈)와 그중 모양 오류, 까닭별 수."""
    reasons = [Counter(_fail_reason(r) for r in recs.values() if not r.get("parse_ok", True)) for recs in per]
    return {"runs": [sum(c.values()) for c in reasons], "shape_error": [c.get("모양 오류", 0) for c in reasons],
            "reasons": [dict(c) for c in reasons]}


def analysis_failed(per: list[dict[str, dict]]) -> list[int]:
    """회차마다 분석 실패 사례 수 (nodes.analyze의 note '분석 실패 (까닭)')."""
    return [sum(any(n.startswith("분석 실패 (") for n in r.get("notes", [])) for r in recs.values()) for recs in per]


def stability(runs, system: str) -> float | None:
    """위험도가 회차마다 모두 같은 사례의 비율. 모든 회차에 있는 사례만 (한 회차에만 있으면 늘 같다고 세지 않게)."""
    per = [systems[system] for systems in runs.values() if systems.get(system)]
    common = set.intersection(*(set(recs) for recs in per)) if per else set()
    if not common:
        return None
    return sum(len({recs[c]["level"] for recs in per}) == 1 for c in common) / len(common)


# ── 대응: 정확성의 자동 뽑기 (기획서 6.2, 부록 C.2) ──────

PHONE = re.compile(
    r"\+\d{2,3}[-\s]?\d{1,2}[-\s]?\d{3,4}[-\s]?\d{4}|\d{2,4}-\d{3,4}-\d{4}|(?<![\d-])1\d{3}-\d{4}(?![\d-])"
    r"|(?<![\d,.\-])1\d{2,3}(?![\d\-]|[,.]\d|\s*(?:만|천|원|시간|분|%|명|건|일|개|년|월|세|살|조|항|호|층|km|kg|m\b))"
)  # '112, 1332'처럼 쉼표로 이은 번호는 뽑고, '120,000'처럼 숫자가 이어지는 쉼표·점은 뽑지 않음
# 주소: 하위 도메인까지 ('ecrm.police.go.kr'), 한글 조사가 붙어도 ('0404.go.kr로'), 경로는 '/'로 시작할 때만 (2026-12-06 코드 검토)
URL = re.compile(
    r"https?://[A-Za-z0-9.\-:]+(?:[/?#][^\s)\]]*)?"  # 호스트는 영문만 ('…or.kr에서'), 경로는 한글도 ('/법령/직업안정법')
    r"|(?<![A-Za-z0-9.\-@])(?:[a-z0-9-]+\.)+(?:go\.kr|or\.kr|co\.kr|ne\.kr|ac\.kr|com|net|org|kr)"
    r"(?![a-z0-9-]|\.[a-z0-9])(?:/[A-Za-z0-9\-._~:/?#@!$&'*+,;=%]*)?",
    re.I,
)
ARTICLE = re.compile(r"제\s?\d+\s?조(?:\s?의\s?\d+)?(?:\s?제\s?\d+\s?항)?")  # 법 이름 없이 쓴 조항의 숫자는 번호가 아님
# '직업안정법 제32조', '전자금융거래법 제6조 제3항', '통신사기피해환급법 제17조의2', '형법 제347조',
# '… 피해금 환급에 관한 특별법 제3조'
LAW = re.compile(
    r"(?:(?:[가-힣·]+\s){0,5}[가-힣·]+에\s관한\s)?[가-힣·]*(?:법|법률)(?:\s?시행령|\s?시행규칙)?"
    r"\s?제\s?\d+\s?조(?:\s?의\s?\d+)?(?:\s?제\s?\d+\s?항)?"
)


def answer_lines(rec: dict) -> list[str]:
    """답을 같은 목록 모양(할 일 / 연락처 / 근거)으로. 채점 파일과 자동 뽑기가 같은 글을 씀."""
    if rec["system"] == "C":
        return [f"{x.get('할일', '')} / {x.get('연락처', '')} / {x.get('근거', '')}" for x in rec.get("response", [])]
    return [f"{g['step']} / {', '.join(g['contacts'])} / {', '.join(g['basis_url'])}" for g in rec.get("guidance", [])]


def _host(url: str) -> str:
    """주소의 호스트. 스킴이 없거나 대문자여도 같게 ('www.gov.kr', 'ECRM.police.go.kr'가 표의 주소와 맞게, 2026-12-06)."""
    return re.sub(r"^(https?://)?(www\.)?", "", url.strip().lower()).split("/")[0]


def extract(text: str) -> dict[str, list[str]]:
    """답에서 전화번호·주소·법 조항을 뽑음. 번호는 주소를 지운 글에서 (주소 안의 숫자를 뽑지 않음)."""
    urls = [u.rstrip(".,;:'\"") for u in URL.findall(text)]  # 목록을 잇는 쉼표·문장 끝 마침표는 주소가 아님
    rest = URL.sub(" ", text)
    laws = [re.sub(r"\s+", " ", m) for m in LAW.findall(rest)]
    rest = ARTICLE.sub(" ", LAW.sub(" ", rest))  # '근로기준법 제109조'의 109를 번호로 뽑지 않게
    return {"phone": list(dict.fromkeys(PHONE.findall(rest))), "url": list(dict.fromkeys(urls)),
            "law": list(dict.fromkeys(laws))}


@cache
def _known() -> tuple[frozenset[str], frozenset[str]]:
    """(번호, 주소의 호스트): 연락처 표(contacts.csv)와 대응 표(guide.csv)의 근거 주소."""
    table = rules.contacts().values()
    hosts = {_host(c["url"]) for c in table if c["url"]}
    hosts |= {_host(s["url"]) for rows in rules.guide().values() for g in rows for s in g["sources"]}
    return frozenset(c["phone"] for c in table if c["phone"]), frozenset(hosts)


def known(kind: str, item: str) -> bool:
    """표에 있는 번호·주소인지. 조항은 늘 사람이 확인."""
    phones, hosts = _known()
    return item in phones if kind == "phone" else _host(item) in hosts if kind == "url" else False


def check_items(text: str) -> list[str]:
    """채점 파일의 한 칸: 뽑은 것마다 한 줄, 표에 없는 번호·주소에는 '(표에 없음)'."""
    return [item + ("" if kind == "law" or known(kind, item) else " (표에 없음)")
            for kind, items in extract(text).items() for item in items]


def to_check(texts: list[str]) -> dict[str, list[str]]:
    """사람이 공식 출처로 확인할 목록: 표에 없는 번호·주소와 모든 조항."""
    contacts, laws = set(), set()
    for text in texts:
        for kind, items in extract(text).items():
            if kind == "law":
                laws.update(items)
            else:
                contacts.update(i for i in items if not known(kind, i))
    return {"contacts": sorted(contacts), "laws": sorted(laws)}


# ── 보고 ─────────────────────────────────────────────────


def report(records: list[dict], gold: dict[str, dict], prob: dict[str, float], threshold: float,
           sources: dict[str, dict[str, str]] | None = None, contact_only: set[str] | None = None,
           local: dict[str, tuple[dict, float]] | None = None) -> dict:
    """비교표 1·2의 자동 값. local = {"kcelectra": (확률, 기준값), "tfidf": (확률, 기준값)} ('로컬 모델만' 행).

    비교표 1은 detection(60건), contact_only('연락만 받음' 40건), high_only('높음'만), without_written(다시 계산)이
    모두 같은 모양 (table_row, random_row, local_only)."""
    known = [r for r in records if r["case"] in gold]  # 다른 묶음(조정용 등)의 기록은 세지 않음
    runs = by_run(known)
    out: dict = {"notes": NOTES, "not_in_gold": len(records) - len(known), "warnings": [], "detection": {},
                 "contact_only": {}, "high_only": {}, "c_failed": None, "factor_f1": {}, "factor_f1_other": {},
                 "evidence": {}, "branches_reference": {}, "question_effect": {}, "stability": {},
                 "analysis_failed": {}}
    if out["not_in_gold"]:
        out["warnings"].append(f"정답에 없는 사례의 기록 {out['not_in_gold']}줄은 뺌 (다른 묶음의 기록이 섞임)")
    if warning := case_sets_warning(runs):
        out["warnings"].append(warning)
    records = known
    for system in SYSTEMS:
        per = per_system(runs, system)
        if not per:
            continue
        out["detection"][system] = table_row(per, gold, system)
        cases = out["detection"][system]["cases"]
        if len(set(cases)) > 1:  # 평균이 서로 다른 사례 묶음 위에서 계산됨
            out["warnings"].append(f"{system}: 회차마다 사례 수가 다름 {cases} (errors.jsonl의 사례를 고쳐 다시 돌림)")
        out["high_only"][system] = table_row(per, gold, system, high_only=True)
        if contact_only:
            out["contact_only"][system] = table_row(per, gold, system, only=contact_only)
        out["factor_f1"][system] = factor_row(per, gold)
        out["evidence"][system] = spread([evidence_rate(recs) for recs in per])
        out["branches_reference"][system] = spread([branches_rate(recs, gold) for recs in per])
        out["stability"][system] = stability(runs, system)
        if system == "C":
            out["c_failed"] = c_failures(per)
        else:
            out["factor_f1_other"][system] = factor_row(per, gold, text=False)
            out["question_effect"][system] = [question_effect(recs) for recs in per]
            out["analysis_failed"][system] = analysis_failed(per)
    agents = bool(runs) and all(s in runs[min(runs)] for s in AGENTS)
    local = same_cases(local, set(runs[min(runs)].get("B", {})) if runs else set(), out["warnings"])
    if agents:
        out["decision"] = decision(runs, gold, prob, threshold)
        out["detection"]["random_block"] = random_row(runs, gold, prob, threshold)
        out["high_only"]["random_block"] = random_row(runs, gold, prob, threshold, high_only=True)
        if contact_only:
            out["contact_only"]["random_block"] = random_row(runs, gold, prob, threshold, contact_only)
    for name, (p, t) in (local or {}).items():
        out["detection"][f"local_{name}"] = {**local_only(p, t, gold), "threshold": t}
        if contact_only:
            out["contact_only"][f"local_{name}"] = local_only(p, t, gold, contact_only)
    if sources is not None:
        again = recompute(runs, sources)
        out["without_written"] = {s: table_row(per_system(again, s), gold, s) for s in SYSTEMS if per_system(again, s)}
        # 회차마다 (기획서 6.2: '그 요소가 있어야만 잡힌 사기 수')
        out["only_by_written"] = {
            s: [sum(det(runs[r][s][c]["level"]) and not det(again[r][s][c]["level"]) and gold[c]["scam"]
                    for c in runs[r].get(s, {})) for r in sorted(runs)]
            for s in AGENTS if runs and s in runs[min(runs)]
        }
        if agents:
            out["decision_without_written"] = decision(again, gold, prob, threshold)
            out["without_written"]["random_block"] = random_row(again, gold, prob, threshold)
        for name, (p, t) in (local or {}).items():
            out["without_written"][f"local_{name}"] = {**local_only(p, t, gold), "threshold": t}
    checks = to_check([line for r in records for line in answer_lines(r)])
    out["contacts_to_check"], out["laws_to_check"] = checks["contacts"], checks["laws"]
    out["extracted"] = {}
    for system in SYSTEMS:
        lines = [line for r in records if r["system"] == system for line in answer_lines(r)]
        if lines:
            got = to_check(lines)
            items = {i for line in lines for v in extract(line).values() for i in v}
            out["extracted"][system] = {"items": len(items), "contacts_to_check": len(got["contacts"]),
                                        "laws": len(got["laws"])}
    return out


def report_public(records: list[dict], gold: dict[str, dict], local: dict[str, tuple[dict, float]]) -> dict:
    """T2·T3: B(조사 끔), C, 로컬 모델만(T2). 비교표 1과 같은 모양의 참고 값 (기획서 6.2). 1번만 돌림."""
    runs = by_run(records)
    first = runs[min(runs)] if runs else {}
    out: dict = {"notes": {k: NOTES[k] for k in ("c_failed", "analysis_failed")}, "detection": {}, "high_only": {},
                 "analysis_failed": {}}
    for system in ("B", "C"):
        recs = first.get(system, {})
        if recs:
            out["detection"][system] = table_row([recs], gold, system)
            out["high_only"][system] = table_row([recs], gold, system, high_only=True)
    if first.get("B"):
        out["analysis_failed"]["B"] = analysis_failed([first["B"]])
    out["warnings"] = [w for w in [case_sets_warning(runs)] if w]
    local = same_cases(local, set(first.get("B", {})), out["warnings"])
    for name, (p, t) in local.items():
        out["detection"][f"local_{name}"] = {**local_only(p, t, gold), "threshold": t}
    out["c_failed"] = c_failures([first.get("C", {})])
    return out


# ── 기획서 6.2의 표 모양 (tables.md, 2026-12-06) ─────────
# metrics.json에서 기획서로 옮길 때 손으로 옮기다 틀리지 않게, 비교표 1·2와 같은 열로 적음

ROW_NAMES = {"A": "A: 에이전트 + 로컬 모델", "B": "B: 규칙만 (12/7 전의 B)", "C": "C: Claude만",
             "B-fixed": "참고: B-정해진 순서", "random_block": "참고: 무작위 막기 (계산)",
             "local_kcelectra": "참고: 로컬 모델만 (KcELECTRA)"}  # TF-IDF는 비교표에 넣지 않음 (명세 9.4)


def _pct(v) -> str:
    return "-" if v is None else f"{v * 100:.1f}%"


def _num(v) -> str:
    return "-" if v is None else f"{v:.2f}"


def _cell(x, fmt=_pct) -> str:
    """spread는 '평균 (가장 나쁜 값)', 1번만 돌렸으면 값만. 숫자 하나(로컬 모델만)는 그 값."""
    if not isinstance(x, dict):
        return fmt(x)
    return fmt(x["mean"]) if len(x.get("runs") or []) <= 1 else f"{fmt(x['mean'])} ({fmt(x['worst'])})"


def _misses(row: dict) -> str:
    """회차마다 놓친 사기 / 오경보 건수 (1건이 크게 보이므로 비율과 함께, 기획서 6.2). 무작위 막기는 기대 오경보."""
    if "TP" in row:  # 로컬 모델만 (1번)
        return f"{row['FN']} / {row['FP']}"
    runs = row.get("runs") or []
    if runs and "E_FP" in runs[0]:
        return "기대 오경보 " + "·".join(f"{r['E_FP']:.1f}" for r in runs)
    return "·".join(str(r["FN"]) for r in runs) + " / " + "·".join(str(r["FP"]) for r in runs)


def _table1(rows: dict, title: str) -> list[str]:
    out = [f"### {title}", "",
           "| 구성 | 정밀도 | 재현율 | F1 | 오경보율 | 유형 정확도 | 건당 조회 수 · 질문한 비율 · Claude 호출 수 "
           "| '확인 부족' | 놓친 사기 / 오경보 (회차마다) |",
           "|---|---|---|---|---|---|---|---|---|"]
    count = lambda v: "-" if v is None else f"{v:g}"
    for key, name in ROW_NAMES.items():
        row = rows.get(key)
        if not row:
            continue
        cost = "-"
        if isinstance(row.get("claude_per_case"), dict):
            cost = " · ".join([_cell(row["lookups_per_case"], _num) if row.get("lookups_per_case") else "-",
                               _cell(row["asked_rate"]) if row.get("asked_rate") else "-",
                               _cell(row["claude_per_case"], _num)])
        unsure = _cell(row["unsure"], count) if row.get("unsure") else "-"
        out.append(f"| {name} | {_cell(row['precision'])} | {_cell(row['recall'])} | {_cell(row['f1'])} | "
                   f"{_cell(row['fpr'])} | {_cell(row.get('type_accuracy'))} | {cost} | {unsure} | {_misses(row)} |")
    if (rows.get("local_kcelectra") or {}).get("threshold") is not None:  # '연락만 받음' 표에는 기준값이 없음
        out.append(f"\n로컬 모델만의 기준값: {rows['local_kcelectra']['threshold']:.5f}")
    return out + [""]


def _table2(result: dict, grading: dict | None) -> list[str]:
    note = "" if grading else ". 사람 채점 칸은 `python -m eval.grading {폴더} --score` 뒤 이 명령을 다시 돌리면 채워짐"
    out = [f"### 비교표 2: 근거와 대응 (사람 채점은 1회차 30건{note})", "",
           "| 구성 | 근거 원문 일치 (거르기 전) | 위험 요소 F1 (글의 14개) | 뒷받침 없는 외부 사실 (답마다) "
           "| 상황 필수 조치 | 틀린 연락처·조항·절차 (답마다) | 해로운 조언 | 할 일마다 출처 |",
           "|---|---|---|---|---|---|---|---|"]
    human = (grading or {}).get("table2", {})
    for s in ("A", "B", "C"):
        if s not in result.get("factor_f1", {}):
            continue
        h = human.get(s)
        if h and h["answers"]:
            ext, wrong = h["뒷받침 없는 외부 사실"], h["틀린 연락처·조항·절차"]
            scored = [f"{_num(ext['per_answer'])} (합 {ext['total']})", _pct(h["상황 필수 조치"]),
                      f"{_num(wrong['per_answer'])} (합 {wrong['total']})", _pct(h["해로운 조언"]),
                      _pct(h["할 일마다 출처"])]
        else:
            scored = ["채점 전"] * 5
        out.append(f"| {s} | {_cell(result['evidence'].get(s))} | {_cell(result['factor_f1'][s]['f1'])} | "
                   + " | ".join(scored) + " |")
    if grading:
        out.append("\n일치도 (두 사람의 처음 점수): " + ", ".join(
            f"{k} " + (f"κ {_num(v['kappa'])} / " if "kappa" in v else "") + f"일치율 {_pct(v['agree'])}"
            for k, v in grading["agreement"].items()))
    return out + [""]


def _others(result: dict) -> list[str]:
    runs = lambda vals: "·".join("-" if v is None else str(v) for v in vals)
    out = ["### 그 밖의 값", ""]
    d = result.get("decision") or {}
    for run, r in sorted((d.get("runs") or {}).items()):
        out.append(f"- 결정 {run}회차: A가 더 찾은 사기 {r['extra_scam']}건, 오경보 A {r['FP_A']} / B {r['FP_B']}, "
                   f"무작위 막기 기대값 {r['expected']:.2f}건 → ① {'만족' if r['rule1'] else '불만족'}, "
                   f"② {'만족' if r['rule2'] else '불만족'}")
    if d:
        out.append(f"- **최종 구성: {d['choice']}** (①②를 모두 만족한 회차 {d.get('passed')}번, 2번 이상이면 A)"
                   + (f" — {d['reason']}" if d.get("reason") else ""))
    if over := (result.get("over_40s") or {}).get("over_40s"):
        out.append("- 실제 API로 잰 5건 중 40초를 넘은 건수: " + ", ".join(f"{k} {v}" for k, v in over.items()))
    if q := result.get("question_effect"):
        out.append("- 질문 때문에 위험도가 바뀐 사례 (회차마다): " + ", ".join(f"{s} {runs(v)}" for s, v in q.items()))
    if st := result.get("stability"):
        out.append("- 안정성 (위험도가 회차마다 모두 같은 사례): " + ", ".join(f"{s} {_pct(v)}" for s, v in st.items()))
    if o := result.get("factor_f1_other"):
        out.append("- 답·상황·조사의 위험 요소 F1 (A·B만): " + ", ".join(f"{s} {_cell(v['f1'])}" for s, v in o.items()))
    if b := result.get("branches_reference"):
        out.append("- 대응: 상황 칸이 모두 나온 비율 (자동, 참고 값): " + ", ".join(f"{s} {_cell(v)}" for s, v in b.items()))
    if ob := result.get("only_by_written"):
        out.append("- 팀이 정한 조사 결과의 요소가 있어야만 잡힌 사기 (회차마다): "
                   + ", ".join(f"{s} {runs(v)}" for s, v in ob.items()))
    if cf := result.get("c_failed"):
        out.append(f"- C가 답하지 못한 사례 (회차마다, 사기 아님으로 셈): {runs(cf['runs'])} "
                   f"(그중 모양 오류 {runs(cf['shape_error'])})")
    if af := result.get("analysis_failed"):
        out.append("- 분석이 실패해 '확인 부족'이 된 사례 (회차마다): " + ", ".join(f"{s} {runs(v)}" for s, v in af.items()))
    return out + [""]


def tables(result: dict, public: bool = False, grading: dict | None = None) -> str:
    """metrics.json의 값을 기획서 6.2의 표 모양 마크다운으로 (eval.metrics가 tables.md로 적고 화면에 보임)."""
    meta = result.get("meta") or {}
    first = next((r for r in result.get("detection", {}).values() if r.get("cases")), {})
    n = f"{first['cases'][0]}건" if first else ""
    lines = [f"## 결과 표: {str(meta.get('set', 't1')).upper()} {n}", "",
             "값은 회차의 평균 (가장 나쁜 값). 오경보율·비용·'확인 부족'은 가장 큰 값이 가장 나쁜 값입니다. "
             "'주의' 이상을 사기로 셉니다 (기획서 6.2).", ""]
    lines += [f"> 경고: {w}" for w in result.get("warnings", [])]
    if result.get("errors"):
        lines.append(f"> errors.jsonl로 빠진 사례 (회차: 건수): {result['errors']}")
    lines.append("")
    if public:
        lines += _table1(result.get("detection", {}), "탐지 (비교표 1과 같은 모양, 참고 값)")
        lines += _table1(result.get("high_only", {}), "'높음'만 사기로 센 값")
        return "\n".join(lines + _others({k: result.get(k) for k in ("c_failed", "analysis_failed")}))
    lines += _table1(result.get("detection", {}), "비교표 1: 탐지")
    if result.get("contact_only"):
        lines += _table1(result["contact_only"], "비교표 1: '연락만 받음'만")
    lines += _table1(result.get("high_only", {}), "비교표 1: '높음'만 사기로 센 값")
    if result.get("without_written"):
        lines += _table1(result["without_written"], "비교표 1: 팀이 정한 조사 결과의 요소를 빼고 다시 계산")
    return "\n".join(lines + _table2(result, grading) + _others(result))


def runs_warning(records: list[dict], meta: dict, public: bool) -> str:
    """T1인데 회차가 3개가 아니면 (한 회차를 다른 폴더에 돌렸거나 덜 돌림). 평균·안정성·결정이 3회차 값이 아님."""
    if public or meta.get("set", "t1") != "t1" or meta.get("fake"):
        return ""
    found = sorted({r["run"] for r in records})
    if len(found) == T1_RUNS:
        return ""
    return (f"T1은 {T1_RUNS}회차인데 이 폴더의 회차는 {found} ({len(found)}개): 평균·가장 나쁜 값·안정성·결정 규칙이 "
            f"{T1_RUNS}회차 값이 아님. 같은 --out 폴더로 이어 돌리세요")


def read_meta(out_dir: Path) -> dict:
    path = Path(out_dir) / META
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def errors_by_run(out_dir: Path, records: list[dict]) -> dict[str, int]:
    """지표에서 빠진 사례의 회차마다 건수: errors.jsonl에 있고 아직 기록이 없는 (회차, 사례).

    다시 돌려 기록이 생긴 사례와 같은 사례의 거듭된 실패는 세지 않음 (전에는 줄 수를 그대로 세어, 고정 결과를 채워
    다시 돌린 뒤에도 '빠진 사례'로 표에 남았음. 2026-12-06 검토)."""
    path = Path(out_dir) / "errors.jsonl"
    if not path.exists():
        return {}
    recorded = {(r["run"], r["case"]) for r in records}
    missing = {(r["run"], r["case"]) for r in load_records(path)} - recorded
    return dict(Counter(str(run) for run, _ in sorted(missing)))


def read_local(out_dir: Path, threshold: float) -> dict[str, tuple[dict, float]]:
    """prob.json(KcELECTRA), prob_tfidf.json과 thresholds.json."""
    th_path = out_dir / "thresholds.json"
    th = json.loads(th_path.read_text(encoding="utf-8")) if th_path.exists() else {"kcelectra": threshold}
    local = {}
    for name, file in (("kcelectra", "prob.json"), ("tfidf", "prob_tfidf.json")):
        if (out_dir / file).exists() and th.get(name) is not None:
            local[name] = (json.loads((out_dir / file).read_text(encoding="utf-8")), th[name])
    return local


def main() -> None:
    import argparse

    from eval.scenarios import load

    parser = argparse.ArgumentParser()
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("scenarios", type=Path, nargs="?")
    parser.add_argument("--public", action="store_true",
                        help="eval.run --set t2·t3·team·hard의 결과 (폴더의 gold.json). run.json이 그 묶음이면 붙이지 않아도 됨")
    args = parser.parse_args()
    out_dir = args.out_dir
    meta = read_meta(out_dir)
    public = args.public or meta.get("set") in ("t2", "t3", "team", "hard")
    records = load_records(out_dir / "records.jsonl")
    threshold = next((r["threshold"] for r in records if r.get("threshold") is not None), 0.5)
    local = read_local(out_dir, threshold)
    if public:
        gold = json.loads((out_dir / "gold.json").read_text(encoding="utf-8"))
        result = report_public(records, gold, local)
    else:
        run_set = meta.get("set", "t1")  # 그 폴더에서 돌린 묶음의 정답만 (조정용 20건이 T1 표에 섞이지 않게)
        scenarios = {s.id: s for s in (load(args.scenarios, strict=False) if args.scenarios else load(strict=False))
                     if s.set == run_set}
        gold = {k: s.gold.model_dump(by_alias=True) for k, s in scenarios.items()}
        sources = {k: dict(s.result_source) for k, s in scenarios.items()}
        contact_only = {k for k, s in scenarios.items() if [x.name for x in s.situations] == ["연락만 받음"]}
        prob = local.get("kcelectra", ({}, threshold))[0]
        result = report(records, gold, prob, threshold, sources, contact_only, local)
    result["meta"], result["errors"] = meta, errors_by_run(out_dir, records)
    if changed := changed_texts(out_dir, meta.get("set", "t1"), result.setdefault("warnings", [])):
        result.setdefault("warnings", []).append(
            f"기록한 뒤 글·입력·답·고정 결과가 바뀐 사례 {len(changed)}건: {changed[:5]} (이 지표는 지금 파일의 정답으로 셈)")
    if warning := runs_warning(records, meta, public):
        result.setdefault("warnings", []).append(warning)
    if not public and meta.get("set", "t1") == "t1" and "A" not in meta.get("systems", ["A"]):  # eval.run --no-a
        result.setdefault("warnings", []).append("A 없이 돌림 (KcELECTRA가 준비되지 않음): 최종 구성은 B (기획서 7.2)")
        result["decision"] = {"choice": "B", "passed": None, "reason": "A 없이 돌림 (--no-a)"}
    if (out_dir / "timing.json").exists():  # eval.run --timing (기획서 6.2: A의 40초 초과 건수를 결정과 함께)
        result["over_40s"] = json.loads((out_dir / "timing.json").read_text(encoding="utf-8"))
    if meta.get("fake"):
        result.setdefault("warnings", []).insert(0, "가짜 모델로 돌린 결과 (흐름 확인용, 보고에 쓰지 않음)")
    (out_dir / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str),
                                          encoding="utf-8")
    graded = out_dir / "grading_score.json"  # eval.grading --score 뒤면 비교표 2의 사람 채점 칸도
    grading = json.loads(graded.read_text(encoding="utf-8")) if graded.exists() else None
    text = tables(json.loads(json.dumps(result, default=str)), public, grading)
    (out_dir / "tables.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"자세한 값: {out_dir / 'metrics.json'}  표: {out_dir / 'tables.md'}")


if __name__ == "__main__":
    main()
