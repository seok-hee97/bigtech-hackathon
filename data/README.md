# data/

보이스피싱·스미싱 탐지 에이전트에서 쓰는 데이터입니다. 데이터마다 어디에 쓰는지는 [기획서](../docs/project_plan.md)의 5장과 부록 B에 있습니다.

## 먼저 지킬 것

- **데이터 파일은 git에 올리지 않습니다.** `.gitignore`가 `data/`를 막아 두었고, 올라가는 것은 이 README와 `data/split/`(글 ID만 적은 파일)뿐입니다. 데이터는 아래 [받는 방법](#받는-방법)을 보고 각자 받습니다.
- **다시 배포하지 않습니다.** 대부분 영리 금지(NC) 조건입니다. 상금이 걸린 대회에서 써도 되는지는 주최 측에 확인 중입니다 (기획서 7.3).
- **RunPod에는 가린 학습 데이터만 올리고, 학습이 끝나면 지웁니다.**
- **AI Hub 데이터는 쓰지 않습니다.** 받아 둔 파일도 다른 팀원에게 넘기거나 RunPod에 올리거나 Claude에 보내지 않습니다.
- 발표 자료와 화면 아래에 [출처 표시](#출처-표시)를 적습니다.

## 한눈에 보기

| 폴더·파일 | 데이터 | 언어 | 수 | 라이선스 | 기획서에서 쓰는 곳 |
|---|---|---|---|---|---|
| `kor-smishing-message/` | 한국어 스미싱 문자 | 한국어 | 18,270행 | CC BY-NC-SA 4.0 | KcELECTRA 학습·시험, Gemma '해당 없음' 학습, 에이전트 시험의 정상 글과 사기 일부 |
| `laworder/` | Law&Order 경찰 벤치마크 | 한국어 | 문자 24,947건, 통화 23,766조각 | CC BY-NC 4.0 | Gemma 종류·신호 학습과 시험, KcELECTRA 다른 출처 시험, 에이전트 시험의 사기 글 |
| `kisa_phishing_url/` | KISA 피싱사이트 주소 | 주소 목록 | 27,582행 | 이용허락범위 제한 없음 | 링크 조사 |
| `police_vishing_stats/` | 경찰청 보이스피싱 현황 | 한국어 | 2016~2025년 | 이용허락범위 제한 없음 | 2장 문제 정의 |
| `2026년형 금융사기 … 합성 데이터셋/` | AI Hub KR-MOB-SMISHING v1 | 한국어 | 사건 100개 | CC BY-NC 4.0 | 쓰지 않음 (기획서 부록 B.3) |
| `scambench-kr/` | ScamBench-KR | 한국어 | 160건 | **없음** | 쓰지 않음 (라이선스 없음) |
| `한국언론진흥재단_뉴스빅데이터_메타데이터_보이스피싱_20241231.csv` | 보이스피싱 뉴스 메타데이터 | 한국어 | 11,968행 | 공공누리 4유형 | 쓰지 않음 (참고용) |

## 데이터별 설명

### kor-smishing-message

- **출처:** [Hugging Face jmjmjm3/kor-smishing-message](https://huggingface.co/datasets/jmjmjm3/kor-smishing-message)
- **파일:** `smishing.csv` (UTF-8), `README.md` (데이터 소개 원문)
- **열:**
  - `content`: 문자 글
  - `label`: `정상` 또는 `스미싱`
  - `explanation`: 판단 이유
  - `type`: 8행에만 값이 있음
- **수:** 정상 12,258건, 스미싱 6,012건. 같은 글을 빼면 17,589건 (정상 11,912, 사기 5,677)
- **주의:**
  - 문자를 어디서 모았는지, 정답을 어떻게 붙였는지 적혀 있지 않습니다.
  - `explanation` 열은 맨 앞에 정답이 적혀 있어 쓰지 않습니다.
  - 실종자 안내처럼 개인정보가 든 글이 있으므로, 가린 뒤에 씁니다.

### laworder

- **출처:** [GitHub Heedou/policingai](https://github.com/Heedou/policingai). 데이터 파일은 이 저장소 README에 있는 Google Drive 링크에서 받습니다.
- **파일:**
  - `LawOrder_Dataset.zip`: 원본 전체 (과제 11개)
  - `Law&Order Dataset/`: 보이스피싱 관련 과제 3개만 압축을 풀어 둔 것
  - `repo/`: 원 저장소의 코드와 README

| 과제 (폴더 이름) | 기획서 이름 | 학습 / 조정 / 시험 | 쓰는지 |
|---|---|---|---|
| Deceptive Message Analysis | 문자 종류 | 17,458 / 3,742 / 3,747 | 씀 |
| Fradulent Intention Interpretation | 통화 의도 | 17,188 / 4,298 / 2,280 | 씀 |
| Fradulent Scenario Detection | 통화 구분 | 19,658 / 5,546 / 2,856 | 안 씀 (출처만 보고 정답을 맞힐 수 있음) |

- **주의:**
  - 문자의 정답은 '○○스팸신고내역'(신고 분류)이라, 모두 사기로 확인된 글은 아닙니다.
  - 원래 시험 쪽 3,747건 중 818건이 학습 쪽에도 똑같이 있습니다. 그래서 기획서 부록 B.1대로 처음에 한 번 다시 나눕니다.
  - 통화의 원래 조정 쪽은 통화 파일 878개 중 875개가 학습 쪽과 같은 통화입니다. 그래서 쓰지 않고, 학습 쪽 통화 파일의 10%를 떼어 조정용으로 씁니다.

### kisa_phishing_url

- **출처:** [공공데이터포털, 한국인터넷진흥원_피싱사이트 URL](https://www.data.go.kr/data/15109780/fileData.do)
- **파일:** `한국인터넷진흥원_피싱사이트 URL_20231231.csv` (UTF-8). 열은 `날짜`, `홈페이지주소`입니다.
- **기간:** 2023-01-01 ~ 2023-12-31. 이 공개본은 2023년 것이 가장 최신입니다.
- **주의:** 짧은 주소 서비스의 호스트(t.ly, han.gl, naver.me 등)가 많고 kakao.com도 있습니다. 짧은 주소 서비스와 큰 서비스는 호스트만 같다고 피싱 주소로 보지 않습니다. 두 목록은 `rules/shorteners.txt`, `rules/big_services.txt`에 둡니다 (기획서 부록 B.5 ⑥).

### police_vishing_stats

- **출처:** [공공데이터포털, 경찰청_보이스피싱 현황](https://www.data.go.kr/data/15063815/fileData.do)
- **파일:** `경찰청_보이스피싱 현황_20251231.csv`. 글자 코드가 **CP949**라서 열 때 맞춰야 합니다.
- **열:** 연도, 그리고 기관사칭형·대출사기형 각각의 발생건수, 피해액(억 원), 검거인원
- **2025년 합계:** 23,360건, 1조 2,578억 원

### AI Hub KR-MOB-SMISHING v1

- **출처:** [AI Hub, 2026년형 금융사기 대응 중심 한국 모바일 스미싱·피싱 탐지 훈련·평가용 합성 데이터셋](https://aihub.or.kr/aihubdata/data/view.do?&aihubDataSe=extrldata&dataSetSn=71983). 기관 제공 데이터이고 2026-08-25에 공개되었습니다.
- **파일:** `1.데이터/1.개방데이터/KR-MOB-SMISHING-100-v1.zip` (압축은 풀지 않음). 안에 들어 있는 것:
  - 사건 JSON 100개
    - `inc-MOB-MAL-*`: 사기 37개
    - `inc-MOB-BEN-*`: 정상 63개 (사기처럼 보이는 정상 32개, 그냥 정상 31개)
  - README, LICENSE, 평가 스크립트
- **내용:** 합성 데이터입니다. 사건마다 보안 기록(SIEM 이벤트)이 평균 10개 있고, 문자 예시와 링크가 넘어가는 경로가 들어 있습니다.
- **기획서에서는 쓰지 않습니다.** 사건 100개뿐이고 보안 기록 중심이라 문자 글이 적습니다. 헷갈리는 정상 문자는 kor-smishing에서 뽑습니다 (약 590건).
- **주의:** 내국인이 본인 이름으로 신청해서 받습니다. AI Hub 이용 정책(제3자 제공 금지, 국외 반출은 별도 합의)도 함께 지킵니다.

### scambench-kr

- **출처:** [Hugging Face corrision/ScamBench-KR](https://huggingface.co/datasets/corrision/ScamBench-KR)
- **파일:**
  - `data/*_inputs.jsonl`: 입력
  - `data/*_gold.jsonl`: 정답
  - 각각 all / dev / test로 나뉘어 있고, 그 밖에 `docs/`, `prompts/`
- **수:** 160건
  - 사기 120건 (12종류 × 10건)
  - 사기가 아닌 글 40건 (그중 헷갈리는 정상 16건)
  - dev 60건 / test 100건
- **내용:** 공공기관 발표를 바탕으로 다시 만든 합성 글입니다.
- **주의:** **라이선스가 어디에도 없어서, 쓸 권리를 받은 상태가 아닙니다.** 기획서에서는 학습에도 시험에도 쓰지 않습니다 (부록 B.3). 새로 받을 필요도 없습니다.

### 한국언론진흥재단 보이스피싱 뉴스 메타데이터

- **출처:** [공공데이터포털, 한국언론진흥재단_뉴스빅데이터_메타데이터_보이스피싱](https://www.data.go.kr/data/15156238/fileData.do) (빅카인즈)
- **내용:** 2024-01-01 ~ 2024-12-31 기사 11,968건의 일자, 언론사, 제목, 분류, 개체명, 키워드입니다. 기사 본문은 없습니다.
- **라이선스:** 공공누리 4유형 (출처 표시, 상업적 이용 금지, 변경 금지)
- **기획서에서는 쓰지 않습니다.**

## 받는 방법

아래 명령은 `data/` 폴더 안에서 실행합니다.

```bash
# kor-smishing-message
mkdir -p kor-smishing-message
curl -L -o kor-smishing-message/smishing.csv \
  https://huggingface.co/datasets/jmjmjm3/kor-smishing-message/resolve/main/smishing.csv

# Law&Order (약 200MB). 압축을 풀면 과제 11개가 나옵니다.
mkdir -p laworder
curl -L -o laworder/LawOrder_Dataset.zip \
  "https://drive.usercontent.google.com/download?id=16RTs00zWr1H8vFOU0Wgt0IklXAoDyXNN&export=download&confirm=t"
```

- **공공데이터포털 3개** (KISA, 경찰청, 언론진흥재단): 위 출처 페이지에서 '다운로드' 버튼을 누릅니다.
- **AI Hub, ScamBench-KR:** 기획서에서 쓰지 않으므로 받지 않아도 됩니다.

## 받지 않은 데이터

| 데이터 | 받지 않은 이유 |
|---|---|
| AI Hub 콜센터 질의-응답 데이터 (dataSetSn=98, 금융·보험 상담 통화 포함) | 본인이 로그인해서 신청해야 하고, 기획서에서 쓰지 않음 (부록 B.3) |
| 금융감독원 보이스피싱 음성 | 영리 목적으로 쓰려면 금감원의 사전 허락이 필요함 |
| KorCCVi | 원 데이터(금감원, AI Hub)의 권리를 다시 허락받지 않았고 재배포가 금지됨. 사기는 금감원, 정상은 AI Hub에서만 와서 출처만 보고 정답을 맞힐 수 있음 |
| KorCCVi의 IEEE DataPort 판 | 위와 같은 원 데이터 권리 문제가 있음 |
| ClovaCall | 학술 기관 소속만 신청할 수 있고 데이터 수정이 금지됨. 사기 통화가 없음 |
| LREC 2026 보이스피싱 벤치마크 | 공개 링크를 찾지 못함 |

## 출처 표시

발표 자료와 화면 아래에 적습니다. '바꾼 점'은 우리가 원본에서 바꾼 내용입니다.

- kor-smishing-message, jmjmjm3 (Hugging Face), CC BY-NC-SA 4.0. 바꾼 점: 개인정보 가림, 같은 글 제거, 다시 나눔
- Law&Order, Heedou (GitHub Heedou/policingai), CC BY-NC 4.0. 바꾼 점: 개인정보 가림, 같은 글 제거, 다시 나눔
- 한국인터넷진흥원 피싱사이트 URL, 경찰청 보이스피싱 현황 (공공데이터포털)
