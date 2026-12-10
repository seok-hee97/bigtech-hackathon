"""가리기(mask)와 Claude에 보낼 입력 (구현 상세 명세 4장, 7장).

학습 데이터와 서비스가 이 파일의 mask 하나를 씁니다.
Claude에 보내는 입력은 모두 여기서 만듭니다 (원래 값, 번호표, 확률은 넣지 않음).
"""

from __future__ import annotations

import re
from collections import Counter
from functools import cache
from urllib.parse import urlsplit

import tldextract

from agent import rules
from agent.state import CLAUDE_REASON, LOCAL_REASON, PRIVATE_USE, SENDER_TAGS

# ── 도메인 ───────────────────────────────────────────────

_EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)  # 내장 목록만 씀 (네트워크 없음)


@cache
def registered_domain(host: str) -> str:
    """등록 도메인 (예: sub.oo.co.kr → oo.co.kr). 접미사가 없으면 빈 문자열."""
    return _EXTRACT(host.lower()).top_domain_under_public_suffix or ""


def link_kind(host: str) -> str:
    """보통 / 짧은 주소 / 채용 도구 (rules/shorteners.txt, rules/platforms.txt)."""
    domain = registered_domain(host)
    if domain in rules.domains("shorteners"):
        return "짧은 주소"
    if domain in rules.domains("platforms"):
        return "채용 도구"
    return "보통"


def link_label(url: str) -> dict | None:
    """화면에서 링크에 붙이는 이름 (rules/link_labels.csv: 메신저 대화방, 온라인 신청서).
    점수와 Claude 입력에는 쓰지 않음 (2026-12-06 검토: 사기 글의 링크는 대부분 카카오톡 대화방이라 '보통' 링크로만 보였음)."""
    value = url.strip()
    if not re.match(r"(?i)^[a-z][a-z0-9+.-]*://", value):
        value = "http://" + value
    try:
        host, path = url_host(value), urlsplit(value).path
    except ValueError:  # 'http://[abc'처럼 깨진 주소
        return None
    for row in rules.link_labels():
        if (host == row["host"] or host.endswith("." + row["host"])) and path.startswith(row["path"]):
            return row
    return None


def url_host(url: str) -> str:
    """주소의 호스트 (소문자, 앞의 www.만 뺌)."""
    value = url.strip()
    if not re.match(r"(?i)^[a-z][a-z0-9+.-]*://", value):
        value = "http://" + value
    try:
        host = (urlsplit(value).hostname or "").lower()
    except ValueError:  # 'http://[bit.ly/abc'처럼 대괄호가 섞인 주소 (2026-12-07 검토: 받은 글 하나로 확인 전체가 멈췄음)
        try:
            host = (urlsplit(value.replace("[", "").replace("]", "")).hostname or "").lower()
        except ValueError:
            return ""
    return host[4:] if host.startswith("www.") else host


# ── 가리기 규칙 (명세 4.2) ───────────────────────────────

# 앞뒤 경계는 영문·숫자·기호만 봄. '\w'는 한글도 포함해 한글이 붙은 주소('hr@abc.com으로', '메일주소abc@gmail.com')를
# 놓치거나 'kim@oo.co.kr에서'를 'kim@oo.co'까지만 가렸음
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![A-Za-z0-9_-])")

_URL_CHARS = r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]"
# 경로: 한글은 뒤에 경로가 이어질 때만 ("/채용?id=hong12"는 끝까지, "naver.me/xYz12와"의 조사는 뺌)
_URL_PATH = rf"(?:{_URL_CHARS}|[가-힣]+(?=[/?#=&]))*"
URL = re.compile(  # 한글에 붙은 주소 (상담받기http://…), 한글 도메인, 오타 hhttp://
    rf"(?i)(?<![A-Za-z0-9])h?https?://(?:(?:[가-힣a-z0-9-]+\.)+(?:[a-z]{{2,}}|한국)(?::\d{{2,5}})?(?:[/?#]{_URL_PATH})?|{_URL_CHARS}+)"
)
BARE_URL = re.compile(  # 앞의 '.'은 도메인의 일부일 때만 막음 ("...abit.ly/x"는 가림)
    rf"(?i)(?<![A-Za-z0-9@_\-])(?<![A-Za-z0-9._\-]/)(?<![A-Za-z0-9]\.)(?:www\.)?(?:[a-z0-9](?:[a-z0-9-]{{0,61}}[a-z0-9])?\.)+[a-z]{{2,}}"
    rf"(?::\d{{2,5}})?(?:[/?#]{_URL_PATH})?"  # 경로 없이 '?'로 이어진 것도 ('abc.com?id=hong12', 2026-12-06 검토)
)
# 스킴이 깨진 주소('http:/abc.com', 'htps://', 'hxxp://')는 BARE_URL이 호스트부터 가림 (앞의 '/'는 경로 안일 때만 막음).
# 'http://' 없이 쓴 한글 도메인 ("국민채용공고.com/apply?id=hong12", 2026-12-06 검토). BARE_URL은 영문 도메인만이라 빠졌음.
# 한글이 든 이름 칸이 있고 끝이 자주 쓰는 접미사일 때만 (문장의 '…했어요.kr' 같은 우연을 줄임). 낱말 중간에서는
# 시작하지 않으므로 한글에 붙여 쓴 주소("홈페이지국민채용.com")는 그 낱말 전체를 가림
_KO_TLDS = r"(?:co\.kr|or\.kr|go\.kr|ac\.kr|ne\.kr|re\.kr|com|net|org|kr|shop|site|xyz|me|info|biz|io|한국)"
KO_BARE_URL = re.compile(
    rf"(?i)(?<![A-Za-z0-9가-힣@_\-/.])(?=[가-힣a-z0-9.-]*[가-힣])(?:[가-힣a-z0-9](?:[가-힣a-z0-9-]{{0,61}}[가-힣a-z0-9])?\.)+"
    rf"{_KO_TLDS}(?![A-Za-z0-9가-힣-])(?::\d{{2,5}})?(?:[/?#]{_URL_PATH})?"
)
_URL_TAIL = ".,;:!?)]}([{'\""  # 끝에 붙은 문장부호·여는 괄호는 주소가 아님 ("kakao.01(상담")
# 붙어 쓴 주소 나누기: "co.krhttp://", "#1https://", "ID:sft28http://" → 앞에 띄어쓰기
# 오타 'hhttp://'의 둘째 h에서 나누지 않게, 앞 글자가 글 첫머리나 기호 뒤의 h이면 건너뜀
GLUED_URL = re.compile(r"(?i)(?<=[A-Za-z0-9])(?<![^A-Za-z0-9]h)(?<!^h)(h?https?://)")

# 하이픈처럼 쓰는 글자 ('010ㅡ1234ㅡ5678', 줄표 '–'·'—', 전각 '－', 2026-12-07 검토: 필터를 피하려 쓴 모양이 그대로 나갔음).
# 전화만 보던 것을 주민·카드·사업자·계좌·생일 규칙도 봄 (2026-12-07 세 번째 검토: '900101–1234567', '110ㅡ123ㅡ456789'가 그대로 나갔음).
# 번호로 보지 않은 곳('2026–2027년')은 글자를 바꾸지 않음. '~'·'_'는 넣지 않음 ('1800~2400만 원' 같은 범위를 번호로 잘못 봄)
_DASHES = "‐‑‒–—―−－ㅡ"  # '-' 말고 하이픈처럼 쓰는 글자
_D = rf"\-{_DASHES}"  # 글자 묶음 안에 넣는 하이픈들 ('\d' 뒤에서도 범위가 되지 않게 '-'는 '\-'로)
RRN = re.compile(rf"(?<!\d)\d{{6}}\s?[{_D}]\s?[1-8]\d{{6}}(?!\d)")  # 5~8은 외국인등록번호 (2026-12-06 검토)
# 2026-12-06 검토로 더함: 하이픈 없이 쓴 주민번호. 앞 6자리가 날짜(YYMMDD)여야 하고, 띄어 쓴 '900101 1234567'은 그대로,
# 붙여 쓴 13자리는 앞에 '주민'이 있을 때만 (13자리 계좌번호와 헷갈리지 않게)
RRN_LOOSE = re.compile(rf"(?<![\d{_D}])\d{{2}}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?P<sp> {{0,2}})[1-8]\d{{6}}(?![\d{_D}])")
KW_RRN = ("주민", "외국인", "등록번호")
# 점으로 쓴 카드번호 '1234.5678.9012.3456'도 (2026-12-07 세 번째 검토)
CARD = re.compile(rf"(?<!\d)\d{{4}}[{_D}. ]\d{{4}}[{_D}. ]\d{{4}}[{_D}. ]\d{{4}}(?!\d)")
CARD_PLAIN = re.compile(rf"(?<![\d{_D}])\d{{16}}(?![\d{_D}])")  # 붙여 쓴 16자리: 앞에 '카드'가 있거나 Luhn 검사를 통과할 때
BIZ = re.compile(rf"(?<!\d)\d{{3}}[{_D}]\d{{2}}[{_D}]\d{{5}}(?!\d)")
# 띄우거나 점으로 쓴 사업자번호 '123 - 45 - 67890', '123.45.67890', '123 45 67890' (2026-12-06 검토).
# 빈칸으로만 띄운 것은 앞에 '사업자'가 있을 때만
BIZ_LOOSE = re.compile(rf"(?<![\d.{_D}])\d{{3}}(?P<s>\s?[{_D}.]\s?| )\d{{2}}(?P=s)\d{{5}}(?![\d.{_D}])")
TEN_DIGITS = re.compile(rf"(?<![\d{_D}])\d{{10}}(?![\d{_D}])")
ACCOUNT = re.compile(rf"(?<![\d{_D}])\d(?:[\d{_D}]{{8,18}})\d(?![\d{_D}])")
# 빈칸을 둔 하이픈이나 점으로 쓴 계좌 ('110 - 123 - 456789', '110.123.456789'). 계좌 말이 가까울 때만 (account)
ACCOUNT_SEP = re.compile(rf"(?<![\d{_D}.])\d{{2,6}}(?:\s?[{_D}.]\s?\d{{2,8}}){{1,3}}(?![\d{_D}]|\.\d)")
# 띄어 쓴 계좌 '110 123 456789' (2026-12-06). 뒤에 단위가 붙은 숫자('12시까지', '3만원')는 계좌에 넣지 않음
ACCOUNT_SPACED = re.compile(rf"(?<![\d{_D}])\d{{2,6}}(?: \d{{2,8}}){{1,3}}(?![\d{_D}])"
                            r"(?!(?:시|원|만|천|일|명|개|분|%|살|세|년|월|회|번|건|주|배)|\s+(?:시|원|만|천|일|명|개|분|%|살|세|년|월|회|번|건|주|배)(?![가-힣~]))")
