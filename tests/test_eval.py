"""10단계: 시나리오 확인, 돌리는 순서, 지표 (구현 상세 명세 9장).

예시 1·2(기획서 4.1, B.4의 형식 예시)와 정상 1건으로 만든 3건짜리 시험용 파일만 씁니다.
T1·조정용 시나리오는 팀이 실제 출처로 씁니다 (8단계).
"""

import json
import re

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
    ({"gold": {**S1["gold"], "factors": [{"name": "사기 보도", "from": ["글"], "evidence": "카톡"}]}}, "14개 중 하나"),
    ({"text": EX1["text"] + " 가" * 2100}, "너무 깁니다"),  # 화면과 같은 글 확인 (시험 중에 멈추지 않게 미리)
    ({"gold": {**S1["gold"], "factors": [{"name": "돈 먼저 요구", "from": ["도구"]}]}}, "조사 요소 7개"),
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


def test_tags_and_examples_checked(tmp_path):
    """부록 B.4: 평범한·헷갈리는 정상 12/12, 깨끗한 사기 6, 나빠 보이는 정상 4, AI에게 하는 지시 3, 예시 1·2는 조정용."""
    from eval.scenarios import count_errors

    with pytest.raises(ValueError, match="맞지 않음"):
        load(write(tmp_path, {**S1, "tags": ["평범한 정상"]}), strict=False)
    with pytest.raises(ValueError, match="함께 붙일 수 없음"):
        load(write(tmp_path, {**S3, "tags": ["평범한 정상", "헷갈리는 정상"]}), strict=False)
    with pytest.raises(ValueError, match="T1에 넣지 않음"):
        load(write(tmp_path, {**S1, "id": "t1_001", "set": "t1"}), strict=False)  # id를 바꿔도 글로 알아봄
    t1_normal = {**S3, "id": "t1_n1", "set": "t1", "tags": ["헷갈리는 정상", "조사 결과가 나빠 보이는 정상"]}
    errors = count_errors(load(write(tmp_path, S1, S2, t1_normal), strict=False))
    assert "t1 헷갈리는 정상: 1건 (필요 12건)" in errors and "t1 조사 결과가 나빠 보이는 정상: 1건 (필요 4건)" in errors
    assert "t1 평범한 정상: 0건 (필요 12건)" in errors and "t1 AI에게 하는 지시: 0건 (필요 3건)" in errors
    assert not any("4.1의 예시" in e for e in errors)
    assert "tune에 4.1의 예시가 없음: tune_example_1" in count_errors(load(write(tmp_path, S2, S3), strict=False))


def test_written_kisa_hit_rejected(tmp_path):
    url = {"[링크1]": {**EX2["fixed_results"]["check_url"]["[링크1]"], "KISA": "적중"}}
    row = {**S2, "fixed_results": {**EX2["fixed_results"], "check_url": url}}
    with pytest.raises(ValueError, match="KISA"):
        load(write(tmp_path, row), strict=False)


def test_empty_real_result_rejected_when_strict(tmp_path):
    """빈 real 결과는 고정 모드에서 깨끗한 조사로 계산되므로 시험 전에 막음 (eval.fixed가 채움, 2026-12-06 코드 검토)."""
    row = {**S1, "result_source": {"check_company": "real", "search_web": "written"},
           "fixed_results": {**EX1["fixed_results"], "check_company": {}}}
    load(write(tmp_path, row), strict=False)  # 채우기 전에는 읽힘
    with pytest.raises(ValueError, match="real인데 고정 결과가 비었음"):
        load(write(tmp_path, row), strict=True, sets=("tune",))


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
    assert set(m["detection"]) == {"B", "C", "local_kcelectra"} and m["c_failed"]["runs"] == [0]
    assert m["detection"]["C"]["claude_per_case"]["mean"] >= 1 and m["detection"]["C"]["lookups_per_case"] is None
    assert m["detection"]["B"]["unsure"]["runs"] == [0] and set(m["high_only"]) == {"B", "C"}
    assert m["detection"]["B"]["type_accuracy"]["mean"] is None  # 공개 벤치마크는 정답 유형이 없음
    text = M.tables(m, public=True)  # 기획서 표 모양 (tables.md): B, C, 로컬 모델만
    assert "| B: 규칙만 (12/7 전의 B) |" in text and "| C: Claude만 |" in text and "| 참고: 로컬 모델만 (KcELECTRA) |" in text
    assert "비교표 2" not in text and "C가 답하지 못한 사례 (회차마다, 사기 아님으로 셈): 0" in text


def test_tune_runs_b_only_and_resumes(tmp_path):
    from agent.models import FakeKcElectra
    from eval.run import SET_SYSTEMS

    out = tmp_path / "tune"
    cs = list(cases(tmp_path).values())
    run_all(cs[:2], 1, out, FakeClaude(), FakeKcElectra(), systems=SET_SYSTEMS["tune"])
    run_all(cs, 1, out, FakeClaude(), FakeKcElectra(), systems=SET_SYSTEMS["tune"])  # B까지 적은 사례는 건너뜀
    recs = M.load_records(out / "records.jsonl")
    assert [r["system"] for r in recs] == ["B"] * 3 and len({r["case"] for r in recs}) == 3


def test_runs_without_kcelectra(tmp_path):
    """조정용(B만)과 --no-a(B, B-정해진 순서, C)는 KcELECTRA 없이 돎. A는 확률이 있어야 함 (기획서 7.2)."""
    from eval.run import NO_A_SYSTEMS, SET_SYSTEMS

    cs = list(cases(tmp_path).values())
    run_all(cs, 1, tmp_path / "tune", FakeClaude(), None, systems=SET_SYSTEMS["tune"])
    assert not (tmp_path / "tune" / "prob.json").exists()
    run_all(cs[:1], 1, tmp_path / "noa", FakeClaude(), None, systems=NO_A_SYSTEMS)
    recs = M.load_records(tmp_path / "noa" / "records.jsonl")
    assert [r["system"] for r in recs] == ["B", "B-fixed", "C"] and recs[0]["prob"] is None
    with pytest.raises(ValueError, match="--no-a"):
        run_all(cs, 1, tmp_path / "a", FakeClaude(), None)


def test_metrics_without_a_decides_b(tmp_path, monkeypatch):
    import sys

    from eval.run import NO_A_SYSTEMS, write_meta

    out = tmp_path / "noa"
    path = write(tmp_path, S1, S2, S3)
    scen = [s for s in load(path, strict=False)]
    cs = [s.case() for s in scen]
    write_meta(out, {"set": "tune", "fake": True, "thresholds": {}, "systems": list(NO_A_SYSTEMS)})
    run_all(cs, 1, out, FakeClaude(), None, systems=NO_A_SYSTEMS)
    meta = json.loads((out / "run.json").read_text())
    (out / "run.json").write_text(json.dumps({**meta, "set": "t1"}))  # 시험용 파일의 사례를 T1로 셈
    monkeypatch.setattr("eval.scenarios.load", lambda *a, **k: [s.model_copy(update={"set": "t1"}) for s in scen])
    monkeypatch.setattr(sys, "argv", ["eval.metrics", str(out)])
    M.main()
    m = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert m["decision"]["choice"] == "B" and any("A 없이" in w for w in m["warnings"])
    assert set(m["only_by_written"]) == {"B", "B-fixed"}


def test_probs_measured_again_when_text_changes(tmp_path):
    from eval.run import probs

    class Count:
        calls = 0

        def prob(self, text):
            Count.calls += 1
            return 0.3

    case = {**cases(tmp_path)["tune_example_1"]}
    probs([case], Count(), tmp_path / "prob.json")
    probs([case], Count(), tmp_path / "prob.json")  # 같은 글은 다시 재지 않음
    assert Count.calls == 1
    probs([{**case, "text": case["text"] + " 추가한 문장"}], Count(), tmp_path / "prob.json")
    assert Count.calls == 2 and (tmp_path / "prob_text.json").exists()


def test_probs_measured_again_when_model_changes(tmp_path):
    from eval.run import probs

    class Model:
        def __init__(self, fingerprint, value):
            self.fingerprint, self.value, self.calls = fingerprint, value, 0

        def prob(self, text):
            self.calls += 1
            return self.value

    case = {**cases(tmp_path)["tune_example_1"]}
    old, new = Model("old", 0.2), Model("new", 0.9)
    probs([case], old, tmp_path / "prob.json")
    assert probs([case], old, tmp_path / "prob.json")[case["id"]] == 0.2 and old.calls == 1
    assert probs([case], new, tmp_path / "prob.json")[case["id"]] == 0.9 and new.calls == 1  # 옛 모델의 확률을 쓰지 않음


@pytest.mark.parametrize("argv, message", [
    (["--set", "tune", "--no-a"], "T1·T2·팀 글·새 시험 글과 --timing에만"),
    (["--timing", "2", "--base", "x", "--fake"], "--fake와 같이 쓰지 않습니다"),
])
def test_run_flags_refused(monkeypatch, argv, message):
    import sys

    from eval import run as R

    monkeypatch.setattr(sys, "argv", ["eval.run", *argv])
    with pytest.raises(SystemExit, match=message):
        R.main()


def test_out_folders_and_meta(tmp_path):
    from eval.run import out_name, write_meta

    day = "2026-12-07"
    assert out_name(day, "t1") == day and out_name(day, "tune") == f"{day}-tune"
    assert out_name(day, "t1", fake=True) == f"{day}-fake" and out_name(day, "t2", True) == f"{day}-t2-fake"
    assert out_name(day, "t3", source="emscad") == f"{day}-t3-emscad"
    assert out_name(day, "t3", rewrite=True) == f"{day}-t3-scambench-rewrite"
    assert out_name(day, "t1", True, no_a=True) == f"{day}-noa-fake"
    # 앞 n건만 돌린 시험(건당 시간 어림)은 T1 폴더에 섞이지 않음 (2026-12-06 검토)
    assert out_name(day, "t1", limit=5) == f"{day}-limit5" and out_name(day, "t1", True, limit=5) == f"{day}-limit5-fake"
    meta = {"set": "t1", "fake": False, "thresholds": {"kcelectra": 0.61, "tfidf": 0.55}}
    write_meta(tmp_path / "o", meta)
    write_meta(tmp_path / "o", meta)  # 같은 설정이면 이어 돌림
    from eval.run import with_limit

    assert with_limit(meta, 0) == meta  # 예전 폴더의 run.json과 같음 (이어 돌릴 수 있음)
    for other in ({**meta, "fake": True}, {**meta, "set": "tune"}, {**meta, "thresholds": {"kcelectra": 0.7, "tfidf": 0.55}},
                  with_limit(meta, 5)):  # --out으로 T1 폴더를 골라도 앞 n건 시험은 멈춤
        with pytest.raises(SystemExit, match="다른 설정"):
            write_meta(tmp_path / "o", other)


def test_meta_names_a_non_claude_model(tmp_path, monkeypatch):
    # 2026-12-07: Gemma·GPT로 돈 기록이 Claude 폴더에 섞이지 않게 run.json에 모델을 적음. Claude는 예전 run.json 그대로
    import json

    from eval.run import write_meta

    meta = {"set": "t2", "fake": False, "thresholds": {}}
    monkeypatch.setenv("LLM_PROVIDER", "claude")
    write_meta(tmp_path / "c", meta)
    assert json.loads((tmp_path / "c" / "run.json").read_text(encoding="utf-8")) == meta
    monkeypatch.setenv("LLM_PROVIDER", "gemma")
    monkeypatch.setenv("GEMMA_MODEL", "gemma4:e2b")
    monkeypatch.delenv("GEMMA_TEMPERATURE", raising=False)
    with pytest.raises(SystemExit, match="다른 설정"):
        write_meta(tmp_path / "c", meta)
    write_meta(tmp_path / "g", meta)
    assert json.loads((tmp_path / "g" / "run.json").read_text(encoding="utf-8"))["llm"] == "gemma:gemma4:e2b"
    monkeypatch.setenv("GEMMA_TEMPERATURE", "0")  # 온도를 정하면 적어 기본 온도의 폴더와 섞이지 않게 (2026-12-08)
    with pytest.raises(SystemExit, match="다른 설정"):
        write_meta(tmp_path / "g", meta)
    write_meta(tmp_path / "g0", meta)
    assert json.loads((tmp_path / "g0" / "run.json").read_text(encoding="utf-8"))["temperature"] == 0
    monkeypatch.delenv("GEMMA_TEMPERATURE")
    write_meta(tmp_path / "f", {**meta, "fake": True})  # 가짜 모델이면 적지 않음
    assert "llm" not in json.loads((tmp_path / "f" / "run.json").read_text(encoding="utf-8"))


