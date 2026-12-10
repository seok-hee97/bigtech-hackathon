"""청년 구직 사기 검증 에이전트 화면 (기획서 부록 D 9단계).

streamlit run app.py
Streamlit은 버튼을 누를 때마다 처음부터 다시 실행되므로, 그래프와 저장소는 st.session_state에 두고
KcELECTRA는 st.cache_resource로 한 번만 올립니다. 질문에 답하면 Command(resume=...)로 이어 갑니다.
"""

from __future__ import annotations

import os
import re
import time
import uuid

import streamlit as st
from langgraph.types import Command
from langsmith import tracing_context
from langsmith import utils as _ls_utils

from agent import ocr, rag, rules, score
from agent.graph import build, choose_mode, run_config, service_waits, system_mode
from agent.models import (DEMO_EXAMPLES, EXAMPLES, NER_MODEL, ClaudeFailed, NerFailed, check_image, fake_names,
                          llm_local, llm_model, llm_name, llm_org, llm_provider, load_claude, load_kcelectra, load_ner)
from agent.nodes import answer_problem, first_steps, question_payload
from agent.privacy import (FROM_WORDS, GRADE_WORDS, QUESTION_WHY, TOOL_LABELS, check_biz_no, check_links, confirmed_line,
                           level_items, md_plain, progress_line, progress_seed, reason_words, screen_result_line,
                           screen_text, unmask, unsure_line)
from agent.score import TRAVEL_NOTE
from agent.state import (CELL_ASK_BACK, CLAUDE_MODES, LOCAL_MODES, Handed, Reason, Sent, Situation, SituationIn,
                         check_situations, check_text)
from agent.tools import Tools, mofa_page, tool_mode

LEVEL_COLORS = {"높음": "#c62828", "주의": "#ef6c00", "낮음": "#2e7d32", "확인 부족": "#616161"}
def data_sources() -> str:
    # 웹 검색은 고른 언어 모델의 것 (Gemma 4는 웹 검색이 없어 예시 글에 저장해 둔 결과만, 2026-12-07)
    web = "예시 글에 저장해 둔 웹 검색 결과" if llm_local() else f"{llm_name()} 웹 검색"
    return ("국세청 사업자 상태조회 · 국민연금 가입 사업장 · 외교부 여행경보 · 월드잡플러스 해외취업 모집공고 (공공데이터포털), "
            f"KISA 피싱사이트 목록, RDAP (도메인 등록일), {web}, 법령·정부 보도자료 (각 항목의 링크).")


def model_line() -> str:
    """쓰는 언어 모델 (LLM_PROVIDER, 2026-12-07: Claude 말고 GPT·로컬 Gemma 4도 고를 수 있음)."""
    return f"언어 모델: {llm_name()} ({llm_model()}, {llm_org()})."

# KcELECTRA는 A·A2 구성에서만 씀 (최종 구성 A2, 12/7). B·C의 화면에 학습 데이터를 적으면 결과에 쓴 것처럼 보임 (2026-12-06 화면 검토)
KCELECTRA_SOURCES = (
    "KcELECTRA 학습: Law&Order (Heedou, CC BY-NC 4.0, 구인구직 문자만 고르고 개인정보를 가림), 공공기관 채용정보 (잡알리오)"
)
NER_SOURCES = f"이름 가리기: {NER_MODEL} (KLUE 개체명 인식으로 학습, CC BY-NC 4.0, 이 컴퓨터 안에서 돎)."

st.set_page_config(page_title="구직 사기 검증", page_icon="🔎", layout="centered")


@st.cache_resource
def kcelectra():
    return load_kcelectra()


@st.cache_resource
def name_model():
    """로컬 이름 인식 (LOCAL_NER=off이면 None). 한 번 올려 두어 첫 확인의 40초에 모델 올리는 시간(7초쯤)이 들지 않게."""
    model = load_ner()
    if model is not None:
        try:
            model.names("이름 확인")
        except NerFailed:  # 실패는 확인할 때 다시 시도하고 notes에 적음 (규칙으로만 가림)
            pass
    return model


@st.cache_resource
def warm_gemma(model: str) -> bool:
    """로컬 Gemma 4를 메모리에 올려 둠 (모델마다 한 번). 처음 올리는 데 10초쯤 걸려 첫 확인의 분석이 15초 대기를 넘겼음
    (2026-12-07, gemma4:e2b 첫 분석 15.4초, 그 뒤 5~6초). 실패하면 예외 (캐시에 남지 않아 Ollama를 켠 뒤 다시 됨)."""
    load_claude().warm()
    return True


@st.cache_resource
def guide_index(path: str):
    return rag.Index.load(path or None)


def new_graph(tools_mode: str | None = None):
    claude = load_claude()
    model = kcelectra() if system_mode() in LOCAL_MODES else None
    # 시연 화면은 고정 결과가 없는 조사를 실제로 조회 (fallback_live, 2026-12-07 최종 검토)
    # B는 로컬 모델 자리에 Claude 확률 (판정 보조, 기획서 6.2 'B')
    return build(claude=claude, kcelectra=model, tools=Tools(mode=tools_mode, claude=claude, fallback_live=True),
                 ner=name_model(), claude_signal=system_mode() in CLAUDE_MODES)


def state():
    ss = st.session_state
    ss.setdefault("phase", "input")  # input → running → question → running → done
    ss.setdefault("graph", None)
    ss.setdefault("config", None)
    ss.setdefault("shown_at", 0.0)
    ss.setdefault("error", "")
    ss.setdefault("error_detail", "")  # 예외 원문 (접힌 칸에만, 2026-12-07 화면 검토)
    ss.setdefault("last_form", {})
    ss.setdefault("restore_text", False)
    ss.setdefault("pending", None)  # 그래프에 넣을 값 (처음 입력 또는 질문의 답). 실행이 끊기면 이어 갈 때 씀
    ss.setdefault("elapsed", 0.0)  # 에이전트가 돈 시간 (질문에 답하는 시간은 빼고)
    ss.setdefault("question", None)  # 이번 확인의 질문 자리 {config, shown_at, elapsed}: 질문에 다시 답할 때 씀
    ss.setdefault("edited", 0)  # 질문에 다시 답한 횟수
    ss.setdefault("history", [])  # 지난 확인 (이 창의 Session State, 곧 이 창을 연 동안의 메모리에만. 파일에 쓰지 않음)
    ss.setdefault("final", None)  # 끝난 결과의 체크포인트 (결과 화면·지난 확인이 읽음. 다시 답하다 실패한 가지를 읽지 않게)
    ss.setdefault("form_thread", None)  # last_form(가리기 전 입력)이 어느 확인의 것인지 (삭제할 때 함께 지움)
    return ss


def set_error(ss, message: str, detail: str = "") -> None:
    ss.error, ss.error_detail = message, detail


def error_box(ss) -> None:
    if ss.error:
        st.error(ss.error)
        if ss.error_detail:
            with st.expander("자세한 오류"):
                st.code(ss.error_detail, language=None, wrap_lines=True)


