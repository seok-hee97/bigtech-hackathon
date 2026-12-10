# 이 일자리, 확인해줘 (청년 구직 사기 탐지·검증 에이전트)

받은 채용공고·문자·메신저 대화·링크를 넣으면, 에이전트가 회사·링크·근무지를 공공 데이터로 확인하고 **위험도, 근거와 출처, 상황별 대응 절차**를 보여 줍니다.

설계와 평가: [기획서](docs/project_plan.md) · 구현: [구현 상세 명세](docs/implementation_spec.md) · 발표: [발표 자료](docs/presentation.pdf)

## 한눈에

| 항목 | 내용 |
|---|---|
| 문제 | 청년이 구직 중 돈·명의를 잃거나 모르고 범죄(현금 수거·전달, 명의 대여)에 가담함. 첫 연락은 정상 구인처럼 보여 링크·번호만 보는 기존 도구로는 잡기 어려움 |
| 대상 | 알바·부업·첫 취업·해외 취업 제안을 받은 19~34세 청년 |
| 유형 | 부업·팀미션, 선입금, 채용 사칭, 명의 대여, 현금 수거·전달, 해외 고수익 취업 |
| 차별점 | 위험 요소 21개마다 법 조항·공식 안내 근거. 위험도는 AI가 아니라 **규칙**이 정함 (같은 근거 → 같은 답). 피해 상황별 공식 대응 절차 |
| 팀 | 장단 (장석희, 장한길) |

## 구조

![전체 시스템 구성](docs/images/architecture-0-overview.png)

- **흐름 (LangGraph):** 받기 → 개인정보 가리기 → 분석 → 확인 → 점수 → 다음 조사 고르기 → 조사·질문 (반복) → 대응. 40초 한도 (로컬 Gemma 4는 90초)
- **조회:** 국세청 사업자 상태, 국민연금 가입 사업장, RDAP 도메인 등록일, KISA 피싱 주소, 외교부 여행경보, 웹 검색, 월드잡플러스
- **화면:** Streamlit
- **그림:** [전체 구조](docs/images/architecture-1-system.png) · [에이전트](docs/images/architecture-2-agent.png) · [기술 스택](docs/images/architecture-3-stack.png) (원본 `docs/*.drawio`)

| 모델 | 역할 | 도는 곳 |
|---|---|---|
| 언어 모델 (`LLM_PROVIDER`) | 위험 분석·근거 문장, 다음 조사 고르기, 웹 검색. 세 모델 모두 같은 코드(`agent/models.py`의 `ChatModel`)로 부름 | 아래 셋 중 하나 |
| ㄴ Claude Haiku 5.5 (`claude`, 기본) | 최종 구성의 모델 | Anthropic API |
| ㄴ GPT `gpt-5.4-mini` (`gpt`) | Claude와 같은 일 (웹 검색은 Responses API) | OpenAI API |
| ㄴ Gemma 4 `gemma4:e4b-it-qat` (`gemma`) | Claude와 같은 일, 웹 검색 없음. 가린 글도 밖으로 나가지 않음 | 로컬 (Ollama) |
| KcELECTRA (직접 학습) | 구직 사기 확률. 조사를 일찍 끝내지 못하게 막고, 회사 정보가 숨겨진 '낮음'을 '주의'로 올림 | 로컬 |
| klue-roberta-base-ner | 규칙이 놓친 사람 이름 가리기 | 로컬 |
| macOS Vision | 캡처 이미지 글 옮기기 | 로컬 |

## 구성 (`SYSTEM_MODE`)

| 구성 | 내용 |
|---|---|
| **A (최종)** | 에이전트 + KcELECTRA. 확률이 높으면 조사를 일찍 끝내지 못하게 막고, 회사 정보가 숨겨진 '낮음'을 '주의'로 올림 (`SYSTEM_MODE=A2`) |
| B | A의 KcELECTRA 자리에 Claude 확률 (비교용) |
| C | Claude만 (비교용) |
| 규칙만 | 에이전트만, 확률 없음 (비교용. 시험 기록의 `B`) |

## 결과

T2: 실제 데이터 (Law&Order 구인구직 신고 문자 100 / 잡알리오 공공기관 공고 99)

