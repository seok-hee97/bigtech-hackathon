"""1단계: 가짜 모델과 Claude 호출의 실패 처리 (구현 상세 명세 7장, 11장). 네트워크를 쓰지 않습니다."""

import json

import pytest

from agent import models as M
from agent import rules
from agent.state import Analysis

EX1, EX2 = M.EXAMPLES["tune_example_1"], M.EXAMPLES["tune_example_2"]


def test_fake_analysis_example_1():
    reply = M.FakeClaude().analyze(f"[받은 글]\n<받은글>{EX1['masked']}</받은글>")
    assert reply.value == EX1["analysis"]
    assert reply.calls == 1


def test_fake_analysis_other_text():
    reply = M.FakeClaude().analyze("<받은글>안녕하세요 편의점 주말 알바 구합니다</받은글>")
    assert reply.value["유형"] == "모름" and reply.value["위험요소"] == []


def test_fake_choose_example_2_sequence():
    claude = M.FakeClaude()
    summary = f"<받은글>{EX2['masked']}</받은글>"
    choices = ["check_company", "check_url", "search_web", "ask_user", "finish"]
    picked = []
    for _ in range(3):
        action = claude.choose(summary, choices).value["행동"]
        picked.append(action)
        choices.remove(action)
    assert picked == ["search_web", "check_url", "ask_user"]


def test_fake_choose_other_text_uses_fixed_order():
    reply = M.FakeClaude().choose("<받은글>x</받은글>", ["check_url", "ask_user", "finish"])
    assert reply.value["행동"] == "ask_user"


def test_fake_search_and_summary():
    claude = M.FakeClaude()
    text, sources = claude.search("회사 이름: ○○전자").value
    assert sources[0]["url"] == "https://oo.co.kr/recruit"
    assert claude.summarize(text + sources[0]["url"]).value == EX2["search"]
    assert claude.summarize("못 찾음").value["회사찾음"] == "없음"


def test_transcribe_checks_image_and_sends_it_once(monkeypatch):
    with pytest.raises(ValueError, match="PNG"):
        M.check_image(b"x", "application/pdf")
    with pytest.raises(ValueError, match="5MB"):
        M.check_image(b"x" * (M.MAX_IMAGE_BYTES + 1), "image/png")
    assert M.FakeClaude().transcribe(b"png", "image/png").value["글"] == EX1["text"]
    blocks = M.image_message(b"\x89PNG", "image/png")
    assert blocks[0]["source"] == {"type": "base64", "media_type": "image/png", "data": "iVBORw=="}

    from agent.state import Transcript

    sent = []

    class Runnable:
        def invoke(self, messages):
            sent.append(messages)
            return {"raw": _Raw("end_turn"), "parsed": Transcript(글="상대: 재택 부업 안내"), "parsing_error": None}

    claude = M.Claude()
    monkeypatch.setattr(claude, "_llm", lambda *a, **k: _LLM(Runnable()))
    reply = claude.transcribe(b"\x89PNG", "image/png")
    assert reply.value == {"글": "상대: 재택 부업 안내"} and reply.calls == 1
    assert sent[0][0].content == M.prompts.TRANSCRIBE_SYSTEM and sent[0][1].content[0]["type"] == "image"


def test_fake_failure():
    with pytest.raises(M.ClaudeFailed):
        M.FakeClaude(fail=("choose",)).choose("x", ["ask_user", "finish"])


def test_fake_kcelectra():
    k = M.FakeKcElectra()
    assert k.threshold == 0.5
    assert k.prob(EX1["masked"]) == 0.9 > k.threshold
    assert k.prob(EX2["masked"]) == 0.2 < k.threshold
    assert k.prob("다른 글") == M.DEFAULT_PROB


def test_examples_follow_rules():
    buttons = {qid: {b["button"] for b in q["buttons"]} for qid, q in rules.questions().items()}
    for example in M.EXAMPLES.values():
        Analysis.model_validate(example["analysis"])
        assert set(example["answers"]) == set(buttons)
        for qid, picked in example["answers"].items():
            assert set(picked) <= buttons[qid], (qid, picked)


def test_fake_names(monkeypatch):
    monkeypatch.setattr(M, "load_dotenv", lambda *_: None)
    monkeypatch.setenv("FAKE_MODELS", "kcelectra, claude")
    assert M.fake_names() == {"kcelectra", "claude"}
    assert isinstance(M.load_claude(), M.FakeClaude)
    monkeypatch.setenv("FAKE_MODELS", "gemma")
    with pytest.raises(ValueError):
        M.fake_names()


# ── 진짜 Claude의 실패 처리 (가짜 응답으로) ──────────────


class _Raw:
    def __init__(self, stop):
        self.response_metadata = {"stop_reason": stop}


