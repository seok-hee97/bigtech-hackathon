"""4단계: 위험 요소와 위험도 (기획서 부록 A.2·A.3, 구현 상세 명세 5장)."""

import pytest

from agent import score as S
from agent.models import EXAMPLES, FakeClaude
from agent.nodes import Nodes
from agent.privacy import mask

EX1, EX2 = EXAMPLES["tune_example_1"], EXAMPLES["tune_example_2"]


def F(name, source="글", grade=None):
    return S.factor(name, source, "근거", grade=grade)


def level(*factors, failed=False):
    return S.decide(S.merge(list(factors)), failed)


# ── 위험도 (A.3의 줄마다) ────────────────────────────────


def test_strong_is_high():
    assert level(F("현금 수거·전달"))[1] == "높음"


def test_three_points_high():
    pts, lv, reason = level(F("면접·계약 없음"), F("부업 알선·물품 구매"), F("해외 비용 지원"))
    assert (pts, lv) == (3.0, "높음") and len(reason) == 3


def test_two_points_caution():
    assert level(F("면접·계약 없음"), F("해외 비용 지원"))[:2] == (2.0, "주의")


def test_under_two_low():
    assert level(F("면접·계약 없음"), F("메신저로만 연락"))[:2] == (1.5, "낮음")


def test_weak_only_never_caution():
    assert level(F("메신저로만 연락"), F("회사 실체 확인 안 됨", "도구"))[:2] == (1.0, "낮음")


def test_low_and_failed_is_unsure():
    assert level(F("메신저로만 연락"), failed=True)[1] == "확인 부족"
    assert level(F("면접·계약 없음"), F("해외 비용 지원"), failed=True)[1] == "주의"
    assert level(F("돈 먼저 요구"), failed=True)[1] == "높음"


def test_reason_lists_strong_only():
    assert level(F("현금 수거·전달"), F("메신저로만 연락"))[2] == ["현금 수거·전달"]


# ── 합치기 ───────────────────────────────────────────────


def test_merge_same_factor_once():
    merged = S.merge(
        [S.factor("회사 실체 확인 안 됨", "도구", "a", tool="check_company")],
        [S.factor("회사 실체 확인 안 됨", "도구", "b", grade="보통", tool="check_company")],
        [S.factor("인증번호·앱 설치 요구", "상황", "c")],
        [S.factor("인증번호·앱 설치 요구", "답", "d")],
    )
    assert merged["회사 실체 확인 안 됨"]["grade"] == "보통"
    assert merged["회사 실체 확인 안 됨"]["evidence"] == ["a", "b"]
    assert merged["회사 실체 확인 안 됨"]["tools"] == ["check_company"]
    assert merged["인증번호·앱 설치 요구"]["sources"] == ["상황", "답"]
    assert S.decide(merged, False)[0] == 1.0


# ── 보수 ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "amount, unit, hours, expected",
    [
        (40000, "시간", None, 40000),
        (150000, "일", 3, 50000),
        (160000, "일", None, 20000),
        (400000, "주", None, 10000),
        (1000000, "주", 2, 100000),
        (2090000, "월", None, 10000),
        (3000000, "월", 1, 3000000 / 22),
        (25080000, "연", None, 25080000 / 12 / 209),
        (50000, "건", None, None),
    ],
)
def test_hourly_units(amount, unit, hours, expected):
    assert S.hourly(amount, unit, hours) == pytest.approx(expected) if expected else S.hourly(amount, unit, hours) is None


def _pay(amount=3000000, unit="월", hours=1, simple=True, evidence="하루 1시간 월 300만 원"):
    return {"금액": amount, "단위": unit, "하루시간": hours, "단순업무": simple, "근거": evidence}


def test_pay_one_hour_month():
    f = S.pay_factor(_pay(), "재택 알바, 하루 1시간 월 300만 원 보장")
    assert f["name"] == "너무 높은 보수" and f["sources"] == ["코드"]
    assert f["detail"] == "시간당 136,364원, 최저임금의 13.2배"


