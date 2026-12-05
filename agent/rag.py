"""공식 자료 검색 (기획서 3장 선택 3순위, 부록 D 12단계): 받은 글과 비슷한 수법을 다룬 공식 예방 안내 찾기.

- 목록: rules/guides.csv (공공기관 페이지의 주소, 제목, 기관, 날짜, 공공누리 유형, 주제, 연 날). git에 올리는 것은 목록뿐
- 글: `python -m agent.rag --fetch`가 페이지를 받아 본문만 data/rag/docs.jsonl에 적음 (git에 올리지 않음).
  대부분 공공누리 4유형(변경 금지)이거나 표시가 없어, 화면에는 원문 그대로의 짧은 발췌와 출처 링크만 보입니다
- 찾기: 글자 2~4개 묶음의 TF-IDF (임베딩 모델 없음, 기획서 4장), 페이지마다 가장 비슷한 조각 하나로 순위
- 찾는 글은 **가린 글**이고 노트북 안에서만 찾습니다 (밖으로 보내지 않음). 결과는 화면에 참고로만 보이고
  위험도에는 쓰지 않습니다.

python -m agent.rag --fetch          # 목록의 페이지를 받음
python -m agent.rag "재택 부업 선입금"  # 찾아보기
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

from agent.state import ScamType

ROOT = Path(__file__).resolve().parents[1]
GUIDES = ROOT / "rules" / "guides.csv"
DOCS = ROOT / "data" / "rag" / "docs.jsonl"
CHUNK, STEP = 400, 300  # 조각 길이와 건너뛰는 길이 (100자 겹침)
MIN_LINE = 15  # 메뉴·버튼 글자를 거르는 줄 길이
REPEATED = 3  # 이만큼의 페이지에 같은 줄이 있으면 사이트의 틀 (메뉴, 댓글 규칙, 저작권법 안내)
MIN_TEXT = 120  # 틀을 뺀 본문이 이보다 짧으면 받기 실패로 봄 (짧은 카드뉴스는 180자쯤)
TOP = 3
SNIPPET_MIN = 25  # 발췌로 고를 줄의 최소 길이 ('자세한 내용은 …' 같은 줄을 피함)
MIN_SCORE = 0.05
SKIP_TAGS = {"script", "style", "noscript", "nav", "header", "footer", "aside", "form", "button", "select",
             "option", "svg", "iframe"}
BLOCK_TAGS = {"p", "div", "li", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr", "dd", "dt",
              "section", "article", "blockquote", "pre"}
BOILERPLATE = re.compile(r"자주쓰는 메뉴|공공누리|저작권|무단|개인정보처리방침|바로가기|로그인|회원가입|사이트맵|이전글|다음글|목록으로|"
                         r"Copyright|All rights reserved|첨부파일|조회수|담당부서|만족도|누리집입니다|재생버튼|뉴스 이동|"
                         r"구독이벤트|폐간 안내|진행스크롤|이용해 주셔서 감사합니다|만족하십니까|유사검색|"
                         r"국가/지역명을 클릭|영사조력의 주요개념|영사조력 범위|서포터스 활동내용|기본개념·원칙 등")
NOT_BODY = re.compile(r"(?:\s>\s.*){2}|(?:\s\|\s.*){2}|\.(?:pdf|hwpx?|docx?|xlsx?|jpe?g|png|zip)$", re.I)  # 메뉴 경로, 첨부
PRIVATE_USE = re.compile("[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")  # 글머리 그림 글자
LABEL = re.compile(r"\[[가-힣]+\d+(?::[^\]]*)?\]")
TOPICS = {  # 분석의 유형 (agent/state.py) → guides.csv의 주제
    ScamType.SIDE: "부업·팀미션", ScamType.FEE: "선입금", ScamType.FAKE: "채용 사칭", ScamType.ACCOUNT: "명의 대여",
    ScamType.COURIER: "수거책", ScamType.ABROAD: "해외 취업",
}


# ── 페이지 → 본문 ────────────────────────────────────────


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip += 1
        elif tag == "img" and not self.skip:  # 카드뉴스는 본문이 그림의 alt에만 있음 (경찰청 등)
            alt = dict(attrs).get("alt") or ""
            if len(alt) >= MIN_LINE:
                self.parts.append(f"\n{alt}\n")
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self.skip:
            self.skip -= 1
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def page_text(html: str) -> str:
    """본문으로 보이는 줄만: 한글이 든 15자 이상의 줄, 같은 줄은 한 번, 저작권·메뉴 글은 뺌."""
    parser = _Text()
    parser.feed(html)
    seen, lines = set(), []
    for line in "".join(parser.parts).split("\n"):
        line = re.sub(r"\s+", " ", PRIVATE_USE.sub("", line)).strip()
        if (len(line) < MIN_LINE or not re.search(r"[가-힣]{2}", line) or BOILERPLATE.search(line)
                or NOT_BODY.search(line) or line in seen):
            continue
        seen.add(line)
        lines.append(line)
    return "\n".join(lines)


def guides(path: Path = GUIDES) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def fetch(path: Path = GUIDES, out: Path = DOCS, http=None) -> list[str]:
    """목록의 페이지를 받아 본문을 적음. 돌려주는 값은 실패한 id (틀을 뺀 본문이 너무 짧은 것 포함)."""
    import requests

    http = http or requests.Session()  # 경찰청은 쿠키를 지켜야 열림
    out.parent.mkdir(parents=True, exist_ok=True)
    failed, rows = [], []
    for g in guides(path):
        try:
            r = http.get(g["url"], timeout=20, headers={"User-Agent": "Mozilla/5.0 (job-scam-checker; research)"})
            r.raise_for_status()
            if not r.encoding or r.encoding.lower() == "iso-8859-1":
                r.encoding = r.apparent_encoding
            text = page_text(r.text)
        except Exception:  # noqa: BLE001 - 페이지마다 실패를 적고 다음으로
            failed.append(g["id"])
            continue
        rows.append({**g, "text": text})
    rows = drop_repeated(rows)
    failed += [r["id"] for r in rows if len(r["text"]) < MIN_TEXT]
    rows = [r for r in rows if len(r["text"]) >= MIN_TEXT]
    failed.sort(key=lambda i: [g["id"] for g in guides(path)].index(i))
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return failed


def drop_repeated(rows: list[dict], times: int = REPEATED) -> list[dict]:
    """여러 페이지에 똑같이 있는 줄(사이트의 틀)을 뺌."""
    seen = Counter(line for r in rows for line in set(r["text"].split("\n")))
    return [{**r, "text": "\n".join(x for x in r["text"].split("\n") if seen[x] < times)} for r in rows]


# ── 찾기 ─────────────────────────────────────────────────


def chunks(text: str) -> list[str]:
    if len(text) <= CHUNK:
        return [text]
    return [text[i:i + CHUNK] for i in range(0, len(text) - CHUNK + STEP, STEP)]


class Index:
    def __init__(self, docs: list[dict]):
        from sklearn.feature_extraction.text import TfidfVectorizer

        self.docs = docs
        self.pieces = [(i, c) for i, d in enumerate(docs) for c in chunks(f"{d['title']}\n{d['text']}")]
        self.vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True)
        self.matrix = self.vec.fit_transform([c for _, c in self.pieces])

    @classmethod
    def load(cls, path: Path | None = None) -> "Index | None":
        """받은 글이 없으면 None (화면은 이 칸을 건너뜀). RAG_DOCS로 다른 파일을 쓸 수 있음 (시험용)."""
        path = Path(path or os.getenv("RAG_DOCS") or DOCS)
        if not path.exists():
            return None
        docs = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return cls(docs) if docs else None

    def search(self, query: str, top: int = TOP, kind: str | None = None) -> list[dict]:
        """가린 글 → 비슷한 공식 안내 (페이지마다 가장 비슷한 조각 하나).

        kind(분석의 유형)가 주제와 맞는 안내를 먼저, 그다음 글이 비슷한 순서. 글은 MIN_SCORE 이상만.
        """
        query = re.sub(r"\s+", " ", LABEL.sub(" ", query)).strip()
        if not query:
            return []
        qv = self.vec.transform([query])
        scores = (self.matrix @ qv.T).toarray().ravel()
        best: dict[int, tuple[float, str]] = {}
        for (doc, piece), score in zip(self.pieces, scores):
            if doc not in best or score > best[doc][0]:
                best[doc] = (float(score), piece)
        topic = TOPICS.get(kind or "")
        same = {d for d, doc in enumerate(self.docs) if topic and topic in doc.get("topic", "").split("|")}
        ranked = sorted((d for d, (s, _) in best.items() if d in same or s >= MIN_SCORE),
                        key=lambda d: (d not in same, -best[d][0]))
        snippet_qv = self.vec.transform([f"{query} {topic}"]) if topic else qv
        return [{**{k: self.docs[d].get(k, "") for k in ("id", "title", "institution", "url", "license", "date")},
                 "score": round(best[d][0], 3), "same_topic": d in same,
                 "snippet": self.snippet(self.docs[d], snippet_qv if d in same else qv)}
                for d in ranked[:top]]

    def snippet(self, doc: dict, qv, size: int = 160) -> str:
        """본문에서 가장 비슷한 줄 (제목 줄은 빼고, 25자 이상을 먼저). 원문 그대로, 길면 자름."""
        lines = [x for x in doc["text"].split("\n") if x.strip() and x.strip() != doc["title"].strip()]
        lines = [x for x in lines if len(x) >= SNIPPET_MIN] or lines or [doc["text"]]
        scores = (self.vec.transform(lines) @ qv.T).toarray().ravel()
        return lines[int(scores.argmax())][:size]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("query", nargs="?")
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    if args.fetch:
        failed = fetch()
        print(f"받음: {len(guides()) - len(failed)}건, 실패: {failed}")
    if args.query:
        index = Index.load()
        if index is None:
            raise SystemExit("data/rag/docs.jsonl이 없습니다 (python -m agent.rag --fetch)")
        for r in index.search(args.query):
            print(f"{r['score']}  {r['institution']} — {r['title']}  {r['url']}\n    {r['snippet']}")


if __name__ == "__main__":
    main()
