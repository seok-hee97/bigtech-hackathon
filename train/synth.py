"""합성 글 만들기 (기획서 부록 B.3, 부록 D 7단계). **RunPod에서 Ollama + Gemma 4로만 돌립니다.**

Claude가 만든 글은 학습에 쓰지 않습니다 (6.1). 합성 글은 KcELECTRA 학습 쪽에만 들어갑니다.

읽는 것: data/cards.jsonl  팀이 쓴 수법 카드 30개
  {"id": "card01", "type": "선입금", "method": "…", "words": ["…"], "demands": ["…"], "source": "보도 URL"}
  source는 data/split/reports.csv에서 '카드' 쪽인 보도여야 합니다 (5장 전처리 7).
쓰는 것: data/synthetic/synth.jsonl  {"id", "label", "type", "card", "form", "text"} (text는 mask로 가린 글)
        data/synthetic/check.csv     사람이 볼 표 (--first)
        data/synthetic/extra.jsonl, check_extra.csv   추가 학습용 헷갈리는 정상 글과 사람이 모두 볼 표 (--extra)

python -m train.synth --model gemma4:31b --first 100   # 먼저 100건 → 사람이 check.csv의 '틀림(o)' 칸에 모두 표시
                                                        # (틀리면 o, 맞으면 x. 빈칸이 있으면 600건으로 가지 않음)
python -m train.synth --model gemma4:31b               # 600건 (사기 300 / 정상 300). 사람이 100건을 본 check.csv가
                                                        # 있어야 하고, 5% 넘게 틀렸으면 멈춤
python -m train.synth --model gemma4:31b --restart --first 100   # 카드·문장을 고친 뒤: 만든 글을 지우고 다시
python -m train.synth --model gemma4:31b --extra      # 추가 학습 (2026-12-06 검토 뒤 준비): 헷갈리는 정상 100건을 따로
                                                        # → 사람이 check_extra.csv를 모두 표시 (600건의 계획은 그대로)
'틀림'으로 표시한 글은 학습에서 뺍니다 (train/kcelectra.py). 카드가 바뀌면 만든 글의 계획과 달라지므로 --restart로 다시 만듭니다.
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

# 추가 학습 (2026-12-06 검토 뒤 준비): 지금 모델이 기준값 이상으로 본 정상 글(팀이 쓴 정상 50건 중 5건, T1 정상 2건)과
# 같은 종류. 모두 건당·편당 지급이나 재택·원하는 시간이라 Law&Order의 재택 부업 사기와 겉모양이 비슷함.
# 처음 600건의 계획(plan)은 바꾸지 않고 따로 만들고(extra.jsonl), 사람이 모두 봄(check_extra.csv).
# 종류를 T1·정상 50건을 보고 정했으므로 효과는 따로 쓴 새 시험 글(data/eval/hard_eval.jsonl)로 잼 (train/compare.py)
HARD_NORMAL = (
    "배달대행·퀵 플랫폼의 배달 파트너(라이더) 모집: 건당 수수료, 본인 오토바이와 유상운송 보험, 공식 앱에서 가입",
    "프리랜서 외주 의뢰 (영상 편집, 번역, 디자인 등): 편당·건당 단가, 계약서와 3.3% 원천징수, 선금은 맡기는 쪽이 줌",
    "재택 데이터 작업 플랫폼(데이터 라벨링, 음성 받아쓰기 검수 등)의 새 작업 안내: 건당 단가, 무료 교육과 테스트 뒤 시작, 월 정산",
    "공공·민간 채용 플랫폼의 입사 제안·면접 제안 알림: 플랫폼 안의 메뉴에서 확인하고 수락",
    "리서치 회사의 설문조사 면접원·조사원 모집: 부당·건당 지급, 사무실 교육 뒤 시작",
)
EXTRA_PER_KIND = 20
EXTRA_HINT = "건당·편당 지급, 재택, 원하는 시간 같은 말이 있어 사기 글과 겉모양이 비슷하지만 정상인 글입니다. "

FIRST = 100  # 600건 전에 사람이 보는 건수 (부록 B.3)
MAX_WRONG = 0.05  # 사람이 본 글 중 틀린 비율이 이보다 크면 방법을 고침 (B.3의 5)
# 말투는 사기·정상에 같게: 한쪽에만 맞춤법 틀림·이모티콘을 허용하면 모델이 그것만 보고 나눌 수 있음 (5장 전처리 1·5)
STYLE = ("공고문처럼 딱딱하게 쓰지 말고 사람이 직접 보내는 말투로 씁니다. "
         "맞춤법을 조금 틀리거나 이모티콘·기호를 써도 됩니다. 길이는 100~600자.")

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
        f"- 요구하는 것: {', '.join(card.get('demands', []))}\n{STYLE}"
    )


def normal_prompt(kind: str, form: str) -> str:
    return (
        f"정상적인 구인·채용 {form}를 한 편 쓰세요: {kind}.\n"
        f"사기가 아닌 실제로 있을 법한 글입니다. {EXTRA_HINT if kind in HARD_NORMAL else ''}"
        "돈을 먼저 내라고 하거나, 통장·카드를 빌려 달라거나, "
        f"현금을 받아 전달하라고 하지 않습니다. {STYLE}"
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


def plan_extra(per_kind: int = EXTRA_PER_KIND) -> list[dict]:
    """추가 학습용 헷갈리는 정상 글 목록 (종류마다 per_kind건, 세 모양을 고르게). id는 'extra:'로 600건과 겹치지 않음."""
    jobs = [{"label": 0, "type": "정상", "card": kind, "form": FORMS[i % len(FORMS)]}
            for kind in HARD_NORMAL for i in range(per_kind)]
    random.Random(SEED + 1).shuffle(jobs)
    return [{**j, "id": f"extra:{i:04d}"} for i, j in enumerate(jobs)]


def clean_output(text: str) -> str:
    text = re.sub(r"^```\w*|```$", "", text.strip()).strip()
    return re.sub(r"\s+", " ", text)


MIN_CHARS = 50  # 이보다 짧으면 다시 만듦 (첫 100건에서 빈 글이 1건 나옴, 2026-12-06)
TRIES = 3


def generate(job: dict, cards: dict, model: str, http=requests) -> str:
    """글 한 편. 빈 글·너무 짧은 글이면 시드를 바꿔 다시 만들고, 세 번 다 짧으면 ""를 돌려줌 (main이 건너뜀).
    첫 시도의 시드는 그대로라 이미 만든 글과 같은 조건입니다."""
    prompt = scam_prompt(cards[job["card"]], job["form"]) if job["label"] == 1 else normal_prompt(job["card"], job["form"])
    text = ""
    for k in range(TRIES):
        r = http.post(OLLAMA, json={
            "model": model, "stream": False,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
            "options": {"temperature": 0.9, "seed": SEED + int(job["id"].split(":")[1]) + 10000 * k},
        }, timeout=300)
        r.raise_for_status()
        text = clean_output(r.json()["message"]["content"])
        if len(text) >= MIN_CHARS:
            return text
    return ""


def load_cards(path: Path = DATA / "cards.jsonl", reports: Path = DATA / "split" / "reports.csv") -> dict[str, dict]:
    cards = {c["id"]: c for c in map(json.loads, filter(str.strip, path.read_text(encoding="utf-8").splitlines()))}
    side = {r["url"]: r["side"] for r in read_csv(reports)}
    wrong = [c["id"] for c in cards.values() if side.get(c.get("source", "")) != "카드"]
    if wrong:
        raise SystemExit(f"출처 보도가 '카드' 쪽이 아닌 카드: {wrong} (data/split/reports.csv)")
    return cards


WRONG_MARKS, OK_MARKS = {"o", "ㅇ"}, {"x"}


def check_marks(path: Path = OUT_DIR / "check.csv") -> tuple[set[str], int, list[str]]:
    """사람이 본 표의 '틀림(o)' 칸: 틀리면 o, 맞으면 x. (o로 표시한 id, o나 x로 표시한 건수, 표시가 없거나 다른 id).
    빈칸을 '맞음'으로 세지 않음 (보지 않고 넘기지 않게)."""
    if not path.exists():
        return set(), 0, []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    mark = {r["id"]: (r.get("틀림(o)") or "").strip().lower() for r in rows}
    wrong = {i for i, m in mark.items() if m in WRONG_MARKS}
    unmarked = [i for i, m in mark.items() if m not in WRONG_MARKS | OK_MARKS]
    return wrong, len(mark) - len(unmarked), unmarked


def checked_ids(path: Path) -> set[str]:
    """사람이 볼 표에 든 id (표시와 상관없이)."""
    if not path.exists():
        return set()
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {r["id"] for r in csv.DictReader(f)}


def write_check(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "label", "type", "card", "form", "text", "틀림(o)", "이유"])
        for r in rows:
            w.writerow([r["id"], r["label"], r["type"], r["card"], r["form"], r["text"], "", ""])


def generate_into(path: Path, jobs: list[dict], cards: dict, model: str) -> None:
    """아직 만들지 않은 글만 만들어 path에 덧붙임 (가린 글). 세 번 다 빈 글이면 적지 않고 넘어감."""
    made = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] \
        if path.exists() else []
    done = {r["id"] for r in made}
    with open(path, "a", encoding="utf-8") as f:
        for job in jobs:
            if job["id"] in done:
                continue
            text = generate(job, cards, model)
            if not text:  # 세 번 다 빈 글: 적지 않고 넘어감 (다시 돌리면 이 id부터 다시 만듦)
                print(job["id"], "빈 글이라 건너뜀")
                continue
            text = mask(text)["masked_text"]
            f.write(json.dumps({**job, "text": text}, ensure_ascii=False) + "\n")
            f.flush()
            print(job["id"], job["type"], len(text))


def make_extra(model: str, restart: bool = False) -> None:
    """--extra: 헷갈리는 정상 글을 extra.jsonl에 만들고, 사람이 모두 볼 check_extra.csv를 씀 (표시한 표는 덮어쓰지 않음)."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path, check_path = OUT_DIR / "extra.jsonl", OUT_DIR / "check_extra.csv"
    if restart:
        path.unlink(missing_ok=True)
        check_path.unlink(missing_ok=True)
    if check_path.exists():
        raise SystemExit("check_extra.csv가 이미 있습니다 (표시한 것을 지키려고 덮어쓰지 않음). "
                         "종류나 문장을 고쳐 처음부터 다시 만들려면 --extra --restart")
    jobs = plan_extra()
    made = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] \
        if path.exists() else []
    if changed := plan_changed(made, jobs):
        raise SystemExit(f"이미 만든 추가 글 {len(changed)}건의 계획이 지금과 다름 (종류가 바뀜): --extra --restart로 다시 만드세요")
    generate_into(path, jobs, {}, model)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    write_check(check_path, rows)
    skipped = len(jobs) - len(rows)
    print(f"사람이 모두 볼 표: {check_path} ({len(rows)}건{f', 빈 글이라 못 만든 것 {skipped}건' if skipped else ''})")


