"""1단계(초안)·8단계(출처 확인): rules/ 표 7개 (구현 상세 명세 2장, 10장)."""

import re
from datetime import date

import pytest

from agent import rules
from agent.state import (
    CELLS,
    FACTORS,
    NOTES,
    QUESTION_ID,
    TEXT_FACTORS,
    Sent,
    Situation,
)

CONTACT_IDS = {
    "police", "counterscam", "ecrm", "fss", "pd_fss", "msafer", "payinfo", "gov24",
    "kisa_privacy", "moel", "work24", "mofa_consular", "kh_embassy", "klac", "telecom",
}
EXCLUSIVE_BUTTONS = {"아니요", "해당 없음", "없음", "모르겠음"}
FROM_RESULT = "조회 결과"  # 근거 URL이 조회 결과의 출처에 있는 요소 (사기 보도)
PHONE = re.compile(r"(?<![\d])(?:\+\d{2,3}-\d{1,2}-\d{3,4}-\d{3,4}|1\d{2,3})(?![\d])")


def _urls_ok(urls: list[str]) -> bool:
    return bool(urls) and all(u.startswith("https://") or u == FROM_RESULT for u in urls)


def _all_rows():
    yield from rules.factors().values()
    for rows in rules.guide().values():
        yield from rows
    yield from rules.contacts().values()


# ── factors.csv ──────────────────────────────────────────


def test_factors_match_names():
    table = rules.factors()
    assert list(table) == list(FACTORS)
    for name, (grade, detector) in FACTORS.items():
        assert table[name]["grade"] == grade
        assert table[name]["detector"] == detector


def test_factors_filled():
    for name, row in rules.factors().items():
        for col in ("grade", "detector", "meaning", "basis", "basis_url"):
            assert row[col], (name, col)
        assert len(rules.split(row["basis"])) == len(rules.split(row["basis_url"])), name
        assert _urls_ok(rules.split(row["basis_url"])), name


def test_factors_grade_alt():
    alt = {n: r["grade_alt"] for n, r in rules.factors().items() if r["grade_alt"]}
    assert alt == {"여행경보 3단계 이상": "보통", "회사 실체 확인 안 됨": "보통"}


# ── questions.csv ────────────────────────────────────────


def test_questions():
    table = rules.questions()
    assert set(table) == set(QUESTION_ID.values())
    for type_, qid in QUESTION_ID.items():
        q = table[qid]
        assert q["type"] == type_
        assert rules.question_for(type_) is q
        buttons = [b["button"] for b in q["buttons"]]
        assert "모르겠음" in buttons
        assert len(set(buttons)) == len(buttons)
        for b in q["buttons"]:
            assert b["factor"] == "" or b["factor"] in TEXT_FACTORS, (qid, b)
            assert b["exclusive"] == (b["button"] in EXCLUSIVE_BUTTONS), (qid, b)


def test_question_text_same_within_qid():
    seen = {}
    for row in rules._read_csv("questions.csv"):
        assert seen.setdefault(row["qid"], row["question"]) == row["question"]


# ── guide.csv ────────────────────────────────────────────


def test_guide_cells():
    assert set(rules.guide()) == set(CELLS) | set(NOTES)


def test_guide_rows():
    contacts = rules.contacts()
    for cell, rows in rules.guide().items():
        assert [r["order"] for r in rows] == list(range(1, len(rows) + 1)), cell
        for r in rows:
            assert r["step"] and r["basis"], (cell, r["order"])
            assert _urls_ok(rules.split(r["basis_url"])), (cell, r["order"])
            assert FROM_RESULT not in r["basis_url"]
            assert set(r["contacts"]) <= set(contacts), (cell, r["contacts"])
            if r["sent"]:
                assert cell == f"긴급: {Situation.SENT_INFO}"
                assert r["sent"] in {s.value for s in Sent}
            if r["country"]:  # 그 나라일 때만 보이는 줄 (대사관 번호)
                assert cell == f"긴급: {Situation.ABROAD}" and rules.country(r["country"]), (cell, r["order"])


def test_guide_numbers_are_contacts():
    """할 일 문장에 나오는 번호는 그 줄의 연락처 id에 모두 있어야 합니다."""
    contacts = rules.contacts()
    for cell, rows in rules.guide().items():
        for r in rows:
            phones = {contacts[c]["phone"] for c in r["contacts"]}
            for number in PHONE.findall(r["step"]):
                assert number in phones, (cell, r["order"], number)


# ── contacts.csv ─────────────────────────────────────────


def test_contacts():
    table = rules.contacts()
    assert set(table) == CONTACT_IDS
    for cid, row in table.items():
        assert row["name"] and row["purpose"], cid
        assert row["phone"] or row["url"], cid
        assert _urls_ok([row["basis_url"]]), cid
        assert not row["url"] or row["url"].startswith("https://"), cid


# ── score.toml, shorteners.txt, platforms.txt ───────────


def test_score_config():
    cfg = rules.score_config()
    assert cfg["points"] == {"medium": 1.0, "weak": 0.5}
    assert cfg["levels"]["caution"] < cfg["levels"]["high"]
    assert set(cfg["pay"]) == {
        "min_wage", "multiple", "day_hours", "week_days", "week_hours", "month_days", "month_hours"
    }
    assert set(cfg["domain"]) == {"new_days", "official_min_days"}
    assert cfg["travel"]["min_level"] == 3
    # B의 판정 보조 기준값: 참고 (나)에서 시험 글을 재기 전에 정한 값 (eval/out/claude-score/threshold.json)
    assert cfg["claude_score"]["threshold"] == 0.720000001


def test_domain_lists():
    short, plat = rules.domains("shorteners"), rules.domains("platforms")
    assert short and plat and not (short & plat)
    for d in short | plat:
        assert re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", d), d


# ── 출처 확인 (8단계) ────────────────────────────────────


def test_checked_on_format():
    for row in _all_rows():
        if row["checked_on"]:
            date.fromisoformat(row["checked_on"])


@pytest.mark.skip(reason="8단계 남은 것: factors.csv '지원하지 않은 회사의 연락'의 출처가 요소를 뒷받침하지 않음 (팀이 정한 뒤 켬)")
def test_checked_on_filled():
    for row in _all_rows():
        assert row["checked_on"]
