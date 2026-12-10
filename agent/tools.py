"""조사 도구 4개 (기획서 부록 A.4, 구현 상세 명세 6장).

TOOL_MODE: live (실제 조회), fixed (시나리오의 고정 결과, 네트워크 없음), off (조사와 질문을 끔).
도구마다 결과의 겉모양은 {tool, mode, queried_at, sources, result}입니다.
밖으로 보내는 값은 명세 4.3의 것만입니다 (원래 사업자번호는 국세청, 회사 이름은 국민연금, 국가는 외교부, 도메인은 RDAP).
"""

from __future__ import annotations

import csv
import json
import os
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from functools import cached_property
from pathlib import Path

import requests
from dotenv import load_dotenv

from agent import privacy, rules
from agent.models import ENV_FILE, ClaudeFailed

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
TOOL_MODES = ("live", "fixed", "off")
TIMEOUT = 5  # 조회마다 초, 다시 시도 없음
KISA_SHARED_PATHS = 10  # KISA 목록에 경로 붙은 줄이 이만큼 있는 호스트는 공용 서비스 (Tools.kisa_shared)
SEARCH_TIMEOUT = 20  # 웹 검색 호출 (A.7). 10단계에서 잰 값 12.0초
NPS_TIMEOUT = 15  # 국민연금 이름 검색 (부분 일치라 느림). 2026-12-05에 잰 값 5.5~10.8초, 상세 조회는 0.1초
NPS_ROWS = 100  # 한 번에 받는 줄 (줄 수와 걸리는 시간은 거의 관계없음)
# 국민연금 월별 파일을 다 읽는 데 걸리는 초 (2026-12-06에 잰 값 2.6초 + 여유). 40초 한도에서 이보다 적게 남았으면
# 파일을 읽지 않고 '조회 실패'로 둠 (2026-12-06 코드 검토: 이름 검색이 시간 초과로 끝난 뒤 파일을 읽어 40초를 넘을 수 있었음)
NPS_FILE_SECONDS = 4.0
FAILED = "조회 실패"
KST = timezone(timedelta(hours=9))

NTS_URL = "https://api.odcloud.kr/api/nts-businessman/v1/status"
# https (2026-12-06 검토: http면 공공데이터포털 키와 회사 이름이 평문으로 감. 같은 관문 apis.data.go.kr가 https로 답함을 확인)
NPS_URL = "https://apis.data.go.kr/B552015/NpsBplcInfoInqireServiceV2"
MOFA_URL = "https://apis.data.go.kr/1262000/TravelAlarmService2/getTravelAlarmList2"
MOFA_PAGE = "https://www.0404.go.kr/ntnSafetyInfo/{idx}/detail"  # 0404 국가 페이지 (국가 번호는 countries.csv)
# 월드잡플러스 해외취업 모집공고 (15086630). XML만, 회사명 부분 일치. 안내서는 http지만 https로 답함 (2026-12-06 확인).
# https가 실패해도 http로 다시 보내지 않음 (키 하나로 5개 API를 쓰므로 평문으로 보내지 않음)
WORLDJOB_URLS = ("https://apis.data.go.kr/B490007/worldjob31/openApi31",)
UNKNOWN = "모름"
IANA_RDAP = "https://data.iana.org/rdap/dns.json"

SOURCES = {
    "nts": {"name": "국세청 사업자 상태조회", "url": "https://www.data.go.kr/data/15081808/openapi.do"},
    "nps": {"name": "국민연금 가입 사업장", "url": "https://www.data.go.kr/data/3046071/openapi.do"},
    "kisa": {"name": "KISA 피싱사이트 목록", "url": "https://www.data.go.kr/data/15143094/fileData.do"},
    "mofa": {"name": "외교부 여행경보", "url": "https://www.0404.go.kr"},
    "worldjob": {"name": "월드잡플러스 해외취업 모집공고", "url": "https://www.data.go.kr/data/15086630/openapi.do"},
    "rdap": {"name": "RDAP 도메인 등록 정보", "url": "https://data.iana.org/rdap/dns.json"},
}
# 고정 결과(시험·시연)에 붙이는 출처: 그 도구가 실제로 조회하는 곳 (명세 6.1)
FIXED_SOURCES = {
    "check_company": [SOURCES["nts"], SOURCES["nps"]],
    "check_url": [SOURCES["kisa"], SOURCES["rdap"]],
    "check_overseas": [SOURCES["mofa"]],
}
# 고정 결과에도 실제 조회와 같은 호출 수를 셈 (웹 검색 = 검색 1번 + 요약 1번의 Claude 호출). 시험의 비용 비교가 기울지 않게
FIXED_COUNTS = {"search_web": {"web_search": 1, "claude": 2}}


