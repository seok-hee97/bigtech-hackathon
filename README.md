# 이 일자리, 확인해줘 (청년 구직 사기 탐지·검증 에이전트)

받은 채용공고·문자·메신저 대화·링크를 넣으면, 에이전트가 회사·링크·근무지를 공공 데이터로 확인하고 **위험도, 근거와 출처, 상황별 대응 절차**를 보여 줍니다.

- 기준 문서: 기획서 [docs/project_plan.md](docs/project_plan.md) (문서끼리 다르면 이것이 기준), 구현 상세 명세 [docs/implementation_spec.md](docs/implementation_spec.md)
- 상태 (2026-12-07): 기획서 부록 D 1~12단계 구현 완료, **최종 구성 A2** (팀 결정)

## 한눈에

| 항목 | 내용 |
|---|---|
| 문제 | 청년이 구직 중 돈·명의를 잃거나 모르고 범죄(현금 수거·전달, 명의 대여)에 가담함. 첫 연락은 정상 구인처럼 보여 링크·번호만 보는 기존 도구로는 잡기 어려움 |
| 대상 | 알바·부업·첫 취업·해외 취업 제안을 받은 19~34세 청년 |
| 유형 | 부업·팀미션, 선입금, 채용 사칭, 명의 대여, 현금 수거·전달, 해외 고수익 취업 (6개) |
| 차별점 | 위험 요소 21개마다 법 조항·공식 안내 근거. 위험도는 AI가 아니라 **규칙**이 정함 (같은 근거 → 같은 답). 피해 상황별 공식 대응 절차 |
| 팀 | 장단 (장석희, 장한길), 2명 |

## 구조

- **흐름 (LangGraph):** 받기 → 개인정보 가리기 → 분석 → 확인 → 점수 → 다음 조사 고르기 → 조사·질문 (반복) → 대응. 40초 한도
- **조회:** 국세청 사업자 상태, 국민연금 가입 사업장, RDAP 도메인 등록일, KISA 피싱 주소, 외교부 여행경보, 웹 검색, (선택) 월드잡플러스
- **화면:** Streamlit (입력 → 진행 → 질문 → 결과, '지난 확인', 질문에 다시 답하기)

| 모델 | 역할 | 도는 곳 |
|---|---|---|
| Claude Haiku 5.5 (기본) | 위험 분석·근거 문장, 다음 조사 고르기, 웹 검색. `LLM_PROVIDER`로 GPT·로컬 Gemma 4로 바꿀 수 있음 | API |
| KcELECTRA (직접 학습) | 구직 사기 확률. 조사를 일찍 끝내지 못하게 막고, A2에서는 회사 정보가 숨겨진 '낮음'을 '주의'로 올림 | 노트북 (학습은 RunPod) |
| klue-roberta-base-ner | 규칙이 놓친 사람 이름 가리기 (화면만, 시험은 규칙만). 7/20 → 19/20 | 노트북 |
| macOS Vision | 캡처 이미지 글 옮기기 (캡처 5장 평균 99.8점). Claude로 옮기기는 따로 동의할 때만 | 노트북 |

## 구성 (`SYSTEM_MODE`)

| 구성 | 내용 |
|---|---|
| **A2 (최종, 기본값)** | A + 회사 정보가 숨겨진 '낮음'을 KcELECTRA 확률로 '주의'로 올림 |
| A | 에이전트 + KcELECTRA |
| B | A2의 KcELECTRA 자리에 Claude의 '구직 사기 문자일 확률' (12/7). 건당 Claude 호출 1번 더 |
| C | Claude만 (비교용) |

## 결과

**주 벤치마크 T2** (실제 데이터: Law&Order 구인구직 신고 문자 100 / 잡알리오 공공기관 공고 99, 조사·질문 끔)

