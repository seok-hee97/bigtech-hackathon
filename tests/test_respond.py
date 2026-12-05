"""6단계: 대응 고르기 (기획서 부록 A.6, 구현 상세 명세 8장)."""

from agent import rules
from agent.nodes import build_guidance, unchecked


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
    assert {c["id"] for c in first["contacts"]} == {"mofa_consular", "kh_embassy"}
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
