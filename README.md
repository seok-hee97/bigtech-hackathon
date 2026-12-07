# 이 일자리, 확인해줘 (청년 구직 사기 탐지·검증 에이전트)

채용공고, 문자, 이메일, 메신저 대화, 링크를 넣으면 에이전트가 회사·링크·근무지를 공공 데이터로 확인하고 위험도, 판단 근거와 출처, 지금 상황에 맞는 대응 절차를 알려 줍니다.

- 에이전트: LangChain + LangGraph (Python)
- 모델
  - Claude Haiku 5.5 (API): 위험 분석과 근거 문장, 다음 조사 고르기, 웹 검색
  - KcELECTRA (RunPod에서 학습): 구직 사기 확률. 에이전트가 조사를 일찍 끝내지 못하게 하고, 최종 구성 A2에서는 회사 정보가 숨겨진 '낮음'을 '주의'로 올림 (A·A2 구성만)
  - 이름 가리기 (노트북 안): bespin-global/klue-roberta-base-ner. 규칙으로 못 가린 사람 이름을 Claude에 보내기 전에 가림 (화면만. 시험은 규칙만)
  - 캡처 글 옮기기 (노트북 안, macOS): Vision. 원래 이미지를 밖으로 보내지 않음. Claude로 옮기기는 따로 동의할 때만
- 조회: 국세청 사업자 상태, 국민연금 가입 사업장, 외교부 여행경보, RDAP 도메인 등록일, KISA 피싱 주소, (선택) 월드잡플러스 해외취업 공고
- 화면: Streamlit

설계는 기획서 [docs/project_plan.md](docs/project_plan.md)에 있습니다. 구현 순서는 기획서 부록 D를, 데이터 모양과 함수·시험 계산은 [docs/implementation_spec.md](docs/implementation_spec.md)를 따릅니다.

**지금 상태 (2026-12-07):**

