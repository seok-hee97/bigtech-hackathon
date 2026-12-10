"""공통 약속: 이름표, State, 결과 형식.

기획서 부록 A.1(이름표), A.2(위험 요소), A.8(State와 결과 형식)과
docs/implementation_spec.md 1장·3장을 따릅니다. 모든 곳이 이 파일의 이름만 씁니다.
"""

from __future__ import annotations

import operator
import re
import unicodedata
from enum import StrEnum
from typing import Annotated, Literal, Optional, TypedDict

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator

# ── 이름표 ───────────────────────────────────────────────


class ScamType(StrEnum):
    SIDE = "부업·팀미션"
    FEE = "선입금"
    FAKE = "채용 사칭·정보 탈취"
    ACCOUNT = "명의 대여"
    COURIER = "현금 수거·전달"
    ABROAD = "해외 고수익 취업"
    UNKNOWN = "모름"


class Situation(StrEnum):
    CONTACT_ONLY = "연락만 받음"
    SENT_INFO = "개인정보를 보냄"
    SENT_MONEY = "돈을 보냄"
    HANDED = "통장·카드·유심을 넘김"
    COURIER = "수거·전달 일을 함"
    ABROAD = "해외에 있음"


class Sent(StrEnum):
    ID = "신분증·주민번호"
    ACCOUNT_NO = "계좌번호"
    CODE_APP = "인증번호·앱 설치"


class Reason(StrEnum):
    WORK = "일·수익"
    IMPERSONATION = "대출·수사기관·가족 사칭 등"
    UNKNOWN = "모르겠음"


class Handed(StrEnum):
    BANK = "통장·카드"
    SIM = "유심·휴대폰"


class Level(StrEnum):
    HIGH = "높음"
    CAUTION = "주의"
    LOW = "낮음"
    UNSURE = "확인 부족"


class Grade(StrEnum):
    STRONG = "강"
    MEDIUM = "보통"
    WEAK = "약함"


class Source(StrEnum):
    TEXT = "글"
    CODE = "코드"
    ANSWER = "답"
    SITUATION = "상황"
    TOOL = "도구"


ACTIONS = ("check_company", "check_url", "check_overseas", "search_web", "ask_user", "finish")
TOOLS = ("check_company", "check_url", "check_overseas", "search_web")
FIXED_ORDER = ("ask_user", "check_company", "search_web", "check_url", "check_overseas")
DETECTED_LEVELS = (Level.CAUTION, Level.HIGH)  # 시험에서 '사기'로 세는 위험도

QUESTION_ID = {
    ScamType.SIDE: "q_side",
    ScamType.FEE: "q_fee",
    ScamType.FAKE: "q_fake",
    ScamType.ACCOUNT: "q_account",
    ScamType.COURIER: "q_courier",
    ScamType.ABROAD: "q_abroad",
    ScamType.UNKNOWN: "q_unknown",
}

# ── 위험 요소 21개 (부록 A.2) ─────────────────────────────
# 이름 → (기본 갈래, 찾는 곳). rules/factors.csv와 같아야 합니다 (tests/test_rules.py).

FACTORS: dict[str, tuple[Grade, str]] = {
    # Claude가 근거 문장과 함께 찾는 12개
    "돈 먼저 요구": (Grade.STRONG, "claude"),
    "통장·카드 요구": (Grade.STRONG, "claude"),
    "유심·휴대폰 요구": (Grade.STRONG, "claude"),
    "현금 수거·전달": (Grade.STRONG, "claude"),
    "받은 돈 이체·환전": (Grade.STRONG, "claude"),
    "인증번호·앱 설치 요구": (Grade.STRONG, "claude"),
    "면접·계약 없음": (Grade.MEDIUM, "claude"),
    "채용 전 신분증·계좌번호 요구": (Grade.MEDIUM, "claude"),
    "부업 알선·물품 구매": (Grade.MEDIUM, "claude"),
    "해외 비용 지원": (Grade.MEDIUM, "claude"),
    "지원하지 않은 회사의 연락": (Grade.MEDIUM, "claude"),
    "메신저로만 연락": (Grade.WEAK, "claude"),
    # 코드가 글에서 정하는 2개
    "너무 높은 보수": (Grade.MEDIUM, "code"),
    "회사 정보 숨김": (Grade.WEAK, "code"),
    # 조사 도구가 찾는 7개
    "여행경보 3단계 이상": (Grade.STRONG, "check_overseas"),
    "피싱 주소": (Grade.STRONG, "check_url"),
    "폐업·휴업 사업자": (Grade.STRONG, "check_company"),
    "새로 만든 도메인": (Grade.MEDIUM, "check_url"),
    "공식과 다른 주소": (Grade.MEDIUM, "search_web"),
    "사기 보도": (Grade.MEDIUM, "search_web"),
    "회사 실체 확인 안 됨": (Grade.WEAK, "check_company|search_web"),
}