def friendly_error(e: BaseException) -> str:
    """예외를 사용자 문장으로 (2026-12-07 화면 검토: 'APIConnectionError: …'처럼 원문이 보였음). 원문은 접힌 칸에."""
    name, text = type(e).__name__, str(e)
    llm, provider = llm_name(), llm_provider()
    if provider == "gemma" and ("Connection" in name or "not found" in text):
        why = (f"이 컴퓨터의 Ollama에서 {llm}을 부르지 못했습니다 (ollama serve로 켜고, ollama pull {llm_model()}로 "
               "모델을 받아 주세요. 다른 이름이면 .env의 GEMMA_MODEL).")
    elif "Authentication" in name or "api_key" in text.lower() or "API key" in text:
        key = {"claude": "ANTHROPIC_API_KEY", "gpt": "OPENAI_API_KEY"}.get(provider, "")
        why = f"{llm} API 키를 읽지 못했습니다 (.env의 {key})."
    elif any(k in name for k in ("RateLimit", "Overloaded", "InternalServer", "ServiceUnavailable")) or "529" in text:
        why = f"{llm} 서버가 바쁩니다. 잠시 뒤 다시 확인해 주세요."
    elif any(k in name for k in ("Connection", "Timeout")):
        why = "인터넷 연결이 불안정하거나 응답이 늦습니다. 연결을 확인하고 다시 확인해 주세요."
    else:
        why = "확인하는 중에 문제가 생겼습니다. 다시 확인해 주세요."
    return why + " 넣었던 글과 입력은 그대로 두었습니다."


# ── 입력 ─────────────────────────────────────────────────


# 여러 개 고르는 칸: 영어 'Select all'과 'Choose options'가 보이지 않게 (2026-12-06 화면 검토).
# 'Select all'은 '해당 없음'처럼 함께 못 고르는 답까지 한 번에 고르게 함
PICK = {"select_all": False, "placeholder": "고르세요"}


def read_situations() -> list[dict]:
    # 기본값을 default 대신 Session State로 둠: 오류 뒤 다시 채울 때 default와 함께 쓰면 Streamlit이 경고를 띄움
    st.session_state.setdefault("situations", [Situation.CONTACT_ONLY.value])
    names = st.multiselect("지금 상황 (여러 개 고를 수 있음)", [s.value for s in Situation], key="situations", **PICK)
    out = []
    for name in names:
        item = {"name": name}
        if name == Situation.SENT_INFO:
            item["sent"] = st.multiselect("보낸 것", [s.value for s in Sent], key="sent", **PICK)
        elif name == Situation.SENT_MONEY:
            item["reason"] = st.radio("돈을 보낸 이유", [r.value for r in Reason], key="reason", index=None)
        elif name == Situation.HANDED:
            item["handed"] = st.multiselect("넘긴 것", [h.value for h in Handed], key="handed", **PICK)
        out.append({k: v for k, v in item.items() if v})
    return out


def start(ss, text: str, inputs: dict, situations: list[dict]) -> None:
    try:
        check_text(text)
        check_links(inputs["links"])
        check_biz_no(inputs["biz_no"])
        check_situations([SituationIn.model_validate(s) for s in situations])
    except ValueError as e:  # pydantic ValidationError도 ValueError
        set_error(ss, str(e).splitlines()[0] if "validation error" not in str(e) else "함께 고르는 것을 골라 주세요")
        return
    set_error(ss, "")
    ss.elapsed, ss.question, ss.edited, ss.final = 0.0, None, 0, None
    if system_mode() == "C":
        run_baseline(ss, text, inputs, situations)
        return
    # 글과 따로 넣은 입력이 모두 같을 때만 예시의 고정 결과를 씀 (입력을 바꾸면 고정 결과가 맞지 않음, 2026-12-06 코드 검토).
    # 화면 단추의 예시(DEMO_EXAMPLES)와 기획서 4.1의 예시 1·2(EXAMPLES, 글을 그대로 넣으면) 모두
    key = next((k for k, e in ALL_EXAMPLES.items()
                if e["text"] == text.strip() and same_inputs(e["inputs"], inputs)), None)
    example = ALL_EXAMPLES.get(key)
    # TOOL_MODE=fixed에서 예시가 아닌 글은 고정 결과가 없어 조사 단계에서 오류로 멈췄음 (2026-12-06 검토) → 그 글만 실제 조회
    ss.tools_mode = "live" if tool_mode() == "fixed" and example is None else tool_mode()
    ss.graph = new_graph(ss.tools_mode)
    # 저장해 둔 결과는 고정 결과 모드에서만 넘김 (도구가 그때만 쓰고, 그 조사는 남은 시간을 따지지 않음: nodes.tool_min_left)
    # 예시 1은 질문을 정해 둠 (FIXED_QUESTION)
    extra = {"fixed_question": FIXED_QUESTION[key]} if key in FIXED_QUESTION else {}
    if example and example.get("fixed_note"):  # 실제로 조회해 저장한 결과면 조사 카드에 그렇게 적음 (화면 예시)
        extra["fixed_note"] = example["fixed_note"]
    # 로컬 Gemma 4는 대기와 한도를 늘림 (graph.LOCAL_LLM_CONFIG, 2026-12-08: 15초면 사기 글 분석이 자주 실패)
    ss.config = run_config(str(uuid.uuid4()),
                           fixed_results=example["fixed_results"] if example and ss.tools_mode == "fixed" else {},
                           **service_waits(), **extra)
    ss.form_thread = thread_of(ss.config)
    first = {"raw_text": text, "inputs": inputs, "situations": situations,
             "mode": system_mode(), "choose_mode": choose_mode()}
    advance(ss, first)


# 예시의 질문 (2026-12-07: 실제 Claude가 유형을 '모름'으로 보면 현금 전달 대신 '돈·통장·신분증' 질문을 해, 같은
# 예시가 높음·주의로 갈렸음). 예시 글로 알아볼 때만 (nodes.ask_user가 유형 대신 이 질문을 씀). 화면 예시는 실제 Claude가
# 고른 유형의 질문 그대로 (정상 공고는 '모름'의 q_unknown, 후기 작성 부업은 '부업·팀미션'의 q_side, 2026-12-07 실행)
FIXED_QUESTION = {"tune_example_1": "q_courier", "demo_normal": "q_unknown", "demo_scam": "q_side"}
# 화면의 예시 단추 (2026-12-07 팀 결정: 정상 글과 악성 글. 전에는 기획서 4.1의 예시 1·2였고 둘 다 사기 쪽이라 정상 결과를 보일 수 없었음)
EXAMPLE_LABELS = {"demo_normal": "예시 1: 정상 — 공공기관 채용 공고", "demo_scam": "예시 2: 악성 — 후기 작성 알바 문자"}
ALL_EXAMPLES = {**EXAMPLES, **DEMO_EXAMPLES}


def same_inputs(a: dict, b: dict) -> bool:
    def norm(x: dict) -> dict:
        return {"links": [s.strip() for s in x.get("links", []) if s.strip()],
                **{k: (x.get(k) or "").strip() for k in ("company", "biz_no", "country")}}
    return norm(a) == norm(b)


def advance(ss, value) -> None:
    """에이전트를 돌릴 값만 정함. 부른 쪽이 st.rerun()하면 다음 실행이 진행 화면(running_view)에서 돌림 (2026-12-07 화면 검토:
    진행 상자가 입력 칸 전체 아래에 나와 내려야 보였고, 도는 동안 입력 칸을 고칠 수 있었음). 단계를 'running'으로 두어
    기다리는 동안 버튼을 한 번 더 눌러 실행이 끊겨도 마지막 체크포인트에서 이어 감 (run_graph)."""
    ss.phase, ss.pending = "running", value


def resume_value(ss):
    """이번 실행에 넣을 값. 체크포인트가 없으면(시작 전에 끊김) 처음 입력, 질문이 아직 남았는데 답을 넣는 중이면 그 답,
    그 밖에는 None (LangGraph가 마지막 체크포인트에서 이어 감)."""
    snap = ss.graph.get_state(ss.config)
    if not snap.values:
        return ss.pending
    if snap.interrupts and isinstance(ss.pending, Command):
        return ss.pending
    return None


def time_limit(ss) -> int:
    """이번 확인의 한도 (40초, 로컬 Gemma 4는 90초)."""
    return int(((ss.config or {}).get("configurable") or {}).get("time_limit") or 40)


