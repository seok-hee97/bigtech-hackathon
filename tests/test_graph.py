"""6단계: 에이전트 반복 (구현 상세 명세 3.3, 9.2, 10장). 가짜 모델과 고정 결과만 씁니다."""

import pytest
from langgraph.types import Command

from agent.graph import build, run_config
from agent.models import EXAMPLES, FakeClaude, FakeKcElectra, Reply
from agent.tools import FixedResultMissing, Tools

EX1, EX2 = EXAMPLES["tune_example_1"], EXAMPLES["tune_example_2"]


class Spy(FakeClaude):
    """고르기에 넘어온 choices를 적어 둠. finish_first면 finish를 먼저 고름."""

    def __init__(self, fail=(), finish_first=False):
        super().__init__(fail)
        self.choices, self.summaries, self.finish_first = [], [], finish_first

    def choose(self, summary, choices, timeout=8):
        self.choices.append(list(choices))
        self.summaries.append(summary)
        if self.finish_first and "finish" in choices:
            self._start("choose")
            return Reply({"행동": "finish", "이유": "더 볼 것 없음 (가짜)"})
        return super().choose(summary, choices, timeout)


def make(example, mode="B", choose_mode="claude", claude=None, tool_mode="fixed", situations=None, **conf):
    claude = claude or Spy()
    graph = build(claude=claude, kcelectra=FakeKcElectra(), tools=Tools(mode=tool_mode, claude=claude))
    cfg = run_config(f"{example.get('id', 'x')}-{mode}", live=False, fixed_results=example["fixed_results"], **conf)
    start = {"raw_text": example["text"], "inputs": example["inputs"],
             "situations": situations or example["situations"], "mode": mode, "choose_mode": choose_mode}
    return graph, cfg, start, claude


def run(graph, cfg, start, answers):
    """질문에서 멈추면 시나리오의 답으로 이어 감 (없으면 모르겠음)."""
    out = graph.invoke(start, cfg)
    while (snap := graph.get_state(cfg)).next:
        qid = snap.interrupts[0].value["qid"]
        out = graph.invoke(Command(resume=answers.get(qid, ["모르겠음"])), cfg)
    return out


def actions(out):
    return [d["action"] for d in out["done"]]


def test_example_1_end_to_end():
    graph, cfg, start, claude = make(EX1)
    graph.invoke(start, cfg)
    snap = graph.get_state(cfg)
    assert snap.next == ("ask_user",)
    q = snap.interrupts[0].value
    assert q["qid"] == "q_courier" and q["multi"] is True and "모르겠음" in q["exclusive"]
    out = graph.invoke(Command(resume=EX1["answers"]["q_courier"]), cfg)
    assert graph.get_state(cfg).next == ()
    assert out["level"] == "높음" and out["level_reason"] == ["현금 수거·전달"]
    assert actions(out) == ["analyze", "ask_user"]
    assert out["counts"]["claude"] == 2 and claude.calls == ["analyze", "choose"]
    cells = list(dict.fromkeys(r["cell"] for r in out["guidance"]))
    assert cells == ["거래 중단 및 검증: 공통", "거래 중단 및 검증: 현금 수거·전달"]
    assert claude.choices[0] == ["check_company", "search_web", "ask_user", "finish"]


class NoSearch(Spy):
    """웹 검색 도구가 없는 모델 (로컬 Gemma 4)."""

    can_search = False


def test_model_without_web_search_does_not_choose_it():
    # 2026-12-07: Gemma 4는 웹 검색이 없어 고르면 늘 '조회 실패'('낮음' → '확인 부족'). 저장해 둔 결과가 없으면 고를 것에서 빼고
    # '확인하지 못한 것'에 남김. 저장해 둔 결과(시연 예시)가 있으면 그대로 씀
    no_stored = {**EX1, "fixed_results": {"check_company": EX1["fixed_results"]["check_company"]}}
    graph, cfg, start, claude = make(no_stored, claude=NoSearch())
    graph.invoke(start, cfg)
    assert claude.choices[0] == ["check_company", "ask_user", "finish"]
    from agent.nodes import unchecked

    assert "웹 검색" in unchecked(graph.get_state(cfg).values, "fixed")
    graph, cfg, start, claude = make(EX1, claude=NoSearch())
    graph.invoke(start, cfg)
    assert claude.choices[0] == ["check_company", "search_web", "ask_user", "finish"]