def test_pay_not_simple_or_low_or_unsupported():
    text = "하루 1시간 월 300만 원"
    assert S.pay_factor(_pay(simple=False), text) is None
    assert S.pay_factor(_pay(amount=2500000, hours=8), "하루 1시간 월 300만 원") is None  # 시간당 약 14,205원
    assert S.pay_factor(_pay(evidence="월 500만 원 보장"), text) is None  # 근거가 글에 없음
    assert S.pay_factor(None, text) is None


def test_pay_check_off():
    analysis = {**EX1["analysis"], "위험요소": []}
    found, _ = S.text_factors(analysis, EX1["masked"], {"company": "○○물류"}, pay_check=False)
    assert "너무 높은 보수" not in {f["name"] for f in found}


# ── 근거 확인 ────────────────────────────────────────────


def test_evidence_spacing_and_punctuation_pass():
    text = "카톡 [메신저1]로 연락 주세요."
    assert S.evidence_ok("카톡[메신저1]로  연락주세요", text)
    assert S.evidence_ok("카톡 「메신저1」로 연락 주세요!", text)


def test_fabricated_evidence_rejected():
    analysis = {**EX2["analysis"], "위험요소": [{"이름": "인증번호·앱 설치 요구", "근거": "앱을 설치하고 인증번호를 보내세요"}]}
    found, rejected = S.text_factors(analysis, EX2["masked"], {})
    assert "인증번호·앱 설치 요구" not in {f["name"] for f in found}
    assert rejected == [{"name": "인증번호·앱 설치 요구", "evidence": "앱을 설치하고 인증번호를 보내세요"}]
    assert S.evidence_ok("", EX2["masked"]) is False


# ── 회사 정보 숨김 ───────────────────────────────────────


@pytest.mark.parametrize(
    "companies, text, inputs, expected",
    [
        ([], "재택 부업 하실 분 카톡 [메신저1]", {}, True),
        (["○○마켓"], "재택 부업", {}, False),
        ([], "재택 부업", {"company": "○○마켓"}, False),
        ([], "사업자 [사업자1] 재택 부업", {}, False),
        ([], "재택 부업", {"biz_no": "[사업자1]"}, False),
        ([], "근무지 [주소1] 재택 부업", {}, False),
    ],
)
def test_hidden_company(companies, text, inputs, expected):
    analysis = {"유형": "모름", "위험요소": [], "회사": companies, "국가": "", "지역": "", "보수": None}
    found, _ = S.text_factors(analysis, text, inputs)
    assert ("회사 정보 숨김" in {f["name"] for f in found}) is expected


def test_failed_analysis_has_no_text_factors():
    assert S.text_factors(None, "재택 부업", {}) == ([], [])


# ── 상황과 답 ────────────────────────────────────────────


def test_situation_factors():
    names = [f["name"] for f in S.situation_factors([
        {"name": "개인정보를 보냄", "sent": ["신분증·주민번호", "인증번호·앱 설치"]},
        {"name": "돈을 보냄", "reason": "일·수익"},
        {"name": "통장·카드·유심을 넘김", "handed": ["통장·카드", "유심·휴대폰"]},
        {"name": "수거·전달 일을 함"},
        {"name": "해외에 있음"},
    ])]
    assert names == ["인증번호·앱 설치 요구", "돈 먼저 요구", "통장·카드 요구", "유심·휴대폰 요구", "현금 수거·전달"]
    assert S.situation_factors([{"name": "돈을 보냄", "reason": "대출·수사기관·가족 사칭 등"}]) == []
    assert S.situation_factors([{"name": "개인정보를 보냄", "sent": ["신분증·주민번호"]}]) == []


def test_answer_factors():
    found = S.answer_factors(EX2["answers"])
    assert [(f["name"], f["evidence"][0]) for f in found] == [
        ("인증번호·앱 설치 요구", "질문 q_fake: 링크에서 앱 설치·인증번호를 요구받음"),
        ("지원하지 않은 회사의 연락", "질문 q_fake: 이 회사에 지원한 적 없음"),
    ]
    assert S.answer_factors({"q_side": ["모르겠음"], "q_courier": []}) == []


# ── 조사 결과 (명세 5.5의 줄마다) ────────────────────────


def env(result):
    return {"result": result}


TEXT2, INPUTS0 = EX2["masked"], {"links": []}
TARGETS2 = {"hosts": {"[링크1]": "oo-recruit-hr.com"}, "biz_nos": []}


