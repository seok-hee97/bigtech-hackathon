"""C: Claude만 (기획서 6.2, 부록 C.1).

에이전트와 같은 가리기와 같은 유형·위험 요소 정의를 쓰고, 도구·질문·규칙·대응 표 없이 Claude에 한 번 묻습니다.
"""

from __future__ import annotations

from agent.models import ClaudeFailed, load_claude, name_finder
from agent.privacy import baseline_prompt, mask
from agent.score import evidence_ok
from agent.state import SituationIn


def run(case: dict, claude=None, timeout: float = 30, ner=None, redaction: dict | None = None) -> dict:
    """case: {"text", "inputs", "situations"}. 기록 한 줄의 C 부분 (명세 9.3). ner는 화면의 C만 (에이전트와 같게 가림).
    redaction: 화면의 C만. 넘긴 dict에 이 가리기의 번호표를 채움 (기록에는 원래 값을 넣지 않으므로 돌려주는 값에 넣지 않음.
    2026-12-07 세 번째 검토: 화면이 이름 인식을 한 번 더 돌려 번호표를 다시 만들어, 두 번째 인식이 다르면 표시와 원래 값이 어긋날 수 있었음)."""
    claude = claude or load_claude()
    ner_notes: list[str] = []
    m = mask(case["text"], case.get("inputs") or {}, names=name_finder(ner, ner_notes))
    if redaction is not None:
        redaction.update(m["redaction_map"])
    situations = [SituationIn.model_validate(s).model_dump(mode="json", exclude_defaults=True)
                  for s in case.get("situations") or [{"name": "연락만 받음"}]]
    prompt = baseline_prompt(m["masked_text"], m["masked_inputs"], situations)
    try:
        reply = claude.baseline(prompt, timeout=timeout)
        answer, calls, parse_ok, note = reply.value, reply.calls, True, None
    except ClaudeFailed as e:
        answer, calls, parse_ok, note = None, e.calls, False, f"C 실패 ({e.reason})"
    # passed는 근거 원문 일치만. '회사 정보 숨김'은 근거 문장이 없어 지표에서 따로 셈 (명세 9.4)
    raw = [{"name": f["이름"], "evidence": f["근거"], "passed": evidence_ok(f["근거"], m["masked_text"])}
           for f in (answer or {}).get("위험요소", [])]
    return {
        "system": "C",
        "level": answer["위험도"] if answer else None,
        "type": answer["유형"] if answer else None,
        "raw_factors": raw,
        "response": (answer or {}).get("대응", []),
        "parse_ok": parse_ok,
        "answer": answer,
        "counts": {"claude": calls},
        "notes": ner_notes + ([note] if note else []),
    }