| 구성 | 재현율 | F1 | 오경보율 | 건당 시간 (조사·질문 끔) |
|---|---|---|---|---|
| **A** | 88.0% | 93.6% | **0%** | 약 4.1초 |
| B | 85.0% | 91.9% | 0% | 4.3초 |
| C | 100% | 91.7% | 18.2% | 10.5초 |
| 규칙만 | 56.0% | 71.8% | 0% | 3.9초 |

- 목표(재현율 90%, 오경보율 10% 이하) 대비: 오경보율 충족, 재현율 2.0%p 부족
- A와 B의 3건 차이는 Claude 분석을 다시 돌린 차이 (같은 기록이면 사례마다 같음) → 순서 안 매김
- 건당 시간은 조사·질문을 끈 값. A는 기록 + 로컬 추론으로 계산. 조사를 켠 서비스는 규칙만 약 30초
- 한계: T2의 사기 글은 KcELECTRA 학습 데이터와 같은 출처이고 A의 규칙은 T2를 보고 정함. 보조 시험 글은 Claude 초안
- 자세한 표와 해석: 기획서 6.2

T2, 최종 구성 A에서 언어 모델만 바꿈 (`LLM_PROVIDER`)

| 언어 모델 | 정밀도 | 재현율 | F1 | 오경보율 | 놓친 사기 / 오경보 | 건당 시간 |
|---|---|---|---|---|---|---|
| **Claude Haiku 5.5** | 100% | **88.0%** | **93.6%** | 0% | 12 / 0 | 약 4.1초 |
| Gemma 4 `e4b-it-qat` (로컬) | 100% | 77.0% | 87.0% | 0% | 23 / 0 | 약 8.8초 |
| Gemma 4 `e2b-it-qat` (로컬) | 100% | 75.0% | 85.7% | 0% | 25 / 0 | 약 10.5초 |

- 오경보는 언어 모델과 상관없이 0. 언어 모델만(C)은 18.2% · 89.9% · 26.3%
- 재현율 차이는 언어 모델의 분석에서 옴 (KcELECTRA 확률은 같음)

보조 시험, 최종 구성 A

| 언어 모델 | 새 시험 글 F1 · 오경보율 | T1 F1 · 오경보율 (3회) |
|---|---|---|
| **Claude Haiku 5.5** | **90.5% · 7.5%** | **98.6% · 0%** |
| Gemma 4 `e4b-it-qat` (로컬) | 87.0% · 15.0% | 95.8% · 5.6% |
| Gemma 4 `e2b-it-qat` (로컬) | 61.0% · 52.5% | 89.0% · 28.2% (180건 중 13건 오류로 빠짐) |

## 설치