# 구분자: '-', '.', 빈칸 하나, 또는 빈칸을 둔 '-'·'.' ('010 - 1234 - 5678'). 지역번호는 괄호도 ('(010)1234-5678', 2026-12-06 검토)
# 하이픈처럼 쓰는 글자도 (위의 _DASHES)
_SEP = rf"(?:\s{{0,2}}[-.·ㆍ{_DASHES}]\s{{0,2}}|\s{{1,2}})?"  # 이중 빈칸, 가운뎃점도
PHONE = re.compile(
    r"(?<![\d+])(?:"
    rf"\+82{_SEP}\(?0?\)?\d{{1,2}}(?:\)\s?|{_SEP})\d{{3,4}}{_SEP}\d{{4}}"
    rf"|82{_SEP}0?1[016789]{_SEP}\d{{3,4}}{_SEP}\d{{4}}"  # '+' 없이 쓴 국가번호 '82-10-1234-5678'
    rf"|(?:\(01[016789]\)\s?|01[016789]{_SEP})\d{{3,4}}{_SEP}\d{{4}}"
    rf"|(?:\(0(?:2|[3-6][1-5])\)\s?|0(?:2|[3-6][1-5])(?:\)|{_SEP}))\d{{3,4}}{_SEP}\d{{4}}"
    rf"|0(?:50\d?|[6-8]0){_SEP}\d{{3,4}}{_SEP}\d{{4}}"  # 0507 같은 안심번호도
    rf"|1[5-8]\d{{2}}{_SEP}\d{{4}}"
    r")(?!\d)"
)
# 다른 나라 번호 '+855 12 345 678', '+1-202-555-0123' (2026-12-06 검토). 숫자가 8~15개일 때만.
# 앞 경계는 영문·숫자만 봄 ('\w'는 한글도 포함해 '연락처+855 12 345 678'을 놓쳤음, EMAIL과 같은 이유)
INTL_PHONE = re.compile(r"(?<![A-Za-z0-9_+])\+(?!82)[1-9]\d{0,2}(?:[-. ]?\(?\d{1,4}\)?){2,5}(?!\d)")
PASSPORT = re.compile(r"(?<![A-Za-z0-9])[MSRODG](?:\d{8}|\d{3}[A-Z]\d{4})(?![A-Za-z0-9])")
DATE = re.compile(
    rf"(?<!\d)(?:(?:\d{{4}}|\d{{2}})\s*[{_D}./년]\s*\d{{1,2}}\s*[{_D}./월]\s*\d{{1,2}}(?:\s*일)?|\d{{8}}|\d{{6}})(?!\d)"
)

_METRO = "서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주"
_ADMIN = (
    rf"(?<![가-힣])(?:(?:{_METRO})(?:특별시|광역시|특별자치시|특별자치도|도|시)?|[가-힣]{{1,8}}(?:시|군|구|읍|면))\s+"
)
_NUM = r"\d{1,5}(?:-\d{1,5})?"
# 번호 끝: 숫자가 이어지거나(300,000) 단위가 붙으면(10분, 20만원) 주소가 아님
_UNITS = r"(?:시간|원|만|천|일|명|개|분|%|살|세|년|월|시|회|번(?!길)|건|주|배|등|위|차|kg|km|m\b)"
# 단위는 숫자에 붙었거나, 띄었으면 낱말 하나일 때만 ('10 분'은 단위, '123 주차'·'123 월~금'·'월요일'은 아님)
_UNIT_WORD = rf"(?:{_UNITS}|\s+{_UNITS}(?![가-힣~]))"
_UNIT_AFTER = rf"(?!\d|[,.]\d|가(?![가-힣]))(?!{_UNIT_WORD})"
_BUILDING = r"(?:\s*,?\s*\d{1,4}\s*(?:층|호))*"
ADDRESS = re.compile(
    "|".join(
        [
            # 도로명: (시·구 …) + …로/길 + 번호
            rf"(?:{_ADMIN}){{1,4}}[가-힣0-9·]{{1,15}}(?:대로|로|길)\s*{_NUM}(?:\s*번길\s*{_NUM})?{_UNIT_AFTER}{_BUILDING}",
            # 도로명만: 테헤란로 123 (조사 '으로'는 뺌)
            rf"(?<![가-힣])[가-힣0-9]{{1,12}}(?<!으)(?:대로|로|길)\s+{_NUM}(?:\s*번길\s*{_NUM})?{_UNIT_AFTER}{_BUILDING}",
            # 지번: (시·구 …) + …동/리/가 + 번지
            rf"(?:{_ADMIN}){{1,4}}[가-힣0-9]{{1,10}}(?:동|리|(?<=\d)가)\s*{_NUM}\s*(?:번지)?{_UNIT_AFTER}",
            rf"(?<![가-힣])[가-힣]{{1,10}}(?:동|리)\s*{_NUM}\s*번지",
        ]
    )
)

_MESSENGER_KW = (
    # 영문 카카오는 대소문자를 가리지 않음 (2026-12-06 코드 검토: 'KAkao:q512'가 가려지지 않았음)
    r"(?:카카오\s?톡|카\s?톡|(?<![가-힣])톡(?=\s*[:：=(→☞▶▷➡]|\s+[A-Za-z0-9@])|(?<![A-Za-z])(?i:kaka(?:o(?:talk)?)?(?![A-Za-z])|katok)|텔레그램|텔레|(?<![가-힣])라인"
    r"|오픈채팅|위챗|왓츠앱|(?<![A-Za-z])(?:ID|id|Id)|아이디"
    # 영어로 쓴 메신저 이름 'Telegram: hr_job77', 'LINE: abc_123' (2026-12-06 검토)
    r"|(?<![A-Za-z])(?:[Tt]elegram|TELEGRAM|LINE|Line|[Ww]hats[Aa]pp|WHATSAPP|[Ww]e[Cc]hat|WECHAT)(?![A-Za-z])"
    r"|카[?？*](?=\s*[:：]))"  # '카?:gh43'처럼 낱말을 가린 것은 ':'가 뒤에 올 때만
)
# 메신저 말과 ID 사이: '-', ':', '=', 여는 괄호·화살표·따옴표 ('카카오톡 (ksm1234)', '카톡☞abc123', 'ID = abc321')
_MSG_SEP = r"\s*-?\s*[:：=]?\s*[\[(（→☞▶▷➡'\"「『【]?\s*"
MESSENGER = re.compile(
    rf"(?P<kw>{_MESSENGER_KW}(?:\s*(?:ID|id|아이디))?(?:\s*(?:친구\s?추가|친추|추가|검색|문의))?{_MSG_SEP})"
    rf"(?P<id>@?[A-Za-z0-9][A-Za-z0-9_.\-]{{2,31}})"
)
# '카톡 아이디는 job_kr77', '카톡 ID는 abc123': 키워드 뒤에 조사가 붙은 것 (2026-12-06 검토로 더함)
# '카톡으로 hr_kim77 추가', '텔레그램으로 hr_job77'도 (2026-12-06 검토). '으로·로' 뒤는 영문자가 든 것만 ('카톡으로 100만원')
MESSENGER_PARTICLE = re.compile(
    rf"(?P<kw>{_MESSENGER_KW}(?:\s*(?:ID|id|아이디))?(?:\s*(?:친구\s?추가|친추))?"
    rf"(?:(?:은|는|이|가)|(?:으로|로)(?=\s*[:：]?\s*@?[A-Za-z0-9_.\-]*[A-Za-z]))\s*[:：]?\s*)"
    rf"(?P<id>@?[A-Za-z0-9][A-Za-z0-9_.\-]{{2,31}})"
)
# 주소 모양의 메신저 아이디 ('카톡 아이디 minsu.kim'): 바로 앞이 메신저 말이면 링크로 보지 않음 (2026-12-06 검토)
MESSENGER_BEFORE = re.compile(
    rf"{_MESSENGER_KW}(?:\s*(?:ID|id|아이디))?(?:\s*(?:친구\s?추가|친추|추가|검색))?(?:은|는|이|가|으로|로)?"
    rf"{_MSG_SEP}@?$"
)
AT_ID = re.compile(r"(?<![A-Za-z0-9_.])@[A-Za-z][A-Za-z0-9_]{2,31}")