def run_graph(ss) -> None:
    value = resume_value(ss)
    wait = ("답을 반영해 다시 판단하는 중입니다..." if isinstance(value, Command)
            else f"받은 글을 분석하고 회사·링크·근무지를 확인하는 중입니다 (최대 {time_limit(ss)}초)...")
    (rmap, last), t0 = progress_seed(ss.graph.get_state(ss.config).values), time.monotonic()  # 답한 뒤에도 이어 받음
    with st.status(wait, expanded=True) as status, tracing_context(enabled=False):  # LangSmith에 보내지 않음 (TRACING_KEYS)
        # 다음 단계와 오류 알림을 모두 이 안에서 정함 (2026-12-07 검토, 최종 검토: 밖에서 잡으면 다시 실행 예외가 오류를 덮었음)
        try:
            for chunk in ss.graph.stream(value, ss.config, stream_mode="updates"):
                for node, update in chunk.items():
                    if isinstance(update, dict) and update.get("redaction_map"):
                        rmap = update["redaction_map"]
                    if line := progress_line(node, update, rmap, last):
                        status.write(line)
            ss.elapsed += time.monotonic() - t0
            snap = ss.graph.get_state(ss.config)
            ss.pending = None  # 처음 입력(가리기 전 글)을 들고 있지 않게
            if snap.next:
                ss.phase, ss.shown_at = "question", time.monotonic()
                ss.question = {"config": snap.config, "shown_at": ss.shown_at, "elapsed": ss.elapsed}
                status.update(label="하나만 더 물어볼게요", state="complete", expanded=False)
            else:
                ss.phase, ss.final = "done", snap.config
                save_history(ss)
                status.update(label=f"확인을 마쳤습니다 ({ss.elapsed:.0f}초)", state="complete", expanded=False)
        except Exception as e:  # noqa: BLE001 - 화면에서는 멈추지 않고 알림 (고정 결과 없음, 키 없음 등)
            status.update(label="확인하지 못했습니다", state="error", expanded=False)
            if ss.final is not None:  # 질문에 다시 답하다 실패: 앞의 결과로 돌아감 (입력 화면으로 가지 않음)
                reanswer_failed(ss, e)
                return
            set_error(ss, friendly_error(e), f"{type(e).__name__}: {e}")
            ss.phase = "input"
            ss.restore_text = True  # 질문 화면을 거치면 입력 칸이 비므로 넣었던 값을 다시 채움


STALE_SLOTS = 40  # 앞 화면의 맨 위 요소 수보다 넉넉히 (입력 화면 약 16, 결과 화면 약 20)


def running_view(ss) -> None:
    """진행 화면: 입력 칸 없이 진행 상자만 (2026-12-07 화면 검토). Streamlit은 실행이 끝날 때까지 앞 화면의 요소를 흐리게
    남겨 두므로(실제 브라우저에서 입력 칸이 진행 상자 아래에 흐리게 보였음), 진행 상자 아래 자리를 빈 요소로 먼저 덮음."""
    st.title("구직 사기 검증")
    box = st.container()
    for _ in range(STALE_SLOTS):
        st.empty()
    with box:
        run_graph(ss)
    st.rerun()


# C는 시험(EVAL_CONFIG)과 같이 한 번에 30초. 서비스의 8초(LIVE_CONFIG)로는 T1에서 C의 답 180개 중 106개가 8초를 넘어
# 화면의 C가 대부분 실패했음 (2026-12-06 코드 검토). C는 비교용이라 40초 제한을 두지 않음
C_TIMEOUT = 30


def run_baseline(ss, text, inputs, situations) -> None:
    from agent.baseline import run as baseline_run

    redaction: dict = {}
    with st.spinner(f"{llm_name()}에게 바로 묻는 중입니다 (한 번에 30초까지 기다림)..."), tracing_context(enabled=False):
        # 스피너 안에서 정함 (2026-12-07 검토, advance와 같은 까닭: 기다리는 동안 버튼을 한 번 더 누르면 스피너를 닫을 때
        # 다시 실행하라는 예외가 나 아래 줄이 돌지 않고, 입력 화면에 남아 C를 한 번 더 불렀음). 오류 알림도 안에서 (최종 검토)
        try:
            ss.baseline = baseline_run({"text": text, "inputs": inputs, "situations": situations},
                                       timeout=C_TIMEOUT, ner=name_model(), redaction=redaction)
            # 화면에서만 되살림 (기록에는 원래 값을 넣지 않음). C가 가린 번호표 그대로 (2026-12-07 세 번째 검토: 전에는 한 번 더 가려 만듦)
            ss.baseline_map = redaction
            ss.phase = "baseline"
        except Exception as e:  # noqa: BLE001 - 화면에서는 멈추지 않고 알림 (advance와 같음, 2026-12-07 세 번째 검토: C 화면만 오류 화면으로 멈췄음)
            set_error(ss, friendly_error(e), f"{type(e).__name__}: {e}")
            ss.phase = "input"
            ss.restore_text = True


def capture_view(ss) -> None:
    """캡처 이미지 → 글 (12단계 선택 기능). 이 컴퓨터 안에서 옮기고 (macOS Vision, agent/ocr.py), 글이 이상할 때만 원래
    이미지를 Claude에 보내 다시 옮김 (따로 동의). 옮긴 글은 사용자가 고친 뒤 확인 (2026-12-06 검토: 전에는 원래 이미지를
    Claude에 보내는 것이 가리기의 유일한 예외였음). 언어 모델이 로컬 Gemma 4이면 이미지가 밖으로 나가지 않아 따로 묻지 않음."""
    name, local = llm_name(), llm_local()
    with st.expander("캡처 이미지로 넣기 (선택)"):
        image = st.file_uploader("문자·메신저 대화 캡처 (PNG, JPG, WEBP, GIF, 5MB 이하)", type=["png", "jpg", "jpeg", "webp", "gif"],
                                 key="capture")
        if ocr.available():
            st.caption("캡처는 이 컴퓨터 안에서 글로 옮깁니다 (이미지를 밖으로 보내지 않음). 옮긴 글은 아래 칸에 들어가니 "
                       "틀린 곳을 고치고, 이름을 지운 뒤 확인하세요.")
            if st.button("이 컴퓨터에서 글로 옮기기", disabled=not image, key="transcribe_local"):
                try:
                    check_image(image.getvalue(), media_type(image))
                    text = ocr.transcribe(image.getvalue())
                except (ValueError, ocr.OcrFailed) as e:
                    set_error(ss, f"캡처를 글로 옮기지 못했습니다: {e}")
                else:
                    put_transcript(ss, text)
                st.rerun()
            st.caption(f"글이 많이 틀리면 {name}로 다시 옮길 수 있습니다 " + (
                "(이 컴퓨터 안의 Ollama라 이미지가 밖으로 나가지 않음)." if local
                else "(아래 동의가 필요하고, 원래 이미지가 밖으로 나감)."))
        else:
            st.caption(f"이 컴퓨터에서는 컴퓨터 안 글 옮기기(macOS의 Vision)를 쓸 수 없어 {name}로만 옮길 수 있습니다.")
        agree = local or st.checkbox(
            f"캡처 이미지는 **가리기 전 그대로**(보이는 이름·번호·계좌 포함) {name}({llm_org()})에 보내 글로 옮기는 데 "
            "동의합니다. 이미지는 저장하지 않습니다. 옮긴 글은 아래 칸에 들어가며, 확인하기 전에 이름을 지울 수 있습니다.",
            key="agree_capture",
        )
        if st.button(f"{name}로 글로 옮기기", disabled=not (image and agree), key="transcribe"):
            try:
                text = load_claude().transcribe(image.getvalue(), media_type(image)).value["글"]
            except (ValueError, ClaudeFailed) as e:
                set_error(ss, f"캡처를 글로 옮기지 못했습니다: {getattr(e, 'reason', e)}")
            else:
                put_transcript(ss, text)
            st.rerun()