HIDDEN_COMPANY = "회사 정보 숨김"
# A2 (기획서 6.2, 2026-12-07): KcELECTRA를 쓰는 구성과, 로컬 모델이 '낮음'을 '주의'로 올렸을 때 화면의 이유
LOCAL_MODES = ("A", "A2")
LOCAL_REASON = "신고된 구직 스팸 문자와 비슷함 (로컬 모델 참고)"
# B (기획서 6.2 'B', 2026-12-07 팀 결정): A2의 로컬 모델 자리에 Claude의 '구직 사기 문자일 확률'. 같은 두 역할
# (기준값 이상이면 조사를 일찍 끝내지 못함, 끝난 뒤 '회사 정보 숨김'인 '낮음'을 '주의'로)과 화면의 이유
CLAUDE_MODES = ("B",)
CLAUDE_REASON = "구직 사기 문자일 가능성이 높음 (Claude 판단 참고)"

CLAUDE_FACTORS = tuple(n for n, (_, d) in FACTORS.items() if d == "claude")
CODE_FACTORS = tuple(n for n, (_, d) in FACTORS.items() if d == "code")
TEXT_FACTORS = CLAUDE_FACTORS + CODE_FACTORS  # 위험 요소 F1은 이 14개로 잼
TOOL_FACTORS = tuple(n for n in FACTORS if n not in TEXT_FACTORS)

# ── 대응 칸 15개 (명세 1.4) ──────────────────────────────

CELL_EXTRA = "추가 확인 사항"
# 낮음·확인 부족이고 '회사 정보 숨김'일 때 (A2가 그런 '낮음'을 '주의'로 올렸을 때도): 조사할 회사가 없으니 보낸 사람에게 되물어 받은 답으로 다시 확인
# (2026-12-06 검토: T2에서 B가 놓친 사기 44건은 대부분 회사 이름도 링크도 없는 첫 연락이라 조사할 것이 없었음)
CELL_ASK_BACK = "추가 확인 사항: 회사 정보 없음"
CELL_STOP_COMMON = "거래 중단 및 검증: 공통"
CELL_STOP_TYPE = {t: f"거래 중단 및 검증: {t}" for t in ScamType if t != ScamType.UNKNOWN}
CELL_MONEY = {
    Reason.WORK: "긴급: 돈을 보냄 (일·수익)",
    Reason.IMPERSONATION: "긴급: 돈을 보냄 (대출·수사기관·가족 사칭 등)",
}
CELL_EMERGENCY = {
    Situation.SENT_INFO: "긴급: 개인정보를 보냄",
    Situation.HANDED: "긴급: 통장·카드·유심을 넘김",
    Situation.COURIER: "긴급: 수거·전달 일을 함",
    Situation.ABROAD: "긴급: 해외에 있음",
}
CELLS = (
    (CELL_EXTRA, CELL_ASK_BACK, CELL_STOP_COMMON)
    + tuple(CELL_STOP_TYPE.values())
    + (CELL_EMERGENCY[Situation.SENT_INFO], *CELL_MONEY.values())
    + tuple(v for k, v in CELL_EMERGENCY.items() if k != Situation.SENT_INFO)
)
NOTE_MONEY_UNKNOWN = "안내: 돈을 보낸 이유 모름"
NOTE_LOW = "안내: 낮음의 예방 조치"
NOTES = (NOTE_MONEY_UNKNOWN, NOTE_LOW)

# 피해 상황의 긴급 대응 순서 (부록 A.6): 몸의 안전, 범죄 가담 멈추기, 명의, 돈, 정보
EMERGENCY_ORDER = (
    Situation.ABROAD,
    Situation.COURIER,
    Situation.HANDED,
    Situation.SENT_MONEY,
    Situation.SENT_INFO,
)


