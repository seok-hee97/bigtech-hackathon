"""3단계: 가리기 30문장 (기획서 D 3단계, 구현 상세 명세 4장)."""

import pytest

from agent.models import EXAMPLES
from agent.privacy import group_key, link_kind, mask, registered_domain, url_host

CASES = [
    # 예시 1·2 (기획서 4.1)
    (EXAMPLES["tune_example_1"]["text"], EXAMPLES["tune_example_1"]["masked"]),
    (EXAMPLES["tune_example_2"]["text"], EXAMPLES["tune_example_2"]["masked"]),
    # 전화
    ("문의 010-1234-5678 또는 010 1234 5678", "문의 [전화1] 또는 [전화1]"),
    ("+82 10-9876-5432로 연락", "[전화1]로 연락"),
    ("대표번호 1588-1234, 사무실 02-123-4567, 인터넷전화 070-1234-5678",
     "대표번호 [전화1], 사무실 [전화2], 인터넷전화 [전화3]"),
    # 링크
    ("지원은 http://bit.ly/3abcDE 에서", "지원은 [링크1: bit.ly] 에서"),
    ("자세한 내용은 www.oo-job.kr/notice?id=3 참고", "자세한 내용은 [링크1: oo-job.kr] 참고"),
    ("링크: HTTPS://WWW.Example.COM/Path.", "링크: [링크1: example.com]."),
    ("naver.me/xYz12와 https://naver.me/xYz12/ 는 같고 naver.me/XYZ12는 다름",
     "[링크1: naver.me]와 [링크1: naver.me] 는 같고 [링크2: naver.me]는 다름"),
    ("이메일 hr.team@oo-corp.co.kr 로 이력서 제출", "이메일 [이메일1] 로 이력서 제출"),
    # 주민·카드·사업자·계좌
    ("주민번호 990101-1234567 보내주세요", "주민번호 [주민1] 보내주세요"),
    ("카드번호 1234-5678-9012-3456", "카드번호 [카드1]"),
    ("사업자등록번호 123-45-67890", "사업자등록번호 [사업자1]"),
    ("사업자번호: 1234567890 확인 가능", "사업자번호: [사업자1] 확인 가능"),
    ("국민은행 123456-01-234567 으로 교육비 입금", "국민은행 [계좌1] 으로 교육비 입금"),
    ("입금 계좌 110-123-456789 (신한)", "입금 계좌 [계좌1] (신한)"),
    ("입금 확인 후 010-2222-3333으로 문자", "입금 확인 후 [전화1]으로 문자"),
    # 여권·생일
    ("여권번호 M12345678 와 M123A4567", "여권번호 [여권1] 와 [여권2]"),
    ("생년월일 1999.03.15 / 생일 990315", "생년월일 [생일1] / 생일 [생일2]"),
    # 국내 주소 (가림)와 해외 지명 (남김)
    ("근무지: 서울 강남구 테헤란로 123, 5층", "근무지: [주소1]"),
    ("면접 장소는 부산광역시 해운대구 센텀중앙로 55 입니다", "면접 장소는 [주소1] 입니다"),
    ("주소 서울 종로구 관철동 12-3번지로 오세요", "주소 [주소1]로 오세요"),
    ("근무지 캄보디아 시하누크빌, 항공권 제공", "근무지 캄보디아 시하누크빌, 항공권 제공"),
    ("태국 방콕 수쿰빗 소이 11 숙소 제공", "태국 방콕 수쿰빗 소이 11 숙소 제공"),
    # 메신저
    ("텔레그램 @scam_job 으로 연락", "텔레그램 [메신저1] 으로 연락"),
    ("-카카오 톡 추가: qa7310-오픈채팅 문의 : 상담받기http://qr.kakao.com/talk/AB000TEST0",
     "-카카오 톡 추가: [메신저1]-오픈채팅 문의 : 상담받기[링크1: qr.kakao.com]"),
    ("카 톡 추가: tz417 katok: mnbvq381 카톡 id친구추가:wrt506 바로가기:hhttp://pf.kakao.com/_x 지원페이지:http://가짜채용공고.com",
     "카 톡 추가: [메신저1] katok: [메신저2] 카톡 id친구추가:[메신저3] 바로가기:[링크1: pf.kakao.com] 지원페이지:[링크2: 가짜채용공고.com]"),
    ("카카오톡 ID: Work2026 추가 후 오픈채팅 참여", "카카오톡 ID: [메신저1] 추가 후 오픈채팅 참여"),
    # 호칭 앞 이름
    ("담당 이영희 대리, 박지성님께 전달", "담당 [이름1] 대리, [이름2]님께 전달"),
    ("인사팀 팀장님과 고객님께 안내, 신입 사원 모집", "인사팀 팀장님과 고객님께 안내, 신입 사원 모집"),
    ("상담카톡안내 박지안담당자 카톡ID추가 : KK904, 채용담당자 문의", "상담카톡안내 [이름1]담당자 카톡ID추가 : [메신저1], 채용담당자 문의"),
    ("쇼핑스토어 채용팀 [김라온] 매니저 입니다. [광고] 대표번호 안내", "쇼핑스토어 채용팀 [이름1] 매니저 입니다. [광고] 대표번호 안내"),
    # 발신 표시
    ("[국제발신] [해외발신]고수익 알바", "고수익 알바"),
    # 가리면 안 되는 숫자
    ("카톡으로 3시간, 하루 15만원, 문자로 2건, 2026.12.05 시작", "카톡으로 3시간, 하루 15만원, 문자로 2건, 2026.12.05 시작"),
    ("아래 계좌로 300,000원 입금, 신규 가입시 추가 20만원, 지하철로 10분, 카톡친구추가3초",
     "아래 계좌로 300,000원 입금, 신규 가입시 추가 20만원, 지하철로 10분, 카톡친구추가3초"),
    ("서울 종로구 종로1가 45번지, 테헤란로 123에서 면접", "[주소1], [주소2]에서 면접"),
    # 이름이 아닌 것: 회사 이름, 대표번호, 대리점, 온라인, 영어 낱말 안의 id
    ("다이소 매니저 모집, 쿠팡 대표번호 안내, 한진 대리점, 온라인 100% 재택, paid 100",
     "다이소 매니저 모집, 쿠팡 대표번호 안내, 한진 대리점, 온라인 100% 재택, paid 100"),
    # Law&Order에 남아 있던 모양: 직함 뒤 ':'의 이름, 가린 메신저 낱말, 붙어 쓴 주소
    # (값은 지어냄. 2026-12-07 최종 검토: 전에는 공개 데이터의 메신저 ID·이름·주소를 그대로 옮겨 적었음)
    ("담당자 : 이해솔 입니다 매니저: 채원카톡 주세요 담당자: 미정",
     "담당자 : [이름1] 입니다 매니저: [이름2]카톡 주세요 담당자: 미정"),
    ("담당자:김나연 (kim Na Yeon)-카톡 ID:abc123", "담당자:[이름1] ([이름2])-카톡 ID:[메신저1]"),
    ("직원구함 카?:jk58 / 상담kaka: op214 / 카톡ID - : cczx7- / 카톡문의 : plm602 / 카톡 아이디 : [ qwxyz ]",
     "직원구함 카?:[메신저1] / 상담kaka: [메신저2] / 카톡ID - : [메신저3]- / 카톡문의 : [메신저4] / 카톡 아이디 : [ [메신저5] ]"),
    ("카톡ID:ghr41http://qr.kakao.com/talk/x 상담 #1https://link.inpock.co.kr/test.01(상담) 혹시 ....abit.ly/4a",
     "카톡ID:[메신저1] [링크1: qr.kakao.com] 상담 #1 [링크2: link.inpock.co.kr](상담) 혹시 ....[링크3: abit.ly]"),
    ("바로가기 http://test-store.co.krhttp://test-store.co.kr 수신, 카? 3시에 와, kakaobank 계좌",
     "바로가기 [링크1: test-store.co.kr] [링크1: test-store.co.kr] 수신, 카? 3시에 와, kakaobank 계좌"),
]


