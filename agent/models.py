"""모델 부르기: 언어 모델 (분석·고르기·웹 검색·C), KcELECTRA, 로컬 이름 인식, 가짜 모델.

언어 모델은 .env의 LLM_PROVIDER로 고릅니다: claude (기본, Anthropic API), gpt (OpenAI API), gemma (이 컴퓨터의
Ollama로 돌리는 Gemma 4, 2026-12-07 추가). 세 모델 모두 같은 함수(analyze, choose, search, summarize, score, baseline,
transcribe)와 같은 실패(ClaudeFailed)를 씁니다. 이름의 'claude'(load_claude, ClaudeFailed, FAKE_MODELS의 claude)는
'언어 모델'의 뜻으로 그대로 둡니다.
.env의 FAKE_MODELS에 든 모델은 정해진 답을 돌려주는 가짜를 씁니다 (구현 상세 명세 11장).
호출의 모양은 명세 7장, 실패 처리는 기획서 부록 A.7을 따릅니다.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from agent import prompts
from agent.state import FIXED_ORDER, Analysis, CAnswer, SpamScore, Transcript, WebSummary, action_model

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"  # 어디서 실행해도 프로젝트의 .env를 읽음
MODELS_DIR = ROOT / "models"
MODEL_NAMES = ("kcelectra", "claude", "ner")

CLAUDE_MODEL = "claude-haiku-5-5"
WEB_SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": 2}

# 언어 모델 고르기 (LLM_PROVIDER, 2026-12-07). 모델 이름은 .env의 GPT_MODEL·GEMMA_MODEL로 바꿀 수 있음
PROVIDERS = {"claude": "Claude", "gpt": "GPT", "gemma": "Gemma 4"}  # 값은 화면에 보일 이름
PROVIDER_ORGS = {"claude": "Anthropic", "gpt": "OpenAI", "gemma": "이 컴퓨터, Ollama"}
# OpenAI 키로 쓸 수 있는 작은 모델 중 가장 새것 (2026-12-07 모델 목록. Claude Haiku와 같은 자리). 생각하는 모델이어야 함
# (effort를 reasoning_effort로 넘김)
GPT_MODEL = "gpt-5.4-mini"
GPT_WEB_SEARCH_TOOL = {"type": "web_search"}
GPT_MAX_SEARCHES = 2  # Claude의 max_uses와 같게
# 고른 까닭 (2026-12-08, 기획서 6.2 'Gemma 4'): e4b-it-qat(6.1GB, llama.cpp)는 A2가 Claude에 가장 가까움
# (T2 재현율 77% · 오경보 0%, 새 시험 글 오경보 15%, T1 F1 97.2%). e2b-it-qat(4.3GB)는 더 빠르지만 없는 강한 요소('돈 먼저
# 요구')를 붙여 새 시험 글 오경보 52.5%. 12b-it-qat는 초당 3토큰, 26b(MoE)·31b는 모델이 커서(16~20GB) 재지 않음. MLX 판(gemma4:e2b,
# gemma4:e4b)은 같은 모델의 qat보다 느림. 느려서 서비스 대기는 graph.LOCAL_LLM_CONFIG. ollama list의 이름을 GEMMA_MODEL에 적음
GEMMA_MODEL = "gemma4:e4b-it-qat"
OLLAMA_URL = "http://localhost:11434"
GEMMA_CTX = 8192  # Ollama 기본 문맥(4,096)은 검색 요약·C의 질문에 모자랄 수 있음
GEMMA_KEEP_ALIVE = "30m"  # 모델을 메모리에 두는 시간. 처음 올리는 데 10초쯤 걸려 분석 대기(15초)를 넘길 수 있음
# 캡처 → 글: 긴 공고(589자)를 옮기는 데 29.7~33.1초 (e4b-it-qat, 2026-12-08). 30초면 두 번 다 넘겨 실패
GEMMA_TRANSCRIBE_TIMEOUT = 90

# 호출마다 effort와 max_tokens (명세 7장). Haiku 5.5는 생각한 토큰도 max_tokens에 듦
CALLS = {
    "analyze": ("medium", 4000),
    "choose": ("low", 1000),
    "search": ("low", 4000),
    "summarize": ("low", 4000),  # 1,000은 생각만으로 다 써서 잘림 (2026-12-06, 검색 결과 18개)
    "baseline": ("medium", 6000),
    "transcribe": ("low", 4000),
    "score": ("low", 2000),  # B의 판정 보조: 구직 사기 문자일 확률 (기획서 6.2 'B', 2026-12-07. 참고 (나)와 같음)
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


def llm_provider() -> str:
    """.env의 LLM_PROVIDER: claude (기본), gpt, gemma."""
    load_dotenv(ENV_FILE)
    provider = os.getenv("LLM_PROVIDER", "claude").strip().lower() or "claude"
    if provider not in PROVIDERS:
        raise ValueError(f"LLM_PROVIDER는 {', '.join(PROVIDERS)} 중 하나: {provider}")
    return provider


def gemma_temperature() -> float | None:
    """GEMMA_TEMPERATURE (0~2). 비우면 보내지 않아 모델 기본값(1). 온도를 낮춘 시험용 (2026-12-08)."""
    raw = os.getenv("GEMMA_TEMPERATURE", "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"GEMMA_TEMPERATURE는 0~2의 숫자여야 합니다: {raw!r}") from None
    if not 0 <= value <= 2:
        raise ValueError(f"GEMMA_TEMPERATURE는 0~2의 숫자여야 합니다: {raw!r}")
    return value


def llm_model(provider: str | None = None) -> str:
    """쓰는 모델 이름. Claude는 고정, GPT·Gemma는 .env의 GPT_MODEL·GEMMA_MODEL (비우면 기본값)."""
    provider = provider or llm_provider()
    load_dotenv(ENV_FILE)
    if provider == "gpt":
        return os.getenv("GPT_MODEL", "").strip() or GPT_MODEL
    if provider == "gemma":
        return os.getenv("GEMMA_MODEL", "").strip() or GEMMA_MODEL
    return CLAUDE_MODEL


def llm_name(provider: str | None = None) -> str:
    """화면에 보일 이름 (Claude, GPT, Gemma 4). 조사가 붙는 문장('…에 보내', '…가 정함')은 세 이름 모두 같은 조사."""
    return PROVIDERS[provider or llm_provider()]


def llm_org(provider: str | None = None) -> str:
    return PROVIDER_ORGS[provider or llm_provider()]


def llm_local(provider: str | None = None) -> bool:
    """글이 이 컴퓨터 밖으로 나가지 않는 모델인지 (Gemma). 동의 문장과 캡처 안내가 씀."""
    return (provider or llm_provider()) == "gemma"


# ── 진짜 언어 모델 (Claude, GPT, Gemma 4) ────────────────


class ChatModel:
    """세 언어 모델의 공통 부분: 매번 새 대화, 구조화 출력과 한 번 다시 시도 (A.7).

    모델마다 다른 것: _llm(호출마다 effort와 max_tokens), _errors(시간 초과·API 오류 예외), _stop(멈춘 까닭을
    Claude의 이름으로), _image(캡처 이미지 블록), search(웹 검색)."""

    provider = ""
    can_search = True  # 웹 검색을 할 수 있는지 (Gemma는 못 함: nodes.choose가 웹 검색을 고를 것에 넣지 않음)

    def __init__(self, model: str | None = None):
        load_dotenv(ENV_FILE)  # ANTHROPIC_API_KEY, OPENAI_API_KEY, OLLAMA_URL
        self.model = model or llm_model(self.provider)

    @property
    def name(self) -> str:
        return PROVIDERS[self.provider]

    def _llm(self, call: str, timeout: float):
        raise NotImplementedError

    def _errors(self) -> tuple[tuple, tuple]:
        """(시간 초과 예외들, 그 밖의 API 오류 예외들)."""
        raise NotImplementedError

    def _stop(self, message) -> str:
        """멈춘 까닭: '' (정상), 'refusal', 'max_tokens', 'pause_turn'."""
        return ""

    @staticmethod
    def _messages(system: str, user):
        """user는 글 또는 내용 블록 목록 (캡처 이미지)."""
        from langchain_core.messages import HumanMessage, SystemMessage

        return [SystemMessage(system), HumanMessage(user)]

    def _invoke(self, runnable, messages, calls: int):
        timeouts, errors = self._errors()
        try:
            return runnable.invoke(messages)
        except timeouts as e:
            raise ClaudeFailed("시간 초과", calls) from e
        except errors as e:
            raise ClaudeFailed(f"API 오류 ({type(e).__name__})", calls) from e

    def _check_stop(self, message, calls: int) -> None:
        stop = self._stop(message)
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
            stop = self._stop(out["raw"])
            if stop in ("max_tokens", "pause_turn"):
                raise ClaudeFailed(f"stop_reason {stop}", calls)
            if stop == "refusal":
                reason = "stop_reason refusal"
                continue
            if out["parsed"] is not None:
                return Reply(out["parsed"].model_dump(mode="json"), calls)
            reason = "모양 오류"
        raise ClaudeFailed(reason, 2)

    def _image(self, image: bytes, media_type: str) -> list[dict]:
        """GPT·Gemma(Ollama)가 받는 이미지 블록 (data URL). Claude는 image_message."""
        import base64

        url = f"data:{media_type};base64,{base64.b64encode(image).decode()}"
        return [{"type": "image_url", "image_url": {"url": url}},
                {"type": "text", "text": "이 캡처의 글을 옮겨 주세요."}]

    def analyze(self, user: str, timeout: float) -> Reply:
        return self._structured("analyze", Analysis, prompts.ANALYSIS_SYSTEM, user, timeout)

    def choose(self, summary: str, choices: list[str], timeout: float) -> Reply:
        return self._structured(
            "choose", action_model(choices), prompts.CHOOSE_SYSTEM, summary, timeout
        )

    def search(self, query: str, timeout: float) -> Reply:
        """웹 검색 호출. value = (답 글, [{"url", "title"}]). 다시 시도하지 않음 (명세 6.5)."""
        raise NotImplementedError

    def summarize(self, user: str, timeout: float) -> Reply:
        return self._structured("summarize", WebSummary, prompts.SUMMARY_SYSTEM, user, timeout)

    @property
    def score_threshold(self) -> float:
        """B의 기준값 (rules/score.toml). 시험 글을 재기 전에 정함. [claude_score]는 Claude로 정한 값이고, GPT·Gemma는
        [gpt_score]·[gemma_score]가 있으면 그 값, 없으면 Claude의 값을 그대로 씀 (따로 정하지 않은 참고용, 2026-12-07)."""
        from agent import rules

        config = rules.score_config()
        return float((config.get(f"{self.provider}_score") or config["claude_score"])["threshold"])

    def score(self, user: str, timeout: float) -> Reply:
        """B의 판정 보조: user는 privacy.score_input(가린 글). value = 확률 0~1."""
        reply = self._structured("score", SpamScore, prompts.SCORE_SYSTEM, user, timeout)
        return Reply(reply.value["확률"] / 100, reply.calls)

    def baseline(self, prompt: str, timeout: float) -> Reply:
        system = prompts.INJECTION_RULE
        return self._structured("baseline", CAnswer, system, prompt, timeout)

    def transcribe(self, image: bytes, media_type: str, timeout: float = TRANSCRIBE_TIMEOUT) -> Reply:
        """캡처 이미지 → 글. 원래 이미지(가리지 않은 이름·번호)가 나가므로 화면에서 따로 동의받음."""
        check_image(image, media_type)
        return self._structured("transcribe", Transcript, prompts.TRANSCRIBE_SYSTEM,
                                self._image(image, media_type), timeout)


class Claude(ChatModel):
    """claude-haiku-5-5 (Anthropic API, 기본)."""

    provider = "claude"

    def _llm(self, call: str, timeout: float):
        from langchain_anthropic import ChatAnthropic

        effort, max_tokens = CALLS[call]
        return ChatAnthropic(
            model=self.model,
            max_tokens=max_tokens,
            effort=effort,
            timeout=timeout,
            max_retries=0,  # 다시 시도는 _structured가 하고 호출 수에 셈 (SDK가 하면 counts에 안 잡힘)
        )

    def _errors(self):
        import anthropic

        return (anthropic.APITimeoutError,), (anthropic.APIError,)

    def _stop(self, message) -> str:
        return message.response_metadata.get("stop_reason") or ""

    def _image(self, image: bytes, media_type: str) -> list[dict]:
        return image_message(image, media_type)

    def search(self, query: str, timeout: float) -> Reply:
        llm = self._llm("search", timeout).bind_tools([WEB_SEARCH_TOOL])
        message = self._invoke(llm, self._messages(prompts.SEARCH_SYSTEM, query), 1)
        self._check_stop(message, 1)
        return Reply(parse_search(message.content, message.text))


class Gpt(ChatModel):
    """OpenAI API (GPT_MODEL, 기본 gpt-5.4-mini). 구조화 출력은 Chat Completions, 웹 검색은 Responses API의 web_search."""

    provider = "gpt"

    def _llm(self, call: str, timeout: float, **extra):
        from langchain_openai import ChatOpenAI

        effort, max_tokens = CALLS[call]
        return ChatOpenAI(
            model=self.model,
            max_tokens=max_tokens,  # 생각한 토큰도 듦 (Claude와 같음)
            reasoning_effort=effort,
            timeout=timeout,
            max_retries=0,
            **extra,
        )

    def _errors(self):
        import openai

        return (openai.APITimeoutError,), (openai.APIError,)

    def _stop(self, message) -> str:
        meta = message.response_metadata or {}
        reason = meta.get("finish_reason") or ((meta.get("incomplete_details") or {}).get("reason")) or ""
        if reason in ("length", "max_output_tokens"):
            return "max_tokens"
        if reason == "content_filter":
            return "refusal"
        return ""

    def search(self, query: str, timeout: float) -> Reply:
        llm = self._llm(
            "search", timeout, use_responses_api=True, output_version="responses/v1",
            include=["web_search_call.action.sources"],  # 읽은 페이지 전체 (답에 인용한 것만이 아니라)
            model_kwargs={"max_tool_calls": GPT_MAX_SEARCHES},
        ).bind_tools([GPT_WEB_SEARCH_TOOL])
        message = self._invoke(llm, self._messages(prompts.SEARCH_SYSTEM, query), 1)
        self._check_stop(message, 1)
        return Reply(parse_gpt_search(message.content, message.text))


class Gemma(ChatModel):
    """이 컴퓨터의 Ollama로 돌리는 Gemma 4 (GEMMA_MODEL, 기본 gemma4:e4b-it-qat). 가린 글도 캡처도 밖으로 나가지 않음.

    생각하기(thinking)는 끔: 로컬에서 분석이 더 길어지지 않게. effort는 쓰지 않고 max_tokens만 num_predict로.
    웹 검색 도구가 없어 search는 늘 실패하고, nodes.choose가 웹 검색을 고를 것에 넣지 않음 (저장해 둔 결과가 있으면 씀)."""

    provider = "gemma"
    can_search = False

    def __init__(self, model: str | None = None):
        super().__init__(model)
        self.url = os.getenv("OLLAMA_URL", "").strip() or OLLAMA_URL
        self.temperature = gemma_temperature()

    def _llm(self, call: str, timeout: float):
        from langchain_ollama import ChatOllama

        _, max_tokens = CALLS[call]
        return ChatOllama(
            model=self.model,
            base_url=self.url,
            reasoning=False,
            temperature=self.temperature,  # None이면 보내지 않음 (모델 기본값)
            num_predict=max_tokens,
            num_ctx=GEMMA_CTX,
            keep_alive=GEMMA_KEEP_ALIVE,
            client_kwargs={"timeout": timeout},
        )

    def _errors(self):
        import httpx
        import ollama

        # 서버가 꺼져 있으면 ollama가 ConnectionError, 모델이 없으면 ResponseError
        return (httpx.TimeoutException,), (ollama.ResponseError, httpx.HTTPError, ConnectionError)

    def _stop(self, message) -> str:
        return "max_tokens" if (message.response_metadata or {}).get("done_reason") == "length" else ""

    def search(self, query: str, timeout: float) -> Reply:
        raise ClaudeFailed("로컬 모델은 웹 검색을 할 수 없음", calls=0)

    def transcribe(self, image: bytes, media_type: str, timeout: float = GEMMA_TRANSCRIBE_TIMEOUT) -> Reply:
        return super().transcribe(image, media_type, timeout)

    def warm(self) -> None:
        """모델을 메모리에 올려 둠 (화면을 열 때 한 번. 첫 확인의 분석이 올리는 시간 때문에 15초를 넘기지 않게)."""
        from ollama import Client

        Client(host=self.url, timeout=120).generate(model=self.model, prompt="", keep_alive=GEMMA_KEEP_ALIVE)


def strip_tracking(url: str) -> str:
    """OpenAI 웹 검색이 붙이는 utm_source=openai를 뺌 (같은 주소를 다른 주소로 보지 않게)."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not (k == "utm_source" and v == "openai")]
    return urlunsplit(parts._replace(query=urlencode(query)))