준비물: Python 3.11, 언어 모델 (Anthropic API 키 · `gpt`면 OpenAI API 키 · `gemma`면 [Ollama](https://ollama.com)와 `ollama pull gemma4:e4b-it-qat`), 공공데이터포털 키 (국세청·국민연금·외교부 여행경보·월드잡플러스·잡알리오 활용 신청)

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # ANTHROPIC_API_KEY, DATA_GO_KR_KEY 입력

hf download cycloevan/youth-job-scam-kcelectra --local-dir models/kcelectra
mv models/kcelectra/threshold.json models/kcelectra/report.json models/kcelectra/tfidf.joblib models/

pytest                          # 실제 API 시험은 pytest -m live
```

- 링크·국민연금 확인용 파일(KISA 피싱 주소, 국민연금 가입 사업장)과 시험·학습용 `data/`: [data/README.md](data/README.md) '받는 방법'
- 공식 안내 찾기 (선택): `python -m agent.rag --fetch`

## 실행

```bash
SYSTEM_MODE=A2 TOOL_MODE=fixed streamlit run app.py
```

| `.env` 값 | 선택지 |
|---|---|
| `SYSTEM_MODE` | `A2` (기본, 최종 구성 A) · `B` · `C` |
| `TOOL_MODE` | `live` (실제 조회) · `fixed` (예시 글은 저장한 조회 결과) · `off` (조사·질문 끔) |
| `LLM_PROVIDER` | `claude` (기본) · `gpt` · `gemma` (Ollama) |
| `GPT_MODEL` | 비우면 `gpt-5.4-mini` (`OPENAI_API_KEY` 필요) |
| `GEMMA_MODEL` | 비우면 `gemma4:e4b-it-qat` (`ollama pull gemma4:e4b-it-qat`, 웹 검색 없음, 한도 90초) · 더 작은 `gemma4:e2b-it-qat` |
| `GEMMA_TEMPERATURE` | 비우면 모델 기본값 (1) · 0~2 |
| `CHOOSE_MODE` | `claude` (언어 모델이 조사를 고름) · `fixed` (정해진 순서) |
| `FAKE_MODELS` | 비우면 진짜 모델. `kcelectra,claude,ner`면 키 없이 흐름만 |
| `LOCAL_NER` | `on` · `off` (규칙으로만 가림) |

## 시험

- 먼저 `data/`를 받음 ([data/README.md](data/README.md) '받는 방법')
- 결과 폴더 이름은 [평가 저장소](https://huggingface.co/datasets/cycloevan/youth-job-scam-eval)와 같음 (`t1/`, `t2/`, `hard/`, `t2-bclaude/`, `signal/`)

```bash
python -m eval.scenarios                                  # 시나리오 파일 확인
python -m eval.run --set t2 --out eval/out/t2             # T2: 규칙만·C
python -m eval.run --set hard --out eval/out/hard         # 새 시험 글 60건: 규칙만·C
python -m eval.run --runs 3 --out eval/out/t1             # T1 (시나리오 60건 × 3번)
python -m eval.a2 eval/out/hard eval/out/t2 eval/out/t1   # A 계산
python -m eval.b_claude run --out eval/out/t2-bclaude     # T2: B
python -m eval.metrics eval/out/t1                        # 비교표
```

<details>
<summary>나머지 명령</summary>

```bash
python -m eval.fixed                            # 시나리오의 고정 조회 결과 채우기
python -m eval.run --set t3 --out eval/out/t3   # T3: SCAMBENCH 영어 (python -m eval.t3 --download 먼저)
python -m eval.run --timing 5 --base eval/out/t1   # 실제 API로 구성별 시간
python -m eval.b_claude report eval/out/t2-bclaude --base eval/out/t2
python -m eval.claude_score threshold           # 의미 분석 비교 전: Claude 확률의 기준값
python -m eval.claude_score score eval/out/hard eval/out/t2 eval/out/t1
python -m eval.signal eval/out/t2 eval/out/hard eval/out/t1 --out eval/out/signal
python -m eval.capture --local                  # 캡처 5장 글 옮기기 확인
python -m eval.rag                              # 공식 안내 찾기 확인
```

</details>

## 학습

- 학습한 모델은 위 설치처럼 Hugging Face에서 받음
- 다시 학습: `train/` (데이터 나누기 → Gemma 4 31B 합성 글 → KcELECTRA 학습). 순서는 구현 상세 명세 4.5

## 폴더

```
app.py      Streamlit 화면
agent/      서비스 코드 (graph, nodes, state, rules, privacy, score, tools, models, prompts, ocr, rag, baseline)
rules/      판단·대응 표 (위험 요소, 점수 기준, 대응 절차, 연락처, 질문, 나라)
train/      데이터 나누기, 합성 글, KcELECTRA 학습
eval/       시험과 지표
tests/      pytest
docs/       기획서, 구현 상세 명세, 구조 그림, 발표 자료
data/       데이터 출처와 받는 방법 (data/README.md)
```

## 데이터·모델

| Hugging Face | 내용 |
|---|---|
| [youth-job-scam-kcelectra](https://huggingface.co/cycloevan/youth-job-scam-kcelectra) | KcELECTRA, 기준값 |
| [youth-job-scam-ko](https://huggingface.co/datasets/cycloevan/youth-job-scam-ko) | 가린 학습·조정·시험 글, 합성 글, 잡알리오 원본 응답 |
| [youth-job-scam-eval](https://huggingface.co/datasets/cycloevan/youth-job-scam-eval) | 시험 글, 결과와 사례별 기록 (Gemma 4 결과는 `gemma/`) |

라이선스: 코드 Apache-2.0. `data/split/`, Hugging Face 데이터·모델·평가 결과는 CC BY-NC 4.0 (비영리). 이름 가리기 모델(klue-roberta-base-ner)도 CC BY-NC 4.0. 출처는 [data/README.md](data/README.md).

## 개인정보

- 언어 모델에는 가린 입력만 보냄 (`agent/privacy.py`). `gemma`면 가린 글도 밖으로 나가지 않음
- 사용자 글은 파일에 저장하지 않음
- 화면에 "법률 자문이 아닙니다"와 대한법률구조공단 132 안내
