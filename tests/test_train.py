"""학습 준비의 순수 함수 (train/kcelectra.py, train/synth.py). 모델은 학습하지 않습니다 (RunPod만)."""

import json

import pytest

from train import kcelectra, synth


def test_threshold_flags_at_most_five_percent_and_is_smallest():
    probs = [i / 100 for i in range(100)]
    t = kcelectra.threshold_for([probs])
    assert sum(p >= t for p in probs) == 5
    assert sum(p >= t - 0.011 for p in probs) > 5


def test_threshold_takes_higher_of_two_normal_sets():
    low = [0.1] * 95 + [0.2] * 5
    high = [0.1] * 90 + [0.9] * 10
    t = kcelectra.threshold_for([low, high])
    assert t == pytest.approx(kcelectra.threshold_for([high]))
    assert sum(p >= t for p in high) <= 5 and sum(p >= t for p in low) <= 5


def test_threshold_needs_normal_texts():
    with pytest.raises(SystemExit, match="정상 글이 없습니다"):
        kcelectra.threshold_for([[], []])
    assert kcelectra.threshold_for([[], [0.1] * 20]) > 0.1
    saturated = [1.0] * 10 + [0.1] * 90  # 정상 10%가 확률 1.0: 1.0으로 자르면 10%를 의심함
    assert sum(p >= kcelectra.threshold_for([saturated]) for p in saturated) <= 5


def test_scores():
    s = kcelectra.scores([0.9, 0.2, 0.7, 0.1], [1, 1, 0, 0], 0.5)
    assert s == {"n_scam": 2, "n_normal": 2, "recall": 0.5, "false_alarm": 0.5}


def test_remove_similar():
    rows = [{"id": "a", "text": "재택 리뷰 알바 하루 한 시간 수당 당일 지급 카톡 [메신저1]"},
            {"id": "b", "text": "공공기관 하반기 신입 직원 채용 공고 서류 접수 안내"}]
    kept, n = kcelectra.remove_similar(rows, ["재택 리뷰 알바 하루 두 시간 수당 당일 지급 카톡 [메신저2]"])
    assert n == 1 and [r["id"] for r in kept] == ["b"]


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def test_gather_needs_both_labels_and_final_drops_t1_institution(tmp_path):
    scam = {"id": "laworder:1", "source": "laworder", "label": 1, "text": "재택 부업 수당 당일 지급 카톡 문의"}
    write_jsonl(tmp_path / "processed" / "train.jsonl", [scam])
    for side in ("tune", "test"):
        write_jsonl(tmp_path / "processed" / f"{side}.jsonl", [])
    with pytest.raises(SystemExit):
        kcelectra.gather(final=False, data=tmp_path)

    posting = {"id": "jobalio:9", "source": "jobalio", "label": 0, "inst": "한국가상공단",
               "text": "한국가상공단 2026년 신입 채용 공고 응시 자격 서류 전형"}
    write_jsonl(tmp_path / "processed" / "train.jsonl", [scam, posting])
    write_jsonl(tmp_path / "synthetic" / "synth.jsonl",
                [{"id": "synth:0001", "label": 0, "text": "편의점 주말 알바 구합니다 시급 만 원 매장으로 연락 주세요"}])
    with pytest.raises(SystemExit, match="check.csv"):  # 사람이 본 표 없이 합성 글을 쓰지 않음
        kcelectra.gather(final=False, data=tmp_path)
    (tmp_path / "synthetic" / "check.csv").write_text("id,틀림(o)\nsynth:0001,\n", encoding="utf-8-sig")
    with pytest.raises(SystemExit, match="표시하지 않은"):  # 빈칸은 '맞음'이 아님
        kcelectra.gather(final=False, data=tmp_path)
    (tmp_path / "synthetic" / "check.csv").write_text("id,틀림(o)\nsynth:0001,x\n", encoding="utf-8-sig")
    sets, removed = kcelectra.gather(final=False, data=tmp_path)
    assert len(sets["train"]) == 3 and removed["synthetic"] == 1

    scenario = {"id": "t1_n01", "set": "t1", "text": "주식회사 한국가상공단 채용 공고를 보고 연락드립니다",
                "inputs": {"links": [], "company": "(주)한국가상공단", "biz_no": "", "country": ""},
                "gold": {"scam": False}}
    write_jsonl(tmp_path / "eval" / "scenarios.jsonl", [scenario])
    with pytest.raises(SystemExit):  # 원래 글은 읽지 않음: --prepare로 가린 것만
        kcelectra.gather(final=True, data=tmp_path)
    kcelectra.prepare(tmp_path)
    sets, removed = kcelectra.gather(final=True, data=tmp_path)
    assert removed["t1_inst"] == 1 and all(r["source"] != "jobalio" for r in sets["train"])