def parse_gpt_search(content, text: str) -> tuple[str, list[dict]]:
    """GPT 웹 검색(Responses API)의 답에서 URL과 제목을 모읍니다: web_search_call이 읽은 페이지와 답 글의 인용.
    검색이 모두 실패했으면 실패 (parse_search와 같은 기준)."""
    found: dict[str, str] = {}
    errors: list[str] = []
    done = 0
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "web_search_call":
            if block.get("status") == "failed":
                errors.append("failed")
                continue
            done += 1
            for s in (block.get("action") or {}).get("sources") or []:
                if isinstance(s, dict) and s.get("url"):
                    found.setdefault(strip_tracking(s["url"]), "")
        elif block.get("type") == "text":
            for a in block.get("annotations") or []:
                if isinstance(a, dict) and a.get("type") == "url_citation" and a.get("url"):
                    url = strip_tracking(a["url"])
                    found[url] = found.get(url) or a.get("title", "")
    if errors and not done:
        raise ClaudeFailed(f"웹 검색 오류 ({errors[0]})")
    if not done:  # 검색 없이 답만 옴: '회사 없음' 요약이 '회사 실체 확인 안 됨'을 만들지 않게 실패로
        raise ClaudeFailed("웹 검색 안 함 (검색 결과 없이 답함)")
    return text, [{"url": u, "title": t} for u, t in found.items()]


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
    if not done:  # 검색 없이 답만 옴: '회사 없음' 요약이 '회사 실체 확인 안 됨'을 만들지 않게 실패로
        raise ClaudeFailed("웹 검색 안 함 (검색 결과 없이 답함)")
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
    """로컬에서 사람 이름의 위치를 찾음 (글을 밖으로 보내지 않음). 처음 부를 때 모델을 올림 (처음 한 번은 내려받음)."""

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


