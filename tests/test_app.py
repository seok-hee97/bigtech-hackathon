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
    shown = next(m.value for m in app.markdown if "<mark" in m.value)  # 받은 글: 마크다운 기호는 글자 그대로
    assert shown.startswith("<div>") and not set("_[]~*$") & set(shown.replace("<mark title=", ""))
    footer = " ".join(c.value for c in app.caption)
    assert "법률 자문이 아닙니다" in footer and "132(대한법률구조공단)" in footer  # 기획서 7.3
    assert "KcELECTRA" not in footer  # B는 로컬 모델을 쓰지 않음 (A일 때만 학습 데이터를 적음)
    # 위험도 띠 아래 '먼저 할 일': 칸마다 첫 줄 (공통 → 유형), 점수는 띠에 적지 않음 (2026-12-06 화면 검토)
    top = page.index("먼저 할 일")
    assert top < page.index("찾은 곳:")  # 위험 요소 카드보다 위
    assert page.index("더 답하거나 보내지 않기", top) < page.index("일을 시작하지 않기", top)
    assert "(점수" not in page


def test_example_2_reaches_question_after_tools(app):
    submit(app, "tune_example_2")
    assert app.session_state.phase == "question"
    app.multiselect(key="answer_multi").select("해당 없음").run()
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
    assert "정해진 결과 (시연용)" in captions and "KISA 피싱사이트 목록" in captions


def test_answer_with_exclusive_button_is_blocked(app):
    submit(app, "tune_example_1")
    app.multiselect(key="answer_multi").select("현금·물건 전달").select("모르겠음").run()
    assert app.button(key="answer").disabled
    assert "'모르겠음'는 다른 답과 함께 고를 수 없습니다" in [w.value for w in app.warning]


def test_fake_models_and_tool_mode_are_shown(app):
    # 가짜 모델이면 모든 화면 위에 알림, 고정 결과 모드는 입력 화면에 한 줄 (2026-12-06 검토)
    assert any("시험용 가짜 모델로 실행 중" in w.value for w in app.warning)
    assert any(c.value.startswith("시연 모드: 예시 글은 정해진 조사 결과") for c in app.caption)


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
    assert "정해진 결과 (시연용)" not in captions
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


def test_example_3_first_contact_asks_only(app, monkeypatch):
    # 시연용 예시 3 (2026-12-07): 회사 정보도 링크도 없는 재택 부업 첫 연락은 조사 없이 질문만 함. 가짜 답은 12/7 실제
    # 실행을 따름: 글의 요소로 2점 → 규칙만으로 주의. 실제 KcELECTRA 확률이 기준값 아래였으므로 A2가 올린 것이 아님
    monkeypatch.setenv("SYSTEM_MODE", "A2")
    app.run()
    submit(app, "demo_example_3")
    assert app.session_state.phase == "question" and not app.exception
    assert "돈을 넣으라고" in " ".join(m.value for m in app.markdown)  # 부업·팀미션의 질문 (q_side)
    app.radio(key="answer_one").set_value("모르겠음").run()
    app.button(key="answer").click().run()
    page = " ".join(m.value for m in app.markdown)
    assert app.session_state.phase == "done" and not app.error
    assert "위험도: 주의" in page and "로컬 모델 참고" not in page
    assert "보통 요소 '부업 알선·물품 구매'" in page and "friend\\_work24" in page  # 화면에서는 메신저 ID를 되살림
    values = app.session_state.graph.get_state(app.session_state.config).values
    assert not values.get("results") and not values.get("local_raised")  # 회사·링크·국가가 없어 조사하지 않음


def test_fixed_mode_example_runs_tool_without_fixed_result(app, monkeypatch):
    # 2026-12-07 최종 검토: 고정 결과 모드의 예시에서 실제 Claude가 국가·회사를 찾으면 고정 결과가 없는 조사가 열려
    # '실행 중 오류'로 멈췄음 → 그 조사만 실제로 조회 (여기서는 네트워크를 막아 조회 실패로 끝남)
    import requests

    from agent.models import EXAMPLES

    def offline(*args, **kwargs):
        raise requests.ConnectionError("시험: 네트워크 없음")

    monkeypatch.setattr(requests.Session, "request", offline)
    monkeypatch.setitem(EXAMPLES["demo_example_3"], "analysis", {**EXAMPLES["demo_example_3"]["analysis"], "국가": "캄보디아"})
    submit(app, "demo_example_3")
    while app.session_state.phase == "question":
        app.button(key="skip").click().run()
    assert app.session_state.phase == "done" and not app.error and not app.exception
    values = app.session_state.graph.get_state(app.session_state.config).values
    assert values["results"]["check_overseas"]["mode"] == "live"