TITLES = ("과장", "대리", "팀장", "실장", "부장", "차장", "이사", "대표", "매니저", "주임", "사원", "담당자", "님", "씨")
NAME = re.compile(
    rf"(?<![가-힣])(?P<open>[\[(【]?)(?P<name>[가-힣]{{2,4}})(?P<close>[\])】]?)(?P<sp>\s?)(?P<title>{'|'.join(TITLES)})"
    r"(?!번호|전화|메일|이메일|홈페이지|사이트|점|관)"
)
# 직함·담당 뒤에 ':'로 적은 이름: '담당자 : 이소연', '매니저: 채연카톡'. 이름 뒤는 한글이 아니거나 카톡·톡·님
_NAME_END = r"(?=[^가-힣]|$|카\s?톡|카카오|톡|님|씨|입니다|이에요|예요|이라고|라고|에게|께서|이고|이며|이|가)"
NAME_AFTER = re.compile(
    rf"(?P<head>(?:담\s?당\s?자?|상담원|상담사|성함|이름|성명|대표자(?:명)?|수령인|{'|'.join(t for t in TITLES if t not in ('님', '씨'))})\s*[:：]\s*)"
    rf"(?P<name>[가-힣]{{2,4}}?){_NAME_END}"
    r"(?P<roman>\s?\((?P<rname>[A-Za-z]+(?: [A-Za-z]+){1,3})\))?"  # 바로 뒤 괄호의 로마자 이름: '(kim Su Yeon)'
)
# 자기소개의 이름: '인사팀 김서연입니다', '원장 이민정입니다', '저는 김서연이에요' (2026-12-06 검토).
# 앞이 직함·팀·'저는'이거나 글 첫머리·인사 뒤일 때만, 성씨로 시작하는 3글자
NAME_INTRO = re.compile(
    rf"(?P<head>(?:^|(?:안녕하세요|안녕하십니까|반갑습니다)[.,!~]?\s*|(?:저는|제 이름은|[가-힣]*팀|원장|점장|센터장|소장|사장|"
    rf"{'|'.join(t for t in TITLES if t not in ('님', '씨'))})\s+))"
    r"(?P<name>[가-힣]{3})(?=입니다|이에요|예요|이라고|라고)"
)
# 빈칸 뒤 '씨'로 부르는 이름: '수진 씨' (성 없이 이름만, 2026-12-06 검토)
NAME_SSI = re.compile(r"(?<![가-힣])(?P<name>[가-힣]{2})(?= 씨(?![가-힣]))")
# '예금주 김철수', '예금주명: 김철수' (2026-12-06 검토로 더함. 계좌 주인의 이름은 ':' 없이도 씀)
HOLDER = re.compile(rf"(?P<head>예금주(?:명)?\s*[:：]?\s*)(?P<name>[가-힣]{{2,4}}?){_NAME_END}")
NOT_NAME_AFTER = {"미정", "없음", "공석", "문의", "상담", "연락", "전화", "별도", "추후", "직접", "대기", "카톡", "본인"}
# 이름은 흔한 성씨로 시작하는 것만 가림 (다이소 매니저, 쿠팡 대표처럼 회사 이름을 가리지 않게)
SURNAMES = set(
    "김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천방공현함변염"
    "여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예경봉사부가복태목형피두감음빈동온호범좌팽승간상갈단견당화창"
)
NOT_NAMES = {
    "고객", "회원", "지원자", "구직자", "담당자", "담당", "여러분", "사장", "선생", "학생", "기사", "본인",
    "상담", "관리자", "직원", "알바", "근무자", "신청자", "합격자", "면접자", "부모", "친구", "손님", "사모",
    "강사", "교수", "의사", "원장", "소장", "점장", "센터장", "인사", "채용", "모집", "포장", "아가", "작가",
    "대표", "고객센터", "어르신", "환자", "보호자", "기업", "업체", "협력", "파트너", "신입", "정규직", "계약직",
    "경력", "일반", "현장", "사무", "영업", "생산", "물류", "배송", "판매", "정식", "공동", "우수", "모든", "업무",
    "상담원", "온라인", "광고", "공지", "안내", "알림", "긴급", "필독", "급구", "구인", "구직", *TITLES,
    "이마트", "신세계", "현대", "한화", "한진", "기아", "동원", "오뚜기", "하이마트", "한샘", "대한",
    # 직함과 같은 말 앞에 오는 흔한 말 ('주말 이사 보조', 2026-12-06 검토)
    "주말", "주중", "평일", "오전", "오후", "야간", "주간", "당일", "내일", "오늘", "매일", "원룸", "가정", "사무실",
    # 직함·담당자 앞의 부서·업무 이름 ('쇼핑몰 주문 담당자', '홍보 팀장'), 지역 이름
    "주문", "정산", "상품", "반품", "구매", "전산", "홍보", "기획", "마케팅", "경리", "지원", "경영", "노무", "총무", "회계",
    "재무", "법무", "교육", "운영", "관리", "기술", "전화", "문자", "오픈", "조장", "반장", "정직", "우대", "성실",
    # 공고 글의 흔한 말 ('기간제사원', '진료과장', '매니저 : 직무 관련', '상담사: 해당 전문')
    "기간제", "진료", "직무", "해당", "방법",
    *_METRO.split("|"),
}
NOT_NAME_ENDINGS = ("팀", "부", "과", "실", "센터", "본부", "지점", "회사", "업체", "기관", "은행", "청", "처", "국", "담당",
                    "요", "다", "까", "죠",  # 문장 끝: '연락 주세요 담당자'
                    # 회사 이름 끝 ('가나물류 대표', '한솔전자 과장', 2026-12-07 세 번째 검토: 성씨로 시작하는 회사 이름을 사람 이름으로 가렸음)
                    "산업", "상사", "물류", "전자", "건설", "기업", "유통", "무역", "식품", "테크", "개발")
NOT_NAME_WORDS = {"날씨", "솜씨", "맵씨", "글씨", "말씨", "마음씨", "불씨", "아가씨", "아저씨",
                  "주차장", "심사원", "조사원", "회사원", "검사원", "감사원"}  # '지하주차장', '인증심사원'
# 네 글자 이름은 두 글자 성씨로 시작할 때만 ('차량분야 소장', '안전보건팀장', '창업보육매니저'는 이름이 아님)
COMPOUND_SURNAMES = ("남궁", "황보", "제갈", "선우", "독고", "사공", "서문", "동방")


def _name_len_ok(value: str) -> bool:
    return len(value) < 4 or value[:2] in COMPOUND_SURNAMES
# 로컬 이름 인식이 찾은 곳은 낱말 하나일 때만 가림 (2026-12-06 검토): 앞은 글 첫머리나 한글·영문·숫자가 아닌 글자,
# 뒤는 그런 글자이거나 호칭·조사. 모델이 회사·가게 이름의 조각('누리테크'의 '누리', '고수익'의 '고수')을 이름으로
# 보는 일이 있어, 낱말 중간에서 시작하거나 다른 글자가 바로 이어지면 가리지 않음
NER_TAILS = tuple(sorted({*TITLES, "담당", "이", "가", "은", "는", "을", "를", "의", "에게", "께", "한테", "랑", "와", "과",
                          "으로", "로", "도", "만", "야", "아", "입니다", "이고", "이에요", "예요", "이라고", "라고", "하고"},
                         key=len, reverse=True))
_WORD_CHAR = re.compile(r"[가-힣A-Za-z0-9]")
_NER_REST = re.compile(r"[가-힣A-Za-z0-9]*")
# 이름 뒤의 남은 낱말이 호칭·조사로만 되어 있어야 함 ('서윤님이', '대리가'는 됨, '한결로지스'의 '로지스'는 안 됨)
_NER_TAIL_RUN = re.compile("(?:" + "|".join(map(re.escape, NER_TAILS)) + ")+")

KW_BIZ = ("사업자",)
KW_ACCOUNT = ("계좌", "통장", "입금", "송금", "이체", "은행", "뱅크", "국민", "신한", "우리", "하나", "농협", "기업", "새마을", "우체국",
              "수협", "신협", "산업", "씨티", "SC제일", "케이뱅크", "토스",
              "카뱅", "NH", "KB", "IBK", "SC", "KEB", "BNK", "DGB")  # 줄임말·영문 은행 이름 (2026-12-06 검토)
KW_ACCOUNT_STRONG = ("계좌", "통장", "은행", "뱅크", "카뱅")  # 전화번호 모양이어도 계좌로 보는 말
KW_ACCOUNT_AFTER = ("예금주", "계좌", "통장", "은행", "뱅크", "카뱅", "입금",
                    "신한", "국민", "농협", "우리", "하나", "기업", "카카오", "토스", "새마을", "우체국", "수협", "신협")  # '… 신한 홍길동'  # 번호 뒤에 오는 말: '3333012345678 예금주 김철수' (2026-12-06)
KW_ACCOUNT_AFTER_STRONG = ("예금주", "계좌", "통장", "은행", "뱅크", "카뱅")  # '010-…로 입금 문의'는 전화로 둠
KW_CARD = ("카드",)
KW_BIRTH = ("생년월일", "생일", "출생")

LABEL_KINDS = ("이메일", "링크", "주민", "카드", "사업자", "계좌", "전화", "여권", "생일", "주소", "메신저", "이름")
LABEL_NUMBER = re.compile(rf"\[({'|'.join(LABEL_KINDS)})(\d+)(?:: [^\]]*)?\]")  # _Masker.skip_numbers
_BASE = 0xE000  # 바꾼 자리는 사용 영역 문자 하나로 두었다가 끝에 표시로 바꿈 (다음 규칙이 건드리지 않게)
# PRIVATE_USE(state): 사용자 글에 든 같은 영역 문자는 먼저 지움


def _near(text: str, start: int, words, window: int = 15) -> bool:
    before = text[max(0, start - window):start]
    return any(w in before for w in words)


def _near_after(text: str, end: int, words, window: int = 10) -> bool:
    return any(w in text[end:end + window] for w in words)


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _phone_key(value: str) -> str:
    digits = _digits(value)
    if re.match(r"\+?82", value.strip()):
        digits = "0" + digits[2:].lstrip("0")
    return digits


def ner_name_ok(view: str, start: int, end: int, company: str = "") -> bool:
    """로컬 이름 인식이 찾은 곳을 가릴지: 한글 2~4자, 낱말 하나 (NER_TAILS), 흔한 말·회사 이름이 아님."""
    value = view[start:end]
    if not re.fullmatch(r"[가-힣]{2,4}", value) or value in NOT_NAMES:
        return False
    if company and (value in company or (len(company) >= 2 and company in value)):  # '박' 한 글자 회사가 모든 '박○○'을 풀지 않게
        return False
    if start > 0 and _WORD_CHAR.match(view[start - 1]):
        return False
    rest = _NER_REST.match(view, end).group()
    return not rest or bool(_NER_TAIL_RUN.fullmatch(rest))


