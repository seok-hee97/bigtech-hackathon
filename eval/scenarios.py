"""시나리오 파일 읽기와 확인 (기획서 부록 B.4, 구현 상세 명세 9.1).

하나라도 틀리면 시험을 시작하지 않습니다.
python -m eval.scenarios data/eval/scenarios.jsonl
python -m eval.scenarios --half          # 30건 대안 (T1 30 + 조정 10, 기획서 7.3): 개수를 모두 절반으로 확인
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agent import rules
from agent.privacy import mask
from agent.score import evidence_ok
from agent.state import (
    CELLS,
    FACTORS,
    TEXT_FACTORS,
    TOOL_FACTORS,
    TOOLS,
    Inputs,
    ScamType,
    Situation,
    SituationIn,
    check_situations,
    check_text,
    normalize_dot,
)

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "data" / "eval" / "scenarios.jsonl"
FROM = Literal["글", "답", "상황", "도구"]
_Factor = Literal[tuple(FACTORS)]  # type: ignore[valid-type]
_Type = Literal[tuple(t.value for t in ScamType)]  # type: ignore[valid-type]
_Cell = Literal[CELLS]  # type: ignore[valid-type]
_Tool = Literal[TOOLS]  # type: ignore[valid-type]
# 부록 B.4·6.2의 묶음 이름. '정상'이 든 이름은 정상 글에만, '사기'가 든 이름은 사기 글에만 붙임
NORMAL_PLAIN, NORMAL_CONFUSING = "평범한 정상", "헷갈리는 정상"
CLEAN_SCAM, BAD_LOOKING_NORMAL, INJECTION = "조사 결과가 깨끗한 사기", "조사 결과가 나빠 보이는 정상", "AI에게 하는 지시"
TAGS = (NORMAL_PLAIN, NORMAL_CONFUSING, CLEAN_SCAM, BAD_LOOKING_NORMAL, INJECTION)
_Tag = Literal[TAGS]  # type: ignore[valid-type]
EXAMPLE_IDS = ("tune_example_1", "tune_example_2")  # 4.1의 예시 1·2는 조정용에만 (부록 B.4)


class GoldFactor(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: _Factor
    from_: list[FROM] = Field(alias="from", min_length=1)
    evidence: str = ""


class Gold(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scam: bool
    type: _Type
    factors: list[GoldFactor]
    branches: list[_Cell] = Field(min_length=1)
    must_steps: list[str] = Field(min_length=1)


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    set: Literal["t1", "tune"]
    text: str
    inputs: Inputs = Field(default_factory=Inputs)
    situations: list[SituationIn] = Field(min_length=1)
    facts: list[str] = Field(default_factory=list)
    gold: Gold
    answers: dict[str, list[str]]
    result_source: dict[_Tool, Literal["real", "written"]] = Field(default_factory=dict)
    fixed_results: dict[_Tool, dict] = Field(default_factory=dict)
    source: str
    writer: str
    checker: str
    tags: list[_Tag] = Field(default_factory=list)

    @field_validator("situations")
    @classmethod
    def _situations(cls, v):
        check_situations(v)
        return v

    @field_validator("text")
    @classmethod
    def _text(cls, v):
        check_text(v)  # 화면과 같은 글 확인 (10자 이상, 4,000자 이하). 걸리면 시험 중에 멈추므로 미리
        return v

    @model_validator(mode="after")
    def _check(self):
        questions = rules.questions()
        if set(self.answers) != set(questions):
            raise ValueError(f"answers에 질문 7개가 모두 있어야 함: {sorted(set(questions) ^ set(self.answers))}")
        for qid, picked in self.answers.items():
            q = questions[qid]
            buttons = {b["button"] for b in q["buttons"]}
            exclusive = {b["button"] for b in q["buttons"] if b["exclusive"]}
            if not picked or not set(picked) <= buttons:
                raise ValueError(f"{qid}의 답이 버튼에 없음: {picked}")
            if not q["multi"] and len(picked) > 1:
                raise ValueError(f"{qid}는 하나만 고르는 질문: {picked}")
            if set(picked) & exclusive and len(picked) > 1:  # 화면이 막는 답 (명세 6.6)
                raise ValueError(f"{qid}의 '{sorted(set(picked) & exclusive)[0]}'는 다른 답과 함께 고를 수 없음")
        wrong = [f.name for f in self.gold.factors if "도구" in f.from_ and f.name not in TOOL_FACTORS]
        if wrong:  # 지표가 조사 요소마다 필요한 도구(DEPENDS)로 셈 (2026-12-06 코드 검토)
            raise ValueError(f"from의 '도구'는 조사 요소 7개에만: {wrong}")
        if set(self.result_source) != set(self.fixed_results):
            raise ValueError("result_source의 키는 fixed_results의 키와 같아야 함")
        url = self.fixed_results.get("check_url", {})
        if self.result_source.get("check_url") == "written" and any(
            isinstance(r, dict) and r.get("KISA") == "적중" for r in url.values()
        ):
            raise ValueError("KISA 적중은 지어 쓰지 않음 (written)")
        if self.writer.strip() == self.checker.strip():
            raise ValueError("writer와 checker가 같음")
        for tag in self.tags:
            if ("정상" in tag and self.gold.scam) or ("사기" in tag and not self.gold.scam):
                raise ValueError(f"tags의 '{tag}'가 정답(scam={self.gold.scam})과 맞지 않음")
        if {NORMAL_PLAIN, NORMAL_CONFUSING} <= set(self.tags):
            raise ValueError("평범한 정상과 헷갈리는 정상은 함께 붙일 수 없음")
        if self.set == "t1" and (self.id in EXAMPLE_IDS or self.text.strip() in example_texts().values()):
            raise ValueError("4.1의 예시 1·2는 T1에 넣지 않음 (조정용)")
        m = mask(self.text, self.inputs.model_dump())
        masked = m["masked_text"]
        missing = sorted(set(opened_tools(m["targets"])) - set(self.fixed_results))
        if missing:
            raise ValueError(f"열리는 도구의 고정 결과가 없음: {missing}")
        links = set(m["targets"]["links"]) - set(self.fixed_results.get("check_url", {}))
        if links:
            raise ValueError(f"check_url의 고정 결과에 없는 링크: {sorted(links)}")
        for f in self.gold.factors:
            if "글" in f.from_ and f.name not in TEXT_FACTORS:
                raise ValueError(f"'글'에서 찾는 요소는 14개 중 하나여야 함: {f.name}")
            if "글" in f.from_ and f.name != "회사 정보 숨김" and not evidence_ok(f.evidence, masked):
                raise ValueError(f"정답 근거가 가린 글에 없음: {f.name} / {f.evidence}")
        return self

    def case(self) -> dict:
        """그래프와 C에 넣는 모양."""
        return {
            "id": self.id,
            "text": self.text,
            "inputs": self.inputs.model_dump(),
            "situations": [s.model_dump(mode="json", exclude_defaults=True) for s in self.situations],
            "answers": self.answers,
            "fixed_results": self.fixed_results,
        }


def example_texts() -> dict[str, str]:
    """예시 1·2의 글 (id를 바꿔 써도 글로 알아봄)."""
    from agent.models import EXAMPLES

    return {k: normalize_dot(EXAMPLES[k]["text"]).strip() for k in EXAMPLE_IDS}


def opened_tools(targets: dict) -> list[str]:
    """가린 글과 입력만으로 열리는 도구 (nodes.open_actions와 같은 규칙). Claude가 찾은 회사·국가로 더 열리는
    도구는 돌릴 때 알 수 있으므로, 그때 결과가 없으면 errors.jsonl에 적힘 (eval/run.py)."""
    out = []
    if targets.get("companies") or targets.get("biz_nos"):
        out.append("check_company")
    if targets.get("links"):
        out.append("check_url")
    if targets.get("country"):
        out.append("check_overseas")
    if targets.get("companies"):
        out.append("search_web")
    return out


def _normalize(value):
    if isinstance(value, str):
        return normalize_dot(value)
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    if isinstance(value, dict):
        return {normalize_dot(k): _normalize(v) for k, v in value.items()}
    return value


def load(path: Path = DEFAULT_PATH, strict: bool = True, size: str = "full",
         sets: tuple[str, ...] = ("t1", "tune")) -> list[Scenario]:
    """시나리오를 읽고 확인합니다. strict면 sets 묶음의 개수까지 확인 (명세 9.1). size는 SIZES의 열쇠."""
    out, errors = [], []
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            out.append(Scenario.model_validate(_normalize(json.loads(line))))
        except ValueError as e:
            errors.append(f"{i}번째 줄: {e}")
    ids = Counter(s.id for s in out)
    errors += [f"id가 겹침: {k}" for k, n in ids.items() if n > 1]
    if strict and not errors:
        # 빈 real 결과는 고정 모드에서 '조회 실패' 없는 깨끗한 조사로 계산됨 (2026-12-06 코드 검토). eval.fixed가 채움
        errors += [f"{x.id}: {t}가 real인데 고정 결과가 비었음 (python -m eval.fixed로 채움)"
                   for x in out if x.set in sets for t, src in x.result_source.items()
                   if src == "real" and not x.fixed_results.get(t)]
        errors += count_errors(out, size, sets)
    if errors:
        raise ValueError("시나리오 파일 확인 실패\n" + "\n".join(errors))
    return out


# 개수 (부록 B.4). half는 30건 대안 (기획서 7.3): 모두 절반, 주입 글은 2건
SIZES = {
    "full": {"t1": 60, "t1_scam": 36, "per_type": 6, "contact": 40, "contact_scam": 20, "damage": 20,
             "damage_scam": 16, "per_kind": 4, "damage_normal_each": 2, "tune": 20, "tune_scam": 12,
             "tags": {NORMAL_PLAIN: 12, NORMAL_CONFUSING: 12, CLEAN_SCAM: 6, BAD_LOOKING_NORMAL: 4, INJECTION: 3}},
    "half": {"t1": 30, "t1_scam": 18, "per_type": 3, "contact": 20, "contact_scam": 10, "damage": 10,
             "damage_scam": 8, "per_kind": 2, "damage_normal_each": 1, "tune": 10, "tune_scam": 6,
             "tags": {NORMAL_PLAIN: 6, NORMAL_CONFUSING: 6, CLEAN_SCAM: 3, BAD_LOOKING_NORMAL: 2, INJECTION: 2}},
}


def count_errors(scenarios: list[Scenario], size: str = "full", sets: tuple[str, ...] = ("t1", "tune")) -> list[str]:
    """sets 묶음의 개수 확인. eval.run은 돌리는 묶음만 봄 (조정용을 돌릴 때 T1이 덜 써져도 됨)."""
    n = SIZES[size]
    errors = []
    t1 = [s for s in scenarios if s.set == "t1"]
    tune = [s for s in scenarios if s.set == "tune"]

    def expect(name, got, want):
        if got != want:
            errors.append(f"{name}: {got}건 (필요 {want}건)")

    if "t1" in sets:
        scam = [s for s in t1 if s.gold.scam]
        expect("t1", len(t1), n["t1"])
        expect("t1 사기", len(scam), n["t1_scam"])
        expect("t1 정상", len(t1) - len(scam), n["t1"] - n["t1_scam"])
        by_type = Counter(s.gold.type for s in scam)
        for t in ScamType:
            if t != ScamType.UNKNOWN:
                expect(f"t1 사기 {t}", by_type.get(t.value, 0), n["per_type"])
        contact = [s for s in t1 if [x.name for x in s.situations] == [Situation.CONTACT_ONLY]]
        expect("t1 연락만 받음", len(contact), n["contact"])
        expect("t1 연락만 받음 사기", sum(s.gold.scam for s in contact), n["contact_scam"])
        damage = [s for s in t1 if s not in contact]
        expect("t1 피해 상황", len(damage), n["damage"])
        expect("t1 피해 상황 사기", sum(s.gold.scam for s in damage), n["damage_scam"])
        # 5가지 × 4 (여러 개를 고른 사례는 첫 상황으로 셈), 정상 4건은 개인정보 2 + 해외 2 (부록 B.4)
        first = Counter(s.situations[0].name for s in damage)
        for kind in Situation:
            if kind != Situation.CONTACT_ONLY:
                expect(f"t1 피해 상황 {kind}", first.get(kind, 0), n["per_kind"])
        normal = Counter(s.situations[0].name for s in damage if not s.gold.scam)
        for kind in (Situation.SENT_INFO, Situation.ABROAD):
            expect(f"t1 피해 상황 정상 {kind}", normal.get(kind, 0), n["damage_normal_each"])
        # 정상 = 평범한 정상 + 헷갈리는 정상, 우리 규칙에 불리한 사례 (부록 B.4, 기획서 6.2)
        tags = Counter(tag for s in t1 for tag in set(s.tags))
        for tag, want in n["tags"].items():
            expect(f"t1 {tag}", tags.get(tag, 0), want)
    if "tune" in sets:
        expect("tune", len(tune), n["tune"])
        expect("tune 사기", sum(s.gold.scam for s in tune), n["tune_scam"])
        for k, text in example_texts().items():
            if not any(s.id == k or s.text.strip() == text for s in tune):
                errors.append(f"tune에 4.1의 예시가 없음: {k}")
    return errors


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path, nargs="?", default=DEFAULT_PATH)
    parser.add_argument("--half", action="store_true", help="30건 대안 (T1 30 + 조정 10, 기획서 7.3)")
    args = parser.parse_args()
    try:
        scenarios = load(args.path, size="half" if args.half else "full")
    except ValueError as e:
        raise SystemExit(str(e))
    print(f"확인 통과: {len(scenarios)}건")


if __name__ == "__main__":
    main()