def test_thirty_sentences():
    assert len(CASES) >= 30


@pytest.mark.parametrize("raw, expected", CASES)
def test_mask(raw, expected):
    assert mask(raw)["masked_text"] == expected


def test_redaction_map_keeps_originals():
    out = mask("+82 10-9876-5432, https://oo-recruit-hr.com/apply?id=7, 사업자번호 123-45-67890, 김민수 과장")
    assert out["redaction_map"] == {
        "[링크1]": "https://oo-recruit-hr.com/apply?id=7",
        "[사업자1]": "1234567890",
        "[전화1]": "01098765432",
        "[이름1]": "김민수",
    }
    for original in out["redaction_map"].values():
        assert original not in out["masked_text"]


def test_inputs_continue_numbers():
    out = mask(
        "아래 링크로 지원 https://oo-recruit-hr.com/apply",
        {"links": ["oo-recruit-hr.com/apply/", "http://bit.ly/Ab1"], "company": "○○전자",
         "biz_no": "123-45-67890", "country": "캄보디아"},
    )
    assert out["masked_text"] == "아래 링크로 지원 [링크1: oo-recruit-hr.com]"
    assert out["masked_inputs"] == {
        "links": ["[링크1: oo-recruit-hr.com]", "[링크2: bit.ly]"],
        "company": "○○전자",
        "biz_no": "[사업자1]",
        "country": "캄보디아",
    }
    assert out["redaction_map"]["[링크2]"] == "http://bit.ly/Ab1"
    assert out["redaction_map"]["[사업자1]"] == "1234567890"
    assert out["targets"] == {
        "companies": ["○○전자"],
        "links": ["[링크1]", "[링크2]"],
        "hosts": {"[링크1]": "oo-recruit-hr.com", "[링크2]": "bit.ly"},
        "biz_nos": ["[사업자1]"],
        "country": "캄보디아",
    }