class _Masker:
    def __init__(self):
        self.shown: list[str] = []  # 자리 문자 → 화면에 보일 표시
        self.redaction_map: dict[str, str] = {}
        self._seen: dict[tuple[str, str], str] = {}
        self._count: Counter = Counter()

    def label(self, kind: str, key: str, original: str) -> str:
        """같은 값은 같은 표시. 표시 이름 (예: [전화1])을 돌려줌."""
        name = self._seen.get((kind, key))
        if name is None:
            self._count[kind] += 1
            name = f"[{kind}{self._count[kind]}]"
            self._seen[(kind, key)] = name
            self.redaction_map[name] = original
        return name

    def skip_numbers(self, text: str) -> None:
        """글·입력에 이미 든 표시 모양('[전화1]', '[링크1: bank.com]')의 번호 다음부터 새 표시를 붙임 (2026-12-07 세 번째 검토:
        같은 번호를 다른 값에 붙여, 화면이 글의 '[전화1]' 자리에 다른 번호를 되살리고 조사가 글에 적힌 가짜 호스트를
        '[링크1]'의 호스트로 볼 수 있었음). 글은 바꾸지 않음: 시험·학습 글은 이미 가린 글이라 표시가 들어 있음."""
        for found in LABEL_NUMBER.finditer(text):
            self._count[found.group(1)] = max(self._count[found.group(1)], int(found.group(2)))

    def slot(self, shown: str) -> str:
        self.shown.append(shown)
        return chr(_BASE + len(self.shown) - 1)

    def put(self, kind: str, key: str, original: str) -> str:
        return self.slot(self.label(kind, key, original))

    def put_link(self, url: str) -> str:
        host = url_host(url)
        rest = re.sub(r"(?i)^[a-z][a-z0-9+.-]*://", "", url.strip())
        rest = rest[len(re.split(r"[/?#]", rest, maxsplit=1)[0]):].rstrip("/")  # 경로·물음표 뒤는 대소문자를 그대로 (짧은 주소)
        name = self.label("링크", host + rest, url)
        return self.slot(f"{name[:-1]}: {host}]")

    def render(self, text: str) -> str:
        return re.sub(r"[-]", lambda m: self.shown[ord(m.group()) - _BASE], text)

    # ── 규칙 ──

    def links(self, text: str) -> str:
        def scheme(m):
            url = m.group().rstrip(_URL_TAIL)
            return self.put_link(url) + m.group()[len(url):]

        def bare(m):
            url = m.group().rstrip(_URL_TAIL)
            host = url_host(url)
            if not registered_domain(host):
                return m.group()
            if "/" not in url and not url.lower().startswith("www.") and \
                    MESSENGER_BEFORE.search(m.string[max(0, m.start() - 30):m.start()]):
                return m.group()  # '카톡 아이디 minsu.kim'은 메신저 규칙이 가림
            return self.put_link(url) + m.group()[len(url):]

        text = GLUED_URL.sub(r" \1", text)
        return BARE_URL.sub(bare, KO_BARE_URL.sub(bare, URL.sub(scheme, text)))

    def numbers(self, text: str) -> str:
        text = RRN.sub(lambda m: self.put("주민", _digits(m.group()), _digits(m.group())), text)
        text = RRN_LOOSE.sub(
            lambda m: self.put("주민", _digits(m.group()), _digits(m.group()))
            if m.group("sp") or _near(text, m.start(), KW_RRN) else m.group(),
            text,
        )
        text = CARD.sub(lambda m: self.put("카드", _digits(m.group()), _digits(m.group())), text)
        text = CARD_PLAIN.sub(
            lambda m: self.put("카드", m.group(), m.group())
            if _near(text, m.start(), KW_CARD) or _luhn(m.group()) else m.group(),
            text,
        )
        text = BIZ.sub(lambda m: self.put("사업자", _digits(m.group()), _digits(m.group())), text)
        text = BIZ_LOOSE.sub(
            lambda m: self.put("사업자", _digits(m.group()), _digits(m.group()))
            if m.group("s").strip() or _near(text, m.start(), KW_BIZ) else m.group(),
            text,
        )
        # 계좌를 뜻하는 말이 가까우면 계좌 규칙에 넘김 ('사업자 통장 1234567890', 2026-12-07 세 번째 검토: [사업자]로 잘못 적었음)
        text = TEN_DIGITS.sub(
            lambda m: self.put("사업자", m.group(), m.group())
            if _near(text, m.start(), KW_BIZ) and not _near(text, m.start(), KW_ACCOUNT_STRONG) else m.group(),
            text,
        )

        def account(m):
            digits = _digits(m.group())
            after = _near_after(text, m.end(), KW_ACCOUNT_AFTER)
            if not 10 <= len(digits) <= 14 or not (_near(text, m.start(), KW_ACCOUNT) or after):
                return m.group()
            strong_after = _near_after(text, m.end(), KW_ACCOUNT_AFTER_STRONG)
            if PHONE.fullmatch(m.group()) and not (_near(text, m.start(), KW_ACCOUNT_STRONG) or strong_after):
                return m.group()
            return self.put("계좌", digits, digits)

        text = ACCOUNT.sub(account, text)
        text = ACCOUNT_SEP.sub(account, text)
        text = ACCOUNT_SPACED.sub(account, text)
        text = PHONE.sub(lambda m: self.put("전화", _phone_key(m.group()), _phone_key(m.group())), text)
        text = INTL_PHONE.sub(
            lambda m: self.put("전화", "+" + _digits(m.group()), m.group().strip())
            if 8 <= len(_digits(m.group())) <= 15 else m.group(),
            text,
        )
        text = PASSPORT.sub(lambda m: self.put("여권", m.group(), m.group()), text)
        text = DATE.sub(
            lambda m: self.put("생일", _digits(m.group()), m.group().strip())
            if _near(text, m.start(), KW_BIRTH)
            else m.group(),
            text,
        )
        return text

    def repeats(self, text: str, company: str = "") -> str:
        """가린 메신저 ID·이름이 글의 다른 곳에 또 나오면 같은 표시로 (키워드 옆에만 있던 규칙이라 두 번째는 그대로 나갔음).
        ID는 영문·숫자 경계, 이름은 세 글자 이상의 낱말 하나 (뒤는 호칭·조사만, ner_name_ok)."""
        for name, original in list(self.redaction_map.items()):
            if name.startswith("[메신저"):
                value = original.lstrip("@")
                text = re.sub(rf"(?i)(?<![A-Za-z0-9_.@])@?{re.escape(value)}(?![A-Za-z0-9_])",
                              lambda m, v=value: self.put("메신저", v.lower(), m.group()), text)
            elif name.startswith("[이름") and re.fullmatch(r"[가-힣]{3,4}", original):  # 두 글자는 흔한 말일 수 있어 안 퍼뜨림
                view = PRIVATE_USE.sub(" ", text)
                spans = [m.span() for m in re.finditer(re.escape(original), view)
                         if ner_name_ok(view, m.start(), m.end(), company)]
                for start, end in reversed(spans):
                    text = text[:start] + self.put("이름", original, original) + text[end:]
        return text

    def ner_names(self, text: str, find, company: str = "") -> str:
        """규칙 뒤에 남은 이름을 로컬 이름 인식으로 가림. 이미 가린 자리는 빈칸으로 바꿔 모델에 보임 (위치가 같게)."""
        view = PRIVATE_USE.sub(" ", text)
        spans: list[tuple[int, int]] = []
        for start, end in sorted(set(find(view))):
            while start < end and view[start].isspace():
                start += 1
            while end > start and view[end - 1].isspace():
                end -= 1
            if ner_name_ok(view, start, end, company) and not (spans and start < spans[-1][1]):
                spans.append((start, end))
        out, last = [], 0
        for start, end in spans:  # 앞에서부터 번호를 붙임 ([이름1]이 먼저 나온 이름)
            out += [text[last:start], self.put("이름", text[start:end], text[start:end])]
            last = end
        return "".join(out) + text[last:]

    def words(self, text: str, company: str = "") -> str:
        text = ADDRESS.sub(lambda m: self.put("주소", " ".join(m.group().split()), m.group().strip()), text)

        def messenger(m):
            value = m.group("id").rstrip(".-")
            rest = m.group("id")[len(value):]
            return m.group("kw") + self.put("메신저", value.lstrip("@").lower(), value) + rest

        text = MESSENGER.sub(messenger, text)
        text = MESSENGER_PARTICLE.sub(messenger, text)
        text = AT_ID.sub(lambda m: self.put("메신저", m.group()[1:].lower(), m.group()), text)

        def name(m):
            value, title = m.group("name"), m.group("title")
            if (
                value[0] not in SURNAMES
                or not _name_len_ok(value)
                or value in NOT_NAMES
                or (company and value in company)
                or value.endswith(NOT_NAME_ENDINGS)
                or (value[-1] + title) in NOT_NAME_WORDS
                or (value[-2:] + title) in NOT_NAME_WORDS
            ):
                return m.group()
            open_, close = m.group("open"), m.group("close")
            if open_ and close:  # "[김소율] 매니저" → "[이름1] 매니저"
                open_ = close = ""
            return open_ + self.put("이름", value, value) + close + m.group("sp") + title

        def name_after(m):
            value = m.group("name")
            if (
                not (value[0] in SURNAMES or len(value) == 2)
                or not _name_len_ok(value)
                or value in NOT_NAMES
                or value in NOT_NAME_AFTER
                or (company and value in company)
                or value.endswith(NOT_NAME_ENDINGS)
            ):
                return m.group()
            out = m.group("head") + self.put("이름", value, value)
            if m.group("rname"):
                roman = m.group("rname")
                out += m.group("roman").replace(f"({roman})", f"({self.put('이름', roman.lower(), roman)})")
            return out

        def holder(m):
            value = m.group("name")
            if (value[0] not in SURNAMES or not _name_len_ok(value) or value in NOT_NAMES or value in NOT_NAME_AFTER
                    or (company and value in company)):
                return m.group()
            return m.group("head") + self.put("이름", value, value)

        def intro(m):
            value = m.group("name")
            if (value[0] not in SURNAMES or value in NOT_NAMES or (company and value in company)
                    or value.endswith(NOT_NAME_ENDINGS) or value.endswith(("사", "생", "부", "자"))):  # 간호사, 대학생
                return m.group()
            return m.group("head") + self.put("이름", value, value)

        def ssi(m):
            value = m.group("name")
            if value in NOT_NAMES or (value + "씨") in NOT_NAME_WORDS or value[-1:] + "씨" in NOT_NAME_WORDS:
                return m.group()
            return self.put("이름", value, value)

        text = NAME.sub(name, text)
        text = NAME_AFTER.sub(name_after, text)
        text = HOLDER.sub(holder, text)
        text = NAME_INTRO.sub(intro, text)
        return NAME_SSI.sub(ssi, text)