def test_example_2_end_to_end():
    graph, cfg, start, claude = make(EX2)
    out = run(graph, cfg, start, EX2["answers"])
    assert [(d["action"], d["level_after"]) for d in out["done"]] == [
        ("analyze", "낮음"), ("search_web", "낮음"), ("check_url", "주의"), ("ask_user", "높음")]
    assert out["factors"]["공식과 다른 주소"]["sources"] == ["도구"]
    assert out["counts"]["lookups"] == 2
    assert [r["cell"] for r in out["guidance"]][-1] == "거래 중단 및 검증: 채용 사칭·정보 탈취"


def test_each_action_once():
    graph, cfg, start, claude = make(EX2, claude=Spy(finish_first=False))
    out = run(graph, cfg, start, {})  # 질문에 모르겠음 → 주의에서 남은 회사 확인까지
    assert sorted(actions(out)) == sorted(set(actions(out)))
    assert "check_company" in actions(out)
    for c in claude.choices:
        assert len(c) == len(set(c))


def test_high_goes_straight_to_respond():
    graph, cfg, start, claude = make(EX1, situations=[{"name": "수거·전달 일을 함"}])
    out = graph.invoke(start, cfg)
    assert graph.get_state(cfg).next == ()
    assert actions(out) == ["analyze"] and claude.calls == ["analyze"]
    assert out["guidance"][0]["cell"] == "긴급: 수거·전달 일을 함"


def test_mode_a_removes_finish():
    graph, cfg, start, claude = make(EX1, mode="A")
    graph.invoke(start, cfg)
    assert graph.get_state(cfg).values["prob"] == 0.9
    assert "finish" not in claude.choices[0]


def test_mode_a_low_prob_keeps_finish():
    graph, cfg, start, claude = make(EX2, mode="A")
    graph.invoke(start, cfg)
    assert graph.get_state(cfg).values["prob"] == 0.2 and "finish" in claude.choices[0]


def test_single_choice_skips_claude():
    example = {**EX1, "text": "재택 부업 하실 분 하루 1시간 카톡 문의 주세요", "inputs": {}, "fixed_results": {}}
    graph, cfg, start, claude = make(example, mode="A", threshold=0.05)  # 다른 글의 확률 0.1 ≥ 0.05
    graph.invoke(start, cfg)
    assert graph.get_state(cfg).next == ("ask_user",)
    assert "choose" not in claude.calls


FIRST_CONTACT = {**EX1, "id": "first", "text": "재택 부업 하실 분 하루 1시간 카톡 문의 주세요", "inputs": {},
                 "fixed_results": {}}


@pytest.mark.parametrize("mode, threshold, inputs, level", [
    ("A2", 0.05, {}, "주의"),  # 회사 정보 숨김 + 낮음 + 확률 0.1 ≥ 0.05
    ("A2", 0.5, {}, "낮음"),  # 확률 0.1 < 0.5
    ("A2", 0.05, {"company": "대성테크"}, "낮음"),  # 회사 이름이 있으면 '회사 정보 숨김'이 아님
    ("A", 0.05, {}, "낮음"),  # A는 위험도를 바꾸지 않음
    ("B", 0.05, {}, "낮음"),
])
def test_mode_a2_raises_low_first_contact(mode, threshold, inputs, level):
    # A2 (기획서 6.2, 2026-12-07): 조사가 끝난 뒤 대응 고르기 직전에만 올림. 대응 표도 올린 위험도로 고름
    from agent.state import CELL_ASK_BACK, CELL_STOP_COMMON

    graph, cfg, start, claude = make({**FIRST_CONTACT, "inputs": inputs}, mode=mode, tool_mode="off",
                                     situations=[{"name": "연락만 받음"}], threshold=threshold)
    out = graph.invoke(start, cfg)
    assert out["level"] == level and bool(out.get("local_raised")) is (level == "주의")
    cells = {g["cell"] for g in out["guidance"]}
    if level == "주의":
        # 올린 '주의'에도 되묻기 칸을 먼저 두고, 되묻기와 맞지 않는 '더 답하거나 보내지 않기'는 뺌 (2026-12-07 세 번째 검토)
        assert CELL_STOP_COMMON in cells and out["guidance"][0]["cell"] == CELL_ASK_BACK
        assert "더 답하거나 보내지 않기" not in [g["step"] for g in out["guidance"]]
        assert claude.calls == ["analyze"]  # Claude를 더 부르지 않음
    assert ("prob" in out) is (mode in ("A", "A2"))