def media_type(image) -> str:
    return "image/jpeg" if image.type in ("image/jpg", "image/pjpeg") else image.type


def put_transcript(ss, text: str) -> None:
    st.session_state.text = text
    set_error(ss, "" if text.strip() else "캡처에서 글을 찾지 못했습니다.")


def input_view(ss) -> None:
    st.title("구직 사기 검증")
    st.caption("받은 구인 글을 넣으면 위험 요소를 찾고, 회사·링크·해외 근무지를 확인한 뒤 할 일을 알려 줍니다.")
    with st.container(horizontal=True):  # 무슨 글인지 적고 나란히 (2026-12-07 화면 검토: '예시 1 넣기'만 화면 양끝에)
        for key, ex in DEMO_EXAMPLES.items():
            if not st.button(EXAMPLE_LABELS[key], key=f"example_{key}"):
                continue
            # 따로 넣을 칸을 모두 예시 값으로 (2026-12-07 화면 검토: 글·회사만 바꿔, 앞에 넣은 링크·사업자번호가 남으면
            # 예시와 입력이 달라져 저장해 둔 결과 대신 지어낸 회사·주소를 실제로 조회했음)
            st.session_state.text = ex["text"]
            st.session_state.links = ", ".join(ex["inputs"]["links"])
            for name in ("company", "biz_no", "country"):
                st.session_state[name] = ex["inputs"][name]
    if line := mode_line():
        st.caption(line)
    capture_view(ss)
    # 실행 중 오류로 돌아왔을 때만 넣었던 값을 다시 채움 (2026-12-06 검토: 질문 뒤 오류면 글 칸이 비었음. 2026-12-07 검토:
    # 링크·회사·상황 칸도 비어 '돈을 보냄' 같은 상황 없이 다시 분석될 수 있었음). 캡처 옮기기 실패나 글 확인 오류 같은
    # 다른 알림에는 채우지 않음 (앞 검사의 글이 다시 들어가 그대로 분석될 수 있음)
    if ss.restore_text:
        for key, value in ss.last_form.items():
            if value and not st.session_state.get(key):
                st.session_state[key] = value
        ss.restore_text = False
    text = st.text_area("받은 글 (문자, 메신저, 공고)", key="text", height=160)
    st.caption("전화번호·계좌·이메일·메신저 ID·국내 주소는 자동으로 가리고, 사람 이름은 규칙과 이 컴퓨터 안의 이름 인식으로 "
               "가립니다. 이름은 모두 가려지지 않을 수 있으니 **이름은 지우고 넣어 주세요.**")
    with st.expander("따로 넣을 것 (선택)"):
        links = st.text_input("링크 (여러 개면 쉼표나 빈칸으로)", key="links")
        company = st.text_input("회사 이름 (담당자 이름·번호는 넣지 마세요)", key="company")
        biz_no = st.text_input("사업자번호", key="biz_no")
        country = st.text_input("근무 국가 (해외 근무면)", key="country")
    situations = read_situations()
    agree = st.checkbox(consent_text(), key="agree")
    error_box(ss)
    if st.button("확인하기", type="primary", disabled=not agree, key="go"):
        ss.last_form = {k: st.session_state.get(k) for k in FORM_KEYS}
        inputs = {"links": split_links(links), "company": company.strip(),
                  "biz_no": biz_no.strip(), "country": country.strip()}
        start(ss, text, inputs, situations)
        st.rerun()


def split_links(value: str) -> list[str]:
    """링크 칸: 쉼표·빈칸·줄바꿈으로 나눔 ('evil-apply.com good.com'을 주소 하나로 보면 새로 만든 도메인을 놓침)."""
    return [x for x in re.split(r"[,，\s]+", value or "") if x]


FORM_KEYS = ("text", "links", "company", "biz_no", "country", "situations", "sent", "reason", "handed")


def consent_text() -> str:
    """분석 동의 문장. 글을 받는 곳은 고른 언어 모델 (2026-12-07: 로컬 Gemma 4는 가린 글도 이 컴퓨터 밖으로 보내지 않음)."""
    name = llm_name()
    if llm_local():
        head = (f"전화번호·계좌·주민번호·이메일·메신저 ID·국내 주소·이름을 가린 글을 이 컴퓨터의 {name}(Ollama)로 분석하는 데 "
                "동의합니다 (글은 밖으로 보내지 않음). 회사 이름, 근무 국가, 링크의 도메인은 조사에 필요해 가리지 않고, 국민연금 조회, ")
    else:
        head = (f"전화번호·계좌·주민번호·이메일·메신저 ID·국내 주소·이름을 가린 글을 {name}({llm_org()})에 보내 분석하는 데 "
                f"동의합니다. 회사 이름, 근무 국가, 링크의 도메인은 조사에 필요해 가리지 않고, {name}의 분석과 웹 검색, 국민연금 조회, ")
    return head + ("월드잡플러스 공고 조회(해외 근무일 때), 도메인 등록 정보(RDAP) 조회에 씁니다. 사업자번호는 국세청 조회에만 씁니다. "
                   "받은 글은 파일에 저장하지 않고, 이 창을 열어 둔 동안만 '지난 확인'에 둡니다 (지울 수 있음).")


def mode_line() -> str:
    """조사 도구를 끈 모드(TOOL_MODE=off)만 입력 화면에 적음. 고정 결과 모드(시연)는 입력 화면에 적지 않고, 저장해 둔 결과를 쓴
    조사 카드에만 적음 (FIXED_NOTE. 2026-12-07: 시연 화면에 '시연 모드' 같은 시험용 글이 보였음)."""
    return {"off": "조사 도구를 끈 모드입니다 (TOOL_MODE=off): 회사·링크·해외 근무지를 조회하지 않습니다."}.get(tool_mode(), "")


# 예시 글은 TOOL_MODE=fixed에서 저장해 둔 조사 결과를 씀. 그 조사 카드에만 적음 (실제 조회와 구분). 기획서 4.1의 예시 1·2는
# 지어낸 회사·도메인이라 이 문장, 화면 단추의 예시는 실제로 조회해 저장한 값이라 예시의 fixed_note (config로 넘김)
FIXED_NOTE = "예시 글에 저장해 둔 결과 (예시의 회사·주소는 지어낸 것이라 실제로 조회하지 않음)"


def fake_banner() -> None:
    """가짜 모델로 돌 때 모든 화면 위에 알림 (.env의 FAKE_MODELS가 남아 있으면 실제 시연에서 알아챌 수 있게)."""
    names = fake_names()
    if names:
        st.warning(f"시험용 가짜 모델로 실행 중입니다 ({', '.join(sorted(names))}). 결과는 실제 분석이 아닙니다 "
                   "(.env의 FAKE_MODELS).")


# ── 질문 ─────────────────────────────────────────────────


def question_view(ss) -> None:
    snap = ss.graph.get_state(ss.config)
    if not snap.interrupts:  # 물을 것이 없는데 질문 단계에 남은 경우 (다시 누르기): 끝났으면 결과로, 아니면 이어 감
        ss.phase = "done" if not snap.next else "running"
        st.rerun()
    q = snap.interrupts[0].value
    v = snap.values
    st.subheader("하나만 더 물어볼게요")
    st.write(q["question"])
    # 왜 묻는지와 지금까지의 위험도 (2026-12-07 화면 검토: 질문 문장만 보였음). 정해진 순서로 고른 때는 이유 문장이 없음
    why = reason_text("ask_user", v.get("next_reason") or "", v.get("redaction_map") or {}) or QUESTION_WHY
    st.caption(f"묻는 이유: {why} · 지금까지의 위험도: {v.get('level', '-')} (답에 따라 바뀔 수 있음)")
    picked = answer_pills(q, "answer")
    problem = answer_problem(picked, q)
    if problem:
        st.warning(problem)
    with st.container(horizontal=True):  # 나란히 (2026-12-07 화면 검토: 두 단추가 화면 양끝에)
        # 고른 답이 없으면 답하기를 막음 (건너뛰기와 같아짐, 2026-12-07 화면 검토)
        answer = st.button("답하기", type="primary", key="answer", disabled=bool(problem) or not picked)
        skip = st.button("건너뛰기", key="skip")
    if answer or skip:
        advance(ss, Command(resume={"buttons": picked if answer else [], "waited": time.monotonic() - ss.shown_at}))
        st.rerun()


