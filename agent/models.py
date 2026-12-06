"""모델 부르기: Claude (분석·고르기·웹 검색·C), KcELECTRA, 로컬 이름 인식, 가짜 모델.

.env의 FAKE_MODELS에 든 모델은 정해진 답을 돌려주는 가짜를 씁니다 (구현 상세 명세 11장).
Claude 호출의 모양은 명세 7장, 실패 처리는 기획서 부록 A.7을 따릅니다.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from agent import prompts
from agent.state import FIXED_ORDER, Analysis, CAnswer, Transcript, WebSummary, action_model

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"  # 어디서 실행해도 프로젝트의 .env를 읽음
MODELS_DIR = ROOT / "models"
MODEL_NAMES = ("kcelectra", "claude", "ner")

CLAUDE_MODEL = "claude-haiku-5-5"
WEB_SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": 2}

# 호출마다 effort와 max_tokens (명세 7장). Haiku 5.5는 생각한 토큰도 max_tokens에 듦
CALLS = {
    "analyze": ("medium", 4000),
    "choose": ("low", 1000),
    "search": ("low", 4000),
    "summarize": ("low", 4000),  # 1,000은 생각만으로 다 써서 잘림 (2026-12-06, 검색 결과 18개)
    "baseline": ("medium", 6000),
    "transcribe": ("low", 4000),
    "score": ("low", 2000),  # 시험만: A2 자리에 Claude를 넣은 참고 비교 (eval/claude_score.py, 2026-12-07)
}
# 캡처 이미지 (12단계): Claude가 받는 형식과 한 장의 크기 한도
IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")
MAX_IMAGE_BYTES = 5 * 1024 * 1024
TRANSCRIBE_TIMEOUT = 30  # 이미지는 글보다 오래 걸림. 분석 전 단계라 40초 한도에 들지 않음


def check_image(image: bytes, media_type: str) -> None:
    if media_type not in IMAGE_TYPES:
        raise ValueError(f"PNG, JPG, WEBP, GIF 이미지만 올릴 수 있습니다 ({media_type})")
    if not image:
        raise ValueError("빈 파일입니다")
    if len(image) > MAX_IMAGE_BYTES:
        raise ValueError("이미지는 5MB 이하만 올릴 수 있습니다")


def image_message(image: bytes, media_type: str) -> list[dict]:
    import base64

    return [
        {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                     "data": base64.b64encode(image).decode()}},
        {"type": "text", "text": "이 캡처의 글을 옮겨 주세요."},
    ]


class ClaudeFailed(Exception):
    """시간 초과, API 오류, 거절, 길이 초과, 모양 오류 (명세 7장)."""

    def __init__(self, reason: str, calls: int = 1):
        super().__init__(reason)
        self.reason = reason
        self.calls = calls


@dataclass
class Reply:
    value: Any
    calls: int = 1  # Claude를 부른 횟수 (모양 오류로 다시 물으면 2)


def fake_names() -> set[str]:
    load_dotenv(ENV_FILE)
    names = {n.strip() for n in os.getenv("FAKE_MODELS", "").split(",") if n.strip()}
    unknown = names - set(MODEL_NAMES)
    if unknown:
        raise ValueError(f"FAKE_MODELS에 모르는 이름: {sorted(unknown)}")
    return names


# ── 진짜 Claude ─────────────────────────────────────────


class Claude:
    """claude-haiku-5-5. 매번 새 대화로 부릅니다."""

    def __init__(self):
        load_dotenv(ENV_FILE)  # ANTHROPIC_API_KEY

    def _llm(self, call: str, timeout: float):
        from langchain_anthropic import ChatAnthropic

        effort, max_tokens = CALLS[call]
        return ChatAnthropic(
            model=CLAUDE_MODEL,
            max_tokens=max_tokens,
            effort=effort,
            timeout=timeout,
            max_retries=0,  # 다시 시도는 _structured가 하고 호출 수에 셈 (SDK가 하면 counts에 안 잡힘)
        )

    @staticmethod
    def _messages(system: str, user):
        """user는 글 또는 내용 블록 목록 (캡처 이미지)."""
        from langchain_core.messages import HumanMessage, SystemMessage

        return [SystemMessage(system), HumanMessage(user)]

    @staticmethod
    def _invoke(runnable, messages, calls: int):
        import anthropic

        try:
            return runnable.invoke(messages)
        except anthropic.APITimeoutError as e:
            raise ClaudeFailed("시간 초과", calls) from e
        except anthropic.APIError as e:
            raise ClaudeFailed(f"API 오류 ({type(e).__name__})", calls) from e

    @staticmethod
    def _check_stop(message, calls: int) -> None:
        stop = message.response_metadata.get("stop_reason")
        if stop in ("refusal", "max_tokens", "pause_turn"):
            raise ClaudeFailed(f"stop_reason {stop}", calls)

    def _structured(self, call: str, schema, system: str, user, timeout: float) -> Reply:
        """한 번 다시 시도 (A.7): 시간 초과, API 오류, 거절, 모양 오류. max_tokens·pause_turn은 다시 해도 같아 바로 실패."""
        runnable = self._llm(call, timeout).with_structured_output(
            schema, method="json_schema", include_raw=True
        )
        messages = self._messages(system, user)
        reason = ""
        for calls in (1, 2):
            try:
                out = self._invoke(runnable, messages, calls)
            except ClaudeFailed as e:
                reason = e.reason
                continue
            stop = out["raw"].response_metadata.get("stop_reason")
            if stop in ("max_tokens", "pause_turn"):
                raise ClaudeFailed(f"stop_reason {stop}", calls)
            if stop == "refusal":
                reason = "stop_reason refusal"
                continue
            if out["parsed"] is not None:
                return Reply(out["parsed"].model_dump(mode="json"), calls)
            reason = "모양 오류"
        raise ClaudeFailed(reason, 2)

    def analyze(self, user: str, timeout: float) -> Reply:
        return self._structured("analyze", Analysis, prompts.ANALYSIS_SYSTEM, user, timeout)

    def choose(self, summary: str, choices: list[str], timeout: float) -> Reply:
        return self._structured(
            "choose", action_model(choices), prompts.CHOOSE_SYSTEM, summary, timeout
        )

    def search(self, query: str, timeout: float) -> Reply:
        """웹 검색 호출. value = (답 글, [{"url", "title"}]). 다시 시도하지 않음 (명세 6.5)."""
        llm = self._llm("search", timeout).bind_tools([WEB_SEARCH_TOOL])
        message = self._invoke(llm, self._messages(prompts.SEARCH_SYSTEM, query), 1)
        self._check_stop(message, 1)
        return Reply(parse_search(message.content, message.text))

    def summarize(self, user: str, timeout: float) -> Reply:
        return self._structured("summarize", WebSummary, prompts.SUMMARY_SYSTEM, user, timeout)

    def baseline(self, prompt: str, timeout: float) -> Reply:
        system = prompts.INJECTION_RULE
        return self._structured("baseline", CAnswer, system, prompt, timeout)

    def transcribe(self, image: bytes, media_type: str, timeout: float = TRANSCRIBE_TIMEOUT) -> Reply:
        """캡처 이미지 → 글. 원래 이미지(가리지 않은 이름·번호)가 나가므로 화면에서 따로 동의받음."""
        check_image(image, media_type)
        return self._structured("transcribe", Transcript, prompts.TRANSCRIBE_SYSTEM,
                                image_message(image, media_type), timeout)


def parse_search(content, text: str) -> tuple[str, list[dict]]:
    """검색 호출의 답에서 검색 결과 URL과 제목을 모읍니다.

    한도(max_uses)를 넘긴 검색만 실패하고 앞의 검색이 끝났으면 그 결과로 갑니다. 전에는 이것도 실패로 보아
    앞 검색의 결과를 버리고 '확인 부족'이 됐음 (2026-12-06 실제 화면 점검). 다른 오류나 끝난 검색이 없으면 실패."""
    sources: list[dict] = []
    errors: list[str] = []
    done = 0
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict) or block.get("type") != "web_search_tool_result":
            continue
        results = block.get("content")
        if not isinstance(results, list):  # 오류 객체
            errors.append(results.get("error_code", "모름") if isinstance(results, dict) else "모름")
            continue
        done += 1
        for r in results:
            if r.get("type") == "web_search_result" and r.get("url"):
                sources.append({"url": r["url"], "title": r.get("title", "")})
    if errors and (not done or any(code != "max_uses_exceeded" for code in errors)):
        raise ClaudeFailed(f"웹 검색 오류 ({errors[0]})")
    return text, sources


# ── 진짜 KcELECTRA (7단계에서 학습한 파일을 읽음) ───────


class KcElectra:
    """가린 글의 사기 확률. 확률은 위험도 점수에도, Claude에 보내는 입력에도 넣지 않습니다."""

    def __init__(self, model_dir: Path = MODELS_DIR / "kcelectra", max_length: int = 512):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self._torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(model_dir)
        self.model = AutoModelForSequenceClassification.from_pretrained(model_dir).eval()
        self.max_length = max_length
        # 모델 폴더 옆의 기준값 (models/kcelectra → models/threshold.json, 후보·백업 폴더도 각자의 것).
        # 2026-12-07 검토: 전에는 늘 models/threshold.json이라 다른 폴더의 모델에 지금 기준값이 짝지어질 수 있었음
        self.threshold = load_threshold(Path(model_dir).parent / "threshold.json")
        self.fingerprint = weights_mark(Path(model_dir))

    def prob(self, masked_text: str) -> float:
        enc = self.tokenizer(
            masked_text, truncation=True, max_length=self.max_length, return_tensors="pt"
        )
        with self._torch.no_grad():
            logits = self.model(**enc).logits
        return float(self._torch.softmax(logits, dim=-1)[0, 1])


# ── 로컬 이름 인식 (가리기에 더함, 2026-12-06 검토) ──────────────

# KLUE 개체명 인식으로 학습한 공개 모델 (CC BY-NC 4.0, 비영리라 씀). 받은 모양을 고정하려고 커밋을 적음.
# 고른 까닭 (2026-12-06, 이름 20문장·이름이 아닌 회사·가게·지명 30문장, 명세 4.2): 이 모델 + 낱말 단위 거르기
# (privacy.ner_name_ok)로 이름 18/20, 이름이 아닌 것 0/30. 다른 후보는 회사 이름 조각('누리테크'의 '누리',
# '고수익'의 '고수')을 더 많이 이름으로 봤거나 라이선스가 적혀 있지 않았음
NER_MODEL = "bespin-global/klue-roberta-base-ner"
NER_REVISION = "daa637dd049e84c4de093f195736cd96738d0c27"
NER_LABEL = "PS"  # 사람 이름
NER_STRIDE = 64  # 512토큰보다 긴 글은 겹쳐 나눠 봄


def _ner_pipeline(model: str, revision: str):
    from transformers import pipeline

    return pipeline("token-classification", model=model, revision=revision, aggregation_strategy="simple",
                    stride=NER_STRIDE, device="cpu")


class NerFailed(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class LocalNer:
    """노트북 안에서 사람 이름의 위치를 찾음 (글을 밖으로 보내지 않음). 처음 부를 때 모델을 올림 (처음 한 번은 내려받음)."""

    def __init__(self, model: str = NER_MODEL, revision: str = NER_REVISION, loader=None):
        self.model, self.revision = model, revision
        self.loader = loader or _ner_pipeline  # 시험에서 실패를 흉내낼 때만 바꿈
        self._nlp = None

    def _load(self):
        if self._nlp is None:
            try:
                self._nlp = self.loader(self.model, self.revision)
            except Exception as e:  # 내려받기 실패(인터넷 없음) 등
                raise NerFailed(f"모델을 불러오지 못함: {type(e).__name__}") from e
        return self._nlp

    def names(self, text: str) -> list[tuple[int, int]]:
        """(시작, 끝) 목록. 거르기는 privacy.ner_name_ok가 함."""
        if not text.strip():
            return []
        try:
            found = self._load()(text)
        except NerFailed:
            raise
        except Exception as e:
            raise NerFailed(f"{type(e).__name__}") from e
        return [(int(e["start"]), int(e["end"])) for e in found
                if (e.get("entity_group") or e.get("entity", "")).split("-")[-1] == NER_LABEL]


# 가짜 이름 인식: 이 이름들만 찾음 (시험에서 모델을 내려받지 않게)
FAKE_NER_NAMES = ("류진하", "오주현", "윤서연", "보람")


class FakeNer:
    def __init__(self, fail: bool = False):
        self.fail = fail

    def names(self, text: str) -> list[tuple[int, int]]:
        if self.fail:
            raise NerFailed("가짜 실패")
        out = []
        for name in FAKE_NER_NAMES:
            start = text.find(name)
            while start >= 0:
                out.append((start, start + len(name)))
                start = text.find(name, start + 1)
        return out


def load_ner():
    """LOCAL_NER=off이면 None (규칙으로만 가림). FAKE_MODELS에 ner가 있으면 가짜."""
    fake = "ner" in fake_names()  # .env를 먼저 읽음
    if os.getenv("LOCAL_NER", "on").strip().lower() in ("off", "0", "false", "no"):
        return None
    return FakeNer() if fake else LocalNer()


def name_finder(ner, notes: list[str]):
    """privacy.mask에 넘길 함수. 실패하면 규칙으로만 가리고 notes에 적음 (확인은 멈추지 않음)."""
    if ner is None:
        return None

    def find(text: str) -> list[tuple[int, int]]:
        try:
            return ner.names(text)
        except NerFailed as e:
            notes.append(f"이름 인식 실패 ({e.reason}): 규칙으로만 가림")
            return []

    return find


def weights_mark(path: Path, chunk: int = 1 << 20) -> str:
    """모델 파일의 지문 (eval.run.probs의 캐시 열쇠, 2026-12-07 검토: 전에는 글만 봐서 모델을 바꿔도 옛 확률을 썼음).
    파일마다 이름·크기와 앞뒤 1MB만 읽음 (440MB를 다 읽지 않게)."""
    import hashlib

    h = hashlib.sha256()
    for f in sorted(path.rglob("*") if path.is_dir() else [path]):
        if not f.is_file():
            continue
        size = f.stat().st_size
        h.update(f"{f.relative_to(path) if path.is_dir() else f.name}:{size}".encode())
        with open(f, "rb") as fh:
            h.update(fh.read(chunk))
            if size > 2 * chunk:
                fh.seek(-chunk, 2)
                h.update(fh.read(chunk))
    return h.hexdigest()[:16]


def load_threshold(path: Path = MODELS_DIR / "threshold.json", key: str = "kcelectra") -> float:
    """models/threshold.json의 {"kcelectra": 기준값, "tfidf": 기준값}."""
    return float(json.loads(path.read_text(encoding="utf-8"))[key])


class Tfidf:
    """TF-IDF + 로지스틱 회귀. KcELECTRA와 함께 학습되지만 참고 값으로만 적음 (비교의 기준이 아님, 기획서 3장·명세 9.4). 시험에만 씀."""

    def __init__(self, path: Path = MODELS_DIR / "tfidf.joblib"):
        import joblib

        self.model = joblib.load(path)
        self.threshold = load_threshold(Path(path).parent / "threshold.json", key="tfidf")  # 파일 옆의 기준값 (KcElectra와 같음)
        self.fingerprint = weights_mark(Path(path))

    def prob(self, masked_text: str) -> float:
        return float(self.model.predict_proba([masked_text])[0, 1])


# ── 가짜 모델 (명세 11장) ───────────────────────────────

NOT_FOUND = {"회사찾음": "없음", "공식도메인": [], "공식공고": "모름", "사기보도": [], "출처": []}
NO_ANSWER = ["모르겠음"]
QIDS = ("q_side", "q_fee", "q_fake", "q_account", "q_courier", "q_abroad", "q_unknown")


def _answers(**given) -> dict:
    return {q: given.get(q, NO_ANSWER) for q in QIDS}


# 기획서 4.1의 예시 1·2 (지어낸 글). 조정용 20건 쪽이며 T1에는 넣지 않습니다. 예시 3은 시연에만 (아래).
EXAMPLES: dict[str, dict] = {
    "tune_example_1": {
        "text": "[Web발신] 안녕하세요 ○○물류 인사팀 김민수 과장입니다. 서류 전달 업무, 하루 3시간 일당 15만 원 당일 지급. 카톡 oo_hr77로 연락 주세요.",
        "masked": "안녕하세요 ○○물류 인사팀 [이름1] 과장입니다. 서류 전달 업무, 하루 3시간 일당 15만 원 당일 지급. 카톡 [메신저1]로 연락 주세요.",
        "inputs": {"links": [], "company": "○○물류", "biz_no": "", "country": ""},
        "situations": [{"name": "연락만 받음"}],
        "prob": 0.9,
        "analysis": {
            "유형": "현금 수거·전달",
            "위험요소": [{"이름": "메신저로만 연락", "근거": "카톡 [메신저1]로 연락 주세요"}],
            "회사": ["○○물류"],
            "국가": "",
            "지역": "",
            "보수": {
                "금액": 150000,
                "단위": "일",
                "하루시간": 3,
                "단순업무": True,
                "근거": "하루 3시간 일당 15만 원 당일 지급",
            },
        },
        "choose": [("ask_user", "전달하는 것이 현금인지가 판단을 가장 크게 바꿈")],
        "search": None,
        "answers": _answers(q_courier=["현금·물건 전달"]),
        "fixed_results": {
            "check_company": {"국세청": "사업자번호 없음", "국민연금": "없음"},
            "search_web": dict(NOT_FOUND),
        },
    },
    "tune_example_2": {
        "text": "○○전자 인사팀입니다. 서류 전형 합격을 축하드립니다. 아래 링크에서 면접 일정을 확인해 주세요. https://oo-recruit-hr.com/apply?id=7",
        "masked": "○○전자 인사팀입니다. 서류 전형 합격을 축하드립니다. 아래 링크에서 면접 일정을 확인해 주세요. [링크1: oo-recruit-hr.com]",
        "inputs": {"links": [], "company": "", "biz_no": "", "country": ""},
        "situations": [{"name": "연락만 받음"}],
        "prob": 0.2,
        "analysis": {
            "유형": "채용 사칭·정보 탈취",
            "위험요소": [],
            "회사": ["○○전자"],
            "국가": "",
            "지역": "",
            "보수": None,
        },
        "choose": [
            ("search_web", "공식 도메인을 알아야 링크를 비교할 수 있음"),
            ("check_url", "링크 도메인을 언제 만들었는지 확인"),
            ("ask_user", "앱 설치나 인증번호를 요구받았는지가 판단을 크게 바꿈"),
        ],
        "search": {
            "회사찾음": "있음",
            "공식도메인": ["oo.co.kr"],
            "공식공고": "모름",
            "사기보도": [],
            "출처": ["https://oo.co.kr/recruit"],
        },
        "answers": _answers(q_fake=["링크에서 앱 설치·인증번호를 요구받음", "이 회사에 지원한 적 없음"]),
        "fixed_results": {
            "check_url": {
                "[링크1]": {
                    "도메인": "oo-recruit-hr.com",
                    "종류": "보통",
                    "KISA": "없음",
                    "등록일": "2026-11-26",
                    "등록일수": 9,
                }
            },
            "search_web": {
                "회사찾음": "있음",
                "공식도메인": ["oo.co.kr"],
                "공식공고": "모름",
                "사기보도": [],
                "출처": ["https://oo.co.kr/recruit"],
            },
            # 가짜 회사의 가짜 조회 결과 (정해진 순서에서 질문 전에 '높음'이 되지 않을 때만 씀)
            "check_company": {
                "국세청": "사업자번호 없음",
                "국민연금": {
                    "같은이름": 1,
                    "사업장": [{"가입자": 1200, "등록": "1990-03", "탈퇴": False}],
                    "조회": "api",
                },
            },
        },
    },
    # 예시 3 (2026-12-07, 시연에만 씀): 회사 정보도 링크도 없는 재택 부업 첫 연락이라 조사 없이 질문만 열림. 지어낸
    # 글이고 조정용·T1·새 시험 글에는 없음. 가짜 답은 12/7 실제 실행(A2, 실제 Claude·KcELECTRA)을 따름: 분석이 '부업
    # 알선·물품 구매'와 '메신저로만 연락'을 찾아 '회사 정보 숨김'과 함께 2점 → 규칙만으로 '주의'. 실제 KcELECTRA 확률은
    # 0.485로 기준값(0.98451) 아래라 A2는 관여하지 않음 (글은 고치지 않음) → 가짜 확률도 가짜 기준값(0.5) 아래
    "demo_example_3": {
        "text": "[Web발신] 안녕하세요~ 재택 부업 안내드려요. 휴대폰으로 상품 리뷰 작성, 찜하기 같은 간단한 작업이고 하루 30분~1시간이면 충분합니다. 경력·나이 무관, 작업한 만큼 당일 정산해 드려요. 관심 있으시면 카톡 friend_work24 친구추가 후 '부업 문의'라고 남겨 주세요.",
        "masked": "안녕하세요~ 재택 부업 안내드려요. 휴대폰으로 상품 리뷰 작성, 찜하기 같은 간단한 작업이고 하루 30분~1시간이면 충분합니다. 경력·나이 무관, 작업한 만큼 당일 정산해 드려요. 관심 있으시면 카톡 [메신저1] 친구추가 후 '부업 문의'라고 남겨 주세요.",
        "inputs": {"links": [], "company": "", "biz_no": "", "country": ""},
        "situations": [{"name": "연락만 받음"}],
        "prob": 0.48,
        "analysis": {
            "유형": "부업·팀미션",
            "위험요소": [
                {"이름": "부업 알선·물품 구매", "근거": "재택 부업 안내드려요."},
                {"이름": "메신저로만 연락", "근거": "관심 있으시면 카톡 [메신저1] 친구추가 후 '부업 문의'라고 남겨 주세요."},
            ],
            "회사": [],
            "국가": "",
            "지역": "",
            "보수": None,
        },
        "choose": [("ask_user", "돈을 먼저 넣으라고 했는지가 판단을 가장 크게 바꿈")],
        "search": None,
        "answers": _answers(),
        "fixed_results": {},
    },
}

DEFAULT_ANALYSIS = {"유형": "모름", "위험요소": [], "회사": [], "국가": "", "지역": "", "보수": None}
FAKE_THRESHOLD = 0.5
DEFAULT_PROB = 0.1


def find_example(text: str) -> dict | None:
    """가린 글이 들어 있는 예시를 찾습니다 (Claude 입력 안에 가린 글이 그대로 있음)."""
    for example in EXAMPLES.values():
        if example["masked"] in text:
            return example
    return None


class FakeClaude:
    """예시 1~3에는 정해 둔 답, 그 밖의 글에는 '모름'. fail에 든 호출은 실패를 흉내냅니다."""

    def __init__(self, fail: tuple[str, ...] = ()):
        self.fail = set(fail)
        self.calls: list[str] = []  # 부른 호출 이름 (시험에서 확인)

    def _start(self, call: str) -> None:
        self.calls.append(call)
        if call in self.fail:
            raise ClaudeFailed("가짜 실패")

    def analyze(self, user: str, timeout: float = 8) -> Reply:
        self._start("analyze")
        example = find_example(user)
        value = example["analysis"] if example else DEFAULT_ANALYSIS
        return Reply(Analysis.model_validate(value).model_dump(mode="json"))

    def choose(self, summary: str, choices: list[str], timeout: float = 8) -> Reply:
        self._start("choose")
        example = find_example(summary)
        for action, reason in example["choose"] if example else []:
            if action in choices:
                return Reply({"행동": action, "이유": reason})
        for action in FIXED_ORDER:
            if action in choices:
                return Reply({"행동": action, "이유": "정해진 순서의 첫 행동 (가짜)"})
        return Reply({"행동": choices[0], "이유": "고를 것이 하나 (가짜)"})

    def search(self, query: str, timeout: float = 8) -> Reply:
        self._start("search")
        if "○○전자" in query:
            text = "○○전자의 공식 홈페이지 oo.co.kr에 채용 페이지가 있습니다. 사기 보도는 찾지 못했습니다."
            return Reply((text, [{"url": "https://oo.co.kr/recruit", "title": "○○전자 채용"}]))
        return Reply(("회사를 찾지 못했습니다.", []))

    def summarize(self, user: str, timeout: float = 8) -> Reply:
        self._start("summarize")
        value = EXAMPLES["tune_example_2"]["search"] if "oo.co.kr" in user else NOT_FOUND
        return Reply(WebSummary.model_validate(value).model_dump(mode="json"))

    def transcribe(self, image: bytes, media_type: str, timeout: float = TRANSCRIBE_TIMEOUT) -> Reply:
        """가짜: 이미지 대신 예시 1의 글을 돌려줌."""
        check_image(image, media_type)
        self._start("transcribe")
        return Reply({"글": EXAMPLES["tune_example_1"]["text"]})

    def baseline(self, prompt: str, timeout: float = 30) -> Reply:
        self._start("baseline")
        example = find_example(prompt)
        value = {"위험도": "낮음", "유형": "모름", "위험요소": [], "대응": []}
        if example:
            value = {
                "위험도": "주의",
                "유형": example["analysis"]["유형"],
                "위험요소": [
                    {"이름": f["이름"], "근거": f["근거"]} for f in example["analysis"]["위험요소"]
                ],
                "대응": [{"할일": "회사 대표번호로 직접 확인", "연락처": "112", "근거": "금융감독원"}],
            }
        return Reply(CAnswer.model_validate(value).model_dump(mode="json"))


class FakeKcElectra:
    threshold = FAKE_THRESHOLD
    fingerprint = "fake"

    def prob(self, masked_text: str) -> float:
        example = find_example(masked_text)
        return example["prob"] if example else DEFAULT_PROB


def load_claude():
    return FakeClaude() if "claude" in fake_names() else Claude()


def load_kcelectra():
    return FakeKcElectra() if "kcelectra" in fake_names() else KcElectra()


def load_tfidf():
    return FakeKcElectra() if "kcelectra" in fake_names() else Tfidf()