def test_local_model_failure_falls_back_to_rules():
    # KcELECTRA가 실패해도 확인 전체가 멈추지 않고 확률 없이 규칙만 (멈춤을 막지도, '주의'로 올리지도 않음). B의 판정 보조 실패와 같음
    class Broken(FakeKcElectra):
        def prob(self, masked_text):
            raise RuntimeError("로컬 추론 오류 (가짜)")

    claude = Spy()
    graph = build(claude=claude, kcelectra=Broken(), tools=Tools(mode="off", claude=claude))
    cfg = run_config("first-broken", live=False, threshold=0.05)
    start = {"raw_text": FIRST_CONTACT["text"], "inputs": {}, "situations": [{"name": "연락만 받음"}],
             "mode": "A2", "choose_mode": "claude"}
    out = graph.invoke(start, cfg)
    assert out["level"] == "낮음" and out["prob"] is None and not out.get("local_raised")
    assert out["analysis"] is not None and any(n.startswith("로컬 모델 실패 (RuntimeError)") for n in out["notes"])


def test_analyze_waits_longer_than_other_claude_calls():
    # 2026-12-07 검토: T2 분석 199건 중 43건(모두 사기 글)이 8초를 넘음. 서비스에서 분석(B는 같이 도는 판정 보조도)만 15초
    from agent.graph import LIVE_CONFIG

    class Keep(Spy):
        def analyze(self, user, timeout=8):
            self.analyze_wait = timeout
            return super().analyze(user, timeout)

        def score(self, user, timeout=8):
            self.score_wait = timeout
            return super().score(user, timeout)

    claude = Keep()
    graph = build(claude=claude, kcelectra=None, tools=Tools(mode="off", claude=claude), claude_signal=True)
    start = {"raw_text": FIRST_CONTACT["text"], "inputs": {}, "situations": [{"name": "연락만 받음"}],
             "mode": "B", "choose_mode": "claude"}
    graph.invoke(start, run_config("first-wait", live=True))
    assert claude.analyze_wait == claude.score_wait == LIVE_CONFIG["analyze_timeout"] == 15
    assert LIVE_CONFIG["claude_timeout"] == 8  # 고르기·요약은 그대로
    assert 2 * LIVE_CONFIG["analyze_timeout"] < LIVE_CONFIG["time_limit"]  # 한 번 더 물어도 40초 안
    graph.invoke(start, run_config("first-wait-eval", live=False))
    assert claude.analyze_wait == 30  # 시험은 전과 같음


def test_mode_a2_keeps_a_blocking_and_level_seen_by_claude():
    # 조사 중에는 A와 같음: 기준값 이상이면 finish를 뺌. Claude가 보는 위험도는 올리기 전 값
    graph, cfg, start, claude = make(FIRST_CONTACT, mode="A2", situations=[{"name": "연락만 받음"}], threshold=0.05)
    graph.invoke(start, cfg)
    assert graph.get_state(cfg).next == ("ask_user",) and "choose" not in claude.calls  # 열린 것이 질문 하나
    out = graph.invoke(Command(resume=["해당 없음"]), cfg)
    assert out["level"] == "주의" and out["local_raised"] is True


# ── B: A2의 로컬 모델 자리에 Claude 확률 (기획서 6.2 'B', 2026-12-07) ──


def make_b(example, claude=None, situations=None, tool_mode="off", claude_signal=True, **conf):
    claude = claude or Spy()
    graph = build(claude=claude, kcelectra=None, tools=Tools(mode=tool_mode, claude=claude),
                  claude_signal=claude_signal)
    cfg = run_config(f"{example.get('id', 'x')}-B", live=False, fixed_results=example["fixed_results"], **conf)
    start = {"raw_text": example["text"], "inputs": example["inputs"],
             "situations": situations or [{"name": "연락만 받음"}], "mode": "B", "choose_mode": "claude"}
    return graph, cfg, start, claude