- 코드: 기획서 부록 D 1~12단계를 모두 했습니다 (12단계의 T3, 캡처 옮기기, 월드잡플러스, 공식 안내 찾기 포함).
- 데이터: Law&Order 1,027건과 잡알리오 공고 988건을 나눴고, 보도 목록 72건을 수법 카드 쪽 37 / T1 쪽 35로 나눴습니다. `rules/` 표의 출처를 열어 확인했습니다 ('지원하지 않은 회사의 연락'의 출처만 팀이 정함).
- 팀이 쓰는 데이터(시나리오 60 + 20건, 정상 50건, 수법 카드 30개, 캡처 5장, RAG 질문 20개)는 모두 Claude 초안입니다. 12/6에 사용자 요청으로 Claude가 사전 검토해 고쳤습니다 (사람 확인 아님): 카드와 같은 사건에서 쓴 T1 3건을 다른 보도로 다시 씀, 정상 50건의 요일과 어색한 문장, 캡처 정답의 말한 사람 표시. 12/6에 따로 쓴 새 시험 글 60건(`data/eval/hard_eval.jsonl`)도 Claude 초안입니다. 팀 확인(`checker`)은 남았습니다 (기획서 부록 B.4의 한계). 12/7에 Claude가 LLM-as-judge로 다시 읽었고 (사람 확인 아님), 라벨을 뒤집자는 글은 없었습니다 (요약과 한계는 부록 B.4, 판정 파일은 Hugging Face 평가 저장소의 `judge/`). 팀이 Claude 없이 쓰는 글 10건(`data/eval/team.jsonl`)은 아직 빈 줄 10개만 있습니다.
- KcELECTRA: RunPod RTX 3090에서 학습했습니다. `models/`의 모델은 12/6 추가 학습 모델이고 최종 구성 A2가 씁니다 (시험 쪽·T2 재현율 100%·오경보 0%, 헷갈리는 정상이 든 새 시험 글에서는 85.0%·22.5%, 기준값 0.98451). 1차 모델(기준값 0.99908)은 `models/backup-2026-12-06/`에 있습니다. 12/7의 추가 학습 2(후보 모델, 기준값 0.63322)는 쓰지 않습니다 (아래). 12/6의 데이터 수정 뒤 `--check`로 다시 학습하지 않아도 되는 것을 확인했습니다 (1차 모델).
- 시험 (실제 모델, `eval/out/2026-12-06*`, `eval/out/2026-12-07-hard`): **최종 구성은 A2입니다 (12/7 팀 결정. 기획서 6.2 'A2'의 '팀 결정').** 주 벤치마크인 실제 신고·공고 데이터 T2(Law&Order 구인구직 신고 문자 100 / 잡알리오 공공기관 공고 99, 조사·질문 끔)에서 A2(에이전트 + 로컬 모델)는 재현율 88.0%·F1 93.6%·오경보율 0% (12/6 기록), B(에이전트 + Claude 판정 보조: A2의 로컬 모델 자리에 Claude 확률, 12/7 실측)는 85.0%·91.9%·0%, C(Claude만)는 100%·91.7%·18.2%입니다. A2와 B는 같은 날 기록에서 사례마다 같습니다 (12/6 기록 둘 다 88건, 12/7 기록 둘 다 85건, 오경보 0). 3건 차이는 Claude 분석이 날마다 달라서이고, A2의 B 대비 장점은 탐지가 아니라 Claude 호출이 1번 적고 신호가 API에 기대지 않는 것입니다. 판정 보조 없는 규칙만(12/7 전의 B)은 56.0%·71.8%·0%입니다. T2 건당 시간 중간값은 A2 약 4.1초, B 4.3초(Claude 호출 2번, 판정 보조는 분석과 동시에 돎), C 10.5초입니다 (`eval/out/2026-12-07-t2-bclaude/report.md`, Hugging Face 평가 저장소의 `t2-bclaude/`, 기획서 6.2 'B'). 세 구성은 199건 중 164건에서 같은 답이라 F1의 순서는 우연 범위 안이고, 뚜렷한 차이는 오경보율(A2·B 0% 대 C 18.2%)과 재현율(C 100%)입니다 (기획서 6.2 'T2 성능 정리'). 한계: T2의 사기는 KcELECTRA 학습과 같은 출처이고, A2의 규칙은 T2 결과를 보고 정했습니다 (재기 전에 정한 채택 규칙으로는 규칙만(12/7 전의 B)). B의 자리도 참고 (나)의 T2 결과를 본 뒤 정했습니다 (다른 한계는 기획서 0장 '한계'). 보조 시험(Claude 초안, 사람 확인 전. 여기의 B는 12/7 전의 B, 규칙만): 새 시험 글 60건에서 A2 95.0%·7.5%, B 95.0%·0%, C 100%·67.5%. T1 60건 × 3번에서 A2 = A = B 97.2%·0%, C 100%·45.8%. 참고로 T3(영어 400건)는 B 18.5%·0% / C 97.0%·32.5%. 목표(재현율 90%, 오경보율 10% 이하)와 비교하면 T2의 A2는 오경보율은 맞고 재현율이 2.0%p 모자랍니다 (T1은 둘 다 맞음). 조사를 켠 서비스 시간은 실제 API로 T1 정상 글 5건을 40초 한도를 켠 채 재어 A·규칙만 모두 40초 안이었습니다 (가장 긴 것 A 39.45초로 질문 전에 끝남, A 1건은 웹 검색 오류로 '확인 부족'. 사기 글과 새 B는 재지 않음). A2가 더하는 것은 건당 로컬 추론(짧은 글 중간 약 0.05초, 긴 T2 글 중간 약 0.15초)입니다. A2의 Claude 호출은 A와 같아 규칙만보다 늘 수 있고 (A처럼 조사를 일찍 끝내지 못하게 막음, 실제 API로는 재지 않음), 조사·질문을 끈 T2·새 시험 글에서는 규칙만과 같습니다. 새 B는 판정 보조로 건당 1번 더 부릅니다 (T2 건당 2번). 로컬 모델을 '최소 주의'로 쓰는 사후 계산(`python -m eval.posthoc`)은 T2 재현율 56% → 100%, 대신 T1 오경보 0% → 8.3%(1차 모델 값. 추가 학습 모델로는 0%)라 서비스에 넣지 않았고, A2(`SYSTEM_MODE=A2`)는 이를 '회사 정보 숨김'인 '낮음'으로 좁힌 것입니다. 자세한 표와 해석은 기획서 6.2.
- 실제 Claude·실제 조회로 예시가 아닌 글 6건(A·B·C, 해외, 돈을 보냄, 캡처)을 화면에서 끝까지 돌려 봤습니다 (구현 상세 명세 3.2).
- 12/6 검토 뒤 더한 것: 이름 가리기 모델과 노트북 안의 캡처 옮기기 (아래 '노트북 안에서 도는 모델'). 위험도와 결정 규칙은 바꾸지 않아 위 시험 결과는 그대로입니다.
- 남은 것: 사람 확인(12/7 Claude 검토(LLM-as-judge)는 했지만 사람 확인은 아님, 기획서 부록 B.4)과 사람 채점(`eval/out/2026-12-06/grading.csv`), 팀이 Claude 없이 쓰는 글 10건(`data/eval/team.jsonl`, 지금 빈 줄 10개만 있음), 발표 (기획서 7.2).

실제 모델로 돌릴 때는 `.env`의 `FAKE_MODELS`를 비우거나, 명령 앞에 빈 값을 줍니다 (`FAKE_MODELS= python -m eval.run …`. `.env`보다 명령의 값이 먼저). `eval.run`과 `eval.capture`는 `FAKE_MODELS`가 있으면 `--fake` 없이는 멈춥니다. 팀이 쓰는 데이터가 늦으면 30건 대안(`--half`)으로 갑니다 (기획서 7.3).

## 설치 (노트북)

준비물: Python 3.11, Anthropic API 키, 공공데이터포털 키

```bash
# 1. 가상 환경과 패키지 (torch·transformers도 깔리지만 노트북에서는 학습하지 않습니다. KcELECTRA 추론에만 씀)
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. 키: .env에 ANTHROPIC_API_KEY와 DATA_GO_KR_KEY를 넣습니다
#    FAKE_MODELS는 비워 둡니다 (진짜 모델). 키 없이 흐름만 볼 때만 FAKE_MODELS=kcelectra,claude,ner
cp .env.example .env
```

화면을 처음 띄우면 이름 가리기 모델(약 440MB)을 Hugging Face에서 받습니다. 시연 전에 한 번 띄워 둡니다. 받지 않으려면 `.env`에 `LOCAL_NER=off` (규칙으로만 가림).

