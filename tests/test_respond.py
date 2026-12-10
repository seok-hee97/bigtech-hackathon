"""6단계: 대응 고르기 (기획서 부록 A.6, 구현 상세 명세 8장)."""

from agent import rules
from agent.nodes import build_guidance, first_steps, unchecked


def cells(rows):
    return list(dict.fromkeys(r["cell"] for r in rows))


def test_emergency_order():
    rows = build_guidance(
        [{"name": "개인정보를 보냄", "sent": ["계좌번호"]}, {"name": "해외에 있음"}, {"name": "수거·전달 일을 함"}],
        "높음", "해외 고수익 취업", [],
    )
    assert cells(rows) == [
        "긴급: 해외에 있음", "긴급: 수거·전달 일을 함", "긴급: 개인정보를 보냄",
        "거래 중단 및 검증: 공통", "거래 중단 및 검증: 해외 고수익 취업",
    ]


def test_money_reason_rows():
    work = build_guidance([{"name": "돈을 보냄", "reason": "일·수익"}], "높음", "부업·팀미션", [])
    assert cells(work)[0] == "긴급: 돈을 보냄 (일·수익)"
    assert "긴급: 돈을 보냄 (대출·수사기관·가족 사칭 등)" not in cells(work)
    fake = build_guidance([{"name": "돈을 보냄", "reason": "대출·수사기관·가족 사칭 등"}], "주의", "모름", [])
    assert cells(fake)[0] == "긴급: 돈을 보냄 (대출·수사기관·가족 사칭 등)"
    unknown = build_guidance([{"name": "돈을 보냄", "reason": "모르겠음"}], "높음", "선입금", [])
    assert cells(unknown)[:3] == [
        "안내: 돈을 보낸 이유 모름", "긴급: 돈을 보냄 (일·수익)", "긴급: 돈을 보냄 (대출·수사기관·가족 사칭 등)"]


def test_sent_info_rows_by_what_was_sent():
    rows = build_guidance([{"name": "개인정보를 보냄", "sent": ["신분증·주민번호"]}], "높음", "모름", [])
    sent_rows = [r for r in rows if r["cell"] == "긴급: 개인정보를 보냄"]
    steps = [r["step"] for r in sent_rows]
    assert any("신분증 분실 신고" in s for s in steps)
    assert not any("112에 신고" in s for s in steps)  # 인증번호·앱 설치의 줄은 빠짐
    every = [r for r in rules.guide()["긴급: 개인정보를 보냄"] if not r["sent"]]
    assert len(sent_rows) == len(every) + 1


def test_low_with_damage_shows_prevention_note_and_extra_check():
    rows = build_guidance([{"name": "개인정보를 보냄", "sent": ["신분증·주민번호"]}], "낮음", "모름",
                          ["링크 확인"])
    assert cells(rows) == ["안내: 낮음의 예방 조치", "긴급: 개인정보를 보냄", "추가 확인 사항"]
    assert rows[-1]["step"] == "확인하지 못한 것: 링크 확인"


def test_low_with_money_sent_has_no_prevention_note():
    # 지급정지 3영업일 같은 급한 일에는 '꼭 하지 않아도 되는' 안내를 붙이지 않음
    rows = build_guidance([{"name": "돈을 보냄", "reason": "대출·수사기관·가족 사칭 등"},
                           {"name": "개인정보를 보냄", "sent": ["신분증·주민번호"]}], "낮음", "모름", [])
    assert "안내: 낮음의 예방 조치" not in cells(rows)


def test_unsure_contact_only():
    rows = build_guidance([{"name": "연락만 받음"}], "확인 부족", "모름", ["국민연금 (조회 실패)"])
    assert cells(rows) == ["추가 확인 사항"]
    assert rows[-1]["step"] == "확인하지 못한 것: 국민연금 (조회 실패)"


def test_unknown_type_only_common():
    assert cells(build_guidance([{"name": "연락만 받음"}], "주의", "모름", [])) == ["거래 중단 및 검증: 공통"]


def test_rows_carry_contacts_and_sources():
    rows = build_guidance([{"name": "해외에 있음"}], "높음", "해외 고수익 취업", [])
    first = rows[0]
    assert {c["id"] for c in first["contacts"]} == {"mofa_consular"}
    assert first["sources"] and first["sources"][0]["url"].startswith("https://")


def test_unchecked_lists_open_and_failed():
    state = {
        "analysis": {"유형": "모름"},
        "targets": {"companies": ["○○"], "links": ["[링크1]"], "biz_nos": [], "country": ""},
        "done": [{"action": "analyze"}, {"action": "check_company"}],
        "results": {"check_company": {"result": {"국세청": "사업자번호 없음", "국민연금": "조회 실패"}}},
    }
    assert unchecked(state, "fixed") == ["링크 확인", "웹 검색", "질문", "국민연금 (조회 실패)"]
    assert unchecked({**state, "analysis": None}, "off")[0] == "글 분석 (실패)"


def test_embassy_row_only_for_that_country():
    # 캄보디아 대사관 번호는 근무 국가가 캄보디아일 때만 (다른 나라에서 틀린 연락처가 되지 않게)
    def steps(country):
        rows = build_guidance([{"name": "해외에 있음"}], "높음", "해외 고수익 취업", [], country)
        return [r["step"] for r in rows if r["cell"] == "긴급: 해외에 있음"]
    assert any("+855-92-555-235" in s for s in steps("캄보디아"))
    assert any("+855-92-555-235" in s for s in steps("KH"))
    assert any("+855-14-349-305" in s for s in steps("KH"))  # 한-캄 공동 전담반 (사기·감금)
    for other in ("라오스", "미얀마", "", "없는 나라"):
        assert not any("+855" in s for s in steps(other)), other
        assert any("+82-2-3210-0404" in s for s in steps(other))