class FixedResultMissing(Exception):
    """고정 결과 모드에서 열린 도구의 결과가 시나리오에 없음 (명세 6.1). 조용히 넘어가지 않습니다."""


def tool_mode() -> str:
    load_dotenv(ENV_FILE)
    mode = os.getenv("TOOL_MODE", "live")
    if mode not in TOOL_MODES:
        raise ValueError(f"TOOL_MODE는 {TOOL_MODES} 중 하나: {mode}")
    return mode


def now_kst() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


RDAP_RETRY_AFTER = 3600  # IANA RDAP 목록 갱신에 실패하면 이만큼 다시 받지 않음 (Tools는 확인마다 새로 만들어 모듈에 둠)
RDAP_REFRESH_FAILED: dict[str, float] = {}  # 목록 파일 → 실패한 시각


def time_left(state: dict, conf: dict) -> float | None:
    """40초 한도(명세 3.4)에서 남은 초. 시험처럼 한도가 없으면 None. 사용자가 답한 시간은 뺌."""
    limit = conf.get("time_limit", 40)
    if limit is None:
        return None
    return limit - (time.monotonic() - state.get("started_at", time.monotonic()) - state.get("waited", 0.0))


def wait_for(state: dict, conf: dict, longest: float, attempts: int = 1) -> float:
    """기다릴 초: 정한 값과 남은 시간 중 작은 값 (다시 묻는 호출은 두 번이 남은 시간 안에 들도록 나눔). 최소 1초."""
    left = time_left(state, conf)
    return longest if left is None else max(1.0, min(longest, left / attempts))


def time_enough(state: dict, conf: dict, seconds: float) -> bool:
    """40초 한도에서 seconds초 이상 남았는지 (한도가 없으면 언제나 참)."""
    left = time_left(state, conf)
    return left is None or left >= seconds


def no_limit(longest: float) -> float:
    return longest


def budget_of(state: dict, conf: dict):
    """조회마다 부르는 '기다릴 초' 함수: 부르는 때의 남은 시간으로 정함. 전에는 국세청·RDAP·여행경보·월드잡 조회가
    남은 시간과 관계없이 5초씩 기다려 40초를 넘을 수 있었음 (2026-12-06 코드 검토)."""
    return lambda longest: wait_for(state, conf, longest)


def ascii_domain(domain: str) -> str:
    """RDAP 조회용 도메인: 소문자, 한글 도메인은 IDNA 'xn--…' 꼴 ('구인지원.한국' → 'xn--2e0bn59bnoa66e.xn--3e0b707e').
    바꿀 수 없는 값(빈 칸, 빈 이름 칸, 빈칸이 든 값)은 ''."""
    domain = domain.strip().rstrip(".")
    if not domain or any(c.isspace() for c in domain):
        return ""
    try:
        return domain.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return ""


def mofa_page(country: str) -> str:
    """0404의 그 나라 페이지 (명세 2.7). 나라 표에 없거나 번호가 없으면 0404 첫 화면."""
    row = rules.country(country)
    return MOFA_PAGE.format(idx=row["idx_0404"]) if row and row["idx_0404"] else SOURCES["mofa"]["url"]


def company_name(state: dict) -> str:
    """조회할 회사: 따로 넣은 회사 이름, 없으면 분석의 첫 회사 (명세 6.2). 둘 다 가린 값이고 가린 표시([전화1] 등)는 지움.
    2026-12-07 검토: 전에는 가리기 전의 회사 칸을 써서, 회사 칸에 넣은 사람 이름·전화번호가 Claude 웹 검색·국민연금·
    월드잡플러스로 나갔음 (가린 회사 칸은 사람 이름을 빼고 번호를 가린 값, privacy.mask)."""
    given = (state.get("masked_inputs") or {}).get("company", "")
    for value in [given, *state["targets"].get("companies", [])]:
        name = privacy.lookup_name(value or "")
        if name:
            return name
    return ""


def same_name(a: str, b: str) -> bool:
    def clean(x: str) -> str:
        return re.sub(r"\(주\)|㈜|주식회사|\s", "", x or "")

    return bool(clean(a)) and clean(a) == clean(b)