LABEL = re.compile(r"\[([가-힣]+\d+)(?:: [^\]]*)?\]")


def unmask(text: str, redaction_map: dict) -> str:
    """화면에서만 원래 값을 되살림 (기획서 4.2 ⑦). Claude에 보내는 값에는 쓰지 않습니다."""
    return LABEL.sub(lambda m: redaction_map.get(f"[{m.group(1)}]", m.group()), text)


# 한글 조사('의', '이')는 주소에 넣지 않음. 'www.'로 시작하는 것도 (마크다운이 링크로 만들므로).
# 대소문자를 가리지 않고 ('HTTP://', 'WWW.'), 호스트의 한글 낱말('http://사기.한국', 'www.채용안내.com')도 넣음 (2026-12-07 세 번째 검토:
# 마크다운은 대소문자를 가리지 않고 링크로 만들어, 대문자로 쓴 사기 주소를 누를 수 있었음). 한글은 호스트에만,
# 뒤에 '.영문'이나 '.한국'이 올 때만 ('www.abc.com에서'의 '에서'는 넣지 않음)
SCREEN_URL = re.compile(
    r"(?i)(?:https?://|www\.)(?:[a-z0-9\-._~:@!$&'*+,;=%]*?(?:[a-z0-9가-힣\-]+\.)+(?:[a-z]{2,}|한국)(?![a-z0-9]))?"
    r"[a-z0-9\-._~:/?#@!$&'*+,;=%]*"
)
SCREEN_QID = re.compile(r"\bq_[a-z]+\b")


def screen_text(text: str, redaction_map: dict) -> str:
    """화면에 보일 문장 (2026-12-06 화면 검토). Claude 입력과 기록은 그대로 두고 화면에서만 바꿈:
    가린 표시를 되살리고 (Claude가 '[링크1: …]' 대신 '링크1(도메인)'처럼 쓴 것도),
    질문 이름(q_courier)은 질문 문장으로, 주소는 누를 수 없는 코드 글자로 (뒤에 붙은 조사가 주소에 섞이지 않게).
    받은 글과 Claude 문장의 주소는 사기 주소일 수 있어 누르지 않게 함 (2026-12-06 코드 검토). 공식 출처 링크는 따로 보임."""
    shown = unmask(text, redaction_map)
    for key, original in redaction_map.items():
        shown = re.sub(rf"(?<![\[\w]){re.escape(key[1:-1])}(?!\d)(?:\s*\(([^)]*)\))?",
                       lambda m, o=original: o if not m.group(1) or m.group(1) in o else f"{o} ({m.group(1)})",
                       shown)
    questions = rules.questions()
    shown = SCREEN_QID.sub(lambda m: f"“{questions[m.group()]['question']}”" if m.group() in questions else m.group(),
                           shown)
    out, end = [], 0
    for m in SCREEN_URL.finditer(shown):
        url = m.group().rstrip(".,;:!?")  # 문장 끝의 마침표는 주소가 아님
        out += [md_plain(shown[end:m.start()]), f"`{url}`"]  # SCREEN_URL에 '`'가 없어 코드가 깨지지 않음
        end = m.start() + len(url)
    return "".join(out) + md_plain(shown[end:])


# 받은 글과 Claude의 문장을 마크다운이 아닌 글자 그대로 (2026-12-06 검토: '10~18시, 월 250~300만원'이 취소선으로 보임,
# '$'는 수식, '*'·'_'는 기울임). 줄 첫머리의 '-', '1.', '#', '>'는 목록·제목·인용이 되지 않게
MD_INLINE = re.compile(r"([\\`*_~$\[\]<>|])")
MD_LINE_START = re.compile(r"(?m)^(\s*)(?:([-+#>])|(\d+)([.)]))")


def md_plain(text: str) -> str:
    text = MD_INLINE.sub(r"\\\1", text)
    return MD_LINE_START.sub(lambda m: m.group(1) + (f"\\{m.group(2)}" if m.group(2) else f"{m.group(3)}\\{m.group(4)}"),
                             text)


def check_links(links: list[str]) -> list[str]:
    """따로 넣은 링크가 주소 모양인지 (도메인 또는 IP). 아니면 ValueError (전화번호 등이 [링크N: …]로 나가지 않게)."""
    import ipaddress

    for link in links:
        if re.search(r"\s", link.strip()):  # 'evil.com good.com'을 주소 하나로 보면 둘 다 조사하지 못함
            raise ValueError(f"링크는 하나씩 넣어 주세요 (쉼표나 줄로 나눔): {link}")
        host = url_host(link)
        try:
            ipaddress.ip_address(host)
            continue
        except ValueError:
            pass
        if not registered_domain(host):
            raise ValueError(f"링크 모양이 아닙니다: {link}")
    return links


def check_biz_no(value: str) -> str:
    """사업자번호 칸: 비었거나 숫자 10자리 (하이픈·빈칸은 둠). 아니면 ValueError (2026-12-07 전체 검토: '없음'·'모름'을 넣으면
    가린 표시가 붙어 '회사 정보 숨김'이 빠졌고, 9자리 오타는 국세청 '조회 실패'로 '확인 부족'이 됐음)."""
    v = re.sub(r"[\s\-]", "", (value or "").translate(FULLWIDTH))
    if v and not re.fullmatch(r"\d{10}", v):
        raise ValueError("사업자번호는 숫자 10자리입니다 (예: 123-45-67890). 모르면 비워 두세요.")
    return value


# 전각 글자 (０１０－１２３４, ｈｒ＠ａｂｃ．ｃｏｍ)와 수학 기호 숫자 (𝟎𝟏𝟎). 규칙이 ASCII만 봐서 그대로 나갔음. NFKC 전체는 한글 자모까지
# 바꾸므로 이 범위만 바꿈
FULLWIDTH = {**{c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)},  # 전각 영문·숫자·기호 전체 (한글은 그대로)
             **{c: ord("0") + (c - 0x1D7CE) % 10 for c in range(0x1D7CE, 0x1D800)}}  # 수학 기호 숫자 𝟎𝟘𝟢𝟬𝟶


def company_people(company: str, names) -> list[str]:
    """회사 칸에서 사람 이름으로 보이는 낱말 (이름 인식이 사람으로 본 한글 2~4자 낱말 하나). 이름 인식이 없으면 없음.
    2026-12-07 검토: 회사 칸에 '○○물류 김민수'처럼 담당자 이름을 넣으면 그 이름이 회사 이름으로 Claude·조회에 갔고,
    본문의 같은 이름도 '회사 이름의 일부'라 가리지 않았음."""
    if names is None or not company:
        return []
    # 한글 덩어리마다 (2026-12-07 서비스 검토: 빈칸으로만 나눠 '가나물류(김민수 과장)'의 '김민수'가 낱말 하나로 보이지 않았음)
    tokens = {m.span(): m.group() for m in re.finditer(r"[가-힣]+", company)}
    out = []
    for start, end in names(company):
        value = tokens.get((start, end))
        # 칸 전체가 낱말 하나이면 흔한 성씨로 시작하는 이름일 때만 (2026-12-07 세 번째 검토: 회사 칸에 담당자 이름만 넣으면 그대로 갔음)
        whole_ok = value != company or (value[:1] in SURNAMES and not value.endswith(NOT_NAME_ENDINGS))
        if value and whole_ok and re.fullmatch(r"[가-힣]{2,4}", value) and value not in NOT_NAMES:
            out.append(value)
    return out


_PERSON_IN_FIELD = rf"(?:\s?(?:{'|'.join(TITLES)}))?(?![가-힣])"
_COMPANY_FORMS = {"주", "주식회사", "유한회사", "합자회사", "재단법인", "사단법인", "학교법인", "사회적협동조합"}


def drop_people(company: str, people: list[str]) -> str:
    """회사 칸에서 사람 이름(과 바로 뒤 호칭)을 빼고, 비게 된 괄호도 뺌: '가나물류(김민수 과장)' → '가나물류'."""
    for person in people:
        company = re.sub(rf"(?<![가-힣]){re.escape(person)}{_PERSON_IN_FIELD}", " ", company)
    company = re.sub(r"[(\[（【]\s*[)\]）】]", " ", company)
    return " ".join(company.split())


def field_people(company: str, masked: bool = False) -> list[str]:
    """회사 칸에서 이름 인식 없이도 사람 이름으로 보는 낱말: 칸을 가려 본 첫 가린 표시 앞에서, 첫 낱말이 아닌 한글 3자 낱말이
    흔한 성씨로 시작하고 회사 이름 끝('팀', '센터' 등)이 아니면 ('가나물류 김민수', '가나물류(김민수)' → ['김민수']).
    masked면 칸 규칙이 이름으로 가린 것('가나물류 김민수 과장'의 '김민수')도 더함: 칸에서는 이미 가려지므로 본문을 가릴 때만 씀."""
    if not company.strip():
        return []
    t = _Masker()
    value = EMAIL.sub(lambda x: t.put("이메일", x.group().lower(), x.group()), company.strip())
    shown = t.render(t.words(t.numbers(t.links(value))))
    first = LABEL.search(shown)
    core = shown[:first.start()] if first else shown
    words = [w for w in re.findall(r"[가-힣]+", core) if w not in _COMPANY_FORMS]
    found = [w for w in words[1:] if len(w) == 3 and w[0] in SURNAMES and w not in NOT_NAMES
             and not w.endswith(NOT_NAME_ENDINGS)]
    if not masked:
        return found
    named = [v for k, v in t.redaction_map.items() if k.startswith("[이름") and re.fullmatch(r"[가-힣]{2,4}", v)]
    return list(dict.fromkeys(found + named))


