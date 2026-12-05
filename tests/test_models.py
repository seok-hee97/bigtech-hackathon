"""1단계: 가짜 모델과 설정 (부록 D)."""

import pytest

from agent import models as M
from agent.state import GEMMA_SIGNALS, signal_dict

ALL_FAKE = {"kcelectra", "gemma", "claude"}


def test_fake_models_setting(monkeypatch):
    assert M.fake_models("kcelectra, Gemma") == {"kcelectra", "gemma"}
    assert M.fake_models("") == set()
    with pytest.raises(ValueError):
        M.fake_models("gpt")
    monkeypatch.setenv("FAKE_MODELS", "claude")
    assert M.fake_models() == {"claude"}


def test_choose_mode_setting():
    assert M.choose_mode("Claude") == "claude"
    assert M.choose_mode("fixed") == "fixed"
    with pytest.raises(ValueError):
        M.choose_mode("정해진 순서")


def test_judge_4_1_example():
    models = M.load_models(ALL_FAKE)
    prob = models.kcelectra.prob(M.EXAMPLE_SMS)
    assert prob == 0.58 and prob < models.kcelectra.threshold  # 기준보다 낮음
    assert models.gemma.ask_type(M.EXAMPLE_SMS).종류 == "지인 사칭"
    signals = signal_dict(models.gemma.ask_signals(M.EXAMPLE_SMS))
    assert [name for name, item in signals.items() if item.답 == "있음"] == ["앱 설치"]
    assert signals["앱 설치"].근거 in M.EXAMPLE_SMS  # 근거는 원문에 그대로 있음


def test_spacing_does_not_change_answer():
    models = M.load_models(ALL_FAKE)
    assert models.kcelectra.prob("엄마 나  폰 액정 깨져서\n임시폰이야. 이 링크로 앱 좀 깔아줘 [링크1]") == 0.58


def test_unknown_text_gets_default():
    models = M.load_models(ALL_FAKE)
    assert models.kcelectra.prob("주문하신 상품이 오늘 도착합니다") == M.DEFAULT_PROB
    assert models.gemma.ask_type("주문하신 상품이 오늘 도착합니다").종류 == "해당 없음"
    signals = signal_dict(models.gemma.ask_signals("주문하신 상품이 오늘 도착합니다"))
    assert set(signals) == set(GEMMA_SIGNALS)
    assert all(item.답 == "없음" for item in signals.values())


def test_call_example():
    models = M.load_models(ALL_FAKE)
    signals = signal_dict(models.gemma.ask_signals(M.EXAMPLE_CALL))
    assert signals["겁주기·비밀"].답 == "있음"
    assert signals["겁주기·비밀"].근거 in M.EXAMPLE_CALL
    labels = signal_dict(models.gemma.ask_signals(M.EXAMPLE_CALL, ("겁주기·비밀",), evidence=False))
    assert labels == {"겁주기·비밀": "있음"}


def test_fake_claude():
    claude = M.load_models(ALL_FAKE).claude
    assert claude.choose("요약", ("check_url", "ask_user", "finish")).행동 == "ask_user"  # 4.1 예시
    assert claude.choose("요약", ("check_url", "finish")).행동 == "check_url"
    assert claude.choose("요약", ("finish",)).행동 == "finish"
    assert claude.review("요약").판단 == "모름"
