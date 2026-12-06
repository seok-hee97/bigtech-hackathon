"""위험 요소와 위험도 (기획서 부록 A.2·A.3, 구현 상세 명세 5장).

모두 State를 바꾸지 않는 함수입니다. 같은 입력에는 같은 답이 나옵니다.
노드와 시험 기록의 다시 계산(명세 9.6)이 이 함수들을 함께 씁니다.

위험 요소 하나의 모양: {"name", "grade", "sources": [찾은 곳], "evidence": [str], "detail": str, "tools": [도구]}
"""

from __future__ import annotations

import re
import unicodedata

from agent import rules
from agent.privacy import link_kind, registered_domain
from agent.state import (
    FACTORS,
    HIDDEN_COMPANY,
    Grade,
    Handed,
    Level,
    Reason,
    Sent,
    Situation,
    Source,
)

GRADE_RANK = {Grade.WEAK: 0, Grade.MEDIUM: 1, Grade.STRONG: 2}
FAILED = "조회 실패"
TRAVEL_NOTE = "근무 지역이 경보 지역인지 확인 필요"


def _cfg(cfg: dict | None) -> dict:
    return cfg or rules.score_config()


def factor(name: str, source: str, evidence: str = "", grade: str | None = None,
           detail: str = "", tool: str | None = None) -> dict:
    if name not in FACTORS:
        raise ValueError(f"없는 위험 요소: {name}")
    return {  # 값은 모두 str (StrEnum을 그대로 두지 않음: 체크포인트와 기록에 그대로 저장)
        "name": name,
        "grade": str(grade or FACTORS[name][0]),
        "sources": [str(source)],
        "evidence": [evidence] if evidence else [],
        "detail": detail,
        "tools": [tool] if tool else [],
    }


# ── 근거 확인 (명세 5.3) ─────────────────────────────────


def norm(text: str) -> str:
    """띄어쓰기, 줄바꿈, 문장부호·기호(유니코드 P*, S*)를 지운 문자열."""
    return "".join(
        ch for ch in text if not ch.isspace() and unicodedata.category(ch)[0] not in ("P", "S")
    )


def evidence_ok(evidence: str, masked_text: str) -> bool:
    n = norm(evidence or "")
    return bool(n) and n in norm(masked_text)


def evidence_span(text: str, evidence: str) -> tuple[int, int] | None:
    """evidence_ok와 같이 띄어쓰기·문장부호를 무시하고 글에서 근거의 자리 (시작, 끝). 화면의 색칠에 씀."""
    kept = [i for i, ch in enumerate(text) if norm(ch)]
    key = norm(evidence or "")
    at = "".join(text[i] for i in kept).find(key) if key else -1
    return None if at < 0 else (kept[at], kept[at + len(key) - 1] + 1)


# ── 상황 (명세 5.2) ──────────────────────────────────────


def situation_factors(situations: list[dict]) -> list[dict]:
    out = []
    for s in situations:
        name = s["name"]  # 이름은 agent/state.py의 것만 씀 (기획서 A.1)
        if name == Situation.SENT_INFO and Sent.CODE_APP in s.get("sent", []):
            out.append(factor("인증번호·앱 설치 요구", Source.SITUATION, f"상황: {name} ({Sent.CODE_APP})"))
        elif name == Situation.SENT_MONEY and s.get("reason") == Reason.WORK:
            out.append(factor("돈 먼저 요구", Source.SITUATION, f"상황: {name} ({Reason.WORK})"))
        elif name == Situation.HANDED:
            for item, fname in ((Handed.BANK, "통장·카드 요구"), (Handed.SIM, "유심·휴대폰 요구")):
                if item in s.get("handed", []):
                    out.append(factor(fname, Source.SITUATION, f"상황: {name} ({item})"))
        elif name == Situation.COURIER:
            out.append(factor("현금 수거·전달", Source.SITUATION, f"상황: {name}"))
    return out


# ── 글 (명세 5.3) ────────────────────────────────────────


def hourly(amount: float, unit: str, hours: float | None, cfg: dict | None = None) -> float | None:
    """시간당 금액 (원). 건당은 계산하지 않음."""
    p = _cfg(cfg)["pay"]
    h = hours or None
    if unit == "시간":
        return amount
    if unit == "일":
        return amount / (h or p["day_hours"])
    if unit == "주":
        return amount / (h * p["week_days"] if h else p["week_hours"])
    if unit == "월":
        return amount / (h * p["month_days"] if h else p["month_hours"])
    if unit == "연":
        return hourly(amount / 12, "월", h, cfg)
    return None


def pay_factor(pay: dict | None, masked_text: str, cfg: dict | None = None) -> dict | None:
    """너무 높은 보수 (코드가 정함)."""
    p = _cfg(cfg)["pay"]
    if not pay or not pay.get("단순업무") or not evidence_ok(pay.get("근거", ""), masked_text):
        return None
    per_hour = hourly(pay["금액"], pay["단위"], pay.get("하루시간"), cfg)
    if per_hour is None or per_hour < p["min_wage"] * p["multiple"]:
        return None
    detail = f"시간당 {round(per_hour):,}원, 최저임금의 {per_hour / p['min_wage']:.1f}배"
    return factor("너무 높은 보수", Source.CODE, pay["근거"], detail=detail)


