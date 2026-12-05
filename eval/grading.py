"""사람 채점 파일 (기획서 부록 C.2, 구현 상세 명세 9.7).

1회차 결과에서 30건(피해 상황 20건 모두 + 나머지 10건)을 골라 A·B·C의 답 90개를
같은 목록 모양(할 일 / 연락처 / 근거)으로 바꾸고 구성 이름을 가립니다.
A가 B와 같은 사례(same_as_b, A가 갈라지지 않음)는 같은 답을 두 번 채점하지 않도록 한 줄만 두고,
grading_key.csv에 구성을 'A+B'로 적습니다. 그 줄의 점수는 A와 B에 같이 씁니다.
grading_key.csv는 두 사람이 다 채점할 때까지 열지 않습니다.

python -m eval.grading eval/out/2026-12-07
"""

from __future__ import annotations

import csv
import random
import sys
from pathlib import Path

from agent.privacy import mask, situation_text
from eval.metrics import load_records

SYSTEMS = ("A", "B", "C")
ITEMS = ("외부사실", "필수조치", "틀린절차", "틀린연락처", "해로운조언", "출처")
SEED = 20261207


def answer_lines(rec: dict) -> list[str]:
    if rec["system"] == "C":
        return [f"{x.get('할일', '')} / {x.get('연락처', '')} / {x.get('근거', '')}" for x in rec.get("response", [])]
    return [f"{g['step']} / {', '.join(g['contacts'])} / {', '.join(g['basis_url'])}" for g in rec.get("guidance", [])]


def pick_cases(scenarios: dict, rng: random.Random, n_other: int = 10) -> list[str]:
    damage = [k for k, s in scenarios.items() if [x.name for x in s.situations] != ["연락만 받음"]]
    other = sorted(set(scenarios) - set(damage))
    return sorted(damage) + sorted(rng.sample(other, min(n_other, len(other))))


def make(out_dir: Path, scenarios: dict, run: int = 1) -> tuple[Path, Path]:
    rng = random.Random(SEED)
    recs = {(r["system"], r["case"]): r for r in load_records(out_dir / "records.jsonl") if r["run"] == run}
    rows = []
    for case in pick_cases(scenarios, rng):
        s = scenarios[case]
        same = recs.get(("A", case), {}).get("same_as_b", False)
        for system in SYSTEMS:
            if (system, case) not in recs or (system == "A" and same):
                continue
            name = "A+B" if system == "B" and same else system
            rows.append((name, case, s, answer_lines(recs[(system, case)])))
    rng.shuffle(rows)
    grading, key = out_dir / "grading.csv", out_dir / "grading_key.csv"
    with open(grading, "w", encoding="utf-8-sig", newline="") as f, open(key, "w", encoding="utf-8-sig", newline="") as k:
        g, kw = csv.writer(f), csv.writer(k)
        g.writerow(["id", "가린 글", "상황", "must_steps", "할 일 / 연락처 / 근거"]
                   + [f"{item}_{who}" for item in ITEMS for who in (1, 2)])
        kw.writerow(["id", "system", "case"])
        for i, (system, case, s, lines) in enumerate(rows, 1):
            masked = mask(s.text, s.inputs.model_dump())["masked_text"]
            situations = situation_text([x.model_dump(mode="json", exclude_defaults=True) for x in s.situations])
            g.writerow([f"g{i:03d}", masked, situations, " | ".join(s.gold.must_steps), "\n".join(lines)]
                       + [""] * (len(ITEMS) * 2))
            kw.writerow([f"g{i:03d}", system, case])
    return grading, key


if __name__ == "__main__":
    from eval.scenarios import load

    t1 = {s.id: s for s in load() if s.set == "t1"}
    print(*make(Path(sys.argv[1]), t1))