| 구성 | 재현율 | F1 | 오경보율 | 건당 시간 (중간값) |
|---|---|---|---|---|
| **A2** | 88.0% | 93.6% | **0%** | 약 4.1초 |
| B | 85.0% | 91.9% | 0% | 4.3초 |
| C | 100% | 91.7% | 18.2% | 10.5초 |
| 규칙만 (12/7 전의 B) | 56.0% | 71.8% | 0% | - |

- A2와 B는 같은 날 기록에서 사례마다 같음. 3건 차이는 Claude 분석의 날짜별 차이에서 옴. A2의 장점은 탐지가 아니라 Claude 호출 1번 적음 + API에 기대지 않음
- 목표(재현율 90%, 오경보율 10% 이하) 대비: A2는 오경보율 충족, 재현율 2.0%p 부족
- 보조 시험 (Claude 초안, 사람 확인 전): T1 60건 × 3번 A2 97.2%·0% / C 100%·45.8%, 새 시험 글 60건 A2 95.0%·7.5% / C 100%·67.5%
- 서비스 시간: 실제 API로 T1 정상 글 5건, 모두 40초 안 (최장 39.45초)
- 자세한 표와 해석: 기획서 6.2

**한계**

- T2의 사기 글은 KcELECTRA 학습 데이터와 같은 출처이고, A2 규칙은 T2 결과를 보고 정함 → T2는 A2의 독립 시험이 아님
- T2에서 세 구성은 199건 중 164건이 같은 답 → F1 순서는 우연 범위. 뚜렷한 차이는 오경보율(C 18.2%)뿐
- 보조 시험 글(T1, 새 시험 글, 정상 50건)은 모두 Claude 초안, 사람 확인 전 (12/7 LLM-as-judge 검토는 함)

**남은 것:** 시험 글 사람 확인, 사람 채점(`eval/out/2026-12-06/grading.csv`), 팀이 Claude 없이 쓰는 글 10건(`data/eval/team.jsonl`), 발표

## 설치

준비물: Python 3.11, Anthropic API 키, 공공데이터포털 키

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # ANTHROPIC_API_KEY, DATA_GO_KR_KEY 입력

# A2·A용 KcELECTRA (공개, 로그인 불필요)
hf download cycloevan/youth-job-scam-kcelectra --local-dir models/kcelectra
mv models/kcelectra/threshold.json models/kcelectra/report.json models/kcelectra/tfidf.joblib models/