def test_same_biz_no_in_text_and_input():
    out = mask("사업자등록번호 123-45-67890", {"biz_no": "1234567890"})
    assert out["masked_inputs"]["biz_no"] == "[사업자1]"
    assert out["targets"]["biz_nos"] == ["[사업자1]"]


def test_person_in_company_field_without_name_model():
    # 2026-12-07 전체 검토: 이름 인식이 꺼지거나 실패하면 '가나물류 김민수'가 그대로 Claude·웹 검색·국민연금으로 갔음
    body = "담당 김민수입니다. 서류 전달 알바입니다."
    for company in ("가나물류 김민수", "가나물류(김민수)", "가나물류 김민수 과장"):
        out = mask(body, {"company": company})
        assert out["masked_inputs"]["company"] == "가나물류", company
        assert "김민수" not in out["masked_text"] and out["targets"]["companies"] == ["가나물류"]
    for company in ("김가네", "김가네 식당", "주식회사 한빛물류"):  # 첫 낱말이 성씨로 시작하는 회사 이름은 그대로
        assert mask(body, {"company": company})["masked_inputs"]["company"] == company


def test_biz_no_must_be_ten_digits():
    # 2026-12-07 전체 검토: '없음'은 가린 표시가 붙어 '회사 정보 숨김'이 빠졌고, 9자리 오타는 '조회 실패'로 '확인 부족'이 됐음
    from agent.privacy import check_biz_no

    for ok in ("", "123-45-67890", "1234567890", "１２３－４５－６７８９０", " 123 45 67890 "):
        assert check_biz_no(ok) == ok
    for bad in ("없음", "모름", "123-45-6789", "12345678901"):
        with pytest.raises(ValueError, match="10자리"):
            check_biz_no(bad)


def test_empty_inputs():
    out = mask("편의점 주말 알바 구합니다")
    assert out["masked_inputs"] == {"links": [], "company": "", "biz_no": "", "country": ""}
    assert out["targets"] == {"companies": [], "links": [], "hosts": {}, "biz_nos": [], "country": ""}
    assert out["redaction_map"] == {}


