"""9단계: 화면 (가짜 모델과 고정 결과로 예시 1·2를 끝까지, 질문 뒤 처음으로 돌아가지 않음)."""

import json
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra,ner")
    monkeypatch.setenv("TOOL_MODE", "fixed")
    monkeypatch.setenv("SYSTEM_MODE", "B")
    monkeypatch.setenv("CHOOSE_MODE", "claude")
    monkeypatch.setenv("LLM_PROVIDER", "claude")  # .env가 다른 언어 모델이어도 화면 문장이 같게 (2026-12-07)
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    return at


def fill(at, example):
    """예시 글과 따로 넣을 칸을 채움. 화면 단추가 있는 예시(DEMO_EXAMPLES)는 단추로, 기획서 4.1의 예시 1·2(EXAMPLES)는
    글을 그대로 넣어서 (2026-12-07: 화면 단추가 정상·악성 예시로 바뀜. 4.1의 예시도 글이 같으면 저장해 둔 결과를 씀)."""
    from agent.models import DEMO_EXAMPLES, EXAMPLES

    if example in DEMO_EXAMPLES:
        at.button(key=f"example_{example}").click().run()
        return
    ex = EXAMPLES[example]
    at.text_area(key="text").set_value(ex["text"])
    at.text_input(key="links").set_value(", ".join(ex["inputs"]["links"]))
    for name in ("company", "biz_no", "country"):
        at.text_input(key=name).set_value(ex["inputs"][name])
    at.run()


def submit(at, example):
    fill(at, example)
    at.checkbox(key="agree").check().run()
    at.button(key="go").click().run()