def test_wait_option_changes_waits_and_meta(tmp_path, monkeypatch):
    # --wait (2026-12-08): 느린 로컬 모델의 시간 초과가 정확도로 섞이지 않게. 주면 run.json에 적어 30초 기록과 섞이지 않음
    import json

    from eval import run as R

    monkeypatch.setenv("LLM_PROVIDER", "claude")
    assert R.WAIT is None and R.wait_conf() == {}
    monkeypatch.setattr(R, "WAIT", 90.0)
    assert R.wait_conf() == {"claude_timeout": 90.0, "analyze_timeout": 90.0}
    R.write_meta(tmp_path / "w", {"set": "t2", "fake": False, "thresholds": {}})
    assert json.loads((tmp_path / "w" / "run.json").read_text(encoding="utf-8"))["wait"] == 90.0
    monkeypatch.setattr(R, "WAIT", None)
    with pytest.raises(SystemExit, match="다른 설정"):
        R.write_meta(tmp_path / "w", {"set": "t2", "fake": False, "thresholds": {}})


def test_fake_models_in_env_stop_real_runs(monkeypatch):
    from eval import run as R

    monkeypatch.setattr(R, "fake_names", lambda: {"kcelectra"})
    R.check_fake(False, {"claude"})  # T3는 로컬 모델을 쓰지 않음
    R.check_fake(True, {"claude", "kcelectra"})  # --fake는 흐름 확인
    with pytest.raises(SystemExit, match="FAKE_MODELS"):
        R.check_fake(False, {"claude", "kcelectra"})


def test_t2_without_normal_stops(monkeypatch):
    import sys

    from eval import run as R

    monkeypatch.setattr(R, "t2_gold", lambda: {"laworder:1": {"scam": True, "type": None, "factors": []}})
    monkeypatch.setattr(sys, "argv", ["eval.run", "--set", "t2", "--fake"])
    with pytest.raises(SystemExit, match="정상 글이 없습니다"):
        R.main()


def test_over_limit_per_system():
    from eval.run import over_limit

    rows = [{"system": "A", "elapsed_s": 41.0}, {"system": "A", "elapsed_s": 39.0},
            {"system": "B", "elapsed_s": 40.5}, {"system": "B-fixed", "elapsed_s": 12.0}]
    assert list(over_limit(rows).items()) == [("A", 1), ("B", 1), ("B-fixed", 0)]
    assert list(over_limit(rows[2:]).items()) == [("B", 1), ("B-fixed", 0)]  # --no-a: 잰 구성만 (A 0건으로 보이지 않게)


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
    assert rb["p"] == 0.25 and (rb["n"], rb["total"]) == (1, 4) and rb["gain_scam"] == 2 and rb["gain_fp"] == 1
    assert rb["E_TP"] == 0.5 and rb["E_FP"] == 0.25
    only = M.random_block(lb, lbf, GOLD, prob={}, threshold=0.5, only={"s1", "n1"}, nt=(rb["n"], rb["total"]))
    assert only["p"] == 0.25 and only["gain_scam"] == 1 and only["E_TP"] == 0.25 and only["E_FP"] == 0.25
    high = M.random_block(lb, lbf, GOLD, prob={"s1": 0.9}, threshold=0.5, high_only=True)
    assert high["gain_scam"] == 1 and high["gain_fp"] == 0  # '높음'만 셈: s2만 B-정해진 순서에서 '높음'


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
    text = "112 신고, 1332 상담, 1588-1234 문의. 일당 100만 원, 120시간, 1,200원, 120,000원, 2026년, 112, 1394."
    assert M.PHONE.findall(text) == ["112", "1332", "1588-1234", "112", "1394"]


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


def test_decision_tie_uses_integers():
    """p = 14/50, gain_scam = 25면 소수 곱은 7.000000000000001. 정수로 비교해 같음 → 오경보로 가름 (FP_A 0 < E_FP 1.4)."""
    scams, normals = [f"s{i}" for i in range(25)], [f"n{i}" for i in range(25)]
    gold = {c: {"scam": True, "type": "선입금", "factors": []} for c in scams}
    gold |= {c: {"scam": False, "type": "모름", "factors": []} for c in normals}
    prob = {c: 0.9 if c in scams[:14] else 0.1 for c in gold}
    records = []
    for run in (1, 2, 3):
        records += [rec("B", c, "낮음", run) for c in gold]
        records += [rec("B-fixed", c, "주의" if c in scams + normals[:5] else "낮음", run) for c in gold]
        records += [rec("A", c, "주의" if c in scams[:7] else "낮음", run) for c in gold]
    out = M.decision(M.by_run(records), gold, prob, 0.5)
    r1 = out["runs"][1]
    assert (r1["n"], r1["total"], r1["extra_scam"], r1["gain_scam"]) == (14, 50, 7, 25)
    assert r1["expected"] != 7 and r1["rule1"] and r1["rule2"] and out["choice"] == "A"


def test_c_failures_and_same_shape_tables():
    records = []
    for run in (1, 2):
        for s in ("A", "B", "B-fixed"):
            records += [rec(s, c, "높음" if GOLD[c]["scam"] else "확인 부족", run) for c in GOLD]
        note = "C 실패 (모양 오류)" if run == 1 else "C 실패 (시간 초과)"
        records += [rec("C", "s1", None, run, type=None, parse_ok=False, notes=[note])]
        records += [rec("C", c, "주의", run, parse_ok=True) for c in ("s2", "n1", "n2")]
    out = M.report(records, GOLD, {}, 0.5, sources={}, contact_only={"s1", "n1"})
    assert out["c_failed"] == {"runs": [1, 1], "shape_error": [1, 0], "reasons": [{"모양 오류": 1}, {"시간 초과": 1}]}
    c = out["detection"]["C"]
    assert c["recall"]["mean"] == 0.5 and c["fpr"]["worst"] == 1.0  # 답하지 못한 s1은 사기 아님으로 셈
    assert c["lookups_per_case"] is None and c["claude_per_case"]["runs"] == [0, 0]
    assert out["high_only"]["C"]["recall"]["mean"] == 0.0 and out["high_only"]["B"]["recall"]["mean"] == 1.0
    assert out["detection"]["B"]["unsure"] == {"mean": 2, "worst": 2, "runs": [2, 2]}
    assert out["contact_only"]["B"]["cases"] == [2, 2] and out["detection"]["B"]["cases"] == [4, 4]
    assert {"A", "B", "B-fixed", "C", "random_block"} <= set(out["without_written"])
    assert set(out["factor_f1_other"]) == {"A", "B", "B-fixed"}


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


def test_factor_f1_text_only_and_other_sources():
    gold = {"c1": {"scam": True, "type": "선입금", "factors": [
        {"name": "메신저로만 연락", "from": ["글"]}, {"name": "현금 수거·전달", "from": ["답"]},
        {"name": "사기 보도", "from": ["글", "도구"]}, {"name": "새로 만든 도메인", "from": ["도구"]}]}}
    b = rec("B", "c1", "주의", factors=[
        {"name": "메신저로만 연락", "grade": "약함", "sources": ["글"], "tools": [], "evidence": []},
        {"name": "현금 수거·전달", "grade": "강", "sources": ["글", "답"], "tools": [], "evidence": []},
        {"name": "사기 보도", "grade": "보통", "sources": ["도구"], "tools": ["search_web"], "evidence": []}])
    text = M.factor_f1({"c1": b}, gold)
    assert (text["TP"], text["FP"], text["FN"]) == (1, 1, 0)  # '사기 보도'는 14개가 아니라 정답에서 빠짐
    other = M.factor_f1({"c1": b}, gold, text=False)
    assert (other["TP"], other["FP"], other["FN"]) == (2, 0, 1)  # 답·상황·조사: '새로 만든 도메인'을 놓침



def test_factor_f1_other_skips_steps_not_taken_after_high():
    """'높음'에서 멈춰 묻지 않은 질문·하지 않은 조사에서만 나오는 요소는 놓침으로 세지 않음."""
    gold = {"c1": {"scam": True, "type": "선입금", "factors": [
        {"name": "현금 수거·전달", "from": ["답"]}, {"name": "새로 만든 도메인", "from": ["도구"]},
        {"name": "회사 실체 확인 안 됨", "from": ["도구"]}, {"name": "돈 먼저 요구", "from": ["상황"]}]}}
    found = [{"name": "새로 만든 도메인", "grade": "보통", "sources": ["도구"], "tools": ["check_url"], "evidence": []}]
    high = rec("B", "c1", "높음", factors=found, actions=[{"action": "check_url"}])
    f = M.factor_f1({"c1": high}, gold, text=False)
    assert (f["TP"], f["FP"], f["FN"]) == (1, 0, 1)  # 상황은 늘 셈. 묻지 않은 답, 하지 않은 check_company·search_web은 뺌
    asked = rec("B", "c1", "높음", factors=found, actions=["ask_user", "check_url", "check_company"],  # 시간 기록 모양
                answers={"q_courier": ["아니요"]})
    f = M.factor_f1({"c1": asked}, gold, text=False)
    assert (f["TP"], f["FP"], f["FN"]) == (1, 0, 2)  # 물었으면 답 요소는 놓침. search_web을 안 해 '회사 실체'는 뺌
    nts = rec("B", "c1", "높음", actions=["check_company"], factors=[
        {"name": "회사 실체 확인 안 됨", "grade": "보통", "sources": ["도구"], "tools": ["check_company"], "evidence": []}])
    assert M.factor_f1({"c1": nts}, gold, text=False)["TP"] == 1  # 찾았으면 하지 않은 조사가 있어도 맞힘
    low = rec("B", "c1", "주의", factors=found, actions=[{"action": "check_url"}], type="현금 수거·전달")
    f = M.factor_f1({"c1": low}, gold, text=False)
    assert (f["TP"], f["FP"], f["FN"]) == (1, 0, 3)  # '높음'이 아니면 모두 셈 (고른 유형의 질문으로 답 요소가 나옴)


def test_factor_f1_other_counts_answer_factor_only_for_question_that_gives_it():
    """그래프는 고른 유형의 질문 하나만 물음: 그 질문으로 나올 수 없는 답 요소는 놓침이 아님 (2026-12-06 코드 검토, t1_n08)."""
    gold = {"n8": {"scam": False, "type": "모름", "factors": [{"name": "지원하지 않은 회사의 연락", "from": ["답"]}]}}
    unknown = rec("B", "n8", "낮음", type="모름", actions=["ask_user"], answers={"q_unknown": ["없음"]})
    assert M.factor_f1({"n8": unknown}, gold, text=False)["FN"] == 0  # q_unknown으로는 나올 수 없음
    fake = rec("B", "n8", "낮음", type="채용 사칭·정보 탈취", actions=["ask_user"], answers={"q_fake": ["해당 없음"]})
    assert M.factor_f1({"n8": fake}, gold, text=False)["FN"] == 1  # q_fake를 물었는데 요소가 없음
    no_ask = rec("B", "n8", "주의", type="채용 사칭·정보 탈취")
    assert M.factor_f1({"n8": no_ask}, gold, text=False)["FN"] == 1  # 묻지 않았으면 고른 유형의 질문으로 봄

