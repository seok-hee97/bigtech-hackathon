"""1단계: 이름표 개수와 결과 형식 (구현 상세 명세 10장)."""

import pytest
from pydantic import ValidationError

from agent import state as S
from agent.models import EXAMPLES


def test_name_counts():
    assert len(S.ScamType) == 7
    assert len(S.Situation) == 6
    assert len(S.Level) == 4
    assert len(S.FACTORS) == 21
    grades = [g for g, _ in S.FACTORS.values()]
    assert grades.count(S.Grade.STRONG) == 9
    assert grades.count(S.Grade.MEDIUM) == 9
    assert grades.count(S.Grade.WEAK) == 3
    assert len(S.CLAUDE_FACTORS) == 12
    assert len(S.CODE_FACTORS) == 2
    assert len(S.TEXT_FACTORS) == 14
    assert len(S.TOOL_FACTORS) == 7
    assert len(S.CELLS) == 15 and len(set(S.CELLS)) == 15  # 2026-12-06: '추가 확인 사항: 회사 정보 없음'을 더함
    assert len(S.NOTES) == 2


def test_names_use_one_middle_dot():
    names = [*S.FACTORS, *S.CELLS, *S.NOTES]
    for enum in (S.ScamType, S.Situation, S.Sent, S.Reason, S.Handed):
        names += [e.value for e in enum]
    for name in names:
        assert "ㆍ" not in name and "・" not in name, name
    assert S.normalize_dot("통장ㆍ카드・유심") == "통장·카드·유심"


def test_question_ids_cover_types():
    assert set(S.QUESTION_ID) == set(S.ScamType)
    assert len(set(S.QUESTION_ID.values())) == 7


def test_action_order_lists():
    assert set(S.FIXED_ORDER) == set(S.ACTIONS) - {"finish"}
    assert S.EMERGENCY_ORDER[0] == S.Situation.ABROAD
    assert S.Situation.CONTACT_ONLY not in S.EMERGENCY_ORDER


# ── 상황 ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "value",
    [
        {"name": "연락만 받음"},
        {"name": "개인정보를 보냄", "sent": ["인증번호·앱 설치"]},
        {"name": "돈을 보냄", "reason": "일·수익"},
        {"name": "통장·카드·유심을 넘김", "handed": ["통장·카드", "유심·휴대폰"]},
        {"name": "수거·전달 일을 함"},
        {"name": "해외에 있음"},
    ],
)
def test_situation_ok(value):
    assert S.SituationIn.model_validate(value).name == value["name"]


@pytest.mark.parametrize(
    "value",
    [
        {"name": "개인정보를 보냄"},  # 보낸 것이 빠짐
        {"name": "돈을 보냄"},  # 이유가 빠짐
        {"name": "통장·카드·유심을 넘김", "handed": []},
        {"name": "연락만 받음", "sent": ["계좌번호"]},  # 다른 상황의 값
        {"name": "돈을 보냄", "reason": "몰라요"},  # 목록에 없는 값
        {"name": "협박을 받음"},  # 없는 상황
        {"name": "해외에 있음", "country": "캄보디아"},  # 없는 키
    ],
)
def test_situation_rejects(value):
    with pytest.raises(ValidationError):
        S.SituationIn.model_validate(value)


def test_check_situations():
    one = S.SituationIn(name="연락만 받음")
    money = S.SituationIn(name="돈을 보냄", reason="일·수익")
    S.check_situations([money, S.SituationIn(name="해외에 있음")])
    for bad in ([], [one, money], [money, money]):
        with pytest.raises(ValueError):
            S.check_situations(bad)


# ── 결과 형식 ─────────────────────────────────────────────


def test_analysis_examples_parse():
    for example in EXAMPLES.values():
        parsed = S.Analysis.model_validate(example["analysis"])
        assert parsed.model_dump(mode="json") == example["analysis"]


@pytest.mark.parametrize(
    "change",
    [
        {"유형": "보이스피싱"},  # 목록에 없는 유형
        {"위험요소": [{"이름": "너무 높은 보수", "근거": "x"}]},  # 코드가 정하는 요소
        {"위험요소": [{"이름": "메신저로만 연락"}]},  # 근거 빠짐
        {"보수": {"금액": 1, "단위": "분", "하루시간": None, "단순업무": True, "근거": "x"}},
        {"덤": 1},  # 없는 키
    ],
)
def test_analysis_rejects(change):
    value = {**EXAMPLES["tune_example_1"]["analysis"], **change}
    with pytest.raises(ValidationError):
        S.Analysis.model_validate(value)


def test_analysis_missing_key():
    value = dict(EXAMPLES["tune_example_1"]["analysis"])
    del value["회사"]
    with pytest.raises(ValidationError):
        S.Analysis.model_validate(value)


def test_action_model():
    Action = S.action_model(["ask_user", "finish"])
    assert Action.model_validate({"행동": "ask_user", "이유": "r"}).행동 == "ask_user"
    with pytest.raises(ValidationError):
        Action.model_validate({"행동": "check_url", "이유": "r"})
    with pytest.raises(ValidationError):
        Action.model_validate({"행동": "finish"})
    with pytest.raises(ValueError):
        S.action_model(["check_bank"])


def test_web_summary():
    ok = EXAMPLES["tune_example_2"]["search"]
    assert S.WebSummary.model_validate(ok).공식도메인 == ["oo.co.kr"]
    with pytest.raises(ValidationError):
        S.WebSummary.model_validate({**ok, "회사찾음": "아마"})
    with pytest.raises(ValidationError):
        S.WebSummary.model_validate({k: v for k, v in ok.items() if k != "출처"})


def test_c_answer():
    ok = {
        "위험도": "주의",
        "유형": "선입금",
        "위험요소": [{"이름": "너무 높은 보수", "근거": "x"}],  # C는 14개에서 고름
        "대응": [{"할일": "a", "연락처": "112", "근거": "b"}],
    }
    assert S.CAnswer.model_validate(ok).위험도 == "주의"
    with pytest.raises(ValidationError):
        S.CAnswer.model_validate({**ok, "위험도": "확인 부족"})
    with pytest.raises(ValidationError):
        S.CAnswer.model_validate({**ok, "위험요소": [{"이름": "피싱 주소", "근거": "x"}]})


def test_inputs():
    assert S.Inputs().links == []
    with pytest.raises(ValidationError):
        S.Inputs.model_validate({"phone": "010"})


def test_reducers():
    assert S._add_counts({"claude": 1}, {"claude": 2, "lookups": 1}) == {"claude": 3, "lookups": 1}
    assert S._merge({"a": 1}, {"b": 2}) == {"a": 1, "b": 2}


@pytest.mark.parametrize("text", ["ㅤ" * 12, "​" * 30, "﻿ ⁠ᅟᅠﾠ"])
def test_invisible_only_text_is_empty(text):
    # 보이지 않는 글자(폭 없는 공백, BOM, 한글 채움 글자)만 넣은 글은 빈 글 (전에는 통과해 '낮음'이 나왔음)
    with pytest.raises(ValueError, match="받은 글을 넣어 주세요"):
        S.check_text(text)


def test_invisible_characters_do_not_count_toward_length():
    with pytest.raises(ValueError, match="너무 짧습니다"):
        S.check_text("​안​녕​하​세​요")  # 보이는 글자 5개
    assert S.check_text("​안녕하세요 고수익 알바 모집합니다") and S.visible_len("a​bㅤ c") == 3