# 기획서 4.1의 예시 1·2 (지어낸 글). 조정용 20건 쪽이며 T1에는 넣지 않습니다.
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
}

# 화면의 예시 단추 (2026-12-07 팀 결정: 정상 글 하나, 악성 글 하나. 둘 다 T2의 실제 글이고 학습에 쓰지 않음).
# 위의 EXAMPLES(기획서 4.1, 조정용)는 가짜 모델과 단계 시험에 그대로 씀. 조회 결과는 2026-12-07에 실제로 조회해
# 저장한 값 (기획서 부록: 실제 회사는 실제로 조회해 저장). 분석·고르기·질문은 실제 Claude가 하고, 아래 analysis 등은
# 가짜 모델(FAKE_MODELS)용.
DEMO_NOTE = "예시 글에 저장해 둔 결과 (2026-12-07에 실제로 조회한 값)"
DEMO_EXAMPLES: dict[str, dict] = {
    # 정상: 잡알리오 공공기관 채용 공고 307722 (한국보훈복지의료공단, T2 정상 쪽, text_named 그대로)
    "demo_normal": {
        "text": "[대구보훈병원] 청년인턴(보건) 채용 공고 구분: 신입+경력 / 고용 형태: 청년인턴(체험형) / 근무 지역: 대구 / "
                "채용 분야: 보건.의료 / 학력: 학력무관 지원 자격: <청년인턴(보건)> (지원자격-공통) - 청년고용촉진특별법 "
                "시행령 제2조에 따른 15세 이상, 34세 이하인 청년 (지원자격) - 방사선사: 방사선사 면허증 소지자 - "
                "임상병리사: 임상병리사 면허증 소지자 - 물리치료사: 물리치료사 면허증 소지자 - 작업치료사: 작업치료사 "
                "면허증 소지자 (우대사항) - 해당분야 근무 경력자 우대: - 해당분야 근무 경력자 전형 방법: 1차. 서류전형 "
                "- 기간: 2026. 12. 2.(수) ~ 2026. 12. 16..(수) 09:00까지 ※ 합격기준 -지원자격 요건 충족자 전원 "
                "-채용인원이 3명 이하의 경우: 자격요건 충족자 10명 초과시 서류심사하여 10명 선발 - 채용인원이 4명 "
                "이상의 경우: 채용인원의 3배수 초과시, 서류심사하여 채용인원의 3배수 선발 2차. 면접전형 - 일시: "
                "2026. 12. 28.(월) - 면접 100% + 가점의 고득점순 - 과락기준: 만점의 60% 미만 득점시 * 세부 내용은 "
                "첨부파일의 채용공고문 참고",
        "masked": "[대구보훈병원] 청년인턴(보건) 채용 공고 구분: 신입+경력 / 고용 형태: 청년인턴(체험형)",
        "inputs": {"links": [], "company": "", "biz_no": "", "country": ""},
        "situations": [{"name": "연락만 받음"}],
        "prob": 0.05,
        "analysis": {"유형": "모름", "위험요소": [], "회사": ["대구보훈병원"], "국가": "", "지역": "", "보수": None},
        "choose": [
            ("check_company", "회사가 실제로 있는지 확인"),
            ("search_web", "공식 홈페이지와 채용 공고를 찾음"),
            ("ask_user", "돈·통장·신분증을 요구받았는지가 판단을 크게 바꿈"),
        ],
        "search": None,
        "answers": _answers(q_unknown=["없음"]),
        "fixed_note": DEMO_NOTE,
        "fixed_results": {
            # 국민연금은 법인 이름(한국보훈복지의료공단)으로 등록되어 '대구보훈병원'으로는 없음
            "check_company": {"국세청": "사업자번호 없음", "국민연금": "없음"},
            # 웹 검색이 돌려준 출처 중 병원 공식 홈페이지와 채용 목록만 남김. 함께 나온 '채용 상세'(nttSn=179660)는
            # 2025-12의 다른 계약직 공고, 알리오 첨부파일은 의사직·약무직 공고라 이 공고의 출처가 아님 (2026-12-07 확인)
            "search_web": {
                "회사찾음": "있음",
                "공식도메인": ["bohun.or.kr"],
                "공식공고": "모름",
                "사기보도": [],
                "출처": [
                    "https://daegu.bohun.or.kr/",
                    "https://www.bohun.or.kr/daegu/na/ntt/selectNttList.do?mi=33151&bbsId=1158",
                ],
            },
        },
    },
    # 악성: Law&Order 구인구직 스팸 신고 문자 conv_3422 (Heedou, CC BY-NC 4.0, T2 사기 쪽). 원본과 다른 곳은
    # 카카오 채널 주소의 경로(같은 모양의 가짜 값 _ooJob)와 지운 신고 흔적('MMS/[제목없음]')뿐
    "demo_scam": {
        "text": "[Web발신]안녕하세요쇼핑몰 상품 후기 작성 도와주실분들 모집중입니다.언제어디서나 폰만으로 하실수 있고, "
                "근무시간은 자율이시고, 장소는 어디든 관계 없습니다.상세내용은 아래 카톡 으로 친절하게 설명 드리겠습니다."
                "하루 35 이상한달 1000 이상당일 지급이라 만족하시는 분들 많으니 부담갖지 마시고 언제든 편하게 "
                "문의주시길 바랍니다.◈ 카카오톡실시간상담 ◈pf.kakao.com/_ooJob/chat인원 : 30분 (선착순 지원 가능하세요)",
        "masked": "안녕하세요쇼핑몰 상품 후기 작성 도와주실분들 모집중입니다.",
        "inputs": {"links": [], "company": "", "biz_no": "", "country": ""},
        "situations": [{"name": "연락만 받음"}],
        "prob": 0.95,
        "analysis": {
            "유형": "부업·팀미션",
            "위험요소": [
                {"이름": "부업 알선·물품 구매", "근거": "쇼핑몰 상품 후기 작성 도와주실분들 모집중입니다"},
                {"이름": "메신저로만 연락", "근거": "상세내용은 아래 카톡 으로 친절하게 설명 드리겠습니다"},
            ],
            "회사": [],
            "국가": "",
            "지역": "",
            "보수": None,
        },
        "choose": [
            ("check_url", "링크가 어디로 가는지 확인"),
            ("ask_user", "먼저 돈을 넣으라고 했는지가 판단을 가장 크게 바꿈"),
        ],
        "search": None,
        "answers": _answers(q_side=["예"]),
        "fixed_note": DEMO_NOTE,
        "fixed_results": {
            "check_url": {
                "[링크1]": {"도메인": "pf.kakao.com", "종류": "보통", "KISA": "없음", "등록일": "1996-12-29",
                           "등록일수": 10935},
            },
        },
    },
}

