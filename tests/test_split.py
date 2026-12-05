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


def test_jobalio_posting_text_uses_chosen_fields():
    """실제 응답 모양 (2026-12-05 --peek). 결격사유·기관 이름·코드·날짜·주소는 글에 넣지 않음."""
    item = {"recrutPblntSn": 307865, "instNm": "한국가상공단", "recrutPbancTtl": "[○○센터] 2027년 시설관리원 채용",
            "recrutSeNm": "신입+경력", "hireTypeNmLst": "비정규직", "workRgnNmLst": "전북", "hireTypeLst": "R1040",
            "ncsCdNmLst": "경비.청소,환경.에너지.안전", "acbgCondNmLst": "학력무관",
            "aplyQlfcCn": "□ 학력, 전공, 나이 제한 없음\r\n□ 공단 인사규정 결격사유에 해당되지 않는 자",
            "prefCn": "해당사항 없음", "prefCondCn": "취업지원대상자, 장애인",
            "scrnprcdrMthdExpln": "1. 서류전형\r\n2. 면접전형", "disqlfcRsn": "1. 피성년후견인 2. 파산선고를 받고",
            "srcUrl": "https://example.go.kr/recruit", "pbancBgngYmd": "20261204", "nonatchRsn": "첨부 없음 사유"}
    payload = {"resultCode": 200, "result": [item, {"instNm": "번호 없는 공고", "recrutPbancTtl": "제목만 있는 아주 짧은 공고"},
                                             {**item, "recrutPblntSn": 9, "aplyQlfcCn": "", "scrnprcdrMthdExpln": "",
                                              "prefCondCn": "없음", "hireTypeNmLst": "", "ncsCdNmLst": "",
                                              "workRgnNmLst": "", "recrutSeNm": "", "acbgCondNmLst": ""}]}
    found = [{k: v for k, v in p.items() if k != "text_named"} for p in map(jobalio.posting, jobalio.items(payload)) if p]
    assert found == [{"id": "307865", "inst": "한국가상공단", "text":
                      "2027년 시설관리원 채용 구분: 신입+경력 / 고용 형태: 비정규직 / 근무 지역: 전북 / "
                      "채용 분야: 경비.청소, 환경.에너지.안전 / 학력: 학력무관 "
                      "지원 자격: □ 학력, 전공, 나이 제한 없음 "
                      "우대: 취업지원대상자, 장애인 전형 방법: 1. 서류전형 2. 면접전형"}]  # 번호 없는 것, 30자 미만은 버림
    long = {**item, "aplyQlfcCn": "가나다 " * 300, "scrnprcdrMthdExpln": "서류 면접"}
    text = jobalio.posting_text(long)
    assert len(text) <= jobalio.MAX_CHARS and "우대:" not in text and text.endswith("가나다")  # 첫 본문 칸은 잘라 넣음
    mid = {**item, "prefCn": "우대 " * 500}
    assert "전형 방법" not in jobalio.posting_text(mid) and "지원 자격" in jobalio.posting_text(mid)  # 넘는 칸 앞에서 멈춤
    assert jobalio.items({"result": {"list": payload["result"]}}) == payload["result"]


def test_jobalio_text_drops_institution_and_legal_lines():
    """'공공기관 이름 = 정상'으로 배우지 않게: 기관 이름(변형 포함)과 자기를 부르는 '공단'은 지우고, 다른 기관 이름은 둠."""
    item = {"recrutPblntSn": 1, "instNm": "한국가상공단",
            "recrutPbancTtl": "[한국가상공단 ○○지사] 칠곡한국가상공단 체험형 인턴 채용 (한국가상공단 본부)",
            "aplyQlfcCn": "1. 임용일은 공단 사정에 따라 바뀔 수 있음\n2. 우리공단 근무 경력 우대\n"
                          "3. 「아동복지법」 제29조의3에 해당하지 않는 자\n4. 한국다른공단이 추천한 자"}
    text = jobalio.posting_text(item)
    assert "가상" not in text and "결격" not in text and "아동복지법" not in text
    assert text == ("체험형 인턴 채용 지원 자격: 1. 임용일은 회사 사정에 따라 바뀔 수 있음 2. 우리회사 근무 경력 우대 "
                    "4. 한국다른공단이 추천한 자")
    corp = {"recrutPblntSn": 2, "instNm": "가상원자력연료주식회사", "recrutPbancTtl": "가상원자력연료 청년인턴 채용 공고",
            "aplyQlfcCn": "가상원자력연료(주) 인사규정에 따름"}
    assert jobalio.posting_text(corp) == "청년인턴 채용 공고 지원 자격: 인사규정에 따름"
    school = {"recrutPblntSn": 3, "instNm": "학교법인한국가상텍", "recrutPbancTtl": "한국가상텍대학 서울캠퍼스 조교 채용",
              "aplyQlfcCn": "학사 이상"}
    assert "가상텍" not in jobalio.posting_text(school)
    road = {"recrutPblntSn": 4, "instNm": "한국가상공사", "recrutPbancTtl": "공사관리관보조 채용",
            "aplyQlfcCn": "우리공사 근무 경험 우대, 공사 현장 경력 3년"}
    assert jobalio.posting_text(road) == "공사관리관보조 채용 지원 자격: 우리회사 근무 경험 우대, 공사 현장 경력 3년"


def test_jobalio_drops_only_legal_clauses():
    """결격사유·법정 취업제한은 마디만 빼고 같은 줄의 국적·학력·나이 조건은 남김."""
    item = {"recrutPblntSn": 5, "instNm": "가상연구원", "recrutPbancTtl": "연구원 채용",
            "aplyQlfcCn": "- 행정: 대한민국 국적 소지자, 고등학교 졸업자 이상, 국가공무원법 제33조의 결격 사유에 해당하지 않는 자\n"
                          "1. 인턴 수료자로서 본원 「인사규정」 제19조(결격 사유)에 해당하지 않는 자\n"
                          "ㅇ 「청년기본법」에 따른 19세 이상 34세 이하인 자로 해당 나이를 초과하지 않는 자\n"
                          "3. 「아동복지법」 제29조의3에 해당하지 않는 자"}
    text = jobalio.posting_text(item)
    assert "결격" not in text and "아동복지법" not in text
    assert text.endswith("지원 자격: - 행정: 대한민국 국적 소지자, 고등학교 졸업자 이상 1. 인턴 수료자 "
                         "ㅇ 「청년기본법」에 따른 19세 이상 34세 이하인 자로 해당 나이를 초과하지 않는 자")


def test_jobalio_named_text_for_t2():
    """T2의 B·C는 실제 공고처럼 기관 이름이 든 글 (없으면 '회사 정보 숨김'이 붙음). 나누기는 이름을 지운 글."""
    item = {"recrutPblntSn": 6, "instNm": "한국가상공단", "recrutPbancTtl": "[한국가상공단] 체험형 인턴 채용 공고",
            "aplyQlfcCn": "임용일은 공단 사정에 따라 바뀔 수 있음"}
    p = jobalio.posting(item)
    assert "가상" not in p["text"] and p["text_named"].startswith("[한국가상공단] 체험형 인턴")
    assert "공단 사정" in p["text_named"]