def tools(results, targets=TARGETS2, text=TEXT2, inputs=INPUTS0):
    found, notes = S.tool_factors({k: env(v) for k, v in results.items()}, targets, text, inputs)
    return {f["name"]: f for f in found}, notes


def url(**kw):
    base = {"도메인": "oo-recruit-hr.com", "종류": "보통", "KISA": "없음", "등록일": "2026-11-26", "등록일수": 9}
    return {"check_url": {"[링크1]": {**base, **kw}}}


def test_phishing_url():
    found, _ = tools(url(KISA="적중"))
    assert found["피싱 주소"]["grade"] == "강" and found["피싱 주소"]["tools"] == ["check_url"]


def test_new_domain_only_for_normal_links():
    found, _ = tools(url())
    assert found["새로 만든 도메인"]["evidence"] == ["[링크1: oo-recruit-hr.com] 등록 9일 전 (RDAP)"]
    assert "새로 만든 도메인" not in tools(url(등록일수=200))[0]
    assert "새로 만든 도메인" not in tools(url(종류="짧은 주소", 등록일="따지지 않음", 등록일수=None))[0]
    assert "새로 만든 도메인" not in tools(url(등록일="모름", 등록일수=None))[0]


@pytest.mark.parametrize("nts, name, grade", [
    ("폐업", "폐업·휴업 사업자", "강"),
    ("휴업", "폐업·휴업 사업자", "강"),
    ("국세청에 없음", "회사 실체 확인 안 됨", "보통"),
])
def test_nts(nts, name, grade):
    found, _ = tools({"check_company": {"국세청": nts, "국민연금": "없음"}}, targets={"biz_nos": ["[사업자1]"]})
    assert found[name]["grade"] == grade


NOT_FOUND = {"회사찾음": "없음", "공식도메인": [], "공식공고": "모름", "사기보도": [], "출처": []}


def test_company_not_found_needs_both_tools():
    only_company = {"check_company": {"국세청": "사업자번호 없음", "국민연금": "없음"}}
    assert "회사 실체 확인 안 됨" not in tools(only_company)[0]
    both = {**only_company, "search_web": NOT_FOUND}
    f = tools(both)[0]["회사 실체 확인 안 됨"]
    assert f["grade"] == "약함" and f["tools"] == ["check_company", "search_web"]
    with_biz = tools(both, targets={**TARGETS2, "biz_nos": ["[사업자1]"]})[0]
    assert "회사 실체 확인 안 됨" not in with_biz
    nps_found = {**both, "check_company": {"국세청": "사업자번호 없음",
                 "국민연금": {"같은이름": 1, "사업장": [], "조회": "api"}}}
    assert "회사 실체 확인 안 됨" not in tools(nps_found)[0]


def web(**kw):
    return {"search_web": {"회사찾음": "있음", "공식도메인": ["oo.co.kr"], "공식공고": "모름", "사기보도": [], "출처": [], **kw}}


def test_official_domain_mismatch():
    f = tools(web())[0]["공식과 다른 주소"]
    assert f["evidence"] == ["[링크1: oo-recruit-hr.com]의 도메인 ≠ 공식 도메인 oo.co.kr (웹 검색으로 추정)"]


def test_official_domain_rules():
    assert "공식과 다른 주소" not in tools(web(공식도메인=[]))[0]
    same = {"hosts": {"[링크1]": "recruit.oo.co.kr"}, "biz_nos": []}
    assert "공식과 다른 주소" not in tools(web(), targets=same, text="[링크1: recruit.oo.co.kr]")[0]
    for host in ("bit.ly", "saramin.co.kr"):
        t = {"hosts": {"[링크1]": host}, "biz_nos": []}
        assert "공식과 다른 주소" not in tools(web(), targets=t, text=f"[링크1: {host}]")[0]
    # 따로 넣은 링크도 비교 (check_url을 기다리지 않음)
    found = tools(web(), targets={"biz_nos": []}, text="합격 안내", inputs={"links": ["[링크1: oo-jobs.kr]"]})[0]
    assert "공식과 다른 주소" in found


def test_scam_report():
    f = tools(web(사기보도=["https://news.example.com/1"]))[0]["사기 보도"]
    assert f["grade"] == "보통" and "https://news.example.com/1" in f["evidence"][0]