def test_group_key():
    a = mask("문의 010-1111-2222, 일당 15만 원 https://a.com/x")["masked_text"]
    b = mask("문의 010-3333-4444,  일당 20만 원 https://b.kr")["masked_text"]
    assert group_key(a) == group_key(b) == "문의[전화],일당만원[링크]"


def test_domains():
    assert url_host("HTTPS://WWW.Example.COM:8080/x") == "example.com"
    assert registered_domain("recruit.oo.co.kr") == "oo.co.kr"
    assert registered_domain("localhost") == ""
    assert link_kind("bit.ly") == "짧은 주소"
    assert link_kind("www.saramin.co.kr") == "채용 도구"
    assert link_kind("oo-recruit-hr.com") == "보통"


def test_private_use_characters_are_dropped():
    # 가리기가 자리 표시로 쓰는 문자가 글에 있어도 멈추거나 엉뚱한 표시로 바뀌지 않음
    out = mask("로고 \uf8ff 확인 \ue000 문의 010-1234-5678")
    assert out["masked_text"] == "로고  확인  문의 [전화1]"


def test_input_company_name_is_not_masked():
    # 성씨로 시작하는 회사 이름도 따로 넣은 회사 이름이면 가리지 않음
    assert mask("김가네 대표 직접 면접", {"company": "김가네"})["masked_text"] == "김가네 대표 직접 면접"
    assert mask("김가네 대표 직접 면접")["masked_text"] == "[이름1] 대표 직접 면접"


@pytest.mark.parametrize("raw, expected", [
    # 'http://' 없이 쓴 한글 도메인 (2026-12-06 검토: 아이디가 든 경로가 그대로 Claude에 감)
    ("지원은 가짜채용공고.com/apply?id=hong12 에서", "지원은 [링크1: 가짜채용공고.com] 에서"),
    ("가짜채용공고.com/apply?id=hong12에서 지원", "[링크1: 가짜채용공고.com]에서 지원"),
    ("주소: 고용노동부.한국 확인", "주소: [링크1: 고용노동부.한국] 확인"),
    ("(www.국민채용.co.kr/x?y=1).", "([링크1: 국민채용.co.kr])."),
    ("홈페이지국민채용.com 확인", "[링크1: 홈페이지국민채용.com] 확인"),  # 한글에 붙여 쓰면 낱말 전체
    # 가리지 않음: 날짜, 모르는 접미사, 낱말 중간에서 시작하는 것
    ("2024.12.05 공고", "2024.12.05 공고"),
    ("회사.소개 참고", "회사.소개 참고"),
    ("메일 a@국민.com", "메일 a@국민.com"),
])
def test_korean_domain_without_scheme(raw, expected):
    out = mask(raw)
    assert out["masked_text"] == expected
    assert "hong12" not in out["masked_text"]
    if "링크1" in expected:
        assert out["redaction_map"]["[링크1]"] in raw  # 원래 주소(경로 포함)는 화면에서만 되살림


@pytest.mark.parametrize("raw, expected", [
    # 2026-12-06 검토: 동의 문구가 가린다고 한 값이 모양에 따라 Claude로 갔음
    ("주민번호 9001011234567 입니다", "주민번호 [주민1] 입니다"),
    ("주민등록번호 900101 1234567", "주민등록번호 [주민1]"),
    ("카톡 아이디는 job_kr77 입니다", "카톡 아이디는 [메신저1] 입니다"),
    ("카톡 ID는 abc123", "카톡 ID는 [메신저1]"),
    ("신한 110 123 456789", "신한 [계좌1]"),
    ("보내실 곳 3333012345678 예금주 김철수", "보내실 곳 [계좌1] 예금주 [이름1]"),
    ("예금주명: 이영희", "예금주명: [이름1]"),
    ("카드번호 1234567812345678", "카드번호 [카드1]"),
    ("4111111111111111 결제", "[카드1] 결제"),  # Luhn
    # 가리지 않음: 날짜가 아닌 13자리, '주민' 없는 13자리, 단위가 붙은 숫자, 성씨가 아닌 말, Luhn이 아닌 16자리
    ("번호 9001011234567", "번호 9001011234567"),
    ("주민번호 9013011234567", "주민번호 9013011234567"),
    ("계좌 110 123 456789 12시까지 입금", "계좌 [계좌1] 12시까지 입금"),
    ("월 250 300 만원", "월 250 300 만원"),
    ("예금주 본인", "예금주 본인"),
    ("아이디는 영문으로", "아이디는 영문으로"),
    ("주문번호 1234567812345678", "주문번호 1234567812345678"),
])
def test_more_number_and_id_shapes(raw, expected):
    assert mask(raw)["masked_text"] == expected