def company_core(company: str) -> str:
    """본문 가리기의 '회사 이름의 일부' 예외에 쓰는 회사 이름 (2026-12-07 서비스 검토). 전에는 회사 칸 전체라, 칸에 함께 적은
    담당자 이름('가나물류(김민수 과장)', '가나물류 김서연')이 본문에서도 회사 이름의 일부로 보여 가리지 않고 Claude에 갔음.
    ① 회사 칸을 칸과 같은 규칙으로 가려 보고 첫 가린 표시 앞까지만 (`tools.company_name`과 같음). ② 거기서도 첫 낱말이 아닌
    한글 3자 낱말이 흔한 성씨로 시작하고 회사 이름 끝이 아니면 사람 이름으로 보고 뺌 (이름 인식이 없을 때: 시험·학습, 모델을
    불러오지 못한 화면). 회사 칸 자체(조회·Claude에 가는 값)는 바꾸지 않음."""
    if not company.strip():
        return ""
    t = _Masker()
    value = EMAIL.sub(lambda x: t.put("이메일", x.group().lower(), x.group()), company.strip())
    shown = t.render(t.words(t.numbers(t.links(value))))
    first = LABEL.search(shown)
    core = (shown[:first.start()] if first else shown).rstrip("([{（·,:;/- ")
    for person in field_people(company):
        core = re.sub(rf"(?<![가-힣]){re.escape(person)}(?![가-힣])", " ", core)
    return " ".join(core.split())


def lookup_name(value: str) -> str:
    """가린 회사 값에서 조회·웹 검색에 쓸 회사 이름: 첫 가린 표시 앞까지 ('가나물류 [이름1] 과장 카톡 [메신저1]' → '가나물류',
    2026-12-07 세 번째 검토: 표시만 지우면 '가나물류 과장 카톡'으로 조회했음). 앞이 비면 표시만 지운 전체에서 호칭은 뺌
    ('[이름1] 가나물류' → '가나물류', '[이름2] 대표' → 없음. 2026-12-07 서비스 검토: '대표'로 국민연금·월드잡플러스·웹 검색을 했음)."""
    first = LABEL.search(value)
    name = " ".join(value[:first.start()].split()).rstrip("([{（·,:;/- ") if first else ""  # '가나물류 ([링크1: …])'
    return name or " ".join(w for w in LABEL.sub(" ", value).split() if w not in TITLES)


def mask(raw_text: str, inputs: dict | None = None, names=None) -> dict:
    """글과 따로 넣은 입력을 함께 가립니다 (명세 4.1).

    names: 로컬 이름 인식 (글 → [(시작, 끝)], models.name_finder). 서비스만 넘기고, 학습 데이터와 시험은 규칙으로만 가림.

    돌려주는 것: masked_text, masked_inputs, redaction_map, targets
    """
    inputs = {"links": [], "company": "", "biz_no": "", "country": "", **(inputs or {})}
    inputs = {k: [PRIVATE_USE.sub("", x).translate(FULLWIDTH) for x in v] if isinstance(v, list)
              else PRIVATE_USE.sub("", v or "").translate(FULLWIDTH) for k, v in inputs.items()}
    m = _Masker()
    people = company_people(inputs["company"].strip(), names)
    company = drop_people(inputs["company"], people)  # 회사 칸에서 사람 이름을 뺀 것
    # 이름 인식이 없거나 놓쳐도 회사 칸의 '흔한 성씨 3자 낱말'은 사람 이름으로 보고 칸에서 빼고 본문에서도 가림 (2026-12-07 전체
    # 검토: 이름 인식이 꺼지거나 실패하면 '가나물류 김민수'가 그대로 Claude·웹 검색·국민연금·월드잡플러스로 갔음)
    extra = field_people(company)  # 칸에서 뺄 이름
    in_text = field_people(company, masked=True)  # 본문에서도 가릴 이름 (칸 규칙이 가린 이름 포함)
    core = company_core(company)  # 본문의 '회사 이름의 일부' 예외는 칸에서 이름·번호·호칭 앞까지만

    text = SENDER_TAGS.sub("", PRIVATE_USE.sub("", raw_text)).translate(FULLWIDTH)
    m.skip_numbers(" ".join([text, *[x for v in inputs.values() for x in (v if isinstance(v, list) else [v])]]))
    text = EMAIL.sub(lambda x: m.put("이메일", x.group().lower(), x.group()), text)
    text = m.links(text)
    text = m.numbers(text)
    text = m.words(text, core)
    if in_text:
        text = m.ner_names(text, lambda view: [(x.start(), x.end()) for p in in_text
                                               for x in re.finditer(rf"(?<![가-힣]){re.escape(p)}", view)], core)
    if names is not None:
        text = m.ner_names(text, names, core)
    text = m.repeats(text, core)
    text_links = [m.shown[ord(c) - _BASE] for c in PRIVATE_USE.findall(text) if m.shown[ord(c) - _BASE].startswith("[링크")]
    masked_text = m.render(text).strip()

    def field(value: str) -> str:
        """회사·국가 칸: 본문과 같은 규칙(이메일, 링크, 번호, 주소·메신저·직함 이름)으로 가림 (2026-12-07 검토: 두 칸은
        그대로 Claude·조회에 갔음. 2026-12-07 세 번째 검토: 전에는 이메일·번호만 가려 '가나물류 김민수 과장', '카톡 hr_kim77'이 그대로 갔음).
        회사 칸 자신이 회사 이름이라 '회사 이름의 일부' 예외는 두지 않음."""
        value = EMAIL.sub(lambda x: m.put("이메일", x.group().lower(), x.group()), value.strip())
        return m.render(m.words(m.numbers(m.links(value)))).strip()

    # 본문에서 사람 이름으로 가린 낱말은 회사 칸에서도 뺌 (2026-12-07 서비스 검토: 이름 인식이 없으면 '가나물류 김서연'의
    # '김서연'이 본문에서는 가려져도 회사 이름으로 Claude·국민연금·웹 검색에 갔음)
    named = {v for k, v in m.redaction_map.items() if k.startswith("[이름")}
    company = drop_people(company, [w for w in dict.fromkeys(re.findall(r"[가-힣]+", company)) if w in named] + extra)
    link_slots = [m.put_link(link) for link in inputs["links"] if link.strip()]
    biz = inputs["biz_no"].strip()
    biz_slot = m.put("사업자", _digits(biz) or biz, _digits(biz) or biz) if biz else ""
    masked_inputs = {
        "links": [m.render(s) for s in link_slots],
        "company": field(company),
        "biz_no": m.render(biz_slot),
        "country": field(inputs["country"]),
    }

    hosts = {}
    # 조사할 링크는 mask가 붙인 표시에서만 (2026-12-07 세 번째 검토: 가린 글을 글자로 찾아서, 받은 글에 적힌 '[링크1: bank.go.kr]'도
    # 조사 대상이 되고 진짜 링크의 호스트를 가릴 수 있었음)
    for shown in text_links + masked_inputs["links"]:
        name, host = shown[1:-1].split(": ", 1)
        hosts.setdefault(f"[{name}]", host)
    biz_nos = list(dict.fromkeys(k for k in m.redaction_map if k.startswith("[사업자")))
    targets = {
        "companies": [masked_inputs["company"]] if lookup_name(masked_inputs["company"]) else [],  # 조회할 이름이 있을 때만
        "links": list(hosts),
        "hosts": hosts,
        "biz_nos": biz_nos,
        "country": masked_inputs["country"],
    }
    return {
        "masked_text": masked_text,
        "masked_inputs": masked_inputs,
        "redaction_map": dict(m.redaction_map),
        "targets": targets,
    }


def group_key(masked_text: str) -> str:
    """데이터 나누기의 묶음 기준 (부록 B.2): 표시 번호, 숫자, 띄어쓰기를 지움."""
    text = re.sub(r"\[링크\d+: [^\]]*\]", "[링크]", masked_text)
    text = re.sub(r"\[([가-힣]+)\d+\]", r"[\1]", text)
    return re.sub(r"[\d\s]", "", text)


# ── Claude에 보낼 입력 (명세 7장) ─────────────────────────

TAG_OPEN, TAG_CLOSE = "<받은글>", "</받은글>"


# 태그 변형: 빈칸·보이지 않는 글자를 끼우거나 (`< /받 은글 >`), 다른 괄호 (`＜받은글＞`, `〈받은글〉`, `&lt;받은글&gt;`)
_TAG_GAP = r"[\s\u200b-\u200d\u2060\ufeff]*"
TAG_LIKE = re.compile(rf"(?:<|＜|〈|《|‹|&lt;){_TAG_GAP}(?P<close>[/／]?){_TAG_GAP}받{_TAG_GAP}은{_TAG_GAP}글{_TAG_GAP}"
                      r"(?:>|＞|〉|》|›|&gt;)")


def defuse(text: str) -> str:
    """글 안의 <받은글> 태그와 그 변형을 무너뜨려 태그를 빠져나가지 못하게 합니다."""
    return TAG_LIKE.sub(lambda m: "</받은 글>" if m.group("close") else "<받은 글>", text)


def wrap(text: str) -> str:
    return f"{TAG_OPEN}{defuse(text)}{TAG_CLOSE}"


def situation_text(situations: list[dict]) -> str:
    parts = []
    for s in situations:
        extra = s.get("sent") or ([s["reason"]] if s.get("reason") else []) or s.get("handed") or []
        parts.append(f"{s['name']} ({', '.join(extra)})" if extra else s["name"])
    return ", ".join(parts) or "연락만 받음"


def one_line(value: str, limit: int | None = None) -> str:
    """받은 글·입력에서 온 짧은 값을 한 줄로: 태그를 무너뜨리고 줄바꿈을 빈칸으로 (2026-12-07 검토: 값 안의 줄바꿈과
    '</받은글>'로 Claude 입력의 다른 칸을 흉내낼 수 있었음). limit가 있으면 그 글자 수까지."""
    value = " ".join(defuse(value or "").split())
    return value[:limit] if limit else value


