"""LangGraph 노드 (기획서 부록 A.8, 구현 상세 명세 3장).

노드는 모델과 도구를 직접 만들지 않고 Nodes가 받은 것을 씁니다 (가짜로 바꾸기 쉽게).
위험 요소는 모두 agent/score.py의 함수가 만듭니다.
"""

from __future__ import annotations

import time

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from agent import privacy, rules, score
from agent.models import ClaudeFailed
from agent.state import COUNT_KEYS, Inputs, SituationIn, check_situations, check_text


def opt(config: RunnableConfig | None, key: str, default=None):
    """실행 설정 (명세 3.4)."""
    return ((config or {}).get("configurable") or {}).get(key, default)


class Nodes:
    def __init__(self, claude, kcelectra=None, tools=None):
        self.claude = claude
        self.kcelectra = kcelectra
        self.tools = tools

    # ── 판단 단계 (4단계) ──

    def intake(self, state: dict, config: RunnableConfig) -> dict:
        text = check_text(state.get("raw_text", ""))
        situations = [SituationIn.model_validate(s) for s in state.get("situations") or [{"name": "연락만 받음"}]]
        check_situations(situations)
        sits = [s.model_dump(mode="json", exclude_defaults=True) for s in situations]
        return {
            "raw_text": text,
            "situations": sits,
            "inputs": Inputs.model_validate(state.get("inputs") or {}).model_dump(),
            "mode": state.get("mode") or "B",
            "choose_mode": state.get("choose_mode") or "claude",
            "factors": score.merge(score.situation_factors(sits)),
            "started_at": time.monotonic(),
            "waited": 0.0,
            "counts": {k: 0 for k in COUNT_KEYS},
            "next_action": None,
            "next_reason": "",
        }

    def mask(self, state: dict, config: RunnableConfig) -> dict:
        return privacy.mask(state["raw_text"], state["inputs"])

    def analyze(self, state: dict, config: RunnableConfig) -> dict:
        user = privacy.analysis_input(state["masked_text"], state["masked_inputs"], state["situations"])
        out: dict = {}
        try:
            reply = self.claude.analyze(user, timeout=opt(config, "claude_timeout", 8))
            out["analysis"], calls = reply.value, reply.calls
        except ClaudeFailed as e:
            out["analysis"], calls = None, e.calls
            out["notes"] = [f"분석 실패 ({e.reason})"]
        out["counts"] = {"claude": calls}
        if state.get("mode") == "A" and self.kcelectra is not None:
            out["prob"] = float(self.kcelectra.prob(state["masked_text"]))
        return out

    def verify(self, state: dict, config: RunnableConfig) -> dict:
        analysis = state.get("analysis")
        found, rejected = score.text_factors(
            analysis, state["masked_text"], state["masked_inputs"], opt(config, "pay_check", True)
        )
        targets = dict(state["targets"])
        companies = list(targets.get("companies", []))
        for name in (analysis or {}).get("회사", []):
            if name and name not in companies:
                companies.append(name)
        targets["companies"] = companies
        if not targets.get("country") and analysis:
            targets["country"] = analysis.get("국가", "")
        return {
            "factors": score.merge(score.situation_factors(state["situations"]), found),
            "rejected": rejected,
            "targets": targets,
        }

    def score(self, state: dict, config: RunnableConfig) -> dict:
        factors, _, notes = score.all_factors(state, pay_check=opt(config, "pay_check", True))
        points, level, reason = score.decide(
            factors, score.failed(state.get("analysis"), state.get("results", {}))
        )
        action = state.get("next_action") or "analyze"
        return {
            "factors": factors,
            "score": points,
            "level": level,
            "level_reason": reason,
            "done": [{
                "action": action,
                "reason": state.get("next_reason", "") if action != "analyze" else "",
                "level_before": state.get("level"),
                "level_after": level,
            }],
            "notes": [n for n in notes if n not in state.get("notes", [])],
        }

    # ── 조사 도구와 질문 (5단계) ──

    def tool(self, name: str):
        """조사 도구 노드 (check_company, check_url, check_overseas, search_web)."""

        def node(state: dict, config: RunnableConfig) -> dict:
            return self.tools.run(name, state, config)

        node.__name__ = name
        return node

    def ask_user(self, state: dict, config: RunnableConfig) -> dict:
        """유형에 맞는 질문 1개로 멈춤 (명세 6.6). interrupt 앞에서 API를 부르거나 State를 바꾸지 않음."""
        q = question_payload((state.get("analysis") or {}).get("유형") or "모름")
        picked, waited = parse_answer(interrupt(q), q)
        return {"answers": {q["qid"]: picked}, "waited": state.get("waited", 0.0) + waited}


def question_payload(type_: str) -> dict:
    q = rules.question_for(type_)
    return {
        "qid": q["qid"],
        "question": q["question"],
        "buttons": [b["button"] for b in q["buttons"]],
        "multi": q["multi"],
        "exclusive": [b["button"] for b in q["buttons"] if b["exclusive"]],
    }


def parse_answer(answer, q: dict) -> tuple[list[str], float]:
    """이어 갈 때의 값: [고른 버튼] 또는 {"buttons": [...], "waited": 초}. 빈 목록은 건너뛰기."""
    waited = 0.0
    if isinstance(answer, dict):
        waited = float(answer.get("waited") or 0.0)
        answer = answer.get("buttons", [])
    picked = [b for b in dict.fromkeys(answer or []) if b in q["buttons"]]
    exclusive = [b for b in picked if b in q["exclusive"]]
    if exclusive:  # '아니요'·'모르겠음' 등은 다른 버튼과 함께 고를 수 없음
        picked = exclusive[:1]
    if not q["multi"]:
        picked = picked[:1]
    return picked, waited