@pytest.mark.parametrize("claude_threshold, inputs, level", [
    (0.05, {}, "주의"),  # 회사 정보 숨김 + 낮음 + Claude 확률 0.1 ≥ 0.05
    (0.5, {}, "낮음"),  # 0.1 < 0.5
    (0.05, {"company": "대성테크"}, "낮음"),  # 회사 이름이 있으면 '회사 정보 숨김'이 아님
])
def test_mode_b_claude_raises_low_first_contact(claude_threshold, inputs, level):
    from agent.state import CELL_ASK_BACK

    graph, cfg, start, claude = make_b({**FIRST_CONTACT, "inputs": inputs}, claude_threshold=claude_threshold)
    out = graph.invoke(start, cfg)
    assert out["level"] == level and bool(out.get("claude_raised")) is (level == "주의")
    assert not out.get("local_raised") and "prob" not in out  # KcELECTRA는 쓰지 않음
    assert out["claude_prob"] == 0.1 and sorted(claude.calls) == ["analyze", "score"]
    assert out["counts"]["claude"] == 2  # 분석 1번 + 판정 보조 1번
    if level == "주의":  # A2와 같이 올린 '주의'에도 되묻기 칸을 먼저
        assert out["guidance"][0]["cell"] == CELL_ASK_BACK


def test_mode_b_without_signal_is_the_rule_only_trunk():
    # 시험의 공통 줄기 (claude_signal 끔): 전과 같이 Claude 확률을 묻지 않고 규칙만. A는 이 기록에서 이어 감
    graph, cfg, start, claude = make_b(FIRST_CONTACT, claude_signal=False, claude_threshold=0.05)
    out = graph.invoke(start, cfg)
    assert out["level"] == "낮음" and "claude_prob" not in out and claude.calls == ["analyze"]


def test_mode_b_claude_blocks_finish_like_a():
    # 조사 중에는 A와 같음: Claude 확률이 기준값 이상이면 '높음' 전에는 finish를 고를 수 없음
    graph, cfg, start, claude = make_b(EX2, tool_mode="fixed", situations=EX2["situations"], claude_threshold=0.05)
    graph.invoke(start, cfg)
    assert claude.choices and all("finish" not in c for c in claude.choices)
    graph, cfg, start, claude = make_b(EX2, tool_mode="fixed", situations=EX2["situations"], claude_threshold=0.99)
    graph.invoke(start, cfg)
    assert "finish" in claude.choices[0]


def test_mode_b_score_failure_falls_back_to_rules():
    # 판정 보조가 실패하면 신호 없이 규칙만 (멈춤을 막지도, '주의'로 올리지도 않음). 분석은 그대로
    graph, cfg, start, claude = make_b(FIRST_CONTACT, claude=Spy(fail=("score",)), claude_threshold=0.05)
    out = graph.invoke(start, cfg)
    assert out["level"] == "낮음" and out["claude_prob"] is None and not out.get("claude_raised")
    assert out["analysis"] is not None and any(n.startswith("판정 보조 실패") for n in out["notes"])


def test_mode_b_score_sees_only_the_masked_text():
    # 판정 보조에는 분석과 같은 가린 글만 보냄 (번호표의 원래 값을 보내지 않음)
    class Keep(Spy):
        def score(self, user, timeout=8):
            self.score_input = user
            return super().score(user, timeout)

    example = {**FIRST_CONTACT, "text": "재택 부업 하실 분 010-1234-5678 로 카톡 문의 주세요"}
    graph, cfg, start, claude = make_b(example, claude=Keep(), claude_threshold=0.05)
    out = graph.invoke(start, cfg)
    assert "010-1234-5678" not in claude.score_input and out["masked_text"] in claude.score_input
    assert claude.score_input.startswith("<받은글>\n")