def inputs_text(masked_inputs: dict) -> str:
    lines = []
    if masked_inputs.get("links"):
        lines.append("링크: " + ", ".join(one_line(x) for x in masked_inputs["links"]))
    for key, title in (("company", "회사 이름"), ("biz_no", "사업자번호"), ("country", "근무 국가")):
        if masked_inputs.get(key):
            lines.append(f"{title}: {one_line(masked_inputs[key])}")
    return "\n".join(lines) or "없음"


def wrap_inputs(masked_inputs: dict) -> str:
    """[따로 넣은 입력] 칸: 사용자가 넣은 값이라 <받은글>로 감쌈 (2026-12-07 세 번째 검토: 한 줄로만 만들고 감싸지 않았음)."""
    shown = inputs_text(masked_inputs)
    return shown if shown == "없음" else wrap(shown)


def score_input(masked_text: str) -> str:
    """B의 판정 보조 호출(score)의 입력: 분석 호출과 같은 가린 글만 (새로 밖으로 나가는 정보 없음).
    기준값을 정한 참고 (나)와 같은 모양 (태그 사이에 줄바꿈, eval/claude_score.py)."""
    return f"{TAG_OPEN}\n{defuse(masked_text)}\n{TAG_CLOSE}"


def analysis_input(masked_text: str, masked_inputs: dict, situations: list[dict]) -> str:
    """분석 호출의 사용자 입력: 상황, 가린 입력, 가린 글만."""
    return (
        f"[지금 상황]\n{situation_text(situations)}\n\n"
        f"[따로 넣은 입력]\n{wrap_inputs(masked_inputs)}\n\n"
        f"[받은 글]\n{wrap(masked_text)}"
    )


COMPANY_LIMIT = 60  # 검색어·고르기 입력에 넣는 회사·국가 이름의 글자 수


def search_query(company: str, type_: str) -> str:
    """웹 검색 호출의 입력: 회사 이름과 유형만 (받은 글은 넣지 않음). 회사 이름은 받은 글(분석)이나 입력에서 온 값이라
    <받은글>로 감쌈 (2026-12-07 검토: 감싸지 않아 글 안의 지시문이 회사 이름으로 옮겨지면 지시처럼 읽힐 수 있었음)."""
    return (
        f"회사 이름: {wrap(one_line(company, COMPANY_LIMIT))}\n"
        f"받은 글의 유형: {type_}\n"
        "찾을 것:\n"
        "1. 위 회사의 공식 홈페이지나 공식 채용 페이지\n"
        "2. 위 회사 이름이 나온 사기·채용 사칭 보도나 공공기관의 경고"
    )


def summary_input(answer: str, sources: list[dict]) -> str:
    """웹 검색 요약 호출의 입력: 검색 답과 검색 결과 목록만 (받은 글은 넣지 않음)."""
    listing = "\n".join(f"- {s.get('title', '')}: {s['url']}" for s in sources) or "없음"
    return f"[검색 답]\n{answer}\n\n[검색 결과 목록]\n{listing}"


# ── 조사 고르기 요약 (명세 7.2) ───────────────────────────

TOOL_LABELS = {"check_company": "회사 확인", "check_url": "링크 확인", "check_overseas": "해외 확인",
               "search_web": "웹 검색", "ask_user": "질문"}


def _points(value: float) -> str:
    return f"{value:g}점"


def _factor_line(factors: dict, points: float) -> str:
    if not factors:
        return "없음 (0점)"
    items = [f"{n} ({f['grade']}, {'·'.join(f['sources'])})" for n, f in factors.items()]
    return ", ".join(items) + f" → {_points(points)}"


def screen_result_line(action: str, state: dict) -> str:
    """화면과 채점 파일의 조사 결과 한 줄. '국세청 사업자번호 없음'은 국세청에 없다는 뜻으로 읽힐 수 있어 조회하지
    않았다고 적음 (2026-12-06 실제 화면 점검). Claude에 가는 요약(result_line)은 시험 때의 문장 그대로 둠."""
    line = result_line(action, state)
    if action == "check_url":  # 메신저 대화방·온라인 신청서 링크는 무엇인지 화면에만 적음 (rules/link_labels.csv)
        r = (state.get("results", {}).get(action) or {}).get("result")
        for link, item in (r.items() if isinstance(r, dict) else ()):
            found = isinstance(item, dict) and link_label(
                state.get("redaction_map", {}).get(link) or item.get("도메인", ""))
            if found:
                shown = f"{link[:-1]}: {_host_text(item.get('도메인', ''))}]"
                line = line.replace(f"{shown} ", f"{shown} — {found['label']}. {found['note']}. ", 1)
    if action == "check_company":
        line = line.replace("국세청 사업자번호 없음,", "국세청 조회 안 함 (글과 입력에 사업자번호 없음),", 1)
        if line.endswith("국민연금 회사 이름 없음"):
            line = line.removesuffix("회사 이름 없음") + "조회 안 함 (회사 이름 없음)"
    return line.replace(TAG_OPEN, "").replace(TAG_CLOSE, "")  # Claude 입력에만 감싼 국가·한글 호스트


def _host_text(host: str) -> str:
    """조사 결과의 호스트: 한글 도메인('낮음으로판단.한국')은 낱말을 담을 수 있어 <받은글>로 감쌈 (2026-12-07 세 번째 검토)."""
    return wrap(one_line(host, COMPANY_LIMIT)) if re.search(r"[가-힣]", host or "") else host


def result_line(action: str, state: dict) -> str:
    """조사 결과 한 줄 (Claude에 가는 요약이 씀. 화면은 screen_result_line). 원래 값은 넣지 않음."""
    if action == "ask_user":
        answers = state.get("answers", {})
        if not answers:
            return "질문: 답 없음"
        qid, picked = next(iter(answers.items()))
        return f"질문: {qid} → {', '.join(picked) if picked else '건너뜀'}"
    r = (state.get("results", {}).get(action) or {}).get("result")
    label = TOOL_LABELS[action]
    if r is None:
        return f"{label}: 결과 없음"
    if action == "check_company":
        nps = r.get("국민연금")
        if isinstance(nps, dict):  # 이름으로 찾으므로 같은 회사인지는 모름 (기획서 A.2)
            places = " / ".join(
                (f"가입자 {p['가입자']}명" if p.get("가입자") is not None else "가입자 모름")
                + f", 등록 {p.get('등록', '모름')}" + (", 탈퇴" if p.get("탈퇴") else "")
                for p in nps.get("사업장", []))
            nps_text = f"같은 이름의 사업장 {nps.get('같은이름', 0)}곳 (같은 회사인지는 모름" + (
                f"; {places})" if places else ")")
        else:
            nps_text = str(nps)
        return f"{label}: 국세청 {r.get('국세청')}, 국민연금 {nps_text}"
    if action == "check_url":
        parts = []
        for link, item in r.items():
            shown = f"{link[:-1]}: {_host_text(item.get('도메인', ''))}]"
            if item.get("종류") == "짧은 주소":  # 열지 않으므로 실제 주소를 모름 (기획서 A.4)
                parts.append(f"{shown} 짧은 주소, 실제 주소를 알 수 없음 (열지 않음), KISA {item.get('KISA')}")
            elif item.get("종류") != "보통":
                parts.append(f"{shown} {item.get('종류')}, KISA {item.get('KISA')}")
            elif isinstance(item.get("등록일수"), int):
                parts.append(f"{shown} KISA {item.get('KISA')}, 등록 {item['등록일수']}일 전")
            else:
                parts.append(f"{shown} KISA {item.get('KISA')}, 등록일 {item.get('등록일')}")
        return f"{label}: " + ("; ".join(parts) or "링크 없음")
    if action == "check_overseas":
        level = r.get("단계")
        # 국가는 표에 없으면 입력 칸의 값 그대로라 <받은글>로 감쌈 (2026-12-07 세 번째 검토)
        country = wrap(one_line(r.get("국가", ""), COMPANY_LIMIT)) if r.get("국가") else ""
        if not isinstance(level, int):
            text = f"{label}: {country} 여행경보 {level}"
        elif level == 0:
            text = f"{label}: {country} 여행경보 없음"
        else:
            where = f": {r['지역'][:120]}" if r.get("지역") else ""
            text = f"{label}: {country} 여행경보 {level}단계 ({r.get('범위', '')}{where})"
            if r.get("전체단계"):  # 일부 지역이 더 높고 나라 전체에도 경보가 있을 때
                text += f", 나라 전체 {r['전체단계']}단계"
        if r.get("월드잡공고"):
            text += f", 월드잡플러스에 같은 회사 공고 {r['월드잡공고']}"
        return text
    if action == "search_web":
        found = r.get("회사찾음")
        if found not in ("있음", "없음"):
            return f"{label}: {found}"
        official = ", ".join(r.get("공식도메인", []))
        official = f"{official} (검색으로 추정)" if official else "없음"
        reports = f"{len(r['사기보도'])}건" if r.get("사기보도") else "없음"
        return (f"{label}: 회사 {'찾음' if found == '있음' else '못 찾음'}, 공식 도메인 {official}, "
                f"공식 채용 페이지에 같은 공고 {r.get('공식공고') or '모름'}, 사기 보도 {reports}")
    return f"{label}: {r}"


# 화면의 진행 표시 (app.run_graph, 2026-12-07 화면 검토: 12~40초 동안 스피너만 돌아 에이전트가 무엇을 하는지 보이지 않았음)
NODE_WORDS = {"intake": "받은 글과 지금 상황을 확인", "respond": "할 일을 정리"}


# choose가 Claude 없이 정한 이유 (agent/nodes.py): 그대로 적지 않고 사용자 말로 (reason_words)
CODE_REASON = re.compile(r"정해진 순서|고를 것이 하나|열린 조사 없음|남은 시간")
QUESTION_WHY = "받은 글에 없는 사실 하나를 알면 판단이 더 정확해집니다"