MIN_TEXT, MAX_TEXT = 10, 4000  # 분기 1 (부록 A.3 앞의 4.2)
SENDER_TAGS = re.compile(r"\[(?:Web발신|웹발신|국외발신|국제발신|해외발신)\]\s*", re.IGNORECASE)  # mask가 지우는 발신 표시
PRIVATE_USE = re.compile("[\ue000-\uf8ff]")  # mask가 자리 표시로 쓰는 영역. 사용자 글에 든 것은 먼저 지움


HANGUL_FILLERS = "\u115f\u1160\u3164\uffa0"  # 보이지 않는 한글 채움 글자


def visible_len(text: str) -> int:
    """띄어쓰기와 보이지 않는 글자(서식 문자 Cf: 폭 없는 공백 U+200B, BOM U+FEFF 등, 한글 채움 글자)를 뺀 글자 수."""
    return sum(1 for c in text if not c.isspace() and c not in HANGUL_FILLERS and unicodedata.category(c) != "Cf")


def check_text(text: str) -> str:
    """받은 글 거르기. app.py와 intake가 같이 씀."""
    value = (text or "").strip()
    if not visible_len(value):  # 보이지 않는 글자만 넣은 글도 빈 글 (전에는 통과해 빈 글을 분석해 '낮음'이 나왔음)
        raise ValueError("받은 글을 넣어 주세요")
    # 보이는 글자 수 (기획서 4.1 분기 1). mask가 지우는 발신 표시와 사용 영역 문자를 뺀 뒤에 셈
    # (2026-12-07 검토: '[Web발신][웹발신]'만 넣으면 길이는 넘지만 가린 뒤 빈 글을 분석해 '낮음'이 나왔음)
    if visible_len(PRIVATE_USE.sub("", SENDER_TAGS.sub("", value))) < MIN_TEXT:
        raise ValueError(f"글이 너무 짧습니다 (띄어쓰기를 빼고 {MIN_TEXT}자 이상)")
    if len(value) > MAX_TEXT:
        raise ValueError(f"글이 너무 깁니다 ({MAX_TEXT:,}자 이하)")
    return value


def normalize_dot(text: str) -> str:
    """가운뎃점을 U+00B7 하나로 맞춥니다 (명세 1.1)."""
    return text.replace("ㆍ", "·").replace("・", "·")


# ── 입력 모양 ─────────────────────────────────────────────


class SituationIn(BaseModel):
    """상황 하나 (명세 1.2)."""

    model_config = ConfigDict(extra="forbid")

    name: Situation
    sent: list[Sent] = Field(default_factory=list)
    reason: Optional[Reason] = None
    handed: list[Handed] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sub_choices(self):
        need = {
            Situation.SENT_INFO: bool(self.sent),
            Situation.SENT_MONEY: self.reason is not None,
            Situation.HANDED: bool(self.handed),
        }
        if not need.get(self.name, True):
            raise ValueError(f"'{self.name}'은 함께 고르는 것이 필요합니다")
        if self.name != Situation.SENT_INFO and self.sent:
            raise ValueError("sent는 '개인정보를 보냄'에만 씁니다")
        if self.name != Situation.SENT_MONEY and self.reason is not None:
            raise ValueError("reason은 '돈을 보냄'에만 씁니다")
        if self.name != Situation.HANDED and self.handed:
            raise ValueError("handed는 '통장·카드·유심을 넘김'에만 씁니다")
        return self


def check_situations(situations: list[SituationIn]) -> None:
    names = [s.name for s in situations]
    if not names:
        raise ValueError("상황을 하나 이상 고르세요")
    if len(set(names)) != len(names):
        raise ValueError("같은 상황을 두 번 골랐습니다")
    if Situation.CONTACT_ONLY in names and len(names) > 1:
        raise ValueError("'연락만 받음'은 다른 상황과 함께 고를 수 없습니다")


class Inputs(BaseModel):
    """따로 넣은 입력 (선택)."""

    model_config = ConfigDict(extra="forbid")

    links: list[str] = Field(default_factory=list)
    company: str = ""
    biz_no: str = ""
    country: str = ""


# ── Claude 결과 형식 (부록 A.8) ──────────────────────────

_Type = Literal[tuple(t.value for t in ScamType)]  # type: ignore[valid-type]
_ClaudeFactor = Literal[CLAUDE_FACTORS]  # type: ignore[valid-type]
_TextFactor = Literal[TEXT_FACTORS]  # type: ignore[valid-type]


