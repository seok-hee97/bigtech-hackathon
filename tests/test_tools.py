"""5단계: 조사 도구와 질문 (구현 상세 명세 6장). 실제 조회는 @pytest.mark.live."""

import json
from datetime import date

import pytest
import requests

from agent import tools as T
from agent.models import EXAMPLES, ClaudeFailed, FakeClaude
from agent.nodes import answer_problem, parse_answer, question_payload
from agent.privacy import mask

EX1, EX2 = EXAMPLES["tune_example_1"], EXAMPLES["tune_example_2"]
TODAY = date(2026, 12, 5)


class Resp:
    def __init__(self, data=None, status=200, text=None):
        self.data, self.status_code = data, status
        self.text = text if text is not None else json.dumps(data or {})

    def json(self):
        if self.data is None:
            raise ValueError("no json")
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


class Http:
    """URL 조각 → 응답 (또는 예외). 부른 URL을 적어 둠."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def _go(self, url, **kw):
        self.calls.append(url)
        for part, out in self.routes.items():
            if part in url:
                if isinstance(out, Exception):
                    raise out
                return out(kw) if callable(out) else out
        raise requests.ConnectionError(f"no route: {url}")

    def get(self, url, **kw):
        return self._go(url, **kw)

    def post(self, url, **kw):
        return self._go(url, **kw)


def make_state(text, inputs=None, analysis=None):
    m = mask(text, inputs or {})
    targets = dict(m["targets"])
    for c in (analysis or {}).get("회사", []):
        if c not in targets["companies"]:
            targets["companies"].append(c)
    return {**m, "targets": targets, "inputs": {"links": [], "company": "", "biz_no": "", "country": "",
                                                **(inputs or {})}, "analysis": analysis}


def tools(tmp_path, routes=None, key="k", claude=None):
    t = T.Tools(mode="live", claude=claude, http=Http(routes or {}), data_dir=tmp_path, today=TODAY)
    t.key = key
    return t


# ── 고정 결과 모드 ───────────────────────────────────────


def test_fixed_mode_no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("네트워크를 부름")

    monkeypatch.setattr(requests.Session, "request", boom)
    t = T.Tools(mode="fixed")
    state = make_state(EX2["text"], analysis=EX2["analysis"])
    config = {"configurable": {"fixed_results": EX2["fixed_results"]}}
    for name in ("check_url", "search_web", "check_company"):
        out = t.run(name, state, config)
        assert out["results"][name]["result"] == EX2["fixed_results"][name]
        assert out["results"][name]["mode"] == "fixed"
        # 웹 검색은 실제와 같은 호출 수 (검색 1번 = Claude 2번)를 셈. 시험의 비용 비교가 기울지 않게
        want = {"lookups": 1, "web_search": 1, "claude": 2} if name == "search_web" else {"lookups": 1}
        assert out["counts"] == want, name
    with pytest.raises(T.FixedResultMissing):
        t.run("check_overseas", state, config)
    kh = t.run("check_overseas", state, {"configurable": {"fixed_results": {"check_overseas": {"국가": "캄보디아", "단계": 3}}}})
    assert kh["results"]["check_overseas"]["sources"][0]["url"] == "https://www.0404.go.kr/ntnSafetyInfo/259/detail"


def test_fixed_mode_falls_back_to_live_only_for_the_app(tmp_path):
    # 2026-12-07 최종 검토: 시연 화면은 예시에 고정 결과가 없는 조사를 실제로 조회 (시험은 그대로 FixedResultMissing)
    state = make_state(EX2["text"], analysis=EX2["analysis"])
    config = {"configurable": {"fixed_results": EX2["fixed_results"]}}
    strict = T.Tools(mode="fixed", http=Http({}), data_dir=tmp_path, today=TODAY)
    with pytest.raises(T.FixedResultMissing):
        strict.run("check_overseas", state, config)
    app_tools = T.Tools(mode="fixed", http=Http({}), data_dir=tmp_path, today=TODAY, fallback_live=True)
    app_tools.check_overseas = lambda state, conf: ({"국가": "캄보디아", "단계": 3}, [], {}, [])  # 실제 조회 대신
    out = app_tools.run("check_overseas", state, config)
    assert out["results"]["check_overseas"]["mode"] == "live" and out["results"]["check_overseas"]["queried_at"]
    assert app_tools.run("check_url", state, config)["results"]["check_url"]["mode"] == "fixed"  # 있으면 고정 결과


def test_off_mode_never_runs():
    with pytest.raises(RuntimeError):
        T.Tools(mode="off").run("check_url", make_state(EX2["text"]), {})


def test_tool_mode_env(monkeypatch):
    monkeypatch.setattr(T, "load_dotenv", lambda *_: None)
    monkeypatch.setenv("TOOL_MODE", "fixed")
    assert T.tool_mode() == "fixed"
    monkeypatch.setenv("TOOL_MODE", "mock")
    with pytest.raises(ValueError):
        T.tool_mode()


# ── 회사 확인 ────────────────────────────────────────────


BIZ_TEXT = "○○상사 사업자등록번호 123-45-67890 재택 근무"


def nps_routes(base, detail):
    return {
        "getBassInfoSearchV2": Resp({"response": {"body": {"items": {"item": base}}}}),
        "getDetailInfoSearchV2": Resp({"response": {"body": {"items": {"item": detail}}}}),
    }


@pytest.mark.parametrize("code, expected", [("01", "계속"), ("02", "휴업"), ("03", "폐업")])
def test_nts_codes(tmp_path, code, expected):
    routes = {"nts-businessman": Resp({"data": [{"b_no": "1234567890", "b_stt_cd": code}]}),
              **nps_routes([], {})}
    t = tools(tmp_path, routes)
    result, *_ = t.check_company(make_state(BIZ_TEXT, {"company": "○○상사"}), {})
    assert result["국세청"] == expected


def test_nts_not_registered_and_sends_only_digits(tmp_path):
    sent = {}

    def nts(kw):
        sent.update(kw["json"])
        return Resp({"data": [{"b_no": "1234567890", "b_stt_cd": "",
                               "tax_type": "국세청에 등록되지 않은 사업자등록번호입니다."}]})

    t = tools(tmp_path, {"nts-businessman": nts, **nps_routes([], {})})
    result, *_ = t.check_company(make_state(BIZ_TEXT, {"company": "○○상사"}), {})
    assert result["국세청"] == "국세청에 없음" and sent == {"b_no": ["1234567890"]}


@pytest.mark.parametrize("failure", [requests.Timeout("t"), Resp(status=500), Resp(data=None)])
def test_company_failures(tmp_path, failure):
    t = tools(tmp_path, {"nts-businessman": failure, "NpsBplcInfo": failure})
    result, *_ = t.check_company(make_state(BIZ_TEXT, {"company": "○○상사"}), {})
    assert result == {"국세청": "조회 실패", "국민연금": "조회 실패"}


def test_company_without_key(tmp_path):
    t = tools(tmp_path, key="")
    result, *_ = t.check_company(make_state(BIZ_TEXT, {"company": "○○상사"}), {})
    assert result == {"국세청": "조회 실패", "국민연금": "조회 실패"} and t.http.calls == []


def test_company_without_biz_no(tmp_path):
    t = tools(tmp_path, nps_routes([], {}))
    result, *_ = t.check_company(make_state(EX1["text"], EX1["inputs"]), {})
    assert result == {"국세청": "사업자번호 없음", "국민연금": "없음"}
    assert not any("nts" in c for c in t.http.calls)


def test_nps_same_name_only(tmp_path):
    base = [{"seq": 1, "wkplNm": "(주)○○상사", "wkplJnngStcd": "1"},
            {"seq": 2, "wkplNm": "○○상사물류", "wkplJnngStcd": "1"}]
    t = tools(tmp_path, nps_routes(base, {"jnngpCnt": "12", "adptDt": "20190401", "scsnDt": ""}))
    assert t.nps("○○상사") == {"같은이름": 1, "사업장": [{"가입자": 12, "등록": "2019-04", "탈퇴": False}],
                               "조회": "api"}


def test_nps_monthly_rows_are_one_place_and_0001_is_not_withdrawn(tmp_path):
    """실제 응답 모양 (2026-12-05): 같은 사업장이 달마다 한 줄, 탈퇴하지 않은 곳의 탈퇴일은 00010101."""
    one = {"wkplNm": "○○상사", "bzowrRgstNo": "123456****", "wkplRoadNmDtlAddr": "서울 ○○로", "wkplJnngStcd": "1"}
    base = [{**one, "seq": 30, "dataCrtYm": "202610"}, {**one, "seq": 20, "dataCrtYm": "202609"},
            {**one, "seq": 10, "dataCrtYm": "202608"},
            {**one, "seq": 5, "dataCrtYm": "202607", "wkplRoadNmDtlAddr": "부산 ○○로", "wkplJnngStcd": "2"}]
    asked = []

    def detail(kw):
        asked.append(kw["params"]["seq"])
        gone = kw["params"]["seq"] == 5
        return Resp({"response": {"body": {"items": {"item": [
            {"jnngpCnt": 0 if gone else 12, "adptDt": "20190401", "scsnDt": "20260701" if gone else "00010101",
             "wkplJnngStcd": "2" if gone else "1"}]}}}})

    t = tools(tmp_path, {"getBassInfoSearchV2": Resp({"response": {"body": {"totalCount": 4, "items": {"item": base}}}}),
                         "getDetailInfoSearchV2": detail})
    assert t.nps("○○상사") == {"같은이름": 2, "사업장": [{"가입자": 12, "등록": "2019-04", "탈퇴": False},
                                                    {"가입자": 0, "등록": "2019-04", "탈퇴": True}], "조회": "api"}
    assert asked == [30, 5]  # 사업장마다 가장 새 달의 seq
    assert not T.withdrawn("1", "00010101") and T.withdrawn("1", "20260701") and T.withdrawn("2", "")


def test_nps_many_partial_matches_not_none(tmp_path):
    """부분 일치가 받은 줄보다 많고 같은 이름이 없으면 '없음'이 아님 (파일이 없으면 조회 실패). 검색은 15초까지 기다림."""
    seen = {}

    def search(kw):
        seen.update(timeout=kw["timeout"], rows=kw["params"]["numOfRows"])
        return Resp({"response": {"body": {"totalCount": 1673, "items": {"item": [
            {"seq": 1, "wkplNm": "주식회사 이젠테크/상용/평택 ○○상사 공사"}]}}}})

    t = tools(tmp_path, {"getBassInfoSearchV2": search})
    assert t.nps("○○상사") == "조회 실패"
    assert seen == {"timeout": T.NPS_TIMEOUT, "rows": T.NPS_ROWS} and T.NPS_TIMEOUT > T.TIMEOUT
    few = {"getBassInfoSearchV2": Resp({"response": {"body": {"totalCount": 1, "items": {"item": [
        {"seq": 1, "wkplNm": "○○상사물류"}]}}}})}
    assert tools(tmp_path, few).nps("○○상사") == "없음"  # 모두 받았는데 같은 이름이 없음
    state = make_state(EX1["text"], EX1["inputs"])
    state["started_at"] = __import__("time").monotonic() - 35  # 40초 한도에서 5초 남음
    t = tools(tmp_path, {"getBassInfoSearchV2": search})
    t.check_company(state, {})
    assert seen["timeout"] <= 5.1


def test_nps_file_fallback(tmp_path):
    (tmp_path / "nps").mkdir()
    (tmp_path / "nps" / "nps_202611.csv").write_text(
        "사업장명,사업자등록번호,가입자수,적용일자,사업장가입상태코드 1 등록 2 탈퇴\n"
        "○○상사,123456,5,2020-03-01,1\n다른회사,999999,9,2010-01-01,1\n",
        encoding="utf-8",
    )
    t = tools(tmp_path, {"NpsBplcInfo": requests.Timeout("t")})
    assert t.nps("㈜○○상사") == {"같은이름": 1, "사업장": [{"가입자": 5, "등록": "2020-03", "탈퇴": False}],
                                "조회": "file"}
    assert t.nps("없는상사") == "없음"


@pytest.mark.parametrize("content", [
    "회사,번호\n○○상사,123456\n".encode("utf-8"),  # 다른 파일 (사업장명 열 없음)
    b"\xff\xff\xff\xff",  # utf-8로도 cp949로도 읽히지 않음
])
def test_nps_file_unreadable_is_failure(tmp_path, content):
    """파일을 읽지 못했는데 '없음'(회사 실체 확인 안 됨의 조건)으로 두지 않음."""
    (tmp_path / "nps").mkdir()
    (tmp_path / "nps" / "nps_202611.csv").write_bytes(content)
    t = tools(tmp_path, {"NpsBplcInfo": requests.Timeout("t")})
    assert t.nps("○○상사") == "조회 실패"


# ── 링크 확인 ────────────────────────────────────────────


def kisa_file(tmp_path, *urls):
    d = tmp_path / "kisa_phishing_url"
    d.mkdir(exist_ok=True)
    (d / "kisa.csv").write_text("﻿날짜,홈페이지주소\n" + "".join(f"2024-01-01,{u}\n" for u in urls),
                                encoding="utf-8")


def rdap_file(tmp_path):
    d = tmp_path / "rdap"
    d.mkdir(exist_ok=True)
    (d / "dns.json").write_text(json.dumps({"services": [
        [["com"], ["https://rdap.verisign.com/com/v1/"]],
        [["kr"], ["https://rdap.nic.or.kr/"]],
    ]}), encoding="utf-8")


def rdap(day):
    return Resp({"events": [{"eventAction": "registration", "eventDate": f"{day}T01:02:03Z"}]})


def test_check_url_new_domain(tmp_path):
    kisa_file(tmp_path, "http://other.com")
    rdap_file(tmp_path)
    t = tools(tmp_path, {"rdap.verisign.com/com/v1/domain/oo-recruit-hr.com": rdap("2026-11-26")})
    result, sources, *_ = t.check_url(make_state(EX2["text"]), {})
    assert result == EX2["fixed_results"]["check_url"]
    assert any(s["name"] == "RDAP" for s in sources)


def test_check_url_kisa_and_short_link(tmp_path):
    kisa_file(tmp_path, "https://bit.ly/AbC1/")
    rdap_file(tmp_path)
    t = tools(tmp_path)
    result, *_ = t.check_url(make_state("지원 http://www.bit.ly/AbC1 바로가기"), {})
    assert result["[링크1]"] == {"도메인": "bit.ly", "종류": "짧은 주소", "KISA": "적중",
                                "등록일": "따지지 않음", "등록일수": None}
    assert t.http.calls == []  # 짧은 주소는 RDAP를 부르지 않음


def test_check_url_unknown_tld_and_failures(tmp_path):
    kisa_file(tmp_path)
    rdap_file(tmp_path)
    t = tools(tmp_path, {"rdap.verisign.com": requests.Timeout("t")})
    result, *_ = t.check_url(make_state("지원 https://job.example.io/a 와 https://oo-job.com"), {})
    assert result["[링크1]"]["등록일"] == "모름"  # .io는 RDAP 서버 없음
    assert result["[링크2]"]["등록일"] == "조회 실패"


def test_check_url_korean_domain(tmp_path):
    # 한글 도메인은 IDNA 'xn--…' 꼴로 목록·서버에 물음 (전에는 '한국'을 목록에서 못 찾아 조회 없이 '모름')
    (tmp_path / "rdap").mkdir()
    (tmp_path / "rdap" / "dns.json").write_text(json.dumps({"services": [
        [["kr", "xn--3e0b707e"], ["https://rdap.nic.or.kr/"]]]}), encoding="utf-8")
    t = tools(tmp_path, {"rdap.nic.or.kr/domain/xn--2e0bn59bnoa66e.xn--3e0b707e": rdap("2026-12-01")})
    result, *_ = t.check_url(make_state("지원은 구인지원.한국/apply 에서"), {})
    assert result["[링크1]"]["도메인"] == "구인지원.한국"  # 화면 값은 그대로
    assert result["[링크1]"]["등록일"] == "2026-12-01" and result["[링크1]"]["등록일수"] == 4
    assert T.ascii_domain("Oo-Job.COM.") == "oo-job.com"
    assert T.ascii_domain("evil-apply.com good.com") == "" and T.ascii_domain("a..com") == ""


def test_check_url_invalid_registration_date(tmp_path):
    # 모양만 맞고 없는 날짜는 조회 실패 (전에는 date.fromisoformat이 확인 전체를 멈췄음)
    kisa_file(tmp_path)
    rdap_file(tmp_path)
    t = tools(tmp_path, {"rdap.verisign.com": rdap("2026-02-30")})
    result, *_ = t.check_url(make_state("지원 https://oo-job.com/a"), {})
    assert result["[링크1]"]["등록일"] == "조회 실패" and result["[링크1]"]["등록일수"] is None
    out, notes = t.check_summary({"회사찾음": "있음", "공식도메인": ["oo-job.com"], "공식공고": "모름", "사기보도": [],
                                  "출처": []}, [{"url": "https://oo-job.com/", "title": ""}])
    assert out["공식도메인"] == [] and len(notes) == 1


def test_check_url_without_kisa_file(tmp_path):
    rdap_file(tmp_path)
    t = tools(tmp_path, {"rdap.verisign.com": rdap("2010-01-01")})
    result, *_ = t.check_url(make_state(EX2["text"]), {})
    assert result["[링크1]"]["KISA"] == "조회 실패" and result["[링크1]"]["등록일수"] > 5000


def test_kisa_host_only_rows_match_links_with_a_path(tmp_path):
    # 목록의 약 44%는 호스트만 적힌 줄 (2026-12-07 서비스 검토: 경로가 붙은 링크는 '없음'이라 '피싱 주소'가 빠졌음)
    kisa_file(tmp_path, "xnr.bad-job.yachts", "http://other.com/a")
    t = tools(tmp_path)
    assert t.kisa_hit("http://xnr.bad-job.yachts/login?id=1") == "적중"
    assert t.kisa_hit("https://www.xnr.bad-job.yachts") == "적중"
    assert t.kisa_hit("http://other.com/b") == "없음"  # 경로까지 적힌 줄은 그 경로만
    assert t.kisa_hit("http://bad-job.yachts/login") == "없음"  # 위 도메인으로 넓히지 않음


def test_kisa_host_rows_skip_short_links_and_shared_hosts(tmp_path):
    # 2026-12-07 전체 검토: 목록의 'https://tinyurl.com'·'http://buly.kr' 줄 때문에 그 서비스의 모든 링크가 '피싱 주소'(강)였음
    from agent.tools import KISA_SHARED_PATHS

    shared = [f"http://go9.co/p{i}" for i in range(KISA_SHARED_PATHS)]
    kisa_file(tmp_path, "https://tinyurl.com", "http://buly.kr", "buly.kr/abc", "go9.co", *shared, "lg-g.ws",
              "http://lg-g.ws/a")
    t = tools(tmp_path)
    assert t.kisa_hit("https://tinyurl.com/job-apply") == "없음"  # 짧은 주소 서비스 (rules/shorteners.txt)
    assert t.kisa_hit("http://buly.kr/zzz") == "없음"
    assert t.kisa_hit("https://buly.kr/abc") == "적중"  # 전체 주소가 맞으면 그대로
    assert t.kisa_hit("http://go9.co/new") == "없음"  # 경로 붙은 줄이 많은 공용 서비스
    assert t.kisa_hit("http://go9.co/p3") == "적중"
    assert t.kisa_hit("http://lg-g.ws/login") == "적중"  # 경로 붙은 줄이 적은 피싱 도메인은 호스트로도


def test_kisa_file_cp949_and_wrong_columns(tmp_path):
    """받을 2024 파일이 cp949여도 읽고, 열 이름이 다르면 모두 '없음'이 아니라 '조회 실패'."""
    d = tmp_path / "kisa_phishing_url"
    d.mkdir()
    (d / "kisa.csv").write_bytes("날짜,홈페이지주소\n2024-01-01,http://bad-job.com/a\n".encode("cp949"))
    assert tools(tmp_path).kisa_hit("http://bad-job.com/a") == "적중"
    (d / "kisa.csv").write_text("날짜,주소\n2024-01-01,http://bad-job.com/a\n", encoding="utf-8")
    assert tools(tmp_path).kisa_hit("http://bad-job.com/a") == "조회 실패"


def test_check_url_uses_original_address_for_kisa(tmp_path):
    kisa_file(tmp_path, "https://oo-recruit-hr.com/apply?id=7")
    rdap_file(tmp_path)
    t = tools(tmp_path, {"rdap.verisign.com": rdap("2026-11-26")})
    result, *_ = t.check_url(make_state(EX2["text"]), {})
    assert result["[링크1]"]["KISA"] == "적중"


# ── 해외 확인 ────────────────────────────────────────────


def mofa(rows):
    return Resp({"response": {"body": {"items": {"item": rows}}}})


def test_check_overseas(tmp_path):
    rows = [{"country_nm": "캄보디아", "alarm_lvl": "2", "region_ty": "일부", "remark": "시하누크빌 주", "written_dt": None},
            {"country_nm": "캄보디아", "alarm_lvl": "3", "region_ty": "일부", "remark": "태국 국경 50km", "written_dt": None}]
    seen = []
    t = tools(tmp_path, {"TravelAlarmService2": lambda kw: seen.append(kw["params"]) or mofa(rows)})
    result, sources, _, notes = t.check_overseas(make_state("캄보디아 고수익 알바", {"country": "캄보디아"}), {})
    assert result == {"국가": "캄보디아", "단계": 3, "범위": "일부", "지역": "태국 국경 50km", "작성일": ""}
    assert seen[0]["cond[country_iso_alp2::EQ]"] == "KH"  # 이름이 아니라 ISO로 조회
    assert sources[0]["url"] == "https://www.0404.go.kr/ntnSafetyInfo/259/detail" and notes == []


def test_check_overseas_no_alert_and_names(tmp_path):
    # 지금 API는 경보가 있는 나라만 줌: 나라를 찾았는데 0줄이면 경보 없음
    seen = []
    t = tools(tmp_path, {"TravelAlarmService2": lambda kw: seen.append(kw["params"]) or mofa([])})
    result, *_ = t.check_overseas(make_state("미국 현지 채용 안내 메일입니다", {"country": "미국"}), {})
    assert result["단계"] == 0 and seen[0]["cond[country_iso_alp2::EQ]"] == "US"  # API 이름은 '미합중국'
    old = Resp({"data": [{"alarm_lvl": 2, "region_ty": "전체", "remark": None, "written_dt": "2024-08-01"}]})
    t = tools(tmp_path, {"TravelAlarmService2": old})  # 예전 모양 (2024)
    result, *_ = t.check_overseas(make_state("해외 고수익 알바 모집", {"country": "Cambodia"}), {})
    assert (result["단계"], result["범위"], result["지역"]) == (2, "전체", "")


def test_check_overseas_unknown_country(tmp_path):
    t = tools(tmp_path, {})
    result, sources, _, notes = t.check_overseas(make_state("해외 고수익 알바 모집", {"country": "아틀란티스"}), {})
    assert result["단계"] == "조회 실패" and "나라 이름을 찾지 못함" in notes[0]
    assert t.http.calls == [] and sources[0]["url"] == "https://www.0404.go.kr"


@pytest.mark.parametrize("route", [requests.Timeout("t"), Resp(status=500),
                                   Resp({"response": {"header": {"resultCode": "30", "resultMsg": "키 오류"}}})])
def test_check_overseas_failures(tmp_path, route):
    t = tools(tmp_path, {"TravelAlarmService2": route})
    result, *_ = t.check_overseas(make_state("해외 고수익 알바 모집", {"country": "캄보디아"}), {})
    assert result["단계"] == "조회 실패"


def worldjob_xml(*names, code="00"):
    items = "".join(f"<ITEM><entNm>{n}</entNm><rctntcSj>공고</rctntcSj></ITEM>" for n in names)
    return Resp(text=f"<WORLDJOB><HEADER><ERR_CD>{code}</ERR_CD></HEADER><BODY>{items}</BODY></WORLDJOB>")


@pytest.mark.parametrize("route, expected, noted", [
    (worldjob_xml("주식회사 한빛글로벌", "한빛글로벌물산"), "있음", False),
    (worldjob_xml("한빛글로벌물산"), "없음", False),  # 부분 일치로 온 다른 회사
    (worldjob_xml(code="99"), "모름", True),
    (requests.ConnectionError("x"), "모름", True),
    (Resp(text="<html>서비스 점검 중"), "모름", True),  # 200인데 XML이 아님 → 검사 전체를 멈추지 않음
    (Resp(text=""), "모름", True),
    (Resp(text="<html><body><p>점검 중</p></body></html>"), "모름", True),  # XML로 읽히는 점검 페이지는 '없음'이 아님
])
def test_worldjob(tmp_path, route, expected, noted):
    t = tools(tmp_path, {"TravelAlarmService2": mofa([]), "worldjob31": route})
    state = make_state("베트남 현지 채용 안내", {"country": "베트남", "company": "(주)한빛글로벌"})
    result, sources, _, notes = t.check_overseas(state, {})
    assert result["월드잡공고"] == expected and bool(notes) == noted
    assert result["단계"] == 0  # 월드잡 실패는 '조회 실패'로 만들지 않음 (선택 기능)
    assert sources[-1]["name"] == "월드잡플러스 해외취업 모집공고"
    if isinstance(route, requests.ConnectionError):
        calls = [c for c in t.http.calls if "worldjob31" in c]
        assert len(calls) == 1 and calls[0].startswith("https://")  # 키가 평문으로 가지 않게 http로 다시 보내지 않음


def test_overseas_names_found_country_and_skips_worldjob_at_home(tmp_path):
    t = tools(tmp_path, {"TravelAlarmService2": mofa([]), "worldjob31": worldjob_xml("한빛글로벌")})
    result, _, _, notes = t.check_overseas(make_state("현지 채용 안내", {"country": "Cambodia", "company": "한빛글로벌"}), {})
    assert result["국가"] == "캄보디아" and "'Cambodia'을(를) 캄보디아(으)로 조회" in notes[0]
    before = len(t.http.calls)
    result, sources, _, _ = t.check_overseas(make_state("서울 근무 안내", {"country": "대한민국", "company": "한빛글로벌"}), {})
    assert "월드잡공고" not in result and t.http.calls[before:] == []  # 국내면 회사 이름을 보내지 않음


def test_worldjob_without_key_is_noted(tmp_path):
    t = tools(tmp_path, {})
    t.key = ""
    assert t.worldjob("(주)한빛글로벌") == ("모름", ["월드잡플러스: 키가 없어 조회하지 않음"])
    assert t.http.calls == []


def test_country_lookup():
    from agent import rules

    assert rules.country("미국")["iso2"] == "US" and rules.country("미합중국")["iso2"] == "US"
    assert rules.country(" cambodia ")["idx_0404"] == "259" and rules.country("터키")["iso2"] == "TR"
    assert rules.country("일본")["idx_0404"] == "183" and rules.country("아틀란티스") is None
    assert rules.country("캄보디아 프놈펜")["iso2"] == "KH" and rules.country("UAE")["iso2"] == "AE"
    assert rules.country("United Arab Emirates")["iso2"] == "AE" and rules.country("IT 회사") is None
    # 낱말로는 한국어 이름만, 둘 이상이면 고르지 않음 (다른 나라의 경보로 조회하지 않게)
    for text in ("Atlanta, Georgia", "New Mexico", "Hong Kong, China", "North Korea", "중국 홍콩"):
        assert rules.country(text) is None, text
    # 한국·국내는 대한민국 (2026-12-07 서비스 검토: '조회 실패'로 '확인 부족'이 되었음). 다른 나라와 함께면 그 나라
    for text in ("한국", "국내", "South Korea", "대한민국 서울"):
        assert rules.country(text)["iso2"] == "KR", text
    assert rules.country("한국 회사, 베트남 근무")["iso2"] == "VN"


def test_overseas_check_for_korea_is_level_zero(tmp_path):
    t = tools(tmp_path, {})
    result, *_ = t.check_overseas(make_state("서울 근무 안내", {"country": "한국"}), {})
    assert result["국가"] == "대한민국" and result["단계"] == 0 and t.http.calls == []


def test_overseas_result_line():
    from agent.privacy import result_line

    def line(r):
        return result_line("check_overseas", {"results": {"check_overseas": {"result": r}}})

    # 국가는 입력 칸의 값일 수 있어 <받은글>로 감쌈 (2026-12-07 세 번째 검토)
    assert line({"국가": "일본", "단계": 0}).endswith("<받은글>일본</받은글> 여행경보 없음")
    assert line({"국가": "캄보디아", "단계": 3, "범위": "일부", "지역": "태국 국경 50km", "월드잡공고": "없음"}).endswith(
        "<받은글>캄보디아</받은글> 여행경보 3단계 (일부: 태국 국경 50km), 월드잡플러스에 같은 회사 공고 없음")


# ── 웹 검색 ──────────────────────────────────────────────


def test_search_web(tmp_path):
    rdap_file(tmp_path)
    t = tools(tmp_path, {"rdap.nic.or.kr/domain/oo.co.kr": rdap("2010-03-01")}, claude=FakeClaude())
    state = make_state(EX2["text"], analysis=EX2["analysis"])
    result, sources, counts, notes = t.search_web(state, {})
    assert result == EX2["search"]
    assert counts == {"claude": 2, "web_search": 1} and notes == []
    assert t.claude.calls == ["search", "summarize"]


def test_search_web_drops_young_or_unlisted_official_domain(tmp_path):
    rdap_file(tmp_path)
    t = tools(tmp_path, {"rdap.nic.or.kr": rdap("2026-10-01")})
    found = [{"url": "https://oo.co.kr/recruit", "title": "채용"}]
    summary = {"회사찾음": "있음", "공식도메인": ["oo.co.kr", "fake-oo.com"], "공식공고": "모름",
               "사기보도": ["https://made-up.example/1"], "출처": ["https://oo.co.kr/recruit"]}
    out, notes = t.check_summary(summary, found)
    assert out["공식도메인"] == [] and out["사기보도"] == [] and out["출처"] == ["https://oo.co.kr/recruit"]
    assert len(notes) == 3


def test_search_web_failure(tmp_path):
    t = tools(tmp_path, claude=FakeClaude(fail=("search",)))
    result, sources, counts, notes = t.search_web(make_state(EX2["text"], analysis=EX2["analysis"]), {})
    assert result["회사찾음"] == "조회 실패" and counts == {"claude": 1, "web_search": 1}
    assert notes == ["웹 검색 실패 (가짜 실패)"]


def test_search_query_has_no_user_text():
    from agent.privacy import search_query

    q = search_query("○○전자", "채용 사칭·정보 탈취")
    assert "○○전자" in q and "링크" not in q and "oo-recruit" not in q


# ── 질문 ─────────────────────────────────────────────────


def test_question_payload():
    q = question_payload("채용 사칭·정보 탈취")
    assert q["qid"] == "q_fake" and q["multi"] is True
    assert q["exclusive"] == ["해당 없음", "모르겠음"]
    assert question_payload("없는 유형")["qid"] == "q_unknown"


def test_parse_answer():
    q = question_payload("채용 사칭·정보 탈취")
    assert parse_answer(EX2["answers"]["q_fake"], q) == (EX2["answers"]["q_fake"], 0.0)
    # 함께 오면 위험 답을 남김 (화면은 answer_problem으로 막음)
    assert parse_answer(["이 회사에 지원한 적 없음", "모르겠음"], q) == (["이 회사에 지원한 적 없음"], 0.0)
    assert parse_answer(["해당 없음", "모르겠음"], q) == (["해당 없음"], 0.0)
    assert answer_problem(["이 회사에 지원한 적 없음", "모르겠음"], q) == "'모르겠음'는 다른 답과 함께 고를 수 없습니다"
    assert answer_problem(["이 회사에 지원한 적 없음"], q) == ""
    assert parse_answer({"buttons": ["없는 버튼"], "waited": 4.5}, q) == ([], 4.5)
    assert parse_answer([], q) == ([], 0.0)
    single = question_payload("선입금")
    assert parse_answer(["예", "예"], single) == (["예"], 0.0)


# ── 실제 조회 (키 필요) ──────────────────────────────────


@pytest.mark.live
def test_live_rdap_and_overseas():
    t = T.Tools(mode="live")
    day, _ = t.registered_on("naver.com")
    assert day == "1997-09-12"
    if not t.key:
        pytest.skip("DATA_GO_KR_KEY 없음")
    result, *_ = t.check_overseas(make_state("캄보디아 고수익 알바", {"country": "캄보디아"}), {})
    assert isinstance(result["단계"], int)
    assert t.nts_status("1248100998") == "계속"
    park = t.nps("국립공원공단")  # 같은 사업장의 달마다 기록이 한 곳으로, 가입 중이면 탈퇴 아님
    assert park["같은이름"] == 1 and park["사업장"][0]["탈퇴"] is False and park["사업장"][0]["가입자"] > 0


@pytest.mark.parametrize("reply, expected", [
    # 오류가 JSON으로 오면 header만 있음. 0건('없음')으로 읽으면 '확인 부족'이 사라짐 (2026-12-06 검토)
    ({"response": {"header": {"resultCode": "01", "resultMsg": "APPLICATION_ERROR"}}}, T.FAILED),
    ({"response": {"header": {"resultCode": "22", "resultMsg": "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR"}}},
     T.FAILED),
    ({"response": {}}, T.FAILED),
    ({"response": {"header": {"resultCode": "03", "resultMsg": "NODATA_ERROR"}}}, "없음"),
    ({"response": {"header": {"resultCode": "00"}, "body": {"totalCount": 0, "items": ""}}}, "없음"),
])
def test_nps_error_reply_is_failure_not_none(tmp_path, reply, expected):
    t = tools(tmp_path, {"getBassInfoSearchV2": Resp(reply)})
    assert t.nps_api("○○상사", "") == expected


def test_public_data_calls_use_https():
    # 공공데이터포털 키 하나로 5개 API를 쓰므로 키가 든 요청은 https로만 (2026-12-06 검토: 국민연금이 http였음)
    assert T.NPS_URL.startswith("https://") and all(u.startswith("https://") for u in T.WORLDJOB_URLS)
    assert T.MOFA_URL.startswith("https://") and T.NTS_URL.startswith("https://")


def test_check_overseas_whole_country_below_top_level(tmp_path):
    # 나라 전체 3단계 + 일부 지역 4단계: 가장 높은 단계는 일부지만 나라 전체가 3단계 (2026-12-06 검토)
    rows = [{"alarm_lvl": "3", "region_ty": "전체", "remark": None, "written_dt": None},
            {"alarm_lvl": "4", "region_ty": "일부", "remark": "국경 지역", "written_dt": None}]
    t = tools(tmp_path, {"TravelAlarmService2": mofa(rows)})
    result, *_ = t.check_overseas(make_state("해외 고수익 알바 모집", {"country": "미얀마"}), {})
    assert (result["단계"], result["범위"], result["전체단계"]) == (4, "일부", 3)
    from agent.privacy import result_line
    assert result_line("check_overseas", {"results": {"check_overseas": {"result": result}}}).endswith(
        "여행경보 4단계 (일부: 국경 지역), 나라 전체 3단계")


# ── 40초 한도와 깨진 답 (2026-12-06 코드 검토) ────────────────


def few_seconds_left(state, left):
    state["started_at"] = __import__("time").monotonic() - (40 - left)
    return state


def test_lookups_wait_only_the_time_left(tmp_path):
    # 국세청·RDAP도 남은 시간까지만 기다림 (전에는 남은 시간과 관계없이 5초씩)
    waited = []

    def answer(out):
        def go(kw):
            waited.append(kw["timeout"])
            return out
        return go

    kisa_file(tmp_path)
    rdap_file(tmp_path)
    t = tools(tmp_path, {"rdap.verisign.com": answer(rdap("2010-01-01"))})
    t.check_url(few_seconds_left(make_state(EX2["text"]), 3), {})
    t = tools(tmp_path, {"nts-businessman": answer(Resp({"data": [{"b_stt_cd": "01"}]})), **nps_routes([], {})})
    t.check_company(few_seconds_left(make_state(BIZ_TEXT, {"company": "○○상사"}), 3), {})
    assert len(waited) == 2 and all(1.0 <= w <= 3.1 for w in waited)
    t = tools(tmp_path, {"rdap.verisign.com": answer(rdap("2010-01-01"))})
    t.check_url(make_state(EX2["text"]), {"time_limit": None})  # 시험은 한도 없음
    assert waited[-1] == T.TIMEOUT


def test_nps_file_skipped_when_time_is_short(tmp_path):
    # 이름 검색이 실패한 뒤 월별 파일(2.6초)을 읽으면 40초를 넘을 수 있어, 남은 시간이 모자라면 읽지 않고 적음
    (tmp_path / "nps").mkdir()
    (tmp_path / "nps" / "nps_202611.csv").write_text(
        "사업장명,사업자등록번호,가입자수,적용일자,사업장가입상태코드 1 등록 2 탈퇴\n○○상사,123456,5,2020-03-01,1\n",
        encoding="utf-8")
    t = tools(tmp_path, {"NpsBplcInfo": requests.Timeout("t")})
    state = make_state("○○상사 채용", {"company": "○○상사"})
    result, _, _, notes = t.check_company(few_seconds_left(state, T.NPS_FILE_SECONDS - 1), {})
    assert result["국민연금"] == "조회 실패" and any("월별 파일은 읽지 않음" in n for n in notes)
    result, _, _, notes = t.check_company(make_state("○○상사 채용", {"company": "○○상사"}), {})
    assert result["국민연금"]["조회"] == "file" and notes == []


def test_broken_replies_are_failures_not_crashes(tmp_path):
    # 모양이 다른 답이나 깨진 파일에 전체 확인이 멈추지 않고 '조회 실패'·'모름'으로
    rdap_file(tmp_path)
    for events in ("x", ["x", 1], [{"eventAction": "registration", "eventDate": 20200101}]):
        t = tools(tmp_path, {"rdap.verisign.com": Resp({"events": events})})
        assert t.registered_on("oo-job.com")[0] == "모름", events
    t = tools(tmp_path, {"nts-businessman": Resp({"data": ["x"]})})
    assert t.nts_status("1234567890") == "조회 실패"
    import csv

    huge = '"' + "a" * 2_000 + '"'  # csv 한 칸의 한도를 넘음 → csv.Error (eval.t3가 한도를 올리므로 시험에서 정함)
    d = tmp_path / "kisa_phishing_url"
    d.mkdir()
    (d / "kisa.csv").write_text(f"날짜,홈페이지주소\n2024-01-01,{huge}\n", encoding="utf-8")
    (tmp_path / "nps").mkdir()
    (tmp_path / "nps" / "nps_202611.csv").write_text(f"사업장명,가입자수\n{huge},1\n", encoding="utf-8")
    limit = csv.field_size_limit(1_000)
    try:
        assert tools(tmp_path).kisa_hit("http://bad-job.com/a") == "조회 실패"
        assert tools(tmp_path).nps_file("○○상사", "") == "조회 실패"
    finally:
        csv.field_size_limit(limit)


def test_lookups_use_masked_company_field(tmp_path):
    # 2026-12-07 검토: 회사 칸의 원래 값(사람 이름·전화번호)이 Claude 웹 검색·국민연금·월드잡으로 나갔음
    def finder(text):
        i = text.find("김민수")
        return [(i, i + 3)] if i >= 0 else []

    m = mask("재택 부업 안내드립니다", {"company": "가나물류 김민수"}, names=finder)
    state = {**m, "inputs": {"links": [], "company": "가나물류 김민수", "biz_no": "", "country": ""}, "analysis": None}
    assert T.company_name(state) == "가나물류"
    phone = make_state("재택 부업 안내드립니다", {"company": "가나물류 02-123-4567"})
    assert T.company_name(phone) == "가나물류"  # 가린 표시도 지움
    sent = []

    class Claude:
        def search(self, query, timeout):
            sent.append(query)
            raise ClaudeFailed("가짜 실패")

    tools(tmp_path, claude=Claude()).search_web(phone, {})
    assert "가나물류" in sent[0] and "123" not in sent[0] and "[전화" not in sent[0]
    analysis_only = make_state("○○상사 채용", analysis={"회사": ["○○상사"]})
    assert T.company_name(analysis_only) == "○○상사"  # 회사 칸이 비면 분석의 회사


def test_rdap_list_refresh_keeps_old_list_on_bad_page(tmp_path, monkeypatch):
    # 2026-12-07 최종 검토: 와이파이 로그인 페이지(200, HTML)가 갖고 있던 RDAP 목록을 덮어썼음
    import os
    import time

    monkeypatch.setattr(T, "RDAP_REFRESH_FAILED", {})
    rdap_file(tmp_path)
    path = tmp_path / "rdap" / "dns.json"
    before = path.read_text(encoding="utf-8")
    old = time.time() - 2 * 86400
    for page in (Resp(text="<html>로그인</html>"), Resp({"없는": "모양"})):
        os.utime(path, (old, old))
        T.RDAP_REFRESH_FAILED.clear()
        t = tools(tmp_path, {"data.iana.org": page})
        assert t.rdap_servers()["com"]  # 갖고 있던 목록을 씀
        assert path.read_text(encoding="utf-8") == before and str(path) in T.RDAP_REFRESH_FAILED
    assert not list(path.parent.glob("*.part"))


def test_rdap_list_refresh_failure_is_remembered(tmp_path, monkeypatch):
    # 2026-12-07 세 번째 검토: IANA 목록 갱신이 실패하면 링크를 확인할 때마다 다시 받느라 시간을 썼음
    import os
    import time

    monkeypatch.setattr(T, "RDAP_REFRESH_FAILED", {})
    rdap_file(tmp_path)
    old = time.time() - 2 * 86400
    os.utime(tmp_path / "rdap" / "dns.json", (old, old))  # 하루가 지난 목록
    t = tools(tmp_path, {"data.iana.org": requests.ConnectionError("down")})
    assert t.rdap_servers()["com"]  # 받지 못하면 갖고 있던 목록을 씀
    assert t.rdap_servers()["com"]
    assert [u for u in t.http.calls if "iana" in u] == [T.IANA_RDAP]  # 두 번째는 다시 받지 않음
    later = tools(tmp_path, {"data.iana.org": requests.ConnectionError("down")})  # 확인마다 새 Tools여도 기억
    later.rdap_servers()
    assert later.http.calls == []
    T.RDAP_REFRESH_FAILED[str(tmp_path / "rdap" / "dns.json")] -= T.RDAP_RETRY_AFTER + 1  # 한 시간 뒤에는 다시 받음
    later.rdap_servers()
    assert later.http.calls == [T.IANA_RDAP]
