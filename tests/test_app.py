"""9단계: 화면 (가짜 모델과 고정 결과로 예시 1·2를 끝까지, 질문 뒤 처음으로 돌아가지 않음)."""

import json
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
    assert "강한 요소 '현금 수거·전달' (사용자 답) → 높음" in page  # 기획서 4.1의 예시 1
    assert "거래 중단 및 검증: 현금 수거·전달" in page
    assert "q_courier" not in page and "근거: 질문 “모르는 사람에게서" in page  # 내부 질문 이름은 보이지 않음
    assert "법률 자문이 아닙니다" in " ".join(c.value for c in app.caption)


def test_example_2_reaches_question_after_tools(app):
    submit(app, "tune_example_2")
    assert app.session_state.phase == "question"
    app.multiselect(key="answer_multi").select("해당 없음").run()
    app.button(key="answer").click().run()
    page = " ".join(m.value for m in app.markdown)
    assert app.session_state.phase == "done" and "위험도: 주의" in page  # 답으로 요소가 생기지 않음 → 2점
    # 화면에서만 원래 값을 되살림 (기획서 4.2 ⑦)
    url = "https://oo-recruit-hr.com/apply?id=7"
    assert f"링크 확인: [{url}]({url}) KISA 없음, 등록 9일 전" in page  # 주소는 링크로 (조사가 붙어도 안 깨지게)
    assert "[링크1" not in page and "q_fake" not in page
    assert "질문: “이 채용 연락에서 있었던 일을 모두 고르세요” → 해당 없음" in page  # 질문 이름 대신 문장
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


def test_official_guides_shown_when_fetched(monkeypatch, tmp_path):
    # 받은 공식 안내가 있으면 결과 아래에 참고로 보임 (agent/rag.py). 위험도는 그대로
    docs = tmp_path / "docs.jsonl"
    docs.write_text(json.dumps({
        "id": "g01", "title": "[카드뉴스] 현금 수거책 모집 주의", "institution": "경찰청", "url": "https://a.go.kr/1",
        "license": "4유형", "date": "2026-10-01",
        "text": "고액 일당 아르바이트라며 현금을 받아 다른 사람에게 전달하게 하는 것은 보이스피싱 현금 수거책 모집입니다."},
        ensure_ascii=False) + "\n", encoding="utf-8")
    monkeypatch.setenv("FAKE_MODELS", "claude,kcelectra")
    monkeypatch.setenv("TOOL_MODE", "fixed")
    monkeypatch.setenv("SYSTEM_MODE", "B")
    monkeypatch.setenv("CHOOSE_MODE", "claude")
    monkeypatch.setenv("RAG_DOCS", str(docs))
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    submit(at, "tune_example_1")
    at.multiselect(key="answer_multi").select("현금·물건 전달").run()
    at.button(key="answer").click().run()
    page = " ".join(m.value for m in at.markdown)
    assert "위험도: 높음" in page
    assert "비슷한 공식 안내" in " ".join(h.value for h in at.subheader)
    assert "\\[카드뉴스\\] 현금 수거책 모집 주의](https://a.go.kr/1) — 경찰청" in page
    assert "위험도에는 쓰지 않았고" in " ".join(c.value for c in at.caption)


def test_no_guides_section_without_fetched_pages(app, monkeypatch, tmp_path):
    monkeypatch.setenv("RAG_DOCS", str(tmp_path / "없음.jsonl"))
    submit(app, "tune_example_1")
    app.multiselect(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "done"
    assert "비슷한 공식 안내" not in " ".join(h.value for h in app.subheader)

def test_long_source_list_is_cut_to_three(app, monkeypatch):
    # 실제 웹 검색은 결과 URL을 15개까지 돌려줌: 조사 결과의 출처는 3개만 보이고 나머지는 건수로
    from agent.models import EXAMPLES
    urls = [f"https://news{i}.example.com/a" for i in range(5)]
    monkeypatch.setitem(EXAMPLES["tune_example_2"]["fixed_results"]["search_web"], "출처", urls)
    submit(app, "tune_example_2")
    app.multiselect(key="answer_multi").select("해당 없음").run()
    app.button(key="answer").click().run()
    line = next(c.value for c in app.caption if "news0.example.com" in c.value)
    assert "news2.example.com" in line and "news3.example.com" not in line and line.endswith("외 2건")