최종 구성 A2(와 A)는 git에 없는 `models/`(KcELECTRA와 기준값)가 필요합니다. 아래 'Hugging Face'의 `hf download` 명령으로 받습니다 (저장소가 비공개라 권한이 있는 `HF_TOKEN`이 필요). 받기 전에는 `.env`에 `SYSTEM_MODE=B`(에이전트 + Claude 판정 보조, KcELECTRA 없이 돎. 건당 Claude 호출이 1번 더 듦)로 띄웁니다.

공공데이터포털에서 국세청 사업자 상태, 국민연금 가입 사업장, 외교부 여행경보, 월드잡플러스, 잡알리오를 각각 활용 신청합니다 (기획서 4.3).

## 설치 확인

```bash
pytest tests/test_setup.py
pytest                      # 전체 (실제 API를 부르는 시험은 빠짐)
pytest -m live              # 실제 API를 부르는 시험만 (키 필요)
python -c "from dotenv import load_dotenv; load_dotenv(); from langchain_anthropic import ChatAnthropic; print(ChatAnthropic(model='claude-haiku-5-5', max_tokens=1000).invoke('한 단어로 답해 주세요: 안녕').content)"
```

첫 줄은 Python 버전과 패키지 불러오기를 확인합니다. 마지막 줄은 Claude가 답하는지 봅니다.

## 실행

```bash
streamlit run app.py
```

`SYSTEM_MODE`로 A (에이전트 + KcELECTRA), A2 (A + 회사 정보가 숨겨진 '낮음'을 로컬 모델로 '주의'), B (에이전트 + Claude 판정 보조: A2의 로컬 모델 자리에 Claude Haiku의 '구직 사기 문자일 확률', 12/7. 기준값은 `rules/score.toml`의 `[claude_score]`), C (Claude만, 비교용)를 바꿉니다. 최종 구성이 A2(12/7 팀 결정)라 기본값도 A2이고, 시연은 `SYSTEM_MODE=A2 TOOL_MODE=fixed streamlit run app.py`로 합니다 (`models/kcelectra`가 있어야 함). 화면 설정은 `.streamlit/config.toml`에 있고 파일 감시를 꺼 두었으므로, 코드를 고친 뒤에는 화면을 다시 띄웁니다. `TOOL_MODE=fixed`이면 예시 버튼의 정해진 조회 결과를 씁니다 (공공데이터포털 키 없이 시연). 예시가 아닌 글은 그 글만 실제로 조회합니다. `.env`에 `FAKE_MODELS`가 남아 있으면 화면 위에 '시험용 가짜 모델' 알림이 보입니다.

시험 (시나리오는 `data/eval/scenarios.jsonl`, 8단계, Claude 초안 + 팀 확인):