def test_system_mode_accepts_a2(monkeypatch):
    from agent import graph as G

    monkeypatch.setattr(G, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("SYSTEM_MODE", "A2")
    assert G.system_mode() == "A2"
    monkeypatch.setenv("SYSTEM_MODE", "D")
    with pytest.raises(ValueError, match="A, A2, B, C"):
        G.system_mode()
    monkeypatch.delenv("SYSTEM_MODE")
    assert G.system_mode() == "A2"  # 최종 구성 (12/7 팀 결정)


def test_claude_failure_falls_back_to_fixed_order():
    graph, cfg, start, claude = make(EX2, claude=Spy(fail=("choose",)))
    graph.invoke(start, cfg)
    values = graph.get_state(cfg).values
    assert values["next_action"] == "ask_user"  # 정해진 순서의 첫 행동
    assert values["counts"]["fallback"] == 1 and values["notes"]


def test_after_choose_failure_no_more_claude_waits():
    # Claude가 멈췄으면 다음 고르기에서 다시 기다리지 않고 정해진 순서로 (40초 안에 끝나게, A.7)
    claude = Spy(fail=("choose",))
    graph, cfg, start, _ = make(EX2, claude=claude)
    out = run(graph, cfg, start, {"q_fake": ["해당 없음"]})
    assert len(claude.choices) == 1  # 첫 고르기만 Claude에 물음
    assert out["counts"]["fallback"] == 1 and len([a for a in actions(out) if a != "analyze"]) >= 2


def test_claude_wait_fits_time_left():
    import time

    from agent.tools import wait_for

    state = {"started_at": time.monotonic() - 35, "waited": 0.0}
    assert wait_for(state, {"time_limit": 40}, 8, attempts=2) <= 2.6  # 남은 5초를 두 번에 나눔
    assert wait_for(state, {"time_limit": None}, 8) == 8  # 시험은 한도 없음
    assert wait_for({"started_at": time.monotonic() - 60}, {"time_limit": 40}, 8) == 1.0
    assert wait_for({"started_at": time.monotonic() - 30, "waited": 20}, {"time_limit": 40}, 20) == 20  # 답한 시간은 뺌


def test_fixed_choose_mode_never_calls_claude():
    graph, cfg, start, claude = make(EX2, choose_mode="fixed")
    out = run(graph, cfg, start, EX2["answers"])
    assert actions(out) == ["analyze", "ask_user"] and out["level"] == "높음"
    assert claude.calls == ["analyze"]


def test_tool_mode_off():
    graph, cfg, start, claude = make(EX2, tool_mode="off")
    out = graph.invoke(start, cfg)
    assert graph.get_state(cfg).next == () and actions(out) == ["analyze"]
    assert claude.calls == ["analyze"]


def test_time_limit():
    graph, cfg, start, claude = make(EX2, time_limit=0)
    out = graph.invoke(start, cfg)
    assert graph.get_state(cfg).next == () and actions(out) == ["analyze"]


def test_few_seconds_left_goes_to_respond():
    import time
    from agent.nodes import MIN_LEFT, over_time
    cfg = {"configurable": {"time_limit": 40}}
    assert over_time({"started_at": time.monotonic() - (40 - MIN_LEFT + 1)}, cfg)  # 4초 남음 → 대응으로
    assert not over_time({"started_at": time.monotonic() - 20}, cfg)
    assert not over_time({"started_at": time.monotonic() - 100}, {"configurable": {"time_limit": None}})


def test_after_choose_rechecks_time():
    # 고르는 동안 시간이 거의 다 가면 고른 조사를 시작하지 않고 대응으로 (2026-12-06 코드 검토). 질문은 그대로
    import time

    from agent.nodes import MIN_LEFT, after_choose

    cfg = {"configurable": {"time_limit": 40}}
    late = {"started_at": time.monotonic() - (40 - MIN_LEFT + 1)}
    assert after_choose({**late, "next_action": "check_url"}, cfg) == "respond"
    assert after_choose({**late, "next_action": "ask_user"}, cfg) == "ask_user"
    gone = {"started_at": time.monotonic() - 41}  # 고르기가 두 번 시간 초과돼 남은 시간이 0 아래 (2026-12-07 전체 검토)
    assert after_choose({**gone, "next_action": "ask_user"}, cfg) == "ask_user"
    assert after_choose({**late, "next_action": "finish"}, cfg) == "respond"
    assert after_choose({"started_at": time.monotonic(), "next_action": "check_url"}, cfg) == "check_url"
    assert after_choose({**late, "next_action": "check_url"}, {"configurable": {"time_limit": None}}) == "check_url"


def test_long_tools_need_enough_time_left():
    # 웹 검색·국민연금 조회는 끝낼 시간이 없으면 시작하지 않음 (2026-12-07 검토: 시간 초과로 '확인 부족'이 되었음)
    import time

    from agent.nodes import TOOL_MIN_LEFT, after_choose

    cfg = {"configurable": {"time_limit": 40}}
    left_13 = {"started_at": time.monotonic() - 27}
    assert after_choose({**left_13, "next_action": "search_web"}, cfg) == "respond"
    assert after_choose({**left_13, "next_action": "check_company"}, cfg) == "check_company"
    assert after_choose({**left_13, "next_action": "check_business"}, cfg) == "check_business"
    assert after_choose({**left_13, "next_action": "ask_user"}, cfg) == "ask_user"
    left_10 = {"started_at": time.monotonic() - 30}
    named = {"targets": {"companies": ["○○상사"]}}
    assert after_choose({**left_10, **named, "next_action": "check_company"}, cfg) == "respond"
    # 사업자번호만 있으면 국세청 조회(최대 5초)라 12초를 기다리지 않음 (2026-12-07 검토)
    biz_only = {"targets": {"companies": [], "biz_nos": ["[사업자1]"]}}
    assert after_choose({**left_10, **biz_only, "next_action": "check_company"}, cfg) == "check_company"
    left_3 = {"started_at": time.monotonic() - 37}
    assert after_choose({**left_3, **biz_only, "next_action": "check_company"}, cfg) == "respond"
    assert after_choose({"started_at": time.monotonic(), "next_action": "search_web"}, cfg) == "search_web"
    assert after_choose({**left_10, "next_action": "search_web"}, {"configurable": {"time_limit": None}}) == "search_web"
    # 저장해 둔 결과(고정 결과 모드의 예시)가 있는 조사는 조회하지 않으므로 기다리지 않음 (2026-12-07 서비스 검토)
    stored = {"configurable": {"time_limit": 40, "fixed_results": {"search_web": {}, "check_company": {}}}}
    assert after_choose({**left_13, "next_action": "search_web"}, stored) == "search_web"
    assert after_choose({**left_10, **named, "next_action": "check_company"}, stored) == "check_company"
    assert after_choose({**left_3, "next_action": "search_web"}, stored) == "respond"  # 5초 미만이면 그래도 끝냄
    assert TOOL_MIN_LEFT["search_web"] > TOOL_MIN_LEFT["check_company"]


def test_fixed_result_missing_stops():
    example = {**EX2, "fixed_results": {}}
    graph, cfg, start, _ = make(example)
    with pytest.raises(FixedResultMissing):
        graph.invoke(start, cfg)


def test_skip_question_keeps_level():
    graph, cfg, start, _ = make(EX1)
    graph.invoke(start, cfg)
    out = graph.invoke(Command(resume=[]), cfg)
    asked = [d for d in out["done"] if d["action"] == "ask_user"][0]
    assert asked["level_before"] == asked["level_after"] == "낮음"
    assert out["answers"] == {"q_courier": []}


def test_waited_from_screen():
    graph, cfg, start, _ = make(EX1)
    graph.invoke(start, cfg)
    graph.invoke(Command(resume={"buttons": ["현금·물건 전달"], "waited": 12.5}), cfg)
    assert graph.get_state(cfg).values["waited"] == 12.5


# ── 시험: B의 체크포인트에서 이어 가기 (명세 9.2) ────────


def choose_points(graph, cfg):
    history = list(graph.get_state_history(cfg))  # 새 것부터
    chooses = [s for s in history if s.next == ("choose",)]
    return chooses[-1], chooses[0]  # first_choose, last_choose


def test_fork_b_fixed_from_first_choose():
    graph, cfg, start, claude = make(EX2)
    b = run(graph, cfg, start, EX2["answers"])
    first, _ = choose_points(graph, cfg)
    n_calls = len(claude.calls)
    fork = graph.update_state(first.config, {"choose_mode": "fixed"}, as_node="score")
    graph.invoke(None, {"configurable": {**cfg["configurable"], **fork["configurable"]}})
    q = graph.get_state(cfg).interrupts[0].value["qid"]  # 갈라진 가지가 이 thread의 맨 끝
    bf = graph.invoke(Command(resume=EX2["answers"][q]), cfg)
    assert actions(bf) == ["analyze", "ask_user"] and bf["level"] == "높음"
    assert len(claude.calls) == n_calls  # Claude를 더 부르지 않음
    assert actions(b) == ["analyze", "search_web", "check_url", "ask_user"]  # B는 그대로


def test_fork_a_from_last_choose():
    claude = Spy(finish_first=True)
    graph, cfg, start, _ = make(EX1, claude=claude)
    b = run(graph, cfg, start, EX1["answers"])
    assert actions(b) == ["analyze", "finish"] and b["level"] == "낮음"
    _, last = choose_points(graph, cfg)
    fork = graph.update_state(last.config, {"mode": "A", "prob": 0.9}, as_node="score")
    graph.invoke(None, {"configurable": {**cfg["configurable"], **fork["configurable"]}})
    assert "finish" not in claude.choices[-1]
    snap = graph.get_state(cfg)
    a = graph.invoke(Command(resume=EX1["answers"][snap.interrupts[0].value["qid"]]), cfg)
    assert a["level"] == "높음" and "finish" not in actions(a)
    assert a["analysis"] == b["analysis"]  # 분석은 B의 것 그대로


def test_mask_node_uses_local_ner_and_goes_on_when_it_fails():
    # 화면의 그래프만 로컬 이름 인식을 씀 (시험은 규칙만). 실패하면 규칙으로만 가리고 notes에 적음 (2026-12-06)
    from agent.models import FakeNer

    text = EX2["text"] + " 받는분 윤서연"
    for ner, shown in ((FakeNer(), False), (FakeNer(fail=True), True), (None, True)):
        claude = Spy()
        graph = build(claude=claude, kcelectra=FakeKcElectra(), tools=Tools(mode="off", claude=claude), ner=ner)
        cfg = run_config(f"ner-{shown}-{ner is None}", live=False)
        out = graph.invoke({"raw_text": text, "inputs": {}, "situations": [{"name": "연락만 받음"}]}, cfg)
        assert ("윤서연" in out["masked_text"]) is shown
        assert ("이름 인식 실패 (가짜 실패): 규칙으로만 가림" in out["notes"]) is (ner is not None and shown)


# ── 2026-12-07 세 번째 검토 ──


def test_choose_leaves_out_tools_that_cannot_finish():
    # 시간이 모자란 조사를 고르면 after_choose가 대응으로 보내, 할 수 있는 질문도 하지 않고 끝났음
    import time

    from agent.nodes import Nodes, startable

    cfg = {"configurable": {"time_limit": 40}}
    state = {"started_at": time.monotonic() - 30, "done": [], "choose_mode": "claude", "mode": "B", "counts": {},
             "targets": {"companies": ["가나물류"], "links": ["[링크1]"]},  # 10초 남음
             "situations": [], "analysis": {"유형": "모름"}, "factors": {}, "score": 0, "level": "낮음",
             "masked_text": "재택 부업 [링크1: abc.com]", "masked_inputs": {}}
    assert startable(["search_web", "check_company", "check_url", "ask_user"], state, cfg) == ["check_url", "ask_user"]
    assert startable(["search_web"], state, {"configurable": {"time_limit": None}}) == ["search_web"]

    class SlowClaude:  # 고르는 동안 6초를 써서, 고른 링크 확인을 끝낼 수 없게 됨 (남은 4초 < 5초)
        def __init__(self):
            self.offered = []

        def choose(self, summary, choices, timeout):
            self.offered.append(choices)
            state["started_at"] -= 6
            return Reply({"행동": "check_url", "이유": "링크"}, 1)

    claude = SlowClaude()
    nodes = Nodes(claude=claude)
    nodes.tools = type("T", (), {"mode": "live"})()
    out = nodes.choose(state, cfg)
    assert claude.offered == [["check_url", "ask_user", "finish"]]  # 웹 검색·회사 확인은 처음부터 고를 것에 없음
    assert out["next_action"] == "ask_user" and "남은 시간이 모자라" in out["next_reason"]


def test_prob_uses_text_masked_by_rules_only():
    # 서비스는 이름 인식으로 더 가린 글의 확률을 써서 학습 글과 모양이 달랐음
    from agent.nodes import Nodes

    seen = []

    class Model:
        threshold = 0.5

        def prob(self, text):
            seen.append(text)
            return 0.1

    class Claude:
        def analyze(self, user, timeout):
            from agent.models import Reply
            return Reply({"유형": "모름", "위험요소": [], "회사": [], "국가": ""}, 1)

    nodes = Nodes(claude=Claude(), kcelectra=Model(), tools=None)
    raw = "보낸 사람 김민수, 재택 부업 문의 010-1234-5678"  # 이름은 이름 인식만 찾음 (규칙은 직함·소개가 있어야 함)
    state = {"raw_text": raw, "inputs": {}, "mode": "A2", "situations": [],
             "masked_text": "보낸 사람 [이름1], 재택 부업 문의 [전화1]", "masked_inputs": {}}
    nodes.analyze(state, {})
    from agent import privacy

    assert seen == [privacy.mask(raw)["masked_text"]] and "김민수" in seen[0]


def test_verify_skips_companies_that_are_only_mask_labels():
    # 2026-12-07 전체 검토: 분석이 '[이름1]'을 회사로 적으면 빈 이름으로 웹 검색·회사 조회를 열어 40초 중 15~30초를 썼음
    from agent.nodes import Nodes

    state = {"analysis": {"위험요소": [], "회사": ["[이름1]", "[이름2] 대표", "가나물류"], "국가": "", "유형": "모름"},
             "masked_text": "[이름1] 대표입니다. 가나물류 서류 전달 알바", "situations": [{"name": "연락만 받음"}],
             "masked_inputs": {"links": [], "company": "", "biz_no": "", "country": ""},
             "targets": {"companies": [], "links": [], "hosts": {}, "biz_nos": [], "country": ""}}
    assert Nodes(claude=None).verify(state, {"configurable": {}})["targets"]["companies"] == ["가나물류"]


def test_intake_rejects_a_biz_no_that_is_not_ten_digits():
    # 2026-12-07 전체 검토: 화면과 같은 검사를 그래프 입구에서도 (privacy.check_biz_no)
    from agent.nodes import Nodes

    state = {"raw_text": "서류 전달 알바 일당 15만 원, 카톡으로 연락 주세요", "inputs": {"biz_no": "없음"}}
    with pytest.raises(ValueError, match="10자리"):
        Nodes(claude=None).intake(state, {"configurable": {}})


def test_service_waits_longer_only_for_real_local_gemma(monkeypatch):
    # 2026-12-08: 로컬 Gemma 4는 사기 글 분석이 15초를 자주 넘겨 두 번 다 실패('확인 부족') → 이 모델만 대기·한도를 늘림
    from agent import models
    from agent.graph import LIVE_CONFIG, run_config, service_waits

    monkeypatch.setattr(models, "load_dotenv", lambda *_: None)
    monkeypatch.setenv("FAKE_MODELS", "")
    for provider in ("claude", "gpt"):
        monkeypatch.setenv("LLM_PROVIDER", provider)
        assert service_waits() == {}
    monkeypatch.setenv("LLM_PROVIDER", "gemma")
    conf = run_config("x", **service_waits())["configurable"]
    assert conf["time_limit"] == 90 and conf["analyze_timeout"] == 60 and conf["claude_timeout"] == 20
    assert LIVE_CONFIG["time_limit"] == 40 and LIVE_CONFIG["analyze_timeout"] == 15  # 다른 모델은 그대로
    monkeypatch.setenv("FAKE_MODELS", "claude")  # 가짜 모델(화면 시험)은 그대로
    assert service_waits() == {}