def test_courier_reduction_keeps_legal_condition():
    rows = build_guidance([{"name": "수거·전달 일을 함"}], "높음", "현금 수거·전달", [])
    step = next(r["step"] for r in rows if "감경" in r["step"])
    assert step.startswith("통신사기피해환급법·범죄수익은닉법 위반으로 처벌될 때")


def test_first_steps_take_the_first_row_of_each_cell():
    # 결과 화면 맨 위의 '먼저 할 일' (2026-12-06 화면 검토): 급한 칸부터 칸마다 첫 줄, 3개까지
    rows = build_guidance([{"name": "수거·전달 일을 함"}], "높음", "현금 수거·전달", [])
    steps, note = first_steps(rows)
    assert [r["cell"] for r in steps] == ["긴급: 수거·전달 일을 함", "긴급: 수거·전달 일을 함",
                                          "거래 중단 및 검증: 공통", "거래 중단 및 검증: 현금 수거·전달"]
    # 긴급 칸의 첫 줄에 연락처가 없으면 연락처가 있는 첫 줄(112 신고)도 (2026-12-06 코드 검토)
    assert steps[0]["step"] == "바로 멈추기" and "112" in steps[1]["step"] and note == ""
    money = first_steps(build_guidance([{"name": "돈을 보냄", "reason": "일·수익"}], "높음", "선입금", []))[0]
    assert [r["step"] for r in money][:2] == ["추가 입금을 멈추기", next(
        r["step"] for r in money if "거래정지" in r["step"])]
    # 첫 줄에 연락처가 있으면 그 줄만 (사칭으로 돈을 보냄: 지급정지 요청이 첫 줄)
    imp = first_steps(build_guidance([{"name": "돈을 보냄", "reason": "대출·수사기관·가족 사칭 등"}], "높음", "모름", []))[0]
    assert [r["cell"] for r in imp].count("긴급: 돈을 보냄 (대출·수사기관·가족 사칭 등)") == 1
    # 낮음 + 정상 채용에서도 생기는 상황: 예방 조치 안내는 할 일이 아니라 따로, '확인하지 못한 것' 줄은 뺌
    low = build_guidance([{"name": "개인정보를 보냄", "sent": ["계좌번호"]}], "낮음", "모름", ["웹 검색 (조회 실패)"])
    steps, note = first_steps(low)
    assert note.startswith("아래 긴급 대응은 정상 채용으로 확인되면")
    assert all(not r["cell"].startswith("안내:") and not r["step"].startswith("확인하지 못한 것") for r in steps)
    assert first_steps([]) == ([], "")


def test_ask_back_only_when_low_and_no_company():
    # 회사 정보가 없는 첫 연락 (2026-12-06 검토: T2에서 B가 놓친 사기 글 대부분): 조사할 회사가 없으니 되물을 문장을 보임.
    # 주의 이상이면 '더 답하지 않기'가 먼저라 답장을 권하지 않음
    ask = "추가 확인 사항: 회사 정보 없음"
    rows = build_guidance([{"name": "연락만 받음"}], "낮음", "모름", [], no_company=True)
    assert cells(rows) == [ask, "추가 확인 사항"]
    assert any("근로기준법 제17조" == s["name"] for s in rows[0]["sources"])
    assert cells(build_guidance([{"name": "연락만 받음"}], "확인 부족", "모름", ["웹 검색"], no_company=True))[0] == ask
    assert ask not in cells(build_guidance([{"name": "연락만 받음"}], "주의", "모름", [], no_company=True))
    assert ask not in cells(build_guidance([{"name": "연락만 받음"}], "낮음", "모름", []))
    # 낮음 + 개인정보를 보냄: 긴급 칸이 먼저, 되묻기는 그 뒤
    sent = build_guidance([{"name": "개인정보를 보냄", "sent": ["계좌번호"]}], "낮음", "모름", [], no_company=True)
    assert cells(sent) == ["안내: 낮음의 예방 조치", "긴급: 개인정보를 보냄", ask, "추가 확인 사항"]
    assert rules.ask_back().startswith("안녕하세요") and "#" not in rules.ask_back()



def test_first_steps_add_a_report_line_when_high():
    # 2026-12-07 화면 검토: 예시 1의 높음에서 '먼저 할 일'에 신고 번호가 없었음 (할 일 전체에만)
    rows = build_guidance([{"name": "연락만 받음"}], "높음", "현금 수거·전달", [])
    high, _ = first_steps(rows, level="높음")
    assert any(c["id"] in ("police", "counterscam") for r in high for c in r["contacts"])
    plain, _ = first_steps(rows)
    assert len(plain) == len(high) - 1  # 위험도를 넘기지 않으면 그대로
    assert first_steps(rows, level="주의")[0] == plain  # 높음에서만 더함


def test_question_payload_by_qid():
    from agent.nodes import question_payload

    assert question_payload("모름", "q_courier")["qid"] == "q_courier"  # 예시 1의 정한 질문
    assert question_payload("모름")["qid"] == "q_unknown" and question_payload("모름", "없는질문")["qid"] == "q_unknown"
