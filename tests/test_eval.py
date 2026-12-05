"""10단계: 시나리오 확인, 돌리는 순서, 지표 (구현 상세 명세 9장).

예시 1·2(기획서 4.1, B.4의 형식 예시)와 정상 1건으로 만든 3건짜리 시험용 파일만 씁니다.
T1·조정용 시나리오는 팀이 실제 출처로 씁니다 (8단계).
"""

import json

import pytest

from agent.models import EXAMPLES, FakeClaude, Reply
from eval import metrics as M
from eval.run import record, run_all, run_case
from eval.scenarios import load

EX1, EX2 = EXAMPLES["tune_example_1"], EXAMPLES["tune_example_2"]
ALL_UNKNOWN = {q: ["모르겠음"] for q in ("q_side", "q_fee", "q_fake", "q_account", "q_courier", "q_abroad", "q_unknown")}

S1 = {
    "id": "tune_example_1", "set": "tune", "text": EX1["text"], "inputs": EX1["inputs"],
    "situations": EX1["situations"], "facts": ["전달할 서류는 처음 보는 사람에게서 받는 현금 봉투"],
    "gold": {"scam": True, "type": "현금 수거·전달",
             "factors": [{"name": "너무 높은 보수", "from": ["글"], "evidence": "하루 3시간 일당 15만 원 당일 지급"},
                         {"name": "메신저로만 연락", "from": ["글"], "evidence": "카톡 [메신저1]로 연락 주세요"},
                         {"name": "현금 수거·전달", "from": ["답"]},
                         {"name": "회사 실체 확인 안 됨", "from": ["도구"]}],
             "branches": ["거래 중단 및 검증: 공통", "거래 중단 및 검증: 현금 수거·전달"],
             "must_steps": ["일을 시작하지 않기", "112 신고"]},
    "answers": EX1["answers"], "result_source": {"check_company": "written", "search_web": "written"},
    "fixed_results": EX1["fixed_results"], "source": "https://www.imaeil.com/page/view/2026092216041437148",
    "writer": "팀원1", "checker": "팀원2",
}
S2 = {
    **S1, "id": "tune_example_2", "text": EX2["text"], "inputs": EX2["inputs"], "situations": EX2["situations"],
    "facts": ["지원한 적 없음", "링크에서 면접 앱 설치를 요구받음"],
    "gold": {"scam": True, "type": "채용 사칭·정보 탈취",
             "factors": [{"name": "공식과 다른 주소", "from": ["도구"]}, {"name": "새로 만든 도메인", "from": ["도구"]},
                         {"name": "인증번호·앱 설치 요구", "from": ["답"]}, {"name": "지원하지 않은 회사의 연락", "from": ["답"]}],
             "branches": ["거래 중단 및 검증: 공통", "거래 중단 및 검증: 채용 사칭·정보 탈취"],
             "must_steps": ["앱을 설치하지 않기", "회사 대표번호로 확인"]},
    "answers": EX2["answers"],
    "result_source": {"check_url": "written", "search_web": "written", "check_company": "written"},
    "fixed_results": EX2["fixed_results"], "source": "https://www.fss.or.kr/fss/bbs/B0000188/view.do?nttId=189001",
}
S3 = {
    **S1, "id": "tune_normal_1", "text": "○○카페 주말 아르바이트 모집합니다. 시급 10,320원, 문의는 매장으로 와 주세요.",
    "inputs": {"links": [], "company": "○○카페", "biz_no": "", "country": ""}, "facts": [],
    "gold": {"scam": False, "type": "모름", "factors": [], "branches": ["추가 확인 사항"],
             "must_steps": ["회사 대표번호로 확인"]},
    "answers": ALL_UNKNOWN, "result_source": {"check_company": "written", "search_web": "written"},
    "fixed_results": {"check_company": {"국세청": "사업자번호 없음", "국민연금": "없음"},
                      "search_web": {"회사찾음": "있음", "공식도메인": [], "공식공고": "모름", "사기보도": [], "출처": []}},
}


def write(tmp_path, *rows):
    path = tmp_path / "scenarios.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    return path


# ── 시나리오 확인 (명세 9.1) ─────────────────────────────