```bash
python -m eval.scenarios                        # 시나리오 파일 확인 (통과해야 시험 시작)
python -m eval.scenarios --half                 # 30건 대안일 때 (T1 30, 조정용 10)
python -m eval.fixed --dry-run                  # 실제로 조회해 채울 고정 결과 (real인데 빈 것)
FAKE_MODELS=kcelectra python -m eval.fixed      # 채움 (웹 검색은 진짜 Claude로. 원래 파일은 scenarios.jsonl.bak)
python -m eval.run --runs 1 --limit 5 --fake    # 가짜 모델로 흐름만 확인 (eval/out/{날짜}-limit5-fake)
python -m eval.run --runs 1 --limit 5           # 실제 API로 건당 시간 어림 (기획서 C.3. eval/out/{날짜}-limit5, T1 폴더와 섞이지 않음)
python -m eval.run --set tune --runs 1          # 조정용 20건, B만 (위험도 규칙 맞추기, eval/out/{날짜}-tune. KcELECTRA 없이 돎)
FAKE_MODELS= python -m eval.run --runs 3 --out eval/out/2026-12-06   # T1 시험 (실제 모델, 12/6의 폴더). 폴더를 정해 두면 자정을 넘겨 이어 돌려도 같은 폴더. 팀 확인 뒤 다시 돌리면 새 폴더로
python -m eval.run --runs 3 --no-a --out eval/out/2026-12-06-noa   # KcELECTRA가 없을 때: A를 빼고 (최종은 B)
python -m eval.run --runs 3 --half             # 30건 대안 (팀이 쓰는 데이터가 늦을 때, 기획서 7.3)
python -m eval.metrics eval/out/2026-12-06      # 비교표: 기획서 표 모양은 tables.md, 자세한 값은 metrics.json (실패한 사례는 errors.jsonl, 회차가 3개가 아니면 경고)
python -m eval.grading eval/out/2026-12-06      # 사람 채점 파일 (구성 이름 가림, 답에서 뽑은 번호·주소·조항. 점수를 채운 뒤에는 다시 만들지 않음)
python -m eval.grading eval/out/2026-12-06 --contacts   # '틀린 연락처'를 먼저: 답마다 뽑은 번호·주소·조항과 연락처 표의 용도 (grading_contacts.csv, 표에 없는 것이 위)
python -m eval.grading eval/out/2026-12-06 --score   # 두 사람이 채운 뒤: 일치도(κ)와 비교표 2 (eval.metrics를 다시 돌리면 tables.md에도)
python -m eval.metrics eval/out/2026-12-06-noa  # --no-a로 돌렸으면 -noa 폴더 (eval.grading도 같은 폴더)
python -m eval.run --set t2                     # T2: B(조사·질문 끔)와 C 1번, eval/out/{날짜}-t2
python -m eval.run --set t2 --no-a              # KcELECTRA가 없을 때 T2: B·C만 (eval/out/{날짜}-t2-noa)
python -m eval.metrics eval/out/2026-12-06-t2 --public   # T2·T3·팀 글 폴더는 --public이 없어도 같음
python -m eval.team --template                 # 팀이 Claude 없이 쓸 글 10건의 빈 줄 (data/eval/team.jsonl, 있으면 만들지 않음)
python -m eval.team                            # 팀이 채운 뒤 확인: 빈칸·출처·쓴 사람(AI 아님)·사기와 정상·Claude 글과 85% 이상 비슷함
python -m eval.run --set team                  # 팀 글을 T2와 같은 방법으로 (B 조사 끔, C, 로컬 모델만. eval/out/{날짜}-team)
python -m eval.posthoc eval/out/2026-12-06 eval/out/2026-12-06-t2   # 사후 계산 '최소 주의' (API를 부르지 않음, 결정 규칙에 쓰지 않음. 기획서 6.2)
python -m eval.run --set hard                  # 새 시험 글 60건을 T2와 같은 방법으로 (eval/out/{날짜}-hard)
python -m eval.a2 eval/out/2026-12-07-hard eval/out/2026-12-06-t2 eval/out/2026-12-06   # A2 계산 (API를 부르지 않음, 기획서 6.2 'A2')
python -m eval.t3 --download                    # SCAMBENCH 전체, T3는 Employment만 (.env의 HF_TOKEN, 이용 조건 동의 뒤)
python -m eval.run --set t3                     # T3: 사기·정상 각 200건 (--source emscad, --rewrite: 단서를 지운 글이 있는 사기만)
python -m eval.metrics eval/out/2026-12-06-t3-scambench --public
python -m eval.run --timing 5 --base eval/out/2026-12-06   # 실제 API로 A·B·B-정해진 순서의 시간 (구성마다 40초 넘은 건수, A 먼저)
python -m eval.run --timing 5 --base eval/out/2026-12-06-noa --no-a   # A 없이 돌린 T1이면: B·B-정해진 순서만
python -m eval.capture                          # 캡처 5장 (data/eval/captures/c01.png + c01.txt)의 글이 맞게 나오는지 (FAKE_MODELS에 claude가 없어야 함)
python -m eval.capture --local                  # 같은 5장을 노트북 안(macOS Vision)에서 옮김 (API를 부르지 않음, result_local.json)
python -m agent.rag --fetch                     # 공식 안내 35개 (rules/guides.csv)의 본문을 data/rag/에 받음
python -m eval.rag                              # 질문 20개 (data/eval/rag_questions.jsonl) 중 맞는 문서가 3위 안인 수 (--kind: 유형도 씀)
```

### 노트북 안에서 도는 모델