def answer_pills(q: dict, key: str, label: str = "답") -> list[str]:
    """답을 칩으로 바로 보이게 (2026-12-07 화면 검토: 드롭다운이라 눌러야 보기가 보였음). 고른 답 목록."""
    if q["multi"]:
        return list(st.pills(f"{label} (여러 개 고를 수 있음)", q["buttons"], selection_mode="multi", key=f"{key}_multi") or [])
    one = st.pills(f"{label} (하나만)", q["buttons"], selection_mode="single", key=f"{key}_one")
    return [one] if one else []


def reason_text(action: str, reason: str, rmap: dict) -> str:
    """고른 이유를 사용자 말로 (privacy.reason_words: 진행 상자와 같은 말)."""
    return reason_words(action, reason, rmap)


def level_change(before: str | None, after: str) -> str:
    """조사 카드의 위험도 변화. 같으면 '그대로' (2026-12-07 화면 검토: '낮음 → 낮음')."""
    if before is None:
        return f"위험도 {after}"
    return f"위험도 그대로 ({after})" if before == after else f"위험도 {before} → {after}"


# ── 결과 ─────────────────────────────────────────────────

# 받은 글의 근거 색 (2026-12-07 화면 검토: 모든 근거가 같은 색이고 요소 이름은 마우스를 올려야 보였음)
MARK_COLORS = {"강": "#ffcdd2", "보통": "#ffe0b2", "약함": "#fff9c4"}
MARK_LEGEND = "색칠: 빨강은 강한 요소, 주황은 보통 요소, 노랑은 약한 요소의 근거 (글자 위에 마우스를 올리면 요소 이름)"


def highlighted(masked_text: str, factors: dict, redaction_map: dict) -> str:
    """원래 값을 되살린 글에 근거를 색칠 (기획서 4.2 ⑦: 원래 값은 화면에서만 되살림)."""
    shown = unmask(masked_text, redaction_map)
    spans = []
    for f in factors.values():
        if "글" not in f["sources"] and "코드" not in f["sources"]:
            continue
        for ev in f["evidence"]:
            span = score.evidence_span(shown, unmask(ev, redaction_map)) if ev else None
            if span:
                spans.append((*span, f["name"], f["grade"]))
    out, end = [], 0
    for start, stop, name, grade in sorted(spans):
        if start < end:  # 겹치면 앞의 것만
            continue
        color = MARK_COLORS.get(grade, MARK_COLORS["약함"])
        out += [html_text(shown[end:start]),
                f"<mark title='{html_text(name)}' style='background:{color}'>{html_text(shown[start:stop])}</mark>"]
        end = stop
    out.append(html_text(shown[end:]))
    return "<div>" + "".join(out).replace("\n", "<br>") + "</div>"


# 받은 글을 글자 그대로: HTML 기호와 마크다운 기호를 한 글자씩 문자 참조로 (2026-12-06 검토: '10~18시, 월 250~300만원'이
# 취소선으로 보임). html.escape 뒤에 바꾸면 '&#x27;'의 '#'까지 바뀌므로 한 번에. <div>로 감싸 줄 첫머리도 목록이 되지 않게
HTML_TEXT = {c: f"&#{ord(c)};" for c in "&<>\"'\\`*_~$[]|#+-.!(){}:"}


def html_text(text: str) -> str:
    return "".join(HTML_TEXT.get(c, c) for c in text)


SHOWN_SOURCES = 3  # 실제 웹 검색은 결과 URL을 15개까지 돌려줘 한 줄이 길어짐 (실제 Claude 시연, 2026-12-06)


def source_links(sources: list[dict], limit: int | None = None, link: bool = True) -> str:
    """공식 출처는 링크로. link=False(웹 검색이 찾은 주소)는 누를 수 없는 코드 글자로 (2026-12-07 최종 검토: 사기 회사를
    검색하면 그 회사의 사이트나 가짜 공고가 출처로 나와 화면에서 눌릴 수 있었음. 명세 3.2 '공식 출처만 링크')."""
    shown = sources if limit is None else sources[:limit]

    def one(s: dict) -> str:
        if not s["url"].startswith("http"):
            return md_plain(s["name"])
        if not link:
            name = "" if s["name"] == "웹 검색" else md_plain(s["name"]) + " "
            return f"{name}`{s['url'].replace('`', '')}`"
        # 웹 검색 결과의 제목에 든 '[', '*' 같은 기호가 링크를 깨지 않게 글자 그대로, 주소의 괄호·빈칸은 부호로 (2026-12-06 코드 검토)
        return f"[{md_plain(s['name'])}]({s['url'].replace('(', '%28').replace(')', '%29').replace(' ', '%20')})"

    out = " · ".join(one(s) for s in shown)
    return out + (f" 외 {len(sources) - len(shown)}건" if len(sources) > len(shown) else "")


def level_band(level: str, extra: str = "") -> None:
    """위험도 띠. 글자를 크게 (2026-12-07 화면 검토: '주의'의 주황(#ef6c00)과 흰 글자는 대비 3.1:1이라 보통 글자의 4.5:1에
    못 미침. 굵은 1.35rem(약 22px)은 큰 글자라 3:1이면 됨). 점수는 적지 않음 (같은 2점이 강한 요소가 있으면 높음, 없으면 주의)."""
    st.markdown(f"<div style='padding:12px 16px;border-radius:8px;background:{LEVEL_COLORS[level]};color:white;"
                f"font-size:1.35rem;font-weight:700;margin-bottom:0.75rem'>위험도: {level}{extra}</div>",
                unsafe_allow_html=True)


# 결과에 따로 보이는 메모: 이름이 규칙으로만 가려졌는지, 나라 이름을 어떻게 읽었는지. 그 밖의 메모(웹 검색이 버린 주소,
# 조회 실패의 자세한 이유 등)는 '검증 메모'로 접음 (2026-12-07 화면 검토: 내부 메모가 '참고:'로 그대로 보였음)
USER_NOTES = ("이름 인식 실패", "해외 확인:")


def run_line(ss, v: dict) -> str:
    """걸린 시간과 조사 수 (2026-12-07 화면 검토). Claude 호출 수는 적지 않음: 고정 결과의 웹 검색도 2번으로 셈 (명세 3.1)."""
    counts = v.get("counts") or {}
    parts = [f"걸린 시간 {ss.elapsed:.0f}초 (질문에 답한 시간 빼고)", f"조사 {counts.get('lookups', 0)}번"]
    if v.get("answers"):
        parts.append(f"질문 {len(v['answers'])}번")
    return " · ".join(parts)