class _Runnable:
    def __init__(self, outs):
        self.outs = list(outs)
        self.n = 0

    def invoke(self, _messages):
        self.n += 1
        out = self.outs.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


class _LLM:
    def __init__(self, runnable):
        self.runnable = runnable

    def with_structured_output(self, *a, **k):
        return self.runnable


def _claude_with(monkeypatch, outs):
    runnable = _Runnable(outs)
    claude = M.Claude()
    monkeypatch.setattr(claude, "_llm", lambda *a, **k: _LLM(runnable))
    return claude, runnable


def _ok(stop="end_turn"):
    return {"raw": _Raw(stop), "parsed": Analysis.model_validate(EX1["analysis"]), "parsing_error": None}


def _bad(stop="end_turn"):
    return {"raw": _Raw(stop), "parsed": None, "parsing_error": ValueError("x")}


def test_structured_ok(monkeypatch):
    claude, _ = _claude_with(monkeypatch, [_ok()])
    reply = claude.analyze("x", timeout=8)
    assert reply.value == EX1["analysis"] and reply.calls == 1


def test_structured_retries_shape_once(monkeypatch):
    claude, runnable = _claude_with(monkeypatch, [_bad(), _ok()])
    assert claude.analyze("x", timeout=8).calls == 2
    claude, runnable = _claude_with(monkeypatch, [_bad(), _bad()])
    with pytest.raises(M.ClaudeFailed) as e:
        claude.analyze("x", timeout=8)
    assert e.value.reason == "모양 오류" and e.value.calls == 2 and runnable.n == 2


def test_structured_stop_reason(monkeypatch):
    # 거절은 한 번 다시 시도 (A.7 '위와 같음'), max_tokens는 다시 해도 같아 바로 실패
    claude, _ = _claude_with(monkeypatch, [_ok("refusal"), _ok()])
    assert claude.analyze("x", timeout=8).calls == 2
    claude, _ = _claude_with(monkeypatch, [_ok("refusal"), _ok("refusal")])
    with pytest.raises(M.ClaudeFailed, match="refusal") as e:
        claude.analyze("x", timeout=8)
    assert e.value.calls == 2
    claude, runnable = _claude_with(monkeypatch, [_ok("max_tokens"), _ok()])
    with pytest.raises(M.ClaudeFailed, match="max_tokens") as e:
        claude.analyze("x", timeout=8)
    assert e.value.calls == 1 and runnable.n == 1


def test_structured_api_errors(monkeypatch):
    import anthropic
    import httpx

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    # 한 번 다시 시도하고, 다시 부른 것도 호출 수에 셈
    claude, _ = _claude_with(monkeypatch, [anthropic.APITimeoutError(request), _ok()])
    assert claude.analyze("x", timeout=8).calls == 2
    claude, _ = _claude_with(monkeypatch, [anthropic.APITimeoutError(request)] * 2)
    with pytest.raises(M.ClaudeFailed, match="시간 초과") as e:
        claude.analyze("x", timeout=8)
    assert e.value.calls == 2
    claude, _ = _claude_with(monkeypatch, [anthropic.APIConnectionError(request=request)] * 2)
    with pytest.raises(M.ClaudeFailed, match="API 오류"):
        claude.analyze("x", timeout=8)


def test_llm_settings(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    llm = M.Claude()._llm("choose", timeout=8)
    assert llm.model == M.CLAUDE_MODEL == "claude-haiku-5-5"
    assert llm.reasoning_effort == "low" and llm.max_tokens == 1000
    assert llm.default_request_timeout == 8 and llm.max_retries == 0  # 다시 시도는 _structured가 셈
    assert M.Claude()._llm("analyze", timeout=30).reasoning_effort == "medium"


def test_parse_search():
    content = [
        {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "q"}},
        {"type": "web_search_tool_result", "tool_use_id": "s1", "content": [
            {"type": "web_search_result", "url": "https://oo.co.kr", "title": "○○전자"},
        ]},
        {"type": "text", "text": "찾음"},
    ]
    assert M.parse_search(content, "찾음") == ("찾음", [{"url": "https://oo.co.kr", "title": "○○전자"}])
    error = [{"type": "web_search_tool_result", "tool_use_id": "s1",
              "content": {"type": "web_search_tool_result_error", "error_code": "max_uses_exceeded"}}]
    with pytest.raises(M.ClaudeFailed, match="max_uses_exceeded"):
        M.parse_search(error, "")
    # 앞 검색이 끝난 뒤 한도를 넘긴 검색만 실패: 앞 결과로 감 (2026-12-06 실제 화면 점검)
    assert M.parse_search(content + error, "찾음") == ("찾음", [{"url": "https://oo.co.kr", "title": "○○전자"}])
    other = [{"type": "web_search_tool_result", "tool_use_id": "s2",
              "content": {"type": "web_search_tool_result_error", "error_code": "unavailable"}}]
    with pytest.raises(M.ClaudeFailed, match="unavailable"):
        M.parse_search(content + other, "찾음")


