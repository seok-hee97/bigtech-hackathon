"""12단계 선택: 공식 자료 검색 (agent/rag.py). 네트워크를 쓰지 않습니다."""

import json

from agent import rag

PAGE = """<html><head><title>x</title><script>var menu = '민원 안내 바로가기 전체 메뉴';</script></head>
<body><nav><ul><li>기관소개 및 조직도 안내 페이지</li></ul></nav>
<div class="content"><h2>고수익 아르바이트 위장 보이스피싱 현금 수거책 모집 주의</h2>
<p>채권 회수, 서류 전달 같은 고액 아르바이트라며 현금을 받아 전달하게 하는 것은 보이스피싱 수거책 모집입니다.</p>
<p>모르는 사람에게서 현금을 받아 다른 사람에게 건네면 사기 방조로 처벌받을 수 있습니다.</p>
<p>채권 회수, 서류 전달 같은 고액 아르바이트라며 현금을 받아 전달하게 하는 것은 보이스피싱 수거책 모집입니다.</p>
<p>짧은 줄</p></div>
<footer><p>공공누리 제1유형 출처표시 조건에 따라 이용할 수 있습니다 Copyright</p></footer></body></html>"""

DOCS = [
    {"id": "g01", "title": "현금 수거책 모집 주의", "institution": "경찰청", "url": "https://a.go.kr/1", "license": "1유형",
     "date": "2026-10-01", "text": "고액 아르바이트라며 현금을 받아 전달하게 하는 것은 보이스피싱 수거책 모집입니다. 서류 전달, 채권 회수."},
    {"id": "g02", "title": "통장 대여 구인 광고 주의", "institution": "금융감독원", "url": "https://b.or.kr/2",
     "license": "1유형", "date": "2026-09-01",
     "text": "통장이나 체크카드를 빌려주면 월 수익을 준다는 광고는 대포통장 모집입니다. 계좌를 넘기면 처벌됩니다."},
    {"id": "g03", "title": "해외 취업 사기 주의", "institution": "외교부", "url": "https://c.go.kr/3", "license": "1유형",
     "date": "2026-08-01", "text": "캄보디아 등 동남아 고수익 일자리 광고로 출국시킨 뒤 감금하는 사례가 있습니다. 항공권 무료 제공 주의."},
]


def test_page_text_keeps_body_only():
    text = rag.page_text(PAGE)
    assert text.splitlines()[0].startswith("고수익 아르바이트 위장")
    assert "수거책 모집입니다" in text and text.count("수거책 모집입니다") == 1  # 같은 줄은 한 번
    assert "메뉴" not in text and "기관소개" not in text and "공공누리" not in text and "짧은 줄" not in text


def test_search_ranks_similar_guide_first():
    index = rag.Index(DOCS)
    got = index.search("하루 3시간 서류 전달 알바, 현금 받아서 [이름1] 과장에게 전달, 일당 15만 원 [전화1]")
    assert got[0]["id"] == "g01" and got[0]["institution"] == "경찰청"
    assert index.search("통장 빌려주시면 월 300 드려요")[0]["id"] == "g02"
    assert index.search("캄보디아 고수익 해외 일자리 항공권 지원")[0]["id"] == "g03"
    assert index.search("[전화1] [링크1: a.com]") == []  # 표시만 있으면 찾지 않음
    assert len(index.search("알바", top=2)) <= 2


def test_fetch_writes_docs_and_reports_failures(tmp_path):
    guides = tmp_path / "guides.csv"
    guides.write_text("id,title,institution,url,date,license,topic,opened_on\n"
                      "g01,수거책 주의,경찰청,https://ok.go.kr/1,2026-10-01,1유형,수거책,2026-12-05\n"
                      "g02,빈 페이지,경찰청,https://empty.go.kr/2,2026-10-01,1유형,수거책,2026-12-05\n"
                      "g03,없는 페이지,경찰청,https://gone.go.kr/3,2026-10-01,1유형,수거책,2026-12-05\n", encoding="utf-8")

    class Resp:
        def __init__(self, text, status=200):
            self.text, self.status_code, self.encoding, self.apparent_encoding = text, status, "utf-8", "utf-8"

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.status_code)

    class Http:
        def get(self, url, **kw):
            more = "".join(f"<p>수거책 모집 광고 사례 {i}번: 고액 일당을 주겠다며 현금 전달을 시키는 수법입니다.</p>" for i in range(4))
            body = {"ok": PAGE.replace("</div>", more + "</div>"), "empty": "<html><p>짧음</p></html>"}
            for k, v in body.items():
                if k in url:
                    return Resp(v)
            return Resp("", 404)

    out = tmp_path / "docs.jsonl"
    failed = rag.fetch(guides, out, http=Http())
    assert failed == ["g02", "g03"]
    docs = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [d["id"] for d in docs] == ["g01"] and "수거책" in docs[0]["text"]
    assert rag.Index.load(tmp_path / "없음.jsonl") is None


def test_lines_on_many_pages_are_dropped():
    common = "정책브리핑 게시물 운영원칙에 따라 다음과 같은 게시물은 삭제될 수 있습니다."
    rows = [{"id": f"g{i}", "text": f"{common}\n본문 {i}번: 현금 전달 알바는 보이스피싱 수거책 모집입니다."} for i in range(3)]
    rows.append({"id": "g9", "text": "두 페이지에만 있는 줄입니다 그래서 남습니다.\n다른 본문"})
    rows.append({"id": "g8", "text": "두 페이지에만 있는 줄입니다 그래서 남습니다.\n또 다른 본문"})
    out = rag.drop_repeated(rows)
    assert all(common not in r["text"] for r in out)
    assert out[0]["text"] == "본문 0번: 현금 전달 알바는 보이스피싱 수거책 모집입니다."
    assert out[3]["text"].startswith("두 페이지에만")


def test_same_topic_first_when_kind_known():
    docs = [{**d, "topic": t} for d, t in zip(DOCS, ["수거책", "명의 대여", "해외 취업"])]
    index = rag.Index(docs)
    got = index.search("하루 3시간 서류 전달 알바, 일당 15만 원", kind="명의 대여")
    assert got[0]["id"] == "g02" and got[0]["same_topic"]  # 글이 덜 비슷해도 같은 주제가 먼저
    assert [g["id"] for g in index.search("하루 3시간 서류 전달 알바, 일당 15만 원")][0] == "g01"
    assert index.search("서류 전달 알바", kind="모름")[0]["id"] == "g01"  # 모르는 유형은 글만으로
    assert "대포통장" in got[0]["snippet"] or "통장" in got[0]["snippet"]