def result_view(ss) -> None:
    v = ss.graph.get_state(ss.final or ss.config).values
    error_box(ss)  # 질문에 다시 답하다 실패했을 때
    level = v["level"]
    level_band(level)
    if items := level_items(v):  # 위험도를 정한 이유를 목록으로 (2026-12-07 화면 검토: 쉼표로 이은 한 줄이었음)
        st.markdown(f"**이렇게 판단했습니다** → {level}\n\n"
                    + "\n".join(f"- {screen_text(x, v['redaction_map'])}" for x in items))
    if line := unsure_line(v):  # '확인 부족'이면 무엇을 확인하지 못했는지 위험도 바로 아래에
        st.write(line)
    type_line(v.get("analysis"))
    st.caption(run_line(ss, v))
    company = (v.get("results", {}).get("check_company") or {}).get("result") or {}
    if found := confirmed_line(company):
        st.info(f"확인된 것: {found}. 회사는 있지만 연락한 사람이 그 회사 직원인지는 모릅니다. "
                "회사 대표번호로 직접 확인하세요.")
    if TRAVEL_NOTE in v.get("notes", []):
        overseas = (v.get("results", {}).get("check_overseas") or {}).get("result") or {}
        page = mofa_page(overseas.get("국가") or v.get("targets", {}).get("country", ""))
        st.warning(f"{TRAVEL_NOTE}: [외교부 해외안전여행]({page})에서 그 나라의 경보 지역을 보세요.")
    steps, note = first_steps(v["guidance"], level=level)  # 높음이면 112·1394 신고 줄이 상자에 꼭 들어감
    if steps:
        with st.container(border=True):
            st.markdown("**먼저 할 일** (전체 목록과 근거는 아래 '할 일 전체')")
            if note:
                st.caption(note)
            for row in steps:
                st.markdown(f"- {step_text(row)}")
                ask_back_box(row)

    # 나머지는 탭으로 (2026-12-07 화면 검토: 한 화면에 모두 이어져 길게 내려야 했음)
    tab_factors, tab_checks, tab_text, tab_steps = st.tabs(["위험 요소", "에이전트가 한 조사", "받은 글", "할 일 전체"])
    with tab_factors:
        factors_view(v)
    with tab_checks:
        checks_view(v, (ss.config.get("configurable") or {}).get("fixed_note") or FIXED_NOTE)
    with tab_text:
        st.markdown(f"**받은 글** (색칠한 곳이 근거. 원래 값은 이 화면에서만 보이고 {llm_name()}에는 가린 글만 "
                    f"{'넣었습니다' if llm_local() else '보냈습니다'})")
        st.caption(MARK_LEGEND)  # 글 위에 (2026-12-07 화면 검토: 글 바로 아래에 붙어 글의 일부처럼 보였음)
        st.markdown(highlighted(v["masked_text"], v["factors"], v["redaction_map"]), unsafe_allow_html=True)
    with tab_steps:
        cell = None
        for row in v["guidance"]:
            if row["cell"] != cell:
                cell = row["cell"]
                st.markdown(f"**{cell}**")
            line = f"- {step_text(row)}"
            if row["sources"]:
                line += f"  \n  근거: {source_links(row['sources'])}"
            st.markdown(line)
            ask_back_box(row)
        guides_view(v)
    reanswer_view(ss, v)
    if st.button("다른 글 확인하기", key="again"):
        set_error(ss, "")  # 앞의 오류 알림이 빈 입력 화면에 남지 않게 (2026-12-07 전체 검토)
        ss.phase = "input"
        st.rerun()


def reanswer_view(ss, v: dict) -> None:
    """질문에 다시 답하기 (2026-12-07). 질문을 고른 자리에서 갈라져 나와 새 답으로 그 뒤만 다시 판단합니다: 앞의 분석·조사는
    그대로 쓰고(Claude·조회를 다시 부르지 않음), 답 뒤의 조사는 새로 함. 남은 시간은 처음 질문을 보였을 때와 같음."""
    if not ss.question or not v.get("answers"):
        return
    qid, old = next(iter(v["answers"].items()))
    q = question_payload("", qid)
    with st.expander("질문에 다시 답하기 (답을 바꾸면 그 뒤를 다시 판단합니다)"):
        st.write(q["question"])
        st.caption(f"지금 답: {', '.join(old) or '건너뜀'}")
        # 확인마다, 다시 답한 횟수마다 새 칩 (2026-12-07 전체 검토: 한 기록에서 고른 새 답이 다른 기록에 넘어가 보였음)
        picked = answer_pills(q, f"reanswer_{thread_of(ss.config)}_{ss.edited}", "새 답")
        problem = answer_problem(picked, q)
        if problem:
            st.warning(problem)
        same = sorted(picked) == sorted(old)
        if st.button("이 답으로 다시 판단", key="reanswer", disabled=bool(problem) or not picked or same):
            set_error(ss, "")
            try:
                branch(ss)
            except Exception as e:  # noqa: BLE001 - 앞의 결과를 그대로 두고 알림
                reanswer_failed(ss, e)
                st.rerun()
            ss.edited += 1
            advance(ss, Command(resume={"buttons": picked, "waited": 0.0}))
            st.rerun()


def reanswer_failed(ss, e: BaseException) -> None:
    """질문에 다시 답하다 실패: 앞의 결과(ss.final)와 지난 확인의 칸은 그대로 두고 결과 화면에 알림 (2026-12-07 전체 검토:
    반쯤 돈 가지를 읽어 지난 확인의 위험도가 틀리고 '보기'가 멈췄으며, 입력 화면으로 가 다른 글의 입력이 채워졌음)."""
    rec = next((r for r in ss.history if r["id"] == thread_of(ss.config)), None)
    if rec is not None:
        ss.elapsed, ss.edited = rec["elapsed"], rec["edited"]
    set_error(ss, "다시 판단하지 못했습니다. 앞의 결과를 그대로 보입니다. " + friendly_error(e).split(" 넣었던")[0],
              f"{type(e).__name__}: {e}")
    ss.phase = "done"


def branch(ss) -> None:
    """질문을 고른 체크포인트에서 새 가지를 만들고 질문에서 멈춤 (LangGraph update_state). 그 체크포인트에 바로 새 답을 넣으면
    저장된 앞의 답이 다시 쓰여, 먼저 같은 자리에서 갈라져 나옴. 질문을 보인 뒤 지난 시간은 기다린 시간(waited)에 더해
    남은 시간이 처음 질문 때와 같게. 질문 노드는 API를 부르지 않음."""
    base = ss.question["config"]
    waited = (ss.graph.get_state(base).values.get("waited") or 0.0) + time.monotonic() - ss.question["shown_at"]
    fork = ss.graph.update_state(base, {"waited": waited}, as_node="choose")
    for _ in ss.graph.stream(None, fork, stream_mode="updates"):
        pass
    ss.elapsed = ss.question["elapsed"]  # 걸린 시간도 질문 때부터 다시 셈


def factors_view(v: dict) -> None:
    table = rules.factors()
    if not v["factors"]:
        st.write("찾은 위험 요소가 없습니다.")
    for name, f in v["factors"].items():
        with st.container(border=True):
            # 등급과 찾은 곳을 사용자 말로 (2026-12-07 화면 검토: '보통, 찾은 곳: 글·코드'처럼 내부 이름이 보였음)
            where = "·".join(FROM_WORDS.get(s, s) for s in f["sources"])
            st.markdown(f"**{name}** ({GRADE_WORDS.get(f['grade'], f['grade'])}, 찾은 곳: {where})")
            for ev in f["evidence"]:
                st.write(f"근거: {screen_text(ev, v['redaction_map'])}")
            if f.get("detail"):
                st.write(screen_text(f["detail"], v["redaction_map"]))
            st.caption(f"{table[name]['meaning']} — 공식 근거: {source_links(table[name]['sources'])}")
            if table[name].get("quote"):  # 법령·공식 안내 문구는 바꾸지 않고 그대로 인용 (기획서 A.2, A.6)
                st.caption(f"“{table[name]['quote']}”")


