"""1단계: Gemma 질문 1·2 문장 (부록 C.1)."""

import pytest

from agent import prompts as P
from agent.state import GEMMA_SIGNALS, NOT_SCAM, TYPES


def test_every_option_has_definition():
    assert list(P.TYPE_DEFINITIONS) == [*TYPES, NOT_SCAM]
    assert list(P.SIGNAL_DEFINITIONS) == list(GEMMA_SIGNALS)


def test_type_prompt():
    prompt = P.type_prompt("문자 글")
    assert prompt.startswith("[종류]")
    positions = [prompt.index(f"- {name}:") for name in (*TYPES, NOT_SCAM)]
    assert positions == sorted(positions)
    assert prompt.endswith("문자: 문자 글")


def test_signal_prompt_for_service():
    prompt = P.signal_prompt("통화 조각")
    assert prompt.startswith("[신호]")
    positions = [prompt.index(f"- {name}:") for name in GEMMA_SIGNALS]
    assert positions == sorted(positions)
    assert "근거: 예" in prompt
    assert prompt.endswith("글: 통화 조각")


def test_signal_prompt_for_public_calls():
    prompt = P.signal_prompt("통화 조각", ("겁주기·비밀", "개인정보·인증번호"), evidence=False)
    assert "근거: 아니요" in prompt
    assert "- 겁주기·비밀:" in prompt and "- 개인정보·인증번호:" in prompt
    assert all(f"- {name}:" not in prompt for name in ("돈 보내기", "앱 설치", "계좌·카드 넘김"))


def test_signal_prompt_rejects_other_signals():
    with pytest.raises(ValueError):
        P.signal_prompt("글", ("메신저로 옮기게 함",))
    with pytest.raises(ValueError):
        P.signal_prompt("글", ())


def test_same_input_same_prompt():
    assert P.type_prompt("가") == P.type_prompt("가")
    assert P.signal_prompt("가") == P.signal_prompt("가")