def test_text_is_kept_after_error(app, monkeypatch):
    # 질문에 답한 뒤 실행 중 오류로 입력 화면에 돌아오면 글 칸이 비어 있었음 (2026-12-06 검토) → 넣었던 글을 다시 채움
    import agent.nodes
    from agent.models import EXAMPLES

    submit(app, "tune_example_1")
    assert app.session_state.phase == "question"

    def broken(*args, **kwargs):
        raise RuntimeError("시험 오류")

    monkeypatch.setattr(agent.nodes, "parse_answer", broken)
    app.multiselect(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "input" and "시험 오류" in app.error[0].value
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


def test_error_survives_second_click_during_wait(app, monkeypatch):
    # 2026-12-07 최종 검토: 오류를 스피너 밖에서 잡아, 스피너를 닫을 때 난 실행 제어 예외가 오류를 덮었음
    # (알림·단계·넣었던 값이 모두 사라지고 빈 입력 화면으로 돌아감)
    import streamlit

    import agent.nodes

    submit(app, "tune_example_1")

    def broken(*args, **kwargs):
        raise RuntimeError("시험 오류")

    monkeypatch.setattr(agent.nodes, "parse_answer", broken)
    monkeypatch.setattr(streamlit, "spinner", interrupted_spinner)
    app.multiselect(key="answer_multi").select("현금·물건 전달").run()
    app.button(key="answer").click().run()
    assert app.session_state.phase == "input" and app.session_state.restore_text
    assert "시험 오류" in app.session_state.error


def test_c_error_survives_second_click_during_wait(app, monkeypatch):
    import streamlit

    import agent.baseline

    def broken(*args, **kwargs):
        raise RuntimeError("C 시험 오류")

    monkeypatch.setenv("SYSTEM_MODE", "C")
    monkeypatch.setattr(agent.baseline, "run", broken)
    app.run()
    app.button(key="example_tune_example_1").click().run()
    app.checkbox(key="agree").check().run()
    monkeypatch.setattr(streamlit, "spinner", interrupted_spinner)
    app.button(key="go").click().run()
    assert app.session_state.phase == "input" and "C 시험 오류" in app.session_state.error


def test_situations_are_restored_after_error(app, monkeypatch):
    import agent.nodes

    app.button(key="example_tune_example_1").click().run()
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
    app.multiselect(key="answer_multi").select("현금·물건 전달").run()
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


def test_capture_is_local_first(app):
    # 노트북 안에서 옮기는 단추는 이미지만 있으면 되고 (동의 없음), Claude로 옮기기는 따로 동의 (2026-12-06 검토)
    from agent import ocr

    labels = [b.label for b in app.button]
    if ocr.available():
        assert app.button(key="transcribe_local").disabled  # 이미지가 없음
        assert labels.index("노트북에서 글로 옮기기") < labels.index("Claude로 글로 옮기기")
    else:
        assert "노트북에서 글로 옮기기" not in labels
    captions = " ".join(c.value for c in app.caption)
    assert "노트북 안의 이름 인식" in captions and "이름 가리기: bespin-global/klue-roberta-base-ner" in captions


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
    # 2026-12-07 최종 검토: 웹 검색이 찾은 주소는 누를 수 없는 코드 글자 (공식 출처만 링크)
    assert "`https://news0.example.com/a`" in line and "](https://news" not in line
    captions = " ".join(c.value for c in app.caption)
    assert "](https://" in captions  # 링크 확인(KISA·RDAP) 같은 공식 출처는 그대로 링크


def test_previous_text_is_not_put_back_after_other_errors(app):
    # 결과 뒤 '다른 글 확인하기'로 빈 칸이 된 다음, 실행 오류가 아닌 알림(캡처 옮기기 실패, 글 확인)에는
    # 앞 검사의 글을 다시 채우지 않음 (2026-12-06 검토: 그대로 '확인하기'를 누르면 앞 글을 다시 분석함)
    submit(app, "tune_example_1")
    app.multiselect(key="answer_multi").select("현금·물건 전달").run()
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
    assert "실행 중 오류: RuntimeError: 깨짐" in at.error[0].value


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