def test_travel_alert():
    whole = {"check_overseas": {"국가": "○국", "단계": 4, "범위": "전체", "작성일": ""}}
    part = {"check_overseas": {"국가": "캄보디아", "단계": 3, "범위": "일부", "작성일": "2026-07-09"}}
    low = {"check_overseas": {"국가": "태국", "단계": 2, "범위": "일부", "작성일": ""}}
    fail = {"check_overseas": {"국가": "x", "단계": "조회 실패", "범위": "", "작성일": ""}}
    assert tools(whole)[0]["여행경보 3단계 이상"]["grade"] == "강"
    found, notes = tools(part)
    assert found["여행경보 3단계 이상"]["grade"] == "보통" and notes == [S.TRAVEL_NOTE]
    assert tools(low)[0] == {} and tools(fail)[0] == {}


def test_failed():
    assert S.failed(None, {})
    assert not S.failed({"유형": "모름"}, {})
    assert S.failed({}, {"check_company": env({"국세청": "계속", "국민연금": "조회 실패"})})
    assert S.failed({}, {"check_url": env({"[링크1]": {"등록일": "조회 실패"}})})
    assert not S.failed({}, {"check_url": env({"[링크1]": {"등록일": "모름", "등록일수": None}})})


# ── 예시 1·2 (노드로 처음부터) ───────────────────────────


def run_until_score(example):
    nodes = Nodes(FakeClaude())
    state = {"raw_text": example["text"], "inputs": example["inputs"], "situations": example["situations"],
             "mode": "B", "results": {}, "answers": {}, "notes": []}
    for step in (nodes.intake, nodes.mask, nodes.analyze, nodes.verify, nodes.score):
        state.update(step(state, {}))
    return state


def test_example_1_low_before_question():
    state = run_until_score(EX1)
    assert state["masked_text"] == EX1["masked"]
    assert state["score"] == 1.5 and state["level"] == "낮음"
    assert set(state["factors"]) == {"메신저로만 연락", "너무 높은 보수"}
    assert state["factors"]["너무 높은 보수"]["detail"] == "시간당 50,000원, 최저임금의 4.8배"
    assert state["targets"]["companies"] == ["○○물류"]
    assert state["done"] == [{"action": "analyze", "reason": "", "level_before": None, "level_after": "낮음"}]


def test_example_1_answer_makes_high():
    state = run_until_score(EX1)
    state["answers"] = {"q_courier": EX1["answers"]["q_courier"]}
    factors, _, _ = S.all_factors(state)
    pts, lv, reason = S.decide(factors, False)
    assert lv == "높음" and reason == ["현금 수거·전달"]
    assert factors["현금 수거·전달"]["sources"] == ["답"]


def test_example_2_zero_points():
    state = run_until_score(EX2)
    assert state["score"] == 0 and state["level"] == "낮음" and state["factors"] == {}
    assert state["targets"]["companies"] == ["○○전자"] and state["targets"]["links"] == ["[링크1]"]


def test_example_2_steps():
    state = run_until_score(EX2)
    fixed = EX2["fixed_results"]
    state["results"] = {"search_web": env(fixed["search_web"])}
    assert S.decide(S.all_factors(state)[0], False)[:2] == (1.0, "낮음")
    state["results"]["check_url"] = env(fixed["check_url"])
    assert S.decide(S.all_factors(state)[0], False)[:2] == (2.0, "주의")
    state["answers"] = {"q_fake": EX2["answers"]["q_fake"]}
    assert S.decide(S.all_factors(state)[0], False)[1] == "높음"


def test_intake_rejects_bad_text():
    nodes = Nodes(FakeClaude())
    # "알바 구함 연락 줘요"는 띄어쓰기를 빼면 8자 (기획서 4.1 분기 1)
    for text in ("", "짧은 글", "알바 구함 연락 줘요", "가" * 4001):
        with pytest.raises(ValueError):
            nodes.intake({"raw_text": text, "situations": [{"name": "연락만 받음"}]}, {})
    with pytest.raises(ValueError, match="링크 모양"):  # 전화번호가 [링크1: …]로 Claude에 가지 않게
        nodes.intake({"raw_text": "재택 부업 하루 1시간 카톡 문의", "inputs": {"links": ["010-1234-5678"]}}, {})
    ok = nodes.intake({"raw_text": "재택 부업 하루 1시간 카톡 문의",
                       "inputs": {"links": ["oo-recruit.com/apply", "http://1.2.3.4/a"]}}, {})
    assert ok["inputs"]["links"] == ["oo-recruit.com/apply", "http://1.2.3.4/a"]


