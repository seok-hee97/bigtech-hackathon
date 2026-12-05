"""1단계: 이름표, 결과 형식 7개, State (기획서 부록 A.5)."""

import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import ValidationError

from agent import state as S

# ── 이름표 ──


def test_signal_names():
    names = [s.name for s in S.SIGNALS]
    assert len(names) == 14 == len(set(names))
    assert S.GEMMA_SIGNALS == ("겁주기·비밀", "개인정보·인증번호", "돈 보내기", "앱 설치", "계좌·카드 넘김")
    assert (len(S.CODE_SIGNALS), len(S.ANSWER_SIGNALS)) == (5, 4)


def test_signal_groups_match_a3():
    group = {g: {s.name for s in S.SIGNALS if s.group == g} for g in ("속임", "요구", "보통", "최소 70점")}
    assert group["속임"] == {"겁주기·비밀"}
    assert group["요구"] == {"개인정보·인증번호", "돈 보내기", "앱 설치", "계좌·카드 넘김", "답: 요구받음"}
    assert group["보통"] == set(S.CODE_SIGNALS) | {"답: 결제 안 함", "답: 주문 없음"}
    assert group["최소 70점"] == {"답: 본인 아님"}


def test_question_ids_and_call_who():
    assert set(S.QUESTION_IDS) == set(S.TYPES) | {S.UNKNOWN_TYPE}
    assert len(set(S.QUESTION_IDS.values())) == 6
    assert S.QUESTION_IDS["불법 대출"] == "q_loan"  # 부록 B.5의 예
    assert set(S.CALL_WHO_TYPE.values()) <= set(S.TYPES) | {S.UNKNOWN_TYPE}


def test_mask_token():
    assert S.MASK_TOKEN.findall("[전화1] [링크2] [이름10]") == [("전화", "1"), ("링크", "2"), ("이름", "10")]


# ── 결과 형식: 맞는 예는 읽고 틀린 예는 거름 ──

SIGNALS_OK = {name: {"답": "없음", "근거": ""} for name in S.GEMMA_SIGNALS}
SIGNALS_OK["계좌·카드 넘김"] = {"답": "있음", "근거": "통장과 체크카드를 퀵으로 보내 주세요"}  # 4.2의 예


def without(d, key):
    return {k: v for k, v in d.items() if k != key}


ACTION = S.action_model(("check_url", "ask_user", "finish"))  # 4.1 예시의 '가능한 행동'

FINAL_OK = {
    "level": "높음",
    "score": 70,
    "score_parts": [{"rule": "지인 본인이 아님 → 최소 70점", "points": 70}],
    "types": ["지인 사칭"],
    "signals": {"앱 설치": {"present": True, "evidence": "이 링크로 앱 좀 깔아줘", "source": "Gemma"}},
    "guidance": {"texts": ["링크를 누르지 않기"]},
}

CASES = [
    # (형식, 맞는 예들, 틀린 예들)
    (
        S.TypeAnswer,
        [{"종류": "지인 사칭"}, {"종류": "해당 없음"}],
        [{"사기 종류": "지인 사칭"}, {"종류": "모름"}, {"종류": "스미싱"}, {}],
    ),
    (
        S.SignalAnswer,
        [SIGNALS_OK],
        [
            without(SIGNALS_OK, "앱 설치"),  # 신호 빠짐
            {**without(SIGNALS_OK, "겁주기·비밀"), "겁주기": {"답": "없음", "근거": ""}},  # 키 이름 틀림
            {**SIGNALS_OK, "앱 설치": {"답": "예", "근거": ""}},  # 보기에 없는 값
            {**SIGNALS_OK, "앱 설치": {"답": "없음"}},  # 근거 빠짐
            {**SIGNALS_OK, "기타": {"답": "없음", "근거": ""}},  # 모르는 키
        ],
    ),
    (
        ACTION,
        [{"행동": "ask_user", "이유": "본인 확인이 가장 확실함"}],  # 4.2의 예
        [
            {"행동": "check_phone", "이유": "고를 수 없는 행동"},
            {"행동": "ask_user"},
            {"행동": "ask_user", "이유": "  "},
            {"행동": "ask_user", "이유": "확인", "도구": "x"},
        ],
    ),
    (
        S.Review,
        [{"판단": "위험", "이유": "속임과 요구가 함께 있음"}, {"판단": "모름", "이유": "근거 부족"}],
        [{"판단": "안전", "이유": "x"}, {"판단": "위험"}],
    ),
    (
        S.UserAnswer,
        [{"q_loan": "모르겠음"}, {}],  # 부록 B.5의 예, 건너뜀
        [{"q_x": "예"}, {"q_loan": ""}],
    ),
    (
        S.ToolResult,
        [{"[링크1]": "피싱 주소", "[전화1]": "070·해외 번호"}, {}],
        [{"[링크1]": "070·해외 번호"}, {"링크1": "피싱 주소"}, {"[계좌1]": "피싱 주소"}],
    ),
    (
        S.FinalResult,
        [FINAL_OK],
        [{**FINAL_OK, "level": "위험"}, {**FINAL_OK, "score": 120}, without(FINAL_OK, "guidance")],
    ),
]