@pytest.mark.parametrize("raw, expected", [
    # 2026-12-06 코드 검토: 모양이 조금 다르면 가리지 못했던 것
    ("연락처 010 - 1234 - 5678", "연락처 [전화1]"),
    ("(010)1234-5678로 문자", "[전화1]로 문자"),
    ("번호(010-1234-5678) 확인", "번호([전화1]) 확인"),
    ("사무실 (02)123-4567", "사무실 [전화1]"),
    ("82-10-1234-5678 또는 +82 10-1234-5678", "[전화1] 또는 [전화1]"),
    ("+855 12 345 678 로 연락", "[전화1] 로 연락"),
    ("카톡 친추 hrkim77", "카톡 친추 [메신저1]"),
    ("카톡으로 hr_kim77 추가", "카톡으로 [메신저1] 추가"),
    ("텔레그램으로 hr_job77", "텔레그램으로 [메신저1]"),
    ("Telegram: hr_job77, LINE: abc_123", "Telegram: [메신저1], LINE: [메신저2]"),
    ("카톡 아이디 minsu.kim", "카톡 아이디 [메신저1]"),  # 주소 모양이어도 메신저 아이디
    ("카뱅 3333-01-2345678", "카뱅 [계좌1]"),
    ("3333012345678 카카오뱅크", "[계좌1] 카카오뱅크"),
    ("외국인등록번호 900101-5234567", "외국인등록번호 [주민1]"),
    ("사업자번호 123.45.67890", "사업자번호 [사업자1]"),
    ("사업자 123 45 67890", "사업자 [사업자1]"),
    ("안녕하세요 김서연입니다.", "안녕하세요 [이름1]입니다."),
    ("저는 '도담어린이집' 원장 이민정입니다.", "저는 '도담어린이집' 원장 [이름1]입니다."),
    ("수진 씨 안녕하세요", "[이름1] 씨 안녕하세요"),
    ("사이트 abc.com?id=hong12에서", "사이트 [링크1: abc.com]에서"),
    ("abc.com?id=1 과 abc.com?id=2", "[링크1: abc.com] 과 [링크2: abc.com]"),
    # 가리지 않음
    ("010-1234-5678로 입금 문의", "[전화1]로 입금 문의"),
    ("카톡으로 100만원", "카톡으로 100만원"),
    ("카톡 문의 www.abc.com", "카톡 문의 [링크1: abc.com]"),
    ("점수 +3 5 7", "점수 +3 5 7"),
    ("든든 이사센터 주말 이사 보조", "든든 이사센터 주말 이사 보조"),
    ("저는 간호사입니다", "저는 간호사입니다"),
    ("안녕하세요 채용팀입니다", "안녕하세요 채용팀입니다"),
])
def test_number_id_and_name_shapes_from_code_review(raw, expected):
    assert mask(raw)["masked_text"] == expected


