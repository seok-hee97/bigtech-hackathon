"""공통 약속: 이름표, 결과 형식 7개, State (기획서 부록 A.5).

이름과 모양은 이 파일 한 곳에만 둡니다. 다른 파일은 여기서 가져다 씁니다.

- 결과 형식: 부분끼리 주고받는 답의 모양 (pydantic). 모양이 틀리면 ValidationError가 납니다.
  모델이 쓰는 답(Gemma, Claude)은 한글 키, 코드끼리 주고받는 값은 영어 키입니다.
- State: LangGraph가 들고 다니는 값 (TypedDict). 노드는 바뀐 값만 돌려줍니다.
"""

import operator
import re
from functools import lru_cache
from typing import Annotated, Literal, NamedTuple, TypedDict

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, RootModel, create_model, model_validator

# ── 이름표 ────────────────────────────────────────────────

TYPES = ("지인 사칭", "불법 대출", "해외 결제", "기관 사칭", "택배·배송")
UNKNOWN_TYPE = "모름"  # 종류를 모를 때 (Gemma의 '해당 없음', 통화 상대 '모름')
NOT_SCAM = "해당 없음"  # Gemma 질문 1의 보기에서만 씀
TypeName = Literal[TYPES + (UNKNOWN_TYPE,)]
GemmaTypeName = Literal[TYPES + (NOT_SCAM,)]

SITUATIONS = ("받기만 함", "링크 누름", "앱 설치", "정보 입력", "돈 보냄")
Situation = Literal[SITUATIONS]

# 통화: "상대가 누구라고 했나요?" → 종류 (기획서 4.2)
CALL_WHO_TYPE = {
    "검찰·경찰·금융감독원": "기관 사칭",
    "은행·대출 회사": "불법 대출",
    "가족·지인": "지인 사칭",
    "모름": UNKNOWN_TYPE,
}
CallWho = Literal[tuple(CALL_WHO_TYPE)]

LEVELS = ("높음", "주의", "낮음", "확인 부족")
Level = Literal[LEVELS]

ACTIONS = ("check_url", "check_phone", "ask_user", "search_official", "finish")
TOOL_ACTIONS = ("check_url", "check_phone", "search_official")  # 합쳐 3번까지
ActionName = Literal[ACTIONS]

# 가린 값의 표시: [전화1], [링크2] ... (기획서 4.2 ②)
MASK_KINDS = ("전화", "계좌", "카드", "주민", "사업자", "링크", "이메일", "이름")
MASK_TOKEN = re.compile(r"\[(" + "|".join(MASK_KINDS) + r")(\d+)\]")


class SignalInfo(NamedTuple):
    name: str
    group: str  # 속임 / 요구 / 보통 / 최소 70점 (부록 A.3)
    source: str  # Gemma / 코드 / 사용자 답
    found_by: str  # 찾는 노드


# 신호 이름 14개 (부록 A.5의 신호 이름 표). Gemma 5개는 부록 C.1의 순서입니다.
SIGNALS = (
    SignalInfo("겁주기·비밀", "속임", "Gemma", "judge"),
    SignalInfo("개인정보·인증번호", "요구", "Gemma", "judge"),
    SignalInfo("돈 보내기", "요구", "Gemma", "judge"),
    SignalInfo("앱 설치", "요구", "Gemma", "judge"),
    SignalInfo("계좌·카드 넘김", "요구", "Gemma", "judge"),
    SignalInfo("메신저로 옮기게 함", "보통", "코드", "verify"),
    SignalInfo("짧은 주소", "보통", "코드", "verify"),
    SignalInfo("공식 홈페이지와 다름", "보통", "코드", "check_url"),
    SignalInfo("기관이라면서 공식 번호가 아님", "보통", "코드", "check_phone"),
    SignalInfo("070·해외 번호", "보통", "코드", "check_phone"),
    SignalInfo("답: 요구받음", "요구", "사용자 답", "ask_user"),
    SignalInfo("답: 결제 안 함", "보통", "사용자 답", "ask_user"),
    SignalInfo("답: 주문 없음", "보통", "사용자 답", "ask_user"),
    SignalInfo("답: 본인 아님", "최소 70점", "사용자 답", "ask_user"),
)
SIGNAL_INFO = {s.name: s for s in SIGNALS}
GEMMA_SIGNALS = tuple(s.name for s in SIGNALS if s.source == "Gemma")
CODE_SIGNALS = tuple(s.name for s in SIGNALS if s.source == "코드")
ANSWER_SIGNALS = tuple(s.name for s in SIGNALS if s.source == "사용자 답")
SignalName = Literal[tuple(SIGNAL_INFO)]
SignalSource = Literal["Gemma", "코드", "사용자 답"]