pytest                          # 전체 (실제 API 시험 제외). 실제 API는 pytest -m live
```

- 공공데이터포털에서 국세청, 국민연금, 외교부 여행경보, 월드잡플러스, 잡알리오를 각각 활용 신청 (기획서 4.3)
- 첫 실행 때 이름 가리기 모델(약 440MB)을 받음. 받지 않으려면 `LOCAL_NER=off`
- `models/`가 없으면 `SYSTEM_MODE=B`로 실행

## 실행

```bash
SYSTEM_MODE=A2 TOOL_MODE=fixed streamlit run app.py   # 시연
```

| `.env` 값 | 선택지 |
|---|---|
| `SYSTEM_MODE` | `A2` (기본) · `A` · `B` · `C` |
| `TOOL_MODE` | `live` (실제 조회) · `fixed` (예시 글은 저장한 조회 결과, 키 없이 시연) · `off` (조사·질문 끔) |
| `LLM_PROVIDER` | `claude` (기본) · `gpt` (`OPENAI_API_KEY`) · `gemma` (Ollama, 웹 검색 안 함) |
| `CHOOSE_MODE` | `claude` (언어 모델이 조사를 고름) · `fixed` (정해진 순서) |
| `FAKE_MODELS` | 비우면 진짜 모델. `kcelectra,claude,ner`면 키 없이 흐름만 (화면에 알림) |
| `LOCAL_NER` | `on` · `off` (규칙으로만 가림) |

- 파일 감시를 꺼 두었으므로 코드를 고친 뒤 화면을 다시 띄움 (`.streamlit/config.toml`)

## 시험

`eval.run`·`eval.metrics`의 'B'는 12/7 전의 B(규칙만)입니다. 12/7의 B는 `eval.b_claude`로 잽니다. `.env`에 `FAKE_MODELS`가 있으면 `--fake` 없이는 멈춥니다 (진짜 모델: `FAKE_MODELS= python -m ...`).

```bash
python -m eval.scenarios                         # 시나리오 파일 확인 (통과해야 시험 시작)
python -m eval.run --set t2                      # T2 (주 벤치마크): 규칙만·C
python -m eval.a2 eval/out/2026-12-07-hard eval/out/2026-12-06-t2 eval/out/2026-12-06   # A2 계산 (API 안 부름)
python -m eval.b_claude run                      # T2: B 실측
python -m eval.b_claude report eval/out/2026-12-07-t2-bclaude --base eval/out/2026-12-06-t2
FAKE_MODELS= python -m eval.run --runs 3 --out eval/out/2026-12-06   # T1 (60건 × 3번)
python -m eval.metrics eval/out/2026-12-06       # 비교표 (tables.md, metrics.json)
```

Claude API 오류는 30초·60초 뒤 다시 하고, 그래도 나면 `errors.jsonl`에 적고 넘어갑니다. 같은 명령을 다시 돌리면 그 사례만 다시 합니다.

<details>
<summary>나머지 시험 명령</summary>

```bash
python -m eval.scenarios --half                 # 30건 대안 (T1 30, 조정용 10, 기획서 7.3)
python -m eval.fixed --dry-run                  # 실제로 조회해 채울 고정 결과
FAKE_MODELS=kcelectra python -m eval.fixed      # 채움 (원래 파일은 scenarios.jsonl.bak)
python -m eval.run --runs 1 --limit 5 --fake    # 가짜 모델로 흐름만
python -m eval.run --runs 1 --limit 5           # 실제 API로 건당 시간 어림
python -m eval.run --set tune --runs 1          # 조정용 20건, 규칙만
python -m eval.run --runs 3 --no-a --out eval/out/2026-12-06-noa   # KcELECTRA 없이
python -m eval.run --runs 3 --half              # 30건 대안
python -m eval.run --set t2 --no-a              # KcELECTRA 없이 T2
python -m eval.metrics eval/out/2026-12-06-t2 --public
python -m eval.grading eval/out/2026-12-06      # 사람 채점 파일 (구성 이름 가림)
python -m eval.grading eval/out/2026-12-06 --contacts   # 답에서 뽑은 번호·주소·조항과 연락처 표
python -m eval.grading eval/out/2026-12-06 --score      # 채점 뒤: 일치도(κ)와 비교표 2
python -m eval.team --template                  # 팀 글 10건의 빈 줄
python -m eval.team                             # 팀 글 확인 (빈칸·출처·쓴 사람·Claude 글과 85% 이상 비슷함)
python -m eval.run --set team                   # 팀 글을 T2와 같은 방법으로
python -m eval.posthoc eval/out/2026-12-06 eval/out/2026-12-06-t2   # 사후 계산 '최소 주의' (결정 규칙에 안 씀)
python -m eval.run --set hard                   # 새 시험 글 60건
python -m eval.claude_score threshold           # Claude 확률의 기준값
python -m eval.claude_score score eval/out/2026-12-07-hard eval/out/2026-12-06-t2 eval/out/2026-12-06
python -m eval.signal eval/out/2026-12-06-t2 eval/out/2026-12-07-hard eval/out/2026-12-06 --out eval/out/2026-12-07-signal   # 의미 분석 구성요소만
python -m eval.t3 --download                    # SCAMBENCH (HF_TOKEN, 이용 조건 동의 뒤)
python -m eval.run --set t3                     # T3: 사기·정상 각 200건 (--source emscad, --rewrite)
python -m eval.metrics eval/out/2026-12-06-t3-scambench --public
python -m eval.run --timing 5 --base eval/out/2026-12-06   # 실제 API로 구성별 시간 (40초 넘은 건수)
python -m eval.run --timing 5 --base eval/out/2026-12-06-noa --no-a
python -m eval.capture                          # 캡처 5장 Claude로 옮기기 확인
python -m eval.capture --local                  # 같은 5장을 노트북 안(macOS Vision)에서
python -m agent.rag --fetch                     # 공식 안내 35개 본문을 data/rag/에
python -m eval.rag                              # 질문 20개 중 맞는 문서가 3위 안인 수 (--kind)
```

</details>

## 학습 (RunPod만)

노트북에서는 학습하지 않습니다. RunPod에는 가린 데이터와 코드만 묶어 올립니다 (원래 글이나 `.env`가 들어가면 `train/bundle.py`가 멈춤).

| 모델 | 기준값 | 위치 | 쓰임 |
|---|---|---|---|
| 1차 모델 (12/6) | 0.99908 | `models/backup-2026-12-06/`, HF 태그 `v1-2026-12-06` | 안 씀 |
| **추가 학습 모델** (12/6, 헷갈리는 정상 99건 추가) | 0.98451 | `models/`, HF `main` | **A2가 씀** |
| 후보 모델 (12/7, 추가 학습 2) | 0.63322 | `models/candidate-2026-12-07-laworder/` | 안 씀 (새 시험 글 오경보 22.5% → 32.5%) |

- 추가 학습으로 새 시험 글 오경보 30.0% → 22.5% (재현율 85% 그대로), 시험 쪽·T2는 재현율 100%·오경보 0% 그대로
- 자세한 과정과 표: 기획서 6.1

```bash
# 노트북
python -m train.split                   # 나누고 가린 글 → data/processed/
python -m train.kcelectra --prepare     # 정상 50건·시나리오를 가려 data/upload/에
python -m train.kcelectra --check       # 데이터를 고친 뒤 다시 학습해야 하는지
python -m train.bundle                  # data/bundle/runpod_upload.tar.gz → RunPod /workspace