def worldjob_companies(xml_text: str) -> list[str]:
    """월드잡플러스 XML의 회사 이름(entNm) 목록. 태그 대소문자는 따지지 않음. 오류 코드나 XML이 아니면 ValueError
    (XML 읽기 오류 ParseError는 ValueError가 아니라서 바꿔 던짐: 선택 기능 하나로 검사 전체가 멈추지 않게)."""
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise ValueError(f"월드잡플러스 응답이 XML이 아님 ({e})") from e
    tags = {el.tag.lower(): (el.text or "").strip() for el in root.iter()}
    if not {"err_cd", "resultcode", "returnreasoncode", "totalcount", "entnm"} & tags.keys():
        # XML로 읽히는 점검 페이지 등: 공고가 0건인 응답과 구별 ('없음'이 아니라 '모름')
        raise ValueError("월드잡플러스 응답의 모양이 아님")
    code = tags.get("err_cd") or tags.get("resultcode") or tags.get("returnreasoncode") or "00"
    if code not in ("00", "0"):
        raise ValueError(f"월드잡플러스 오류 {code}")
    return [(el.text or "").strip() for el in root.iter() if el.tag.lower() == "entnm"]


def nps_places(rows: list[dict]) -> list[dict]:
    """API는 같은 사업장을 달마다 한 줄씩 줌 (dataCrtYm). 사업장마다 가장 새 달의 줄 하나만, 새 달 순서로."""
    newest: dict[tuple, dict] = {}
    for r in rows:
        k = (r.get("wkplNm"), r.get("bzowrRgstNo"), r.get("wkplRoadNmDtlAddr"))
        if k not in newest or str(r.get("dataCrtYm") or "") > str(newest[k].get("dataCrtYm") or ""):
            newest[k] = r
    return sorted(newest.values(), key=lambda r: str(r.get("dataCrtYm") or ""), reverse=True)


def withdrawn(code, day) -> bool:
    """가입 상태 2 = 탈퇴. 탈퇴일은 탈퇴하지 않은 곳도 '00010101'로 채워져 오므로 1900년 이후 날짜만 셈."""
    digits = re.sub(r"\D", "", str(day or ""))
    return str(code or "").strip() == "2" or (len(digits) == 8 and digits[:4] >= "1900")


def url_key(url: str) -> str:
    """KISA 비교용: 스킴, 앞의 www., 끝의 /를 빼고 소문자."""
    value = re.sub(r"(?i)^[a-z][a-z0-9+.-]*://", "", url.strip()).lower()
    return (value[4:] if value.startswith("www.") else value).rstrip("/")


