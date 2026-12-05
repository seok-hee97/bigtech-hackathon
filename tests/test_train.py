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
    sets, removed = kcelectra.gather(final=False, data=tmp_path)
    assert len(sets["train"]) == 3 and removed["synthetic"] == 1

    scenario = {"id": "t1_n01", "set": "t1", "text": "주식회사 한국가상공단 채용 공고를 보고 연락드립니다",
                "inputs": {"links": [], "company": "(주)한국가상공단", "biz_no": "", "country": ""},
                "gold": {"scam": False}}
    write_jsonl(tmp_path / "eval" / "scenarios.jsonl", [scenario])
    sets, removed = kcelectra.gather(final=True, data=tmp_path)
    assert removed["t1_inst"] == 1 and all(r["source"] != "jobalio" for r in sets["train"])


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
                    return {"message": {"content": "```\n안녕하세요\n선입금 안내드립니다\n```"}}

            return R()

    http = FakeHttp()
    c = {x["id"]: x for x in cards()}
    job = {"id": "synth:0007", "label": 1, "type": "선입금", "card": "c0", "form": "문자"}
    assert synth.generate(job, c, "gemma", http=http) == "안녕하세요 선입금 안내드립니다"
    assert http.sent["model"] == "gemma" and http.sent["options"]["seed"] == synth.SEED + 7