def hidden_company(analysis: dict, masked_text: str, masked_inputs: dict) -> bool:
    """회사 정보 숨김: 회사 이름, 사업자번호, 국내 주소가 글과 입력에 모두 없음."""
    return not (
        analysis.get("회사")
        or masked_inputs.get("company")
        or masked_inputs.get("biz_no")
        or re.search(r"\[사업자\d+\]", masked_text)
        or re.search(r"\[주소\d+\]", masked_text)
    )


def text_factors(analysis: dict | None, masked_text: str, masked_inputs: dict,
                 pay_check: bool = True, cfg: dict | None = None) -> tuple[list[dict], list[dict]]:
    """(글·코드의 위험 요소, 근거가 없어 버린 Claude 요소)."""
    if analysis is None:
        return [], []
    found, rejected = [], []
    for item in analysis.get("위험요소", []):
        if evidence_ok(item["근거"], masked_text):
            found.append(factor(item["이름"], Source.TEXT, item["근거"]))
        else:
            rejected.append({"name": item["이름"], "evidence": item["근거"]})
    if pay_check and (f := pay_factor(analysis.get("보수"), masked_text, cfg)):
        found.append(f)
    if hidden_company(analysis, masked_text, masked_inputs):
        found.append(factor(HIDDEN_COMPANY, Source.CODE, "회사 이름·사업자번호·주소 없음"))
    return found, rejected


# ── 답 (명세 5.4) ────────────────────────────────────────


def answer_factors(answers: dict) -> list[dict]:
    out = []
    table = rules.questions()
    for qid, picked in (answers or {}).items():
        by_button = {b["button"]: b["factor"] for b in table[qid]["buttons"]}
        for button in picked:
            if by_button.get(button):
                out.append(factor(by_button[button], Source.ANSWER, f"질문 {qid}: {button}"))
    return out


# ── 조사 결과 (명세 5.5) ─────────────────────────────────


def _result(results: dict, tool: str):
    envelope = (results or {}).get(tool)
    return envelope.get("result") if envelope else None


def link_hosts(targets: dict, masked_text: str, masked_inputs: dict) -> dict[str, str]:
    """[링크N] → 호스트 (가린 글과 가린 입력의 표시에서 읽음)."""
    hosts = dict(targets.get("hosts", {}))
    shown = re.findall(r"\[(링크\d+): ([^\]]+)\]", masked_text + " " + " ".join(masked_inputs.get("links", [])))
    for name, host in shown:
        hosts.setdefault(f"[{name}]", host)
    return hosts


def tool_factors(results: dict, targets: dict, masked_text: str, masked_inputs: dict,
                 cfg: dict | None = None) -> tuple[list[dict], list[str]]:
    """(도구의 위험 요소, notes)."""
    c = _cfg(cfg)
    out, notes = [], []

    def add(name, evidence, tool, grade=None):
        out.append(factor(name, Source.TOOL, evidence, grade=grade, tool=tool))

    url = _result(results, "check_url")
    if isinstance(url, dict):
        for label, r in url.items():
            if not isinstance(r, dict):
                continue
            shown = f"{label[:-1]}: {r.get('도메인', '')}]"
            if r.get("KISA") == "적중":
                add("피싱 주소", f"{shown} KISA 피싱 주소 목록과 같음", "check_url")
            days = r.get("등록일수")
            if r.get("종류") == "보통" and isinstance(days, int) and days <= c["domain"]["new_days"]:
                add("새로 만든 도메인", f"{shown} 등록 {days}일 전 (RDAP)", "check_url")

    company = _result(results, "check_company")
    web = _result(results, "search_web")
    if isinstance(company, dict):
        nts = company.get("국세청")
        if nts in ("휴업", "폐업"):
            add("폐업·휴업 사업자", f"국세청: {nts}", "check_company")
        if nts == "국세청에 없음":
            add("회사 실체 확인 안 됨", "국세청: 국세청에 없는 사업자번호", "check_company", grade=Grade.MEDIUM)
    if (
        isinstance(company, dict)
        and isinstance(web, dict)
        and not targets.get("biz_nos")
        and company.get("국민연금") == "없음"
        and web.get("회사찾음") == "없음"
    ):
        f = factor("회사 실체 확인 안 됨", Source.TOOL, "국민연금 없음, 웹 검색에서 회사를 찾지 못함",
                   tool="check_company")
        f["tools"].append("search_web")
        out.append(f)

    if isinstance(web, dict):
        official = [d for d in web.get("공식도메인", []) if registered_domain(d)]
        if official:
            official_reg = {registered_domain(d) for d in official}
            for label, host in link_hosts(targets, masked_text, masked_inputs).items():
                if link_kind(host) == "보통" and registered_domain(host) not in official_reg:
                    add("공식과 다른 주소",
                        f"{label[:-1]}: {host}]의 도메인 ≠ 공식 도메인 {', '.join(official)} (웹 검색으로 추정)",
                        "search_web")
        if web.get("사기보도"):
            add("사기 보도", "사기 보도: " + ", ".join(web["사기보도"]), "search_web")

    travel = _result(results, "check_overseas")
    if isinstance(travel, dict) and isinstance(travel.get("단계"), int):
        if travel["단계"] >= c["travel"]["min_level"]:
            # 가장 높은 단계가 일부 지역이어도 나라 전체가 기준 이상이면 강 (기획서 A.2 '나라 전체면 강')
            whole = travel.get("범위") == "전체" or (travel.get("전체단계") or 0) >= c["travel"]["min_level"]
            evidence = f"{travel.get('국가', '')} 여행경보 {travel['단계']}단계 ({travel.get('범위', '')})"
            if travel.get("전체단계"):
                evidence += f", 나라 전체 {travel['전체단계']}단계"
            add("여행경보 3단계 이상", evidence, "check_overseas", grade=Grade.STRONG if whole else Grade.MEDIUM)
            if not whole:
                notes.append(TRAVEL_NOTE)
    return out, notes