def test_check_retrain_compares_training_texts_and_threshold(tmp_path):
    """--check: 학습 쪽 글이 같고 기준값이 같으면 다시 학습하지 않음. 정상 50건이 바뀌면 기준값만 다름."""
    rows = [{"id": "laworder:1", "source": "laworder", "label": 1, "text": "재택 부업 수당 당일 지급 카톡 문의"},
            {"id": "jobalio:9", "source": "jobalio", "label": 0, "inst": "한국가상공단", "text": "한국가상공단 신입 채용 공고"},
            {"id": "jobalio:10", "source": "jobalio", "label": 0, "inst": "가상진흥원", "text": "가상진흥원 경력 채용 안내"}]
    write_jsonl(tmp_path / "processed" / "train.jsonl", rows)
    write_jsonl(tmp_path / "processed" / "tune.jsonl", [{"id": "jobalio:3", "source": "jobalio", "label": 0, "text": "가"}])
    write_jsonl(tmp_path / "processed" / "test.jsonl", [])
    tune = {"id": "tune_s01", "set": "tune", "text": "보증금 입금 후 시작", "gold": {"scam": True},
            "inputs": {"links": [], "company": "", "biz_no": "", "country": ""}}
    write_jsonl(tmp_path / "eval" / "scenarios.jsonl", [tune])
    write_jsonl(tmp_path / "eval" / "normal50.jsonl", [{"id": "n1", "text": "나"}, {"id": "n2", "text": "다"}])
    kcelectra.prepare(tmp_path)
    sets, removed = kcelectra.gather(final=True, data=tmp_path)
    models = tmp_path / "models"
    models.mkdir()
    prob = {"가": 0.1, "나": 0.2, "다": 0.3, "라": 0.9, "마": 0.3 + 5e-8}.get
    th = kcelectra.threshold_for([[0.1], [0.2, 0.3]])
    (models / "threshold.json").write_text(json.dumps({"kcelectra": th}), encoding="utf-8")
    report = {"removed": removed, "counts": {k: len(v) for k, v in sets.items()}, "by_source": kcelectra.by_source(sets)}
    (models / "report.json").write_text(json.dumps(report), encoding="utf-8")
    r = kcelectra.check_retrain(models, tmp_path, prob=prob)
    assert r["same_train"] and r["compared_by"] == "건수" and r["same_threshold"]
    assert r["over_saved"] == {"tune": 0.0, "normal50": 0.0}

    # 다시 계산한 값과 1e-6 안에서 같아도, 저장된 값으로 정상 글이 5%를 넘게 걸리면 다름 (2026-12-06 코드 검토)
    write_jsonl(tmp_path / "eval" / "normal50.jsonl", [{"id": "n1", "text": "나"}, {"id": "n2", "text": "마"}])
    kcelectra.prepare(tmp_path)
    r = kcelectra.check_retrain(models, tmp_path, prob=prob)
    assert abs(r["threshold"] - th) < 1e-6 and r["over_saved"]["normal50"] == 0.5 and not r["same_threshold"]

    (models / "report.json").write_text(json.dumps({**report, "train_ids": kcelectra.train_ids(sets)}), encoding="utf-8")
    write_jsonl(tmp_path / "eval" / "normal50.jsonl", [{"id": "n1", "text": "나"}, {"id": "n2", "text": "라"}])
    kcelectra.prepare(tmp_path)
    r = kcelectra.check_retrain(models, tmp_path, prob=prob)
    assert r["same_train"] and r["compared_by"] == "학습 글 ID" and not r["same_threshold"]

    write_jsonl(tmp_path / "eval" / "scenarios.jsonl", [tune, {  # T1 정상 기관이 되면 그 기관의 공고가 학습에서 빠짐
        "id": "t1_n01", "set": "t1", "text": "한국가상공단 채용", "gold": {"scam": False},
        "inputs": {"links": [], "company": "한국가상공단", "biz_no": "", "country": ""}}])
    kcelectra.prepare(tmp_path)
    assert not kcelectra.check_retrain(models, tmp_path, prob=prob)["same_train"]

