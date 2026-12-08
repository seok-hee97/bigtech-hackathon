"""LangGraph 노드 (기획서 부록 A.8, 구현 상세 명세 3장).

노드는 모델과 도구를 직접 만들지 않고 Nodes가 받은 것을 씁니다 (가짜로 바꾸기 쉽게).
위험 요소는 모두 agent/score.py의 함수가 만듭니다.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from agent import privacy, rules, score
from agent.models import ClaudeFailed, name_finder
from agent.tools import time_left, wait_for
from agent.state import (
    CELL_EMERGENCY,
    CELL_EXTRA,
    CELL_ASK_BACK,
    CELL_MONEY,
    CELL_STOP_COMMON,
    CELL_STOP_TYPE,
    CLAUDE_MODES,
    COUNT_KEYS,
    EMERGENCY_ORDER,
    FIXED_ORDER,
    HIDDEN_COMPANY,
    LOCAL_MODES,
    NOTE_LOW,
    NOTE_MONEY_UNKNOWN,
    Inputs,
    Level,
    Reason,
    Situation,
    SituationIn,
    check_situations,
    check_text,
)


def opt(config: RunnableConfig | None, key: str, default=None):
    """실행 설정 (명세 3.4)."""
    return ((config or {}).get("configurable") or {}).get(key, default)


class Nodes:
    def __init__(self, claude, kcelectra=None, tools=None, ner=None, claude_signal: bool = False):
        self.claude = claude
        self.kcelectra = kcelectra
        self.tools = tools
        self.ner = ner  # 로컬 이름 인식 (화면만. 시험은 None으로 규칙만, 2026-12-06)
        # B의 판정 보조 (기획서 6.2 'B'): 켜면 B에서 Claude 확률을 잼. 시험의 공통 줄기(B 기록에서 A가 이어 감)는 끔
        self.claude_signal = claude_signal

    def signal(self, state: dict, config: RunnableConfig | None) -> tuple[float | None, float | None]:
        """(확률, 기준값): A·A2는 KcELECTRA, B는 Claude (기획서 6.2 'B'). 신호가 없으면 (None, None)."""
        mode = state.get("mode")
        if mode in LOCAL_MODES:
            return state.get("prob"), opt(config, "threshold", getattr(self.kcelectra, "threshold", None))
        if mode in CLAUDE_MODES:
            return state.get("claude_prob"), opt(config, "claude_threshold",
                                                 getattr(self.claude, "score_threshold", None))
        return None, None

    # ── 판단 단계 (4단계) ──

    def intake(self, state: dict, config: RunnableConfig) -> dict:
        text = check_text(state.get("raw_text", ""))
        situations = [SituationIn.model_validate(s) for s in state.get("situations") or [{"name": "연락만 받음"}]]
        check_situations(situations)
        sits = [s.model_dump(mode="json", exclude_defaults=True) for s in situations]
        inputs = Inputs.model_validate(state.get("inputs") or {}).model_dump()
        privacy.check_links(inputs["links"])
        privacy.check_biz_no(inputs["biz_no"])
        return {
            "raw_text": text,
            "situations": sits,
            "inputs": inputs,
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
        notes: list[str] = []
        out = privacy.mask(state["raw_text"], state["inputs"], names=name_finder(self.ner, notes))
        return {**out, "notes": notes} if notes else out

    def analyze(self, state: dict, config: RunnableConfig) -> dict:
        user = privacy.analysis_input(state["masked_text"], state["masked_inputs"], state["situations"])
        # 분석만 따로 기다림 (graph.LIVE_CONFIG의 analyze_timeout 15초, 2026-12-07 검토). 없으면 claude_timeout
        timeout = opt(config, "analyze_timeout", opt(config, "claude_timeout", 8))
        out: dict = {}
        notes: list[str] = []
        pending = None
        if state.get("mode") in CLAUDE_MODES and self.claude_signal:
            # B의 판정 보조: 분석과 같은 가린 글로 Claude 확률을 분석과 동시에 물음 (걸린 시간이 늘지 않게, 기획서 6.2 'B')
            pool = ThreadPoolExecutor(max_workers=1)
            pending = pool.submit(self.claude.score, privacy.score_input(state["masked_text"]), timeout)
            pool.shutdown(wait=False)
        try:
            reply = self.claude.analyze(user, timeout=timeout)
            out["analysis"], calls = reply.value, reply.calls
        except ClaudeFailed as e:
            out["analysis"], calls = None, e.calls
            notes.append(f"분석 실패 ({e.reason})")
        if pending is not None:
            try:
                scored = pending.result()
                out["claude_prob"], calls = float(scored.value), calls + scored.calls
            except ClaudeFailed as e:  # 실패하면 신호 없음: 멈춤을 막지도, '주의'로 올리지도 않음 (A2에서 확률이 없을 때와 같음)
                out["claude_prob"], calls = None, calls + e.calls
                notes.append(f"판정 보조 실패 ({e.reason}): Claude 확률 없이 규칙만으로 판단")
        out["counts"] = {"claude": calls}
        if state.get("mode") in LOCAL_MODES and self.kcelectra is not None:
            # 학습·시험 글처럼 규칙으로만 가린 글의 확률 (2026-12-07 세 번째 검토: 서비스는 이름 인식으로 더 가린 글을 넣어, 학습 글과 모양이
            # 달랐음. 시험은 이름 인식 없이 돌아 같음). 이 글은 노트북 안에서만 쓰고 Claude에 보내거나 State에 넣지 않음
            model_text = privacy.mask(state["raw_text"], state["inputs"])["masked_text"]
            try:
                out["prob"] = float(self.kcelectra.prob(model_text))
            except Exception as e:  # noqa: BLE001 - 로컬 추론 오류(메모리, 토크나이저 등)
                # 실패하면 신호 없음: B의 판정 보조 실패와 같이 멈춤을 막지도, '주의'로 올리지도 않고 규칙만으로 판단
                # (2026-12-07 검토: 전에는 잡지 않아 확인 전체가 오류로 멈췄음)
                out["prob"] = None
                notes.append(f"로컬 모델 실패 ({type(e).__name__}): 확률 없이 규칙만으로 판단")
        if notes:
            out["notes"] = notes
        return out

    def verify(self, state: dict, config: RunnableConfig) -> dict:
        analysis = state.get("analysis")
        found, rejected = score.text_factors(
            analysis, state["masked_text"], state["masked_inputs"], opt(config, "pay_check", True)
        )
        targets = dict(state["targets"])
        companies = list(targets.get("companies", []))
        for name in (analysis or {}).get("회사", []):
            # 조회할 이름이 남는 것만 (2026-12-07 전체 검토: '[이름1]'처럼 가린 표시뿐인 회사로 빈 이름 웹 검색을 열어
            # 40초 중 15~30초를 썼음. '회사 정보 숨김'은 analysis.회사를 그대로 봄)
            if name and name not in companies and privacy.lookup_name(name):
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
        """유형에 맞는 질문 1개로 멈춤 (명세 6.6). interrupt 앞에서 API를 부르거나 State를 바꾸지 않음.
        설정의 fixed_question(화면의 예시 1)이 있으면 그 질문 (2026-12-07: 실제 Claude가 유형을 '모름'으로 보면 예시 1이
        현금 전달 대신 다른 질문을 해 시연마다 결과가 달랐음)."""
        q = question_payload((state.get("analysis") or {}).get("유형") or "모름", conf(config).get("fixed_question", ""))
        picked, waited = parse_answer(interrupt(q), q)
        return {"answers": {q["qid"]: picked}, "waited": state.get("waited", 0.0) + waited}


    # ── 반복과 대응 (6단계) ──

    @property
    def tool_mode(self) -> str:
        return self.tools.mode if self.tools is not None else "off"

    def choose(self, state: dict, config: RunnableConfig) -> dict:
        """분기 5 (명세 3.3): 열린 조사와 finish 중 하나. 남은 시간에 끝내지 못할 조사는 고를 것에 넣지 않음
        (2026-12-07 세 번째 검토: 전에는 고른 뒤 after_choose가 대응으로 보내, 시간이 되는 다른 조사(질문 등)도 하지 않고 끝났음)."""
        opened = open_actions(state, self.tool_mode)
        if not getattr(self.claude, "can_search", True):
            # 웹 검색 도구가 없는 모델(Gemma 4, 2026-12-07): 고르면 늘 '조회 실패'라 '낮음'이 '확인 부족'이 됨. 고를 것에서 빼고
            # '확인하지 못한 것'에 남김 (unchecked는 open_actions를 그대로 봄). 저장해 둔 결과(시연 예시)가 있으면 그대로 씀
            opened = [a for a in opened if a != "search_web" or a in (conf(config).get("fixed_results") or {})]
        opts = startable(opened, state, config)
        if not opts:
            return {"next_action": None,
                    "next_reason": "남은 시간에 끝낼 수 있는 조사 없음" if opened else "열린 조사 없음"}
        if state.get("choose_mode") == "fixed":
            return {"next_action": first_in(FIXED_ORDER, opts), "next_reason": "정해진 순서"}
        prob, threshold = self.signal(state, config)  # A·A2는 KcELECTRA, B는 Claude 확률 (기획서 6.2 'B')
        blocked = prob is not None and threshold is not None and prob >= threshold
        choices = opts if blocked else opts + ["finish"]
        if len(choices) == 1:
            return {"next_action": choices[0], "next_reason": "고를 것이 하나"}
        if (state.get("counts") or {}).get("fallback"):  # 앞에서 고르기가 실패했으면 다시 기다리지 않음 (A.7)
            return {"next_action": first_in(FIXED_ORDER, opts), "next_reason": "앞의 고르기 실패로 정해진 순서"}
        try:
            reply = self.claude.choose(privacy.outbound(state, choices), choices,
                                       timeout=wait_for(state, conf(config), opt(config, "claude_timeout", 8),
                                                        attempts=2))
        except ClaudeFailed as e:
            later = startable(opts, state, config)  # 기다린 만큼 남은 시간이 줄었음
            return {
                "next_action": first_in(FIXED_ORDER, later) if later else None,
                "next_reason": f"Claude 실패로 정해진 순서 ({e.reason})",
                "counts": {"claude": e.calls, "fallback": 1},
                "notes": [f"조사 고르기 실패 ({e.reason}), 정해진 순서로 대체"],
            }
        action, reason = reply.value["행동"], reply.value.get("이유", "")
        if action not in choices:  # 구조화 출력이라 생기지 않지만, 생기면 정해진 순서
            action = first_in(FIXED_ORDER, opts)
        if action != "finish" and not startable([action], state, config):
            # 고르는 동안(Claude) 남은 시간이 줄어 고른 조사를 끝낼 수 없으면, 아직 할 수 있는 조사를 정해진 순서로
            later = startable(opts, state, config)
            action = first_in(FIXED_ORDER, later) if later else None
            reason = f"고른 조사({reply.value['행동']})는 남은 시간이 모자라 " + (
                "정해진 순서로 할 수 있는 조사" if later else "대응으로")
        return {"next_action": action, "next_reason": reason, "counts": {"claude": reply.calls}}

    def respond(self, state: dict, config: RunnableConfig) -> dict:
        """대응 고르기 (명세 8장). A2는 먼저 로컬 모델로 '낮음'을 '주의'로 올릴지 정함 (score.local_floor).
        조사가 끝난 뒤라 Claude가 본 위험도는 A와 같고, 대응 표는 올린 위험도로 고름."""
        type_ = (state.get("analysis") or {}).get("유형") or "모름"
        level, out = state["level"], {}
        if state.get("mode") in ("A2", *CLAUDE_MODES):  # A2는 KcELECTRA, B는 Claude 확률로 같은 규칙 (기획서 6.2 'B')
            prob, threshold = self.signal(state, config)
            raised = score.local_floor(level, state.get("factors") or {}, prob, threshold)
            if raised != level:
                flag = "local_raised" if state.get("mode") == "A2" else "claude_raised"
                level, out["level"], out[flag] = raised, raised, True
        out["guidance"] = build_guidance(state["situations"], level, type_, unchecked(state, self.tool_mode),
                                         (state.get("targets") or {}).get("country", ""),
                                         no_company=HIDDEN_COMPANY in (state.get("factors") or {}),
                                         ask_back=bool(out.get("local_raised") or out.get("claude_raised")))
        if state.get("next_action") == "finish":
            out["done"] = [{"action": "finish", "reason": state.get("next_reason", ""),
                            "level_before": state["level"], "level_after": state["level"]}]
        return out


def open_actions(state: dict, tool_mode: str) -> list[str]:
    """분기 4: 지금 할 수 있는 행동. 한 번 쓴 행동은 빠짐."""
    if tool_mode == "off":
        return []
    used = {d["action"] for d in state.get("done", [])}
    t = state.get("targets", {})
    acts = []
    if t.get("companies") or t.get("biz_nos"):
        acts.append("check_company")
    if t.get("links"):
        acts.append("check_url")
    if t.get("country"):
        acts.append("check_overseas")
    if t.get("companies"):
        acts.append("search_web")
    acts.append("ask_user")
    return [a for a in acts if a not in used]


def first_in(order, opts: list[str]) -> str:
    return next(a for a in order if a in opts)


def conf(config: RunnableConfig | None) -> dict:
    return (config or {}).get("configurable") or {}


MIN_LEFT = 5.0  # 남은 시간이 이보다 짧으면 다음 조사를 시작하지 않고 대응으로 (고르기·조사·대응이 40초를 넘기지 않게, 2026-12-06 코드 검토)


# 오래 걸리는 조사는 이만큼 남았을 때만 시작 (2026-12-07 검토, 추정값): 웹 검색은 검색 약 12초 + 요약, 국민연금은 5.5~10.8초.
# 남은 시간이 모자란 채 시작하면 요약·조회가 시간 초과로 '조회 실패'가 되어, '낮음'이던 정상 글이 '확인 부족'이 되고 40초도
# 넘겼음. 시작하지 않으면 '확인하지 못한 것'에 나옴
TOOL_MIN_LEFT = {"search_web": 18.0, "check_company": 12.0}


def over_time(state: dict, config: RunnableConfig | None) -> bool:
    left = time_left(state, conf(config))
    return left is not None and left < MIN_LEFT


def after_score(state: dict, config: RunnableConfig) -> str:
    """분기 3·6: 높음이거나 시간이 넘으면 respond."""
    if state.get("level") == Level.HIGH or over_time(state, config):
        return "respond"
    return "choose"


def after_choose(state: dict, config: RunnableConfig) -> str:
    """고른 뒤에도 시간을 다시 봄: 고르기(Claude)가 남은 시간을 거의 다 쓰면 조사를 시작하지 않고 대응으로
    (2026-12-06 코드 검토: 고르기만 5초 여유를 보고, 고른 조사는 남은 시간이 거의 없어도 시작했음).
    질문은 사용자가 답하는 시간을 세지 않고 곧바로 멈추므로 그대로 물음. 시작하지 못한 조사는 '확인하지 못한 것'에 나옴."""
    action = state.get("next_action")
    if action in (None, "finish") or (action != "ask_user" and over_time(state, config)):
        return "respond"
    left = time_left(state, conf(config))
    # 끝내지 못할 조사는 시작하지 않음. 질문은 늘 (2026-12-07 전체 검토: 고르기가 두 번 시간 초과되면 남은 시간이 0 아래라
    # 질문까지 건너뛰었음. startable은 질문을 늘 고를 수 있다고 봄)
    if action != "ask_user" and left is not None and left < tool_min_left(action, state, config):
        return "respond"
    return action


def startable(actions: list[str], state: dict, config: RunnableConfig | None) -> list[str]:
    """지금 시작해도 40초 안에 끝낼 수 있는 행동 (after_choose와 같은 기준). 질문은 답하는 시간을 세지 않아 늘 됨."""
    left = time_left(state, conf(config))
    if left is None:
        return list(actions)
    return [a for a in actions if a == "ask_user" or (left >= MIN_LEFT and left >= tool_min_left(a, state, config))]


def tool_min_left(action: str, state: dict, config: RunnableConfig | None = None) -> float:
    """조사를 시작하려면 남아 있어야 하는 시간. 회사 확인은 국민연금을 조회할 때(회사 이름이 있을 때)만 12초이고,
    사업자번호만 있으면 국세청 조회(최대 5초)라 MIN_LEFT로 충분함 (2026-12-07 검토: 사업자번호만 있을 때도 12초를 봐서
    남은 5~12초에 국세청 조회를 건너뛰었음). 저장해 둔 결과(`fixed_results`, 고정 결과 모드의 예시)가 있는 조사는 조회하지
    않으므로 0초 (2026-12-07 서비스 검토: 예시도 웹 검색 18초를 기다려, Claude가 느리면 조사 카드가 빠질 수 있었음)."""
    if action in (conf(config).get("fixed_results") or {}):
        return 0.0
    if action == "check_company" and not (state.get("targets") or {}).get("companies"):
        return 0.0
    return TOOL_MIN_LEFT.get(action, 0.0)


# ── 대응 (명세 8장) ──────────────────────────────────────


def guide_rows(cell: str) -> list[dict]:
    """guide.csv의 칸을 order 순으로. 연락처와 근거를 붙임."""
    contacts = rules.contacts()
    out = []
    for row in rules.guide()[cell]:
        out.append({
            "cell": cell,
            "step": row["step"],
            "sent": row["sent"],
            "country": row["country"],
            "contacts": [{k: contacts[c][k] for k in ("id", "name", "phone", "url")} for c in row["contacts"]],
            "sources": row["sources"],
        })
    return out


PREVENTABLE = (Situation.SENT_INFO, Situation.ABROAD)


def build_guidance(situations: list[dict], level: str, type_: str, missing: list[str],
                   country: str = "", no_company: bool = False, ask_back: bool = False) -> list[dict]:
    """country는 근무 국가 이름. country 열이 있는 줄(그 나라의 대사관 번호 등)은 그 나라일 때만 보임.
    no_company는 '회사 정보 숨김'(회사 이름·사업자번호·주소가 모두 없음): 낮음·확인 부족이면 되물을 문장 칸을 붙임.
    ask_back은 A2가 회사 정보 숨김인 '낮음'을 '주의'로 올렸을 때: 주의여도 되물을 문장 칸을 붙임."""
    found = rules.country(country)
    iso = found["iso2"] if found else ""
    return [r for r in _guidance(situations, level, type_, missing, no_company, ask_back)
            if not r.get("country") or r["country"] == iso]


REPORT_CONTACTS = ("police", "counterscam")  # 112, 1394


def first_steps(guidance: list[dict], limit: int = 3, level: str = "") -> tuple[list[dict], str]:
    """결과 화면 맨 위의 '먼저 할 일': 칸마다 첫 줄을 build_guidance의 순서(급한 것 먼저)대로 limit칸까지.

    긴급 칸의 첫 줄에 연락처가 없으면 그 칸에서 연락처가 있는 첫 줄(112·은행 신고)도 함께 보임. '돈을 보냄 (일·수익)'의
    첫 줄은 '추가 입금을 멈추기'이고 거래정지 요청은 둘째 줄이라, 첫 줄만 보이면 가장 급한 신고가 상자에서 빠졌음
    (2026-12-06 코드 검토). '낮음의 예방 조치' 안내는 할 일이 아니라 아래 긴급 대응을 읽는 법이라 따로 돌려주고,
    '확인하지 못한 것' 줄은 뺌. 전에는 할 일이 위험 요소·받은 글·조사 결과 아래에 있어 두세 화면을 내려야 보였음
    (2026-12-06 화면 검토). 높음인데 고른 줄에 연락처가 없으면 112·1394 신고 줄을 하나 더 (2026-12-07 화면 검토: 예시 1의
    높음에서 상자에 신고 번호가 없고 '할 일 전체'에만 있었음)."""
    note = next((r["step"] for r in guidance if r["cell"] == NOTE_LOW), "")
    rows = [r for r in guidance if r["cell"] != NOTE_LOW and not r["step"].startswith("확인하지 못한 것: ")]
    cells = list(dict.fromkeys(r["cell"] for r in rows))[:limit]
    out = []
    for cell in cells:
        in_cell = [r for r in rows if r["cell"] == cell]
        out.append(in_cell[0])
        if cell.startswith("긴급:") and not in_cell[0]["contacts"]:
            out += [r for r in in_cell if r["contacts"]][:1]
    if level == Level.HIGH and not any(r["contacts"] for r in out):
        out += [r for r in rows if any(c.get("id") in REPORT_CONTACTS for c in r["contacts"])][:1]
    return out, note


def _guidance(situations: list[dict], level: str, type_: str, missing: list[str],
              no_company: bool = False, ask_back: bool = False) -> list[dict]:
    order = {str(s): i for i, s in enumerate(EMERGENCY_ORDER)}
    damage = sorted((s for s in situations if s["name"] != Situation.CONTACT_ONLY), key=lambda s: order[s["name"]])
    low = level in (Level.LOW, Level.UNSURE)
    out = []
    # '꼭 하지 않아도 되는 예방 조치'는 정상 채용에서도 생기는 상황(입사 서류, 정식 해외 취업)만일 때 (A.6의 1).
    # 돈·통장·수거·전달이 있으면 지급정지 3영업일처럼 급한 일이라 붙이지 않음
    if damage and low and all(s["name"] in PREVENTABLE for s in damage):
        out += guide_rows(NOTE_LOW)
    for s in damage:
        if s["name"] == Situation.SENT_MONEY:
            if s.get("reason") == Reason.UNKNOWN:
                out += guide_rows(NOTE_MONEY_UNKNOWN)
                out += guide_rows(CELL_MONEY[Reason.WORK]) + guide_rows(CELL_MONEY[Reason.IMPERSONATION])
            else:
                out += guide_rows(CELL_MONEY[Reason(s["reason"])])
        elif s["name"] == Situation.SENT_INFO:
            out += [r for r in guide_rows(CELL_EMERGENCY[Situation.SENT_INFO])
                    if not r["sent"] or r["sent"] in s.get("sent", [])]
        else:
            out += guide_rows(CELL_EMERGENCY[Situation(s["name"])])
    if not low:
        # A2가 올린 '주의'(2026-12-07 세 번째 검토): 규칙 점수로는 '낮음'(위험 요소가 없거나 약함)이고 회사 정보도 숨긴 글이라, 회사 정보를 되묻는 것이 먼저.
        # 되묻기와 맞지 않는 '더 답하거나 보내지 않기'는 빼고 (되묻기 줄에 '신분증·계좌번호는 보내지 않기'가 있음)
        # 대표번호 확인·신고 줄은 둠. 전에는 되묻기 칸이 낮음·확인 부족에만 있어, A2가 올리면 가장 쓸모 있는 할 일이 빠졌음
        if ask_back:
            out += guide_rows(CELL_ASK_BACK)
        out += [r for r in guide_rows(CELL_STOP_COMMON) if not (ask_back and r["step"] == STOP_REPLY)]
        if type_ in CELL_STOP_TYPE:
            out += guide_rows(CELL_STOP_TYPE[type_])
    else:
        # 낮음·확인 부족의 되묻기. 그 밖의 주의 이상(위의 A2가 올린 것 빼고)은 '더 답하거나 보내지 않기'가 먼저라 답장을 권하지 않음
        if no_company:
            out += guide_rows(CELL_ASK_BACK)
        out += guide_rows(CELL_EXTRA)
        step = "확인하지 못한 것: " + ", ".join(missing) if missing else "확인하지 못한 것: 없음"
        out.append({"cell": CELL_EXTRA, "step": step, "sent": "", "contacts": [], "sources": []})
    return out


STOP_REPLY = "더 답하거나 보내지 않기"  # 거래 중단 칸의 첫 줄 (rules/guide.csv)

FAIL_LABELS = {"국세청": "국세청", "국민연금": "국민연금"}


def unchecked(state: dict, tool_mode: str) -> list[str]:
    """열려 있었지만 하지 않은 조사와 '조회 실패'가 난 조사 (명세 8장)."""
    out = [privacy.TOOL_LABELS[a] for a in open_actions(state, tool_mode)]
    if state.get("analysis") is None:
        out.insert(0, "글 분석 (실패)")
    for tool, envelope in (state.get("results") or {}).items():
        r = envelope.get("result")
        if tool == "check_company" and isinstance(r, dict):
            out += [f"{k} (조회 실패)" for k in ("국세청", "국민연금") if r.get(k) == score.FAILED]
        elif score.failed({}, {tool: envelope}):
            out.append(f"{privacy.TOOL_LABELS[tool]} (조회 실패)")
    return out


def question_payload(type_: str, qid: str = "") -> dict:
    q = rules.questions()[qid] if qid in rules.questions() else rules.question_for(type_)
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
    if exclusive:  # '아니요'·'모르겠음' 등은 다른 버튼과 함께 고를 수 없음 (화면이 막음)
        # 그래도 함께 오면 위험 요소가 있는 답을 남김. 위험 답을 버려 위험도가 내려가지 않게
        picked = [b for b in picked if b not in q["exclusive"]] or exclusive[:1]
    if not q["multi"]:
        picked = picked[:1]
    return picked, waited


def answer_problem(picked: list[str], q: dict) -> str:
    """화면에서 답하기 전에 확인. 문제가 없으면 빈 문자열."""
    exclusive = [b for b in picked if b in q["exclusive"]]
    if exclusive and len(picked) > 1:
        return f"'{exclusive[0]}'는 다른 답과 함께 고를 수 없습니다"
    return ""