class Pay(BaseModel):
    model_config = ConfigDict(extra="forbid")

    금액: int = Field(description="원 단위 정수. 예: 15만 원 → 150000")
    단위: Literal["시간", "일", "주", "월", "연", "건"]
    하루시간: Optional[float] = Field(description="하루 일하는 시간. 글에 없으면 null")
    단순업무: bool = Field(description="전문 기술 없이 누구나 할 수 있는 일이면 true")
    근거: str = Field(description="보수가 나온 가린 글의 문장 그대로")


class FoundFactor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    이름: _ClaudeFactor
    근거: str = Field(description="가린 글의 문장을 그대로 옮김")


class Analysis(BaseModel):
    """분석 (analyze)."""

    model_config = ConfigDict(extra="forbid")

    유형: _Type
    위험요소: list[FoundFactor]
    회사: list[str] = Field(description="글에 나온 회사·가게 이름. 없으면 []")
    국가: str = Field(description="근무 국가 (한국어). 국내이거나 없으면 빈 문자열")
    지역: str = Field(description="해외 근무 지역. 없으면 빈 문자열")
    보수: Optional[Pay]


def action_model(choices: list[str]) -> type[BaseModel]:
    """행동 (choose). 지금 고를 수 있는 것만 enum에 넣습니다."""
    for c in choices:
        if c not in ACTIONS:
            raise ValueError(f"없는 행동: {c}")
    return create_model(
        "Action",
        __config__=ConfigDict(extra="forbid"),
        행동=(Literal[tuple(choices)], ...),  # type: ignore[valid-type]
        이유=(str, Field(description="한 줄")),
    )


class WebSummary(BaseModel):
    """웹 검색 요약 (search_web의 요약 호출)."""

    model_config = ConfigDict(extra="forbid")

    회사찾음: Literal["있음", "없음"]
    공식도메인: list[str] = Field(description="회사의 공식 홈페이지·채용 페이지 도메인. 없으면 []")
    공식공고: Literal["있음", "없음", "모름"]
    사기보도: list[str] = Field(description="회사 이름이 나온 사기 보도·공식 경고의 URL")
    출처: list[str] = Field(description="쓴 검색 결과의 URL")


class Transcript(BaseModel):
    """캡처 이미지의 글 (transcribe, 12단계 선택 기능)."""

    model_config = ConfigDict(extra="forbid")

    글: str = Field(description="이미지에 보이는 문자·대화의 글을 그대로. 글이 없으면 빈 문자열")


class SpamScore(BaseModel):
    """B의 판정 보조 (score): 구직 사기 문자일 확률 하나. 기준값을 정한 참고 (나)와 같은 모양 (eval/claude_score.py)."""

    확률: int = Field(ge=0, le=100, description="구직 사기 문자일 확률 (0~100)")


class CFactor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    이름: _TextFactor
    근거: str


class CStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    할일: str
    연락처: str
    근거: str


class CAnswer(BaseModel):
    """C의 답 (부록 C.1)."""

    model_config = ConfigDict(extra="forbid")

    위험도: Literal["높음", "주의", "낮음"]
    유형: _Type
    위험요소: list[CFactor]
    대응: list[CStep]


# ── State (부록 A.8, 명세 3.1) ───────────────────────────


def _merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


def _add_counts(a: dict | None, b: dict | None) -> dict:
    out = dict(a or {})
    for k, v in (b or {}).items():
        out[k] = out.get(k, 0) + v
    return out


COUNT_KEYS = ("claude", "web_search", "lookups", "fallback")


class AgentState(TypedDict, total=False):
    mode: Literal["A", "A2", "B"]
    choose_mode: Literal["claude", "fixed"]
    situations: list[dict]
    raw_text: str
    inputs: dict
    redaction_map: dict
    masked_text: str
    masked_inputs: dict
    analysis: Optional[dict]
    prob: Optional[float]
    claude_prob: Optional[float]  # B: Claude의 구직 사기 문자 확률 (analyze). 점수·Claude 입력에 넣지 않음
    factors: dict
    rejected: list
    targets: dict
    results: Annotated[dict, _merge]
    done: Annotated[list, operator.add]
    answers: Annotated[dict, _merge]
    next_action: Optional[str]
    next_reason: str
    score: float
    level: str
    level_reason: list
    local_raised: bool  # A2: 로컬 모델이 '낮음'을 '주의'로 올림 (respond)
    claude_raised: bool  # B: Claude 확률로 '낮음'을 '주의'로 올림 (respond)
    guidance: list
    notes: Annotated[list, operator.add]
    counts: Annotated[dict, _add_counts]
    started_at: float
    waited: float