def plan_changed(made: list[dict], jobs: list[dict]) -> list[str]:
    """이미 만든 글 중 지금 계획과 유형·카드·모양이 다른 id (카드가 바뀌면 계획이 다시 섞임)."""
    planned = {j["id"]: j for j in jobs}
    keys = ("label", "type", "card", "form")
    return [r["id"] for r in made if r["id"] in planned and any(r.get(k) != planned[r["id"]][k] for k in keys)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, help="ollama list의 이름 (Gemma 4 31B, 메모리가 모자라면 26B)")
    parser.add_argument("--first", type=int, default=0, help="먼저 n건만 만들어 사람이 봄")
    parser.add_argument("--restart", action="store_true", help="방법을 고친 뒤: 만든 글과 check.csv를 지우고 처음부터")
    parser.add_argument("--extra", action="store_true",
                        help="추가 학습: 헷갈리는 정상 글 (HARD_NORMAL × EXTRA_PER_KIND)을 extra.jsonl에, 사람이 모두 볼 check_extra.csv")
    args = parser.parse_args()
    if args.extra:
        if args.first:
            raise SystemExit("--extra는 --first 없이 씁니다 (추가 글은 사람이 모두 봄)")
        make_extra(args.model, args.restart)
        return

    cards = load_cards()
    jobs = plan(list(cards.values()), args.first or None)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / "synth.jsonl"
    check_path = OUT_DIR / "check.csv"
    if args.restart:
        path.unlink(missing_ok=True)
        check_path.unlink(missing_ok=True)
    if args.first and check_path.exists():
        raise SystemExit("check.csv가 이미 있습니다 (표시한 것을 지키려고 덮어쓰지 않음). 처음부터 다시 보려면 --restart --first 100")
    wrong, seen, unmarked = check_marks(check_path)
    if not args.first:
        if unmarked:
            raise SystemExit(f"check.csv에 표시하지 않은 줄 {len(unmarked)}건 (틀리면 o, 맞으면 x): {unmarked[:5]}")
        if seen < FIRST:  # 사람이 먼저 보지 않고 600건을 만들지 않음 (부록 B.3의 5)
            raise SystemExit(f"사람이 본 check.csv가 {seen}건입니다. 600건 전에 --first {FIRST}로 만든 글을 사람이 봐야 합니다")
        if len(wrong) > MAX_WRONG * seen:
            raise SystemExit(f"사람이 본 {seen}건 중 {len(wrong)}건이 틀림 (5% 넘음): 카드나 문장을 고치고 --restart로 다시 만드세요")
    made = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] \
        if path.exists() else []
    if changed := plan_changed(made, plan(list(cards.values()))):
        raise SystemExit(f"이미 만든 글 {len(changed)}건의 계획이 지금과 다름 (카드가 바뀜): --restart로 다시 만드세요")
    generate_into(path, jobs, cards, args.model)
    if args.first:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        write_check(check_path, rows[: args.first])
        print(f"사람이 볼 표: {OUT_DIR / 'check.csv'}")


if __name__ == "__main__":
    main()