DEFAULT_ANALYSIS ={"유형": "모름", "위험요소": [], "회사": [], "국가": "", "지역": "", "보수": None}
FAKE_THRESHOLD = 0.5
DEFAULT_PROB = 0.1


def find_example(text: str) -> dict | None:
    """가린 글이 들어 있는 예시를 찾습니다 (Claude 입력 안에 가린 글이 그대로 있음). 화면의 예시(DEMO_EXAMPLES)는
    가린 글의 앞부분(masked)으로 찾음."""
    for example in (*EXAMPLES.values(), *DEMO_EXAMPLES.values()):
        if example["masked"] in text:
            return example
    return None


class FakeClaude:
    """예시 1·2에는 정해 둔 답, 그 밖의 글에는 '모름'. fail에 든 호출은 실패를 흉내냅니다."""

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

    score_threshold = FAKE_THRESHOLD

    def score(self, user: str, timeout: float = 8) -> Reply:
        """B의 판정 보조 (가짜): 예시의 claude_prob (없으면 KcELECTRA와 같은 prob), 그 밖의 글은 DEFAULT_PROB."""
        self._start("score")
        example = find_example(user)
        return Reply(example.get("claude_prob", example["prob"]) if example else DEFAULT_PROB)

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


CHAT_MODELS = {"claude": Claude, "gpt": Gpt, "gemma": Gemma}


def load_claude():
    """언어 모델 (LLM_PROVIDER: claude, gpt, gemma). FAKE_MODELS에 claude가 있으면 어느 것이든 가짜."""
    return FakeClaude() if "claude" in fake_names() else CHAT_MODELS[llm_provider()]()


def load_kcelectra():
    return FakeKcElectra() if "kcelectra" in fake_names() else KcElectra()


def load_tfidf():
    return FakeKcElectra() if "kcelectra" in fake_names() else Tfidf()