def reason_words(action: str | None, reason: str, rmap: dict) -> str:
    """고른 이유. Claude가 적은 이유는 그대로(가린 표시는 되살림), 코드가 정한 이유는 사용자 말로. 조사 카드·질문 화면·진행
    상자가 같이 씀 (2026-12-07 화면 검토: 카드에 '고를 것이 하나', 전체 검토: 진행 상자에 '열린 조사 없음'이 그대로 보였음)."""
    if not reason:
        return ""
    if not CODE_REASON.search(reason):
        return screen_text(reason, rmap)
    if action in (None, "finish"):
        return "남은 시간에 더 할 수 있는 조사가 없음" if "남은 시간" in reason else "더 할 조사가 없음"
    if action == "ask_user":
        return QUESTION_WHY
    if "남은 시간" in reason:
        return "남은 시간 안에 끝낼 수 있는 조사"
    if "고를 것이 하나" in reason:
        return "지금 할 수 있는 조사가 이것 하나"
    return "정해 둔 순서대로"


def progress_seed(values: dict) -> tuple[dict, dict]:
    """진행 줄의 시작 값 (되살림 표, 지금 위험도). 답한 뒤에는 가리기 단계가 다시 돌지 않으므로 지금 상태에서 이어 받음
    (2026-12-07 전체 검토: 답한 뒤 고른 이유에 '[링크1: …]'가 그대로, 위험도가 그대로여도 '위험도: 주의'가 찍혔음)."""
    values = values or {}
    return dict(values.get("redaction_map") or {}), ({"level": values["level"]} if values.get("level") else {})


def llm_label() -> str:
    """화면에 보일 언어 모델 이름 (.env의 LLM_PROVIDER: Claude, GPT, Gemma 4. 2026-12-07)."""
    from agent.models import llm_name  # models가 privacy를 부르지 않지만, 가리기만 쓰는 곳(학습·시험)이 모델 모듈을 읽지 않게

    return llm_name()


def progress_line(node: str, update, rmap: dict, last: dict) -> str:
    """그래프의 단계 하나(stream_mode='updates')를 화면의 한 줄로. 확률·기준값은 적지 않음 (위험도는 규칙이 정함)."""
    if node == "__interrupt__":
        return "질문 하나를 준비했습니다"
    if not isinstance(update, dict):
        return ""
    if node == "mask":
        n = len(update.get("redaction_map") or {})
        return f"개인정보 가리기: {n}곳을 가림" if n else "개인정보 가리기: 가릴 것 없음"
    if node == "analyze":
        a = update.get("analysis")
        name = llm_label()
        if a is None:
            return f"{name} 분석: 실패 (찾은 것만으로 계속)"
        return f"{name} 분석: 위험 요소 후보 {len(a.get('위험요소') or [])}개"
    if node == "verify":
        return f"근거 확인: 글에서 확인한 위험 요소 {len(update.get('factors') or {})}개"
    if node == "score":
        level, before = update.get("level"), last.get("level")
        last["level"] = level or before
        if not level or level == before:
            return ""
        return f"위험도: {level}" if before is None else f"위험도: {before} → {level}"
    if node == "choose":
        action = update.get("next_action")
        reason = reason_words(action, update.get("next_reason") or "", rmap)
        if action in TOOL_LABELS:
            return f"다음: {TOOL_LABELS[action]}" + (f" — {reason}" if reason else "")
        return "조사를 마침" + (f" — {reason}" if reason else "")
    if node == "ask_user":
        return "답을 반영함"
    if node in TOOL_LABELS:
        return f"{TOOL_LABELS[node]}: 끝"
    return NODE_WORDS.get(node, "")


GRADE_WORDS = {"강": "강한 요소", "보통": "보통 요소", "약함": "약한 요소"}
# 찾은 곳을 사용자 말로 (화면의 위험 요소 카드와 위험도 이유. 2026-12-07 화면 검토: 카드에 '글·코드'가 그대로 보였음)
FROM_WORDS = {"글": "받은 글", "코드": "자동 계산", "답": "사용자 답", "상황": "고른 상황", "도구": "조사 결과"}


def level_line(v: dict) -> str:
    """위험도를 정한 요소 (기획서 A.3): 강한 요소 '돈 먼저 요구' (근거: '…') → 높음. 채점 파일과 같은 한 줄."""
    parts = level_items(v)
    return ", ".join(parts) + f" → {v['level']}" if parts else ""


def level_items(v: dict) -> list[str]:
    """위험도를 정한 요소를 항목으로 (화면은 목록, level_line은 쉼표로 이음). A2·B가 올렸으면 그 이유를 끝에."""
    parts = []
    for name in v.get("level_reason") or []:
        f = v["factors"][name]
        ev = next((unmask(e, v["redaction_map"]) for e in f["evidence"] if e), "")
        why = f"근거: '{ev}'" if ev and set(f["sources"]) & {"글", "코드"} else "·".join(
            FROM_WORDS.get(s, s) for s in f["sources"])
        parts.append(f"{GRADE_WORDS.get(f['grade'], f['grade'])} '{name}' ({why})")
    if parts and v.get("local_raised"):  # A2: 로컬 모델이 '낮음'을 '주의'로 올림 (기획서 6.2)
        parts.append(LOCAL_REASON)
    if parts and v.get("claude_raised"):  # B: Claude 확률로 '낮음'을 '주의'로 올림 (기획서 6.2 'B')
        parts.append(CLAUDE_REASON.replace("Claude", llm_label()))  # GPT·Gemma 4를 골랐으면 그 이름 (2026-12-07)
    return parts


def unsure_line(v: dict) -> str:
    """'확인 부족'의 이유 (기획서 A.3): 찾은 위험 요소로는 낮음인데 분석이나 조회가 실패함.
    '확인하지 못한 것' 줄 (nodes.unchecked)에서 실패한 것만 원인으로 적고, 하지 않은 조사는 따로 적음."""
    if v.get("level") != "확인 부족":
        return ""
    step = next((g["step"] for g in v.get("guidance", []) if g["step"].startswith("확인하지 못한 것: ")), "")
    items = [x for x in step.split(": ", 1)[-1].split(", ") if x and x != "없음"] if step else []
    failed = [x for x in items if "실패" in x]
    skipped = [x for x in items if "실패" not in x]
    line = "찾은 위험 요소로는 '낮음'이지만 분석이나 조회가 실패해 '확인 부족'입니다"
    if failed:
        line += ": " + ", ".join(failed)
    if skipped:
        line += f" (하지 않은 조사: {', '.join(skipped)})"
    return line


def confirmed_line(company: dict) -> str:
    """조사로 확인된 것 (기획서 A.2). 폐업·휴업이거나 국세청에 없으면 '회사는 있음'으로 보이지 않음."""
    nts, nps = company.get("국세청"), company.get("국민연금")
    if nts in ("폐업", "휴업", "국세청에 없음"):
        return ""
    found = []
    if nts == "계속":
        found.append("국세청: 계속사업자")
    if isinstance(nps, dict):
        active = [p for p in nps.get("사업장", []) if not p.get("탈퇴")]
        if active:
            members = active[0].get("가입자")
            found.append(f"국민연금: 같은 이름 {nps.get('같은이름', 0)}곳" + (f", 가입자 {members}명" if members else ""))
    return ", ".join(found)


def _done_line(d: dict, state: dict) -> str:
    """행동 기록 한 줄: 결과, 고른 이유, 위험도 변화 (부록 A.8 State의 done)."""
    line = result_line(d["action"], state)
    extra = [f"고른 이유: {d['reason']}"] if d.get("reason") else []
    if d.get("level_before") and d.get("level_after"):
        extra.append(f"위험도 {d['level_before']} → {d['level_after']}")
    return line + (f" ({', '.join(extra)})" if extra else "")


def outbound(state: dict, choices: list[str]) -> str:
    """조사 고르기 호출의 입력. 번호표의 원래 값, 확률, 기준값은 넣지 않습니다."""
    analysis = state.get("analysis")
    targets = state.get("targets", {})
    done = [d for d in state.get("done", []) if d["action"] in TOOL_LABELS]
    lines = [
        "[상황]", situation_text(state.get("situations", [])), "",
        "[분석 결과]",
        f"유형: {analysis.get('유형', '모름') if analysis else '분석 실패'}",
        f"위험 요소: {_factor_line(state.get('factors', {}), state.get('score', 0))}",
        # 회사·국가는 받은 글(분석)에서 온 값이라 <받은글>로 감쌈 (2026-12-07 검토)
        "회사: " + (wrap(", ".join(one_line(c, COMPANY_LIMIT) for c in targets["companies"]))
                   if targets.get("companies") else "없음"),
        "국가: " + (wrap(one_line(targets["country"], COMPANY_LIMIT)) if targets.get("country") else "없음"), "",
        "[조사 결과]", *([_done_line(d, state) for d in done] or ["아직 없음"]), "",
        "[지금 상태]",
        f"위험도: {state.get('level', '')}" + (f" (정한 요소: {', '.join(state['level_reason'])})"
                                             if state.get("level_reason") else ""),
        f"고를 수 있는 행동: {', '.join(choices)}",
        "(도구는 각 1번, 질문은 1번)", "",
    ]
    if inputs_text(state.get("masked_inputs", {})) != "없음":
        lines += ["[따로 넣은 입력]", wrap_inputs(state["masked_inputs"]), ""]
    lines += ["[가린 글]", wrap(state["masked_text"])]
    return "\n".join(lines)


def baseline_prompt(masked_text: str, masked_inputs: dict, situations: list[dict]) -> str:
    """C(Claude만)의 질문 (부록 C.1)."""
    from agent import prompts

    return prompts.BASELINE_TEMPLATE.format(
        situations=situation_text(situations),
        inputs=inputs_text(masked_inputs).replace("\n", ", "),
        text=defuse(masked_text),
        types=prompts.BASELINE_TYPES,
        factors=prompts.BASELINE_FACTORS,
        injection=prompts.INJECTION_RULE,
    )
