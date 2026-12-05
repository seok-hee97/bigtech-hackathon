"""모델 부르기: KcELECTRA, Gemma, Claude.

.env의 FAKE_MODELS에 든 모델은 정해진 답을 돌려주는 가짜를 씁니다 (기획서 부록 D 1단계).
진짜 모델은 담당 단계에서 아래 Protocol과 같은 함수 이름으로 채웁니다:
KcELECTRA 5단계, Gemma 6단계, Claude 7단계.
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from dotenv import load_dotenv
from pydantic import BaseModel

from agent.state import GEMMA_SIGNALS, NOT_SCAM, Review, TypeAnswer, action_model, signal_answer_model

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"  # 어디서 실행해도 프로젝트의 .env를 읽음
MODEL_NAMES = ("kcelectra", "gemma", "claude")
READY_STEP = {"kcelectra": "5단계", "gemma": "6단계", "claude": "7단계"}
CHOOSE_MODES = ("claude", "fixed")


class KcElectra(Protocol):
    threshold: float  # 조정 쪽에서 정상의 0.5%만 의심하는 값

    def prob(self, text: str) -> float:
        """가린 문자의 사기 확률 (0~1)."""


class Gemma(Protocol):
    def ask_type(self, text: str) -> TypeAnswer:
        """질문 1 (prompts.type_prompt)."""

    def ask_signals(self, text: str, signals=GEMMA_SIGNALS, evidence: bool = True) -> BaseModel:
        """질문 2 (prompts.signal_prompt). 답 모양은 state.signal_answer_model(signals, evidence)."""


class Claude(Protocol):
    def choose(self, summary: str, allowed) -> BaseModel:
        """행동 고르기. 답 모양은 state.action_model(allowed)."""

    def review(self, summary: str) -> Review:
        """다시 보기 (요약에서 '지금 상태'를 뺀 것)."""


# ── 가짜 모델 ───────────────────────────────────────────

# 가짜 모델이 아는 글 (가린 뒤). 기획서 4.1 예시와 부록 C.1의 통화 예입니다.
EXAMPLE_SMS = "엄마 나 폰 액정 깨져서 임시폰이야. 이 링크로 앱 좀 깔아줘 [링크1]"
EXAMPLE_CALL = "본인 명의 통장이 사건에 쓰였습니다. 수사 중이라 주변에 말씀하시면 안 됩니다."

FAKE_THRESHOLD = 0.9
DEFAULT_PROB = 0.10


def _key(text: str) -> str:
    return " ".join(text.split())


FAKE_PROB = {_key(EXAMPLE_SMS): 0.58}
FAKE_TYPE = {_key(EXAMPLE_SMS): "지인 사칭"}
FAKE_SIGNALS = {  # 신호 이름 → 근거 (원문 그대로)
    _key(EXAMPLE_SMS): {"앱 설치": "이 링크로 앱 좀 깔아줘"},
    _key(EXAMPLE_CALL): {"겁주기·비밀": "수사 중이라 주변에 말씀하시면 안 됩니다."},
}


class FakeKcElectra:
    threshold = FAKE_THRESHOLD

    def prob(self, text: str) -> float:
        return FAKE_PROB.get(_key(text), DEFAULT_PROB)


class FakeGemma:
    def ask_type(self, text: str) -> TypeAnswer:
        return TypeAnswer(종류=FAKE_TYPE.get(_key(text), NOT_SCAM))

    def ask_signals(self, text: str, signals=GEMMA_SIGNALS, evidence: bool = True) -> BaseModel:
        found = FAKE_SIGNALS.get(_key(text), {})
        data = {}
        for name in signals:
            label = "있음" if name in found else "없음"
            data[name] = {"답": label, "근거": found.get(name, "")} if evidence else label
        return signal_answer_model(signals, evidence).model_validate(data)


class FakeClaude:
    def choose(self, summary: str, allowed) -> BaseModel:
        model = action_model(allowed)
        if "ask_user" in allowed:
            return model(행동="ask_user", 이유="본인 확인이 가장 확실함")
        first = next((a for a in allowed if a != "finish"), "finish")
        return model(행동=first, 이유="가짜 모델: 목록의 첫 행동")

    def review(self, summary: str) -> Review:
        return Review(판단="모름", 이유="가짜 모델이라 판단하지 않음")


# ── 불러오기 ───────────────────────────────────────────


@dataclass
class Models:
    kcelectra: KcElectra
    gemma: Gemma
    claude: Claude


def fake_models(value: str | None = None) -> set[str]:
    """가짜로 쓸 모델. value가 없으면 .env의 FAKE_MODELS를 읽습니다 (비우면 모두 진짜)."""
    if value is None:
        load_dotenv(ENV_FILE)
        value = os.getenv("FAKE_MODELS", "")
    names = {x.strip().lower() for x in value.split(",") if x.strip()}
    unknown = names - set(MODEL_NAMES)
    if unknown:
        raise ValueError(f"FAKE_MODELS에 모르는 모델이 있습니다: {sorted(unknown)} (쓸 수 있는 것: {MODEL_NAMES})")
    return names


def choose_mode(value: str | None = None) -> str:
    """행동 고르기 방식: claude 또는 fixed (정해진 순서: 링크 → 번호 → 질문)."""
    if value is None:
        load_dotenv(ENV_FILE)
        value = os.getenv("CHOOSE_MODE", "claude")
    value = value.strip().lower()
    if value not in CHOOSE_MODES:
        raise ValueError(f"CHOOSE_MODE는 {CHOOSE_MODES} 중 하나입니다: {value}")
    return value


def load_models(fake: set[str] | None = None) -> Models:
    """모델 3개를 불러옵니다. fake가 없으면 .env의 FAKE_MODELS를 따릅니다."""
    fake = fake_models() if fake is None else fake_models(",".join(fake))
    fakes = {"kcelectra": FakeKcElectra, "gemma": FakeGemma, "claude": FakeClaude}

    def pick(name: str):
        if name in fake:
            return fakes[name]()
        raise NotImplementedError(
            f"진짜 {name} 모델은 {READY_STEP[name]}에서 만듭니다. 지금은 .env의 FAKE_MODELS에 {name}을 넣으세요."
        )

    return Models(kcelectra=pick("kcelectra"), gemma=pick("gemma"), claude=pick("claude"))
