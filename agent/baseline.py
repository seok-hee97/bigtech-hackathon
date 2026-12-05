"""C: Claude만 (기획서 6.2, 부록 C.1).

에이전트와 같은 가리기와 같은 유형·위험 요소 정의를 쓰고, 도구·질문·규칙·대응 표 없이 Claude에 한 번 묻습니다.
"""

from __future__ import annotations

from agent.models import ClaudeFailed, load_claude
from agent.privacy import baseline_prompt, mask
from agent.score import evidence_ok
from agent.state import SituationIn

HIDDEN = "회사 정보 숨김"  # C의 근거 확인에서 빼는 요소 (명세 9.4: 확인 없이 셈)


def run(case: dict, claude=None, timeout: float = 30) -> dict:
    """case: {"text", "inputs", "situations"}. 기록 한 줄의 C 부분 (명세 9.3)."""
    claude = claude or load_claude()
    m = mask(case["text"], case.get("inputs") or {})
    situations = [SituationIn.model_validate(s).model_dump(mode="json", exclude_defaults=True)
                  for s in case.get("situations") or [{"name": "연락만 받음"}]]
    prompt = baseline_prompt(m["masked_text"], m["masked_inputs"], situations)
    try:
        reply = claude.baseline(prompt, timeout=timeout)
        answer, calls, parse_ok, note = reply.value, reply.calls, True, None
    except ClaudeFailed as e:
        answer, calls, parse_ok, note = None, e.calls, False, f"C 실패 ({e.reason})"
    raw = [
        {"name": f["이름"], "evidence": f["근거"],
         "passed": f["이름"] == HIDDEN or evidence_ok(f["근거"], m["masked_text"])}
        for f in (answer or {}).get("위험요소", [])
    ]
    return {
        "system": "C",
        "level": answer["위험도"] if answer else None,
        "type": answer["유형"] if answer else None,
        "raw_factors": raw,
        "response": (answer or {}).get("대응", []),
        "parse_ok": parse_ok,
        "answer": answer,
        "counts": {"claude": calls},
        "notes": [note] if note else [],
    }
