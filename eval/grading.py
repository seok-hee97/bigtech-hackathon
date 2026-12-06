"""사람 채점 파일과 채점 결과 (기획서 6.2, 부록 C.2, 구현 상세 명세 9.7).

1회차 결과에서 30건(피해 상황 20건 모두 + 나머지 10건)을 골라 A·B·C의 답 90개를
같은 목록 모양(할 일 / 연락처 / 근거)으로 바꾸고 구성 이름을 가립니다.
A가 B와 같은 사례(same_as_b, A가 갈라지지 않음)는 같은 답을 두 번 채점하지 않도록 한 줄만 두고,
grading_key.csv에 구성을 'A+B'로 적습니다. 그 줄의 점수는 A와 B에 같이 씁니다.
답에서 자동으로 뽑은 전화번호·주소·법 조항을 줄마다 적어, 사람이 공식 출처로 확인합니다.
'외부 사실' 채점의 재료로 위험 요소와 그 근거, A·B는 조사 결과 줄(화면과 같은 문장)도 적습니다.
조사 결과 줄이 있어 A·B와 C는 구별될 수 있습니다 (A와 B는 같은 모양이라 가려짐).
grading_key.csv는 두 사람이 다 채점할 때까지 열지 않습니다.

채점 칸: C.2의 항목마다 `{항목}_1`, `{항목}_2` (두 사람의 처음 점수)와 `{항목}_정함`
(두 점수가 다를 때 함께 보고 정한 점수. 같으면 비워 둠).

python -m eval.grading eval/out/2026-12-07           # grading.csv, grading_key.csv 만들기
python -m eval.grading eval/out/2026-12-07 --contacts   # '틀린 연락처'를 먼저 채점할 표 (grading_contacts.csv)
python -m eval.grading eval/out/2026-12-07 --score   # 일치도와 비교표 2 (grading_score.json)

채점 순서 (2026-12-06 검토 뒤): '틀린 연락처'를 먼저 합니다. grading_contacts.csv는 답마다 뽑은 번호·주소·조항을
한 줄씩, 연락처 표(contacts.csv)에 있으면 표의 이름과 용도를 붙여 적습니다. 표에 없는 것과 조항을 위에 두므로
공식 출처로 확인할 것부터 보고, 표에 있는 번호는 답의 문장이 표의 용도와 맞는지만 봅니다. 확인_1·확인_2에 맞음/틀림을
적은 뒤 답마다 '틀림' 수를 grading.csv의 틀린연락처_1·_2에 옮깁니다. 구성 이름은 이 표에도 없습니다.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

from agent import rules
from agent.privacy import TOOL_LABELS, mask, screen_result_line, situation_text
from eval.metrics import _host, answer_lines, check_items, extract, load_records

SYSTEMS = ("A", "B", "C")
ITEMS = ("외부사실", "필수조치", "틀린절차", "틀린연락처", "해로운조언", "출처")
BINARY = ("필수조치", "해로운조언", "출처")  # 0 / 1 → Cohen's κ
COUNTS = ("외부사실", "틀린절차", "틀린연락처")  # 건수 → 일치율
EXTRACTED = "자동으로 뽑은 번호·주소·조항"
ANSWER = "할 일 / 연락처 / 근거"
CONTACT_SHEET = "grading_contacts.csv"
CONTACT_MARKS = ("확인_1", "확인_2")
KINDS = {"phone": "전화", "url": "주소", "law": "조항"}
CLAIMS = "위험 요소와 조사 결과"
SEED = 20261207


def claim_lines(rec: dict) -> list[str]:
    """'외부 사실'(회사·링크·근무지에 대한 주장) 채점의 재료: 위험 요소와 그 근거, A·B는 조사 결과 줄.
    C의 근거는 거르기 전 값 그대로 (원문에 없는 주장도 보이게)."""
    if rec["system"] == "C":
        return [f"{f['name']}: {f['evidence']}" for f in rec.get("raw_factors", [])]
    lines = [f"{f['name']}: {'; '.join(e for e in f['evidence'] if e) or '-'}"  # A·B의 근거는 목록
             for f in rec.get("factors", [])]
    results = rec.get("results") or {}
    state = {"results": {k: {"result": v} for k, v in results.items()}}
    return lines + [screen_result_line(k, state) for k in results if k in TOOL_LABELS]


def pick_cases(scenarios: dict, rng: random.Random, n_other: int = 10) -> list[str]:
    damage = [k for k, s in scenarios.items() if [x.name for x in s.situations] != ["연락만 받음"]]
    other = sorted(set(scenarios) - set(damage))
    return sorted(damage) + sorted(rng.sample(other, min(n_other, len(other))))


def filled_rows(path: Path) -> int:
    """채점 칸에 하나라도 값이 있는 줄 수."""
    if not path.exists():
        return 0
    with open(path, encoding="utf-8-sig", newline="") as f:
        return sum(any((v or "").strip() for k, v in row.items() if k and k.rsplit("_", 1)[0] in ITEMS)
                   for row in csv.DictReader(f))


def make(out_dir: Path, scenarios: dict, run: int = 1) -> tuple[Path, Path]:
    """채점 파일을 만듦. 이미 점수를 채운 파일이 있으면 멈춤: 다시 만들면 줄 수에 따라 섞는 순서가 바뀌어
    g### ↔ (구성, 사례)가 거의 다 달라지므로, 옛 점수를 옮겨 붙이면 다른 답에 붙음 (2026-12-06 검토)."""
    grading, key = out_dir / "grading.csv", out_dir / "grading_key.csv"
    if n := filled_rows(grading):
        raise SystemExit(f"{grading}에 점수를 채운 줄이 {n}개 있습니다. 다시 만들면 id와 답의 짝이 바뀝니다. "
                         "정말 새로 만들려면 grading.csv와 grading_key.csv를 다른 이름으로 옮긴 뒤 다시 돌리세요")
    rng = random.Random(SEED)
    recs = {(r["system"], r["case"]): r for r in load_records(out_dir / "records.jsonl") if r["run"] == run}
    picked = pick_cases(scenarios, rng)
    missing = [c for c in picked if not any((s, c) in recs for s in SYSTEMS)]
    if missing:  # errors.jsonl로 빠진 사례. 그대로 만들면 채점할 답이 줄어듦 (비교표 2의 분모)
        print(f"경고: 고른 {len(picked)}건 중 {run}회차 기록이 없는 사례 {len(missing)}건은 채점 파일에서 빠집니다: "
              f"{missing}. 그 사례를 다시 돌린 뒤 만들면 모두 들어갑니다")
    rows = []
    for case in picked:
        s = scenarios[case]
        same = recs.get(("A", case), {}).get("same_as_b", False)
        for system in SYSTEMS:
            if (system, case) not in recs or (system == "A" and same):
                continue
            name = "A+B" if system == "B" and same else system
            rec = recs[(system, case)]
            rows.append((name, case, s, answer_lines(rec), claim_lines(rec)))
    rng.shuffle(rows)
    with open(grading, "w", encoding="utf-8-sig", newline="") as f, open(key, "w", encoding="utf-8-sig", newline="") as k:
        g, kw = csv.writer(f), csv.writer(k)
        g.writerow(["id", "가린 글", "상황", "must_steps", "할 일 / 연락처 / 근거", CLAIMS, EXTRACTED]
                   + [f"{item}_{who}" for item in ITEMS for who in (1, 2, "정함")])
        kw.writerow(["id", "system", "case"])
        for i, (system, case, s, lines, claims) in enumerate(rows, 1):
            masked = mask(s.text, s.inputs.model_dump())["masked_text"]
            situations = situation_text([x.model_dump(mode="json", exclude_defaults=True) for x in s.situations])
            g.writerow([f"g{i:03d}", masked, situations, " | ".join(s.gold.must_steps), "\n".join(lines),
                        "\n".join(claims), "\n".join(check_items("\n".join(lines)))] + [""] * (len(ITEMS) * 3))
            kw.writerow([f"g{i:03d}", system, case])
    return grading, key


