"""합성 글 만들기 (기획서 부록 B.3, 부록 D 7단계). **RunPod에서 Ollama + Gemma 4로만 돌립니다.**

Claude가 만든 글은 학습에 쓰지 않습니다 (6.1). 합성 글은 KcELECTRA 학습 쪽에만 들어갑니다.

읽는 것: data/cards.jsonl  팀이 쓴 수법 카드 30개
  {"id": "card01", "type": "선입금", "method": "…", "words": ["…"], "demands": ["…"], "source": "보도 URL"}
  source는 data/split/reports.csv에서 '카드' 쪽인 보도여야 합니다 (5장 전처리 7).
쓰는 것: data/synthetic/synth.jsonl  {"id", "label", "type", "card", "form", "text"} (text는 mask로 가린 글)
        data/synthetic/check.csv     사람이 볼 표 (--first)

python -m train.synth --model gemma4:31b --first 100   # 먼저 100건 → 사람이 봄 (5% 넘게 틀리면 문장을 고침)
python -m train.synth --model gemma4:31b               # 600건 (사기 300 / 정상 300)
모델 이름은 RunPod에서 `ollama list`로 확인합니다.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
from pathlib import Path

import requests

from agent.privacy import mask
from agent.state import ScamType
from train.split import read_csv

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT_DIR = DATA / "synthetic"
OLLAMA = "http://localhost:11434/api/chat"
SEED = 20261206
# 부업·팀미션은 Law&Order에 많으므로 뺀 5유형 (B.3의 3)
SCAM_TYPES = [t.value for t in ScamType if t not in (ScamType.SIDE, ScamType.UNKNOWN)]
PER_TYPE = 60
FORMS = ("문자", "메신저 대화", "이메일")
# 정상 300건의 절반은 헷갈리게 (B.3의 4)
CONFUSING = (
    "카카오톡으로 연락하는 진짜 단기 알바 (매장, 물류센터, 카페 등)",
    "일당이 높은 단기 행사·전시 스태프 모집",
    "합격 뒤 입사 서류로 신분증 사본과 급여 통장 사본을 내 달라는 정상 회사의 안내",
    "월드잡플러스에 올라온 정식 해외 취업 공고 안내",
)
PLAIN = (
    "동네 가게의 아르바이트 모집 문자",
    "회사 인사팀의 면접 일정 안내",
    "채용 플랫폼을 통한 서류 합격 안내",
    "학원·과외 강사 모집",
)

SYSTEM = (
    "당신은 구직 사기 탐지 모델의 학습 데이터를 만드는 도우미입니다. 요청한 모양의 한국어 글 한 편만 씁니다. "
    "설명, 제목, 따옴표, 머리말 없이 글만 씁니다. 사람 이름, 전화번호, 계좌, 링크는 그럴듯하게 지어냅니다. "
    "실제 회사 이름은 쓰지 않고 지어낸 회사 이름을 씁니다."
)


def scam_prompt(card: dict, form: str) -> str:
    return (
        f"아래 수법을 쓰는 구직 사기 {form}를 한 편 쓰세요. 피해자에게 처음 보내는 글입니다.\n"
        f"- 유형: {card['type']}\n- 수법: {card['method']}\n"
        f"- 쓰는 말 (그대로 다 쓰지 말고 비슷하게): {', '.join(card.get('words', []))}\n"
        f"- 요구하는 것: {', '.join(card.get('demands', []))}\n"
        "길이는 100~600자. 맞춤법을 조금 틀리거나 이모티콘·기호를 써도 됩니다."
    )


def normal_prompt(kind: str, form: str) -> str:
    return (
        f"정상적인 구인·채용 {form}를 한 편 쓰세요: {kind}.\n"
        "사기가 아닌 실제로 있을 법한 글입니다. 돈을 먼저 내라고 하거나, 통장·카드를 빌려 달라거나, "
        "현금을 받아 전달하라고 하지 않습니다. 길이는 100~600자."
    )


def plan(cards: list[dict], total: int | None = None) -> list[dict]:
    """만들 글 목록. 사기는 유형마다 60건을 카드에 고르게, 정상은 300건 (절반 헷갈리는 정상)."""
    rng = random.Random(SEED)
    jobs = []
    by_type = {t: [c for c in cards if c["type"] == t] for t in SCAM_TYPES}
    missing = [t for t, cs in by_type.items() if not cs]
    if missing:
        raise SystemExit(f"카드가 없는 유형: {missing}")
    for t, cs in by_type.items():
        for i in range(PER_TYPE):
            # 카드를 한 바퀴 돈 뒤 모양을 바꿈: 카드 수가 3의 배수여도 카드마다 세 모양이 다 나오게
            jobs.append({"label": 1, "type": t, "card": cs[i % len(cs)]["id"],
                         "form": FORMS[(i // len(cs)) % len(FORMS)]})
    n_scam = len(jobs)
    for i in range(n_scam):
        kinds = CONFUSING if i % 2 == 0 else PLAIN
        jobs.append({"label": 0, "type": "정상", "card": kinds[(i // 2) % len(kinds)], "form": FORMS[i % len(FORMS)]})
    rng.shuffle(jobs)
    jobs = jobs[:total] if total else jobs
    return [{**j, "id": f"synth:{i:04d}"} for i, j in enumerate(jobs)]


def clean_output(text: str) -> str:
    text = re.sub(r"^```\w*|```$", "", text.strip()).strip()
    return re.sub(r"\s+", " ", text)


def generate(job: dict, cards: dict, model: str, http=requests) -> str:
    prompt = scam_prompt(cards[job["card"]], job["form"]) if job["label"] == 1 else normal_prompt(job["card"], job["form"])
    r = http.post(OLLAMA, json={
        "model": model, "stream": False,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
        "options": {"temperature": 0.9, "seed": SEED + int(job["id"].split(":")[1])},
    }, timeout=300)
    r.raise_for_status()
    return clean_output(r.json()["message"]["content"])


def load_cards(path: Path = DATA / "cards.jsonl", reports: Path = DATA / "split" / "reports.csv") -> dict[str, dict]:
    cards = {c["id"]: c for c in map(json.loads, filter(str.strip, path.read_text(encoding="utf-8").splitlines()))}
    side = {r["url"]: r["side"] for r in read_csv(reports)}
    wrong = [c["id"] for c in cards.values() if side.get(c.get("source", "")) != "카드"]
    if wrong:
        raise SystemExit(f"출처 보도가 '카드' 쪽이 아닌 카드: {wrong} (data/split/reports.csv)")
    return cards


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, help="ollama list의 이름 (Gemma 4 31B, 메모리가 모자라면 26B)")
    parser.add_argument("--first", type=int, default=0, help="먼저 n건만 만들어 사람이 봄")
    args = parser.parse_args()

    cards = load_cards()
    jobs = plan(list(cards.values()), args.first or None)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / "synth.jsonl"
    done = {r["id"] for r in map(json.loads, filter(str.strip, path.read_text(encoding="utf-8").splitlines()))} \
        if path.exists() else set()
    with open(path, "a", encoding="utf-8") as f:
        for job in jobs:
            if job["id"] in done:
                continue
            text = mask(generate(job, cards, args.model))["masked_text"]
            f.write(json.dumps({**job, "text": text}, ensure_ascii=False) + "\n")
            f.flush()
            print(job["id"], job["type"], len(text))
    if args.first:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        with open(OUT_DIR / "check.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["id", "label", "type", "card", "form", "text", "틀림(o)", "이유"])
            for r in rows[: args.first]:
                w.writerow([r["id"], r["label"], r["type"], r["card"], r["form"], r["text"], "", ""])
        print(f"사람이 볼 표: {OUT_DIR / 'check.csv'}")


if __name__ == "__main__":
    main()