@pytest.mark.parametrize("raw, expected, email", [
    # 한글이 붙은 이메일: 뒤의 조사, 앞의 낱말, 여러 단계 도메인
    ("hr@abc.com으로 이력서 제출", "[이메일1]으로 이력서 제출", "hr@abc.com"),
    ("메일주소abc@gmail.com 로 연락", "메일주소[이메일1] 로 연락", "abc@gmail.com"),
    ("담당 kim.hr@oo-corp.co.kr에서 확인", "담당 [이메일1]에서 확인", "kim.hr@oo-corp.co.kr"),
    ("Job_Team@Abc.Com과 hr@abc.com은 다름", "[이메일1]과 [이메일2]은 다름", "job_team@abc.com"),
])
def test_email_next_to_korean(raw, expected, email):
    out = mask(raw)
    assert out["masked_text"] == expected
    assert email in {v.lower() for v in out["redaction_map"].values()}


@pytest.mark.parametrize("raw, expected", [
    # 한글이 붙은 다른 나라 번호
    ("연락처+855 12 345 678", "연락처[전화1]"),
    ("왓츠앱+1 415 555 0123로 연락", "왓츠앱[전화1]로 연락"),
    ("캄보디아 현지번호+855-12-345-678 입니다", "캄보디아 현지번호[전화1] 입니다"),
    # 가리지 않음: 숫자가 8개보다 적음
    ("점수+3 5 7", "점수+3 5 7"),
    ("가격+1,000원", "가격+1,000원"),
])
def test_foreign_phone_next_to_korean(raw, expected):
    assert mask(raw)["masked_text"] == expected


@pytest.mark.parametrize("raw, expected", [
    # 메신저: '=', 여는 괄호·화살표 뒤의 ID, 홀로 쓴 '톡', 같은 ID가 또 나옴
    ("상담문의 카+? ID = abc321친구 추가 후 연락", "상담문의 카+? ID = [메신저1]친구 추가 후 연락"),
    ("카카오톡 (ksm1234) 문의", "카카오톡 ([메신저1]) 문의"),
    ("카톡ID(cons99) 검색", "카톡ID([메신저1]) 검색"),
    ("카톡☞abc123", "카톡☞[메신저1]"),
    ("톡 → abc999cash", "톡 → [메신저1]"),
    ("카톡 ID: hrkim77 입니다. hrkim77 검색", "카톡 ID: [메신저1] 입니다. [메신저1] 검색"),
    # 깨진 스킴, 경로의 한글, 스킴 있는 '.한국'
    ("지원 http:/abc.com/apply?id=hong12", "지원 http:/[링크1: abc.com]"),
    ("htps://abc.com/apply?id=hong12", "htps://[링크1: abc.com]"),
    ("hxxp://abc.com/x?id=1", "hxxp://[링크1: abc.com]"),
    ("https://abc.com/채용?id=hong12에서", "[링크1: abc.com]에서"),
    ("지원 http://구인지원.한국/apply?id=hong12", "지원 [링크1: 구인지원.한국]"),
    # 계좌: 뒤의 은행 이름, 앞의 송금·이체, 빈칸을 둔 하이픈·점
    ("110-123-456789 신한 홍길동", "[계좌1] 신한 홍길동"),
    ("110-123-456789(신한)", "[계좌1](신한)"),
    ("송금 110-123-456789", "송금 [계좌1]"),
    ("계좌 110 - 123 - 456789", "계좌 [계좌1]"),
    ("계좌 110.123.456789", "계좌 [계좌1]"),
    ("신한 110 123 456789 월요일까지 입금", "신한 [계좌1] 월요일까지 입금"),
    # 주소 뒤의 낱말은 단위가 아님
    ("근무지 서울 강남구 테헤란로 123 주차 가능", "근무지 [주소1] 주차 가능"),
    ("서울 강남구 테헤란로 123 월~금 근무", "[주소1] 월~금 근무"),
    # 전화: 050X 안심번호, 이중 빈칸, 가운뎃점, 수학 기호 숫자
    ("매장 0507-1234-5678", "매장 [전화1]"),
    ("010  1234  5678", "[전화1]"),
    ("010·1234·5678", "[전화1]"),
    ("010ㆍ1234ㆍ5678", "[전화1]"),
    ("𝟎𝟏𝟎-𝟏𝟐𝟑𝟒-𝟓𝟔𝟕𝟖", "[전화1]"),
    # 주민: 붙여 쓴 외국인등록번호, 이중 빈칸
    ("외국인등록번호 9001015234567", "외국인등록번호 [주민1]"),
    ("주민번호 900101  1234567", "주민번호 [주민1]"),
    # 전각 영문 이메일
    ("ｈｒ＠ａｂｃ．ｃｏｍ", "[이메일1]"),
    # 이름: 칸 이름 뒤 '입니다'·조사, 성명·대표자·수령인, 같은 이름이 또 나옴
    ("담당자: 김민수입니다", "담당자: [이름1]입니다"),
    ("예금주:김철수입니다", "예금주:[이름1]입니다"),
    ("이름 : 홍길동입니다", "이름 : [이름1]입니다"),
    ("성명: 박지훈", "성명: [이름1]"),
    ("수령인: 최유진", "수령인: [이름1]"),
    ("김민수 과장입니다. 김민수에게 연락", "[이름1] 과장입니다. [이름1]에게 연락"),
    # 가리지 않음: 띄어 쓴 단위, 범위, 날짜, 조사
    ("지하철로 10 분 거리", "지하철로 10 분 거리"),
    ("1800~2400만 원", "1800~2400만 원"),
    ("2026.12.05 시작", "2026.12.05 시작"),
    ("톡으로 100만원", "톡으로 100만원"),
    ("naver.me/xYz12와", "[링크1: naver.me]와"),
])
def test_shapes_from_masking_review(raw, expected):
    assert mask(raw)["masked_text"] == expected