# 질문은 종류마다 하나 (부록 A.2). 질문 문장과 답 버튼은 rules/questions.csv (4단계)
QUESTION_IDS = {
    "지인 사칭": "q_friend",
    "불법 대출": "q_loan",
    "기관 사칭": "q_gov",
    "해외 결제": "q_pay",
    "택배·배송": "q_delivery",
    UNKNOWN_TYPE: "q_unknown",
}
QuestionId = Literal[tuple(QUESTION_IDS.values())]

# 조사 결과 (기획서 4.2 ⑤)
LINK_RESULTS = ("피싱 주소", "공식 홈페이지와 같음", "공식 홈페이지와 다름", "목록에 없음", "조회 실패")
PHONE_RESULTS = ("공식 번호와 같음", "기관이라면서 공식 번호가 아님", "070·해외 번호", "비교할 기관 없음")

# ── 결과 형식 ─────────────────────────────────────────────

STRICT = ConfigDict(extra="forbid")


def _one_line(text: str) -> str:
    """'한 줄' 이유: 첫 줄만 남기고 100자로 자릅니다."""
    lines = text.strip().splitlines()
    if not lines or not lines[0].strip():
        raise ValueError("이유가 비었습니다")
    return lines[0].strip()[:100]


OneLine = Annotated[str, AfterValidator(_one_line)]


class TypeAnswer(BaseModel):
    """1. Gemma 질문 1: {"종류": 보기 6개 중 하나}"""

    model_config = STRICT
    종류: GemmaTypeName


class SignalItem(BaseModel):
    """Gemma 질문 2의 신호 하나: {"답": "있음" 또는 "없음", "근거": 원문 문장}"""

    model_config = STRICT
    답: Literal["있음", "없음"]
    근거: str

    @model_validator(mode="after")
    def _no_evidence_when_absent(self):
        self.근거 = self.근거.strip() if self.답 == "있음" else ""
        return self


def signal_answer_model(signals=GEMMA_SIGNALS, evidence: bool = True) -> type[BaseModel]:
    """2. Gemma 질문 2의 답 모양.

    서비스는 기본값(신호 5개, 근거 받음)만 씁니다. 학습·시험은 일부 신호나 근거 없는 모양도 씁니다.
    키에 가운뎃점·띄어쓰기가 있어 alias로 받습니다. 값을 이름으로 꺼낼 때는 signal_dict()를 씁니다.
    """
    return _signal_answer_model(tuple(signals), evidence)


@lru_cache
def _signal_answer_model(signals: tuple[str, ...], evidence: bool) -> type[BaseModel]:
    if not signals or len(set(signals)) != len(signals) or not set(signals) <= set(GEMMA_SIGNALS):
        raise ValueError(f"Gemma 신호가 아닙니다: {signals}")
    value = SignalItem if evidence else Literal["있음", "없음"]
    fields = {f"s{i}": (value, Field(alias=name)) for i, name in enumerate(signals)}
    return create_model("SignalAnswer" if evidence else "SignalLabels", __config__=STRICT, **fields)


SignalAnswer = signal_answer_model()


def signal_dict(answer: BaseModel) -> dict:
    """Gemma 질문 2의 답을 {신호 이름: 값}으로 꺼냅니다."""
    return {field.alias: getattr(answer, key) for key, field in type(answer).model_fields.items()}


def action_model(allowed) -> type[BaseModel]:
    """3. Claude 행동: {"행동": 지금 고를 수 있는 행동 중 하나, "이유": 한 줄}

    고를 수 있는 행동이 매번 바뀌므로 부를 때마다 모양을 만듭니다.
    """
    return _action_model(tuple(allowed))


@lru_cache
def _action_model(allowed: tuple[str, ...]) -> type[BaseModel]:
    if not allowed or len(set(allowed)) != len(allowed) or not set(allowed) <= set(ACTIONS):
        raise ValueError(f"고를 수 있는 행동이 아닙니다: {allowed}")
    return create_model("Action", __config__=STRICT, 행동=(Literal[allowed], ...), 이유=(OneLine, ...))


class Review(BaseModel):
    """4. 다시 보기: {"판단": "위험" 또는 "모름", "이유": 한 줄}"""

    model_config = STRICT
    판단: Literal["위험", "모름"]
    이유: OneLine


class UserAnswer(RootModel[dict[QuestionId, Annotated[str, Field(min_length=1)]]]):
    """5. 사용자 답: {질문 id: 답 버튼 하나}. 건너뛰면 빈 dict.

    답 버튼이 맞는지는 rules/questions.csv로 확인합니다 (4단계).
    """