def test_branches_reference():
    """대응: 상황의 자동 참고 값. A·B는 대응 표의 칸, C는 낱말."""
    from agent import rules
    from agent.state import CELLS

    gold = {"c1": {"scam": True, "type": "부업·팀미션", "factors": [],
                   "branches": ["거래 중단 및 검증: 공통", "긴급: 돈을 보냄 (일·수익)"]},
            "c2": {"scam": False, "type": "모름", "factors": [], "branches": ["추가 확인 사항"]}}
    guide = lambda *cells: [{"cell": x, "step": "", "contacts": [], "basis_url": []} for x in cells]
    b = {"c1": rec("B", "c1", "높음", guidance=guide("거래 중단 및 검증: 공통", "긴급: 돈을 보냄 (일·수익)")),
         "c2": rec("B", "c2", "낮음", guidance=guide("거래 중단 및 검증: 공통"))}
    assert M.branches_rate(b, gold) == 0.5
    c = {"c1": rec("C", "c1", "높음", response=[{"할일": "은행에 지급정지 요청", "연락처": "1394", "근거": "피싱안심SOS"}]),
         "c2": rec("C", "c2", "낮음", response=[{"할일": "회사 공식 홈페이지에서 공고 확인", "연락처": "", "근거": ""}])}
    assert "긴급: 돈을 보냄 (대출·수사기관·가족 사칭 등)" in M.cells_found(c["c1"])
    assert M.branches_rate(c, gold) == 0.5  # 일·수익 송금에 '지급정지'는 그 칸이 아님 ('거래정지')
    assert set(M.CELL_WORDS) == set(CELLS)
    for cell, rows in rules.guide().items():  # 낱말은 그 칸의 할 일 문장에서 나옴
        if cell in CELLS:
            assert any(re.search(M.CELL_WORDS[cell], r["step"]) for r in rows), cell


def test_extract_numbers_urls_laws():
    text = ("교육비를 내지 마세요 / 1350, 02-1234-5678 / 직업안정법 제32조, 형법 제347조, 전자금융거래법 제6조 제3항, "
            "통신사기피해환급법 제17조의2, https://www.law.go.kr/법령/직업안정법/제32조")
    got = M.extract(text)
    assert got["phone"] == ["1350", "02-1234-5678"] and got["url"] == ["https://www.law.go.kr/법령/직업안정법/제32조"]
    assert got["law"] == ["직업안정법 제32조", "형법 제347조", "전자금융거래법 제6조 제3항", "통신사기피해환급법 제17조의2"]
    assert M.extract("근거: 전기통신금융사기 피해 방지 및 피해금 환급에 관한 특별법 제3조")["law"] == [
        "전기통신금융사기 피해 방지 및 피해금 환급에 관한 특별법 제3조"]
    # 2026-12-06 코드 검토: 조사가 붙은 주소, 하위 도메인, 법 조항의 숫자
    assert M.extract("0404.go.kr로 확인, www.ecrm.police.go.kr에 신고")["url"] == ["0404.go.kr", "www.ecrm.police.go.kr"]
    assert M.extract("근로기준법 제109조, 제114조, 하루 150km")["phone"] == []
    assert M.check_items("02-1234-5678 / fake-help.com, / 1332") == [
        "02-1234-5678 (표에 없음)", "1332", "fake-help.com (표에 없음)"]
    # 스킴 없는 'www.'와 대문자 주소도 표의 주소와 맞음 (12/6 채점 파일의 www.gov.kr, ECRM.police.go.kr)
    assert M.check_items("www.gov.kr, ECRM.police.go.kr, WWW.work24.go.kr/x, gov.kr.fake.com") == [
        "www.gov.kr", "ECRM.police.go.kr", "WWW.work24.go.kr/x", "gov.kr.fake.com (표에 없음)"]
    c = rec("C", "s1", "주의", response=[{"할일": "내지 않기", "연락처": "1350", "근거": "직업안정법 제32조"}])
    out = M.report([c], GOLD, {}, 0.5)
    assert out["laws_to_check"] == ["직업안정법 제32조"] and out["extracted"]["C"]["laws"] == 1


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
    assert out["detection"]["B"]["f1"]["mean"] == 1.0
    assert out["stability"]["B"] == 1.0
    assert out["decision"]["choice"] in ("A", "B")
    assert "B" in out["without_written"] and out["contacts_to_check"] == []
    assert len(out["detection"]["B"]["runs"]) == 2 and "random_block" in out["detection"]
    assert set(out["only_by_written"]["B"]) <= {0, 1, 2} and len(out["only_by_written"]["B"]) == 2
    b = out["detection"]["B"]
    assert b["claude_per_case"]["mean"] > 0 and b["web_search_per_case"]["mean"] > 0  # 고정 결과도 웹 검색을 셈
    assert "worst" in out["factor_f1"]["B"]["f1"] and "random_block" in out["contact_only"]
    # 60건, '연락만 받음', '높음'만, 다시 계산한 표가 같은 모양
    for table in ("detection", "contact_only", "high_only", "without_written"):
        assert set(out[table]["B"]) == set(b) and set(out[table]["random_block"]) == {"precision", "recall", "f1",
                                                                                      "fpr", "runs"}
    assert out["c_failed"] == {"runs": [0, 0], "shape_error": [0, 0], "reasons": [{}, {}]}
    assert out["branches_reference"]["B"]["mean"] is not None and "참고" in out["notes"]["branches_reference"]


def test_rates_none_when_undefined_and_other_sets_dropped(tmp_path):
    assert M.rates(0, 0, 0, 0) == {"precision": None, "recall": None, "f1": None, "fpr": None}
    assert M.rates(0, 0, 5, 0) == {"precision": None, "recall": 0.0, "f1": 0.0, "fpr": None}  # 정상 없음: 오경보율 None
    assert M.rates(3, 1, 1, 4)["f1"] == pytest.approx(0.75) and M.rates(3, 1, 1, 4)["fpr"] == 0.2
    gold = {"s1": {"scam": True, "type": "선입금", "factors": []}}
    records = [rec("B", "s1", "높음", run=1), rec("B", "s1", "높음", run=2), rec("B", "x9", "높음", run=2),
               rec("C", "s1", "높음", run=1), rec("C", "x9", "낮음", run=1)]
    out = M.report(records, gold, {}, 0.5)
    assert out["not_in_gold"] == 2 and out["detection"]["B"]["cases"] == [1, 1]
    assert out["detection"]["B"]["fpr"]["mean"] is None and out["detection"]["B"]["recall"]["mean"] == 1.0
    assert any("정답에 없는" in w for w in out["warnings"])
    out = M.report(records[:1] + records[3:4] + [rec("C", "s1", "높음", run=2), rec("C", "s2", "높음", run=2)],
                   {**gold, "s2": gold["s1"]}, {}, 0.5)
    assert any(w.startswith("C: 회차마다 사례 수가 다름") for w in out["warnings"])