def checks_view(v: dict, fixed_note: str = FIXED_NOTE) -> None:
    """에이전트가 고른 조사와 질문을 고른 순서대로, 고른 이유와 위험도 변화와 함께. fixed_note는 저장해 둔 결과의 조회 시각 자리."""
    actions = [d for d in v["done"] if d["action"] in TOOL_LABELS]
    if not actions:
        st.write("조사를 하지 않았습니다.")
    for i, d in enumerate(actions, 1):
        with st.container(border=True):
            st.write(f"{i}. " + screen_text(screen_result_line(d["action"], v), v["redaction_map"]))
            reason = reason_text(d["action"], d["reason"], v["redaction_map"]) or "-"
            st.caption(f"고른 이유: {reason} · {level_change(d['level_before'], d['level_after'])}")
            envelope = v.get("results", {}).get(d["action"])
            if envelope:
                when = envelope["queried_at"] or fixed_note
                found = source_links(envelope["sources"], SHOWN_SOURCES, link=d["action"] != "search_web")
                st.caption(f"조회 시각: {when} · 출처: {found or '없음'}")
    notes = [n for n in v.get("notes", []) if n != TRAVEL_NOTE]
    # 국가·도메인 문자열이 링크로 보이지 않게 screen_text (2026-12-07 검토, 세 번째 검토: 'HTTP://'처럼 대문자로 쓴 주소도)
    for note in (n for n in notes if n.startswith(USER_NOTES)):
        st.caption(f"참고: {screen_text(note, {})}")
    other = [n for n in notes if not n.startswith(USER_NOTES)]
    if other:
        with st.expander(f"검증 메모 ({len(other)}건)"):
            for note in other:
                st.caption(screen_text(note, {}))


def ask_back_box(row: dict) -> None:
    """되물을 문장 (rules/ask_back.txt): 회사 정보 없는 첫 연락에 보낼 답장. 오른쪽 위 단추로 복사 (2026-12-06 검토)"""
    if row["cell"] == CELL_ASK_BACK:
        st.code(rules.ask_back(), language=None, wrap_lines=True)


def step_text(row: dict) -> str:
    """할 일 한 줄과 연락처."""
    contacts = ", ".join(
        f"{c['name']} {c['phone']}".strip() + (f" ({c['url']})" if c["url"] else "") for c in row["contacts"]
    )
    return row["step"] + (f" — {contacts}" if contacts else "")


def type_line(analysis: dict | None) -> None:
    """추정 유형. '모름'은 실패처럼 보여 적지 않음 (위험도는 유형이 아니라 위험 요소로 정함, 2026-12-06 화면 검토)."""
    if analysis and analysis.get("유형") and analysis["유형"] != "모름":
        st.caption(f"유형 (추정): {analysis['유형']}")


def guides_view(v: dict) -> None:
    """비슷한 수법을 다룬 공식 예방 안내 (선택 기능, agent/rag.py). 가린 글로 이 컴퓨터 안에서만 찾음."""
    index = guide_index(os.getenv("RAG_DOCS", ""))
    if index is None:
        return
    found = index.search(v["masked_text"], kind=(v.get("analysis") or {}).get("유형"))
    if not found:
        return
    st.markdown("**비슷한 공식 안내 (참고)**")  # 참고 자료라 할 일 칸 제목과 같은 크기 (2026-12-07 화면 검토)
    st.caption("추정한 유형과 같은 주제이거나 받은 글과 글자가 비슷한 공공기관 예방 안내입니다. "
               "위험도에는 쓰지 않았고, 아래 글은 원문 그대로의 짧은 발췌입니다.")
    for g in found:
        date = f" ({g['date']})" if g["date"] else ""
        st.markdown(f"- [{plain(g['title'])}]({g['url']}) — {plain(g['institution'])}{date}  \n"
                    f"  “{plain(g['snippet'])}”")


def plain(text: str) -> str:
    """남의 페이지 글을 마크다운 기호 없이 그대로 보이게."""
    return re.sub(r"([\\`*_\[\]<>~$|#])", r"\\\1", text)


def baseline_view(ss) -> None:
    """C (Claude만, 비교용): 조사·규칙 없이 Claude가 정한 위험도와 답. 전에는 JSON 그대로 보였음 (2026-12-06 실제 화면 점검)."""
    b = ss.baseline
    answer = b.get("answer") or {}
    shown = lambda s: screen_text(s, ss.get("baseline_map") or {})  # noqa: E731  가린 표시는 화면에서만 되살림
    name = llm_name()
    st.caption(f"비교용 C ({name}만): 조사와 규칙 없이 {name}가 위험도와 할 일을 바로 정한 답입니다. 근거 문장과 연락처는 "
               "확인하지 않았습니다.")
    if not b.get("parse_ok") or not answer:
        # 이유(시간 초과, API 오류, 모양 오류)를 보임. 전에는 모두 '정해진 모양으로 답하지 못했습니다'였음 (2026-12-06 코드 검토)
        # C 실패 메모를 고름 (2026-12-07 검토: 첫 메모를 써서 이름 인식 실패 메모가 이유로 나올 수 있었음)
        note = next((n for n in b.get("notes") or [] if n.startswith("C 실패 (")), "C 실패 (모름)")
        why = note.removeprefix("C 실패 (").removesuffix(")")
        st.error(f"{name}가 답하지 못했습니다 ({why}).")
    else:
        level = answer["위험도"]
        level_band(level, f" <span style='font-size:0.9rem;font-weight:400'>({name}가 정함)</span>")
        type_line(answer)
        st.subheader("위험 요소와 근거")
        if not answer["위험요소"]:
            st.write("찾은 위험 요소가 없습니다.")
        for f in answer["위험요소"]:
            st.markdown(f"**{md_plain(f['이름'])}**  \n근거: {shown(f['근거'])}")
        st.subheader("할 일")
        for step in answer["대응"]:
            st.markdown(f"- {shown(step['할일'])}  \n  연락처: {shown(step['연락처'])}  \n  근거: {shown(step['근거'])}")
    if st.button("다른 글 확인하기", key="again_c"):
        ss.phase = "input"
        st.rerun()


def footer() -> None:
    st.divider()
    with st.expander("데이터 출처와 모델"):  # 모든 화면 아래의 긴 문단을 접음 (2026-12-07 화면 검토)
        st.caption(f"데이터 출처: {data_sources()}" + (f" {KCELECTRA_SOURCES}" if system_mode() in LOCAL_MODES else "")
                   + (f" {NER_SOURCES}" if name_model() is not None else "") + f" {model_line()}")
    st.caption("이 결과는 법률 자문이 아닙니다. 법률 상담은 132(대한법률구조공단), 급하면 112, "
               "사기 상담은 1394(피싱안심SOS)로 연락하세요.")


# ── 지난 확인 (2026-12-07) ─────────────────────────────────

HISTORY_LIMIT = 20


def thread_of(config: dict | None) -> str:
    return ((config or {}).get("configurable") or {}).get("thread_id", "")


def save_history(ss) -> None:
    """끝난 확인을 '지난 확인' 맨 위에 (다시 답했으면 같은 칸을 고침). 이 창의 Session State에만 두고 서버·파일에 저장하지
    않음 (입력 화면의 동의: '받은 글은 저장하지 않습니다'). 그래프를 함께 두어 다시 보거나 질문에 다시 답할 수 있음."""
    rid = thread_of(ss.config)
    rec = next((r for r in ss.history if r["id"] == rid), None)
    if rec is None:
        rec = {"id": rid, "at": time.strftime("%H:%M")}
        ss.history.insert(0, rec)
        del ss.history[HISTORY_LIMIT:]
    rec.update(graph=ss.graph, config=ss.config, final=ss.final, tools_mode=ss.get("tools_mode"), elapsed=ss.elapsed,
               question=ss.question, edited=ss.edited)


