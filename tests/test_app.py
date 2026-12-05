"""9단계: 화면 (가짜 모델과 고정 결과로 예시 1·2를 끝까지, 질문 뒤 처음으로 돌아가지 않음)."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra")
    monkeypatch.setenv("TOOL_MODE", "fixed")
    monkeypatch.setenv("SYSTEM_MODE", "B")
    monkeypatch.setenv("CHOOSE_MODE", "claude")
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    return at


def submit(at, example):
    at.button(key=f"example_{example}").click().run()
    at.checkbox(key="agree").check().run()
    at.button(key="go").click().run()


def test_example_1_question_then_result(app):
    submit(app, "tune_example_1")
    assert not app.exception
    assert app.session_state.phase == "question"
    app.multiselect(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "done"
    page = " ".join(m.value for m in app.markdown)
    assert "위험도: 높음" in page
    assert "거래 중단 및 검증: 현금 수거·전달" in page
    assert "법률 자문이 아닙니다" in " ".join(c.value for c in app.caption)


def test_example_2_reaches_question_after_tools(app):
    submit(app, "tune_example_2")
    assert app.session_state.phase == "question"
    app.multiselect(key="answer_multi").select("해당 없음").run()
    app.button(key="answer").click().run()
    page = " ".join(m.value for m in app.markdown)
    assert app.session_state.phase == "done" and "위험도: 주의" in page  # 답으로 요소가 생기지 않음 → 2점
    # 화면에서만 원래 값을 되살림 (기획서 4.2 ⑦)
    assert "링크 확인: https://oo-recruit-hr.com/apply?id=7 KISA 없음, 등록 9일 전" in page
    assert "[링크1" not in page
    captions = " ".join(c.value for c in app.caption)
    assert "정해진 결과 (시연용)" in captions and "KISA 피싱사이트 목록" in captions


def test_answer_with_exclusive_button_is_blocked(app):
    submit(app, "tune_example_1")
    app.multiselect(key="answer_multi").select("현금·물건 전달").select("모르겠음").run()
    assert app.button(key="answer").disabled and app.warning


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
