"""Gemma 질문 1·2 문장 (기획서 부록 C.1).

학습 데이터를 만들 때와 서비스가 이 파일 하나를 씁니다.
문장을 바꾸면 학습한 Gemma와 맞지 않으므로, 바꾼 뒤에는 학습을 다시 합니다.
"""

from agent.state import GEMMA_SIGNALS, NOT_SCAM, TYPES

TYPE_DEFINITIONS = {
    "지인 사칭": "가족·지인인 척하며 돈, 앱 설치, 개인정보를 부탁함 (폰 고장, 임시폰 핑계 등)",
    "불법 대출": "대출을 해 준다며 상담·신청으로 이끌거나 수수료, 보증금, 계좌·카드를 요구함",
    "해외 결제": "해외에서 결제·승인됐다며 확인 전화를 걸게 함",
    "기관 사칭": "검찰, 경찰, 금융감독원, 공공기관, 은행 같은 기관인 척함",
    "택배·배송": "택배·해외 배송·통관 문제를 핑계로 링크를 누르게 함",
    NOT_SCAM: "위 5종류가 아니거나 사기가 아님",
}

SIGNAL_DEFINITIONS = {
    "겁주기·비밀": "수사, 처벌, 계좌 동결 등으로 겁을 주거나, 주변에 알리지 말고 혼자 처리하라고 함",
    "개인정보·인증번호": "이름, 주민번호, 계좌·카드 정보, 잔액, 인증번호 같은 개인정보를 말하거나 입력하라고 함",
    "돈 보내기": "돈을 보내거나 옮기라고 함 (안전계좌, 수수료, 보증금, 상품권 포함)",
    "앱 설치": "앱이나 프로그램을 깔라고 함 (링크로 설치, 원격 제어 앱 포함)",
    "계좌·카드 넘김": "통장, 체크카드, 계좌 사용 권한을 넘기거나 빌려 달라고 함",
}

SIGNAL_RULE = (
    "문자를 보낸 사람이나 전화를 건 사람이 직접 그렇게 할 때만 '있음'입니다. "
    "안내만 하는 글(예: 인증번호를 알려 주기만 하는 문자)은 '없음'입니다."
)


def type_prompt(text: str) -> str:
    """질문 1: 문자의 사기 종류 하나. 답 모양은 state.TypeAnswer입니다."""
    options = "\n".join(f"- {name}: {TYPE_DEFINITIONS[name]}" for name in (*TYPES, NOT_SCAM))
    return (
        "[종류] 아래 문자의 사기 종류를 하나 고르세요.\n"
        f"보기:\n{options}\n"
        '답은 JSON 하나로만 씁니다: {"종류": 보기의 이름}\n'
        f"문자: {text}"
    )


def signal_prompt(text: str, signals=GEMMA_SIGNALS, evidence: bool = True) -> str:
    """질문 2: 신호마다 있음·없음 (근거를 받으면 원문 문장도).

    서비스는 늘 기본값(신호 5개, 근거 받음)으로 묻습니다.
    공개 통화 학습 데이터는 표시된 신호만, 근거 없이 묻습니다 (부록 C.1).
    답 모양은 state.signal_answer_model(signals, evidence)입니다.
    """
    signals = tuple(signals)
    if not signals or len(set(signals)) != len(signals) or not set(signals) <= set(GEMMA_SIGNALS):
        raise ValueError(f"Gemma 신호가 아닙니다: {signals}")
    items = "\n".join(f"- {name}: {SIGNAL_DEFINITIONS[name]}" for name in signals)
    if evidence:
        answer = (
            "근거: 예\n"
            '신호마다 {"답": "있음" 또는 "없음", "근거": 글에서 그대로 옮긴 문장}으로 답합니다. '
            '없음이면 근거는 ""입니다.'
        )
    else:
        answer = '근거: 아니요\n신호마다 "있음" 또는 "없음"으로 답합니다.'
    return (
        "[신호] 이 신호를 확인하세요.\n"
        f"{items}\n"
        f"{SIGNAL_RULE}\n"
        f"{answer}\n"
        "답은 JSON 하나로만 씁니다.\n"
        f"글: {text}"
    )