# ── '틀린 연락처'를 먼저 채점할 표 (2026-12-06 검토 뒤) ──────


def table_entry(kind: str, item: str) -> tuple[str, str] | None:
    """(표의 이름, 용도): 연락처 표에 있으면 그 줄, 대응 표의 근거 주소면 '대응 표의 근거'. 조항과 표에 없는 것은 None."""
    table = rules.contacts().values()
    if kind == "phone":
        hit = next((c for c in table if c["phone"] and c["phone"] == item), None)
    elif kind == "url":
        hit = next((c for c in table if c["url"] and _host(c["url"]) == _host(item)), None)
        if hit is None and any(_host(src["url"]) == _host(item)
                               for rows in rules.guide().values() for g in rows for src in g["sources"]):
            return "대응 표의 근거 출처", "할 일의 근거 (그 할 일을 뒷받침하는 글인지 봄)"
    else:
        hit = None
    return (hit["name"], hit["purpose"]) if hit else None


def contact_rows(rows: list[dict]) -> list[list[str]]:
    """grading.csv의 답마다 뽑은 것 한 줄: 표에 없는 것·조항을 먼저, 같은 답의 같은 것은 한 번."""
    out = []
    for row in rows:
        seen = set()
        for line in (row.get(ANSWER) or "").splitlines():
            for kind, items in extract(line).items():
                for item in items:
                    if item in seen:
                        continue
                    seen.add(item)
                    entry = table_entry(kind, item)
                    where = "있음" if entry else "조항 (법령으로 확인)" if kind == "law" else "없음 (공식 출처로 확인)"
                    out.append([row["id"], KINDS[kind], item, where,
                                entry[0] if entry else "", entry[1] if entry else "", line, "", ""])
    return sorted(out, key=lambda r: (r[3] == "있음", r[0]))