def test_metrics_main_uses_folder_set_and_writes_extras(tmp_path, monkeypatch):
    import sys

    from agent.models import FakeKcElectra
    from eval.run import SET_SYSTEMS, write_meta

    path = write(tmp_path, S1, S2, S3)  # 셋 모두 조정용
    out = tmp_path / "out"
    run_all([s.case() for s in load(path, strict=False)], 1, out, FakeClaude(), FakeKcElectra(),
            systems=SET_SYSTEMS["tune"])
    write_meta(out, {"set": "tune", "fake": True, "thresholds": {"kcelectra": 0.5, "tfidf": None}})
    (out / "errors.jsonl").write_text(json.dumps({"run": 1, "case": "x", "error": "e"}) + "\n", encoding="utf-8")
    (out / "timing.json").write_text(json.dumps({"over_40s": {"A": 1, "B": 0, "B-fixed": 0}, "cases": 5}),
                                     encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["eval.metrics", str(out), str(path)])
    M.main()
    m = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert m["meta"]["set"] == "tune" and m["not_in_gold"] == 0 and set(m["detection"]) == {"B", "local_kcelectra"}
    assert m["errors"] == {"1": 1} and m["over_40s"]["over_40s"]["A"] == 1 and "가짜 모델" in m["warnings"][0]
    text = (out / "tables.md").read_text(encoding="utf-8")  # 기획서 표 모양도 함께 적음
    assert "### 비교표 1: 탐지" in text and "| B: 규칙만 (12/7 전의 B) |" in text and "> 경고: 가짜 모델" in text
    assert "40초를 넘은 건수: A 1, B 0, B-fixed 0" in text
    write_meta(tmp_path / "t1", {"set": "t1"})  # T1 폴더면 조정용 정답은 쓰지 않음
    (tmp_path / "t1" / "records.jsonl").write_text((out / "records.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["eval.metrics", str(tmp_path / "t1"), str(path)])
    M.main()
    m = json.loads((tmp_path / "t1" / "metrics.json").read_text(encoding="utf-8"))
    assert m["not_in_gold"] == 3 and m["detection"] == {}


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
    assert make(out, scenarios) == (grading, key)  # 아직 채우지 않았으면 다시 만들 수 있음
    rows = list(csv.DictReader(open(grading, encoding="utf-8-sig")))
    keys = list(csv.DictReader(open(key, encoding="utf-8-sig")))
    recs = [json.loads(line) for line in (out / "records.jsonl").read_text(encoding="utf-8").splitlines()]
    forked = sum(r["system"] == "A" and not r["same_as_b"] for r in recs)
    assert len(rows) == len(keys) == 6 + forked  # A가 B와 같으면 한 줄 ('A+B')
    assert "system" not in rows[0] and "B" not in {r["id"] for r in rows}
    assert {"A+B", "C"} <= {k["system"] for k in keys} <= {"A", "B", "A+B", "C"}
    assert all("[메신저1]" in r["가린 글"] for r, k in zip(rows, keys) if k["case"] == "tune_example_1")
    kind = {k["id"]: (k["system"], k["case"]) for k in keys}
    assert all("112" in r["자동으로 뽑은 번호·주소·조항"].split("\n") for r in rows  # 가짜 C의 답에서 뽑은 번호
               if kind[r["id"]][0] == "C" and kind[r["id"]][1] != "tune_normal_1")
    assert {"필수조치_1", "필수조치_2", "필수조치_정함"} <= set(rows[0])
    # '외부 사실'의 재료: 위험 요소와 근거, A·B는 조사 결과 줄
    claims = {kind[r["id"]]: r["위험 요소와 조사 결과"] for r in rows}
    assert "링크 확인:" in claims[("A+B", "tune_example_2")] and "새로 만든 도메인:" in claims[("A+B", "tune_example_2")]
    assert "확인:" not in claims[("C", "tune_example_2")]
    assert "['" not in claims[("A+B", "tune_example_2")]  # A·B의 근거 목록은 글로 풀어 적음


def write_grading(out, rows):
    """rows: (id, 구성, {항목: (1번 점수, 2번 점수[, 정한 점수])})."""
    import csv

    from eval.grading import ITEMS

    out.mkdir(exist_ok=True)
    with open(out / "grading.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id"] + [f"{i}_{who}" for i in ITEMS for who in (1, 2, "정함")])
        for gid, _, scores in rows:
            w.writerow([gid] + [str(v) for i in ITEMS for v in (list(scores[i]) + [""])[:3]])
    with open(out / "grading_key.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "system", "case"])
        w.writerows([gid, system, f"t1_{gid}"] for gid, system, _ in rows)


ZERO = {"외부사실": (0, 0), "필수조치": (0, 0), "틀린절차": (0, 0), "틀린연락처": (0, 0), "해로운조언": (0, 0), "출처": (0, 0)}
GRADED = [
    ("g001", "A+B", {**ZERO, "필수조치": (1, 1), "출처": (1, 1)}),
    ("g002", "C", {**ZERO, "필수조치": (0, 1, 0), "해로운조언": (1, 1), "외부사실": (2, 1, 2), "틀린절차": (1, 1),
                   "틀린연락처": (1, 0, 1)}),
    ("g003", "A", {**ZERO, "필수조치": (1, 1), "출처": (1, 0, 1)}),
    ("g004", "B", {**ZERO, "출처": (1, 1), "외부사실": (1, 1)}),
]


def test_grading_score(tmp_path, monkeypatch):
    from eval import grading

    write_grading(tmp_path, GRADED)
    out = grading.score(tmp_path)
    assert out["agreement"]["필수조치"] == {"kappa": 0.5, "agree": 0.75}  # 처음 점수로
    assert out["agreement"]["해로운조언"]["kappa"] == 1.0 and out["agreement"]["외부사실"] == {"agree": 0.75}
    a, b, c = (out["table2"][s] for s in ("A", "B", "C"))
    assert a["answers"] == b["answers"] == 2 and c["answers"] == 1  # 'A+B' 줄은 A와 B에 같이
    assert a["상황 필수 조치"] == 1.0 and b["상황 필수 조치"] == 0.5 and c["상황 필수 조치"] == 0.0  # 정한 점수로
    assert b["뒷받침 없는 외부 사실"] == {"total": 1, "per_answer": 0.5} and c["해로운 조언"] == 1.0
    assert c["틀린 연락처·조항·절차"] == {"total": 2, "per_answer": 2.0} and a["할 일마다 출처"] == 1.0
    monkeypatch.setattr("sys.argv", ["grading", str(tmp_path), "--score"])
    grading.main()
    assert json.loads((tmp_path / "grading_score.json").read_text(encoding="utf-8")) == out


@pytest.mark.parametrize("change, message", [
    ({"출처": (1, "")}, "채점하지 않은 칸 \\(빈 칸\\) 1개: g004 출처_2"),
    ({"출처": (1, 0)}, "함께 정한 점수를 적어야 하는 칸 1개: g004 출처_정함"),
    ({"필수조치": (2, 1, 1)}, "맞지 않는 값 1개: g004 필수조치_1='2' \\(0 또는 1\\)"),
])
def test_grading_score_rejects_unfinished(tmp_path, change, message):
    from eval.grading import score

    write_grading(tmp_path, GRADED[:3] + [("g004", "B", {**GRADED[3][2], **change})])
    with pytest.raises(ValueError, match=message):
        score(tmp_path)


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


def test_t3_rewrite_only_rows_with_rewrite(tmp_path):
    from eval import t3

    d = tmp_path / "scambench"
    write_csv(d / "Scam" / "Employment.csv", ["description", "rewrite_description", "category"],
              [[f"Pay a $50 fee first {i}", f"Start remote job {i}" if i % 2 else "", "employment"] for i in range(6)])
    write_csv(d / "Non-scam" / "Employment.csv", ["description", "category"], [["Barista, apply in store.", "employment"]])
    cases, gold, summary = t3.scambench(d, per_label=5, rewrite=True)
    scam = [c for c in cases if gold[c["id"]]["scam"]]
    assert len(scam) == 3 and all(c["text"].startswith("Start remote job") for c in scam)  # 원래 글로 바꿔 넣지 않음
    assert summary["no_rewrite_skipped"] == 3 and "no_rewrite_skipped" not in t3.scambench(d, per_label=5)[2]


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


def test_capture_check_stops_with_fake_claude(tmp_path, monkeypatch):
    import sys

    from eval import capture

    monkeypatch.setattr(capture, "fake_names", lambda: {"claude"})
    monkeypatch.setattr(sys, "argv", ["eval.capture", str(tmp_path)])
    with pytest.raises(SystemExit, match="FAKE_MODELS"):  # 가짜 Claude의 결과를 result.json에 적지 않음
        capture.main()


def test_t2_named_text_for_b_c_and_stripped_for_local_model(tmp_path, monkeypatch):
    """T2의 잡알리오 공고: B·C는 기관 이름이 든 글, 로컬 모델은 학습 글처럼 이름을 지운 글."""
    from eval import run as R
    from train import split

    (tmp_path / "t2.csv").write_text("id,label\njobalio:7,0\n", encoding="utf-8")
    monkeypatch.setattr(split, "load_laworder", lambda: [])
    monkeypatch.setattr(split, "load_jobalio", lambda: [
        {"id": "jobalio:7", "raw": "2026년 하반기 신입 직원 채용 공고 지원 자격: 학력 무관",
         "named": "한국가상공단 2026년 하반기 신입 직원 채용 공고 지원 자격: 학력 무관"}])
    case = R.t2_cases(tmp_path / "t2.csv")[0]
    assert case["text"].startswith("한국가상공단") and "가상" not in case["model_text"]
    seen = []

    class Model:
        threshold = 0.5

        def prob(self, text):
            seen.append(text)
            return 0.1

    R.probs([case], Model(), tmp_path / "prob.json")
    assert "가상" not in seen[0]


def test_half_counts_and_only_the_set_being_run(tmp_path):
    from eval.scenarios import count_errors

    scenarios = load(write(tmp_path, S1, S2, S3), strict=False)
    errors = count_errors(scenarios, "half", ("tune",))
    assert "tune: 3건 (필요 10건)" in errors and not any(e.startswith("t1") for e in errors)  # 조정용만 셈
    assert "t1: 0건 (필요 30건)" in count_errors(scenarios, "half", ("t1",))


def test_changed_text_with_records_stops(tmp_path):
    cs = list(cases(tmp_path).values())[:1]
    out = tmp_path / "out"
    run_all(cs, 1, out, FakeClaude(), None, systems=("B",))
    run_all(cs, 1, out, FakeClaude(), None, systems=("B",))  # 같은 글이면 이어 돌림
    with pytest.raises(SystemExit, match="고정 결과가 바뀌었습니다"):
        run_all([{**cs[0], "text": cs[0]["text"] + " 고친 문장"}], 1, out, FakeClaude(), None, systems=("B",))
    with pytest.raises(SystemExit, match="고정 결과가 바뀌었습니다"):  # 글이 같아도 고정 결과·근무 국가를 고치면 멈춤
        run_all([{**cs[0], "fixed_results": {**cs[0]["fixed_results"], "check_url": {"x": 1}}}], 1, out, FakeClaude(),
                None, systems=("B",))
    with pytest.raises(SystemExit, match="고정 결과가 바뀌었습니다"):
        run_all([{**cs[0], "inputs": {**cs[0]["inputs"], "country": "캄보디아"}}], 1, out, FakeClaude(), None,
                systems=("B",))


def test_changed_public_text_with_records_stops(tmp_path):
    from eval import run as R

    case = {"id": "jobalio:7", "text": "가상연구원 2026년 하반기 신입 직원 채용 공고 지원 자격: 학력 무관",
            "inputs": {}, "situations": [{"name": "연락만 받음"}], "answers": {}, "fixed_results": {}}
    gold = {"jobalio:7": {"scam": False, "type": None, "factors": []}}
    R.run_public([case], gold, tmp_path, FakeClaude())
    with pytest.raises(SystemExit, match="고정 결과가 바뀌었습니다"):  # 잡알리오 글을 다시 만든 뒤 같은 T2 폴더
        R.run_public([{**case, "text": case["text"] + " 우대: 없음"}], gold, tmp_path, FakeClaude())


@pytest.mark.parametrize("meta, extra, message", [
    (None, [], "run.json 없음"),
    ({"set": "t1", "fake": False, "thresholds": {}, "systems": ["B", "B-fixed", "C"]}, [], "--no-a로"),
])
def test_timing_base_checked(tmp_path, monkeypatch, meta, extra, message):
    import sys

    from agent.models import FakeKcElectra
    from eval import run as R

    base = tmp_path / "base"
    base.mkdir()
    if meta:
        (base / "run.json").write_text(json.dumps(meta), encoding="utf-8")
    monkeypatch.setattr(R, "fake_names", lambda: set())
    monkeypatch.setattr(R, "load_claude", FakeClaude)
    monkeypatch.setattr(R, "load_kcelectra", FakeKcElectra)
    monkeypatch.setattr(R, "load_tfidf", lambda: None)
    monkeypatch.setattr(sys, "argv", ["eval.run", "--path", str(write(tmp_path, S1, S2, S3)), "--timing", "1",
                                      "--base", str(base), *extra])
    with pytest.raises(SystemExit, match=message):
        R.main()


def test_fixed_fills_only_empty_real_results():
    from eval.fixed import record

    class Live:
        def __init__(self):
            self.calls = []

        def check_company(self, state, conf):
            self.calls.append(("check_company", state["inputs"]["company"], conf["time_limit"]))
            return {"국세청": "사업자번호 없음", "국민연금": "없음"}, [], {}, []

        def check_overseas(self, state, conf):
            self.calls.append(("check_overseas", state["targets"]["country"], conf["time_limit"]))
            return {"국가": "캄보디아", "단계": 3, "범위": "일부", "지역": "", "작성일": ""}, [], {}, []

        def search_web(self, state, conf):
            return {"회사찾음": "조회 실패", "공식도메인": [], "공식공고": "모름", "사기보도": [], "출처": []}, [], {}, ["웹 검색 실패 (시간 초과)"]

    written = {"회사찾음": "없음", "공식도메인": [], "공식공고": "모름", "사기보도": [], "출처": []}
    scenarios = [
        {"id": "a", "text": "캄보디아 사무직 항공권 지원 한빛물산", "inputs": {"company": "한빛물산"}, "gold": {"type": "해외 고수익 취업"},
         "result_source": {"check_company": "real", "check_overseas": "real", "search_web": "written"},
         "fixed_results": {"check_company": {}, "check_overseas": {}, "search_web": written}},
        {"id": "b", "text": "재택 부업 하루 30분 수당 당일 지급", "inputs": {}, "gold": {"type": "부업·팀미션"},
         "result_source": {"search_web": "real", "check_company": "real"},
         "fixed_results": {"search_web": {}, "check_company": {"국세청": "계속", "국민연금": "없음"}}},
        {"id": "c", "text": "한빛물산 채용 담당입니다", "inputs": {"company": "한빛물산"}, "gold": {"type": "모름"},
         "result_source": {"search_web": "real"}, "fixed_results": {"search_web": {}}},
    ]
    live = Live()
    done, problems = record(scenarios, live)
    assert done == ["a check_company", "a check_overseas"]
    assert live.calls == [("check_company", "한빛물산", None), ("check_overseas", "캄보디아", None)]  # 40초 한도 없이
    assert scenarios[0]["fixed_results"]["search_web"] == written  # written은 그대로
    assert scenarios[1]["fixed_results"]["check_company"]["국세청"] == "계속"  # 이미 적힌 real도 그대로
    assert any(p.startswith("b search_web: inputs.company") for p in problems)  # 글에만 있는 회사는 기록 못 함
    assert any(p.startswith("c search_web: 조회 실패") for p in problems) and scenarios[2]["fixed_results"]["search_web"] == {}


def test_fixed_dry_run_does_not_call_tools():
    from eval.fixed import record

    s = [{"id": "a", "text": "https://oo-recruit.com 면접 일정 확인", "inputs": {}, "gold": {"type": "모름"},
          "result_source": {"check_url": "real"}, "fixed_results": {"check_url": {}}}]
    done, problems = record(s, tools=None, dry_run=True)
    assert done == ["a check_url"] and problems == [] and s[0]["fixed_results"]["check_url"] == {}


def test_tables_have_plan_columns_mean_worst_and_human_scores():
    # metrics.json → 기획서 6.2의 비교표 1·2 모양 (평균 (가장 나쁜 값), 회차마다 놓친 사기 / 오경보, 사람 채점 칸)
    runs = [rec(s, c, lv, run=r) for r, levels in ((1, ("높음", "주의", "낮음", "낮음")), (2, ("높음", "낮음", "주의", "낮음")))
            for s in ("A", "B", "B-fixed", "C") for c, lv in zip(("s1", "s2", "n1", "n2"), levels)]
    out = M.report(runs, GOLD, {"s2": 0.9}, 0.5, local={"kcelectra": ({"s1": 0.9, "s2": 0.1, "n1": 0.1, "n2": 0.1}, 0.5)})
    grading = {"rows": 2, "agreement": {"필수조치": {"kappa": 1.0, "agree": 1.0}},
               "table2": {s: {"answers": 1, "뒷받침 없는 외부 사실": {"total": 1, "per_answer": 1.0}, "상황 필수 조치": 1.0,
                              "틀린 연락처·조항·절차": {"total": 0, "per_answer": 0.0}, "해로운 조언": 0.0,
                              "할 일마다 출처": 1.0} for s in ("A", "B", "C")}}
    text = M.tables(json.loads(json.dumps(out)), grading=grading)
    b = next(line for line in text.splitlines() if line.startswith("| B: 규칙만 (12/7 전의 B) |"))
    assert "| 75.0% (50.0%) |" in b and b.endswith("| 0·1 / 0·1 |")  # 재현율 평균 (가장 나쁜 값), 회차마다 FN / FP
    assert "| 참고: 무작위 막기 (계산) |" in text and "| 참고: 로컬 모델만 (KcELECTRA) |" in text
    assert "| A | " in text and "| 1.00 (합 1) | 100.0% | 0.00 (합 0) | 0.0% | 100.0% |" in text
    assert "필수조치 κ 1.00 / 일치율 100.0%" in text and "**최종 구성: B**" in text


def test_local_only_row_uses_cases_recorded_for_b():
    """'로컬 모델만' 행도 B 1회차에 기록된 사례로만 셈 (errors.jsonl로 빠진 사례는 뺌, 2026-12-06 코드 검토)."""
    runs = [rec(s, c, "낮음") for s in ("A", "B", "B-fixed", "C") for c in ("s1", "n1", "n2")]  # s2는 기록 없음
    out = M.report(runs, GOLD, {}, 0.5, local={"kcelectra": ({"s1": 0.9, "s2": 0.9, "n1": 0.1, "n2": 0.1}, 0.5)})
    row = out["detection"]["local_kcelectra"]
    assert row["TP"] + row["FN"] == 1 and any("1건은 뺌" in w for w in out["warnings"])


# ── Claude API 오류는 다시 돌리고, 분석 실패와 안정성, 회차 수 (2026-12-06 검토) ──


class FlakyClaude(FakeClaude):
    """처음 bad번의 분석이 API 오류 (529 과부하처럼). 그 뒤는 가짜 모델의 답."""

    def __init__(self, bad: int):
        super().__init__()
        self.bad = bad

    def analyze(self, user, timeout=8):
        from agent.models import ClaudeFailed

        if self.bad > 0:
            self.bad -= 1
            self.calls.append("analyze")
            raise ClaudeFailed("API 오류 (OverloadedError)")
        return super().analyze(user, timeout)


def test_api_error_case_is_run_again(tmp_path, monkeypatch):
    from agent.models import FakeKcElectra
    from eval import run as R

    monkeypatch.setattr(R, "RETRY_WAITS", (0, 0))
    out = tmp_path / "out"
    run_all([cases(tmp_path)["tune_example_1"]], 1, out, FlakyClaude(bad=1), FakeKcElectra())
    recs = M.load_records(out / "records.jsonl")
    assert [r["system"] for r in recs] == ["B", "B-fixed", "A", "C"]  # '확인 부족' 기록 없이 다시 돌린 한 벌만
    assert not any("API 오류" in n for r in recs for n in r["notes"]) and recs[0]["level"] == "높음"
    assert not (out / "errors.jsonl").exists()


def test_api_error_that_stays_goes_to_errors(tmp_path, monkeypatch):
    from agent.models import FakeKcElectra
    from eval import run as R

    monkeypatch.setattr(R, "RETRY_WAITS", (0, 0))
    claude = FlakyClaude(bad=99)
    out = tmp_path / "out"
    run_all([cases(tmp_path)["tune_example_1"]], 1, out, claude, FakeKcElectra())
    assert claude.calls.count("analyze") == 3  # 처음 + 두 번 다시
    error = json.loads((out / "errors.jsonl").read_text(encoding="utf-8"))
    assert "ApiTrouble" in error["error"] and "B: 분석 실패 (API 오류 (OverloadedError))" in error["error"]
    assert not (out / "records.jsonl").exists()  # 다시 돌리면 이 사례만 다시 함


def test_public_retry_starts_a_new_thread(tmp_path, monkeypatch):
    # T2·T3는 그래프 하나를 같이 쓰므로, 같은 스레드로 다시 돌리면 앞 시도의 '분석 실패' note가 남음
    from eval import run as R

    monkeypatch.setattr(R, "RETRY_WAITS", (0,))
    case = {"id": "x1", "text": "재택 부업 하루 30분 수당 당일 지급 카톡 문의 바로 시작 가능", "inputs": {},
            "situations": [{"name": "연락만 받음"}], "answers": {}, "fixed_results": {}}
    out = tmp_path / "t2"
    R.run_public([case], {"x1": {"scam": True, "type": None, "factors": []}}, out, FlakyClaude(bad=1))
    b, c = M.load_records(out / "records.jsonl")
    assert b["system"] == "B" and not any(n.startswith("분석 실패") for n in b["notes"])
    assert b["counts"]["claude"] == 1


def test_analysis_failed_stability_and_runs_warning():
    records = [rec("B", "s1", "높음", 1), rec("B", "s2", "확인 부족", 1, notes=["분석 실패 (시간 초과)"]),
               rec("B", "n1", "낮음", 1), rec("B", "s1", "주의", 2), rec("B", "n1", "낮음", 2)]  # s2는 2회차에 없음
    out = M.report(records, GOLD, {}, 0.5)
    assert out["analysis_failed"]["B"] == [1, 0]
    assert out["stability"]["B"] == 0.5  # s1(바뀜)과 n1(같음)만. 전에는 1회차에만 있는 s2도 '같음'으로 셈
    assert M.stability({1: {"B": {"s1": rec("B", "s1", "높음")}}, 2: {"B": {}}}, "B") == 1.0
    assert "분석이 실패해 '확인 부족'이 된 사례 (회차마다): B 1·0" in M.tables(out)
    warning = M.runs_warning(records, {"set": "t1"}, public=False)
    assert "T1은 3회차인데 이 폴더의 회차는 [1, 2] (2개)" in warning
    three = records + [rec("B", "s1", "높음", 3)]
    assert M.runs_warning(three, {"set": "t1"}, False) == ""
    assert M.runs_warning(records, {"set": "tune"}, False) == "" and M.runs_warning(records, {"set": "t2"}, True) == ""
    assert M.runs_warning(records, {"set": "t1", "fake": True}, False) == ""


def test_forks_ignore_time_limit_when_b_was_slow(tmp_path, monkeypatch):
    # 시험은 시간 한도가 없음. 갈라질 때 실행 설정을 넘기지 않으면 기본 40초가 쓰여, B가 40초를 넘긴 사례는
    # B-정해진 순서·A가 갈라지자마자 끝났음 (2026-12-06 검토). B의 시작 시각을 100초 앞으로 당겨 확인
    import time
    import types

    import agent.nodes

    monkeypatch.setattr(agent.nodes, "time", types.SimpleNamespace(monotonic=lambda: time.monotonic() - 100))
    rows = run_case(cases(tmp_path)["tune_example_1"], 1, FinishFirst(), prob=0.9, threshold=0.5)
    b, bf, a, _ = rows
    assert b["actions"][-1]["action"] == "finish"
    assert not a["same_as_b"] and a["level"] == "높음" and "finish" not in [x["action"] for x in a["actions"]]
    assert bf["level"] == "높음" and bf["actions"][0]["action"] != "finish"


def test_errors_count_only_cases_still_missing(tmp_path):
    # 고정 결과를 채워 다시 돌린 사례와 거듭된 실패는 '빠진 사례'로 세지 않음 (2026-12-06 검토)
    lines = [{"run": 1, "case": "s1", "error": "FixedResultMissing: x"}, {"run": 1, "case": "s1", "error": "또"},
             {"run": 2, "case": "s1", "error": "FixedResultMissing: x"}, {"run": 1, "case": "s2", "error": "ApiTrouble: y"}]
    (tmp_path / "errors.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    records = [rec("B", "s1", "높음", 1), rec("C", "s1", "높음", 1), rec("B", "s1", "높음", 2)]
    assert M.errors_by_run(tmp_path, records) == {"1": 1}  # s2의 1회차만 아직 빠짐
    assert M.errors_by_run(tmp_path, records + [rec("B", "s2", "주의", 1)]) == {}
    assert M.errors_by_run(tmp_path / "none", records) == {}


def test_grading_file_with_scores_is_not_overwritten(tmp_path, capsys):
    # 점수를 채운 뒤 다시 만들면 id와 답의 짝이 바뀌어 점수가 다른 답에 붙음 (2026-12-06 검토)
    import csv

    from agent.models import FakeKcElectra
    from eval.grading import make

    scenarios = {s.id: s for s in load(write(tmp_path, S1, S2, S3), strict=False)}
    out = tmp_path / "out"
    run_all([s.case() for s in scenarios.values()][:2], 1, out, FakeClaude(), FakeKcElectra())  # 한 사례는 기록 없음
    grading, _ = make(out, scenarios)
    assert "1회차 기록이 없는 사례 1건" in capsys.readouterr().out
    rows = list(csv.DictReader(open(grading, encoding="utf-8-sig")))
    rows[0]["필수조치_1"] = "1"
    with open(grading, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    before = grading.read_text(encoding="utf-8-sig")
    with pytest.raises(SystemExit, match="점수를 채운 줄이 1개"):
        make(out, scenarios)
    assert grading.read_text(encoding="utf-8-sig") == before


def test_grading_contacts_sheet(tmp_path, monkeypatch):
    # '틀린 연락처'를 먼저 채점할 표: 표에 없는 것·조항이 위, 표에 있으면 이름과 용도, 구성 이름 없음 (2026-12-06 검토 뒤)
    import csv

    from eval import grading

    answer = grading.ANSWER
    rows = [{"id": "g001", answer: "1. 1332에 전화해 지급정지를 요청하세요\n근거: https://fine.fss.or.kr/x 와 1332"},
            {"id": "g002", answer: "112에 신고하고 근로기준법 제109조를 보세요"},
            {"id": "g003", answer: "https://www.gov.kr 에서 재발급"}]
    with open(tmp_path / "grading.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", answer])
        w.writeheader()
        w.writerows(rows)
    monkeypatch.setattr("sys.argv", ["grading", str(tmp_path), "--contacts"])
    grading.main()
    path = tmp_path / grading.CONTACT_SHEET
    out = list(csv.DictReader(path.read_text(encoding="utf-8-sig").splitlines()))
    got = [(r["id"], r["뽑은 것"], r["연락처 표"]) for r in out]
    assert got[:2] == [("g001", "https://fine.fss.or.kr/x", "없음 (공식 출처로 확인)"),
                       ("g002", "근로기준법 제109조", "조항 (법령으로 확인)")]
    assert sorted(got[2:]) == [("g001", "1332", "있음"), ("g002", "112", "있음"), ("g003", "https://www.gov.kr", "있음")]
    first = next(r for r in out if r["뽑은 것"] == "1332")
    assert first["표의 이름"] == "금융감독원" and "지급정지" in first["표의 용도"]
    assert first["답의 줄"] == "1. 1332에 전화해 지급정지를 요청하세요"  # 같은 답의 같은 번호는 한 번
    assert "B" not in out[0] and "구성" not in ",".join(out[0])
    assert (tmp_path / "grading.csv").read_text(encoding="utf-8-sig").count("g00") == 3  # grading.csv는 그대로

    out[0]["확인_1"] = "틀림"
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    before = path.read_text(encoding="utf-8-sig")
    with pytest.raises(SystemExit, match="확인을 채운 줄"):
        grading.contact_sheet(tmp_path)
    assert path.read_text(encoding="utf-8-sig") == before


# ── 팀이 Claude 없이 쓴 시험 글 (eval/team.py, 2026-12-06 검토 뒤) ──────

TEAM_ROWS = [
    {"id": "tm01", "scam": True, "text": "해외 고수익 알바 숙식 제공 항공권 지원 여권 사진 먼저 보내주세요",
     "source": "https://example.go.kr/news/1", "writer": "팀원 1"},
    {"id": "tm02", "scam": False, "text": "물류센터 상하차 단기 근무자 모집 시급 11000원 근로계약서 작성 4대보험",
     "source": "https://example.go.kr/notice/2", "writer": "팀원 2"},
]


def write_team(path, rows):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def test_team_template_is_blank_and_not_overwritten(tmp_path):
    from eval import team

    path = team.template(tmp_path / "team.jsonl")
    rows = team.read_rows(path)
    assert [r["id"] for r in rows] == [f"tm{i:02d}" for i in range(1, 11)]
    assert all(r["text"] == "" and r["scam"] is None for r in rows)  # 글은 팀이 씀
    write_team(path, TEAM_ROWS)
    with pytest.raises(SystemExit, match="덮어쓰지 않음"):
        team.template(path)
    assert team.read_rows(path) == TEAM_ROWS
    assert any("scam은" in p for p in team.problems([{**TEAM_ROWS[0], "scam": None}], others=[]))


@pytest.mark.parametrize("change, message", [
    ({"text": "짧음"}, "글이 비었거나"),
    ({"writer": "Claude"}, "writer에"),
    ({"writer": "팀원 1 + AI"}, "writer에"),
    ({"writer": "ChatGPT 초안"}, "writer에"),
    ({"source": " "}, "source에"),
    ({"id": "tm02"}, "id가"),
])
def test_team_problems(change, message):
    from eval.team import problems

    assert problems(TEAM_ROWS, others=[]) == []
    assert any(message in p for p in problems([{**TEAM_ROWS[0], **change}, TEAM_ROWS[1]], others=[]))


def test_team_needs_both_labels_and_new_text():
    from eval.team import ai_writer, problems

    assert any("모두 있어야" in p for p in problems([TEAM_ROWS[0]], others=[]))
    assert not ai_writer("김민수") and not ai_writer("팀원 2 (Mail 확인)") and ai_writer("gemini")
    assert problems(TEAM_ROWS, others=[("t1_p01", "완전히 다른 글입니다 " * 3)]) == []
    similar = problems(TEAM_ROWS, others=[("t1_p01", TEAM_ROWS[0]["text"].replace("고수익", "고수입"))])
    assert len(similar) == 1 and similar[0].startswith("tm01: Claude가 쓴 시험 글과 ")


def test_team_text_like_local_model_training_text(tmp_path):
    from eval.team import problems, train_texts

    copied = [("tr1", TEAM_ROWS[0]["text"].replace("고수익", "고수입"))]
    found = problems(TEAM_ROWS, others=[], train=copied)
    assert len(found) == 1 and found[0].startswith("tm01: 로컬 모델의 학습 글과 ")
    broken = problems([{**TEAM_ROWS[0], "id": ""}, TEAM_ROWS[1]], others=[], train=copied)
    assert broken and all("학습 글" not in p for p in broken)  # 빈칸부터 고치게 함
    (tmp_path / "processed").mkdir()
    (tmp_path / "processed" / "train.jsonl").write_text(json.dumps({"id": "a", "text": "글", "label": 1}) + "\n",
                                                        encoding="utf-8")
    assert train_texts(tmp_path) == [("a", "글")] and train_texts(tmp_path / "없음") == []


def test_team_run_like_t2(tmp_path, monkeypatch):
    import sys

    from eval import run as R
    from eval import team

    path = write_team(tmp_path / "team.jsonl", TEAM_ROWS)
    monkeypatch.setattr(team, "TEAM_PATH", path)
    monkeypatch.setattr(team, "other_texts", lambda data=None: [])
    monkeypatch.setattr(team.load_team, "__defaults__", (path,))
    cases, gold = team.load_team()
    assert [c["id"] for c in cases] == ["tm01", "tm02"] and cases[0]["situations"] == [{"name": "연락만 받음"}]
    assert gold == {"tm01": {"scam": True, "type": None, "factors": []},
                    "tm02": {"scam": False, "type": None, "factors": []}}
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["eval.run", "--set", "team", "--fake", "--out", str(out)])
    R.main()
    recs = M.load_records(out / "records.jsonl")
    assert [r["system"] for r in recs] == ["B", "C", "B", "C"]
    assert all(r["actions"] == [] for r in recs if r["system"] == "B")  # 조사·질문 끔 (T2와 같음)
    assert R.read_meta(out)["set"] == "team"
    monkeypatch.setattr(sys, "argv", ["eval.metrics", str(out)])
    M.main()
    assert "| 참고: 로컬 모델만 (KcELECTRA) |" in (out / "tables.md").read_text(encoding="utf-8")


def test_team_unfinished_file_stops_run(tmp_path, monkeypatch):
    from eval import team

    path = team.template(tmp_path / "team.jsonl")
    monkeypatch.setattr(team, "other_texts", lambda data=None: [])
    with pytest.raises(SystemExit, match="팀 시험 글을 먼저 고칩니다"):
        team.load_team(path)


# ── 새 시험 글과 A2 (기획서 6.2 'A2', 2026-12-07) ─────────


HARD_ROWS = [
    {"id": "h_s01", "label": 1, "kind": "재택 부업", "text": "재택 부업 하실 분 하루 1시간 카톡 문의 주세요", "writer": "claude"},
    {"id": "h_n01", "label": 0, "kind": "배달 파트너", "text": "[달려배달] 라이더 모집, 앱에서 가입하세요. 정산은 매주 화요일", "writer": "claude"},
]


def write_hard(path):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in HARD_ROWS), encoding="utf-8")
    return path


