"""데이터 정리와 나누기 (train/split.py, train/jobalio.py). 지어낸 짧은 글만 씁니다."""

import json

from train import jobalio
from train.split import (
    MAX_PER_GROUP,
    assign,
    clean,
    leaks,
    prepare,
    split,
    split_reports,
    t2,
    write,
)


def test_clean_removes_report_traces():
    raw = "MMS 스팸신고[Web발신]재택 알바 모집_x000D_\n카톡 문의_x000D_\nMMS/[제목없음]"
    assert clean(raw) == "[Web발신]재택 알바 모집 카톡 문의"
    assert clean("부업 안내_x000D_\nSMS/-") == "부업 안내"
    assert clean("부업 안내_x000D_\nMMS/null") == "부업 안내"
    assert clean("하루 30분 업무_x000D_\nMMS/프리랜서 모집") == "프리랜서 모집 하루 30분 업무"
    assert clean("수수료 절대 없음MMS/[제목없음]") == "수수료 절대 없음"  # 줄바꿈 없이 붙은 흔적
    assert clean("교육비 일체 없음.MMS/안녕하세요") == "안녕하세요 교육비 일체 없음."


def distinct(seed: int, n: int = 30) -> str:
    """서로 비슷하지 않은 글 (한글 음절을 섞음)."""
    return "".join(chr(0xAC00 + (seed * 7919 + j * 104729) % 11172) for j in range(n))


def rows_of(texts, source="laworder", label=1):
    return [{"id": f"{source}:{i:03d}", "source": source, "label": label, "raw": t} for i, t in enumerate(texts)]


def test_prepare_drops_same_text_and_caps_group():
    same_template = [f"[Web발신]안녕하세요 {name} 매니저입니다. 카톡ID: abc{i}22 리뷰 알바 일급 {i}만원"
                     for i, name in enumerate(["김하나", "이두리", "박세나", "최네모", "정다섯"])]
    rows = prepare(rows_of(same_template + [same_template[0] + "  "]))
    assert len(rows) == MAX_PER_GROUP  # 띄어쓰기만 다른 글은 하나, 이름·ID·숫자만 다른 묶음은 3건
    assert all("[이름1]" in r["text"] and "Web발신" not in r["text"] for r in rows)


def test_similar_groups_stay_on_one_side_and_rerun_is_same():
    base = "재택으로 하루 한 시간 상품 리뷰를 쓰면 수당을 당일 지급합니다 초보 가능 문의는 카톡으로 주세요 "
    texts = [base + tail for tail in ("가", "나", "다", "라", "마", "바")]  # 서로 85% 넘게 비슷
    texts += [distinct(w) for w in range(1, 40)]
    once, again = split([rows_of(texts)]), split([rows_of(texts)])
    assert once == again
    sides = {r["side"] for r in once if r["text"].startswith("재택으로")}
    assert len(sides) == 1
    assert leaks(once) == 0
    assert {r["side"] for r in once} == {"train", "tune", "test"}


def test_sources_split_separately():
    a = rows_of([distinct(i) for i in range(30)])
    b = rows_of([distinct(i + 100) for i in range(30)], "jobalio", 0)
    alone = {r["id"]: r["side"] for r in split([a])}
    together = {r["id"]: r["side"] for r in split([a, b]) if r["source"] == "laworder"}
    assert alone == together  # 잡알리오가 나중에 들어와도 Law&Order 나눔은 그대로


def test_t2_balances_labels():
    rows = [{"id": f"s{i}", "label": 1, "side": "test"} for i in range(5)]
    rows += [{"id": f"n{i}", "label": 0, "side": "test"} for i in range(3)]
    rows += [{"id": "x", "label": 1, "side": "train"}]
    picked = t2(rows)
    assert sum(r["label"] for r in picked) == 5 and len(picked) == 8  # 정상이 모자라면 있는 만큼


def test_reports_keep_existing_and_balance():
    urls = [f"https://news.example/{i}" for i in range(6)]
    first = split_reports(urls[:4], {})
    assert sorted(first.values()) == ["T1", "T1", "카드", "카드"]
    second = split_reports(urls, first)
    assert {u: second[u] for u in first} == first
    assert sorted(second.values()) == ["T1", "T1", "T1", "카드", "카드", "카드"]


def test_write_keeps_ids_only_in_split(tmp_path):
    rows = assign(prepare(rows_of([f"알바 모집 {distinct(i)} 문의 010-1234-56{i:02d}" for i in range(20)])))
    write(rows, tmp_path / "split", tmp_path / "processed")
    split_csv = (tmp_path / "split" / "split.csv").read_text(encoding="utf-8")
    assert "알바" not in split_csv and split_csv.startswith("id,source,label,side,group,cluster")
    processed = [json.loads(line) for side in ("train", "tune", "test")
                 for line in (tmp_path / "processed" / f"{side}.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(processed) == len(rows) and all("010-1234" not in r["text"] for r in processed)


def test_jobalio_posting_text_without_known_fields():
    payload = {"resultCode": 200, "result": [
        {"recrutPblntSn": 101, "instNm": "한국가상공단", "recrutPbancTtl": "2026년 하반기 신입 채용",
         "hireTypeLst": "R1010", "pbancBgngYmd": "2026-11-01", "srcUrl": "https://example.go.kr"},
        {"instNm": "번호 없는 공고"},
    ]}
    found = [p for p in map(jobalio.posting, jobalio.items(payload)) if p]
    assert found == [{"id": "101", "inst": "한국가상공단", "text": "한국가상공단 2026년 하반기 신입 채용"}]
    assert jobalio.items({"result": {"list": payload["result"]}}) == payload["result"]