def open_record(ss, rec: dict) -> None:
    if ss.phase == "input":  # 쓰던 글을 잃지 않게: '다른 글 확인하기'로 돌아오면 다시 채움 (2026-12-07 전체 검토)
        ss.last_form, ss.form_thread, ss.restore_text = {k: st.session_state.get(k) for k in FORM_KEYS}, None, True
    ss.graph, ss.config, ss.final, ss.tools_mode = rec["graph"], rec["config"], rec["final"], rec["tools_mode"]
    ss.elapsed, ss.question, ss.edited = rec["elapsed"], rec["question"], rec["edited"]
    set_error(ss, "")
    ss.phase = "done"


def drop_record(ss, rec: dict) -> None:
    ss.history.remove(rec)
    if thread_of(ss.config) == rec["id"]:  # 보고 있던 확인이면 입력 화면으로 (그래프도 놓아 메모리에서 지움)
        ss.graph, ss.config, ss.final, ss.question, ss.pending, ss.phase = None, None, None, None, None, "input"
    if ss.form_thread == rec["id"]:  # 그 확인의 가리기 전 입력도 지움 (2026-12-07 전체 검토: 삭제해도 남았음)
        ss.last_form, ss.form_thread, ss.restore_text = {}, None, False


def qa_lines(v: dict) -> list[str]:
    questions = rules.questions()
    return [f"질문: {questions[qid]['question'] if qid in questions else qid} → {', '.join(picked) or '건너뜀'}"
            for qid, picked in (v.get("answers") or {}).items()]


def history_view(ss) -> None:
    """옆 칸의 '지난 확인': 위험도, 시각, 가린 글 앞부분, 질문과 답. 보기·삭제 (질문에 다시 답하기는 결과 화면에서).
    도는 동안은 단추를 모두 막음 (누르면 도는 실행이 끊김. 그리지 않으면 옆 칸이 흐리게 남음). 질문 화면에서는 '보기'만 막음
    (2026-12-07 전체 검토: 보면 답하지 않은 확인이 기록 없이 사라졌음)."""
    busy = ss.phase == "running"
    no_open = busy or ss.phase == "question"
    if not ss.history:  # 첫 화면에는 옆 칸을 열지 않음
        return
    with st.sidebar:
        st.subheader("지난 확인")
        st.caption("이 창에서 확인한 글과 질문·답입니다. 파일에 쓰지 않고 이 창을 열어 둔 동안만 메모리에 둡니다. 새로고침하거나 "
                   "창을 닫으면 사라지고, 삭제하면 바로 지웁니다. 글은 가린 모양으로 보입니다.")
        showing = thread_of(ss.config) if ss.phase == "done" else ""
        for rec in list(ss.history):
            v = rec["graph"].get_state(rec["final"] or rec["config"]).values
            with st.container(border=True):
                head = f"**{v.get('level', '-')}** · {rec['at']}"
                head += f" · 다시 답함 {rec['edited']}번" if rec["edited"] else ""
                st.markdown(head + (" · 보는 중" if rec["id"] == showing else ""))
                text = " ".join((v.get("masked_text") or "").split())
                st.caption(md_plain(text[:60] + ("…" if len(text) > 60 else "")))
                for line in qa_lines(v):
                    st.caption(md_plain(line))
                with st.container(horizontal=True):
                    if st.button("보기", key=f"open_{rec['id']}", disabled=no_open or rec["id"] == showing):
                        open_record(ss, rec)
                        st.rerun()
                    if st.button("삭제", key=f"drop_{rec['id']}", disabled=busy):
                        drop_record(ss, rec)
                        st.rerun()
        if st.button("모두 삭제", key="drop_all", disabled=busy):
            for rec in list(ss.history):
                drop_record(ss, rec)
            st.rerun()


# 받은 글(가리기 전 원문, 번호표의 원래 값)이 State에 있으므로 화면에서는 LangSmith 추적을 늘 끔 (2026-12-07 검토:
# python-dotenv는 셸에 이미 있는 값을 덮지 않아, 셸에 켜 둔 값이 .env의 false보다 앞섰음).
# langsmith는 LANGSMITH_TRACING_V2를 가장 먼저 보므로 네 이름을 모두 끄고, 그래프·C 호출은 tracing_context로도 끔 (2026-12-07 세 번째 검토:
# 두 이름만 꺼서 셸의 LANGSMITH_TRACING_V2=true가 앞섰음)
TRACING_KEYS = ("LANGSMITH_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING")
for _key in TRACING_KEYS:
    os.environ[_key] = "false"
if hasattr(_ls_utils.get_env_var, "cache_clear"):  # langsmith가 환경 변수를 한 번 읽으면 기억해 둠
    _ls_utils.get_env_var.cache_clear()


def rules_problem() -> str:
    """규칙 표(rules/)를 읽어 봄 (읽는 함수마다 @cache라 두 번째부터는 바로 끝남). 깨졌으면 분석 뒤 결과 화면에서 멈추지 않고 처음에 알림 (2026-12-07 검토)."""
    try:
        # 한 줄에 값만 두면 Streamlit의 magic이 화면에 그려서 반복문으로 부름
        for load in (rules.factors, rules.questions, rules.guide, rules.link_labels, rules.countries, rules.contacts,
                     rules.score_config):
            load()
    except Exception as e:  # noqa: BLE001 - 칸이 모자란 줄, 없는 파일 등 무엇이든 처음 화면에서 알림
        return f"규칙 표(rules/)를 읽지 못했습니다: {type(e).__name__}: {e}"
    return ""


def model_problem() -> str:
    """구성(SYSTEM_MODE)과 A·A2의 KcELECTRA 모델·기준값을 처음에 읽어 봄. 없거나 깨졌으면 처음 화면에서 알림
    (2026-12-07 세 번째 검토: 전에는 확인하기를 누른 뒤 그래프를 만들 때 오류 화면으로 멈췄음). 올린 모델은 캐시에 남아 첫 확인이 빨라짐."""
    try:
        if system_mode() in LOCAL_MODES:
            kcelectra()
    except Exception as e:  # noqa: BLE001 - 모델 폴더·기준값 파일이 없거나 SYSTEM_MODE가 틀림
        return (f"구성이나 KcELECTRA 모델을 읽지 못했습니다: {type(e).__name__}: {e}. "
                "models/와 .env의 SYSTEM_MODE를 확인하세요")
    try:
        tool_mode(), choose_mode()  # 틀린 값이면 확인 도중이 아니라 처음 화면에서 알림
    except ValueError as e:
        return f"{e}. .env를 확인하세요"
    try:
        provider = llm_provider()
    except ValueError as e:
        return f"{e}. .env의 LLM_PROVIDER를 확인하세요"
    if provider == "gemma" and "claude" not in fake_names():  # 로컬 Gemma 4: Ollama가 켜져 있고 모델이 있는지 (2026-12-07)
        try:
            warm_gemma(llm_model())
        except Exception as e:  # noqa: BLE001 - Ollama가 꺼졌거나 모델을 받지 않음
            return (f"이 컴퓨터의 Ollama에서 {llm_name()} ({llm_model()})를 부르지 못했습니다: {type(e).__name__}: {e}. "
                    f"ollama serve로 켜고 ollama pull {llm_model()}로 모델을 받아 주세요 (다른 이름이면 .env의 GEMMA_MODEL)")
    return ""


ss = state()
fake_banner()
if problem := rules_problem() or model_problem():
    st.error(problem)
    st.stop()
history_view(ss)
if ss.phase == "running":  # 확인하기·답하기 뒤, 또는 실행이 다시 실행 요청으로 끊긴 경우: 마지막 체크포인트에서 이어 감
    running_view(ss)
elif ss.phase == "question":
    question_view(ss)
elif ss.phase == "done":
    result_view(ss)
elif ss.phase == "baseline":
    baseline_view(ss)
else:
    input_view(ss)
footer()