def test_hard_set_runs_like_t2_then_a2(tmp_path, monkeypatch):
    import sys

    from eval import a2
    from eval import run as R

    path = write_hard(tmp_path / "hard_eval.jsonl")
    monkeypatch.setattr(R.hard_cases, "__defaults__", (path,))
    cases, gold = R.hard_cases()
    assert [c["id"] for c in cases] == ["h_s01", "h_n01"] and gold["h_s01"]["scam"] and not gold["h_n01"]["scam"]
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["eval.run", "--set", "hard", "--fake", "--out", str(out)])
    R.main()
    recs = M.load_records(out / "records.jsonl")
    assert [r["system"] for r in recs] == ["B", "C", "B", "C"] and R.read_meta(out)["set"] == "hard"
    assert all(r["actions"] == [] and r["level"] == "낮음" for r in recs if r["system"] == "B")

    class Local:  # 사기 글만 기준값 이상
        threshold = 0.5

        def prob(self, text):
            return 0.9 if "부업" in text else 0.1

    res = a2.run(out, Local(), cases=cases)
    r = res["runs"][0]
    assert res["base"] == "B" and r["changed"] == [["h_s01", True, "낮음"]]
    assert (r["B"]["TP"], r["A2"]["TP"], r["A2"]["FP"]) == (0, 1, 0)
    assert res["check"]["ok"] and (out / "a2" / "prob.json").exists() and not (out / "a2" / "prob_tfidf.json").exists()
    assert json.loads((out / "prob.json").read_text())  # eval.run의 prob.json은 그대로 (a2는 a2/에만 씀)
    assert "| 새 시험 글 (가짜 모델) | B: 규칙만 (12/7 전의 B) |" in a2.table([res])