@pytest.mark.parametrize("model, good, bad", CASES, ids=lambda x: getattr(x, "__name__", ""))
def test_result_formats(model, good, bad):
    for data in good:
        model.model_validate(data)
    for data in bad:
        with pytest.raises(ValidationError):
            model.model_validate(data)


def test_signal_answer_clears_evidence_when_absent():
    data = {**SIGNALS_OK, "앱 설치": {"답": "없음", "근거": "지어낸 근거"}}
    answer = S.signal_dict(S.SignalAnswer.model_validate(data))
    assert answer["앱 설치"].근거 == ""
    assert answer["계좌·카드 넘김"].답 == "있음"


def test_signal_labels_for_training():
    # 부록 C.1 공개 통화: 표시된 신호만, 근거 없이
    model = S.signal_answer_model(("겁주기·비밀", "개인정보·인증번호"), evidence=False)
    model.model_validate({"겁주기·비밀": "있음", "개인정보·인증번호": "없음"})
    with pytest.raises(ValidationError):
        model.model_validate({"겁주기·비밀": {"답": "있음", "근거": ""}, "개인정보·인증번호": "없음"})
    with pytest.raises(ValueError):
        S.signal_answer_model(("메신저로 옮기게 함",))


def test_signal_answer_json_schema_for_ollama():
    schema = S.json_schema(S.SignalAnswer)
    assert "$ref" not in json.dumps(schema)
    assert list(schema["properties"]) == list(S.GEMMA_SIGNALS)
    assert schema["required"] == list(S.GEMMA_SIGNALS)
    assert schema["additionalProperties"] is False


def test_action_reason_is_one_line():
    action = ACTION(행동="finish", 이유="첫 줄\n둘째 줄")
    assert action.이유 == "첫 줄"
    assert len(ACTION(행동="finish", 이유="가" * 300).이유) == 100
    with pytest.raises(ValueError):
        S.action_model(())
    with pytest.raises(ValueError):
        S.action_model(("hack",))


# ── State: LangGraph에서 쌓이고, 질문에서 멈췄다 이어도 남음 ──


def test_state_in_langgraph():
    def judge(state):
        return {
            "signals": {"앱 설치": S.Signal(present=True, evidence="이 링크로 앱 좀 깔아줘", source="Gemma")},
            "done": [S.Step(action="check_url", reason="링크 확인", result="[링크1]: 목록에 없음", score_before=69, score_after=69)],
            "results": {"[링크1]": "목록에 없음"},
            "notes": ["메모 1"],
        }

    def ask(state):
        answer = interrupt("q_friend")
        return {
            "answers": {"q_friend": answer},
            "signals": {"답: 본인 아님": S.Signal(present=True, source="사용자 답")},
            "done": [S.Step(action="ask_user", reason="본인 확인", result=answer, score_before=69, score_after=70)],
        }

    graph = StateGraph(S.State)
    graph.add_node("judge", judge)
    graph.add_node("ask", ask)
    graph.add_edge(START, "judge")
    graph.add_edge("judge", "ask")
    graph.add_edge("ask", END)
    app = graph.compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "test"}}

    app.invoke({"situation": "받기만 함", "sms_masked": "엄마 나 폰 액정 깨져서 임시폰이야."}, config)
    out = app.invoke(Command(resume="본인이 아님"), config)

    assert [step.action for step in out["done"]] == ["check_url", "ask_user"]
    assert set(out["signals"]) == {"앱 설치", "답: 본인 아님"}
    assert isinstance(out["signals"]["앱 설치"], S.Signal)
    assert out["answers"] == {"q_friend": "본인이 아님"}
    assert out["results"] == {"[링크1]": "목록에 없음"}
    assert out["notes"] == ["메모 1"]
    assert (S.tool_count(out["done"]), S.ask_count(out["done"])) == (1, 1)