# RunPod (RTX 3090)
mkdir -p /workspace/app && tar xzf /workspace/runpod_upload.tar.gz -C /workspace/app && cd /workspace/app
bash train/runpod.sh setup    # 패키지, GPU, Ollama + Gemma 4
bash train/runpod.sh first    # 합성 글 100건 → check.csv 표시 후 다시 올림
bash train/runpod.sh synth    # 600건까지
bash train/runpod.sh train    # 1차 학습
bash train/runpod.sh final    # 최종 학습
bash train/runpod.sh back     # 합성 글 + models/ → 노트북에서 tar xzf
bash train/runpod.sh clean    # 확인 뒤 RunPod 데이터 지우기
```

<details>
<summary>추가 학습·되돌리기·시간 확인 명령</summary>

```bash
# 추가 학습 (12/6, 채택)
python -m train.kcelectra --prepare && python -m train.bundle      # 노트북
bash train/runpod.sh setup && bash train/runpod.sh extra           # RunPod: 헷갈리는 정상 100건 → check_extra.csv 표시 후 다시 올림
bash train/runpod.sh final && bash train/runpod.sh back && bash train/runpod.sh clean
python -m train.compare                                            # 노트북: 이전 대 새 모델 (models/compare.json)

# 추가 학습 2 (12/7, 쓰지 않음)
python -m train.laworder_extra
python -m train.kcelectra --prepare && python -m train.bundle
bash train/runpod.sh final-laworder                                # RunPod
python -m train.compare --old models --new models/candidate-2026-12-07-laworder --rule either

# 1차 모델로 되돌리기
rm -rf models/kcelectra && cp -Rp models/backup-2026-12-06/{kcelectra,threshold.json,report.json,tfidf.joblib} models/
mkdir -p data/synthetic/rejected && mv data/synthetic/extra.jsonl data/synthetic/check_extra.csv data/synthetic/rejected/

