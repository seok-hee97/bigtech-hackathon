"""참고 (나): A2의 자리에 KcELECTRA 대신 Claude Haiku 5.5의 '구직 사기 문자일 확률' (기획서 6.2 'A2', 2026-12-07).

A2 결과를 본 뒤 '같은 자리에 Claude를 넣으면 어떤가'를 재는 참고 비교입니다 (채택 판단에 쓰지 않음, 서비스에 넣지 않음).
Claude에는 KcELECTRA와 같은 가린 글만 보내고, 확률(0~100)만 받습니다. 기준값은 KcELECTRA와 같은 규칙입니다:
조정 쪽 정상(잡알리오 99건)과 팀이 쓴 정상 50건 각각에서 5% 이하만 의심하는 값 중 높은 값 (train.kcelectra.threshold_for).
기준값은 시험 글을 재기 전에 정합니다.

python -m eval.claude_score threshold                         # eval/out/claude-score/threshold.json
python -m eval.claude_score score eval/out/2026-12-07-hard eval/out/2026-12-06-t2 eval/out/2026-12-06
python -m eval.a2 eval/out/2026-12-07-hard eval/out/2026-12-06-t2 eval/out/2026-12-06 --claude-slot --claude-score

점수는 글마다 한 번 (지문이 같으면 다시 부르지 않음), 걸린 시간과 호출 수를 함께 적습니다. Claude가 답하지 못한 글은
None으로 두고 다시 돌리면 그 글만 다시 부릅니다 (기준값은 답하지 못한 글이 있으면 정하지 않음).
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel, Field

from agent.privacy import mask
from agent.prompts import INJECTION_RULE

ROOT = Path(__file__).resolve().parents[1]
SCORE_DIR = Path(__file__).resolve().parent / "out" / "claude-score"
WORKERS = 4
TIMEOUT = 30  # 시험과 같은 Claude 대기 (명세 3.4)

SYSTEM = f"""당신은 청년 구직자가 받은 글(문자, 메신저 대화, 공고)이 구직 사기 문자인지 판단하는 분류기입니다.
글이 구직 사기(돈·통장·개인정보를 노리는 가짜 구인, 불법 부업·수거책 모집, 채용 사칭 등)일 확률을 0~100의 정수로만 답합니다.
정상 채용 공고, 정상 업무 연락, 공식 기관 안내는 낮게 줍니다. 이름·번호·링크는 [이름1]·[전화1]·[링크1]처럼 가려져 있습니다.
{INJECTION_RULE}"""


class SpamScore(BaseModel):
    확률: int = Field(ge=0, le=100, description="구직 사기 문자일 확률 (0~100)")


def mark(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def prompt_mark() -> str:
    """질문 문장과 모델의 지문 (2026-12-07 검토: 전에는 글만 봐서 문장·모델을 바꿔도 다시 부르지 않았음)."""
    from agent.models import CLAUDE_MODEL

    return mark(f"{CLAUDE_MODEL}\n{SYSTEM}")


class ClaudeScore:
    """Claude Haiku 5.5에 가린 글 하나 → (확률 0~1 또는 None, 걸린 초, 호출 수)."""

    def __init__(self, claude=None, timeout: float = TIMEOUT):
        from agent.models import Claude

        self.claude = claude or Claude()
        self.timeout = timeout

    def __call__(self, masked_text: str) -> tuple[float | None, float, int]:
        from agent.models import ClaudeFailed

        t0 = time.perf_counter()
        try:
            reply = self.claude._structured("score", SpamScore, SYSTEM, f"<받은글>\n{masked_text}\n</받은글>",
                                            self.timeout)
        except ClaudeFailed as e:
            return None, time.perf_counter() - t0, e.calls
        return reply.value["확률"] / 100, time.perf_counter() - t0, reply.calls


def score_texts(items: list[tuple[str, str]], scorer, path: Path, workers: int = WORKERS) -> dict[str, dict]:
    """items: (id, 가린 글). path에 {id: {"prob", "mark", "s", "calls"}}를 한 건마다 저장 (멈춰도 이어 감)."""
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    pm = prompt_mark()
    # 'prompt'가 없는 기록은 이 칸을 더하기 전(12/7)에 지금 문장과 모델로 잰 것이라 같은 것으로 봄
    todo = [(i, t) for i, t in items if i not in saved or saved[i]["mark"] != mark(t) or saved[i]["prob"] is None
            or saved[i].get("prompt", pm) != pm]
    lock = threading.Lock()
    path.parent.mkdir(parents=True, exist_ok=True)

    def one(item):
        i, t = item
        prob, s, calls = scorer(t)
        with lock:
            saved[i] = {"prob": prob, "mark": mark(t), "prompt": pm, "s": round(s, 3), "calls": calls}
            path.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
        return i, prob

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, (i, prob) in enumerate(pool.map(one, todo), 1):
            print(f"{n}/{len(todo)} {i}: {prob}")
    return {i: saved[i] for i, _ in items}


def threshold_items(data: Path = ROOT / "data") -> dict[str, list[tuple[str, str]]]:
    """기준값을 정할 정상 글 (KcELECTRA와 같은 두 묶음)."""
    def read(p: Path) -> list[dict]:
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []

    tune = [(r["id"], mask(r["text"])["masked_text"]) for r in read(data / "processed" / "tune.jsonl")
            if int(r["label"]) == 0]
    normal50 = [(r["id"], mask(r["text"])["masked_text"]) for r in read(data / "eval" / "normal50.jsonl")]
    if not tune or not normal50:
        raise SystemExit("조정 쪽 정상(data/processed/tune.jsonl)과 정상 50건(data/eval/normal50.jsonl)이 있어야 합니다")
    return {"tune": tune, "normal50": normal50}


def set_threshold(scorer, out_dir: Path = SCORE_DIR, data: Path = ROOT / "data") -> dict:
    from train.kcelectra import FP_RATE, threshold_for

    groups = threshold_items(data)
    probs = {}
    for name, items in groups.items():
        got = score_texts(items, scorer, out_dir / f"threshold_{name}.json")
        failed = [i for i, v in got.items() if v["prob"] is None]
        if failed:
            raise SystemExit(f"{name}: Claude가 답하지 못한 글 {len(failed)}건. 다시 돌리면 그 글만 다시 부릅니다")
        probs[name] = [v["prob"] for v in got.values()]
    threshold = threshold_for(list(probs.values()), FP_RATE)
    out = {"threshold": threshold, "rate": FP_RATE, "counts": {k: len(v) for k, v in probs.items()},
           "over": {k: sum(p >= threshold for p in v) for k, v in probs.items()}, "prompt": prompt_mark()}
    (out_dir / "threshold.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def folder_items(out_dir: Path) -> list[tuple[str, str]]:
    """그 폴더의 사례를 KcELECTRA와 같은 가린 글로 (eval.run.probs와 같음: model_text가 있으면 그것)."""
    from eval.a2 import cases_for, load_gold
    from eval.metrics import read_meta

    set_ = read_meta(out_dir).get("set", "t1")
    gold = load_gold(out_dir, set_)
    return [(c["id"], mask(c.get("model_text", c["text"]), c["inputs"])["masked_text"])
            for c in cases_for(set_) if c["id"] in gold]


def score_folder(out_dir: Path, scorer, items: list[tuple[str, str]] | None = None) -> dict:
    if not (SCORE_DIR / "threshold.json").exists():
        raise SystemExit("기준값을 먼저 정합니다 (python -m eval.claude_score threshold)")
    got = score_texts(items if items is not None else folder_items(out_dir), scorer, out_dir / "a2" / "prob_claude.json")
    return got


def load(out_dir: Path, score_dir: Path = SCORE_DIR) -> dict:
    """eval.a2 --claude-score가 읽는 값."""
    th_path, path = score_dir / "threshold.json", out_dir / "a2" / "prob_claude.json"
    if not th_path.exists() or not path.exists():
        raise SystemExit(f"(나)의 기준값이나 점수가 없습니다 ({th_path}, {path}). python -m eval.claude_score를 먼저")
    saved = json.loads(path.read_text(encoding="utf-8"))
    th = json.loads(th_path.read_text(encoding="utf-8"))
    # 기준값과 점수가 지금 질문 문장·모델로 잰 것인지 (2026-12-07 검토: 문장이나 모델을 바꾸면 점수는 다시 재지만 옛 문장으로
    # 정한 기준값을 그대로 붙였음). 'prompt'가 없는 것은 이 칸을 더하기 전(12/7)에 지금 문장으로 잰 것이라 같은 것으로 봄
    pm = prompt_mark()
    if th.get("prompt", pm) != pm:
        raise SystemExit(f"(나)의 기준값({th_path})을 정한 질문 문장·모델이 지금과 다릅니다. "
                         "python -m eval.claude_score threshold를 다시 돌립니다")
    old = sorted(i for i, v in saved.items() if v.get("prompt", pm) != pm)
    if old:
        raise SystemExit(f"{path}: 다른 질문 문장·모델로 잰 점수 {len(old)}건. python -m eval.claude_score score를 다시 돌립니다")
    return {"prob": {i: v["prob"] for i, v in saved.items()},
            "threshold": th["threshold"],
            "seconds": [v["s"] for v in saved.values() if v["prob"] is not None],
            "calls": [v["calls"] for v in saved.values()]}


def main() -> None:
    import argparse

    from eval.run import check_fake

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=["threshold", "score"])
    parser.add_argument("out_dirs", type=Path, nargs="*")
    args = parser.parse_args()
    check_fake(False, {"claude"})
    scorer = ClaudeScore()
    if args.step == "threshold":
        print(json.dumps(set_threshold(scorer), ensure_ascii=False, indent=1))
        return
    for d in args.out_dirs:
        got = score_folder(d, scorer)
        failed = [i for i, v in got.items() if v["prob"] is None]
        print(f"{d}: {len(got)}건" + (f", 답하지 못한 글 {len(failed)}건 (다시 돌리면 그 글만)" if failed else ""))


if __name__ == "__main__":
    main()