# ── 합치기와 위험도 (명세 5.6) ───────────────────────────


def merge(*lists: list[dict]) -> dict[str, dict]:
    """이름별 하나. 갈래는 높은 쪽, 찾은 곳·근거·도구는 합침."""
    out: dict[str, dict] = {}
    for items in lists:
        for f in items:
            cur = out.get(f["name"])
            if cur is None:
                out[f["name"]] = {k: (list(v) if isinstance(v, list) else v) for k, v in f.items()}
                continue
            if GRADE_RANK[Grade(f["grade"])] > GRADE_RANK[Grade(cur["grade"])]:
                cur["grade"] = f["grade"]
            for key in ("sources", "evidence", "tools"):
                cur[key] += [v for v in f[key] if v not in cur[key]]
            cur["detail"] = cur["detail"] or f["detail"]
    return out


def failed(analysis: dict | None, results: dict) -> bool:
    """분석이 실패했거나, 돌린 도구의 결과 어딘가에 '조회 실패'가 있음."""
    def has_fail(value) -> bool:
        if isinstance(value, dict):
            return any(has_fail(v) for v in value.values())
        if isinstance(value, list):
            return any(has_fail(v) for v in value)
        return value == FAILED

    return analysis is None or any(has_fail(_result(results, t)) for t in (results or {}))


def decide(factors: dict[str, dict], is_failed: bool, cfg: dict | None = None) -> tuple[float, str, list[str]]:
    """(점수, 위험도, 위험도를 정한 요소)."""
    c = _cfg(cfg)
    points = {Grade.MEDIUM: c["points"]["medium"], Grade.WEAK: c["points"]["weak"]}
    strong = [n for n, f in factors.items() if f["grade"] == Grade.STRONG]
    counted = [n for n, f in factors.items() if f["grade"] != Grade.STRONG]
    score = sum(points[Grade(factors[n]["grade"])] for n in counted)
    if strong:
        level, reason = Level.HIGH, strong
    elif score >= c["levels"]["high"]:
        level, reason = Level.HIGH, counted
    elif score >= c["levels"]["caution"]:
        level, reason = Level.CAUTION, counted
    else:
        level, reason = Level.LOW, counted
    if level == Level.LOW and is_failed:
        level = Level.UNSURE
    return score, level.value, reason


def local_floor(level: str | None, factor_names, prob: float | None, threshold: float | None) -> str | None:
    """A2 (기획서 6.2, 2026-12-07): 에이전트가 끝난 뒤 '회사 정보 숨김'이고 '낮음'이고 KcELECTRA 확률이 기준값
    이상이면 '주의'. 그 밖('확인 부족'·'주의'·'높음', 확률이나 기준값 없음)은 그대로이고 '높음'으로는 올리지 않음.
    factor_names는 위험 요소 이름을 담은 것 (State의 factors dict나 이름 집합). 서비스(respond)와 시험(eval.a2)이 같이 씀."""
    if (level == Level.LOW and HIDDEN_COMPANY in factor_names and prob is not None and threshold is not None
            and prob >= threshold):
        return Level.CAUTION.value
    return level


def all_factors(state: dict, pay_check: bool = True, cfg: dict | None = None) -> tuple[dict, list, list]:
    """State에서 위험 요소를 처음부터 다시 만듭니다. (factors, rejected, notes)."""
    text, rejected = text_factors(state.get("analysis"), state["masked_text"], state["masked_inputs"],
                                  pay_check, cfg)
    tools, notes = tool_factors(state.get("results", {}), state["targets"], state["masked_text"],
                                state["masked_inputs"], cfg)
    merged = merge(situation_factors(state["situations"]), text, answer_factors(state.get("answers", {})), tools)
    return merged, rejected, notes