@pytest.mark.live
def test_live_analysis_example_1():
    """실제 Claude로 예시 1의 분석 (키 필요, 몇 원 듦)."""
    from agent.prompts import ANALYSIS_SYSTEM  # noqa: F401  (문장이 불러와지는지)

    user = f"[지금 상황]\n연락만 받음\n[받은 글]\n<받은글>{EX1['masked']}</받은글>"
    reply = M.Claude().analyze(user, timeout=30)
    assert reply.value["유형"] in {t for t in Analysis.model_fields["유형"].annotation.__args__}


def test_load_ner(monkeypatch):
    # 로컬 이름 인식: LOCAL_NER=off이면 없음, FAKE_MODELS에 ner가 있으면 가짜 (2026-12-06)
    monkeypatch.setenv("FAKE_MODELS", "ner")
    monkeypatch.setenv("LOCAL_NER", "on")
    assert isinstance(M.load_ner(), M.FakeNer)
    monkeypatch.setenv("LOCAL_NER", "off")
    assert M.load_ner() is None
    monkeypatch.setenv("FAKE_MODELS", "")
    monkeypatch.setenv("LOCAL_NER", "on")
    ner = M.load_ner()
    assert isinstance(ner, M.LocalNer) and ner._nlp is None  # 처음 부를 때 올림
    assert ner.names("  ") == []


def test_local_ner_load_failure_is_ner_failed():
    def boom(*a, **k):
        raise OSError("인터넷 없음")

    with pytest.raises(M.NerFailed, match="모델을 불러오지 못함: OSError"):
        M.LocalNer(loader=boom).names("받는분 윤서연")


def _ner_cached() -> bool:
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return False
    return isinstance(try_to_load_from_cache(M.NER_MODEL, "config.json", revision=M.NER_REVISION), str)


@pytest.mark.skipif(not _ner_cached(), reason="이름 인식 모델을 받아 두지 않음 (처음 화면을 띄우면 받음)")
def test_local_ner_on_names_and_shop_names():
    # 실제 모델 (2026-12-06 고를 때와 같은 몇 문장): 이름은 가리고 회사·가게 이름은 그대로
    from agent.privacy import mask

    ner = M.LocalNer()
    find = M.name_finder(ner, [])
    assert mask("담당 박서준에게 연락주세요. 받는분 윤서연", names=find)["masked_text"] == "담당 [이름1]에게 연락주세요. 받는분 [이름2]"
    for text in ("누리테크 인사팀입니다", "이삭토스트 아르바이트", "정관장 판매 사원", "고수익 보장 재택", "배민 라이더 모집"):
        assert mask(text, names=find)["masked_text"] == text, text



def test_weights_mark_changes_with_the_model(tmp_path):
    d = tmp_path / "model"
    d.mkdir()
    (d / "config.json").write_text("{}", encoding="utf-8")
    (d / "model.safetensors").write_bytes(b"a" * 100)
    first = M.weights_mark(d)
    assert M.weights_mark(d) == first
    (d / "model.safetensors").write_bytes(b"b" * 100)  # 크기가 같아도 내용이 다르면 다름
    assert M.weights_mark(d) != first
    one = tmp_path / "tfidf.joblib"
    one.write_bytes(b"x" * 10)
    assert len(M.weights_mark(one)) == 16 and M.FakeKcElectra.fingerprint == "fake"


def test_local_models_read_threshold_next_to_their_folder(tmp_path, monkeypatch):
    # 2026-12-07 검토: 다른 폴더(후보·백업)의 모델에도 늘 models/threshold.json의 기준값이 붙었음
    import joblib
    import transformers

    folder = tmp_path / "candidate"
    (folder / "kcelectra").mkdir(parents=True)
    (folder / "kcelectra" / "config.json").write_text("{}", encoding="utf-8")
    (folder / "threshold.json").write_text(json.dumps({"kcelectra": 0.25, "tfidf": 0.75}), encoding="utf-8")
    joblib.dump({"not": "a model"}, folder / "tfidf.joblib")

    class Loaded:
        def eval(self):
            return self

    monkeypatch.setattr(transformers.AutoTokenizer, "from_pretrained", lambda *a, **k: object())
    monkeypatch.setattr(transformers.AutoModelForSequenceClassification, "from_pretrained", lambda *a, **k: Loaded())
    assert M.KcElectra(folder / "kcelectra").threshold == 0.25
    assert M.Tfidf(folder / "tfidf.joblib").threshold == 0.75