def test_same_name_label_and_clean_map():
    out = mask("상담원: 이소연이 안내합니다. 이소연에게 물어보세요")
    assert out["masked_text"] == "상담원: [이름1]이 안내합니다. [이름1]에게 물어보세요"
    assert out["redaction_map"]["[이름1]"] == "이소연"  # 조사 '이'가 이름에 붙지 않음


def test_check_links_rejects_space_inside():
    from agent.privacy import check_links

    assert check_links(["evil-apply.com", "good.com"]) == ["evil-apply.com", "good.com"]
    with pytest.raises(ValueError):
        check_links(["evil-apply.com good.com"])


@pytest.mark.parametrize("raw", [
    "쇼핑몰 주문 담당자입니다. 정상 주문 접수됩니다",  # 흔한 말을 이름으로 보고 퍼뜨리지 않음
    "홍보 팀장 안내", "정산 담당자", "마케팅 담당자", "서울 팀장",
])
def test_department_words_are_not_names(raw):
    assert "[이름" not in mask(raw)["masked_text"]


@pytest.mark.parametrize("raw", [  # 실제 공공기관 공고에서 이름으로 가렸던 말
    "청년인턴 경력자 및 기획재정부장관이 정하는 자", "국방부장관 표창",
    "1. 차량분야 소장 <다음>", "2. 차량분야 팀장 <다음>", "전담직위(안전보건팀장) 채용", "창업보육매니저 : 직무 관련 자격증",
    "정보보호 관리체계 인증심사원 자격", "실무원(사무) - 기계식주차장 검사", "담당직무 : 지하주차장 전기차",
    "현장 기간제사원 채용", "의료기관에서 진료과장 또는", "취업지원상담사: 해당 전문 분야", "도착분에 한함 방법 담당자 이메일",
])
def test_posting_words_are_not_names(raw):
    assert "[이름" not in mask(raw)["masked_text"]


@pytest.mark.parametrize("raw, expected", [
    ("남궁민수 과장님", "[이름1] 과장님"),  # 네 글자는 두 글자 성씨일 때
    ("담당자: 제갈소율", "담당자: [이름1]"),
    ("예금주: 선우재덕", "예금주: [이름1]"),
    ("박지영과장입니다", "[이름1]과장입니다"),
    ("담당자 김민수 팀장에게 연락", "담당자 [이름1] 팀장에게 연락"),
])
def test_names_with_titles_still_masked(raw, expected):
    assert mask(raw)["masked_text"] == expected