def test_example_1_question_then_result(app):
    submit(app, "tune_example_1")
    assert not app.exception
    assert app.session_state.phase == "question"
    app.pills(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "done"
    page = " ".join(m.value for m in app.markdown)
    assert "위험도: 높음" in page
    # 기획서 4.1의 예시 1. 이유는 목록으로 (2026-12-07 화면 검토)
    assert "이렇게 판단했습니다** → 높음" in page and "- 강한 요소 '현금 수거·전달' (사용자 답)" in page
    assert "거래 중단 및 검증: 현금 수거·전달" in page
    assert "q_courier" not in page and "근거: 질문 “모르는 사람에게서" in page  # 내부 질문 이름은 보이지 않음
    shown = next(m.value for m in app.markdown if "<mark" in m.value)  # 받은 글: 마크다운 기호는 글자 그대로
    assert shown.startswith("<div>") and not set("_[]~*$") & set(shown.replace("<mark title=", ""))
    footer = " ".join(c.value for c in app.caption)
    assert "법률 자문이 아닙니다" in footer and "132(대한법률구조공단)" in footer  # 기획서 7.2
    assert "KcELECTRA" not in footer  # B는 로컬 모델을 쓰지 않음 (A일 때만 학습 데이터를 적음)
    # 위험도 띠 아래 '먼저 할 일': 칸마다 첫 줄 (공통 → 유형), 점수는 띠에 적지 않음 (2026-12-06 화면 검토)
    top = page.index("먼저 할 일")
    assert top < page.index("찾은 곳:")  # 위험 요소 카드보다 위
    assert page.index("더 답하거나 보내지 않기", top) < page.index("일을 시작하지 않기", top)
    assert "(점수" not in page


def test_example_2_reaches_question_after_tools(app):
    submit(app, "tune_example_2")
    assert app.session_state.phase == "question"
    app.pills(key="answer_multi").select("해당 없음").run()
    app.button(key="answer").click().run()
    page = " ".join(m.value for m in app.markdown)
    assert app.session_state.phase == "done" and "위험도: 주의" in page  # 답으로 요소가 생기지 않음 → 2점
    # 화면에서만 원래 값을 되살림 (기획서 4.2 ⑦)
    url = "https://oo-recruit-hr.com/apply?id=7"
    # 주소는 누를 수 없는 코드 글자로 (사기 주소일 수 있음, 2026-12-06 코드 검토). 조사가 붙어도 안 깨지게
    assert f"링크 확인: `{url}` KISA 없음, 등록 9일 전" in page and f"]({url})" not in page
    assert "[링크1" not in page and "q_fake" not in page
    assert "질문: “이 채용 연락에서 있었던 일을 모두 고르세요” → 해당 없음" in page  # 질문 이름 대신 문장
    captions = " ".join(c.value for c in app.caption)
    assert "예시 글에 저장해 둔 결과" in captions and "KISA 피싱사이트 목록" in captions
    assert "시연" not in captions  # 시험용 글이 화면에 보이지 않게 (2026-12-07)


def test_answer_with_exclusive_button_is_blocked(app):
    submit(app, "tune_example_1")
    app.pills(key="answer_multi").select("현금·물건 전달").select("모르겠음").run()
    assert app.button(key="answer").disabled
    assert "'모르겠음'는 다른 답과 함께 고를 수 없습니다" in [w.value for w in app.warning]


def test_fake_models_and_tool_mode_are_shown(app):
    # 가짜 모델이면 모든 화면 위에 알림 (2026-12-06 검토). 고정 결과 모드는 입력 화면에 적지 않음 (2026-12-07: 시연 화면의 시험용 글)
    assert any("시험용 가짜 모델로 실행 중" in w.value for w in app.warning)
    assert not any("시연" in c.value or "TOOL_MODE" in c.value for c in app.caption)


def test_no_fake_banner_with_real_models(monkeypatch):
    # 실제 모델이면 알림이 없음. 가짜 모델 이름이 비었을 때 (모델을 올리지 않게 규칙만 읽는 C 화면으로 봄)
    monkeypatch.setenv("FAKE_MODELS", "")
    monkeypatch.setenv("SYSTEM_MODE", "C")
    monkeypatch.setenv("LOCAL_NER", "off")
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert not at.exception and not any("가짜 모델" in w.value for w in at.warning)


def test_other_text_in_fixed_mode_is_checked_live(app, monkeypatch):
    # TOOL_MODE=fixed에서 예시가 아닌 글: 고정 결과가 없어 'FixedResultMissing'으로 멈추고 글이 지워졌음 (2026-12-06 검토)
    import requests

    def offline(*args, **kwargs):
        raise requests.ConnectionError("시험: 네트워크 없음")

    monkeypatch.setattr(requests.Session, "request", offline)
    text = "[Web발신] 재택 알바 모집 10~18시, 월 250~300만원. 회사 oo물류 대리 카톡 abc_123으로 문의"
    app.text_area(key="text").input(text).run()
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()
    assert not app.exception and not app.error
    assert app.session_state.tools_mode == "live"
    while app.session_state.phase == "question":
        app.button(key="skip").click().run()
    assert app.session_state.phase == "done" and not app.error
    page = " ".join(m.value for m in app.markdown)
    assert "10&#126;18시" in page and "10~18시" not in page  # 받은 글의 '~'가 취소선이 되지 않게
    captions = " ".join(c.value for c in app.caption)
    assert "예시 글에 저장해 둔 결과" not in captions
    assert "유형 (추정)" not in captions  # 가짜 분석의 유형 '모름'은 적지 않음


def test_ask_back_sentence_for_first_contact_without_company(app, monkeypatch):
    # 회사 이름·사업자번호·주소가 없는 첫 연락이 낮음·확인 부족이면 되물을 문장을 복사할 수 있게 (2026-12-06 검토)
    import requests

    from agent import rules

    def offline(*args, **kwargs):
        raise requests.ConnectionError("시험: 네트워크 없음")

    monkeypatch.setattr(requests.Session, "request", offline)
    app.text_area(key="text").input("안녕하세요. 재택 부업 관심 있으시면 연락 주세요").run()
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()
    while app.session_state.phase == "question":
        app.button(key="skip").click().run()
    page = " ".join(m.value for m in app.markdown)
    assert app.session_state.phase == "done" and not app.error
    assert "위험도: 낮음" in page or "위험도: 확인 부족" in page
    assert "추가 확인 사항: 회사 정보 없음" in page
    assert rules.ask_back() in [c.value for c in app.code]


def test_fixed_mode_example_runs_tool_without_fixed_result(app, monkeypatch):
    # 2026-12-07 최종 검토: 고정 결과 모드의 예시에서 실제 Claude가 국가·회사를 찾으면 고정 결과가 없는 조사가 열려
    # '실행 중 오류'로 멈췄음 → 그 조사만 실제로 조회 (여기서는 네트워크를 막아 조회 실패로 끝남)
    import requests

    from agent.models import EXAMPLES

    def offline(*args, **kwargs):
        raise requests.ConnectionError("시험: 네트워크 없음")

    monkeypatch.setattr(requests.Session, "request", offline)
    monkeypatch.delitem(EXAMPLES["tune_example_1"]["fixed_results"], "check_company")  # 이 조사의 고정 결과가 없는 예시
    submit(app, "tune_example_1")
    while app.session_state.phase == "question":
        app.button(key="skip").click().run()
    assert app.session_state.phase == "done" and not app.error and not app.exception
    values = app.session_state.graph.get_state(app.session_state.config).values
    assert values["results"]["check_company"]["mode"] == "live"
    assert values["results"]["search_web"]["mode"] == "fixed"  # 있는 고정 결과는 그대로


def test_text_is_kept_after_error(app, monkeypatch):
    # 질문에 답한 뒤 실행 중 오류로 입력 화면에 돌아오면 글 칸이 비어 있었음 (2026-12-06 검토) → 넣었던 글을 다시 채움
    import agent.nodes
    from agent.models import EXAMPLES

    submit(app, "tune_example_1")
    assert app.session_state.phase == "question"

    def broken(*args, **kwargs):
        raise RuntimeError("시험 오류")

    monkeypatch.setattr(agent.nodes, "parse_answer", broken)
    app.pills(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    # 사용자 문장으로 알리고 예외 원문은 접힌 칸에 (2026-12-07 화면 검토)
    assert app.session_state.phase == "input" and "다시 확인해 주세요" in app.error[0].value
    assert "시험 오류" not in app.error[0].value and any("RuntimeError: 시험 오류" in c.value for c in app.code)
    assert app.text_area(key="text").value == EXAMPLES["tune_example_1"]["text"]
    # 2026-12-07 검토: 회사 칸과 상황도 다시 채움 (전에는 글만, 상황이 '연락만 받음'으로 돌아갔음)
    assert app.text_input(key="company").value == EXAMPLES["tune_example_1"]["inputs"]["company"]
    assert app.multiselect(key="situations").value == ["연락만 받음"]


def interrupted_spinner(*args, **kwargs):
    """기다리는 동안 버튼을 한 번 더 누른 것처럼: 스피너를 닫을 때 Streamlit의 실행 제어 예외(BaseException)를 냄."""
    from contextlib import contextmanager

    from streamlit.runtime.scriptrunner_utils.exceptions import StopException

    @contextmanager
    def spin():
        try:
            yield
        finally:
            raise StopException()

    return spin()


def interrupted_status(*args, **kwargs):
    """진행 표시(st.status)를 닫을 때 실행 제어 예외 (interrupted_spinner와 같음, 에이전트는 2026-12-07부터 st.status)."""
    from contextlib import contextmanager
    from types import SimpleNamespace

    from streamlit.runtime.scriptrunner_utils.exceptions import StopException

    @contextmanager
    def box():
        try:
            yield SimpleNamespace(write=lambda *a, **k: None, update=lambda *a, **k: None)
        finally:
            raise StopException()

    return box()


class StatusStoppedOnWrite:
    """진행 표시에 한 줄을 쓰는 순간 실행 제어 예외: 에이전트가 도는 중간에 버튼을 한 번 더 누른 것처럼."""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def write(self, *args, **kwargs):
        from streamlit.runtime.scriptrunner_utils.exceptions import StopException

        raise StopException()

    def update(self, *args, **kwargs):
        pass


def test_error_survives_second_click_during_wait(app, monkeypatch):
    # 2026-12-07 최종 검토: 오류를 스피너 밖에서 잡아, 스피너를 닫을 때 난 실행 제어 예외가 오류를 덮었음
    # (알림·단계·넣었던 값이 모두 사라지고 빈 입력 화면으로 돌아감)
    import streamlit

    import agent.nodes

    submit(app, "tune_example_1")

    def broken(*args, **kwargs):
        raise RuntimeError("시험 오류")

    monkeypatch.setattr(agent.nodes, "parse_answer", broken)
    monkeypatch.setattr(streamlit, "status", interrupted_status)
    app.pills(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "input" and app.session_state.restore_text
    assert "시험 오류" in app.session_state.error_detail and app.session_state.error


def test_second_click_during_progress_continues_the_run(app, monkeypatch):
    # 2026-12-07: 진행을 단계마다 보이면 도는 중간에 끊길 수 있음 → 단계 'running'에서 마지막 체크포인트부터 이어 감
    import streamlit

    real = streamlit.status
    fill(app, "tune_example_1")
    app.checkbox(key="agree").check().run()
    monkeypatch.setattr(streamlit, "status", StatusStoppedOnWrite)
    app.button(key="go").click().run()
    assert app.session_state.phase == "running"
    monkeypatch.setattr(streamlit, "status", real)
    app.run()
    assert app.session_state.phase == "question" and not app.exception and not app.error


def test_c_error_survives_second_click_during_wait(app, monkeypatch):
    import streamlit

    import agent.baseline

    def broken(*args, **kwargs):
        raise RuntimeError("C 시험 오류")

    monkeypatch.setenv("SYSTEM_MODE", "C")
    monkeypatch.setattr(agent.baseline, "run", broken)
    app.run()
    fill(app, "tune_example_1")
    app.checkbox(key="agree").check().run()
    monkeypatch.setattr(streamlit, "spinner", interrupted_spinner)
    app.button(key="go").click().run()
    assert app.session_state.phase == "input" and "C 시험 오류" in app.session_state.error_detail


def test_situations_are_restored_after_error(app, monkeypatch):
    import agent.nodes

    fill(app, "tune_example_1")
    app.multiselect(key="situations").set_value(["연락만 받음", "돈을 보냄"]).run()
    app.radio(key="reason").set_value(app.radio(key="reason").options[0]).run()
    monkeypatch.setattr(agent.nodes, "parse_answer", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("시험 오류")))
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()
    if app.session_state.phase == "question":
        app.button(key="skip").click().run()
    assert app.session_state.phase == "input"
    assert app.multiselect(key="situations").value == ["연락만 받음", "돈을 보냄"] and app.radio(key="reason").value
    assert not app.warning or all("Session State" not in w.value for w in app.warning)


def test_question_phase_without_question_goes_to_result(app):
    """기다리는 동안 버튼을 다시 누르면 그래프는 끝났는데 단계가 '질문'에 남아 IndexError로 멈췄음 (2026-12-07 검토)."""
    submit(app, "tune_example_1")
    app.pills(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "done"
    app.session_state.phase = "question"  # 다시 누르기로 단계를 정하는 줄이 돌지 않은 상태
    app.run()
    assert not app.exception and app.session_state.phase == "done"


def test_broken_rules_table_is_reported_before_analysis(monkeypatch):
    import agent.rules

    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra,ner")
    monkeypatch.setattr(agent.rules, "link_labels", lambda: (_ for _ in ()).throw(AttributeError("칸이 모자람")))
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert not at.exception and "규칙 표(rules/)를 읽지 못했습니다" in at.error[0].value
    assert not at.button  # 입력 화면을 그리지 않음


def test_langsmith_tracing_is_forced_off(app, monkeypatch):
    import os

    from langsmith.utils import tracing_is_enabled

    monkeypatch.setenv("LANGSMITH_TRACING", "true")  # 셸에 켜 둔 값 (.env의 false보다 앞섬)
    # langsmith가 가장 먼저 보는 이름 (2026-12-07 세 번째 검토: 두 이름만 꺼서 이 값이 앞섰음)
    monkeypatch.setenv("LANGSMITH_TRACING_V2", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING", "true")
    app.run()
    for key in ("LANGSMITH_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
        assert os.environ[key] == "false"
    assert tracing_is_enabled() is False


def test_needs_consent_and_text(app):
    assert app.button(key="go").disabled
    app.checkbox(key="agree").check().run()
    app.text_area(key="text").input("짧은 글").run()
    app.button(key="go").click().run()
    assert app.session_state.phase == "input" and app.error


def test_sub_choice_required(app):
    app.text_area(key="text").input("재택 부업 하루 1시간 월 300만 원 카톡 문의").run()
    app.multiselect(key="situations").unselect("연락만 받음").select("돈을 보냄").run()
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()
    assert app.session_state.phase == "input" and app.error


def test_capture_needs_image_and_its_own_consent(app):
    # 파일 올리기는 AppTest가 흉내내지 못해, 버튼이 막혀 있는지만 봄 (옮기기는 test_models.py)
    assert app.button(key="transcribe").disabled
    app.checkbox(key="agree").check().run()
    assert app.button(key="transcribe").disabled  # 분석 동의와 따로
    app.checkbox(key="agree_capture").check().run()
    assert app.button(key="transcribe").disabled  # 이미지가 없음


def provider_app(monkeypatch, provider: str):
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra,ner")
    monkeypatch.setenv("TOOL_MODE", "fixed")
    monkeypatch.setenv("SYSTEM_MODE", "A2")
    monkeypatch.setenv("LLM_PROVIDER", provider)
    monkeypatch.delenv("GPT_MODEL", raising=False)
    monkeypatch.delenv("GEMMA_MODEL", raising=False)
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    return at


def test_screen_names_the_chosen_model(monkeypatch):
    # 2026-12-07: 언어 모델을 GPT·로컬 Gemma 4로 고를 수 있음. 동의·캡처·출처 문장이 고른 모델을 말함
    from agent.models import GEMMA_MODEL, GPT_MODEL

    gpt = provider_app(monkeypatch, "gpt")
    assert "GPT(OpenAI)에 보내 분석" in gpt.checkbox(key="agree").label
    assert "GPT로 글로 옮기기" in [b.label for b in gpt.button] and "OpenAI" in gpt.checkbox(key="agree_capture").label
    captions = " ".join(c.value for c in gpt.caption)
    assert f"언어 모델: GPT ({GPT_MODEL}, OpenAI)" in captions and "GPT 웹 검색" in captions
    gemma = provider_app(monkeypatch, "gemma")
    consent = gemma.checkbox(key="agree").label
    assert "이 컴퓨터의 Gemma 4(Ollama)로 분석" in consent and "밖으로 보내지 않음" in consent and "웹 검색" not in consent
    # 이미지가 밖으로 나가지 않아 캡처 동의를 따로 받지 않음 (이미지가 없어 단추는 막힘)
    assert not [c for c in gemma.checkbox if c.key == "agree_capture"] and gemma.button(key="transcribe").disabled
    captions = " ".join(c.value for c in gemma.caption)
    assert f"언어 모델: Gemma 4 ({GEMMA_MODEL}, 이 컴퓨터, Ollama)" in captions and "Gemma 4 웹 검색" not in captions
    gemma.button(key="example_demo_scam").click().run()
    gemma.checkbox(key="agree").check().run()
    gemma.button(key="go").click().run()
    assert gemma.session_state.phase in ("question", "done") and not gemma.exception


def test_gemma_without_ollama_says_so(monkeypatch):
    # 실제 Gemma(가짜가 아님)인데 Ollama가 꺼져 있으면 처음 화면에서 알림 (확인마다 '분석 실패'가 되지 않게)
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")  # 아무것도 듣지 않는 곳
    at = provider_app(monkeypatch, "gemma")
    monkeypatch.setenv("FAKE_MODELS", "kcelectra,ner")
    at.run()
    assert any("ollama serve" in e.value for e in at.error)
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    at.run()
    assert any("LLM_PROVIDER" in e.value for e in at.error)


def test_capture_is_local_first(app):
    # 이 컴퓨터 안에서 옮기는 단추는 이미지만 있으면 되고 (동의 없음), Claude로 옮기기는 따로 동의 (2026-12-06 검토)
    from agent import ocr

    labels = [b.label for b in app.button]
    if ocr.available():
        assert app.button(key="transcribe_local").disabled  # 이미지가 없음
        assert labels.index("이 컴퓨터에서 글로 옮기기") < labels.index("Claude로 글로 옮기기")
    else:
        assert "이 컴퓨터에서 글로 옮기기" not in labels
    captions = " ".join(c.value for c in app.caption)
    assert "이 컴퓨터 안의 이름 인식" in captions and "이름 가리기: bespin-global/klue-roberta-base-ner" in captions


def test_official_guides_shown_when_fetched(monkeypatch, tmp_path):
    # 받은 공식 안내가 있으면 결과 아래에 참고로 보임 (agent/rag.py). 위험도는 그대로
    docs = tmp_path / "docs.jsonl"
    docs.write_text(json.dumps({
        "id": "g01", "title": "[카드뉴스] 현금 수거책 모집 주의", "institution": "경찰청", "url": "https://a.go.kr/1",
        "license": "4유형", "date": "2026-10-01",
        "text": "고액 일당 아르바이트라며 현금을 받아 다른 사람에게 전달하게 하는 것은 보이스피싱 현금 수거책 모집입니다."},
        ensure_ascii=False) + "\n", encoding="utf-8")
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra,ner")
    monkeypatch.setenv("TOOL_MODE", "fixed")
    monkeypatch.setenv("SYSTEM_MODE", "B")
    monkeypatch.setenv("CHOOSE_MODE", "claude")
    monkeypatch.setenv("RAG_DOCS", str(docs))
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    submit(at, "tune_example_1")
    at.pills(key="answer_multi").select("현금·물건 전달").run()
    at.button(key="answer").click().run()
    page = " ".join(m.value for m in at.markdown)
    assert "위험도: 높음" in page
    assert "**비슷한 공식 안내 (참고)**" in page
    assert "\\[카드뉴스\\] 현금 수거책 모집 주의](https://a.go.kr/1) — 경찰청" in page
    assert "위험도에는 쓰지 않았고" in " ".join(c.value for c in at.caption)


def test_no_guides_section_without_fetched_pages(app, monkeypatch, tmp_path):
    monkeypatch.setenv("RAG_DOCS", str(tmp_path / "없음.jsonl"))
    submit(app, "tune_example_1")
    app.pills(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "done"
    assert "비슷한 공식 안내" not in " ".join(m.value for m in app.markdown)

def test_long_source_list_is_cut_to_three(app, monkeypatch):
    # 실제 웹 검색은 결과 URL을 15개까지 돌려줌: 조사 결과의 출처는 3개만 보이고 나머지는 건수로
    from agent.models import EXAMPLES
    urls = [f"https://news{i}.example.com/a" for i in range(5)]
    monkeypatch.setitem(EXAMPLES["tune_example_2"]["fixed_results"]["search_web"], "출처", urls)
    submit(app, "tune_example_2")
    app.pills(key="answer_multi").select("해당 없음").run()
    app.button(key="answer").click().run()
    line = next(c.value for c in app.caption if "news0.example.com" in c.value)
    assert "news2.example.com" in line and "news3.example.com" not in line and line.endswith("외 2건")
    # 2026-12-07 최종 검토: 웹 검색이 찾은 주소는 누를 수 없는 코드 글자 (공식 출처만 링크)
    assert "`https://news0.example.com/a`" in line and "](https://news" not in line
    captions = " ".join(c.value for c in app.caption)
    assert "](https://" in captions  # 링크 확인(KISA·RDAP) 같은 공식 출처는 그대로 링크


def test_previous_text_is_not_put_back_after_other_errors(app):
    # 결과 뒤 '다른 글 확인하기'로 빈 칸이 된 다음, 실행 오류가 아닌 알림(캡처 옮기기 실패, 글 확인)에는
    # 앞 검사의 글을 다시 채우지 않음 (2026-12-06 검토: 그대로 '확인하기'를 누르면 앞 글을 다시 분석함)
    submit(app, "tune_example_1")
    app.pills(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    app.button(key="again").click().run()
    assert app.session_state.phase == "input" and not app.text_area(key="text").value
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()  # 빈 글 → 글 확인 오류
    assert app.error and not app.text_area(key="text").value


def test_c_mode_shows_readable_answer(monkeypatch):
    # C (Claude만)의 답이 JSON 그대로 보였음 (2026-12-06 실제 화면 점검): 위험도 띠, 요소와 근거, 할 일로
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra,ner")
    monkeypatch.setenv("TOOL_MODE", "fixed")
    monkeypatch.setenv("SYSTEM_MODE", "C")
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    submit(at, "tune_example_1")
    assert not at.exception and at.session_state.phase == "baseline"
    page = " ".join(m.value for m in at.markdown)
    assert "위험도: 주의" in page and "(Claude가 정함)" in page
    assert "근거: 카톡 oo\\_hr77로 연락 주세요" in page and "[메신저1]" not in page  # 화면에서만 되살림 (_는 글자 그대로)
    assert "연락처: 112" in page and not at.json
    at.button(key="again_c").click().run()
    assert at.session_state.phase == "input"


def test_c_mode_failure_shows_reason(monkeypatch):
    # C가 실패하면 이유를 보이고, 시험과 같은 30초를 줌 (2026-12-06 코드 검토: 8초로는 T1 C 답 180개 중 106개가 넘었음)
    import agent.baseline
    from agent.models import FakeClaude

    seen = {}

    def failing():
        claude = FakeClaude(fail=("baseline",))
        original = claude.baseline

        def baseline(prompt, timeout=30):
            seen["timeout"] = timeout
            return original(prompt, timeout)

        claude.baseline = baseline
        return claude

    monkeypatch.setattr(agent.baseline, "load_claude", failing)
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra,ner")
    monkeypatch.setenv("TOOL_MODE", "fixed")
    monkeypatch.setenv("SYSTEM_MODE", "C")
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    submit(at, "tune_example_1")
    assert not at.exception and at.session_state.phase == "baseline"
    assert [e.value for e in at.error] == ["Claude가 답하지 못했습니다 (가짜 실패)."]
    assert seen["timeout"] == 30


def test_c_mode_failure_reason_is_the_c_note(monkeypatch):
    # 2026-12-07 검토: 이름 인식 실패 메모가 먼저 있으면 그것을 C가 실패한 이유로 보였음
    import agent.baseline

    def run(case, timeout=30, ner=None, redaction=None):
        return {"system": "C", "level": None, "type": None, "raw_factors": [], "response": [], "parse_ok": False,
                "answer": None, "counts": {"claude": 1},
                "notes": ["이름 인식 실패 (가짜): 규칙으로만 가림", "C 실패 (시간 초과)"]}

    monkeypatch.setattr(agent.baseline, "run", run)
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra,ner")
    monkeypatch.setenv("TOOL_MODE", "fixed")
    monkeypatch.setenv("SYSTEM_MODE", "C")
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    submit(at, "tune_example_1")
    assert not at.exception and at.session_state.phase == "baseline"
    assert [e.value for e in at.error] == ["Claude가 답하지 못했습니다 (시간 초과)."]


@pytest.mark.parametrize("mode", ["A", "A2"])
def test_a_mode_names_local_model_data(monkeypatch, mode):
    # A·A2 (에이전트 + 로컬 모델)일 때만 화면 아래에 KcELECTRA 학습 데이터를 적음
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra,ner")
    monkeypatch.setenv("TOOL_MODE", "fixed")
    monkeypatch.setenv("SYSTEM_MODE", mode)
    monkeypatch.setenv("CHOOSE_MODE", "claude")
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert "KcELECTRA 학습: Law&Order" in " ".join(c.value for c in at.caption)


def test_c_mode_error_returns_to_input(monkeypatch):
    # 2026-12-07 세 번째 검토: C 화면만 오류가 나면 오류 화면으로 멈췄음 (에이전트는 입력 화면에 알림)
    import agent.baseline

    def run(case, timeout=30, ner=None, redaction=None):
        raise RuntimeError("깨짐")

    monkeypatch.setattr(agent.baseline, "run", run)
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra,ner")
    monkeypatch.setenv("SYSTEM_MODE", "C")
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    submit(at, "tune_example_1")
    assert not at.exception and at.session_state.phase == "input"
    assert "다시 확인해 주세요" in at.error[0].value and any("RuntimeError: 깨짐" in c.value for c in at.code)


def test_c_mode_screen_uses_the_map_of_the_c_masking(monkeypatch):
    import agent.baseline

    def run(case, timeout=30, ner=None, redaction=None):
        redaction["[전화1]"] = "01099998888"
        return {"system": "C", "level": "주의", "type": "모름", "raw_factors": [], "response": [], "parse_ok": True,
                "answer": {"위험도": "주의", "유형": "모름", "위험요소": [], "대응": []}, "counts": {"claude": 1}, "notes": []}

    monkeypatch.setattr(agent.baseline, "run", run)
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra,ner")
    monkeypatch.setenv("SYSTEM_MODE", "C")
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    submit(at, "tune_example_1")
    assert at.session_state.baseline_map == {"[전화1]": "01099998888"}


def test_broken_model_is_reported_on_the_first_screen(monkeypatch):
    # 2026-12-07 세 번째 검토: A·A2에서 모델·기준값이 없으면 확인하기를 누른 뒤 오류 화면으로 멈췄음
    import agent.models

    monkeypatch.setenv("FAKE_MODELS", "claude,ner")
    monkeypatch.setenv("SYSTEM_MODE", "A2")
    monkeypatch.setattr(agent.models, "KcElectra", lambda: (_ for _ in ()).throw(FileNotFoundError("threshold.json")))
    st.cache_resource.clear()  # 앞 시험이 올려 둔 모델을 쓰지 않게
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert not at.exception and "KcELECTRA 모델을 읽지 못했습니다" in at.error[0].value
    assert not at.button


def test_result_screen_summary_tabs_and_legend(app):
    # 2026-12-07 화면 검토: 위쪽은 위험도·이유·시간·먼저 할 일, 나머지는 탭. 근거 색은 등급마다, 범례
    submit(app, "tune_example_1")
    app.pills(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "done" and not app.exception
    assert [t.label for t in app.tabs] == ["위험 요소", "에이전트가 한 조사", "받은 글", "할 일 전체"]
    captions = " ".join(c.value for c in app.caption)
    assert "걸린 시간" in captions and "조사 0번 · 질문 1번" in captions  # 예시 1은 질문부터 (답으로 높음)
    assert "빨강은 강한 요소" in captions
    page = " ".join(m.value for m in app.markdown)
    assert "font-size:1.35rem" in page and "찾은 곳: 사용자 답" in page and "찾은 곳: 글" not in page
    shown = next(m.value for m in app.markdown if "<mark" in m.value)
    assert "background:#" in shown


def test_question_screen_says_why(app):
    submit(app, "tune_example_1")
    assert app.session_state.phase == "question"
    line = next(c.value for c in app.caption if c.value.startswith("묻는 이유:"))
    assert "지금까지의 위험도:" in line


def test_internal_notes_are_folded(app, monkeypatch):
    # 내부 메모(웹 검색이 버린 주소, 조회 실패의 자세한 이유 등)는 '참고:'로 보이지 않고 '검증 메모'에 접힘
    import requests

    def offline(*args, **kwargs):
        raise requests.ConnectionError("시험: 네트워크 없음")

    monkeypatch.setattr(requests.Session, "request", offline)
    app.text_area(key="text").input("재택 부업 모집. 회사 oo물류. 링크 https://oo-job.example.com 카톡 abc_123").run()
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()
    while app.session_state.phase == "question":
        app.button(key="skip").click().run()
    assert app.session_state.phase == "done" and not app.exception
    shown = [c.value for c in app.caption if c.value.startswith("참고:")]
    assert all(c.startswith(("참고: 이름 인식 실패", "참고: 해외 확인:")) for c in shown)


def test_example_button_resets_other_inputs(app):
    # 2026-12-07 화면 검토: 앞에 넣은 링크·사업자번호가 남으면 예시와 입력이 달라져 지어낸 회사·주소를 실제로 조회했음
    app.text_input(key="links").input("https://other.example.com").run()
    app.text_input(key="biz_no").input("123-45-67890").run()
    app.button(key="example_demo_scam").click().run()
    assert app.text_input(key="links").value == "" and app.text_input(key="biz_no").value == ""
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()
    assert app.session_state.tools_mode == "fixed"


def test_interrupted_answer_continues_from_checkpoint(app):
    # 기다리는 동안 다시 누르면 Streamlit이 실행을 끊음: 단계를 'running'으로 두고 다음 실행에서 이어 감 (2026-12-07)
    from langgraph.types import Command

    submit(app, "tune_example_1")
    assert app.session_state.phase == "question"
    app.session_state["pending"] = Command(resume={"buttons": ["현금·물건 전달"], "waited": 1.0})
    app.session_state["phase"] = "running"
    app.run()
    assert app.session_state.phase == "done" and not app.exception
    assert "위험도: 높음" in " ".join(m.value for m in app.markdown)


def test_screen_tidy_question_chips_reasons_and_report_line(app):
    # 2026-12-07 실제 화면 검토: 예시 단추 이름, 답은 칩, 고른 답이 없으면 답하기를 막음, 조사 카드의 이유는 사용자 말,
    # 높음의 '먼저 할 일'에 신고 번호, 데이터 출처는 접힘
    assert "예시 1: 정상 — 공공기관 채용 공고" in [b.label for b in app.button]
    assert "데이터 출처와 모델" in [e.label for e in app.expander]
    submit(app, "tune_example_1")
    assert app.session_state.config["configurable"]["fixed_question"] == "q_courier"  # 예시 1은 질문을 정해 둠
    assert app.button(key="answer").disabled  # 고른 답이 없음 (건너뛰기와 같아짐)
    app.pills(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "done" and not app.exception
    page = " ".join(m.value for m in app.markdown)
    box = page[page.index("먼저 할 일"):page.index("먼저 할 일") + 600]
    assert "112" in box and "1394" in box


def test_code_reasons_are_in_user_words(app, monkeypatch):
    # 조사 카드에 '정해진 순서', '고를 것이 하나'가 그대로 보였음 (질문 화면만 바꿔 보였음). 위험도가 같으면 '그대로'
    monkeypatch.setenv("CHOOSE_MODE", "fixed")
    app.run()
    submit(app, "tune_example_2")
    app.button(key="skip").click().run()
    reasons = [c.value for c in app.caption if c.value.startswith("고른 이유:")]
    assert reasons and not any("정해진 순서" in r or "고를 것이 하나" in r for r in reasons)
    assert any(r.startswith("고른 이유: 정해 둔 순서대로") for r in reasons)
    assert any(r.startswith("고른 이유: 받은 글에 없는 사실 하나를 알면") for r in reasons)  # 질문
    assert any("위험도 그대로 (" in r for r in reasons) and not any("낮음 → 낮음" in r for r in reasons)


def test_demo_buttons_normal_and_scam(app):
    # 2026-12-07 팀 결정: 화면의 예시 단추는 정상 글과 악성 글 (둘 다 T2의 실제 글). 실제로 조회해 저장한 결과를 쓰고
    # 조사 카드에 그렇게 적음. 질문은 실제 Claude가 고른 유형의 질문으로 정해 둠
    from agent.models import DEMO_EXAMPLES, DEMO_NOTE

    labels = [b.label for b in app.button]
    assert "예시 1: 정상 — 공공기관 채용 공고" in labels and "예시 2: 악성 — 후기 작성 알바 문자" in labels
    assert not any(b.key.startswith("example_tune_") for b in app.button)  # 기획서 4.1의 예시는 단추가 없음
    app.button(key="example_demo_normal").click().run()
    assert app.text_area(key="text").value == DEMO_EXAMPLES["demo_normal"]["text"]
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()
    conf = app.session_state.config["configurable"]
    assert app.session_state.tools_mode == "fixed" and conf["fixed_question"] == "q_unknown"
    assert set(conf["fixed_results"]) == {"check_company", "search_web"} and conf["fixed_note"] == DEMO_NOTE
    app.pills(key="answer_multi").select("없음").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "done" and not app.exception
    assert "위험도: 낮음" in " ".join(m.value for m in app.markdown)
    when = [c.value for c in app.caption if c.value.startswith("조회 시각:")]
    assert when and all(DEMO_NOTE in c for c in when)  # 지어낸 회사라는 문장이 아님
    app.button(key="again").click().run()
    submit(app, "demo_scam")
    assert app.session_state.config["configurable"]["fixed_question"] == "q_side"
    app.pills(key="answer_one").set_value("예").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "done" and not app.exception
    assert "위험도: 높음" in " ".join(m.value for m in app.markdown)


def test_example_2_has_no_fixed_question(app):
    submit(app, "tune_example_2")
    assert "fixed_question" not in app.session_state.config["configurable"]


def test_progress_has_its_own_screen(app, monkeypatch):
    # 2026-12-07: 진행 상자가 입력 칸 전체 아래에 나왔음 → 확인하기를 누르면 진행 상자만 있는 화면
    import streamlit

    fill(app, "tune_example_1")
    app.checkbox(key="agree").check().run()
    monkeypatch.setattr(streamlit, "status", StatusStoppedOnWrite)
    app.button(key="go").click().run()
    assert app.session_state.phase == "running" and not app.text_area and not app.checkbox


def finish_example_1(at, answer="현금·물건 전달"):
    submit(at, "tune_example_1")
    at.pills(key="answer_multi").select(answer).run()
    at.button(key="answer").click().run()
    assert at.session_state.phase == "done"


def reanswer_key(at, edited: int) -> str:
    """질문에 다시 답하기 칩의 이름 (확인마다, 다시 답한 횟수마다 새로)."""
    return f"reanswer_{at.session_state.config['configurable']['thread_id']}_{edited}_multi"


def test_history_keeps_checks_in_this_window_only(app):
    # 2026-12-07: 질문과 답을 지난 확인으로 다시 보고 지움 (이 창의 Session State에만, 파일에 쓰지 않음)
    assert not app.sidebar.markdown  # 첫 화면에는 옆 칸이 없음
    finish_example_1(app)
    app.button(key="again").click().run()
    submit(app, "tune_example_2")
    app.button(key="skip").click().run()
    history = app.session_state.history
    assert len(history) == 2 and app.session_state.phase == "done"
    first, second = history[1], history[0]  # 새 것이 위
    side = " ".join(c.value for c in app.sidebar.caption)
    assert "질문: 모르는 사람에게서 현금이나 물건을 받아" in side and "→ 현금·물건 전달" in side and "→ 건너뜀" in side
    assert "김민수" not in side  # 옆 칸의 글은 가린 모양
    app.button(key=f"open_{first['id']}").click().run()
    assert app.session_state.phase == "done" and "위험도: 높음" in " ".join(m.value for m in app.markdown)
    app.button(key=f"drop_{second['id']}").click().run()
    assert [r["id"] for r in app.session_state.history] == [first["id"]] and app.session_state.phase == "done"
    app.button(key=f"drop_{first['id']}").click().run()  # 보고 있던 확인을 지우면 입력 화면
    assert app.session_state.history == [] and app.session_state.phase == "input" and not app.exception


def test_reanswer_rejudges_from_the_question(app):
    # 2026-12-07: 결과에서 질문에 다시 답하면 질문을 고른 자리에서 갈라져 그 뒤만 다시 판단 (앞의 분석은 그대로)
    finish_example_1(app)
    calls = dict(app.session_state.graph.get_state(app.session_state.config).values["counts"])
    assert app.button(key="reanswer").disabled  # 새 답을 고르지 않음
    app.pills(key=reanswer_key(app, 0)).select("아니요").run()
    app.button(key="reanswer").click().run()
    v = app.session_state.graph.get_state(app.session_state.config).values
    assert app.session_state.phase == "done" and not app.exception
    assert v["answers"] == {"q_courier": ["아니요"]} and v["level"] == "주의"
    assert "위험도: 주의" in " ".join(m.value for m in app.markdown)
    assert v["counts"]["claude"] >= calls["claude"]  # 앞의 분석 호출은 다시 세지 않고 이어서 셈
    rec = app.session_state.history[0]
    assert len(app.session_state.history) == 1 and rec["edited"] == 1
    assert "다시 답함 1번" in " ".join(m.value for m in app.sidebar.markdown)
    app.pills(key=reanswer_key(app, 1)).select("현금·물건 전달").run()  # 다시 처음 답으로 (칩은 새로)
    app.button(key="reanswer").click().run()
    v = app.session_state.graph.get_state(app.session_state.config).values
    assert v["answers"] == {"q_courier": ["현금·물건 전달"]} and v["level"] == "높음"


def test_history_buttons_privacy_wording_and_old_errors(app):
    # 2026-12-07 전체 검토 ③④⑧: 질문 화면에서는 '보기'를 막음(답하지 않은 확인이 사라졌음), 입력 화면에서 쓰던 글은
    # '보기' 뒤에도 남음, 동의·옆 칸은 메모리에 둔다고 적음, 지난 오류 알림은 남지 않음
    finish_example_1(app)
    first = app.session_state.history[0]
    assert "파일에 쓰지 않고 이 창을 열어 둔 동안만 메모리에 둡니다" in " ".join(c.value for c in app.sidebar.caption)
    app.button(key="again").click().run()
    assert "파일에 저장하지 않고" in app.checkbox(key="agree").label
    submit(app, "tune_example_1")
    assert app.session_state.phase == "question"
    assert app.button(key=f"open_{first['id']}").disabled and not app.button(key=f"drop_{first['id']}").disabled
    app.button(key="skip").click().run()
    app.button(key="again").click().run()
    app.text_area(key="text").input("쓰던 글입니다. 아직 확인하지 않았어요").run()
    app.button(key=f"open_{first['id']}").click().run()
    assert app.session_state.phase == "done"
    app.button(key="again").click().run()
    assert app.text_area(key="text").value == "쓰던 글입니다. 아직 확인하지 않았어요"
    app.text_area(key="text").input("").run()
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()
    assert app.error  # 빈 글
    app.button(key=f"open_{first['id']}").click().run()
    app.button(key="again").click().run()
    assert not app.error and not app.exception


def test_deleting_a_check_also_drops_its_raw_input(app):
    # 2026-12-07 전체 검토 ④: 지워도 가리기 전 입력(last_form)과 처음 입력(pending)이 남았음
    submit(app, "tune_example_2")
    app.button(key="skip").click().run()
    rec = app.session_state.history[0]
    assert app.session_state.last_form and app.session_state.form_thread == rec["id"]
    assert app.session_state.pending is None  # 끝나면 처음 입력을 들고 있지 않음
    app.button(key=f"drop_{rec['id']}").click().run()
    assert app.session_state.last_form == {} and app.session_state.phase == "input" and not app.exception


def test_reanswer_failure_keeps_the_result(app, monkeypatch):
    # 2026-12-07 전체 검토 ⑥: 다시 판단하다 실패하면 반쯤 돈 가지를 읽어 지난 확인의 위험도가 틀리고 '보기'가 멈췄음
    from agent import nodes

    finish_example_1(app)
    original = nodes.build_guidance

    def boom(*args, **kwargs):
        raise RuntimeError("대응 표 오류")

    monkeypatch.setattr(nodes, "build_guidance", boom)
    app.pills(key=reanswer_key(app, 0)).select("아니요").run()
    app.button(key="reanswer").click().run()
    assert app.session_state.phase == "done" and not app.exception
    assert "다시 판단하지 못했습니다" in app.error[0].value
    assert "위험도: 높음" in " ".join(m.value for m in app.markdown)
    rec = app.session_state.history[0]
    assert rec["edited"] == 0 and app.sidebar.markdown[0].value.startswith("**높음**")
    monkeypatch.setattr(nodes, "build_guidance", original)  # 고친 뒤에는 같은 칩으로 다시
    app.button(key="reanswer").click().run()
    v = app.session_state.graph.get_state(app.session_state.final).values
    assert v["level"] == "주의" and app.session_state.history[0]["edited"] == 1 and not app.error


def test_reanswer_chips_belong_to_one_check(app):
    # 2026-12-07 전체 검토 ⑦: 한 기록에서 고르고 보내지 않은 새 답이 다른 기록에 넘어가 보였음
    finish_example_1(app)
    first = app.session_state.history[0]
    app.button(key="again").click().run()
    finish_example_1(app)
    app.pills(key=reanswer_key(app, 0)).select("아니요").run()
    app.button(key=f"open_{first['id']}").click().run()
    assert app.pills(key=reanswer_key(app, 0)).value == [] and app.button(key="reanswer").disabled


def test_biz_no_is_checked_before_analysis(app):
    # 2026-12-07 전체 검토 ⑫: '없음'은 '회사 정보 숨김'을 지웠고, 9자리 오타는 '확인 부족'이 됐음
    app.text_area(key="text").input("서류 전달 알바 일당 15만 원, 카톡으로 연락 주세요").run()
    app.text_input(key="biz_no").input("없음").run()
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()
    assert app.session_state.phase == "input" and "10자리" in app.error[0].value and app.session_state.graph is None


def test_links_split_on_spaces_and_commas(app, monkeypatch):
    # 링크 칸을 빈칸으로 나눠 써도 링크 여러 개 ('evil-apply.com good.com'을 주소 하나로 보면 새 도메인을 놓침)
    from agent import privacy

    seen = []

    def record(links):
        seen.append(list(links))
        raise ValueError("시험: 여기서 멈춤")

    monkeypatch.setattr(privacy, "check_links", record)
    app.text_area(key="text").input("재택 알바 모집합니다. 하루 2시간 일당 10만원, 아래 링크에서 지원해 주세요").run()
    app.text_input(key="links").input("evil-apply.com good.com,third.kr， fourth.com").run()
    app.checkbox(key="agree").check().run()
    app.button(key="go").click().run()
    assert seen == [["evil-apply.com", "good.com", "third.kr", "fourth.com"]]
    assert "시험: 여기서 멈춤" in " ".join(e.value for e in app.error)


@pytest.mark.parametrize("name, value", [("TOOL_MODE", "lvie"), ("CHOOSE_MODE", "random")])
def test_bad_mode_shown_on_first_screen(monkeypatch, name, value):
    # 틀린 TOOL_MODE·CHOOSE_MODE는 확인하기를 누른 뒤가 아니라 처음 화면에서 알림
    at = provider_app(monkeypatch, "claude")
    monkeypatch.setenv(name, value)
    at.run()
    assert any(name in e.value and ".env" in e.value for e in at.error)