def test_prepare_masks_team_texts_before_upload(tmp_path):
    # 기준값을 정하는 정상 50건도 서비스와 같은 mask로 가린 글이어야 함 (5장 전처리 4, 부록 D.1)
    write_jsonl(tmp_path / "eval" / "normal50.jsonl",
                [{"id": "n01", "text": "[Web발신] 주말 카페 알바 구해요 010-1234-5678 카톡 아이디 cafe_boss 로 연락"}])
    write_jsonl(tmp_path / "eval" / "scenarios.jsonl", [{
        "id": "t1_s01", "set": "t1", "text": "서류 전달 알바 일당 15만 원 담당자 010-9876-5432",
        "inputs": {"links": [], "company": "", "biz_no": "", "country": ""}, "gold": {"scam": True}}])
    counts = kcelectra.prepare(tmp_path)
    assert counts == {"normal50": 1, "refs": 1, "t1_insts": 0, "hard_eval": 0}
    uploaded = (tmp_path / "upload" / "normal50.jsonl").read_text(encoding="utf-8") + \
        (tmp_path / "upload" / "refs.json").read_text(encoding="utf-8")
    for raw in ("010-1234-5678", "cafe_boss", "Web발신", "010-9876-5432"):
        assert raw not in uploaded, raw
    assert "[전화1]" in uploaded
    assert kcelectra.read_jsonl(tmp_path / "upload" / "normal50.jsonl")[0]["text"].startswith("주말 카페 알바")


def test_prepare_stops_when_normal50_is_like_t1(tmp_path):
    text = "○○카페 주말 아르바이트 모집합니다. 시급 10,320원, 문의는 매장으로 와 주세요."
    write_jsonl(tmp_path / "eval" / "normal50.jsonl", [{"id": "n07", "text": text}])
    write_jsonl(tmp_path / "eval" / "scenarios.jsonl", [{
        "id": "t1_n03", "set": "t1", "text": text.replace("10,320", "10,500"),
        "inputs": {"links": [], "company": "", "biz_no": "", "country": ""}, "gold": {"scam": False}}])
    with pytest.raises(SystemExit, match="n07"):
        kcelectra.prepare(tmp_path)
    assert not (tmp_path / "upload" / "normal50.jsonl").exists()


def test_report_counts_by_source_and_normal_prob_spread():
    sets = {"train": [{"source": "laworder", "label": 1}, {"source": "synthetic", "label": 0},
                      {"source": "synthetic", "label": 1}, {"source": "laworder", "label": 1}], "tune": []}
    assert kcelectra.by_source(sets) == {"train": {"laworder:1": 2, "synthetic:0": 1, "synthetic:1": 1}, "tune": {}}
    got = kcelectra.dist([i / 100 for i in range(100)])
    assert got == {"n": 100, "median": 0.495, "p95": 0.95, "max": 0.99} and kcelectra.dist([]) is None


def run_synth(tmp_path, monkeypatch, *argv):
    import sys

    monkeypatch.setattr(synth, "OUT_DIR", tmp_path / "synthetic")
    monkeypatch.setattr(synth, "load_cards", lambda: {c["id"]: c for c in cards()})
    monkeypatch.setattr(synth, "generate", lambda job, cs, model: f"{job['type']} 글 {job['id']}")
    monkeypatch.setattr(sys, "argv", ["train.synth", "--model", "m", *argv])
    synth.main()