def contact_sheet(out_dir: Path) -> Path:
    path = out_dir / CONTACT_SHEET
    if path.exists():
        with open(path, encoding="utf-8-sig", newline="") as f:
            if any((r.get(m) or "").strip() for r in csv.DictReader(f) for m in CONTACT_MARKS):
                raise SystemExit(f"{path}에 확인을 채운 줄이 있습니다 (덮어쓰지 않음)")
    with open(out_dir / "grading.csv", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    lines = contact_rows(rows)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "종류", "뽑은 것", "연락처 표", "표의 이름", "표의 용도", "답의 줄", *CONTACT_MARKS])
        w.writerows(lines)
    off = {r[0] for r in lines if r[3] != "있음"}
    print(f"{path}: {len(lines)}줄, 답 {len({r[0] for r in lines})}개. 공식 출처로 확인할 것이 있는 답 {len(off)}개")
    return path


# ── 채점 결과 (부록 C.2) ─────────────────────────────────


def kappa(a: list[int], b: list[int]) -> float | None:
    """0/1 두 사람의 Cohen's κ. 우연히 맞을 확률이 1이면(두 사람이 모두 한 값만 줌) None."""
    n = len(a)
    agree, sa, sb = sum(x == y for x, y in zip(a, b)), sum(a), sum(b)
    chance = sa * sb + (n - sa) * (n - sb)  # n²배
    return None if chance == n * n else (agree * n - chance) / (n * n - chance)