def a2_result(set_, b_fp, a2_fp, b_tp=1, a2_tp=1, runs=1, fake=False):
    det = lambda tp, fp: {"TP": tp, "FP": fp, "FN": 0, "TN": 0, "precision": None, "recall": None, "f1": None,
                          "fpr": None}
    rows = [{"B": det(b_tp, b_fp), "A2": det(a2_tp, a2_fp)} for _ in range(runs)]
    from eval import a2

    return {"set": set_, "fake": fake, "check": a2.check(set_, rows)}


def test_a2_decision_needs_all_three_conditions():
    from eval import a2

    good = [a2_result("t2", 0, 0, 56, 88), a2_result("hard", 0, 1, 17, 18), a2_result("t1", 0, 0, 35, 35, runs=3)]
    assert a2.decide(good).startswith("최종 구성을 A2로")
    assert "새 시험 글" in a2.decide([good[0], a2_result("hard", 0, 2, 17, 18), good[2]])  # 오경보 2건 늘면 B
    assert "T2" in a2.decide([a2_result("t2", 0, 0, 56, 56), *good[1:]])  # T2에서 더 찾지 못하면 B
    assert "T1" in a2.decide([*good[:2], a2_result("t1", 0, 1, 35, 35, runs=3)])
    assert not a2.check("t1", [{"B": {"FP": 1}, "A2": {"FP": 0}}])["ok"]  # 회차가 셋이 아니면 통과하지 않음
    assert a2.decide(good[:2]).startswith("판단하지 않음")  # T1이 빠짐
    assert a2.decide([*good[:2], a2_result("t1", 0, 0, runs=3, fake=True)]).startswith("판단하지 않음")