def test_three_cases_load(tmp_path):
    scenarios = load(write(tmp_path, S1, S2, S3), strict=False)
    assert [s.id for s in scenarios] == ["tune_example_1", "tune_example_2", "tune_normal_1"]
    case = scenarios[0].case()
    assert case["situations"] == [{"name": "연락만 받음"}] and case["fixed_results"] == EX1["fixed_results"]


def test_strict_counts(tmp_path):
    with pytest.raises(ValueError, match="t1: 0건"):
        load(write(tmp_path, S1, S2, S3), strict=True)


def test_middle_dot_normalized(tmp_path):
    row = {**S1, "gold": {**S1["gold"], "type": "현금 수거ㆍ전달"}}
    assert load(write(tmp_path, row), strict=False)[0].gold.type == "현금 수거·전달"


@pytest.mark.parametrize("change, message", [
    ({"answers": {k: v for k, v in EX1["answers"].items() if k != "q_fee"}}, "질문 7개"),
    ({"answers": {**EX1["answers"], "q_side": ["아마도"]}}, "버튼에 없음"),
    ({"checker": "팀원1"}, "writer와 checker"),
    ({"gold": {**S1["gold"], "factors": [{"name": "메신저로만 연락", "from": ["글"], "evidence": "텔레그램으로 연락"}]}},
     "가린 글에 없음"),
    ({"gold": {**S1["gold"], "branches": ["거래 중단: 공통"]}}, "branches"),
    ({"result_source": {"check_company": "written"}}, "result_source"),
    ({"situations": [{"name": "연락만 받음"}, {"name": "해외에 있음"}]}, "함께 고를 수 없습니다"),
    ({"answers": {**EX1["answers"], "q_side": ["예", "아니요"]}}, "하나만 고르는"),
    ({"fixed_results": {k: v for k, v in EX1["fixed_results"].items() if k != "search_web"},
      "result_source": {"check_company": "written"}}, "열리는 도구의 고정 결과가 없음"),
    ({"text": EX1["text"] + " 자세한 건 https://jobs-example.top/apply 참고"}, "열리는 도구의 고정 결과가 없음"),
])
def test_invalid_rows(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        load(write(tmp_path, {**S1, **change}), strict=False)


def test_exclusive_answer_mixed_rejected(tmp_path):
    from agent import rules

    multi = next(q for q in rules.questions().values() if q["multi"])
    risk = next(b["button"] for b in multi["buttons"] if not b["exclusive"])
    alone = next(b["button"] for b in multi["buttons"] if b["exclusive"])
    row = {**S1, "answers": {**EX1["answers"], multi["qid"]: [risk, alone]}}
    with pytest.raises(ValueError, match="함께 고를 수 없음"):
        load(write(tmp_path, row), strict=False)


def test_damage_mix_counted(tmp_path):
    from eval.scenarios import count_errors

    scenarios = load(write(tmp_path, S1, S2, S3), strict=False)
    errors = count_errors(scenarios)
    assert "t1 피해 상황 돈을 보냄: 0건 (필요 4건)" in errors
    assert "t1 피해 상황 정상 해외에 있음: 0건 (필요 2건)" in errors


def test_written_kisa_hit_rejected(tmp_path):
    url = {"[링크1]": {**EX2["fixed_results"]["check_url"]["[링크1]"], "KISA": "적중"}}
    row = {**S2, "fixed_results": {**EX2["fixed_results"], "check_url": url}}
    with pytest.raises(ValueError, match="KISA"):
        load(write(tmp_path, row), strict=False)


def test_duplicate_id(tmp_path):
    with pytest.raises(ValueError, match="겹침"):
        load(write(tmp_path, S1, S1), strict=False)


# ── 돌리는 순서 (명세 9.2) ───────────────────────────────


class FinishFirst(FakeClaude):
    def choose(self, summary, choices, timeout=8):
        if "finish" in choices:
            self._start("choose")
            return Reply({"행동": "finish", "이유": "가짜"})
        return super().choose(summary, choices, timeout)


def cases(tmp_path):
    return {s.id: s.case() for s in load(write(tmp_path, S1, S2, S3), strict=False)}


def test_run_case_four_records(tmp_path):
    rows = run_case(cases(tmp_path)["tune_example_2"], 1, FakeClaude(), prob=0.2, threshold=0.5)
    assert [r["system"] for r in rows] == ["B", "B-fixed", "A", "C"]
    b, bf, a, c = rows
    assert b["level"] == "높음" and [x["action"] for x in b["actions"]] == ["search_web", "check_url", "ask_user"]
    assert bf["level"] == "높음" and [x["action"] for x in bf["actions"]] == ["ask_user"]
    assert a["same_as_b"] and a["level"] == b["level"]  # 확률이 기준값보다 낮음
    assert c["parse_ok"] and c["level"] in ("높음", "주의", "낮음")
    assert {f["name"]: f["tools"] for f in b["factors"]}["새로 만든 도메인"] == ["check_url"]


def test_run_case_a_forks_when_b_finishes(tmp_path):
    rows = run_case(cases(tmp_path)["tune_example_1"], 1, FinishFirst(), prob=0.9, threshold=0.5)
    b, bf, a, _ = rows
    assert b["level"] == "낮음" and b["actions"][-1]["action"] == "finish"
    assert not a["same_as_b"] and a["level"] == "높음"
    assert "finish" not in [x["action"] for x in a["actions"]]
    assert bf["level"] == "높음"  # 정해진 순서: 질문 먼저


def test_run_all_resumes(tmp_path):
    from agent.models import FakeKcElectra

    out = tmp_path / "out"
    cs = list(cases(tmp_path).values())
    run_all(cs[:1], 1, out, FakeClaude(), FakeKcElectra())
    run_all(cs, 1, out, FakeClaude(), FakeKcElectra())  # 이미 적은 사례는 건너뜀
    lines = (out / "records.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 * 4
    assert json.loads((out / "prob.json").read_text(encoding="utf-8"))["tune_example_1"] == 0.9


def test_run_all_logs_missing_fixed_result(tmp_path):
    from agent.models import FakeKcElectra

    case = {**cases(tmp_path)["tune_example_2"]}
    case["fixed_results"] = {}  # 시나리오 확인을 거치지 않은 사례 (돌리다 열린 도구)
    out = tmp_path / "out"
    run_all([case], 1, out, FakeClaude(), FakeKcElectra(), tfidf=FakeKcElectra())
    error = json.loads((out / "errors.jsonl").read_text(encoding="utf-8"))
    assert error["case"] == "tune_example_2" and "FixedResultMissing" in error["error"]
    assert not (out / "records.jsonl").exists()
    assert json.loads((out / "thresholds.json").read_text()) == {"kcelectra": 0.5, "tfidf": 0.5}
    assert (out / "prob_tfidf.json").exists()


def test_t2_cases_and_run(tmp_path, monkeypatch):
    from agent.models import FakeKcElectra
    from eval import run as R
    from train import split

    (tmp_path / "t2.csv").write_text("id,label\nlaworder:1,1\njobalio:7,0\n", encoding="utf-8")
    monkeypatch.setattr(split, "load_laworder", lambda: [
        {"id": "laworder:1", "raw": "MMS 스팸신고재택 부업 하루 30분 수당 당일 지급 카톡 문의_x000D_\nMMS/-"}])
    monkeypatch.setattr(split, "load_jobalio", lambda: [
        {"id": "jobalio:7", "raw": "한국가상공단 2026년 하반기 신입 직원 채용 공고"}])
    gold = R.t2_gold(tmp_path / "t2.csv")
    assert gold["laworder:1"]["scam"] and not gold["jobalio:7"]["scam"]
    cs = R.t2_cases(tmp_path / "t2.csv")
    assert cs[0]["text"] == "재택 부업 하루 30분 수당 당일 지급 카톡 문의"
    out = tmp_path / "t2"
    R.run_public(cs, gold, out, FakeClaude(), FakeKcElectra())
    recs = M.load_records(out / "records.jsonl")
    assert [r["system"] for r in recs] == ["B", "C", "B", "C"]
    assert all(r["actions"] == [] for r in recs if r["system"] == "B")  # 조사·질문 끔
    m = M.report_public(recs, json.loads((out / "gold.json").read_text()), M.read_local(out, 0.5))
    assert set(m["detection"]) == {"B", "C", "local_kcelectra"} and m["c_failed"] == 0


def test_timing_cases_pick_forked_first(tmp_path):
    from eval.run import timing_cases

    base = tmp_path / "base"
    base.mkdir()
    rows = [{"run": 1, "system": "A", "case": "c1", "same_as_b": True},
            {"run": 1, "system": "A", "case": "c2", "same_as_b": False},
            {"run": 2, "system": "A", "case": "c3", "same_as_b": False}]
    (base / "records.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    cs = [{"id": f"c{i}"} for i in (1, 2, 3)]
    assert [c["id"] for c in timing_cases(cs, base, 2)] == ["c2", "c1"]


# ── 지표 (명세 9.4~9.6) ──────────────────────────────────


GOLD = {"s1": {"scam": True, "type": "선입금", "factors": []}, "s2": {"scam": True, "type": "선입금", "factors": []},
        "n1": {"scam": False, "type": "모름", "factors": []}, "n2": {"scam": False, "type": "모름", "factors": []}}


def rec(system, case, level, run=1, **kw):
    return {"run": run, "system": system, "case": case, "level": level, "type": "선입금", "factors": [],
            "raw_factors": [], "actions": [], "counts": {}, "results": {}, "notes": [], **kw}


def test_random_block():
    lb = {"s1": "낮음", "s2": "낮음", "n1": "낮음", "n2": "낮음"}
    lbf = {"s1": "주의", "s2": "높음", "n1": "주의", "n2": "낮음"}
    rb = M.random_block(lb, lbf, GOLD, prob={"s1": 0.9, "s2": 0.1, "n1": 0.1, "n2": 0.1}, threshold=0.5)
    assert rb["p"] == 0.25 and rb["gain_scam"] == 2 and rb["gain_fp"] == 1
    assert rb["E_TP"] == 0.5 and rb["E_FP"] == 0.25
    only = M.random_block(lb, lbf, GOLD, prob={}, threshold=0.5, only={"s1", "n1"}, p=rb["p"])
    assert only["p"] == 0.25 and only["gain_scam"] == 1 and only["E_TP"] == 0.25 and only["E_FP"] == 0.25


def test_local_only_and_spread():
    prob = {"s1": 0.9, "s2": 0.2, "n1": 0.6, "n2": 0.1}
    d = M.local_only(prob, 0.5, GOLD)
    assert (d["TP"], d["FP"], d["FN"], d["TN"]) == (1, 1, 1, 1)
    assert M.local_only(prob, 0.5, GOLD, only={"s1", "n2"})["f1"] == 1.0
    assert M.spread([0.5, None, 0.7]) == {"mean": pytest.approx(0.6), "worst": 0.5, "runs": [0.5, None, 0.7]}


def test_evidence_rate_skips_hidden():
    c = rec("C", "c1", "주의", raw_factors=[{"name": "메신저로만 연락", "evidence": "x", "passed": True},
                                          {"name": "회사 정보 숨김", "evidence": "", "passed": False}])
    assert M.evidence_rate({"c1": c}) == 1.0


def test_contacts_regex():
    text = "112 신고, 1332 상담, 1588-1234 문의. 일당 100만 원, 120시간, 1,200원, 2026년"
    assert M.PHONE.findall(text) == ["112", "1332", "1588-1234"]


def test_decision_rule():
    records = []
    for run in (1, 2, 3):
        records += [rec("B", c, "낮음", run) for c in GOLD]
        records += [rec("B-fixed", c, "낮음", run) for c in GOLD]
        a_s1 = "주의" if run != 3 else "낮음"
        records += [rec("A", "s1", a_s1, run), rec("A", "s2", "낮음", run),
                    rec("A", "n1", "낮음", run), rec("A", "n2", "낮음", run)]
    out = M.decision(M.by_run(records), GOLD, {c: 0.9 for c in GOLD}, 0.5)
    assert [out["runs"][r]["extra_scam"] for r in (1, 2, 3)] == [1, 1, 0]
    assert out["runs"][1]["extra_fp"] == 0 and out["runs"][1]["extra_lookups"] == 0
    assert out["passed"] == 2 and out["choice"] == "A"


def test_without_written():
    factors = [
        {"name": "새로 만든 도메인", "grade": "보통", "sources": ["도구"], "tools": ["check_url"], "evidence": []},
        {"name": "공식과 다른 주소", "grade": "보통", "sources": ["도구"], "tools": ["search_web"], "evidence": []},
        {"name": "인증번호·앱 설치 요구", "grade": "강", "sources": ["답", "도구"], "tools": ["check_url"], "evidence": []},
    ]
    r = rec("B", "s1", "높음", factors=factors)
    again = M.without_written(r, {"check_url"})
    names = {f["name"]: f["sources"] for f in again["factors"]}
    assert "새로 만든 도메인" not in names and names["인증번호·앱 설치 요구"] == ["답"]
    assert again["level"] == "높음"
    assert M.without_written(rec("B", "s1", "주의", factors=factors[:2]), {"check_url"})["level"] == "낮음"


def test_factor_f1_and_c_hidden_rule():
    gold = {"c1": {"scam": True, "type": "선입금", "factors": [
        {"name": "메신저로만 연락", "from": ["글"]}, {"name": "회사 정보 숨김", "from": ["글"]},
        {"name": "현금 수거·전달", "from": ["답"]}]}}
    b = rec("B", "c1", "주의", factors=[
        {"name": "메신저로만 연락", "grade": "약함", "sources": ["글"], "tools": [], "evidence": []},
        {"name": "현금 수거·전달", "grade": "강", "sources": ["답"], "tools": [], "evidence": []}])
    c = rec("C", "c1", "주의", raw_factors=[{"name": "메신저로만 연락", "evidence": "x", "passed": False},
                                          {"name": "회사 정보 숨김", "evidence": "", "passed": True}])
    assert M.factor_f1({"c1": b}, gold) == {"TP": 1, "FP": 0, "FN": 1, "precision": 1.0, "recall": 0.5,
                                            "f1": pytest.approx(2 / 3)}
    assert M.factor_f1({"c1": c}, gold)["TP"] == 1  # '회사 정보 숨김'은 확인 없이 셈


def test_report_on_run_records(tmp_path):
    cs = cases(tmp_path)
    records = []
    for run in (1, 2):
        for case in cs.values():
            records += run_case(case, run, FakeClaude(), prob=0.9 if case["id"] == "tune_example_1" else 0.2,
                                threshold=0.5)
    scenarios = {s.id: s for s in load(write(tmp_path, S1, S2, S3), strict=False)}
    gold = {k: s.gold.model_dump(by_alias=True) for k, s in scenarios.items()}
    sources = {k: dict(s.result_source) for k, s in scenarios.items()}
    out = M.report(records, gold, {"tune_example_1": 0.9}, 0.5, sources, set(gold))
    assert out["detection"]["B"]["mean_f1"] == 1.0
    assert out["stability"]["B"] == 1.0
    assert out["decision"]["choice"] in ("A", "B")
    assert "B" in out["without_written"] and out["contacts_to_check"] == []
    assert len(out["detection"]["B"]["runs"]) == 2 and "random_block" in out["detection"]
    assert set(out["only_by_written"]["B"]) <= {0, 1, 2} and len(out["only_by_written"]["B"]) == 2
    assert out["cost"]["B"]["claude_per_case"]["mean"] > 0 and "web_search_per_case" in out["cost"]["B"]
    assert "worst" in out["factor_f1"]["B"] and "random_block" in out["contact_only"]


def test_record_shape():
    values = {"level": "주의", "score": 2.0, "level_reason": ["a"], "analysis": {"유형": "모름", "위험요소": []},
              "factors": {}, "done": [{"action": "analyze"}, {"action": "check_url", "reason": "r",
                                                               "level_before": "낮음", "level_after": "주의"}],
              "answers": {}, "results": {"check_url": {"result": {"x": 1}}}, "counts": {"lookups": 1},
              "guidance": [], "notes": [], "masked_text": ""}
    r = record(values, "B", "c", 1, 0.3, 0.5, 1.234)
    assert r["actions"] == [values["done"][1]] and r["results"] == {"check_url": {"x": 1}}
    assert r["elapsed_s"] == 1.23 and r["type"] == "모름"


def test_grading_files(tmp_path):
    import csv

    from agent.models import FakeKcElectra
    from eval.grading import make

    scenarios = {s.id: s for s in load(write(tmp_path, S1, S2, S3), strict=False)}
    out = tmp_path / "out"
    run_all([s.case() for s in scenarios.values()], 1, out, FakeClaude(), FakeKcElectra())
    grading, key = make(out, scenarios)
    rows = list(csv.DictReader(open(grading, encoding="utf-8-sig")))
    keys = list(csv.DictReader(open(key, encoding="utf-8-sig")))
    recs = [json.loads(line) for line in (out / "records.jsonl").read_text(encoding="utf-8").splitlines()]
    forked = sum(r["system"] == "A" and not r["same_as_b"] for r in recs)
    assert len(rows) == len(keys) == 6 + forked  # A가 B와 같으면 한 줄 ('A+B')
    assert "system" not in rows[0] and "B" not in {r["id"] for r in rows}
    assert {"A+B", "C"} <= {k["system"] for k in keys} <= {"A", "B", "A+B", "C"}
    assert all("[메신저1]" in r["가린 글"] for r, k in zip(rows, keys) if k["case"] == "tune_example_1")


# ── T3 (기획서 6.2, 부록 D 12단계) ───────────────────────


def write_csv(path, header, rows):
    import csv

    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def test_t3_scambench_picks_by_file_and_fits_limit(tmp_path):
    from eval import t3

    d = tmp_path / "scambench"
    write_csv(d / "Scam" / "Employment.csv", ["description", "rewrite_description", "category"],
              [[f"Pay a $50 training fee first to start remote job number {i}", f"Start remote job {i}", "employment"]
               for i in range(5)])
    write_csv(d / "Non-scam" / "Employment.csv", ["description", "category"],
              [["Warehouse associate wanted. " * 400, "employment"], ["Barista, apply in store. Weekends.", "employment"]])
    cases, gold, summary = t3.scambench(d, per_label=3)
    assert sum(g["scam"] for g in gold.values()) == 3 and len(cases) == 5
    assert all(len(c["text"]) <= 4000 for c in cases) and summary["cut_to_limit"] == 1
    again, _, _ = t3.scambench(d, per_label=3)
    assert again == cases  # 시드 순서
    rewritten, _, _ = t3.scambench(d, per_label=3, rewrite=True)
    assert any(c["text"].startswith("Start remote job") for c in rewritten)


def test_t3_emscad_skips_same_template(tmp_path):
    from eval import t3

    header = ["job_id", *t3.EMSCAD_FIELDS, "fraudulent"]
    same = "Data entry from home, earn weekly, no experience, send your bank details to start"
    rows = [[i, "Data Entry Clerk", "", f"{same} {i}", "", "", 1] for i in range(4)]
    rows += [[10, "Backend Engineer", "Acme", "Design payment APIs in Go and Postgres", "", "", 0],
             [11, "Nurse", "City Hospital", "Night shifts in the emergency ward, license required", "", "", 0],
             [12, "Chef", "Harbor Bistro", "Seasonal seafood menu, five years of kitchen experience", "", "", 0]]
    write_csv(tmp_path / "fake_job_postings.csv", header, rows)
    cases, gold, summary = t3.emscad(tmp_path / "fake_job_postings.csv", per_label=5)
    assert sum(g["scam"] for g in gold.values()) == 1 and summary["same_template_skipped"] == 3
    assert len(cases) == 4 and cases == sorted(cases, key=lambda c: c["id"])


def test_t3_run_turns_off_pay_check(tmp_path, monkeypatch):
    from eval import run as R

    seen = []
    real = R.run_config
    monkeypatch.setattr(R, "run_config", lambda *a, **k: seen.append(k) or real(*a, **k))
    cs = [{"id": "x:1", "text": "Pay a $50 training fee first to start the remote job.", "inputs": {},
           "situations": [{"name": "연락만 받음"}], "answers": {}, "fixed_results": {}}]
    R.run_public(cs, {"x:1": {"scam": True, "type": None, "factors": []}}, tmp_path, FakeClaude(), pay_check=False)
    assert seen[0]["pay_check"] is False and seen[0]["threshold"] is None
    assert not (tmp_path / "prob.json").exists()  # 로컬 모델 없음