class Tools:
    def __init__(self, mode: str | None = None, claude=None, http=None, data_dir: Path = DATA,
                 today: date | None = None, fallback_live: bool = False):
        self.mode = mode or tool_mode()
        # 시연 화면(app)만 True: 고정 결과 모드에서 예시에 고정 결과가 없는 조사는 실제로 조회 (2026-12-07 최종 검토: 실제
        # Claude가 예시 글에서 회사·국가를 찾으면 고정 결과가 없는 조사가 열려 '실행 중 오류'로 멈췄음). 시험은 False로 멈춤
        self.fallback_live = fallback_live
        self.claude = claude
        self.http = http or requests.Session()
        self.data_dir = Path(data_dir)
        self.today = today
        load_dotenv(ENV_FILE)
        self.key = os.getenv("DATA_GO_KR_KEY", "")
        if self.key.startswith("your-"):
            self.key = ""

    # ── 겉모양 ──

    def run(self, name: str, state: dict, config: dict | None = None) -> dict:
        """도구 하나를 돌리고 State에 쓸 값을 돌려줍니다: results, counts, notes."""
        conf = (config or {}).get("configurable") or {}
        fixed = (conf.get("fixed_results") or {}) if self.mode == "fixed" else {}
        if self.mode == "fixed" and name not in fixed and not self.fallback_live:
            raise FixedResultMissing(f"{name}의 고정 결과가 시나리오에 없음")
        if name in fixed:
            result = fixed[name]
            sources = FIXED_SOURCES.get(name) or [{"name": "웹 검색", "url": u} for u in (result or {}).get("출처", [])]
            if name == "check_overseas":  # 시연에서도 0404의 그 나라 페이지로
                sources = [{"name": SOURCES["mofa"]["name"], "url": mofa_page((result or {}).get("국가", ""))}]
            envelope = {"tool": name, "mode": "fixed", "queried_at": "", "sources": sources, "result": result}
            return {"results": {name: envelope}, "counts": {"lookups": 1, **FIXED_COUNTS.get(name, {})}}
        if self.mode == "off":
            raise RuntimeError("TOOL_MODE=off에서는 도구가 열리지 않습니다")
        result, sources, counts, notes = getattr(self, name)(state, conf)
        envelope = {"tool": name, "mode": "live", "queried_at": now_kst(), "sources": sources, "result": result}
        return {"results": {name: envelope}, "counts": {"lookups": 1, **counts}, "notes": notes}

    def _day(self) -> date:
        return self.today or datetime.now(KST).date()

    # ── 회사 확인 (명세 6.2) ──

    def check_company(self, state: dict, conf: dict):
        biz_label = (state["targets"].get("biz_nos") or [None])[0]
        biz = re.sub(r"\D", "", state["redaction_map"].get(biz_label, "")) if biz_label else ""
        company = company_name(state)
        sources = []
        budget = budget_of(state, conf)
        nts = self.nts_status(biz, budget) if biz else "사업자번호 없음"
        if biz:
            sources.append(SOURCES["nts"])
        notes: list[str] = []
        if company:
            nps = self.nps(company, biz, budget(NPS_TIMEOUT), budget,
                           file_ok=lambda: time_enough(state, conf, NPS_FILE_SECONDS), notes=notes)
            sources.append(SOURCES["nps"])
        else:
            nps = "회사 이름 없음"
        return {"국세청": nts, "국민연금": nps}, sources, {}, notes

    def nts_status(self, biz: str, budget=no_limit) -> str:
        if not self.key or len(biz) != 10:
            return FAILED
        try:
            r = self.http.post(NTS_URL, params={"serviceKey": self.key}, json={"b_no": [biz]},
                               timeout=budget(TIMEOUT))
            r.raise_for_status()
            row = r.json()["data"][0]
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
            return FAILED
        if not isinstance(row, dict):  # 모양이 다른 답 (2026-12-06 코드 검토: 전체 확인이 멈췄음)
            return FAILED
        code = row.get("b_stt_cd") or ""
        if code in ("01", "02", "03"):
            return {"01": "계속", "02": "휴업", "03": "폐업"}[code]
        if "등록되지 않은" in (row.get("tax_type") or ""):
            return "국세청에 없음"
        return FAILED

    def nps(self, company: str, biz: str = "", timeout: float = NPS_TIMEOUT, budget=no_limit,
            file_ok=lambda: True, notes: list[str] | None = None):
        found = self.nps_api(company, biz, timeout, budget)
        if found == FAILED:
            if not file_ok():
                if notes is not None:
                    notes.append("국민연금: 이름 검색이 실패했고 남은 시간이 모자라 월별 파일은 읽지 않음")
                return FAILED
            found = self.nps_file(company, biz)
        return found

    def _nps_items(self, path: str, params: dict, timeout: float = TIMEOUT) -> tuple[list[dict], int]:
        """(줄, 전체 건수)."""
        r = self.http.get(f"{NPS_URL}/{path}", params={"serviceKey": self.key, "dataType": "json", **params},
                          timeout=timeout)
        r.raise_for_status()
        data = r.json().get("response") or {}
        # 오류도 JSON으로 옴 (header만 있고 body 없음). 전에는 0건으로 읽어 '조회 실패' 대신 '없음'이 됐음 (2026-12-06 검토).
        # 외교부와 같이 resultCode가 0·00이 아니면 실패, NODATA(03)만 0건
        code = str((data.get("header") or {}).get("resultCode", "00"))
        if code == "03":
            return [], 0
        if code not in ("0", "00") or "body" not in data:
            raise ValueError(f"국민연금 응답 {code}: {(data.get('header') or {}).get('resultMsg', 'body 없음')}")
        body = data["body"] or {}
        items = body.get("items") or {}
        item = items.get("item", []) if isinstance(items, dict) else items
        item = item if isinstance(item, list) else [item]
        return item, int(body.get("totalCount") or len(item))

    def nps_api(self, company: str, biz: str, timeout: float = NPS_TIMEOUT, budget=no_limit):
        if not self.key:
            return FAILED
        # 사업자번호는 국세청에만 보냄 (기획서 4.1). 국민연금에는 회사 이름만
        params = {"wkplNm": company, "numOfRows": NPS_ROWS, "pageNo": 1}
        try:
            got, total = self._nps_items("getBassInfoSearchV2", params, timeout)
            rows = nps_places([r for r in got if same_name(r.get("wkplNm"), company)])
            if not rows:
                # 이름은 부분 일치로 찾음: 받은 줄보다 많으면 뒤에 같은 이름이 있을 수 있어 '없음'이라 하지 않고 파일로 (명세 6.2)
                return FAILED if total > len(got) else "없음"
            places = []
            for row in rows[:3]:
                detail = (self._nps_items("getDetailInfoSearchV2", {"seq": row.get("seq")}, budget(TIMEOUT))[0]
                          or [{}])[0]
                places.append(self._place(detail.get("jnngpCnt"), detail.get("adptDt"),
                                          withdrawn(detail.get("wkplJnngStcd") or row.get("wkplJnngStcd"),
                                                    detail.get("scsnDt"))))
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            return FAILED
        return {"같은이름": len(rows), "사업장": places, "조회": "api"}

    @staticmethod
    def _place(members, adopted, left: bool) -> dict:
        digits = re.sub(r"\D", "", str(adopted or ""))
        return {
            "가입자": int(members) if str("" if members is None else members).strip().isdigit() else None,
            "등록": f"{digits[:4]}-{digits[4:6]}" if len(digits) >= 6 else "모름",
            "탈퇴": left,
        }

    def nps_file(self, company: str, biz: str):
        """국민연금 월별 파일 (data/nps/*.csv). 없으면 조회 실패."""
        files = sorted((self.data_dir / "nps").glob("*.csv"))
        if not files:
            return FAILED
        rows, read = [], False
        try:
            for path in files[-1:]:  # 가장 새 파일
                for enc in ("utf-8-sig", "cp949"):
                    try:
                        with open(path, encoding=enc, newline="") as f:
                            reader = csv.DictReader(f)
                            if "사업장명" not in (reader.fieldnames or []):  # 다른 파일: '없음'이 아니라 실패
                                return FAILED
                            for row in reader:
                                if same_name(row.get("사업장명", ""), company) and (
                                    not biz or str(row.get("사업자등록번호", ""))[:6] in ("", biz[:6])
                                ):
                                    rows.append(row)
                        read = True
                        break
                    except UnicodeDecodeError:
                        rows = []
        except (OSError, csv.Error):  # csv.Error: 깨진 파일 (2026-12-06 코드 검토: 전체 확인이 멈췄음)
            return FAILED
        if not read:  # 어느 인코딩으로도 읽지 못함
            return FAILED
        if not rows:
            return "없음"
        status = next((k for k in rows[0] if k.startswith("사업장가입상태코드")), "")
        places = [self._place(r.get("가입자수"), r.get("적용일자"), str(r.get(status, "")).strip() == "2") for r in rows[:3]]
        return {"같은이름": len(rows), "사업장": places, "조회": "file"}

    # ── 링크 확인 (명세 6.3) ──

    @cached_property
    def kisa(self) -> tuple[set[str], list[str]] | None:
        """(전체 주소 목록, 50자로 잘린 항목). 파일이 없거나, 읽지 못하거나, '홈페이지주소' 열이 없으면 None (조회 실패)."""
        files = sorted((self.data_dir / "kisa_phishing_url").glob("*.csv"))
        if not files:
            return None
        try:
            return self._read_kisa(files)
        except (OSError, csv.Error):  # 읽지 못하는 파일 (2026-12-06 코드 검토: 전체 확인이 멈췄음)
            return None

    @staticmethod
    def _read_kisa(files: list[Path]) -> tuple[set[str], list[str]] | None:
        full, cut = set(), []
        for path in files:
            for enc in ("utf-8-sig", "cp949"):  # 2024 파일은 BOM 있는 utf-8 (2026-12-06 확인). 다른 해의 파일은 cp949일 수 있음
                try:
                    with open(path, encoding=enc, newline="") as f:
                        reader = csv.DictReader(f)
                        if "홈페이지주소" not in (reader.fieldnames or []):  # 다른 파일: 모두 '없음'이 되지 않게 실패
                            return None
                        rows = [(r.get("홈페이지주소") or "").strip() for r in reader]
                    break
                except UnicodeDecodeError:
                    continue
            else:
                return None
            for raw in filter(None, rows):
                (cut.append(url_key(raw)) if len(raw) == 50 else full.add(url_key(raw)))
        return full, cut

    @cached_property
    def kisa_shared(self) -> frozenset[str]:
        """KISA 목록에 경로가 붙은 줄이 KISA_SHARED_PATHS줄 이상인 호스트: 여러 사람이 쓰는 서비스(짧은 주소 등)로 봄.
        2024 파일: buly.kr 3,020, go9.co 1,738, alie.kr 686, xgo.kr 566, tinyurl.com 219, gg.gg 168, t2m.kr 101,
        s8u.cn 50, xzx.kr 29, krc.la 14 (모두 호스트만 적힌 줄도 있음)."""
        if self.kisa is None:
            return frozenset()
        full, cut = self.kisa
        paths = Counter(re.split(r"[/?#]", k, maxsplit=1)[0] for k in [*full, *cut] if re.search(r"[/?#]", k))
        return frozenset(h for h, n in paths.items() if n >= KISA_SHARED_PATHS)

    def kisa_hit(self, url: str) -> str:
        if self.kisa is None:
            return FAILED
        full, cut = self.kisa
        key = url_key(url)
        # 목록의 약 44%는 호스트만 적힌 줄이라 경로가 붙은 링크는 호스트로도 찾음 (2026-12-07 서비스 검토: 'http://그호스트/login'이 '없음').
        # 단 짧은 주소 서비스와 여러 사람이 쓰는 서비스는 전체 주소가 맞을 때만 (2026-12-07 전체 검토: 목록에 'https://tinyurl.com',
        # 'http://buly.kr'처럼 호스트만 적힌 줄이 있어, 그 서비스의 모든 링크가 '피싱 주소'(강)로 '높음'이 됐음)
        host = re.split(r"[/?#]", key, maxsplit=1)[0]
        by_host = host in full and privacy.link_kind(host) == "보통" and host not in self.kisa_shared
        return "적중" if key in full or by_host or any(key.startswith(c) for c in cut) else "없음"

    def rdap_servers(self, budget=no_limit) -> dict[str, str] | None:
        """IANA RDAP 목록 (TLD → 서버). data/rdap/dns.json에 저장하고 하루 한 번 갱신. 갱신에 실패하면 한 시간 동안
        다시 받지 않음 (2026-12-07 세 번째 검토: 실패하면 링크를 확인할 때마다 다시 받느라 최대 {TIMEOUT}초씩 40초를 썼음)."""
        path = self.data_dir / "rdap" / "dns.json"
        fresh = path.exists() and time.time() - path.stat().st_mtime < 86400
        failed_at = RDAP_REFRESH_FAILED.get(str(path))
        if not fresh and not (failed_at is not None and time.time() - failed_at < RDAP_RETRY_AFTER):
            try:
                r = self.http.get(IANA_RDAP, timeout=budget(TIMEOUT))
                r.raise_for_status()
                # 받은 것이 RDAP 목록인지 보고 나서 바꿔 씀 (2026-12-07 최종 검토: 와이파이 로그인 페이지처럼 200으로 온
                # HTML을 그대로 저장해, 갖고 있던 목록을 잃고 하루 동안 모든 링크의 등록일이 '조회 실패'가 될 수 있었음)
                listing = r.json()
                if isinstance(listing, dict) and isinstance(listing.get("services"), list):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    part = path.with_name(path.name + ".part")
                    part.write_text(r.text, encoding="utf-8")
                    os.replace(part, path)  # 쓰다 멈춰도 갖고 있던 목록은 그대로
                    RDAP_REFRESH_FAILED.pop(str(path), None)
                else:
                    RDAP_REFRESH_FAILED[str(path)] = time.time()
            except (requests.RequestException, OSError, ValueError):  # JSON이 아니면 ValueError
                RDAP_REFRESH_FAILED[str(path)] = time.time()
        if not path.exists():
            return None
        try:
            services = json.loads(path.read_text(encoding="utf-8"))["services"]
        except (ValueError, KeyError):
            return None
        return {tld.lower(): urls[0] for tlds, urls in services for tld in tlds if urls}

    def registered_on(self, domain: str, budget=no_limit) -> tuple[str, dict | None]:
        """(YYYY-MM-DD / 모름 / 조회 실패, 출처)."""
        servers = self.rdap_servers(budget)
        if servers is None:
            return FAILED, None
        domain = ascii_domain(domain)  # 한글 도메인('구인지원.한국')은 목록과 서버가 'xn--…' 꼴만 앎
        server = servers.get(domain.rsplit(".", 1)[-1]) if domain else None
        if not server:
            return "모름", None
        url = f"{server.rstrip('/')}/domain/{domain}"
        try:
            r = self.http.get(url, timeout=budget(TIMEOUT), headers={"Accept": "application/rdap+json"})
            if r.status_code == 404:
                return "모름", {"name": "RDAP", "url": url}
            r.raise_for_status()
            events = r.json().get("events", [])
        except (requests.RequestException, ValueError, AttributeError):
            return FAILED, {"name": "RDAP", "url": url}
        # 줄마다 dict가 아닌 답은 건너뜀 (2026-12-06 코드 검토: 전체 확인이 멈췄음)
        for e in events if isinstance(events, list) else []:
            if isinstance(e, dict) and e.get("eventAction") == "registration" and isinstance(e.get("eventDate"), str):
                day = e["eventDate"][:10]
                try:  # 모양만 맞고 없는 날짜('2026-02-30')는 다른 깨진 답처럼 조회 실패 (전에는 확인 전체가 멈췄음)
                    date.fromisoformat(day)
                except ValueError:
                    return FAILED, {"name": "RDAP", "url": url}
                return day, {"name": "RDAP", "url": url}
        return "모름", {"name": "RDAP", "url": url}

    def check_url(self, state: dict, conf: dict):
        hosts = state["targets"].get("hosts", {})
        result, sources = {}, [SOURCES["kisa"]]
        budget = budget_of(state, conf)
        for label in state["targets"].get("links", []):
            host = hosts.get(label, "")
            kind = privacy.link_kind(host)
            item = {"도메인": host, "종류": kind, "KISA": self.kisa_hit(state["redaction_map"].get(label, host)),
                    "등록일": "따지지 않음", "등록일수": None}
            if kind == "보통":
                day, source = self.registered_on(privacy.registered_domain(host) or host, budget)
                item["등록일"] = day
                if source:
                    sources.append(source)
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    item["등록일수"] = (self._day() - date.fromisoformat(day)).days
            result[label] = item
        return result, sources, {}, []

    # ── 해외 확인 (명세 6.4) ──

    def check_overseas(self, state: dict, conf: dict):
        """여행경보 (명세 6.4)와 월드잡플러스 공고 (12단계 선택).

        나라 이름은 countries.csv로 ISO 2자리를 찾아 조회합니다 (API의 이름이 '미합중국'처럼 다름).
        지금 API는 경보가 있는 나라만 돌려주므로, 나라를 찾았는데 0줄이면 '경보 없음'(단계 0)입니다.
        """
        country = state["targets"].get("country", "")
        row = rules.country(country)
        # 국가는 찾은 나라의 표준 이름 (입력과 다르면 notes에 적어 어느 나라로 조회했는지 보이게)
        result = {"국가": row["name"] if row else country, "단계": FAILED, "범위": "", "지역": "", "작성일": ""}
        sources = [{"name": SOURCES["mofa"]["name"], "url": mofa_page(country)}]
        notes: list[str] = []
        if row is None:
            notes.append(f"해외 확인: 나라 이름을 찾지 못함 ({country})")
        elif row["name"] != country.strip():
            notes.append(f"해외 확인: '{country}'을(를) {row['name']}(으)로 조회")
        if row is not None and row["iso2"] == "KR":
            result["단계"] = 0
        elif row is not None and self.key:
            result.update(self.travel_alarm(row["iso2"], budget_of(state, conf)))
        company = company_name(state)
        if company and not (row is not None and row["iso2"] == "KR"):  # 국내 근무면 해외 공고를 찾지 않음 (동의 문구)
            result["월드잡공고"], worldjob_notes = self.worldjob(company, budget_of(state, conf))
            sources.append(SOURCES["worldjob"])
            notes += worldjob_notes
        return result, sources, {}, notes

    def travel_alarm(self, iso2: str, budget=no_limit) -> dict:
        params = {"serviceKey": self.key, "returnType": "JSON", "numOfRows": 50, "pageNo": 1,
                  "cond[country_iso_alp2::EQ]": iso2}
        try:
            r = self.http.get(MOFA_URL, params=params, timeout=budget(TIMEOUT))
            r.raise_for_status()
            body = r.json()
            if "data" in body:  # 예전 모양
                items = body.get("data")
            else:
                head = body["response"].get("header") or {}
                if str(head.get("resultCode", "0")) not in ("0", "00"):  # 키 오류 등
                    return {}
                items = ((body["response"].get("body") or {}).get("items") or {})
                items = items.get("item", []) if isinstance(items, dict) else items
            rows = items if isinstance(items, list) else [items] if items else []
            rows = [x for x in rows if str(x.get("alarm_lvl") or "").isdigit()]
        except (requests.RequestException, ValueError, AttributeError, TypeError, KeyError):
            return {}
        if not rows:
            return {"단계": 0}  # 경보가 없는 나라
        top = max(int(x["alarm_lvl"]) for x in rows)
        at_top = [x for x in rows if int(x["alarm_lvl"]) == top]
        whole = any(x.get("region_ty") == "전체" for x in at_top)
        out = {
            "단계": top,
            "범위": "전체" if whole else "일부",
            "지역": "" if whole else " / ".join(str(x.get("remark") or "").strip() for x in at_top)[:300],
            "작성일": str(at_top[0].get("written_dt") or ""),
        }
        # 나라 전체 3단계 + 일부 지역 4단계처럼 가장 높은 단계가 일부일 때, 나라 전체에 걸린 단계도 적음.
        # 기획서 A.2: 나라 전체가 3단계 이상이면 강 (전에는 '일부'로만 보고 보통으로 셌음. 2026-12-06 검토)
        whole_levels = [int(x["alarm_lvl"]) for x in rows if x.get("region_ty") == "전체"]
        if not whole and whole_levels:
            out["전체단계"] = max(whole_levels)
        return out

    def worldjob(self, company: str, budget=no_limit) -> tuple[str, list[str]]:
        """같은 이름의 회사 공고가 있는지: 있음 / 없음 / 모름. 선택 기능이라 실패해도 '확인 부족'으로 만들지 않음."""
        if not self.key:
            return UNKNOWN, ["월드잡플러스: 키가 없어 조회하지 않음"]
        params = {"serviceKey": self.key, "pageNo": 1, "numOfRows": 100, "searchEntNm": company}
        for url in WORLDJOB_URLS:
            try:
                r = self.http.get(url, params=params, timeout=budget(TIMEOUT))
                r.raise_for_status()
                names = worldjob_companies(r.text)
            except (requests.RequestException, ValueError) as e:
                last = type(e).__name__
                continue
            return ("있음" if any(same_name(n, company) for n in names) else "없음"), []
        return UNKNOWN, [f"월드잡플러스 조회 실패 ({last})"]

    # ── 웹 검색 (명세 6.5) ──

    def search_web(self, state: dict, conf: dict):
        company = company_name(state)
        type_ = (state.get("analysis") or {}).get("유형", "모름")
        fail = {"회사찾음": FAILED, "공식도메인": [], "공식공고": "모름", "사기보도": [], "출처": []}
        counts = {"claude": 0, "web_search": 1}
        try:
            search = self.claude.search(privacy.search_query(company, type_),
                                        timeout=wait_for(state, conf, SEARCH_TIMEOUT))
            counts["claude"] += search.calls
            answer, found = search.value
            reply = self.claude.summarize(privacy.summary_input(answer, found),
                                          timeout=wait_for(state, conf, conf.get("claude_timeout", 8), attempts=2))
            counts["claude"] += reply.calls
        except ClaudeFailed as e:
            counts["claude"] += e.calls
            return fail, [], counts, [f"웹 검색 실패 ({e.reason})"]
        result, notes = self.check_summary(reply.value, found, budget_of(state, conf))
        sources = [{"name": s.get("title") or "웹 검색", "url": s["url"]} for s in found if s["url"] in result["출처"]]
        return result, sources, counts, notes

    def check_summary(self, summary: dict, found: list[dict], budget=no_limit) -> tuple[dict, list[str]]:
        """검색 결과에 없던 URL은 버리고, 공식 도메인은 등록 1년이 넘은 것만 남깁니다."""
        allowed = {s["url"] for s in found}
        allowed_domains = {privacy.registered_domain(privacy.url_host(u)) for u in allowed}
        notes = []
        out = dict(summary)
        for key in ("사기보도", "출처"):
            kept = [u for u in summary.get(key, []) if u in allowed]
            if len(kept) < len(summary.get(key, [])):
                notes.append(f"웹 검색: 검색 결과에 없던 URL을 버림 ({key})")
            out[key] = kept
        official = []
        min_days = rules.score_config()["domain"]["official_min_days"]
        for domain in summary.get("공식도메인", []):
            reg = privacy.registered_domain(privacy.url_host(domain))
            if not reg or reg not in allowed_domains:
                notes.append(f"웹 검색: 검색 결과에 없던 공식 도메인을 버림 ({domain})")
                continue
            day, _ = self.registered_on(reg, budget)
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and (self._day() - date.fromisoformat(day)).days > min_days:
                official.append(reg)
            else:
                notes.append(f"웹 검색: 등록 1년이 넘었는지 확인하지 못한 공식 도메인을 버림 ({domain}, 등록일 {day})")
        out["공식도메인"] = list(dict.fromkeys(official))
        return out, notes
