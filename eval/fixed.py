"""실제 조회로 시나리오의 고정 결과 채우기 (기획서 부록 B.4, 구현 상세 명세 9.1).

시나리오에서 `result_source[도구]`가 "real"이고 `fixed_results[도구]`가 빈 {}인 것만 실제 API로 한 번 조회해
채웁니다. 이미 적힌 결과와 "written"(팀이 정한 결과)은 그대로 둡니다. 한 번 채운 결과는 다시 조회하지 않으므로
회차마다 같은 조사 결과로 시험합니다 (기획서 6.2).

조회할 대상은 시험 때 그래프가 여는 것과 같게 가린 글과 입력에서 찾습니다:
  - 회사 (check_company, search_web): `inputs.company` (글에만 있는 회사는 분석이 찾으므로 여기서는 알 수 없음)
  - 사업자번호: 글이나 `inputs.biz_no`
  - 링크 (check_url): 글과 `inputs.links`의 모든 링크
  - 국가 (check_overseas): `inputs.country`, 없으면 글에서 나라 이름이 하나만 나올 때 그 나라
  - 웹 검색의 유형: 정답 유형 (`gold.type`, 검색어에만 씀. 시험에서는 분석의 유형으로 같은 검색어가 됨)

python -m eval.fixed              # data/eval/scenarios.jsonl을 채움 (원래 파일은 scenarios.jsonl.bak)
python -m eval.fixed --dry-run    # 무엇을 조회할지만
웹 검색을 실제로 하려면 .env의 FAKE_MODELS에 claude가 없어야 합니다.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from agent import rules
from agent.privacy import mask
from eval.scenarios import DEFAULT_PATH

CONF = {"time_limit": None, "claude_timeout": 30}  # 기록은 시험과 같이 40초 한도 없이


def todo(scenario: dict) -> list[str]:
    """실제로 조회해 채울 도구 (real인데 결과가 빈 것)."""
    fixed = scenario.get("fixed_results", {})
    return [t for t, src in scenario.get("result_source", {}).items() if src == "real" and not fixed.get(t)]


def tool_state(scenario: dict) -> dict:
    """도구가 읽는 State (그래프의 intake → mask와 같은 값)."""
    inputs = {"links": [], "company": "", "biz_no": "", "country": "", **scenario.get("inputs", {})}
    m = mask(scenario["text"], inputs)
    targets = dict(m["targets"])
    if not targets.get("country"):
        row = rules.country(scenario["text"])  # 글에 나라 이름이 하나만 있을 때만 (둘 이상이면 None)
        targets["country"] = row["name"] if row else ""
    return {"inputs": inputs, "targets": targets, "redaction_map": m["redaction_map"],
            "analysis": {"유형": scenario.get("gold", {}).get("type", "모름")}}


def missing_target(tool: str, state: dict) -> str:
    """조회할 대상이 없으면 그 이유 (조용히 '회사 이름 없음' 같은 결과를 적지 않게)."""
    t = state["targets"]
    if tool in ("check_company", "search_web") and not state["inputs"].get("company"):
        if tool == "search_web" or not t.get("biz_nos"):
            return "inputs.company가 비어 있음 (글에만 있는 회사는 분석이 찾으므로 실제 결과로 기록할 수 없음)"
    if tool == "check_url" and not t.get("links"):
        return "링크가 없음"
    if tool == "check_overseas" and not t.get("country"):
        return "inputs.country가 비었고 글에서 나라를 하나로 정하지 못함"
    return ""


def record(scenarios: list[dict], tools, dry_run: bool = False) -> tuple[list[str], list[str]]:
    """빈 real 결과를 채움 (scenarios를 고쳐 씀). (채운 것, 채우지 못한 것)."""
    done, problems = [], []
    for s in scenarios:
        for tool in todo(s):
            state = tool_state(s)
            why = missing_target(tool, state)
            if why:
                problems.append(f"{s['id']} {tool}: {why}")
                continue
            if dry_run:
                done.append(f"{s['id']} {tool}")
                continue
            result, _, _, notes = getattr(tools, tool)(state, CONF)
            if "조회 실패" in json.dumps(result, ensure_ascii=False):  # 실패를 고정 결과로 남기지 않음
                problems.append(f"{s['id']} {tool}: 조회 실패 ({'; '.join(notes) or result})")
                continue
            s.setdefault("fixed_results", {})[tool] = result
            done.append(f"{s['id']} {tool}")
    return done, problems


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path, nargs="?", default=DEFAULT_PATH)
    parser.add_argument("--dry-run", action="store_true", help="조회하지 않고 할 일만")
    args = parser.parse_args()
    lines = [line for line in args.path.read_text(encoding="utf-8").splitlines() if line.strip()]
    scenarios = [json.loads(line) for line in lines]
    tools = None
    if not args.dry_run:
        from agent.models import fake_names, load_claude
        from agent.tools import Tools

        if any("search_web" in todo(s) for s in scenarios) and "claude" in fake_names():
            raise SystemExit("웹 검색을 실제로 하려면 .env의 FAKE_MODELS에서 claude를 빼세요 (가짜 검색 결과를 기록하지 않게)")
        tools = Tools(mode="live", claude=load_claude())
    done, problems = record(scenarios, tools, args.dry_run)
    if done and not args.dry_run:
        shutil.copy(args.path, args.path.with_name(args.path.name + ".bak"))
        args.path.write_text("".join(json.dumps(s, ensure_ascii=False) + "\n" for s in scenarios), encoding="utf-8")
    print(f"{'조회할 것' if args.dry_run else '채움'} {len(done)}건" + (": " + ", ".join(done) if done else ""))
    if problems:
        print("채우지 못함:\n  " + "\n  ".join(problems))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