| 기능 | 모델 | 쓰는 곳 | 잰 것 (12/6) |
|---|---|---|---|
| 이름 가리기 | [bespin-global/klue-roberta-base-ner](https://huggingface.co/bespin-global/klue-roberta-base-ner) (KLUE 개체명, CC BY-NC 4.0), 사람(PS)만 | 화면의 가리기 (`agent/privacy.py`의 `mask(..., names=)`) | 규칙만 7/20 → 모델까지 19/20, 이름이 아닌 말 30개는 0개 바뀜, T1·조정용 80건은 0건 바뀜 |
| 캡처 글 옮기기 | macOS Vision (ko-KR, en-US) | 화면의 '노트북에서 글로 옮기기' (`agent/ocr.py`) | 캡처 5장 모두 95 이상 (평균 99.8, 5장에 1.7초). RapidOCR 한국어는 80.8이라 뺌 |

- 이름 모델이 찾은 말은 글자 그대로 한글 2~4자이고 앞에 글자가 붙지 않으며 뒤에 조사·호칭만 올 때 가립니다 ('한결로지스', '보람차게'는 두고, '류진하입니다'는 가림). 회사 이름 칸의 값과 겹치면 두고, 모델이 멈추면 '이름 인식 실패'를 적고 규칙으로만 가립니다.
- 이름 20개, 이름이 아닌 말 30개는 모델을 고르려고 Claude가 쓴 글이라 결과가 아니라 확인입니다. 시험 데이터(`data/processed/test.jsonl`)의 202건 중 4건이 더 가려졌고 모두 사람 이름이었습니다.
- 시험(`eval.run`)과 학습은 이 모델을 쓰지 않습니다 (규칙만). 그래서 이름 가리기를 더해도 12/6 결과는 그대로입니다.
- 캡처 옮기기는 macOS가 아니면 화면에 'Claude로 옮기기'만 보입니다.

Claude API 오류(과부하·한도·연결)가 난 사례는 30초, 60초 기다렸다 다시 돌리고, 그래도 나면 `errors.jsonl`에 적고 넘어갑니다. 같은 명령을 다시 돌리면 그 사례만 다시 합니다. 1회차가 끝나면 `errors.jsonl`을 먼저 봅니다.

## 학습 (RunPod만)

저장소가 비공개라 RunPod에서 `git clone`하지 않고 묶음 하나를 올립니다. 묶음에는 git이 관리하는 코드와 가린 데이터(`data/processed/`, `data/upload/`, `data/cards.jsonl`, 있으면 `data/synthetic/`)만 들어갑니다. 원래 글(`data/laworder/`, `data/jobalio/`, `data/eval/`, `data/t3/`, `data/nps/`, `data/rag/`)과 `.env`가 들어가면 `train/bundle.py`가 멈춥니다 (`data/README.md`). 노트북으로 받는 것은 `data/synthetic/`(합성 글과 `check.csv`)과 `models/`입니다.

노트북:

```bash
python -m train.split                   # 나누고 가린 글을 data/processed/에
python -m train.kcelectra --prepare     # 정상 50건·시나리오를 가려 data/upload/에 (시나리오나 정상 50건이 바뀌면 다시)
python -m train.kcelectra --check       # 학습한 뒤 데이터를 고쳤을 때: 최종 학습을 다시 해야 하는지 (학습 쪽 글, 기준값)
python -m train.bundle                  # data/bundle/runpod_upload.tar.gz → RunPod의 /workspace에 올림
```

`--check`는 학습 쪽 글(85% 이상 비슷한 글과 T1 정상 기관의 공고를 뺀 뒤)이 학습 때와 같은지, 지금 정상 글로 다시 계산한 기준값이 저장된 값과 같고 저장된 값 이상인 정상 글이 5% 이하인지 봅니다. 둘 다 같으면 "다시 학습하지 않아도 됩니다"로 끝나고, 다르면 멈춥니다. 그때만 RunPod에서 `final`을 다시 합니다.

RunPod (RTX 3090 24GB. 이미지의 torch(CUDA 판)가 있으면 `setup`이 그대로 둠. 이미지가 시스템 pip 설치를 막으면(Ubuntu 24.04의 `externally-managed-environment`) `setup`이 그 torch가 보이는 `/workspace/venv`(`--system-site-packages`)를 만들고, 다른 단계도 자동으로 그것을 씀. `python -m ...`을 직접 돌릴 때는 먼저 `. /workspace/venv/bin/activate`):

```bash
mkdir -p /workspace/app && tar xzf /workspace/runpod_upload.tar.gz -C /workspace/app && cd /workspace/app
bash train/runpod.sh setup    # 패키지, GPU 확인, Ollama와 Gemma 4 (GEMMA=gemma4:26b로 바꿀 수 있음, ollama list로 이름 확인)
bash train/runpod.sh first    # 합성 글 100건 → data/synthetic/check.csv를 노트북으로 받아 '틀림(o)' 칸을 모두 표시 (틀리면 o, 맞으면 x)
                              # 표시한 check.csv를 RunPod의 data/synthetic/check.csv로 다시 올림
bash train/runpod.sh synth    # 600건까지 (빈칸이 있거나 5% 넘게 틀렸으면 멈춤. 틀렸으면 카드나 문장을 고친 뒤 --restart --first 100)
bash train/runpod.sh train    # 1차 학습 (KcELECTRA. TF-IDF도 함께 학습되지만 참고 값만)
bash train/runpod.sh final    # 최종 학습 (data/upload/refs.json이 있어야 함)
bash train/runpod.sh back     # data/bundle/runpod_back.tar.gz (합성 글 + models/) → 노트북에서 tar xzf로 풀기
bash train/runpod.sh clean    # 받은 것을 확인한 뒤 RunPod의 데이터, 모델, /workspace에 올린 묶음 지우기
```

### 추가 학습 (2026-12-06 검토 뒤, 했음)

그때의 모델(1차 모델)은 건당·편당 지급이나 재택을 말하는 정상 글(배달 파트너, 프리랜서 외주, 재택 데이터 작업, 채용 플랫폼 알림, 설문 조사원)을 사기로 보는 일이 있습니다. 이 종류의 정상 글 100건을 Gemma로 더 만들어 학습하고, 따로 쓴 새 시험 글(`data/eval/hard_eval.jsonl`, 정상 40 / 사기 20, Claude 초안이라 팀 확인 필요)로 이전 모델과 비교합니다. 1차 모델은 새 시험 글의 정상 40건 중 12건(30%)을 사기로 보고, 사기 20건 중 17건(85%)을 찾습니다. 12/6의 B·C 결과는 KcELECTRA를 쓰지 않으므로 바뀌지 않습니다 (바뀌는 것은 A와 사후 계산. 12/7부터 최종 구성 A2가 추가 학습 모델을 씀).

**결과 (2026-12-06, `models/compare.json`):** 추가 글 100건 중 99건을 학습에 더해(1건은 틀림) 다시 학습했고, 제안한 채택 기준에 맞아 새 모델을 `models/`에 두었습니다. 표시(`check_extra.csv`)는 사용자 요청으로 Claude가 했습니다 (사람 확인 아님. 틀림 1건은 정식 계약 전에 계좌번호를 묻는 글).

| 묶음 | 재현율 (1차 → 추가 학습) | 오경보 (1차 → 추가 학습) |
|---|---|---|
| 새 시험 글 (사기 20 / 정상 40) | 85.0% → 85.0% | 30.0% → 22.5% |
| 시험 쪽 (103 / 99) | 100% → 100% | 0% → 0% |
| T2 (100 / 99) | 100% → 100% | 0% → 0% |
| 정상 50건 (참고, 기준값을 정한 글) | - | 4.0% → 4.0% |
| T1 (참고, 종류를 정할 때 본 글) | 66.7% → 75.0% | 8.3% → 0.0% |

기준값은 0.99908 → 0.98451. 새 시험 글에서 고친 정상은 7건, 새로 걸린 정상은 4건(정산 안내 1, 고용24 알림 2, 가구 방문 면접원 1)이고, 놓친 사기는 이전 3건(차액 반환, 주민번호·인증번호, 라이선스비)에서 새 3건(라이선스비, 봉투 전달, 충전금 등급)으로 바뀌었습니다. 새 시험 글은 Claude 초안(팀 확인 전)이고 정상 40건이라 1건이 2.5%p입니다. 12/6 시험의 A와 로컬 모델 값(`eval/out/2026-12-06`)은 1차 모델로 잰 것이고, A2의 값(각 폴더의 `a2/`)은 추가 학습 모델로 잰 것입니다.

1차 모델은 `models/backup-2026-12-06/`에 있습니다. Hugging Face `cycloevan/youth-job-scam-kcelectra`의 `main`은 12/7부터 A2가 쓰는 추가 학습 모델이고, 1차 모델은 태그 `v1-2026-12-06`입니다.

```bash
# 노트북
python -m train.kcelectra --prepare     # 새 시험 글도 가려 refs.json에 (--final이 비슷한 학습 글을 뺌. T1·정상 50건과 비슷하면 멈춤)
python -m train.bundle                  # → RunPod의 /workspace에 올림

# RunPod
bash train/runpod.sh setup
bash train/runpod.sh extra    # 헷갈리는 정상 100건 → data/synthetic/check_extra.csv를 노트북으로 받아 100건 모두 표시 (틀리면 o, 맞으면 x) → 다시 올림
bash train/runpod.sh final    # 600건 + 추가 글로 최종 학습 (추가 글에 빈칸이 있거나 5% 넘게 틀리면 멈춤)
bash train/runpod.sh back     # 노트북에서 tar xzf로 풀면 models/가 새 모델로 바뀜 (백업 폴더는 남음)
bash train/runpod.sh clean

# 노트북
python -m train.compare                 # 이전(백업)과 새 모델: 새 시험 글, 시험 쪽, T2, 참고로 정상 50건·T1. models/compare.json
```

채택 기준(제안, 팀이 정함): 새 시험 글의 정상 오경보가 줄고, 새 시험 글·시험 쪽·T2의 재현율이 줄지 않고, 시험 쪽·T2의 오경보가 늘지 않음. 맞지 않거나 팀이 이전 모델을 쓰기로 하면 되돌립니다:

```bash
rm -rf models/kcelectra && cp -Rp models/backup-2026-12-06/{kcelectra,threshold.json,report.json,tfidf.joblib} models/
mkdir -p data/synthetic/rejected && mv data/synthetic/extra.jsonl data/synthetic/check_extra.csv data/synthetic/rejected/   # --check가 이전 학습 글과 비교하게
```

`models/`를 노트북으로 옮긴 뒤 글 1건이 1초 안인지 봅니다:

```bash
python -c "import time; from agent.models import KcElectra; m = KcElectra(); t = time.time(); print(m.prob('재택 부업 수당 당일 지급 카톡 [메신저1]'), m.threshold, round(time.time() - t, 2), '초')"
```

### 추가 학습 2 (2026-12-07, 쓰지 않음)

Law&Order의 다른 분류(불법대출·지인사칭 등으로 신고된 글)에 섞인 구인·부업·계좌 매입 글을 학습 쪽에만 사기로 더해 다시 학습했습니다 (기획서 6.1 '추가 학습 2', 기준은 학습 전에 적음). 표시(`data/processed/check_laworder.csv`)는 사용자 요청으로 Claude가 했습니다: 94건 중 24건은 뺐고 70건을 더했습니다.

| 묶음 | 재현율 (추가 학습 → 후보) | 오경보 (추가 학습 → 후보) |
|---|---|---|
| 새 시험 글 (사기 20 / 정상 40) | 85.0% → 90.0% | 22.5% → 32.5% |
| 시험 쪽 (103 / 99) | 100% → 100% | 0% → 0% |
| T2 (100 / 99) | 100% → 100% | 0% → 0% |
| 정상 50건 (참고) | - | 4.0% → 4.0% |
| T1 (참고) | 75.0% → 86.1% | 0.0% → 0.0% |

- **결론:** 새 시험 글의 오경보가 늘어 채택 기준에 맞지 않고, 팀이 추가 학습 모델(0.98451)과 그 성능 지표로 가기로 정했습니다 (A2로 다시 계산해도 T2는 같음). `models/`는 추가 학습 모델 그대로이고, 후보 모델은 `models/candidate-2026-12-07-laworder/`에 기록으로만 둡니다. 틀림으로 뺀 24건의 글은 12/7 검토 뒤 노트북 파일과 업로드 묶음에서 지웠습니다 (1건에 가리지 못한 이름이 있었음).
- **기준값:** 0.98451 → 0.63322
- **새 오경보 4건:**
  - 프리랜서 외주 1건은 모델이 확률을 올려서 걸렸습니다.
  - 프리랜서 외주 1건과 설문 조사원은 확률이 오르고 기준값도 내려가서 걸렸습니다.
  - 채용 플랫폼 알림은 기준값만 내려가서 걸렸습니다.

```bash
# 노트북
python -m train.laworder_extra          # data/processed/laworder_extra.jsonl + check_laworder.csv (모두 표시)
python -m train.kcelectra --prepare && python -m train.bundle
# RunPod (setup 뒤)
bash train/runpod.sh final-laworder     # models/candidate-2026-12-07-laworder/
bash train/runpod.sh back               # 노트북에서는 임시 폴더에 풀고 candidate 폴더만 models/로 옮김
bash train/runpod.sh clean
# 노트북
python -m train.compare --old models --new models/candidate-2026-12-07-laworder --rule either
```

## 폴더

```
app.py            Streamlit 화면
agent/            서비스 코드 (노트북에서 돎)
  state.py        이름표, State, 결과 형식
  graph.py        노드 연결: 갈림길, 반복, 한도
  nodes.py        노드
  score.py        위험도 규칙
  models.py       Claude (분석·고르기·웹 검색·캡처 옮기기), KcELECTRA, TF-IDF, 이름 가리기 모델, 가짜 모델
  ocr.py          캡처 글 옮기기 (노트북 안, macOS Vision)
  prompts.py      Claude 분석 문장, C의 문장
  tools.py        회사·링크·해외 확인, 고정 결과 모드
  privacy.py      가리기(mask, 이름 모델이 찾은 말 거르기), Claude에 보낼 입력(analysis_input, outbound, search_query, summary_input, baseline_prompt), 화면의 결과 줄(screen_text, screen_result_line)
  rules.py        rules/ 표 읽기
  rag.py          공식 안내 찾기 (선택, 노트북 안에서만)
  baseline.py     C: Claude만
rules/            위험 요소, 대응, 연락처, 질문, 점수, 짧은 주소, 채용 플랫폼, 나라, 공식 안내 목록, 링크 이름 표와 되물을 문장
train/            데이터 나누기, 합성 글, KcELECTRA 학습 (RunPod), 추가 학습한 모델 비교 (compare.py, 노트북)
eval/             T1~T3 시험, 비교표
tests/            pytest
data/             데이터 (git에는 README.md와 split/의 글 ID만 올림)
models/           학습한 KcELECTRA와 기준값 (git에 올리지 않음)
```

## 데이터

받는 방법과 라이선스는 [data/README.md](data/README.md)에 있습니다.

라이선스: 코드는 Apache-2.0 ([LICENSE](LICENSE)), 데이터·학습한 모델·평가 결과는 CC BY-NC 4.0 (학습 데이터의 Law&Order가 CC BY-NC 4.0이라 비영리). 기반 모델 beomi/KcELECTRA-base-v2022는 MIT, 합성 글을 만든 Gemma 4 31B는 Apache-2.0입니다.

## Hugging Face

git에 넣지 않는 데이터, 학습한 모델, 시험 글과 평가 결과를 Hugging Face에 올렸습니다 (2026-12-06, 12/7에 더함). 지금은 비공개입니다. 라이선스는 모두 CC BY-NC 4.0이고, 저장소마다 소개 문서에 출처 표시가 있습니다.

| 저장소 | 프로젝트의 폴더 | 내용 |
|---|---|---|
| [cycloevan/youth-job-scam-kcelectra](https://huggingface.co/cycloevan/youth-job-scam-kcelectra) | `models/` | 최종 구성 A2가 쓰는 추가 학습 KcELECTRA (기준값 0.98451. 1차 모델은 태그 `v1-2026-12-06`), 기준값(`threshold.json`), 학습 기록(`report.json`), 참고용 TF-IDF(`tfidf.joblib`) |
| [cycloevan/youth-job-scam-ko](https://huggingface.co/datasets/cycloevan/youth-job-scam-ko) | `data/processed/`, `data/synthetic/`, `data/split/`, `data/cards.jsonl`, `data/laworder/Law&Order Dataset/Deceptive Message Analysis/`, `data/jobalio/` | 가린 Law&Order·잡알리오 글(학습 1,611 / 조정 202 / 시험 202), 합성 글 600건과 사람이 본 `check.csv`, 추가 학습의 헷갈리는 정상 100건과 표시, 수법 카드 30개, 추가 학습 2의 Law&Order 글(쓰지 않음), 나눈 글 ID, 원본(`raw/`): Law&Order '문자 종류' 과제 파일 3개 그대로, 잡알리오 API 응답 10쪽과 `postings.jsonl` (전화·이메일 가림) |
| [cycloevan/youth-job-scam-eval](https://huggingface.co/datasets/cycloevan/youth-job-scam-eval) | `data/eval/`, `eval/out/2026-12-06`, `-t2`, `-t3-scambench`, `2026-12-07-hard`, `claude-score`, `2026-12-07-compare` (`compare/`), `2026-12-07-t2-bclaude` (`t2-bclaude/`), `2026-12-07-signal` (`signal/`) | 시험 글(`inputs/`: 시나리오 60 + 조정 20, 정상 50건, 새 시험 글 60건, 캡처 5장, 공식 안내 찾기 질문 20개), T1·T2·T3·새 시험 글의 결과 표, 지표, 사례별 기록, A2와 '같은 자리에 Claude' 비교, T2의 B 실측(`t2-bclaude/`: 에이전트 + Claude 판정 보조, 사례별 기록과 시간), 사후 계산 '최소 주의', T2 사례 글, KcELECTRA 모델 비교(`compare/`: 1차 → 추가 학습, 추가 학습 → 후보. 글 ID와 확률만) |

`eval/out/`은 git에 넣지 않는 로컬 폴더입니다. 위 표의 폴더만 Hugging Face(비공개)에 있습니다. 문서가 가리키는 추가 학습 비교 `eval/out/2026-12-07-compare/`(`backup-vs-models.json`, `models-vs-candidate.json`)는 12/7에 평가 저장소의 `compare/`로 올렸습니다. `models/compare.json`은 12/6에 같은 비교(1차 → 추가 학습)를 처음 잰 파일이라 노트북에만 둡니다 (안에 노트북의 경로가 있음).

올리면서 바꾼 것 (12/7, 프로젝트 파일은 그대로):

- 노트북 안의 이름 인식 모델로 다시 봐서, Law&Order 글에서 규칙이 놓친 사람 이름 43개(74줄)를 `[이름N]`으로 더 가렸습니다 (`processed/`, T2 사례와 기록). 이 줄은 모델이 학습한 글과 이름 자리만 다릅니다.
- Claude가 쓴 시험 글의 전화번호·계좌번호·이메일 중 실제처럼 보이는 15건을 0으로 바꿨습니다. 시험에서는 가린 글만 쓰였고, 가린 글이 같은 것을 확인했습니다.
- 잡알리오 원본(`raw/jobalio/`)은 전화·팩스 번호(휴대전화 포함)와 이메일만 `[전화1]`, `[이메일1]`처럼 가렸습니다 (공고 80건). 사람 이름은 이름 인식 모델과 담당자·문의처 주변을 직접 찾아봤지만 없었습니다. 기관 이름·누리집·주소·사업자번호는 그대로입니다. 가린 응답으로 다시 만든 `postings.jsonl`과 `processed/`의 잡알리오 글은 올린 것과 같습니다. Law&Order 원본(`raw/laworder/`)은 바꾸지 않았고, 원 배포처에서 공개한 그대로 전화번호·링크·이름이 들어 있습니다.

올리지 않은 것:

- Law&Order의 다른 과제 (압축 파일 전체 약 200MB): 쓰지 않아 출처에서 받습니다 ([data/README.md](data/README.md)).
- SCAMBENCH: 글과 T3 사례별 기록. 이용 조건에 동의해야 받는 데이터라 다시 올리지 않고, T3 기록의 근거 문장이 그 원문을 인용합니다.
- 공식 안내 문서 본문 (RAG): 공공누리 4유형 등 문서마다 조건이 달라 목록만 둡니다.
- 사람 채점 파일 (`grading.csv`, `grading_key.csv`): 채점 전입니다.
- 후보 모델 (추가 학습 2, `models/candidate-2026-12-07-laworder/`): 쓰지 않습니다.

받기 (비공개인 동안은 `hf auth login`이나 `HF_TOKEN`이 있어야 함):

```bash
hf download cycloevan/youth-job-scam-kcelectra --local-dir models/kcelectra   # A2가 쓰는 모델. 1차 모델은 --revision v1-2026-12-06
mv models/kcelectra/threshold.json models/kcelectra/report.json models/kcelectra/tfidf.joblib models/
hf download cycloevan/youth-job-scam-ko --repo-type dataset --local-dir data --include "processed/*" --include "synthetic/*"
hf download cycloevan/youth-job-scam-ko --repo-type dataset --local-dir data/hf --include "raw/*"   # 원본. raw/laworder/의 json은 data/laworder/Law&Order Dataset/Deceptive Message Analysis/로, raw/jobalio/는 data/jobalio/로 옮김
hf download cycloevan/youth-job-scam-eval --repo-type dataset --local-dir eval/out/hf   # inputs/, t1/, t2/, t2-bclaude/, signal/, t3/, hard/
```

## 지키는 것

- 노트북에서는 학습하지 않습니다. 학습은 RunPod(리눅스)에서만 합니다.
- 데이터 파일과 원래 글은 git에 올리지 않습니다. `data/split/`에는 글 ID만 둡니다.
- RunPod에는 가린 학습 데이터만 올리고, 학습이 끝나면 지웁니다.
- Claude에는 `agent/privacy.py`가 만든 입력(가린 글, 요약, 검색어, C의 질문)만 보냅니다. 사업자번호 원래 값과 KcELECTRA 확률은 보내지 않습니다. 캡처는 노트북 안에서 먼저 옮기고, 'Claude로 옮기기'를 따로 동의해 누를 때만 원래 이미지를 보냅니다.
- 사용자 글은 저장하지 않습니다. 시연에는 지어낸 글만 씁니다.
- `.env`는 git에 올리지 않습니다.
- 화면에 "법률 자문이 아닙니다"를 적고 대한법률구조공단 132를 안내합니다.