def test_synth_needs_human_check_before_600_and_keeps_marks(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="--first 100"):  # 사람이 보기 전에는 600건을 만들지 않음
        run_synth(tmp_path, monkeypatch)
    run_synth(tmp_path, monkeypatch, "--first", "100")
    check = tmp_path / "synthetic" / "check.csv"
    marked = check.read_text(encoding="utf-8-sig").replace(",,\n", ",o,이상함\n", 3)
    check.write_text(marked, encoding="utf-8-sig")
    with pytest.raises(SystemExit, match="덮어쓰지 않음"):  # 표시한 표를 지움
        run_synth(tmp_path, monkeypatch, "--first", "100")
    assert check.read_text(encoding="utf-8-sig") == marked
    with pytest.raises(SystemExit, match="표시하지 않은 줄 97건"):  # 3건만 표시하고 나머지는 보지 않음
        run_synth(tmp_path, monkeypatch)
    check.write_text(marked.replace(",,\n", ",x,\n"), encoding="utf-8-sig")
    run_synth(tmp_path, monkeypatch)  # 100건 중 3건 틀림 (5% 이하) → 600건
    lines = (tmp_path / "synthetic" / "synth.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 600 and synth.check_marks(check)[:2] == ({"synth:0000", "synth:0001", "synth:0002"}, 100)
    run_synth(tmp_path, monkeypatch, "--restart", "--first", "100")  # 처음부터 다시 보기
    wrong, seen, unmarked = synth.check_marks(check)
    assert (wrong, seen, len(unmarked)) == (set(), 0, 100)


def cards():
    return [{"id": f"c{i}", "type": t, "method": "수법", "words": ["말"], "demands": ["요구"], "source": f"u{i}"}
            for i, t in enumerate(synth.SCAM_TYPES * 2)]


def test_synth_plan_counts_and_is_stable():
    jobs = synth.plan(cards())
    assert len(jobs) == 600 and sum(j["label"] for j in jobs) == 300
    assert {j["type"] for j in jobs if j["label"] == 1} == set(synth.SCAM_TYPES)
    assert "부업·팀미션" not in synth.SCAM_TYPES
    assert sum(j["card"] in synth.CONFUSING for j in jobs) == 150
    assert jobs == synth.plan(cards()) and len(synth.plan(cards(), 100)) == 100
    for card in {j["card"] for j in jobs if j["label"] == 1}:  # 카드마다 세 모양이 다 나옴
        assert {j["form"] for j in jobs if j["card"] == card} == set(synth.FORMS)
    with pytest.raises(SystemExit):
        synth.plan(cards()[:3])


def test_synth_cards_must_come_from_card_side_reports(tmp_path):
    write_jsonl(tmp_path / "cards.jsonl", cards()[:2])
    (tmp_path / "reports.csv").write_text("url,side\nu0,카드\nu1,T1\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="c1"):
        synth.load_cards(tmp_path / "cards.jsonl", tmp_path / "reports.csv")


def test_synth_generate_uses_ollama_and_strips_fences():
    class FakeHttp:
        def post(self, url, json, timeout):
            self.sent = json

            class R:
                def raise_for_status(self):
                    pass

                def json(self):
                    return {"message": {"content": "```\n안녕하세요\n" + "선입금 안내드립니다 " * 5 + "\n```"}}

            return R()

    http = FakeHttp()
    c = {x["id"]: x for x in cards()}
    job = {"id": "synth:0007", "label": 1, "type": "선입금", "card": "c0", "form": "문자"}
    assert synth.generate(job, c, "gemma", http=http) == "안녕하세요 " + " ".join(["선입금 안내드립니다"] * 5)
    assert http.sent["model"] == "gemma" and http.sent["options"]["seed"] == synth.SEED + 7


def test_synth_generate_retries_empty_output_with_new_seed():
    # 첫 100건에서 Gemma가 빈 글을 낸 적이 있음: 시드를 바꿔 다시, 세 번 다 비면 ""
    class FakeHttp:
        def __init__(self, outputs):
            self.outputs, self.seeds = list(outputs), []

        def post(self, url, json, timeout):
            self.seeds.append(json["options"]["seed"])
            content = self.outputs.pop(0)

            class R:
                def raise_for_status(self):
                    pass

                def json(self):
                    return {"message": {"content": content}}

            return R()

    c = {x["id"]: x for x in cards()}
    job = {"id": "synth:0082", "label": 1, "type": "선입금", "card": "c0", "form": "문자"}
    long_text = "안녕하세요 " * 20
    http = FakeHttp(["", long_text])
    assert synth.generate(job, c, "gemma", http=http) == long_text.strip()
    assert http.seeds == [synth.SEED + 82, synth.SEED + 82 + 10000]
    http = FakeHttp(["", "짧음", " "])
    assert synth.generate(job, c, "gemma", http=http) == "" and len(http.seeds) == synth.TRIES


def test_synth_style_is_same_for_both_labels():
    # 맞춤법 틀림·이모티콘을 한쪽에만 허용하면 모델이 그 표시로 나눌 수 있음 (5장 전처리)
    card = {"type": "선입금", "method": "수법", "words": ["말"], "demands": ["요구"]}
    assert synth.STYLE in synth.scam_prompt(card, "문자") and synth.STYLE in synth.normal_prompt("알바 모집", "문자")


def test_synth_checked_wrong_rows_and_changed_plan(tmp_path):
    check = tmp_path / "synthetic" / "check.csv"
    check.parent.mkdir(parents=True)
    check.write_text("id,label,type,card,form,text,틀림(o),이유\n"
                     "synth:0000,1,선입금,c0,문자,글,o,정상처럼 보임\nsynth:0001,0,정상,x,문자,글,X,\n", encoding="utf-8-sig")
    assert synth.check_marks(check) == ({"synth:0000"}, 2, [])
    # 사람이 틀렸다고 한 합성 글은 학습에서 뺌
    write_jsonl(tmp_path / "processed" / "train.jsonl", [
        {"id": "laworder:1", "source": "laworder", "label": 1, "text": "재택 부업 수당 당일 지급 카톡 문의"},
        {"id": "jobalio:9", "source": "jobalio", "label": 0, "inst": "가", "text": "신입 채용 공고 응시 자격 서류 전형"}])
    for side in ("tune", "test"):
        write_jsonl(tmp_path / "processed" / f"{side}.jsonl", [])
    write_jsonl(tmp_path / "synthetic" / "synth.jsonl", [
        {"id": "synth:0000", "label": 1, "text": "교육비 먼저 보내 주시면 바로 일 시작 가능해요"},
        {"id": "synth:0001", "label": 0, "text": "편의점 주말 알바 구합니다 시급 만 원 매장으로 연락 주세요"}])
    sets, removed = kcelectra.gather(final=False, data=tmp_path)
    assert removed["synthetic"] == 1 and removed["synthetic_wrong"] == 1
    assert "synth:0000" not in {r["id"] for r in sets["train"]}
    # 카드가 바뀌어 계획이 다시 섞이면 이미 만든 글과 맞지 않음 → --restart
    jobs = synth.plan(cards())
    made = [{**jobs[0], "text": "x"}]
    assert synth.plan_changed(made, jobs) == []
    assert synth.plan_changed([{**made[0], "card": "다른 카드"}], jobs) == [jobs[0]["id"]]


def test_bundle_refuses_raw_data_and_env(tmp_path):
    from train import bundle

    bundle.check(["agent/state.py", "data/processed/train.jsonl", "data/upload/normal50.jsonl", "data/cards.jsonl"])
    for bad in (".env", "data/laworder/a.csv", "data/eval/scenarios.jsonl", "data/jobalio/postings.jsonl"):
        with pytest.raises(SystemExit, match="올리면 안 되는"):
            bundle.check(["agent/state.py", bad])
    (tmp_path / "data" / "processed").mkdir(parents=True)
    (tmp_path / "data" / "processed" / "train.jsonl").write_text("{}\n", encoding="utf-8")
    assert bundle.files_under(["data/processed", "data/cards.jsonl"], tmp_path) == ["data/processed/train.jsonl"]


# ── 추가 학습 준비 (2026-12-06 검토 뒤: 헷갈리는 정상 글, 새 시험 글, 비교) ──────────


def test_synth_extra_plan_leaves_the_600_alone():
    jobs = synth.plan_extra()
    assert len(jobs) == len(synth.HARD_NORMAL) * synth.EXTRA_PER_KIND == 100
    assert jobs == synth.plan_extra() and all(j["label"] == 0 and j["id"].startswith("extra:") for j in jobs)
    for kind in synth.HARD_NORMAL:  # 종류마다 같은 건수, 세 모양이 다 나옴
        mine = [j for j in jobs if j["card"] == kind]
        assert len(mine) == synth.EXTRA_PER_KIND and {j["form"] for j in mine} == set(synth.FORMS)
    assert all(j["id"].startswith("synth:") for j in synth.plan(cards()))
    assert not set(synth.HARD_NORMAL) & set(synth.CONFUSING + synth.PLAIN)
    # 헷갈리는 정상에만 '겉모양이 비슷하지만 정상'을 붙이고, 600건의 문장은 그대로
    assert synth.EXTRA_HINT in synth.normal_prompt(synth.HARD_NORMAL[0], "문자")
    old = synth.normal_prompt(synth.CONFUSING[0], "문자")
    assert synth.EXTRA_HINT not in old and "사기가 아닌 실제로 있을 법한 글입니다. 돈을 먼저 내라고 하거나" in old


def test_synth_extra_writes_check_for_every_text_and_keeps_marks(tmp_path, monkeypatch):
    run_synth(tmp_path, monkeypatch, "--extra")
    out = tmp_path / "synthetic"
    assert len((out / "extra.jsonl").read_text(encoding="utf-8").splitlines()) == 100
    wrong, seen, unmarked = synth.check_marks(out / "check_extra.csv")
    assert (wrong, seen, len(unmarked)) == (set(), 0, 100)  # 첫 100건만이 아니라 모두 사람이 봄
    assert not (out / "synth.jsonl").exists()  # 600건은 건드리지 않음
    marked = (out / "check_extra.csv").read_text(encoding="utf-8-sig").replace(",,\n", ",x,\n")
    (out / "check_extra.csv").write_text(marked, encoding="utf-8-sig")
    with pytest.raises(SystemExit, match="덮어쓰지 않음"):
        run_synth(tmp_path, monkeypatch, "--extra")
    assert (out / "check_extra.csv").read_text(encoding="utf-8-sig") == marked
    with pytest.raises(SystemExit, match="--first 없이"):
        run_synth(tmp_path, monkeypatch, "--extra", "--first", "10")
    run_synth(tmp_path, monkeypatch, "--extra", "--restart")
    assert synth.check_marks(out / "check_extra.csv")[1] == 0


def test_gather_takes_extra_only_after_every_text_is_checked(tmp_path):
    write_jsonl(tmp_path / "processed" / "train.jsonl", [
        {"id": "laworder:1", "source": "laworder", "label": 1, "text": "재택 부업 수당 당일 지급 카톡 문의"}])
    for side in ("tune", "test"):
        write_jsonl(tmp_path / "processed" / f"{side}.jsonl", [])
    extra = [{"id": f"extra:{i:04d}", "label": 0, "type": "정상", "card": "k", "form": "문자",
              "text": f"배달 파트너 모집 건당 {i}00원 본인 오토바이 보험 앱 가입 지점 {i}호"} for i in range(40)]
    write_jsonl(tmp_path / "synthetic" / "extra.jsonl", extra)
    check = tmp_path / "synthetic" / "check_extra.csv"
    with pytest.raises(SystemExit, match="check_extra.csv가 없습니다"):
        kcelectra.gather(final=False, data=tmp_path)

    def mark(marks):
        check.write_text("id,틀림(o)\n" + "".join(f"{i},{m}\n" for i, m in marks.items()), encoding="utf-8-sig")

    mark({r["id"]: "" for r in extra})
    with pytest.raises(SystemExit, match="표시하지 않은 줄 40건"):
        kcelectra.gather(final=False, data=tmp_path)
    mark({r["id"]: "x" for r in extra[:39]})
    with pytest.raises(SystemExit, match="보지 않은 추가 합성 글 1건"):
        kcelectra.gather(final=False, data=tmp_path)
    mark({r["id"]: ("o" if i < 3 else "x") for i, r in enumerate(extra)})  # 3 / 40 = 7.5%
    with pytest.raises(SystemExit, match="5% 넘음"):
        kcelectra.gather(final=False, data=tmp_path)
    mark({r["id"]: ("o" if i < 2 else "x") for i, r in enumerate(extra)})  # 2 / 40 = 5%
    sets, removed = kcelectra.gather(final=False, data=tmp_path)
    assert removed["extra"] == 38 and removed["extra_wrong"] == 2
    assert kcelectra.by_source(sets)["train"] == {"extra:0": 38, "laworder:1": 1}
    assert "extra:0000" not in {r["id"] for r in sets["train"]}


def test_prepare_adds_fresh_test_texts_to_refs_and_stops_when_like_t1(tmp_path):
    t1 = {"id": "t1_n01", "set": "t1", "text": "번개배송 파트너 모집 본인 오토바이 건당 3,500원 매주 수요일 정산 앱에서 가입",
          "inputs": {"links": [], "company": "", "biz_no": "", "country": ""}, "gold": {"scam": False}}
    write_jsonl(tmp_path / "eval" / "scenarios.jsonl", [t1])
    write_jsonl(tmp_path / "eval" / "normal50.jsonl", [{"id": "n01", "text": "동네 카페 주말 알바 구합니다 매장으로 오세요"}])
    write_jsonl(tmp_path / "eval" / "hard_eval.jsonl", [
        {"id": "h_n01", "label": 0, "kind": "배달 파트너", "text": "자전거 배달 파트너 모집 고객센터 1600-3417 가입비 없음"}])
    counts = kcelectra.prepare(tmp_path)
    assert counts["hard_eval"] == 1 and counts["refs"] == 2
    refs = json.loads((tmp_path / "upload" / "refs.json").read_text(encoding="utf-8"))["texts"]
    assert any("자전거 배달 파트너" in t and "1600-3417" not in t for t in refs)  # 가린 글만 올림
    write_jsonl(tmp_path / "eval" / "hard_eval.jsonl", [
        {"id": "h_n09", "label": 0, "kind": "배달 파트너", "text": t1["text"].replace("3,500", "3,700")}])
    with pytest.raises(SystemExit, match="h_n09"):
        kcelectra.prepare(tmp_path)


def test_compare_measures_each_model_at_its_own_threshold_and_decides():
    from train import compare

    sets = {"hard": [{"id": "h_n1", "label": 0, "text": "가"}, {"id": "h_n2", "label": 0, "text": "나"},
                     {"id": "h_s1", "label": 1, "text": "다"}],
            "test": [{"id": "s", "label": 1, "text": "다"}, {"id": "n", "label": 0, "text": "가"}],
            "t2": [{"id": "s", "label": 1, "text": "다"}], "normal50": [], "t1": [], "tune": []}
    old_p = {"가": 0.95, "나": 0.2, "다": 0.99}.get
    new_p = {"가": 0.3, "나": 0.2, "다": 0.97}.get
    old, new = compare.measure(old_p, 0.9, sets), compare.measure(new_p, 0.9, sets)
    assert old["hard"]["false_alarm"] == 0.5 and old["hard"]["flagged"] == ["h_n1", "h_s1"]
    # 글마다의 확률도 적음 (2026-12-07 검토: 문서의 글별 확률을 파일로 다시 확인할 수 없었음)
    assert old["hard"]["probs"] == {"h_n1": 0.95, "h_n2": 0.2, "h_s1": 0.99}
    assert old["test"]["false_alarm"] == 1.0 and new["test"]["false_alarm"] == 0.0
    assert compare.decide(old, new) == (True, [])
    # 정상 오경보가 줄지 않으면, 사기를 놓치면 채택하지 않음
    ok, why = compare.decide(old, old)
    assert not ok and "줄지 않음" in why[0]
    worse = compare.measure({"가": 0.3, "나": 0.2, "다": 0.5}.get, 0.9, sets)
    ok, why = compare.decide(old, worse)
    assert not ok and any("새 시험 글의 재현율" in w for w in why) and any("T2의 재현율" in w for w in why)
    more_fa = compare.measure({"가": 0.3, "나": 0.2, "다": 0.99}.get, 0.25, sets)
    assert any("시험 쪽의 오경보" in w for w in compare.decide(new, more_fa)[1])
    assert "새 시험 글" in compare.table(old, new) and "50.0% → 0.0%" in compare.table(old, new)


def test_compare_needs_fresh_test_texts(tmp_path):
    from train import compare

    with pytest.raises(SystemExit, match="hard_eval"):
        compare.texts(tmp_path)


def test_compare_rule_either_wants_hard_recall_or_false_alarm_better_and_neither_worse():
    from train import compare

    sets = {"hard": [{"id": "h_n1", "label": 0, "text": "가"}, {"id": "h_n2", "label": 0, "text": "나"},
                     {"id": "h_s1", "label": 1, "text": "다"}, {"id": "h_s2", "label": 1, "text": "라"}],
            "test": [{"id": "s", "label": 1, "text": "다"}], "t2": [{"id": "s", "label": 1, "text": "다"}],
            "normal50": [], "t1": []}
    old = compare.measure({"가": 0.95, "나": 0.2, "다": 0.99, "라": 0.5}.get, 0.9, sets)
    more_recall = compare.measure({"가": 0.95, "나": 0.2, "다": 0.99, "라": 0.95}.get, 0.9, sets)
    assert compare.decide(old, more_recall, "either") == (True, [])
    assert not compare.decide(old, more_recall, "fa")[0]  # 12/6 규칙은 오경보가 줄어야 함
    ok, why = compare.decide(old, old, "either")
    assert not ok and "나아지지 않음" in why[0]
    trade = compare.measure({"가": 0.95, "나": 0.95, "다": 0.99, "라": 0.95}.get, 0.9, sets)  # 재현율↑ 오경보↑
    ok, why = compare.decide(old, trade, "either")
    assert not ok and any("오경보가 늘어남" in w for w in why)


def test_laworder_extra_picks_job_and_account_texts_not_loans_or_bank_alerts():
    from train import laworder_extra as lx

    assert lx.pick("쇼핑몰 상품평 작성 부업 알바 모집 수당 당일 지급 카톡")
    assert lx.pick("정상사용가능한 계좌 구해요 기본 150만 (수당 많아요) 간단 폰뱅킹 이체")
    assert lx.pick("계좌매입 최고가 매입 카톡 문의")
    assert not lx.pick("[NH농협은행] 통장 발급되었습니다 본인 아닐 경우 즉시 신고")  # 은행 알림
    assert not lx.pick("폰 수리 때문에 아빠 명의로 보험 접수해도 돼?")  # 가족 명의 사칭
    assert not lx.pick("직장인 알바생 누구나 대출 한도 조회 카톡")  # 대출 광고

    job = "재택 부업 알바 모집 수당 당일 지급 카톡 문의 주세요"
    rows = [{"id": "laworder:1", "cat": "불법대출", "raw": job},  # 구인구직 분류와 같은 글
            {"id": "laworder:2", "cat": "불법대출", "raw": "통장 발급되었습니다 문의 [전화1]"},
            {"id": "laworder:3", "cat": "지인사칭", "raw": "쇼핑몰 리뷰 알바 모집합니다 건당 만원 오픈채팅 문의"},
            {"id": "laworder:4", "cat": "해외배송", "raw": "계좌 대여 구함 매월 130만 우선 드림 안전 카톡"}]
    rows += [{"id": f"laworder:{10 + i}", "cat": "불법대출", "raw": "직원 모집중입니다 많은 지원 부탁드립니다 바로가기"}
             for i in range(4)]  # 같은 글은 하나만
    kept, counts = lx.select(rows, {lx.re.sub(r"\s", "", job)}, ["계좌 대여 구함 매월 130만 우선 드림 안전 카톡 상담"])
    ids = {r["id"] for r in kept}
    assert len(kept) == 2 and "laworder:3" in ids and len(ids & {f"laworder:{10 + i}" for i in range(4)}) == 1
    assert counts["same_text"] == 4 and counts["near_tune_test"] == 1  # 구인구직과 같은 글 1 + 같은 글 3, 시험 쪽과 비슷 1
    assert all(r["label"] == 1 and r["source"] == "laworder_extra" for r in kept)
    assert "laworder:4" not in {r["id"] for r in kept} and "laworder:2" not in {r["id"] for r in kept}


def test_laworder_extra_check_keeps_marks_and_gather_takes_it_only_when_asked(tmp_path):
    from train import laworder_extra as lx

    write_jsonl(tmp_path / "processed" / "train.jsonl", [
        {"id": "laworder:1", "source": "laworder", "label": 1, "text": "재택 부업 수당 당일 지급 카톡 문의"},
        {"id": "jobalio:1", "source": "jobalio", "label": 0, "text": "공공기관 신입 채용 공고 서류 접수"}])
    for side in ("tune", "test"):
        write_jsonl(tmp_path / "processed" / f"{side}.jsonl", [])
    with pytest.raises(SystemExit, match="laworder_extra.jsonl이 없습니다"):
        kcelectra.gather(final=False, data=tmp_path, extra_laworder=True)
    rows = [{"id": f"laworder:{i}", "source": "laworder_extra", "label": 1, "cat": "불법대출",
             "text": f"리뷰 알바 모집 건당 {i}천원 당일 지급 카톡"} for i in range(3)]
    out, check = tmp_path / "processed" / "laworder_extra.jsonl", tmp_path / "processed" / "check_laworder.csv"
    lx.write(rows, out, check)
    with pytest.raises(SystemExit, match="표시하지 않은 줄 3건"):
        kcelectra.gather(final=False, data=tmp_path, extra_laworder=True)
    text = check.read_text(encoding="utf-8-sig").replace(",문자,리뷰 알바 모집 건당 0천원 당일 지급 카톡,,",
                                                         ",문자,리뷰 알바 모집 건당 0천원 당일 지급 카톡,o,대출 광고")
    check.write_text(text.replace("카톡,,", "카톡,x,"), encoding="utf-8-sig")
    lx.write(rows, out, check)  # 다시 뽑아도 표시는 지킴
    assert "건당 0천원" not in out.read_text(encoding="utf-8")  # 뺀 글은 jsonl과 표에 남기지 않음
    assert "건당 0천원" not in check.read_text(encoding="utf-8-sig") and ",o,대출 광고" in check.read_text(encoding="utf-8-sig")
    sets, removed = kcelectra.gather(final=False, data=tmp_path, extra_laworder=True)
    assert removed["laworder_extra"] == 2 and removed["laworder_extra_wrong"] == 1
    assert kcelectra.by_source(sets)["train"] == {"jobalio:0": 1, "laworder:1": 1, "laworder_extra:1": 2}
    sets, removed = kcelectra.gather(final=False, data=tmp_path)  # 기본은 넣지 않음 (12/6 모델의 --check가 그대로)
    assert "laworder_extra" not in removed and len(sets["train"]) == 2
