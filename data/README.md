# data/

청년 구직 사기 탐지·검증 에이전트에서 쓰는 데이터입니다. 데이터마다 어디에 쓰는지는 [기획서](../docs/project_plan.md)의 5장과 부록 B에 있습니다.

## 먼저 지킬 것

- **데이터 파일은 git에 올리지 않습니다.** 크기가 크고 가리지 않은 원래 글이 있기 때문입니다. `.gitignore`가 `data/`를 막아 두었고, 올라가는 것은 이 README와 `data/split/`(글 ID·라벨·나눔, 보도 URL)뿐입니다. 데이터는 아래 [받는 방법](#받는-방법)을 보고 각자 받습니다.
- **CC BY-NC 4.0 데이터(Law&Order, SCAMBENCH)는 학습, 시험, 배포에 씁니다.** 이 프로젝트는 영리 서비스가 아니기 때문입니다 (기획서 5장). 가공한 데이터나 학습한 모델을 공개할 때는 비영리 조건과 [출처 표시](#출처-표시)를 지킵니다.
- **EMSCAD는 시험에만 쓰고 다시 배포하지 않습니다.** 원본에 라이선스 표시가 없습니다.
- **학습 환경에는 가린 학습 데이터만 올리고, 학습이 끝나면 지웁니다.**
- **시나리오 시험 글(`data/eval/`)은 어떤 학습에도 넣지 않습니다.**
- 출처 표시는 아래 [출처 표시](#출처-표시)와 Hugging Face 카드에 모두 적습니다. 화면 아래에는 조회에 쓰는 데이터와 이름 가리기 모델(bespin-global/klue-roberta-base-ner, CC BY-NC 4.0, `LOCAL_NER=off`이면 적지 않음)만 적고, Law&Order·잡알리오(KcELECTRA 학습)는 A 구성일 때만 적습니다 (구현 상세 명세 3.2).

## 한눈에 보기

| 폴더 | 데이터 | 언어 | 수 | 라이선스 | 기획서에서 쓰는 곳 |
|---|---|---|---|---|---|
| `laworder/` | Law&Order의 구인구직 스팸 문자 | 한국어 | 1,308건 (같은 글을 빼면 1,182건) | CC BY-NC 4.0 | KcELECTRA 학습(사기 쪽), T2 |
| `t3/scambench/` | SCAMBENCH (전체를 받고 Employment만 씀) | 영어 | 전체 사기 1,836 / 정상 1,834. Employment 사기 566 / 정상 899 | CC BY-NC 4.0 | T3 |
| `t3/fake_job_postings.csv` | EMSCAD 채용공고 (선택, 받지 않음) | 영어 | 17,880건 (사기 866). 받으면 400건만 씀 | 표시 없음. 시험에만 | T3 보조 |
| `jobalio/` | 잡알리오 공공기관 채용정보 | 한국어 | API, 하루 1,000건 | 제한 없음 | KcELECTRA 학습(정상 쪽), T2 |
| `kisa_phishing_url/` | KISA 피싱사이트 주소 2024 (`한국인터넷진흥원_피싱사이트_20241231.csv`) | 주소 목록 | 131,752개 | 제한 없음 | 링크 확인 |
| `nps/` | 국민연금 가입 사업장 월별 파일 (`국민연금공단_국민연금 가입 사업장 내역_20261123.csv`) | 한국어 | CSV | 제한 없음 | 국민연금 API가 멈출 때 대신 조회 |
| `eval/` | 시나리오 시험 글 60, 조정용 20 (`scenarios.jsonl`) | 한국어 | 80건 | Claude 초안 (`writer`·`checker` 칸) | T1, 규칙 맞추기 (부록 B.4) |
| `synthetic/` | 합성 글 (Gemma 4 31B로 만듦). 추가 학습의 `extra.jsonl`(헷갈리는 정상 100건)과 모두 표시한 `check_extra.csv`도 (표시: Claude, 틀림 1건) | 한국어 | 600건 (틀림 4건을 빼고 596건을 학습에 씀) + 추가 100건 (1건을 빼고 99건) | 팀이 만든 글 | KcELECTRA 학습만 |
| `split/` | 나눈 글 ID, T2 ID, 보도 나눔 (git에 올림) | - | `split.csv` 2,015줄 (Law&Order 1,027 + 잡알리오 988), `t2.csv` 199줄 | - | 2단계 (부록 B.2) |
| `processed/` | 정리하고 가린 학습·조정·시험 글 | 한국어 | 위와 같음 | 원래 데이터를 따름 | 학습에 올림 |
| `reports.txt` | 출처 보도 목록 (한 줄에 URL 하나, `#` 뒤는 메모) | - | 72건 (카드 쪽 37 / T1 쪽 35. 카드와 같은 사건을 다룬 보도는 다른 매체라도 카드 쪽) | Claude 초안 | 수법 카드 쪽 / T1 쪽 나누기 (`split/reports.csv`) |
| `cards.jsonl` | 수법 카드 ('카드' 쪽 보도로만) | 한국어 | 30개 | Claude 초안 | 합성 글 (부록 B.3) |
| `eval/normal50.jsonl` | 정상 제안 `{"id", "text"}` (번호를 0으로 바꾼 판은 Hugging Face 평가 저장소 `inputs/`) | 한국어 | 50건 | Claude 초안 | KcELECTRA 기준값만 (학습에 넣지 않음) |
| `eval/hard_eval.jsonl` | 추가 학습의 새 시험 글 `{"id", "label", "kind", "text", "writer", "checker"}` (번호를 0으로 바꾼 판은 Hugging Face 평가 저장소 `inputs/`) | 한국어 | 60건 (정상 40 / 사기 20) | Claude 초안 | `train.compare`와 보조 시험: 규칙만·C, A는 계산 (`python -m eval.run --set hard`, 기획서 6.2 'A'). 학습·기준값에는 넣지 않음 (`--prepare`가 가려 비슷한 학습 글을 빼는 데 씀) |
| `eval/team.jsonl` | 팀이 Claude 없이 쓸 시험 글의 틀 `{"id", "scam", "text", "source", "writer"}` (로컬에만) | 한국어 | 빈 줄 10개 (`python -m eval.team --template`) | 글을 쓰지 않음 (기획서 '한 장 요약'의 '하지 않은 것') | 쓰지 않음 (`eval.run --set team`용) |
| `rag/` | 공식 예방 안내 본문 `docs.jsonl` (`python -m agent.rag --fetch`, 목록은 `rules/guides.csv`) | 한국어 | 35개 | 표시 없음 20, 공공누리 4유형 13, 1유형 2. git에 올리지 않음 | 공식 안내 찾기 (선택, 12단계) |
| `eval/captures/` | 캡처 5장과 옮긴 정답 글 (`c01.png` + `c01.txt`, 지어낸 대화) | 한국어 | 5장 | Claude 초안 | 캡처 확인 (`python -m eval.capture`, 12단계) |
| `rdap/` | RDAP 서버 목록 캐시 (링크 확인이 자동으로 만듦) | - | - | - | 링크 확인 |
| `eval/rag_questions.jsonl` | 공식 안내 찾기 질문 (가린 글 모양) | 한국어 | 20개 | Claude 초안 | 공식 안내 찾기 확인 (`python -m eval.rag`, 12단계) |
| `upload/` | `normal50.jsonl`, `refs.json`: 팀이 쓴 정상 50건과 시나리오를 서비스의 `mask`로 가린 것 (`python -m train.kcelectra --prepare`) | 한국어 | - | Claude 초안 | 학습에 올림 (기준값, `--final`의 비슷한 글 빼기) |
| `bundle/` | 학습 환경에 올리는 묶음과 받는 묶음 (`python -m train.bundle`, `--back`) | - | - | - | 원래 글과 `.env`는 넣지 않음 (`train/bundle.py`가 확인) |

**Claude 검토 (LLM-as-judge):** 'Claude 초안'인 시험 글(시나리오 60 + 조정 20, 정상 50건, 새 시험 글 60건), 보도 목록 72건, 수법 카드 30개, RAG 질문 20개, 캡처 5장을 Claude가 다시 읽고 통과 / 고칠 것 / 라벨 의심으로 판정. 사람 확인은 아님. 라벨을 뒤집자는 시험 글은 없었고, 글과 정답은 고치지 않음. 요약과 한계는 기획서 부록 B.4, 판정 파일은 Hugging Face 평가 저장소(`cycloevan/youth-job-scam-eval`)의 `judge/`에 있습니다.

## 데이터별 설명

### laworder

- **출처:** [GitHub Heedou/policingai](https://github.com/Heedou/policingai). 데이터 파일은 이 저장소 README에 있는 Google Drive 링크에서 받습니다.
- **쓰는 것:** 문자 종류 과제(`Deceptive Message Analysis`)의 '구인구직 스팸신고 내역'만 씁니다.
- **주의:**
  - 정답은 신고 분류라, 모두 사기로 확인된 글은 아닙니다.
  - 대부분 재택 부업·리뷰 모집입니다. 다른 5개 유형은 합성 글과 시나리오로 채웁니다 (부록 B.1).
  - 원래 시험 쪽 글이 학습 쪽에도 똑같이 있습니다. 그래서 원래 나눔은 쓰지 않고 처음에 한 번 다시 나눕니다 (부록 B.2).
  - 신고 흔적(`SMS/-`, `MMS 스팸신고`, `_x000D_`)은 지우고, 발신 표시는 서비스와 같은 `mask`가 지웁니다 (5장 전처리).

### scambench

- **출처:** [Hugging Face Shouninger/ScamBench](https://huggingface.co/datasets/Shouninger/ScamBench), 논문 [SCAMBENCH (EMNLP 2026 Findings)](https://aclanthology.org/2026.findings-emnlp.404/)
- **무엇인가:** 피해자 신고에서 모은 실제 사기 메시지와 정상 메시지를 담은 영어 벤치마크입니다. 사기 글마다 단서를 줄여 다시 쓴 글과 사람이 붙인 주석이 있습니다.
- **받기 전:** Hugging Face에서 로그인하고 데이터 페이지의 이용 조건에 동의합니다 (자동 승인). `.env`의 `HF_TOKEN`을 씁니다.
- **받은 파일 (`t3/scambench/`, 14개, 약 10MB, 2026-12-05):** 유형마다 CSV 하나씩, 그리고 `LICENSE`와 데이터 카드 `README.md`.

  | 유형 (파일 이름) | 사기 `Scam/` | 정상 `Non-scam/` |
  |---|---|---|
  | **Employment (구직)** | **566** | **899** (Indeed 공고) |
  | Lottery | 364 | 12 |
  | Tech_support | 305 | 908 |
  | Imposter | 293 | 9 |
  | Advance_loan_fee | 269 | 없음 |
  | Investment | 39 | 6 |
  | 합계 | 1,836 | 1,834 |

- **열:** 사기 파일은 `description`(원래 글), `rewrite_description`(단서를 줄여 다시 쓴 글), `annotation`(JSON: 설득 전략 P1–P7, 위험 신호 R1–R9, 심각도 4단계), `dollars_lost`, `location`, `date_reported`, `business_name_used`, `category`. 정상 파일은 `description`과 `category`뿐입니다.
- **쓰는 것:** Employment 사기와 정상에서 각 200건 (시드 순서). `--rewrite`면 사기 쪽에 `rewrite_description`을 씁니다 (566건 모두 있음). 다른 5개 유형은 받아만 두고 쓰지 않습니다. 구직 사기가 아니고, 영어라 KcELECTRA 학습에도 넣을 수 없습니다. `LICENSE`와 데이터 카드는 출처 표시의 근거로 둡니다.
- **주의:**
  - 정상 Employment는 Indeed 공고라 사기 글보다 훨씬 깁니다. 뽑은 400건 중 112건이 4,000자에서 잘립니다 (길이로도 갈릴 수 있음).
  - 데이터 카드에는 `Advance_fee_loan.csv`로 적혀 있지만 실제 파일 이름은 `Advance_loan_fee.csv`입니다.
  - 한국어 ScamBench-KR과는 다른 데이터입니다.

### emscad (선택)

- **출처:** [Vidros 외 2017](https://www.mdpi.com/1999-5903/9/1/6), [Kaggle 복사본](https://www.kaggle.com/datasets/shivamb/real-or-fake-fake-jobposting-prediction)
- **쓰는 것:** 같은 틀의 공고를 묶어 한 건만 남기고, 사기 200 / 정상 200을 뽑습니다.
- **주의:** 원본에 라이선스 표시가 없습니다. Kaggle 복사본의 CC0은 올린 사람의 표시입니다. 그래서 **시험에만 쓰고 다시 배포하지 않습니다.**

### jobalio

- **출처:** [공공데이터포털 15125273, 공공기관 채용정보 (잡알리오)](https://www.data.go.kr/data/15125273/openapi.do)
- **받는 법:** `.env`에 `DATA_GO_KR_KEY`를 넣고 `python -m train.jobalio` (아래 [받는 방법](#받는-방법)의 명령).
- **받은 것 (2026-12-05):** 1,000건 (기관 169곳, 공고일 2026-03 ~ 2027-02), 같은 글을 빼고 988건 (기관 이름을 지우자 같은 글이 된 1건 포함). `raw/`에 응답을 그대로 두고 `postings.jsonl`(`id`, `inst`, `text`, `text_named`)은 `--build`로 다시 만듭니다.
- **글:** 제목, 모집 조건 한 줄(구분·고용 형태·지역·분야·학력), 지원 자격, 우대, 전형 방법. 1,200자에서 칸 경계로 자릅니다 (중간 650자). 결격사유는 칸째 빼고, 본문에서는 결격사유·법정 취업제한 마디만 뺍니다 (공고마다 거의 같은 법정 문구. 쉼표·'로서'로 나눈 마디 단위라 같은 줄의 국적·학력·나이 조건은 남음). 기관 이름은 제목·본문에서도 지우고 ('(주)'·'재단법인'·'학교법인' 등을 뗀 이름도), 기관이 자기를 부르는 '공단·공사·재단'은 '회사'로 바꿉니다 ('공사관리관'·'공사 현장' 같은 말은 그대로). '공공기관 이름 = 정상'으로 배우지 않게 하려는 것입니다 (명세 4.4). 학습·나누기·로컬 모델은 이름을 지운 `text`를 쓰고, T2에서 언어 모델(규칙만·B·C)에는 실제 공고처럼 기관 이름이 있는 `text_named`를 줍니다 (이름이 없으면 '회사 정보 숨김'이 잘못 켜지므로).
- **주의:** 공문 말투라 정상 쪽에 사람이 보내는 말투의 합성 글을 섞습니다. T1에 쓴 기관의 공고는 학습에서 뺍니다 (시나리오의 `inputs.company`에 `instNm`을 그대로). 근로복지공단(89건) 같은 큰 기관이 많습니다.

### kisa_phishing_url

- **출처:** [공공데이터포털 15143094, 한국인터넷진흥원 피싱사이트 URL (2024)](https://www.data.go.kr/data/15143094/fileData.do)
- **주의:** 짧은 주소 서비스의 호스트가 많습니다. 링크는 호스트만이 아니라 전체 주소(호스트 + 경로)로 비교합니다 (부록 A.4). 2024년 목록이라 새로 만든 사기 주소는 거의 없습니다.
- 폴더에는 2024년 파일만 둡니다 (도구는 폴더의 CSV를 모두 읽음. UTF-8과 CP949를 차례로 열어 보고, '홈페이지주소' 열이 없거나 열리지 않는 파일이 있으면 모두 '없음'이 되지 않게 조회 실패로 셈).

### nps

- **출처:** [공공데이터포털 15083277, 국민연금 가입 사업장 내역 (월별 파일)](https://www.data.go.kr/data/15083277/fileData.do)
- **주의:** 법인 3명 이상, 개인사업장 10명 이상만 들어 있습니다. 없다는 것만으로는 위험 요소로 세지 않습니다 (부록 A.2).

## 받는 방법

아래 명령은 `data/` 폴더 안에서 실행합니다.

```bash
# Law&Order (약 200MB). 압축을 풀면 과제 11개가 나옵니다.
mkdir -p laworder
curl -L -o laworder/LawOrder_Dataset.zip \
  "https://drive.usercontent.google.com/download?id=16RTs00zWr1H8vFOU0Wgt0IklXAoDyXNN&export=download&confirm=t"
unzip laworder/LawOrder_Dataset.zip -d laworder
# 쓰는 파일: laworder/Law&Order Dataset/Deceptive Message Analysis/Deceptive_Message_Analysis_v1_{train,dev,test}.json
```

- **SCAMBENCH:** Hugging Face에서 이용 조건에 동의한 뒤, 프로젝트 폴더에서 `python -m eval.t3 --download`. `.env`의 `HF_TOKEN`으로 저장소 전체를 `data/t3/scambench/`에 받습니다.
- **공공데이터포털 파일 2개** (KISA 2024, 국민연금 월별): 위 출처 페이지에서 '다운로드' 버튼을 누릅니다.
- **EMSCAD (선택):** Kaggle 페이지에서 로그인하고 받아 `fake_job_postings.csv`를 `t3/`에 둡니다.
- **잡알리오:** API로 받습니다. 프로젝트 폴더에서 `python -m train.jobalio --peek`으로 항목 이름을 먼저 보고, `python -m train.jobalio --pages 10`으로 받습니다.
- **Hugging Face에서 받기 (이 프로젝트가 쓴 그대로):** `cycloevan/youth-job-scam-ko`의 `raw/`에 Law&Order '문자 종류' 과제 파일 3개(원본 그대로)와 2026-12-05에 받은 잡알리오 응답 10쪽·`postings.jsonl`(전화·팩스 번호와 이메일만 가림)이 있습니다. API 결과는 날마다 바뀌어 같은 1,000건을 다시 받기 어렵습니다. 가린 응답으로 `--build`와 `train.split`을 다시 돌려도 `postings.jsonl`과 `processed/`의 잡알리오 글은 같습니다. 프로젝트 폴더에서:

```bash
hf download cycloevan/youth-job-scam-ko --repo-type dataset --local-dir /tmp/ko
hf download cycloevan/youth-job-scam-eval --repo-type dataset --local-dir /tmp/ev
cp -r /tmp/ko/processed /tmp/ko/synthetic /tmp/ko/cards.jsonl data/
mkdir -p "data/laworder/Law&Order Dataset/Deceptive Message Analysis" data/jobalio/raw data/eval
cp /tmp/ko/raw/laworder/*.json "data/laworder/Law&Order Dataset/Deceptive Message Analysis/"
cp /tmp/ko/raw/jobalio/list_*.json data/jobalio/raw/ && cp /tmp/ko/raw/jobalio/postings.jsonl data/jobalio/
cp -r /tmp/ev/inputs/* data/eval/      # 시나리오, 새 시험 글, 정상 50건, RAG 질문, 캡처
```

  - 시험 결과 폴더(`t1/`, `t2/`, `hard/` …)는 `/tmp/ev`에 있습니다 (README '시험'의 폴더 이름과 같음)
- **나누기:** 받은 뒤 프로젝트 폴더에서 `python -m train.split`. `split/`과 `processed/`를 다시 만들고, 이미 나눈 Law&Order 글의 쪽은 바뀌지 않습니다.

## 쓰지 않는 데이터

- 스미싱·보이스피싱 데이터(한국어 스미싱 문자, ScamBench-KR, AI Hub, 경찰청 통계 등)는 쓰지 않습니다. 이유는 기획서 부록 B.5

## 출처 표시

여기와 Hugging Face에 올린 모델·데이터·평가 결과의 소개 문서에 적습니다 (화면 아래에는 위의 '먼저 지킬 것'처럼 일부만). '바꾼 점'은 우리가 원본에서 바꾼 내용입니다.

- Law&Order, Heedou (GitHub Heedou/policingai), CC BY-NC 4.0. 바꾼 점: 구인구직 문자만 고름, 개인정보 가림, 같은 글 제거, 다시 나눔
- SCAMBENCH, Hugging Face Shouninger/ScamBench (EMNLP 2026 Findings), CC BY-NC 4.0. 바꾼 점: Employment만 고름
- EMSCAD, Vidros 외 2017 (시험에만 씀)
- 이름 가리기 모델: bespin-global/klue-roberta-base-ner (Hugging Face, KLUE 개체명으로 학습), CC BY-NC 4.0. 바꾼 점: 없음 (그대로 씀, 사람 이름만 고름)
- 기반 모델: beomi/KcELECTRA-base-v2022 (Hugging Face), MIT. 바꾼 점: 구직 사기 분류로 학습 (`models/`)
- 합성 글을 만든 모델: Gemma 4 31B (Google, Ollama로 돌림), Apache-2.0. 바꾼 점: 없음 (만든 글만 학습에 씀)
- 한국인터넷진흥원 피싱사이트 URL, 국민연금 가입 사업장 내역, 공공기관 채용정보 (공공데이터포털)