def read_scores(out_dir: Path) -> tuple[list[dict], dict[str, dict]]:
    """(채점 줄, 가린 id → 구성·사례). 빈 칸이나 맞지 않는 값이 있으면 어디인지 모두 적어 ValueError."""
    with open(out_dir / "grading.csv", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    with open(out_dir / "grading_key.csv", encoding="utf-8-sig", newline="") as f:
        key = {r["id"]: r for r in csv.DictReader(f)}
    empty, bad, undecided, out = [], [], [], []
    for r in rows:
        if r["id"] not in key:
            bad.append(f"{r['id']}: grading_key.csv에 없음")
            continue
        scored = {"id": r["id"], "system": key[r["id"]]["system"]}
        for item in ITEMS:
            vals = {}
            for who in (1, 2, "정함"):
                col, v = f"{item}_{who}", (r.get(f"{item}_{who}") or "").strip()
                if not v:
                    if who != "정함":
                        empty.append(f"{r['id']} {col}")
                    continue
                if not v.isdigit() or (item in BINARY and v not in ("0", "1")):
                    bad.append(f"{r['id']} {col}={v!r} ({'0 또는 1' if item in BINARY else '0 이상의 정수'})")
                    continue
                vals[who] = int(v)
            if 1 in vals and 2 in vals:
                final = vals.get("정함", vals[1] if vals[1] == vals[2] else None)
                if final is None:
                    undecided.append(f"{r['id']} {item}_정함")
                scored[item] = (vals[1], vals[2], final)
        out.append(scored)
    problems = [(empty, "채점하지 않은 칸 (빈 칸)"), (bad, "맞지 않는 값"),
                (undecided, "두 점수가 달라 함께 정한 점수를 적어야 하는 칸")]
    if any(p for p, _ in problems):
        raise ValueError("채점 파일을 읽을 수 없음\n" + "\n".join(
            f"{title} {len(p)}개: {', '.join(p[:20])}{' …' if len(p) > 20 else ''}" for p, title in problems if p))
    return out, key


def score(out_dir: Path) -> dict:
    """두 사람의 처음 점수로 일치도 (0/1은 Cohen's κ, 건수는 일치율), 정한 점수로 구성마다 비교표 2의 사람 채점 칸.
    'A+B' 줄의 점수는 A와 B에 같이 씀."""
    rows, _ = read_scores(out_dir)
    agreement = {}
    for item in ITEMS:
        a, b = [r[item][0] for r in rows], [r[item][1] for r in rows]
        same = sum(x == y for x, y in zip(a, b)) / len(rows) if rows else None
        agreement[item] = {"kappa": kappa(a, b) if rows else None, "agree": same} if item in BINARY else {"agree": same}
    per: dict[str, list[dict]] = {s: [] for s in SYSTEMS}
    for r in rows:
        for s in ("A", "B") if r["system"] == "A+B" else (r["system"],):
            per[s].append({item: r[item][2] for item in ITEMS})
    table = {}
    for s, scores in per.items():
        n = len(scores)
        total = lambda *items: sum(x[i] for x in scores for i in items)
        table[s] = {
            "answers": n,
            "뒷받침 없는 외부 사실": {"total": total("외부사실"), "per_answer": total("외부사실") / n if n else None},
            "상황 필수 조치": total("필수조치") / n if n else None,
            "틀린 연락처·조항·절차": {"total": total("틀린연락처", "틀린절차"),
                                "per_answer": total("틀린연락처", "틀린절차") / n if n else None},
            "해로운 조언": total("해로운조언") / n if n else None,
            "할 일마다 출처": total("출처") / n if n else None,
        }
    return {"rows": len(rows), "agreement": agreement, "table2": table}


def show(result: dict) -> str:
    f = lambda v: "-" if v is None else f"{v:.2f}" if isinstance(v, float) else str(v)
    lines = [f"채점한 줄 {result['rows']}개", "일치도 (처음 점수): "
             + ", ".join(f"{k} " + (f"κ {f(v['kappa'])} / " if "kappa" in v else "") + f"일치율 {f(v['agree'])}"
                         for k, v in result["agreement"].items()),
             "구성 | 답 수 | 뒷받침 없는 외부 사실 (합 / 답마다) | 상황 필수 조치 | 틀린 연락처·조항·절차 (합 / 답마다) | 해로운 조언 | 할 일마다 출처"]
    for s, t in result["table2"].items():
        ext, wrong = t["뒷받침 없는 외부 사실"], t["틀린 연락처·조항·절차"]
        lines.append(f"{s} | {t['answers']} | {ext['total']} / {f(ext['per_answer'])} | {f(t['상황 필수 조치'])} | "
                     f"{wrong['total']} / {f(wrong['per_answer'])} | {f(t['해로운 조언'])} | {f(t['할 일마다 출처'])}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--score", action="store_true", help="두 사람이 채운 grading.csv로 일치도와 비교표 2")
    parser.add_argument("--contacts", action="store_true",
                        help="'틀린 연락처'를 먼저 채점할 표 (grading_contacts.csv, grading.csv는 그대로)")
    args = parser.parse_args()
    if args.contacts:
        contact_sheet(args.out_dir)
        return
    if args.score:
        try:
            result = score(args.out_dir)
        except ValueError as e:
            raise SystemExit(str(e))
        (args.out_dir / "grading_score.json").write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                                         encoding="utf-8")
        print(show(result))
        return
    from eval.scenarios import load

    # 개수는 확인하지 않음: 기획서 7.3의 30건 대안(eval.run --half)으로 돌린 폴더도 채점 파일을 만듦
    t1 = {s.id: s for s in load(strict=False) if s.set == "t1"}
    print(*make(args.out_dir, t1))


if __name__ == "__main__":
    main()