def test_analysis_failure_is_unsure():
    nodes = Nodes(FakeClaude(fail=("analyze",)))
    state = {"raw_text": "재택 부업 하루 1시간 카톡 문의", "situations": [{"name": "연락만 받음"}], "results": {}, "notes": []}
    for step in (nodes.intake, nodes.mask, nodes.analyze):
        state.update(step(state, {}))
    assert state["analysis"] is None and state["notes"] == ["분석 실패 (가짜 실패)"]
    state.update(nodes.verify(state, {}))
    state.update(nodes.score(state, {}))
    assert state["level"] == "확인 부족"


def test_mask_matches_example():
    assert mask(EX2["text"])["masked_text"] == EX2["masked"]


def test_evidence_span_ignores_spacing_like_evidence_ok():
    from agent.score import evidence_ok, evidence_span

    text = "안녕하세요.\n교육비 30만원 입금 후, 업무 시작합니다"
    ev = "교육비 30만 원 입금 후 업무 시작"
    assert evidence_ok(ev, text)
    start, end = evidence_span(text, ev)
    assert text[start:end] == "교육비 30만원 입금 후, 업무 시작"  # 통과한 근거는 화면에서도 색칠됨
    assert evidence_span(text, "없는 문장") is None and evidence_span(text, "") is None


def test_travel_alert_whole_country_below_top():
    # 기획서 A.2: 나라 전체가 3단계 이상이면 강. 일부 지역만 4단계여도 (2026-12-06 검토)
    mixed = {"check_overseas": {"국가": "○국", "단계": 4, "범위": "일부", "전체단계": 3, "작성일": ""}}
    found, notes = tools(mixed)
    assert found["여행경보 3단계 이상"]["grade"] == "강" and notes == []
    assert "나라 전체 3단계" in found["여행경보 3단계 이상"]["evidence"][0]
    low = {"check_overseas": {"국가": "○국", "단계": 3, "범위": "일부", "전체단계": 2, "작성일": ""}}
    found, notes = tools(low)
    assert found["여행경보 3단계 이상"]["grade"] == "보통" and notes == [S.TRAVEL_NOTE]


# ── A2: 로컬 모델이 '낮음'을 '주의'로 (기획서 6.2 'A2', 2026-12-07) ──


@pytest.mark.parametrize("level, names, prob, threshold, want", [
    ("낮음", {"회사 정보 숨김"}, 0.99, 0.98, "주의"),
    ("낮음", {"회사 정보 숨김", "메신저로만 연락"}, 0.98, 0.98, "주의"),  # 기준값과 같으면 올림 (eval과 같은 '이상')
    ("낮음", {"회사 정보 숨김"}, 0.97, 0.98, "낮음"),  # 기준값 아래
    ("낮음", {"메신저로만 연락"}, 0.99, 0.98, "낮음"),  # 회사 정보가 있음
    ("확인 부족", {"회사 정보 숨김"}, 0.99, 0.98, "확인 부족"),  # 확인 부족은 그대로
    ("주의", {"회사 정보 숨김"}, 0.99, 0.98, "주의"),
    ("높음", {"회사 정보 숨김"}, 0.99, 0.98, "높음"),
    ("낮음", {"회사 정보 숨김"}, None, 0.98, "낮음"),  # 확률 없음 (B 기록)
    ("낮음", {"회사 정보 숨김"}, 0.99, None, "낮음"),  # 기준값 없음
    (None, {"회사 정보 숨김"}, 0.99, 0.98, None),  # C가 답하지 못함
])
def test_local_floor(level, names, prob, threshold, want):
    assert S.local_floor(level, names, prob, threshold) == want


def test_local_floor_reads_state_factor_dict():
    factors = {"회사 정보 숨김": {"grade": "약함"}}
    assert S.local_floor("낮음", factors, 0.9, 0.5) == "주의"
