"""1단계: Claude 시스템 문장 (기획서 D 1단계, 부록 C.1)."""

from agent import prompts
from agent.state import CLAUDE_FACTORS, TEXT_FACTORS, ScamType


def test_analysis_system_has_all_names():
    for t in ScamType:
        assert t.value in prompts.ANALYSIS_SYSTEM
    for name in CLAUDE_FACTORS:
        assert f"- {name}:" in prompts.ANALYSIS_SYSTEM
    for name in ("너무 높은 보수", "회사 정보 숨김"):  # 코드가 정하는 것은 분석에서 묻지 않음
        assert f"- {name}:" not in prompts.ANALYSIS_SYSTEM


def test_injection_rule_everywhere():
    for text in (prompts.ANALYSIS_SYSTEM, prompts.CHOOSE_SYSTEM, prompts.SEARCH_SYSTEM, prompts.SUMMARY_SYSTEM,
                 prompts.TRANSCRIBE_SYSTEM):
        assert prompts.INJECTION_RULE in text
    assert "<받은글>{text}</받은글>" in prompts.BASELINE_TEMPLATE


def test_baseline_lists_14_factors():
    for name in TEXT_FACTORS:
        assert f"- {name}:" in prompts.BASELINE_FACTORS
    # 유형도 A·B의 분석 문장과 같은 정의를 줌 (부록 C.1)
    for t, meaning in prompts.TYPE_DEFINITIONS.items():
        assert f"- {t.value}: {meaning}" in prompts.BASELINE_TYPES
        assert f"- {t.value}: {meaning}" in prompts.ANALYSIS_SYSTEM


def test_choose_system_names_actions():
    for action in ("check_company", "check_url", "check_overseas", "search_web", "ask_user", "finish"):
        assert action in prompts.CHOOSE_SYSTEM
