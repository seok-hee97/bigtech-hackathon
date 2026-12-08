"""노드 연결: 갈림길, 반복, 한도 (기획서 부록 A.8, 구현 상세 명세 3.3).

intake → mask → analyze → verify → score → (높음·시간 초과면 respond, 아니면 choose)
choose → 조사 도구 4개 / ask_user → score → ... / finish·열린 조사 없음 → respond → 끝
"""

from __future__ import annotations

import os

from dotenv import load_dotenv
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from agent.models import ENV_FILE, load_claude, load_threshold
from agent.nodes import Nodes, after_choose, after_score
from agent.state import TOOLS, AgentState
from agent.tools import Tools

# analyze_timeout: 분석 호출(B는 같이 도는 판정 보조도)만 따로 (2026-12-07 검토: T2 분석 199건 중 43건이 8초를 넘었고 모두
# 사기 글이었음. 서비스의 8초로는 두 번 모두 넘으면 분석 실패로 '확인 부족'이 됨). 두 번 물어도 30초라 40초 한도 안
LIVE_CONFIG = {"time_limit": 40, "claude_timeout": 8, "analyze_timeout": 15, "pay_check": True}  # 서비스 (명세 3.4)
EVAL_CONFIG = {"time_limit": None, "claude_timeout": 30, "analyze_timeout": 30, "pay_check": True}  # 시험
# 로컬 Gemma 4 (LLM_PROVIDER=gemma, 2026-12-08)는 사기 글 분석이 15초를 자주 넘김. T2 사기 20건, 다른 일 없이:
# e4b-it-qat 중간 22.8초·상위 10% 33.1초·최대 50.7초 (17건이 15초 넘음), e2b-it-qat 14.3·25.7·31.6초 (9건). 정상 글은 둘 다 15초 안.
# 15초면 두 번 다 넘겨 분석 실패('확인 부족')가 되므로 이 모델에만 대기와 한도를 늘림 (Claude·GPT는 LIVE_CONFIG 그대로)
LOCAL_LLM_CONFIG = {"time_limit": 90, "claude_timeout": 20, "analyze_timeout": 60}


def build(claude=None, kcelectra=None, tools: Tools | None = None, checkpointer=None, ner=None,
          claude_signal: bool = False):
    """claude_signal: B의 판정 보조(Claude 확률)를 켬 (서비스의 B). 시험의 공통 줄기는 끄고 B 기록에서 A가 이어 감."""
    claude = claude if claude is not None else load_claude()
    tools = tools if tools is not None else Tools(claude=claude)
    nodes = Nodes(claude, kcelectra, tools, ner, claude_signal)

    g = StateGraph(AgentState)
    for name in ("intake", "mask", "analyze", "verify", "score", "choose", "ask_user", "respond"):
        g.add_node(name, getattr(nodes, name))
    for name in TOOLS:
        g.add_node(name, nodes.tool(name))

    g.add_edge(START, "intake")
    g.add_edge("intake", "mask")
    g.add_edge("mask", "analyze")
    g.add_edge("analyze", "verify")
    g.add_edge("verify", "score")
    g.add_conditional_edges("score", after_score, ["respond", "choose"])
    g.add_conditional_edges("choose", after_choose, [*TOOLS, "ask_user", "respond"])
    for name in (*TOOLS, "ask_user"):
        g.add_edge(name, "score")
    g.add_edge("respond", END)
    return g.compile(checkpointer=checkpointer if checkpointer is not None else InMemorySaver())


def service_waits() -> dict:
    """서비스(화면)의 대기: 진짜 로컬 Gemma 4면 LOCAL_LLM_CONFIG, 아니면 없음 (LIVE_CONFIG 그대로). 가짜 모델은 그대로."""
    from agent.models import fake_names, llm_provider

    return dict(LOCAL_LLM_CONFIG) if llm_provider() == "gemma" and "claude" not in fake_names() else {}


def run_config(thread_id: str, live: bool = True, **extra) -> dict:
    base = LIVE_CONFIG if live else EVAL_CONFIG
    return {"configurable": {"thread_id": thread_id, **base, **extra}}


def system_mode() -> str:
    load_dotenv(ENV_FILE)
    mode = os.getenv("SYSTEM_MODE", "A2")  # 최종 구성 A2 (12/7 팀 결정, 기획서 6.2)
    if mode not in ("A", "A2", "B", "C"):
        raise ValueError(f"SYSTEM_MODE는 A, A2, B, C 중 하나: {mode}")
    return mode


def choose_mode() -> str:
    load_dotenv(ENV_FILE)
    mode = os.getenv("CHOOSE_MODE", "claude")
    if mode not in ("claude", "fixed"):
        raise ValueError(f"CHOOSE_MODE는 claude 또는 fixed: {mode}")
    return mode


def threshold_or_none() -> float | None:
    try:
        return load_threshold()
    except (OSError, KeyError, ValueError):
        return None