# 노트북에서 글 1건이 1초 안인지
python -c "import time; from agent.models import KcElectra; m = KcElectra(); t = time.time(); print(m.prob('재택 부업 수당 당일 지급 카톡 [메신저1]'), m.threshold, round(time.time() - t, 2), '초')"
```

</details>

## 폴더

```
app.py          Streamlit 화면
agent/          서비스 코드 (graph: 노드 연결·40초 한도, nodes, privacy: 가리기·외부로 보낼 입력,
                score: 위험도 규칙, tools: 조사 도구, models: 언어 모델·KcELECTRA·이름 모델, prompts, ocr, rag, baseline: C)
rules/          판단·대응 표 (위험 요소 21개, 점수 기준, 대응 절차 43줄, 연락처 15개, 질문, 나라 230개 등. 줄마다 근거와 확인한 날)
train/          데이터 나누기, 합성 글, KcELECTRA 학습 (RunPod), 모델 비교
eval/           T1·T2·T3·새 시험 글 시험, A2·B 계산, 지표, 사람 채점
tests/          pytest
docs/           기획서, 구현 상세 명세, 구조 그림(draw.io + PNG), 발표 자료, 대회 안내
data/           git에는 README.md와 split/(글 ID)만. 나머지는 Hugging Face
models/         (git 밖) KcELECTRA와 기준값
```

## 데이터와 Hugging Face

라이선스: 코드 Apache-2.0 ([LICENSE](LICENSE)), 데이터·모델·평가 결과 CC BY-NC 4.0 (Law&Order가 CC BY-NC 4.0). 데이터별 출처·받는 방법은 [data/README.md](data/README.md).

| 저장소 (공개) | 내용 |
|---|---|
| [youth-job-scam-kcelectra](https://huggingface.co/cycloevan/youth-job-scam-kcelectra) | A2가 쓰는 KcELECTRA, 기준값, 학습 기록 |
| [youth-job-scam-ko](https://huggingface.co/datasets/cycloevan/youth-job-scam-ko) | 가린 학습·조정·시험 글 (1,611 / 202 / 202), 합성 글 600건, 추가 학습 글, 수법 카드 30개, 원본(`raw/`) |
| [youth-job-scam-eval](https://huggingface.co/datasets/cycloevan/youth-job-scam-eval) | 시험 글(`inputs/`), T1·T2·T3·새 시험 글 결과와 사례별 기록, B 실측(`t2-bclaude/`), 의미 분석 비교(`signal/`), 모델 비교(`compare/`) |

```bash
hf download cycloevan/youth-job-scam-ko --repo-type dataset --local-dir data --include "processed/*" --include "synthetic/*"
hf download cycloevan/youth-job-scam-ko --repo-type dataset --local-dir data/hf --include "raw/*"   # 원본 (data/README.md대로 옮김)
hf download cycloevan/youth-job-scam-eval --repo-type dataset --local-dir eval/out/hf
```

- 올릴 때 더 가린 것: Law&Order 글의 사람 이름 43개(이름 모델로 찾음), Claude 시험 글의 실제처럼 보이는 번호·계좌·이메일 15건, 잡알리오 원본의 전화·이메일
- 올리지 않은 것: SCAMBENCH 글(이용 조건), 공식 안내 본문(문서마다 조건 다름), 사람 채점 파일(채점 전), 후보 모델

## 지키는 것

- 학습은 RunPod에서만, RunPod에는 가린 데이터만 올리고 끝나면 지움
- 데이터 파일·원래 글·`.env`는 git에 올리지 않음
- 언어 모델에는 `agent/privacy.py`가 만든 가린 입력만 보냄. 사업자번호 원래 값과 KcELECTRA 확률은 보내지 않음
- 사용자 글은 파일에 저장하지 않음 ('지난 확인'은 창을 열어 둔 동안만 메모리에, 삭제 가능). 시연에는 지어낸 글이나 공개 데이터만
- 화면에 "법률 자문이 아닙니다"와 대한법률구조공단 132 안내