class ToolResult(RootModel[dict[str, str]]):
    """6. 조사 결과: {"[링크N]" 또는 "[전화N]": 결과}"""

    @model_validator(mode="after")
    def _check(self):
        for token, result in self.root.items():
            m = re.fullmatch(r"\[(링크|전화)\d+\]", token)
            if not m:
                raise ValueError(f"조사 결과의 키는 [링크N] 또는 [전화N]입니다: {token}")
            allowed = LINK_RESULTS if m.group(1) == "링크" else PHONE_RESULTS
            if result not in allowed:
                raise ValueError(f"{token}의 결과가 보기에 없습니다: {result}")
        return self


class Signal(BaseModel):
    """State의 신호 하나. 신호 이름별로 하나씩 둡니다."""

    model_config = STRICT
    present: bool
    evidence: str = ""
    source: SignalSource


class Step(BaseModel):
    """행동 기록 하나 (State.done, 화면의 조사 과정)."""

    model_config = STRICT
    action: ActionName
    reason: str
    result: str = ""
    score_before: int
    score_after: int


class ScorePart(BaseModel):
    """점수 내역 한 줄. 예: rule="계좌·카드 넘김 → 최소 55점", points=55"""

    model_config = STRICT
    rule: str
    points: int


class Counterfactual(BaseModel):
    """바꿔 보기 한 줄: 이 신호가 없었다면 몇 점, 어느 단계인지 (부록 A.6)."""

    model_config = STRICT
    removed: SignalName
    score: int = Field(ge=0, le=100)
    level: Level


class Contact(BaseModel):
    model_config = STRICT
    org: str
    phone: str = ""
    url: str = ""


class Guidance(BaseModel):
    """할 일 문구와 공식 연락처 (rules/guide.csv, official.csv)."""

    model_config = STRICT
    texts: list[str]
    contacts: list[Contact] = []


class FinalResult(BaseModel):
    """7. 최종 결과 (guide 노드 → 화면)."""

    model_config = STRICT
    level: Level
    score: int = Field(ge=0, le=100)
    score_parts: list[ScorePart]
    counterfactuals: list[Counterfactual] = []
    types: list[TypeName]
    signals: dict[SignalName, Signal]  # 확인된 신호와 근거 문장
    steps: list[Step] = []  # 조사 과정
    review: Review | None = None
    guidance: Guidance
    notes: list[str] = []  # 확인 부족


def json_schema(model: type[BaseModel]) -> dict:
    """$ref를 풀어 쓴 JSON 모양. Ollama의 format에 넣습니다."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].rsplit("/", 1)[-1]])
            return {k: resolve(v) for k, v in node.items()}
        if isinstance(node, list):
            return [resolve(x) for x in node]
        return node

    return resolve(schema)


# ── State ────────────────────────────────────────────────


def merge(left: dict | None, right: dict | None) -> dict:
    """dict 값을 합칩니다. 같은 키는 새 값이 이깁니다."""
    return {**(left or {}), **(right or {})}


class State(TypedDict, total=False):
    """에이전트가 들고 다니는 값 (부록 A.5). '안 나감'은 노트북 밖으로 보내지 않는 값입니다."""

    # 입력 (intake)
    situation: Situation
    sms_raw: str | None  # 안 나감
    call_raw: str | None  # 안 나감
    call_who: CallWho | None
    sender_number: str | None  # 안 나감
    # 가리기 (mask)
    redaction_map: dict[str, str]  # "[링크1]" → 원래 값. 안 나감
    sms_masked: str | None
    call_chunks: list[str]
    todo: list[str]  # 조사할 "[링크N]", "[전화N]". 안 나감
    # 판단 (judge, verify)
    prob: float | None  # 문자만
    types: list[TypeName]  # 문자와 통화가 다르면 2개
    signals: Annotated[dict[str, Signal], merge]
    claimed_org: str | None
    # 조사 반복
    done: Annotated[list[Step], operator.add]  # 조사 수·질문 수는 여기서 셈
    started_at: float
    waited: float  # 답을 기다린 초 (30초에서 뺌)
    results: Annotated[dict[str, str], merge]  # ToolResult 모양
    answers: dict[str, str]  # UserAnswer 모양
    # 점수와 결과
    score: int
    score_parts: list[ScorePart]
    level: Level
    review: Review | None
    guidance: Guidance | None
    notes: Annotated[list[str], operator.add]  # 확인 부족, 실패 기록


def tool_count(done: list[Step]) -> int:
    """조사 도구를 쓴 수 (합쳐 3번까지)."""
    return sum(step.action in TOOL_ACTIONS for step in done)


def ask_count(done: list[Step]) -> int:
    """질문한 수 (1번까지)."""
    return sum(step.action == "ask_user" for step in done)
