"""rules/ 표 9개와 나라 표 읽기 (구현 상세 명세 2장).

점수, 위험 요소의 공식 근거, 질문, 대응, 연락처는 코드가 아니라 이 표에 둡니다.
읽을 때 가운뎃점을 U+00B7로 맞춥니다 (인용문 quote는 원문 그대로).
"""

from __future__ import annotations

import csv
import re
import tomllib
from functools import cache
from pathlib import Path

from agent.state import normalize_dot

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"

# 가운뎃점을 맞추는 열 (이름표 값이 들어가는 열)
NAME_COLUMNS = {"name", "grade", "grade_alt", "type", "button", "factor", "cell", "sent"}


def _read_csv(name: str) -> list[dict]:
    with open(RULES_DIR / name, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        for key in NAME_COLUMNS & row.keys():
            row[key] = normalize_dot(row[key].strip())
    return rows


def split(value: str) -> list[str]:
    return [v.strip() for v in value.split("|") if v.strip()]


def _sources(row: dict) -> list[dict]:
    return [{"name": n, "url": u} for n, u in zip(split(row["basis"]), split(row["basis_url"]))]


@cache
def factors() -> dict[str, dict]:
    """이름 → {grade, grade_alt, detector, meaning, sources: [{name, url}], quote, checked_on}."""
    out = {}
    for row in _read_csv("factors.csv"):
        out[row["name"]] = {**row, "sources": _sources(row)}
    return out


@cache
def questions() -> dict[str, dict]:
    """qid → {qid, type, question, multi, buttons: [{button, factor, exclusive}]}."""
    out: dict[str, dict] = {}
    for row in sorted(_read_csv("questions.csv"), key=lambda r: (r["qid"], int(r["order"]))):
        q = out.setdefault(
            row["qid"],
            {"qid": row["qid"], "type": row["type"], "question": row["question"],
             "multi": row["multi"] == "1", "buttons": []},
        )
        q["buttons"].append(
            {"button": row["button"], "factor": row["factor"], "exclusive": row["exclusive"] == "1"}
        )
    return out


def question_for(type_: str) -> dict:
    """유형에 맞는 질문 (명세 6.6). 없으면 '모름'의 질문."""
    by_type = {q["type"]: q for q in questions().values()}
    return by_type.get(type_, by_type["모름"])


@cache
def guide() -> dict[str, list[dict]]:
    """칸 이름 → 할 일 줄 목록 (order 순). 줄마다 contacts는 id 목록, sources는 근거 목록."""
    out: dict[str, list[dict]] = {}
    for row in sorted(_read_csv("guide.csv"), key=lambda r: (r["cell"], int(r["order"]))):
        out.setdefault(row["cell"], []).append(
            {**row, "order": int(row["order"]), "contacts": split(row["contacts"]),
             "sources": _sources(row)}
        )
    return out


@cache
def countries() -> list[dict]:
    """countries.csv: ISO 2자리, 외교부 표준 이름, 0404 이름과 국가 번호, 영어 이름, 다른 이름 (명세 2.7)."""
    return _read_csv("countries.csv")


def _country_names(row: dict, english: bool = True) -> set[str]:
    """ISO를 뺀 이름들. 영어 이름의 'United Arab Emirates : UAE'는 둘로 나눔."""
    eng = [e.strip() for e in row["english"].split(" : ")] if english else []
    names = [row["name"], row["name_0404"], *eng, *split(row["aliases"])]
    return {re.sub(r"\s", "", n).casefold() for n in names if n}


def country(name: str) -> dict | None:
    """나라 이름(한국어·영어·ISO 2자리·다른 이름) → countries.csv의 줄. 띄어쓰기와 대소문자는 따지지 않음.

    전체가 맞지 않으면 낱말마다 찾되 ('캄보디아 프놈펜' → 캄보디아), 한국어 이름과 다른 이름만 보고 영어·ISO는 보지
    않음 ('Atlanta, Georgia'가 조지아, 'IT 회사'가 이탈리아가 되지 않게). 낱말에서 나라가 둘 이상 맞으면
    ('중국 홍콩') 고르지 않음: 틀린 나라의 경보로 조용히 조회하는 것보다 '조회 실패'로 보이는 것이 나음."""
    key = re.sub(r"\s", "", name or "").casefold()
    if not key:
        return None
    for row in countries():
        if key == row["iso2"].casefold() or key in _country_names(row):
            return row
    found = {}
    for word in re.split(r"[\s,·/()]+", name):
        word = word.casefold()
        for row in countries():
            if word and word in _country_names(row, english=False):
                found[row["iso2"]] = row
    if len(found) > 1:  # '한국 회사, 베트남 근무'는 베트남 (한국·국내는 다른 나라와 함께면 근무지가 아님, 2026-12-07)
        found.pop("KR", None)
    return next(iter(found.values())) if len(found) == 1 else None


def contacts() -> dict[str, dict]:
    return {row["id"]: row for row in _read_csv("contacts.csv")}


@cache
def score_config() -> dict:
    with open(RULES_DIR / "score.toml", "rb") as f:
        return tomllib.load(f)


@cache
def domains(name: str) -> frozenset[str]:
    """shorteners 또는 platforms의 등록 도메인 목록."""
    out = set()
    for line in (RULES_DIR / f"{name}.txt").read_text(encoding="utf-8").splitlines():
        value = line.split("#", 1)[0].strip().lower()
        if value:
            out.add(value)
    return frozenset(out)


@cache
def ask_back() -> str:
    """되물을 문장 (rules/ask_back.txt). '#' 줄은 설명이라 뺌."""
    lines = (RULES_DIR / "ask_back.txt").read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if line.strip() and not line.startswith("#"))


@cache
def link_labels() -> list[dict]:
    """화면에서 링크에 붙이는 이름 (rules/link_labels.csv). 점수에는 쓰지 않음.
    host는 그 호스트와 하위 호스트에 맞고, path가 있으면 주소의 경로가 그것으로 시작할 때만 맞음."""
    return [{**row, "host": row["host"].strip().lower(), "path": row["path"].strip()}
            for row in _read_csv("link_labels.csv")]
