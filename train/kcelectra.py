"""KcELECTRA 학습 (TF-IDF + 로지스틱 회귀는 참고 값으로만 함께 학습 (기획서 6.1, 부록 D 7단계). **RunPod에서만 돌립니다.**

읽는 것 (모두 가린 글. RunPod에는 가린 글만 올림, 부록 D.1):
  data/processed/{train,tune,test}.jsonl   train/split.py가 만든 공개 데이터
  data/synthetic/synth.jsonl               train/synth.py가 만든 합성 글 (있으면 학습 쪽에만)
  data/synthetic/extra.jsonl               추가 학습용 헷갈리는 정상 글 (--extra, 있으면 학습 쪽에만. check_extra.csv를 사람이 모두 표시)
  data/processed/laworder_extra.jsonl      Law&Order 다른 분류의 구인·계좌 매입 글 (--laworder-extra, 학습 쪽에만 사기로.
                                           check_laworder.csv를 모두 표시, train/laworder_extra.py)
  data/upload/normal50.jsonl               팀이 쓴 정상 50건을 가린 것 (기준값에만, 학습에 넣지 않음)
  data/upload/refs.json                    시나리오·조정 글과 새 시험 글(hard_eval)을 가린 것, T1 정상 글의 기관 이름 (--final에서 빼는 데만)
  data/upload/은 노트북에서 `--prepare`로 만듭니다 (data/eval/의 원래 글을 서비스와 같은 mask로 가림).

쓰는 것 (노트북의 models/로 옮김):
  models/kcelectra/       모델과 토크나이저
  models/tfidf.joblib     참고 값만 (기획서 6.1: 비교 기준으로 쓰지 않음)
  models/threshold.json   {"kcelectra": 기준값, "tfidf": 기준값}
  models/report.json      설정, 건수(쪽마다 '출처:라벨'), 시험 쪽·T2의 재현율과 오경보율, 정상 글의 확률 분포

python -m train.kcelectra --prepare  # 노트북: 팀이 쓴 글을 가려 data/upload/에 (RunPod에 올림)
python -m train.kcelectra            # 1차 (시나리오 전)
python -m train.kcelectra --final    # 최종: 시나리오·조정 글과 85% 이상 비슷한 학습 글, T1에 쓴 잡알리오 기관의 공고를 뺌
python -m train.kcelectra --final --laworder-extra --out models/candidate-2026-12-07-laworder   # 추가 학습 2 (6.1)
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import random
import re
import time
from pathlib import Path

from collections import Counter

from rapidfuzz import fuzz, process

from agent.privacy import group_key, mask
from train.split import SIMILAR
from train.synth import MAX_WRONG, check_marks, checked_ids

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
MODELS = ROOT / "models"
BASE_MODEL = "beomi/KcELECTRA-base-v2022"  # MIT
CONFIG = {"epochs": 3, "batch": 16, "lr": 3e-5, "max_length": 512, "warmup": 0.1, "seed": 20261206}
FP_RATE = 0.05  # 정상에서 이 비율 이하만 의심 (6.1)


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ── 학습 데이터 모으기 ───────────────────────────────────


def scenario_refs(path: Path = DATA / "eval" / "scenarios.jsonl") -> tuple[list[str], set[str]]:
    """시나리오·조정 글의 가린 글, T1 정상 글에 쓴 기관 이름 (잡알리오 공고를 뺄 때)."""
    texts, insts = [], set()
    for s in read_jsonl(path):
        texts.append(mask(s["text"], s.get("inputs"))["masked_text"])
        company = (s.get("inputs") or {}).get("company", "").strip()
        if s.get("set") == "t1" and company and not s.get("gold", {}).get("scam", True):
            insts.add(company)
    return texts, insts


def remove_similar(rows: list[dict], refs: list[str]) -> tuple[list[dict], int]:
    """refs와 group_key가 85% 이상 비슷한 글을 뺌 (5장 전처리 6, 부록 B.3의 6)."""
    if not rows or not refs:
        return rows, 0
    ref_keys = sorted({group_key(t) for t in refs})
    keys = [group_key(r["text"]) for r in rows]
    hits = process.cdist(keys, ref_keys, scorer=fuzz.ratio, score_cutoff=SIMILAR, workers=-1)
    near = {i for i in range(len(rows)) if hits[i].any()}
    return [r for i, r in enumerate(rows) if i not in near], len(near)


def same_inst(a: str, b: str) -> bool:
    norm = lambda s: re.sub(r"\s|\(주\)|㈜|주식회사", "", s)
    return bool(a) and norm(a) == norm(b)


def prepare(data: Path = DATA) -> dict:
    """노트북에서: 팀이 쓴 정상 50건과 시나리오·조정 글을 서비스의 mask로 가려 data/upload/에 적음.

    기준값은 서비스처럼 가린 글로 정해야 하고(전화번호·메신저 ID가 그대로면 모양이 다름, 5장 전처리 4),
    RunPod에는 가린 글만 올립니다 (부록 D.1). 원래 글(data/eval/)은 노트북에만 둡니다.
    """
    normal = [{"id": r["id"], "text": mask(r["text"])["masked_text"]} for r in read_jsonl(data / "eval" / "normal50.jsonl")]
    t1 = [{"id": s["id"], "text": mask(s["text"], s.get("inputs"))["masked_text"]}
          for s in read_jsonl(data / "eval" / "scenarios.jsonl") if s.get("set") == "t1"]
    kept, near = remove_similar(normal, [r["text"] for r in t1])
    if near:  # 기준값을 정하는 글이 시험 글과 겹치면 기준값이 시험에 맞춰짐 (6.1). 올릴 파일을 쓰기 전에 멈춤
        same = sorted({r["id"] for r in normal} - {r["id"] for r in kept})
        raise SystemExit(f"팀이 쓴 정상 50건 중 {near}건이 T1 시나리오 글과 85% 이상 비슷합니다: {same[:10]}. 고쳐 쓴 뒤 다시")
    # 추가 학습의 새 시험 글 (train/compare.py): 종류를 정할 때 본 T1·정상 50건과 겹치면 새 글이 아님
    hard = [{"id": r["id"], "text": mask(r["text"])["masked_text"]} for r in read_jsonl(data / "eval" / "hard_eval.jsonl")]
    kept, near = remove_similar(hard, [r["text"] for r in t1 + normal])
    if near:
        same = sorted({r["id"] for r in hard} - {r["id"] for r in kept})
        raise SystemExit(f"새 시험 글(hard_eval) 중 {near}건이 T1 시나리오나 정상 50건과 85% 이상 비슷합니다: {same[:10]}. 고쳐 쓴 뒤 다시")
    out = data / "upload"
    out.mkdir(parents=True, exist_ok=True)
    (out / "normal50.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in normal),
                                        encoding="utf-8")
    texts, insts = scenario_refs(data / "eval" / "scenarios.jsonl")
    texts += [r["text"] for r in hard]  # --final이 새 시험 글과 85% 이상 비슷한 학습 글(추가 합성 글 포함)을 뺌
    (out / "refs.json").write_text(json.dumps({"texts": texts, "t1_insts": sorted(insts)}, ensure_ascii=False),
                                   encoding="utf-8")
    return {"normal50": len(normal), "refs": len(texts), "t1_insts": len(insts), "hard_eval": len(hard)}


def laworder_extra(data: Path = DATA) -> tuple[list[dict], int]:
    """Law&Order 다른 분류에서 뽑은 구인·계좌 매입 글 중 '틀림(o)'이 아닌 것 (학습 쪽에만, 사기). 모두 표시해야 함."""
    rows = read_jsonl(data / "processed" / "laworder_extra.jsonl")
    if not rows:
        raise SystemExit("--laworder-extra인데 data/processed/laworder_extra.jsonl이 없습니다 (python -m train.laworder_extra)")
    check = data / "processed" / "check_laworder.csv"
    wrong, _, unmarked = check_marks(check)
    if unmarked:
        raise SystemExit(f"{check.relative_to(data.parent)}에 표시하지 않은 줄 {len(unmarked)}건 (틀리면 o, 맞으면 x)")
    if unseen := sorted({r["id"] for r in rows} - checked_ids(check)):
        raise SystemExit(f"표시하지 않은 Law&Order 추가 글 {len(unseen)}건: {unseen[:5]} (check_laworder.csv에 없음)")
    kept = [{**r, "label": 1, "source": "laworder_extra"} for r in rows if r["id"] not in wrong]
    return kept, len(wrong)  # 틀림(o) 글은 write가 jsonl에서 뺌 (표의 표시로 셈)


def gather(final: bool, data: Path = DATA, extra_laworder: bool = False) -> tuple[dict, dict]:
    """쪽마다 글 목록과 뺀 건수. extra_laworder면 Law&Order 다른 분류의 글도 학습 쪽에 (추가 학습 2)."""
    sets = {side: read_jsonl(data / "processed" / f"{side}.jsonl") for side in ("train", "tune", "test")}
    synth = read_jsonl(data / "synthetic" / "synth.jsonl")
    if synth and not (data / "synthetic" / "check.csv").exists():  # 없으면 '틀림' 표시가 조용히 사라짐
        raise SystemExit("합성 글은 있는데 사람이 확인한 data/synthetic/check.csv가 없습니다 (README '학습'의 올릴 파일)")
    wrong, _, unmarked = check_marks(data / "synthetic" / "check.csv")  # 사람이 '틀림'으로 표시한 합성 글은 뺌 (B.3의 5)
    if synth and unmarked:
        raise SystemExit(f"data/synthetic/check.csv에 표시하지 않은 줄 {len(unmarked)}건 (틀리면 o, 맞으면 x)")
    kept = [r for r in synth if r["id"] not in wrong]
    sets["train"] = sets["train"] + [{**r, "source": "synthetic"} for r in kept]
    sets["normal50"] = [{**r, "label": 0, "source": "team"} for r in read_jsonl(data / "upload" / "normal50.jsonl")]
    removed = {"synthetic": len(kept), "synthetic_wrong": len(synth) - len(kept)}
    extra = read_jsonl(data / "synthetic" / "extra.jsonl")
    if extra:  # 추가 학습의 헷갈리는 정상 글: 사람이 모두 봐야 함 (train/synth.py --extra)
        check = data / "synthetic" / "check_extra.csv"
        if not check.exists():
            raise SystemExit("추가 합성 글(extra.jsonl)은 있는데 사람이 모두 본 data/synthetic/check_extra.csv가 없습니다")
        x_wrong, _, x_unmarked = check_marks(check)
        if x_unmarked:
            raise SystemExit(f"data/synthetic/check_extra.csv에 표시하지 않은 줄 {len(x_unmarked)}건 (틀리면 o, 맞으면 x)")
        if unseen := sorted({r["id"] for r in extra} - checked_ids(check)):
            raise SystemExit(f"사람이 보지 않은 추가 합성 글 {len(unseen)}건: {unseen[:5]} (check_extra.csv에 없음)")
        if len(x_wrong) > MAX_WRONG * len(extra):  # B.3의 5와 같은 규칙: 방법을 고쳐 다시 만듦
            raise SystemExit(f"추가 합성 글 {len(extra)}건 중 {len(x_wrong)}건이 틀림 (5% 넘음): "
                             "train/synth.py의 HARD_NORMAL을 고치고 --extra --restart로 다시 만드세요")
        x_kept = [r for r in extra if r["id"] not in x_wrong]
        sets["train"] = sets["train"] + [{**r, "source": "extra"} for r in x_kept]
        removed.update({"extra": len(x_kept), "extra_wrong": len(extra) - len(x_kept)})
    if extra_laworder:
        lo_kept, lo_wrong = laworder_extra(data)
        sets["train"] = sets["train"] + lo_kept
        removed.update({"laworder_extra": len(lo_kept), "laworder_extra_wrong": lo_wrong})
    refs = [r["text"] for side in ("tune", "test") for r in sets[side]]
    if final:
        ref_file = data / "upload" / "refs.json"
        loaded = json.loads(ref_file.read_text(encoding="utf-8")) if ref_file.exists() else {}
        scen, insts = loaded.get("texts", []), set(loaded.get("t1_insts", []))
        if not scen:
            raise SystemExit("--final인데 data/upload/refs.json에 시나리오가 없습니다 "
                             "(노트북에서 8단계 시나리오를 쓴 뒤 python -m train.kcelectra --prepare)")
        refs += scen
        before = len(sets["train"])
        sets["train"] = [r for r in sets["train"]
                         if not (r["source"] == "jobalio" and any(same_inst(r.get("inst", ""), i) for i in insts))]
        removed["t1_inst"] = before - len(sets["train"])
    sets["train"], removed["similar"] = remove_similar(sets["train"], refs)
    labels = {r["label"] for r in sets["train"]}
    if labels != {0, 1}:
        raise SystemExit(f"학습 쪽에 사기·정상이 모두 있어야 합니다 (지금 {sorted(labels)}). 잡알리오나 합성 정상 글을 먼저 넣으세요")
    return sets, removed


# ── 기준값과 지표 ────────────────────────────────────────


def threshold_for(normal_sets: list[list[float]], rate: float = FP_RATE) -> float:
    """정상 글 묶음마다 '이 값 이상'이 rate 이하가 되는 가장 작은 값을 구하고, 그중 높은 값 (6.1).

    정상 글이 하나도 없으면 멈춤 (0.0이 되어 모든 글이 사기로 걸리는 것을 막음)."""
    if not any(normal_sets):
        raise SystemExit("기준값을 정할 정상 글이 없습니다 (조정 쪽 정상 또는 data/eval/normal50.jsonl)")
    out = 0.0
    for probs in normal_sets:
        if not probs:
            continue
        allowed = int(rate * len(probs))
        ranked = sorted(probs, reverse=True)
        # allowed번째로 높은 값보다 조금 크면 그 위 allowed개만 의심. 1.0으로 자르지 않음: 정상이 확률 1.0으로 많이 나오면
        # 기준값이 1.0을 조금 넘어 아무것도 의심하지 않게 됨 (5% 넘게 의심하는 것보다 나음, report의 normal_probs로 보임)
        t = ranked[allowed] + 1e-9 if allowed < len(ranked) else 0.0
        out = max(out, t)
    return out


def dist(probs: list[float]) -> dict | None:
    """정상 글의 확률 분포. 기준값이 너무 높게 정해졌는지 볼 때 (예: 사람 말투 정상을 사기 쪽으로 봄)."""
    if not probs:
        return None
    ranked = sorted(probs)
    return {"n": len(ranked), "median": round(statistics.median(ranked), 4),
            "p95": round(ranked[min(len(ranked) - 1, int(0.95 * len(ranked)))], 4), "max": round(ranked[-1], 4)}


def train_ids(sets: dict[str, list[dict]]) -> str:
    """학습 쪽 글 ID의 지문. report.json에 적어 두고 --check가 비교함 (같으면 같은 글로 학습)."""
    return hashlib.sha256("\n".join(sorted(r["id"] for r in sets["train"])).encode()).hexdigest()


def check_retrain(models: Path = MODELS, data: Path = DATA, prob=None) -> dict:
    """노트북: 팀 확인으로 시나리오·정상 50건을 고치고 --prepare를 다시 한 뒤, 최종 학습을 다시 해야 하는지.

    학습 쪽 글(85% 이상 비슷한 글, T1 정상 기관의 잡알리오 공고를 뺀 뒤)이 학습 때와 같으면 같은 모델이 나오므로
    다시 학습하지 않아도 됨. 기준값은 정상 50건에 따라 바뀌므로 지금 모델로 노트북에서 다시 계산해 저장된 값과 비교
    (노트북 CPU의 확률은 RunPod 값과 2.7e-8 안에서 같음, 2026-12-06). report.json에 train_ids가 없으면(그 전에 학습)
    빠진 건수·출처별 건수로 비교."""
    from agent.models import load_threshold

    report = json.loads((models / "report.json").read_text(encoding="utf-8"))
    sets, removed = gather(True, data, report.get("laworder_extra", False))
    if "train_ids" in report:
        same_train, by = report["train_ids"] == train_ids(sets), "학습 글 ID"
    else:
        same_train = (report.get("removed") == removed and report.get("by_source") == by_source(sets)
                      and report.get("counts") == {k: len(v) for k, v in sets.items()})
        by = "건수"
    if prob is None:
        from agent.models import KcElectra

        prob = KcElectra(models / "kcelectra").prob
    tune_normal = [prob(r["text"]) for r in sets["tune"] if r["label"] == 0]
    n50 = [prob(r["text"]) for r in sets["normal50"]]
    now = threshold_for([tune_normal, n50])
    saved = load_threshold(models / "threshold.json")
    # 저장된 기준값으로 정상 글이 실제로 몇 %나 걸리는지도 봄 (2026-12-06 코드 검토: 높은 확률이 1e-8 간격으로 몰려 있어
    # 다시 계산한 값과의 차이만 보면 5%를 넘는 것을 놓칠 수 있음)
    over = {name: sum(x >= saved for x in probs) / len(probs) for name, probs in (("tune", tune_normal), ("normal50", n50))
            if probs}
    return {"same_train": same_train, "compared_by": by, "removed": removed, "threshold": now,
            "saved_threshold": saved, "over_saved": over,
            "same_threshold": abs(now - saved) < 1e-6 and all(v <= FP_RATE for v in over.values())}


def by_source(sets: dict[str, list[dict]]) -> dict[str, dict[str, int]]:
    """쪽마다 '출처:라벨' 건수 (사람 말투 글이 한쪽 라벨에 몰렸는지 보려고)."""
    return {side: dict(sorted(Counter(f"{r.get('source', '?')}:{r['label']}" for r in rows).items()))
            for side, rows in sets.items()}


def scores(probs: list[float], labels: list[int], threshold: float) -> dict:
    flagged = [p >= threshold for p in probs]
    pos = [f for f, y in zip(flagged, labels) if y == 1]
    neg = [f for f, y in zip(flagged, labels) if y == 0]
    return {
        "n_scam": len(pos), "n_normal": len(neg),
        "recall": round(sum(pos) / len(pos), 4) if pos else None,
        "false_alarm": round(sum(neg) / len(neg), 4) if neg else None,
    }


# ── 모델 ─────────────────────────────────────────────────


def fit_tfidf(rows: list[dict]):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    model = make_pipeline(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), min_df=2, sublinear_tf=True),
        LogisticRegression(max_iter=2000, class_weight="balanced"),
    )
    model.fit([r["text"] for r in rows], [r["label"] for r in rows])
    return model


def tfidf_probs(model, rows: list[dict]) -> list[float]:
    return model.predict_proba([r["text"] for r in rows])[:, 1].tolist() if rows else []


def fit_kcelectra(rows: list[dict], base: str = BASE_MODEL, cfg: dict = CONFIG):
    import torch
    from torch.utils.data import DataLoader
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_linear_schedule_with_warmup

    torch.manual_seed(cfg["seed"])
    random.seed(cfg["seed"])
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device != "cuda":
        raise SystemExit("GPU가 없습니다. KcELECTRA 학습은 RunPod에서만 합니다")
    tok = AutoTokenizer.from_pretrained(base)
    model = AutoModelForSequenceClassification.from_pretrained(base, num_labels=2).to(device)

    def collate(batch):
        enc = tok([r["text"] for r in batch], truncation=True, max_length=cfg["max_length"],
                  padding=True, return_tensors="pt")
        enc["labels"] = torch.tensor([r["label"] for r in batch])
        return enc

    loader = DataLoader(rows, batch_size=cfg["batch"], shuffle=True, collate_fn=collate,
                        generator=torch.Generator().manual_seed(cfg["seed"]))
    steps = len(loader) * cfg["epochs"]
    opt = torch.optim.AdamW(model.parameters(), lr=cfg["lr"])
    sched = get_linear_schedule_with_warmup(opt, int(steps * cfg["warmup"]), steps)
    model.train()
    for epoch in range(cfg["epochs"]):
        total = 0.0
        for batch in loader:
            batch = {k: v.to(device) for k, v in batch.items()}
            with torch.autocast("cuda", dtype=torch.bfloat16):
                loss = model(**batch).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad()
            total += loss.item()
        print(f"반복 {epoch + 1}/{cfg['epochs']}: 손실 {total / len(loader):.4f}")
    return model.eval(), tok


def kcelectra_probs(model, tok, rows: list[dict], max_length: int = CONFIG["max_length"], batch: int = 64) -> list[float]:
    import torch

    out = []
    device = next(model.parameters()).device
    with torch.no_grad():
        for i in range(0, len(rows), batch):
            enc = tok([r["text"] for r in rows[i:i + batch]], truncation=True, max_length=max_length,
                      padding=True, return_tensors="pt").to(device)
            out += torch.softmax(model(**enc).logits.float(), dim=-1)[:, 1].tolist()
    return out


# ── 실행 ─────────────────────────────────────────────────


def t2_ids(path: Path = DATA / "split" / "t2.csv") -> set[str]:
    if not path.exists():
        return set()
    with open(path, encoding="utf-8", newline="") as f:
        return {r["id"] for r in csv.DictReader(f)}


def evaluate(probs: dict[str, list[float]], sets: dict, threshold: float, t2: set[str]) -> dict:
    test = sets["test"]
    in_t2 = [i for i, r in enumerate(test) if r["id"] in t2]
    return {
        "test": scores(probs["test"], [r["label"] for r in test], threshold),
        "t2": scores([probs["test"][i] for i in in_t2], [test[i]["label"] for i in in_t2], threshold),
    }


def main() -> None:
    import joblib

    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare", action="store_true", help="노트북: 팀이 쓴 글을 가려 data/upload/에 (학습 안 함)")
    parser.add_argument("--check", action="store_true",
                        help="노트북: --prepare 뒤 최종 학습을 다시 해야 하는지 (학습 글과 기준값을 학습 때와 비교)")
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--laworder-extra", action="store_true",
                        help="Law&Order 다른 분류의 구인·계좌 매입 글을 학습 쪽에 (추가 학습 2, train/laworder_extra.py)")
    parser.add_argument("--base", default=BASE_MODEL)
    parser.add_argument("--out", type=Path, default=MODELS)
    args = parser.parse_args()
    if args.prepare:
        print(f"가려서 적음 (data/upload/): {prepare()}")
        return
    if args.check:
        r = check_retrain(args.out)
        print(f"학습 쪽 글 ({r['compared_by']}로 비교): {'학습 때와 같음' if r['same_train'] else '학습 때와 다름'} {r['removed']}")
        if r["compared_by"] == "건수":
            print("  (report.json에 train_ids가 없어 건수로만 비교: 같은 건수로 다른 글이 들어간 것은 알 수 없음)")
        over = ", ".join(f"{k} {v:.0%}" for k, v in r["over_saved"].items())
        print(f"기준값: 지금 정상 글로 {r['threshold']:.10f}, 저장된 값 {r['saved_threshold']:.10f}"
              f" ({'같음' if r['same_threshold'] else '다름'}). 저장된 값 이상인 정상 글: {over} (5% 이하여야 함)")
        if r["same_train"] and r["same_threshold"]:
            print("다시 학습하지 않아도 됩니다")
            return
        raise SystemExit("RunPod에서 final을 다시 합니다 (README '학습': --prepare 뒤 bundle을 올리고 final, back)"
                         if not r["same_train"] else
                         "학습 글은 같고 기준값만 다릅니다 (정상 50건이 바뀜). RunPod에서 final을 다시 하거나, "
                         "팀이 정해 models/threshold.json의 kcelectra를 위 값으로 바꿉니다")

    sets, removed = gather(args.final, extra_laworder=args.laworder_extra)
    tune_normal = [r for r in sets["tune"] if r["label"] == 0]
    if not tune_normal and not sets["normal50"]:  # 학습 전에 멈춤 (GPU 시간을 쓰지 않게)
        raise SystemExit("조정 쪽 정상 글과 normal50이 모두 없어 기준값을 정할 수 없습니다 (잡알리오 공고 먼저)")
    if not sets["normal50"]:
        print("주의: 팀이 쓴 정상 50건이 없어 조정 쪽 정상만으로 기준값을 정합니다 (1차만 허용)")
        if args.final:
            raise SystemExit("--final에는 data/upload/normal50.jsonl이 필요합니다 (노트북에서 --prepare)")
    if not removed["synthetic"]:
        print("주의: 합성 글 없이 학습합니다 (정상 쪽이 공문 말투뿐이라 모델이 약할 수 있음. 6.1)")
    args.out.mkdir(parents=True, exist_ok=True)
    t2 = t2_ids()
    report = {"base": args.base, "config": CONFIG, "final": args.final, "laworder_extra": args.laworder_extra,
              "removed": removed,
              "counts": {k: len(v) for k, v in sets.items()}, "by_source": by_source(sets), "train_ids": train_ids(sets),
              "models": {}}
    print(json.dumps({"removed": removed, "by_source": report["by_source"]}, ensure_ascii=False))

    t0 = time.time()
    tfidf = fit_tfidf(sets["train"])
    p = {side: tfidf_probs(tfidf, sets[side]) for side in ("test",)}
    normal_p = [tfidf_probs(tfidf, tune_normal), tfidf_probs(tfidf, sets["normal50"])]
    th_tfidf = threshold_for(normal_p)
    report["models"]["tfidf"] = {"threshold": th_tfidf, **evaluate(p, sets, th_tfidf, t2),
                                 "normal_probs": {"tune": dist(normal_p[0]), "normal50": dist(normal_p[1])},
                                 "seconds": round(time.time() - t0, 1)}
    joblib.dump(tfidf, args.out / "tfidf.joblib")

    t0 = time.time()
    model, tok = fit_kcelectra(sets["train"], args.base)
    p = {"test": kcelectra_probs(model, tok, sets["test"])}
    normal_p = [kcelectra_probs(model, tok, tune_normal), kcelectra_probs(model, tok, sets["normal50"])]
    th_kc = threshold_for(normal_p)
    report["models"]["kcelectra"] = {"threshold": th_kc, **evaluate(p, sets, th_kc, t2),
                                     "normal_probs": {"tune": dist(normal_p[0]), "normal50": dist(normal_p[1])},
                                     "seconds": round(time.time() - t0, 1)}
    model.save_pretrained(args.out / "kcelectra")
    tok.save_pretrained(args.out / "kcelectra")

    (args.out / "threshold.json").write_text(json.dumps({"kcelectra": th_kc, "tfidf": th_tfidf}, indent=1),
                                            encoding="utf-8")
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["models"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
