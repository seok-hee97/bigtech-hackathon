"""LangGraph 노드 (기획서 부록 A.8, 구현 상세 명세 3장).

노드는 모델과 도구를 직접 만들지 않고 Nodes가 받은 것을 씁니다 (가짜로 바꾸기 쉽게).
위험 요소는 모두 agent/score.py의 함수가 만듭니다.
"""

from __future__ import annotations

import time

from langchain_core.runnables import RunnableConfig

from agent import privacy, score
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