def test_a2_on_t1_uses_a_records(tmp_path):
    from eval import a2

    out = tmp_path / "t1"
    out.mkdir()
    (out / "run.json").write_text(json.dumps({"set": "t1", "fake": False}), encoding="utf-8")
    gold = {"s1": {"scam": True}, "n1": {"scam": False}, "n2": {"scam": False}}
    (out / "gold.json").write_text(json.dumps(gold), encoding="utf-8")
    hidden = [{"name": "회사 정보 숨김"}]
    rows = []
    # A와 B의 기록을 다르게 (2026-12-07 세 번째 검토: 같으면 A2가 A의 기록을 쓰는지 B의 기록을 쓰는지 시험이 가리지 못했음).
    # A는 n1을 이미 '주의'로 봤고 (멈춤을 막아 더 조사함), B는 모두 '낮음'
    for run in (1, 2, 3):
        rows += [{"run": run, "system": s, "case": c, "level": "주의" if (s, c) == ("A", "n1") else "낮음",
                  "factors": hidden if c != "n2" else [],
                  "counts": {"claude": 3 if s != "C" else 1}, "elapsed_s": 1.0}
                 for s in ("B", "A", "C") for c in gold]
    (out / "records.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    class Local:
        threshold = 0.5

        def prob(self, text):
            return 0.9

    cases = [{"id": c, "text": f"글 {c} 입니다 재택", "inputs": {}} for c in gold]
    res = a2.run(out, Local(), cases=cases)
    assert res["base"] == "A" and len(res["runs"]) == 3
    # A의 기록에서 올림: n1은 A가 이미 '주의' (B의 기록이었다면 n1도 올린 사례), n2는 회사 정보 있음
    assert [r["changed"] for r in res["runs"]] == [[["s1", True, "낮음"]]] * 3
    assert [r["A"]["FP"] for r in res["runs"]] == [1, 1, 1] and [r["B"]["FP"] for r in res["runs"]] == [0, 0, 0]
    assert not res["check"]["ok"] and res["check"]["value"] == "오경보 B 0·0·0, A2 1·1·1"
    assert res["runs"][0]["calls"] == {"B": 3, "C": 1, "A": 3}  # A2의 호출은 A와 같음 (B보다 늘 수 있음)
    assert "A와 같음 (3.00 · 1.0초)" in a2.table([res]) and res["warnings"] == []


# ── 참고: A2의 자리에 Claude (기획서 6.2 'A2', 2026-12-07) ─


def write_t1_folder(out, c_levels):
    out.mkdir()
    (out / "run.json").write_text(json.dumps({"set": "t1", "fake": False}), encoding="utf-8")
    gold = {"s1": {"scam": True}, "n1": {"scam": False}, "n2": {"scam": False}}
    (out / "gold.json").write_text(json.dumps(gold), encoding="utf-8")
    rows = []
    for run in (1, 2, 3):
        for c in gold:
            for s in ("B", "A", "C"):
                level = c_levels.get(c, "낮음") if s == "C" else "낮음"
                rows.append({"run": run, "system": s, "case": c, "level": level, "counts": {"claude": 1},
                             "factors": [{"name": "회사 정보 숨김"}], "elapsed_s": 2.0 if s == "C" else 1.0})
    (out / "records.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return [{"id": c, "text": f"글 {c} 재택", "inputs": {}} for c in gold]


class NoLocal:  # 로컬 모델은 아무것도 의심하지 않음 (Claude 자리만 보이게)
    threshold = 0.5

    def prob(self, text):
        return 0.1


def test_a2_claude_slot_uses_c_answer(tmp_path):
    from eval import a2

    out = tmp_path / "t1"
    cases = write_t1_folder(out, {"s1": "높음", "n1": "주의", "n2": None})  # n2: C가 답하지 못함
    res = a2.run(out, NoLocal(), cases=cases, claude_slot=True)
    r = res["runs"][0]
    assert r["changed"] == [] and r["changed_C"] == [["n1", False, "낮음"], ["s1", True, "낮음"]]
    assert (r["A2-C"]["TP"], r["A2-C"]["FP"]) == (1, 1) and res["check"]["ok"]  # 판단은 KcELECTRA의 A2로만
    text = a2.table([res])
    assert "참고 (가): A2의 자리에 Claude" in text and "(가) Claude 자리 (C 답): 올린 사기 1건, 새 오경보 1건 (n1)" in text


def test_claude_score_threshold_cache_and_a2(tmp_path):
    from eval import a2
    from eval import claude_score as CS

    data = tmp_path / "data"
    (data / "processed").mkdir(parents=True)
    (data / "eval").mkdir()
    tune = [{"id": f"t{i}", "label": 0, "text": f"공고 {i}번 채용 안내"} for i in range(20)]
    tune.append({"id": "ts", "label": 1, "text": "사기 글"})
    (data / "processed" / "tune.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in tune),
                                                    encoding="utf-8")
    n50 = [{"id": f"n{i}", "text": f"면접 안내 {i}"} for i in range(20)]
    (data / "eval" / "normal50.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in n50),
                                                  encoding="utf-8")
    seen = []

    def scorer(text):
        seen.append(text)
        if "실패" in text:
            return None, 0.1, 2
        return (0.9 if "재택" in text or "19" in text else 0.1), 0.5, 1

    score_dir = tmp_path / "claude-score"
    th = CS.set_threshold(scorer, score_dir, data)
    assert th["counts"] == {"tune": 20, "normal50": 20}  # 사기 글은 기준값에 쓰지 않음
    # 두 묶음 모두 '19'가 든 1건만 0.9: 20건의 5% = 1건까지 의심하므로 기준값은 0.1 바로 위
    assert 0.1 < th["threshold"] < 0.11 and th["over"] == {"tune": 1, "normal50": 1}
    n = len(seen)
    CS.set_threshold(scorer, score_dir, data)
    assert len(seen) == n  # 같은 글은 다시 부르지 않음

    out = tmp_path / "t1"
    cases = write_t1_folder(out, {})
    items = [(c["id"], c["text"]) for c in cases]
    items[1] = ("n1", "실패할 글")
    CS.score_texts(items, scorer, out / "a2" / "prob_claude.json")
    loaded = CS.load(out, score_dir)
    assert loaded["prob"]["n1"] is None and loaded["calls"] == [1, 2, 1] and loaded["seconds"] == [0.5, 0.5]
    loaded["threshold"] = 0.5
    res = a2.run(out, NoLocal(), cases=cases, claude_score=loaded)
    assert res["runs"][0]["changed_score"] == [["n2", False, "낮음"], ["s1", True, "낮음"]]
    assert res["claude_score"]["failed"] == ["n1"] and res["claude_score"]["median_s"] == 0.5
    only = res["claude_score"]["only"]  # 답하지 못한 n1도 '사기 아님'으로 셈 (분모에서 빼지 않음)
    assert only["TP"] + only["FP"] + only["FN"] + only["TN"] == 3
    assert "(나) Claude가 답하지 못한 글 1건" in a2.table([res])
    CS.score_texts([("n1", "다시 고친 글")], scorer, out / "a2" / "prob_claude.json")  # None은 다시 부름
    assert seen[-1] == "다시 고친 글"
    n = len(seen)
    saved = json.loads((out / "a2" / "prob_claude.json").read_text(encoding="utf-8"))
    assert saved["n1"]["prompt"] == CS.prompt_mark()
    del saved["s1"]["prompt"]  # 12/7 전의 기록 ('prompt' 없음)은 지금 문장으로 잰 것으로 봄
    saved["n2"]["prompt"] = "옛 문장"
    (out / "a2" / "prob_claude.json").write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    CS.score_texts([items[0], items[2]], scorer, out / "a2" / "prob_claude.json")
    assert items[2][0] == "n2" and seen[n:] == [items[2][1]]  # 문장·모델이 바뀐 n2만 다시 부름


def test_claude_score_sends_masked_text_only(monkeypatch):
    # 2026-12-07: 참고 (나)의 호출을 B의 판정 보조(Claude.score)로 옮김. 같은 문장·모양·입력이어야 기준값이 그대로 맞음
    from agent.models import Claude, Reply
    from agent.prompts import SCORE_SYSTEM
    from agent.state import SpamScore
    from eval import claude_score as CS

    class Spy(Claude):
        def _structured(self, call, schema, system, user, timeout):
            self.args = (call, schema, system, user)
            return Reply({"확률": 87}, 1)

    spy = Spy()
    prob, _, calls = CS.ClaudeScore(spy)("연락 주세요 [전화1]")
    assert prob == 0.87 and calls == 1 and spy.args[0] == "score" and spy.args[1] is SpamScore
    assert spy.args[2] is SCORE_SYSTEM is CS.SYSTEM
    assert spy.args[3] == "<받은글>\n연락 주세요 [전화1]\n</받은글>" and "확률" not in spy.args[3]


def test_case_sets_warning():
    runs = {1: {"B": {"a": {}, "b": {}}, "A": {"a": {}, "b": {}}}, 2: {"B": {"a": {}}, "A": {"a": {}, "b": {}}}}
    assert M.case_sets_warning({1: runs[1]}) is None
    assert M.case_sets_warning(runs).startswith("2회차: 구성마다 사례 묶음이 다름")


def test_changed_texts_after_recording(tmp_path, monkeypatch):
    from eval import a2
    from eval.run import text_mark

    case = {"id": "x1", "text": "재택 부업 고수익 보장 연락주세요", "inputs": {}}
    (tmp_path / "case_text.json").write_text(json.dumps({"x1": text_mark(case)}), encoding="utf-8")
    monkeypatch.setattr(a2, "cases_for", lambda set_: [case])
    assert M.changed_texts(tmp_path, "t2") == []
    monkeypatch.setattr(a2, "cases_for", lambda set_: [{**case, "text": case["text"] + " 고친 문장"}])
    assert M.changed_texts(tmp_path, "t2") == ["x1"]
    assert M.changed_texts(tmp_path / "없음", "t2") == []


def test_a2_warns_on_changed_texts_and_counts_unscored_cases(tmp_path, monkeypatch):
    # 2026-12-07 검토: 지표에 있는 '기록 뒤 바뀐 글', '구성마다 다른 사례 묶음' 확인이 A2·(나)에는 없었고,
    # (나)의 '로컬 모델만' 행은 점수 파일에 없는 글을 분모에서 뺐음
    from eval import a2

    out = tmp_path / "t1"
    cases = write_t1_folder(out, {})
    rows = [json.loads(x) for x in (out / "records.jsonl").read_text(encoding="utf-8").splitlines()]
    rows = [r for r in rows if not (r["run"] == 2 and r["system"] == "C" and r["case"] == "n2")]
    (out / "records.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    monkeypatch.setattr(a2, "changed_texts", lambda d, s, warnings=None: ["n1"])
    score = {"prob": {"s1": 0.9}, "threshold": 0.5, "seconds": [0.5], "calls": [1]}  # n1·n2는 점수 없음
    res = a2.run(out, NoLocal(), cases=cases, claude_score=score)
    assert any("바뀐 사례 1건 (n1)" in w for w in res["warnings"])
    assert any("2회차: 구성마다 사례 묶음이 다름" in w for w in res["warnings"])
    only = res["claude_score"]["only"]
    assert (only["TP"], only["FP"], only["TN"]) == (1, 0, 2)  # 점수 없는 n1·n2도 '사기 아님'으로 셈
    assert sorted(res["claude_score"]["failed"]) == ["n1", "n2"]
    assert "**경고:**" in a2.table([res])


def test_a2_rule_uses_text_the_agent_saw(tmp_path):
    # 2026-12-07 검토: T2 잡알리오의 A2를 기관 이름을 지운 글(model_text)의 확률로 셌음. 서비스는 이름이 든 글을 봄
    from eval import a2

    out = tmp_path / "t2"
    out.mkdir()
    (out / "run.json").write_text(json.dumps({"set": "t2", "fake": False}), encoding="utf-8")
    gold = {"jobalio:1": {"scam": False}}
    (out / "gold.json").write_text(json.dumps(gold), encoding="utf-8")
    rows = [{"run": 1, "system": s, "case": "jobalio:1", "level": "낮음", "factors": [{"name": "회사 정보 숨김"}],
             "counts": {"claude": 1}, "elapsed_s": 1.0} for s in ("B", "C")]
    (out / "records.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    class Local:
        threshold = 0.5

        def prob(self, text):
            return 0.9 if "공단" not in text else 0.1  # 기관 이름을 지운 글만 의심

    cases = [{"id": "jobalio:1", "text": "○○공단 채용 공고 재택", "model_text": "채용 공고 재택", "inputs": {}}]
    res = a2.run(out, Local(), cases=cases)
    assert res["runs"][0]["changed"] == []  # 에이전트가 본 글(이름 있음)로는 올리지 않음
    assert res["local"]["kcelectra"]["FP"] == 1  # '로컬 모델만'은 학습 모양의 글
    assert res["service_text_differs"] == ["jobalio:1"]
    assert (out / "a2" / "prob_service.json").exists()


def test_local_seconds_reports_text_length():
    from eval import a2

    class Local:
        def prob(self, text):
            return 0.5

    cases = [{"id": str(i), "text": "가" * (10 * (i + 1)), "inputs": {}} for i in range(40)]
    got = a2.local_seconds(Local(), cases, n=4)
    assert got["n"] == 4 and got["chars_max"] > got["chars_median"] > 10  # 앞 4건이 아니라 고르게


def test_claude_score_threshold_from_other_prompt_is_refused(tmp_path, monkeypatch):
    # 2026-12-07 검토: 질문 문장이나 모델을 바꿔도 옛 문장으로 정한 기준값을 그대로 붙였음
    from eval import claude_score as CS

    score_dir = tmp_path / "claude-score"
    score_dir.mkdir()
    out = tmp_path / "t1"
    (out / "a2").mkdir(parents=True)
    pm = CS.prompt_mark()
    (out / "a2" / "prob_claude.json").write_text(json.dumps({"s1": {"prob": 0.9, "mark": "x", "prompt": pm, "s": 1,
                                                                    "calls": 1}}), encoding="utf-8")
    (score_dir / "threshold.json").write_text(json.dumps({"threshold": 0.7}), encoding="utf-8")
    assert CS.load(out, score_dir)["threshold"] == 0.7  # 'prompt'가 없는 12/7 기준값은 지금 문장으로 봄
    (score_dir / "threshold.json").write_text(json.dumps({"threshold": 0.7, "prompt": "옛 문장"}), encoding="utf-8")
    with pytest.raises(SystemExit, match="기준값"):
        CS.load(out, score_dir)
    (score_dir / "threshold.json").write_text(json.dumps({"threshold": 0.7, "prompt": pm}), encoding="utf-8")
    (out / "a2" / "prob_claude.json").write_text(json.dumps({"s1": {"prob": 0.9, "mark": "x", "prompt": "옛", "s": 1,
                                                                    "calls": 1}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="다른 질문 문장"):
        CS.load(out, score_dir)


# ── 2026-12-07 세 번째 검토 ──


def test_a2_score_threshold_just_above_an_integer_score(tmp_path):
    # (나)의 기준값 0.720000001을 표에 '0.72'로만 적어, 0.72를 받은 글이 올라가지 않는 것이 보이지 않았음
    from eval import a2

    assert a2.tie_point(0.720000001) == 0.72 and a2.tie_point(0.72) is None and a2.tie_point(0.7351) is None
    assert a2.threshold_label(0.720000001) == "0.72 초과 (정수 점수라 73 이상)"
    out = tmp_path / "t1"
    cases = write_t1_folder(out, {})
    score = {"prob": {"s1": 0.9, "n1": 0.72, "n2": None}, "threshold": 0.720000001, "seconds": [0.5], "calls": [1]}
    res = a2.run(out, NoLocal(), cases=cases, claude_score=score)
    assert res["runs"][0]["changed_score"] == [["s1", True, "낮음"]]
    assert res["runs"][0]["changed_score_tie"] == [["n1", False, "낮음"], ["s1", True, "낮음"]]
    text = a2.table([res])
    assert "기준값 0.72 초과 (정수 점수라 73 이상)" in text
    assert "참고: (나)를 0.72 이상으로 보면 (0.72를 받은 글도 올림, 저장된 점수로 다시 셈): 올린 사기 1건, 새 오경보 1건 (n1)" in text


def test_a2_decision_skips_limited_and_warned_folders():
    from eval import a2

    good = [a2_result("t2", 0, 0, 56, 88), a2_result("hard", 0, 1, 17, 18), a2_result("t1", 0, 0, 35, 35, runs=3)]
    assert a2.decide(good).startswith("최종 구성을 A2로")
    limited = [*good[:2], {**good[2], "limit": 5}]
    assert a2.decide(limited) == ("판단하지 않음: 빠진 시험 T1 시나리오 (참고) (채택 규칙의 세 조건이 모두 있어야 함. "
                                  "앞 몇 건만 돈 폴더는 쓰지 않음: T1 시나리오 (참고))")
    warned = [{**good[0], "warnings": ["1회차: 구성마다 사례 묶음이 다름"]}, *good[1:]]
    assert a2.decide(warned).startswith("판단하지 않음: 경고가 있는 시험 T2")


def test_changed_texts_warns_when_texts_cannot_be_read(tmp_path, monkeypatch):
    from eval import a2

    (tmp_path / "case_text.json").write_text(json.dumps({"x1": "m"}), encoding="utf-8")

    def broken(set_):
        raise SystemExit("hard_eval.jsonl 없음")

    monkeypatch.setattr(a2, "cases_for", broken)
    warnings = []
    assert M.changed_texts(tmp_path, "hard", warnings) == [] and "확인하지 못함 (hard_eval.jsonl 없음)" in warnings[0]
    with pytest.raises(SystemExit):  # 경고를 받을 곳이 없으면 멈춤 (말없이 '바뀐 글 없음'으로 보지 않음)
        M.changed_texts(tmp_path, "hard")
    assert M.changed_texts(tmp_path, "t3") == []  # A2가 다루지 않는 묶음은 견주지 않음


def test_decision_with_different_case_sets_uses_common_cases():
    # 구성마다 사례가 다르면 KeyError로 멈췄음
    records = []
    for run in (1, 2, 3):
        records += [rec("B", c, "낮음", run) for c in GOLD]
        records += [rec("B-fixed", c, "낮음", run) for c in GOLD if c != "n2"]  # n2가 빠짐
        records += [rec("A", c, "주의" if c == "s1" else "낮음", run) for c in GOLD]
    runs = M.by_run(records)
    out = M.decision(runs, GOLD, {c: 0.9 for c in GOLD}, 0.5)
    assert out["runs"][1]["extra_scam"] == 1 and out["runs"][1]["total"] == 3
    assert "모두에 있는 사례로만" in M.case_sets_warning(runs)


def test_timing_refuses_to_overwrite_another_model(tmp_path):
    from eval import run as R

    (tmp_path / "timing.json").write_text(json.dumps({"over_40s": {"A": 0}, "cases": 5}), encoding="utf-8")

    class Model:
        fingerprint = "abc"
        threshold = 0.5

    with pytest.raises(SystemExit, match="다른 모델로 잰 시간"):
        R.run_timing([], tmp_path, FakeClaude(), Model())
    R.run_timing([], tmp_path, FakeClaude(), Model(), force=True)
    saved = json.loads((tmp_path / "timing.json").read_text(encoding="utf-8"))
    assert saved["fingerprint"] == "abc" and saved["at"]
    R.run_timing([], tmp_path, FakeClaude(), Model())  # 같은 모델이면 다시 잼


def test_b_claude_report(tmp_path):
    # B (에이전트 + Claude 판정 보조, 2026-12-07): 실측 기록과 12/6 기록 + 이번 Claude 확률을 함께 셈
    from eval import b_claude as BC

    hid = [{"name": "회사 정보 숨김"}]
    gold = {"s1": {"scam": True}, "s2": {"scam": True}, "n1": {"scam": False}}
    base, new = tmp_path / "base", tmp_path / "new"
    (base / "a2").mkdir(parents=True)
    new.mkdir()
    marks = json.dumps({k: "m" for k in gold})
    for d in (base, new):
        (d / "case_text.json").write_text(marks, encoding="utf-8")
    old = [{"run": 1, "system": "B", "case": "s1", "level": "낮음", "factors": hid, "elapsed_s": 3.0},
           {"run": 1, "system": "B", "case": "s2", "level": "높음", "factors": [], "elapsed_s": 5.0},
           {"run": 1, "system": "B", "case": "n1", "level": "낮음", "factors": hid, "elapsed_s": 2.0}]
    old += [{**r, "system": "C", "level": "주의", "elapsed_s": 10.0} for r in old]
    (base / "records.jsonl").write_text("\n".join(json.dumps(r) for r in old), encoding="utf-8")
    (base / "a2" / "a2.json").write_text(json.dumps({"threshold": 0.9, "local_s": {"s": 0.1}}), encoding="utf-8")
    (base / "a2" / "prob_service.json").write_text(json.dumps({"s1": 0.99, "s2": 0.99, "n1": 0.01}),
                                                   encoding="utf-8")
    (new / "run.json").write_text(json.dumps({"set": "t2", "claude_threshold": 0.72}), encoding="utf-8")
    (new / "gold.json").write_text(json.dumps(gold), encoding="utf-8")
    rows = [{"system": "B", "case": "s1", "level": "주의", "level_rules": "낮음", "claude_raised": True,
             "claude_prob": 0.9, "elapsed_s": 4.0, "counts": {"claude": 2}, "call_s": {"analyze": 3.5, "score": 1.0}},
            {"system": "B", "case": "s2", "level": "높음", "level_rules": "높음", "claude_raised": False,
             "claude_prob": 0.95, "elapsed_s": 6.0, "counts": {"claude": 2}, "call_s": {"analyze": 5.5, "score": 1.2}},
            {"system": "B", "case": "n1", "level": "낮음", "level_rules": "낮음", "claude_raised": False,
             "claude_prob": 0.1, "elapsed_s": 3.0, "counts": {"claude": 3}, "call_s": {"analyze": 2.5, "score": 2.8}}]
    (new / "records.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

    out = BC.report(new, base)
    m, s, ref = out["measured"], out["same_records"], out["reference"]
    assert (m["B"]["TP"], m["B"]["FP"]) == (2, 0) and m["B_rules_only_same_run"]["TP"] == 1
    assert m["raised"] == {"scam": 1, "normal": []} and m["claude_calls_per_case"] == round(7 / 3, 3)
    assert m["score_slower_than_analysis"] == 1 and m["time"]["median"] == 4.0
    assert s["B_claude"]["TP"] == 2 and s["A2_kcelectra"]["TP"] == 2 and s["rules_only"]["TP"] == 1
    assert ref["C"]["FP"] == 1 and ref["A2_time"]["median"] == 3.1 and out["texts_changed_since_base"] == []
    md = (new / "report.md").read_text(encoding="utf-8")
    assert "B: 에이전트 + Claude 판정 보조 (실측)" in md
    assert "(주 벤치마크, 실제 데이터)" in md and "사기 2건은 Law&Order" in md and "정상 1건은 잡알리오" in md
    # 같은 실행의 A2: 이번 기록에 KcELECTRA 확률. s1은 이번 기록에 '회사 정보 숨김'이 없어 올리지 않음
    assert m["A2_same_run"]["TP"] == 1 and m["A2_same_run_differs_from_B"] == ["s1"]


def test_score_floor_matches_service_comparison():
    from eval.b_claude import score_floor

    # 서비스는 점수/100을 기준값과 견줌: 0.720000001이면 72점(0.72)은 못 넘고 73점부터
    assert [score_floor(t) for t in (0.720000001, 0.72, 0.73, 0.0, 1.000000001)] == [73, 72, 73, 0, 101]


def test_signal_only_report(tmp_path, monkeypatch):
    # 의미 분석 구성요소만 (2026-12-07): 같은 글, 각자의 기준값, AUROC·시간. 로컬 모델과 Claude
    from agent.models import CLAUDE_MODEL
    from eval import claude_score as CS
    from eval import signal as SG

    folder = tmp_path / "t2"
    (folder / "a2").mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"set": "t2"}), encoding="utf-8")
    gold = {"s1": {"scam": True}, "s2": {"scam": True}, "n1": {"scam": False}, "n2": {"scam": False}}
    (folder / "gold.json").write_text(json.dumps(gold), encoding="utf-8")
    items = [("s1", "사기 하나"), ("s2", "사기 둘"), ("n1", "정상 하나"), ("n2", "정상 둘")]
    monkeypatch.setattr(CS, "folder_items", lambda d: items)

    class Local:
        threshold = 0.5

        def prob(self, text):
            return {"사기 하나": 0.9, "사기 둘": 0.4, "정상 하나": 0.6, "정상 둘": 0.1}[text]

    score_dir = tmp_path / "claude-score"
    score_dir.mkdir()
    load = CS.load
    monkeypatch.setattr(CS, "load", lambda d: load(d, score_dir))
    pm = CS.prompt_mark()
    (score_dir / "threshold.json").write_text(json.dumps({"threshold": 0.720000001, "prompt": pm}), encoding="utf-8")
    probs = {"s1": 0.95, "s2": 0.72, "n1": 0.1, "n2": None}
    (folder / "a2" / "prob_claude.json").write_text(json.dumps(
        {k: {"prob": v, "mark": "m", "prompt": pm, "s": 1.0, "calls": 2 if v is None else 1} for k, v in probs.items()}),
        encoding="utf-8")
    out = SG.run([folder], tmp_path / "out", local=Local())
    rows = out["sets"][0]["rows"]
    assert set(rows) == {"local", "claude"} and out["claude_model"] == CLAUDE_MODEL
    assert (rows["local"]["TP"], rows["local"]["FP"], rows["local"]["auroc"]) == (1, 1, 0.75)
    # 72점(0.72)은 기준값 0.720000001을 못 넘음, 답 못 한 글은 사기 아님으로 셈
    claude = rows["claude"]
    assert (claude["TP"], claude["FN"], claude["FP"]) == (1, 1, 0) and claude["failed"] == ["n2"]
    assert claude["auroc"] == 1.0 and claude["calls_per_text"] == 1.25 and claude["missed"] == ["s2"]
    md = (tmp_path / "out" / "signal.md").read_text(encoding="utf-8")
    assert "0.72 (73점 이상)" in md and "학습 데이터와 같은 출처" in md and "OpenAI" not in md
    # Claude 점수가 없는 폴더는 '아직 없음'
    (folder / "a2" / "prob_claude.json").unlink()
    assert "absent" in SG.run([folder], tmp_path / "out2", local=Local())["sets"][0]["rows"]["claude"]


def test_a2_table_names_the_model_that_ran():
    # 2026-12-08: Gemma로 돈 폴더도 'C: Claude만'으로 보였음 → run.json의 llm으로 C 행과 묶음 이름에 적음
    from eval.a2 import llm_label

    assert llm_label({}) == "Claude" and llm_label({"llm": ""}) == "Claude"
    assert llm_label({"llm": "gemma:gemma4:e2b-it-qat"}) == "Gemma 4 gemma4:e2b-it-qat"
    assert llm_label({"llm": "gpt:gpt-5.4-mini"}) == "GPT gpt-5.4-mini"
    assert llm_label({"llm": "gemma:gemma4:e4b-it-qat", "temperature": 0.0}) == "Gemma 4 gemma4:e4b-it-qat (온도 0)"


def test_b_claude_report_base_default():
    # 같은 기록 비교의 기준 폴더 기본값은 README의 T2 폴더
    from eval import b_claude as BC
    from eval.run import OUT_DIR

    assert BC.parser().parse_args(["report", "x"]).base == OUT_DIR / "t2"
    assert BC.parser().parse_args(["report", "x", "--base", "y"]).base.name == "y"


def test_usage_examples_use_readme_folders():
    # 사용 예시·안내문은 README의 결과 폴더(eval/out/t1·t2·hard…)와 명세를 가리킴 (날짜 폴더, 없어진 README 절이 아님)
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    files = [*root.glob("eval/*.py"), *root.glob("train/*.py"), *root.glob("train/*.sh")]
    assert files
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"eval/out/20\d\d-", text), f.name
        assert "README '학습'" not in text, f.name
