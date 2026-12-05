"""자동 지표 (기획서 6.2, 구현 상세 명세 9.4~9.6).

python -m eval.metrics eval/out/2026-12-07
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from agent import rules
from agent.score import decide, failed
from agent.state import TEXT_FACTORS

SYSTEMS = ("A", "B", "B-fixed", "C")
DETECTED = ("주의", "높음")
HIDDEN = "회사 정보 숨김"
DEPENDS = {
    "피싱 주소": ["check_url"], "새로 만든 도메인": ["check_url"],
    "폐업·휴업 사업자": ["check_company"], "회사 실체 확인 안 됨": ["check_company", "search_web"],
    "공식과 다른 주소": ["search_web"], "사기 보도": ["search_web"],
    "여행경보 3단계 이상": ["check_overseas"],
}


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
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "fpr": fpr}


def detection(levels, gold, high_only=False) -> dict:
    c = confusion(levels, gold, high_only)
    return {**c, **rates(c["TP"], c["FP"], c["FN"], c["TN"])}


# ── 위험 요소 F1 (micro, 글에서 찾는 14개) ───────────────


def predicted_factors(rec: dict) -> set[str]:
    if rec["system"] == "C":
        return {f["name"] for f in rec.get("raw_factors", []) if f["passed"] or f["name"] == HIDDEN} & set(TEXT_FACTORS)
    return {f["name"] for f in rec.get("factors", [])
            if f["name"] in TEXT_FACTORS and ({"글", "코드"} & set(f["sources"]))}


def factor_f1(recs: dict[str, dict], gold: dict[str, dict]) -> dict:
    tp = fp = fn = 0
    for case, rec in recs.items():
        want = {f["name"] for f in gold[case]["factors"] if "글" in f["from"]}
        got = predicted_factors(rec)
        tp, fp, fn = tp + len(got & want), fp + len(got - want), fn + len(want - got)
    r = rates(tp, fp, fn, 0)
    return {"TP": tp, "FP": fp, "FN": fn, "precision": r["precision"], "recall": r["recall"], "f1": r["f1"]}


def evidence_rate(recs: dict[str, dict]) -> float | None:
    """근거 원문 일치 (거르기 전). '회사 정보 숨김'은 근거 문장이 없어 세지 않음 (C만 냄)."""
    raw = [f["passed"] for r in recs.values() for f in r.get("raw_factors", []) if f["name"] != HIDDEN]
    return sum(raw) / len(raw) if raw else None


def type_accuracy(recs, gold) -> float | None:
    scam = [c for c in recs if gold[c]["scam"]]
    return sum(recs[c]["type"] == gold[c]["type"] for c in scam) / len(scam) if scam else None


# ── 무작위 막기와 결정 규칙 (명세 9.5) ───────────────────


def random_block(levels_b, levels_bf, gold, prob, threshold, only: set[str] | None = None,
                 p: float | None = None) -> dict:
    """무작위 막기 기대값 (명세 9.5). only는 사례 묶음('연락만 받음' 40건), p는 60건에서 구한 값을 그대로 씀."""
    every = [c for c in gold if c in levels_b]
    if p is None:
        n = sum((prob.get(c) or 0) >= threshold for c in every)
        p = n / len(every) if every else 0.0
    cases = [c for c in every if only is None or c in only]
    levels_b = {c: levels_b[c] for c in cases}
    gain = lambda scam: sum(det(levels_bf[c]) and not det(levels_b[c]) for c in cases if gold[c]["scam"] == scam)
    b = confusion(levels_b, {c: gold[c] for c in cases})
    e_tp, e_fp = b["TP"] + p * gain(True), b["FP"] + p * gain(False)
    e_fn, e_tn = b["TP"] + b["FN"] - e_tp, b["FP"] + b["TN"] - e_fp
    return {"p": p, "gain_scam": gain(True), "gain_fp": gain(False), "E_TP": e_tp, "E_FP": e_fp,
            **rates(e_tp, e_fp, e_fn, e_tn)}


def decision(runs: dict[int, dict], gold, prob, threshold) -> dict:
    """회차마다 ①과 ②, 2번 이상이면 A (기획서 6.2)."""
    per_run = {}
    for run, systems in runs.items():
        la, lb, lbf = ({c: r["level"] for c, r in systems[s].items()} for s in ("A", "B", "B-fixed"))
        extra_scam = sum(det(la[c]) and not det(lb[c]) for c in la if gold[c]["scam"])
        extra_fp = sum(det(la[c]) and not det(lb[c]) for c in la if not gold[c]["scam"])
        extra = {k: sum(_count(systems["A"], k)) - sum(_count(systems["B"], k)) for k in ("lookups", "claude", "web_search")}
        fp_a, fp_b = confusion(la, gold)["FP"], confusion(lb, gold)["FP"]
        rb = random_block(lb, lbf, gold, prob, threshold)
        one = extra_scam >= 1 and fp_a <= fp_b
        expected = rb["p"] * rb["gain_scam"]
        two = extra_scam > expected or (extra_scam == expected and fp_a < rb["E_FP"])
        per_run[run] = {"extra_scam": extra_scam, "extra_fp": extra_fp, "FP_A": fp_a, "FP_B": fp_b,
                        "expected": expected, "E_FP": rb["E_FP"], "rule1": one, "rule2": two,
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
    """'로컬 모델만' 행: 확률이 기준값 이상이면 사기로 셈 (기획서 6.2)."""
    levels = {c: ("주의" if (prob.get(c) or 0) >= threshold else "낮음") for c in gold
              if c in prob and (only is None or c in only)}
    return detection(levels, gold)


def spread(values: list, worst=min) -> dict:
    """회차마다의 값 → 평균과 가장 나쁜 값 (비교표 1)."""
    vals = [v for v in values if v is not None]
    return {"mean": sum(vals) / len(vals) if vals else None, "worst": worst(vals) if vals else None, "runs": values}


def stability(runs, system: str) -> float | None:
    levels = defaultdict(set)
    for systems in runs.values():
        for case, rec in systems.get(system, {}).items():
            levels[case].add(rec["level"])
    return sum(len(v) == 1 for v in levels.values()) / len(levels) if levels else None


PHONE = re.compile(
    r"\+\d{2,3}[-\s]?\d{1,2}[-\s]?\d{3,4}[-\s]?\d{4}|\d{2,4}-\d{3,4}-\d{4}|(?<![\d-])1\d{3}-\d{4}(?![\d-])"
    r"|(?<![\d,.\-])1\d{2,3}(?![\d,.\-]|\s*(?:만|천|원|시간|분|%|명|건|일|개|년|월|세|살))"
)
URL = re.compile(r"https?://[^\s)\]]+|(?:www\.)?[a-z0-9-]+\.(?:go\.kr|or\.kr|co\.kr|com|kr)\b[^\s)]*")


def unknown_contacts(texts: list[str]) -> list[str]:
    """대응 글의 번호·주소 중 contacts.csv에 없는 것 (사람이 확인할 목록)."""
    known = {c["phone"] for c in rules.contacts().values() if c["phone"]}
    known_hosts = {re.sub(r"^https?://(www\.)?", "", c["url"]).split("/")[0] for c in rules.contacts().values() if c["url"]}
    out = []
    for text in texts:
        for phone in PHONE.findall(text):
            if phone not in known:
                out.append(phone)
        for url in URL.findall(text):
            host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
            if host not in known_hosts:
                out.append(url)
    return sorted(set(out))


def report(records: list[dict], gold: dict[str, dict], prob: dict[str, float], threshold: float,
           sources: dict[str, dict[str, str]] | None = None, contact_only: set[str] | None = None,
           local: dict[str, tuple[dict, float]] | None = None) -> dict:
    """비교표 1·2의 자동 값. local = {"kcelectra": (확률, 기준값), "tfidf": (확률, 기준값)} ('로컬 모델만' 행)."""
    runs = by_run(records)
    out: dict = {"detection": {}, "contact_only": {}, "factor_f1": {}, "type_accuracy": {}, "evidence": {},
                 "question_effect": {}, "cost": {}, "stability": {}}
    for system in SYSTEMS:
        per = [runs[r][system] for r in sorted(runs) if system in runs[r]]
        if not per:
            continue
        levels = [{c: x["level"] for c, x in recs.items()} for recs in per]
        dets = [detection(lv, gold) for lv in levels]
        out["detection"][system] = {
            "mean_f1": sum(d["f1"] for d in dets) / len(dets),
            "worst_f1": min(d["f1"] for d in dets),
            "mean_fpr": sum(d["fpr"] for d in dets) / len(dets),
            "worst_fpr": max(d["fpr"] for d in dets),
            "mean_precision": sum(d["precision"] for d in dets) / len(dets),
            "mean_recall": sum(d["recall"] for d in dets) / len(dets),
            "high_only_f1": sum(detection(lv, gold, True)["f1"] for lv in levels) / len(levels),
            "unsure": spread([sum(x == "확인 부족" for x in lv.values()) for lv in levels], max),
            "runs": dets,
        }
        if contact_only:
            out["contact_only"][system] = [detection({c: x for c, x in lv.items() if c in contact_only}, gold)
                                           for lv in levels]
        out["factor_f1"][system] = spread([factor_f1(recs, gold)["f1"] for recs in per])
        out["type_accuracy"][system] = spread([type_accuracy(recs, gold) for recs in per])
        out["evidence"][system] = spread([evidence_rate(recs) for recs in per])
        out["stability"][system] = stability(runs, system)
        if system != "C":
            out["question_effect"][system] = [question_effect(recs) for recs in per]
            costs = [agent_cost(recs) for recs in per]
            out["cost"][system] = {k: spread([c[k] for c in costs], max) for k in costs[0]}
        else:
            out["cost"][system] = {"claude_per_case": spread([sum(_count(r, "claude")) / (len(r) or 1) for r in per], max)}
    if runs and all(s in runs[min(runs)] for s in ("A", "B", "B-fixed")):
        out["decision"] = decision(runs, gold, prob, threshold)
        out["detection"]["random_block"] = _random_rows(runs, gold, prob, threshold)
        if contact_only:
            out["contact_only"]["random_block"] = _random_rows(runs, gold, prob, threshold, contact_only)
    for name, (p, t) in (local or {}).items():
        out["detection"][f"local_{name}"] = {**local_only(p, t, gold), "threshold": t}
        if contact_only:
            out["contact_only"][f"local_{name}"] = local_only(p, t, gold, contact_only)
    if sources is not None:
        again = recompute(runs, sources)
        out["without_written"] = {
            s: [detection({c: x["level"] for c, x in again[r][s].items()}, gold) for r in sorted(again) if s in again[r]]
            for s in ("A", "B", "B-fixed")
        }
        # 회차마다 (기획서 6.2: '그 요소가 있어야만 잡힌 사기 수')
        out["only_by_written"] = {
            s: [sum(det(runs[r][s][c]["level"]) and not det(again[r][s][c]["level"]) and gold[c]["scam"]
                    for c in runs[r].get(s, {})) for r in sorted(runs)]
            for s in ("A", "B", "B-fixed")
        }
        if again and all(s in again[min(again)] for s in ("A", "B", "B-fixed")):
            out["decision_without_written"] = decision(again, gold, prob, threshold)
            out["without_written"]["random_block"] = _random_rows(again, gold, prob, threshold)
    texts = [g["step"] for r in records for g in r.get("guidance", [])]
    texts += [f"{x.get('할일', '')} {x.get('연락처', '')}" for r in records for x in r.get("response", [])]
    out["contacts_to_check"] = unknown_contacts(texts)
    return out


def _random_rows(runs, gold, prob, threshold, only: set[str] | None = None) -> dict:
    """비교표 1의 '무작위 막기' 행: 회차마다 기대값의 정밀도·재현율·F1·오경보율, 평균과 가장 나쁜 값."""
    rows = []
    for r in sorted(runs):
        lb = {c: x["level"] for c, x in runs[r]["B"].items()}
        lbf = {c: x["level"] for c, x in runs[r]["B-fixed"].items()}
        p = random_block(lb, lbf, gold, prob, threshold)["p"]
        rows.append(random_block(lb, lbf, gold, prob, threshold, only, p))
    return {"mean_f1": sum(x["f1"] for x in rows) / len(rows), "worst_f1": min(x["f1"] for x in rows),
            "mean_fpr": sum(x["fpr"] for x in rows) / len(rows), "worst_fpr": max(x["fpr"] for x in rows),
            "runs": rows}


def report_public(records: list[dict], gold: dict[str, dict], local: dict[str, tuple[dict, float]]) -> dict:
    """T2·T3: B(조사 끔), C, 로컬 모델만(T2). 참고 값 (기획서 6.2). C가 답하지 못한 건수도 적음."""
    runs = by_run(records)
    out = {"detection": {}}
    for system in ("B", "C"):
        recs = runs[min(runs)].get(system, {}) if runs else {}
        if recs:
            out["detection"][system] = detection({c: x["level"] for c, x in recs.items()}, gold)
    for name, (p, t) in local.items():
        out["detection"][f"local_{name}"] = {**local_only(p, t, gold), "threshold": t}
    c = runs[min(runs)].get("C", {}) if runs else {}
    out["c_failed"] = sum(not r.get("parse_ok", True) for r in c.values())
    return out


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
    parser.add_argument("--public", action="store_true", help="eval.run --set t2·t3의 결과 (폴더의 gold.json)")
    args = parser.parse_args()
    out_dir = args.out_dir
    records = load_records(out_dir / "records.jsonl")
    threshold = next((r["threshold"] for r in records if r.get("threshold") is not None), 0.5)
    local = read_local(out_dir, threshold)
    if args.public:
        gold = json.loads((out_dir / "gold.json").read_text(encoding="utf-8"))
        result = report_public(records, gold, local)
    else:
        scenarios = {s.id: s for s in (load(args.scenarios, strict=False) if args.scenarios else load(strict=False))}
        gold = {k: s.gold.model_dump(by_alias=True) for k, s in scenarios.items()}
        sources = {k: dict(s.result_source) for k, s in scenarios.items()}
        contact_only = {k for k, s in scenarios.items() if [x.name for x in s.situations] == ["연락만 받음"]}
        prob = local.get("kcelectra", ({}, threshold))[0]
        result = report(records, gold, prob, threshold, sources, contact_only, local)
    (out_dir / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str),
                                          encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("detection", "decision") if k in result},
                     ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
