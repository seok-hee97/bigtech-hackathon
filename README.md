# 보이스피싱·스미싱 탐지 에이전트

문자나 통화 내용을 넣으면 사기 위험도, 근거 문장, 지금 할 일을 알려 주는 에이전트입니다.

- 에이전트: LangGraph (Python)
- 모델
  - KcELECTRA: 문자의 사기 확률
  - Gemma 4 E2B (Ollama): 사기 종류와 신호
  - Claude Haiku 5.5: 다음 행동 고르기, 다시 보기
- 화면: Streamlit

설계는 기획서 `docs/project_plan.md`에 있습니다. 구현 순서는 기획서 부록 D를 따릅니다.

## 설치 (노트북)

준비물: Python 3.11, [Ollama](https://ollama.com/download), Anthropic API 키

```bash
# 1. 가상 환경과 패키지 (학습 패키지는 리눅스에서만 깔립니다)
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. 키: .env에 ANTHROPIC_API_KEY를 넣습니다
#    아직 없는 모델은 FAKE_MODELS에 적어 가짜로 씁니다 (.env.example 참고)
cp .env.example .env

# 3. Ollama와 Gemma 4 E2B (학습 전 모델)
#    Ollama 앱을 켜 두거나, brew로 깔았다면: brew services start ollama
ollama pull gemma4:e2b
```

## 설치 확인

```bash
pytest
python -c "from dotenv import load_dotenv; load_dotenv(); from langchain_anthropic import ChatAnthropic; print(ChatAnthropic(model='claude-haiku-5-5', max_tokens=20).invoke('한 단어로 답해 주세요: 안녕').content)"
python -c "from langchain_ollama import ChatOllama; print(ChatOllama(model='gemma4:e2b', reasoning=False).invoke('한 단어로 답해 주세요: 안녕').content)"
```

`pytest`는 Python 버전과 패키지 불러오기를 확인합니다. 아래 두 줄은 Claude와 Gemma가 답하는지 봅니다. Gemma는 생각하기(thinking)가 기본으로 켜져 있어 느리므로 끄고 묻습니다. 처음 한 번은 모델을 올리느라 수십 초 걸릴 수 있습니다.

## 실행

```bash
streamlit run app.py
```

`app.py`는 8단계에서 만듭니다.

## 폴더

```
app.py            Streamlit 화면
agent/            서비스 코드 (노트북에서 돎)
  state.py        State, 결과 형식, 종류·상황·신호 이름
  graph.py        노드 연결: 갈림길, 반복, 한도
  nodes.py        노드 10개
  score.py        점수 규칙, 점수 내역, 바꿔 보기
  models.py       KcELECTRA, Gemma, Claude 부르기와 가짜 모델
  prompts.py      Gemma 질문 문장
  tools.py        링크·번호 조사, 공식 자료 찾기
  privacy.py      가리기(mask), 밖으로 보낼 요약(outbound)
rules/            점수, 할 일, 공식 연락처, 질문 표
train/            데이터 나누기, 학습 데이터 만들기, RunPod 학습
eval/             시험 6개
tests/            pytest
data/             데이터 (git에는 README.md와 split/의 글 ID만 올림)
models/           학습한 모델 파일 (git에 올리지 않음)
```

## 데이터

받는 방법과 라이선스는 [data/README.md](data/README.md)에 있습니다.

## 지키는 것

- 노트북에서는 학습하지 않습니다. 학습은 RunPod(리눅스)에서만 합니다.
- 데이터 파일과 원래 글은 git에 올리지 않습니다. `data/split/`에는 글 ID만 둡니다.
- RunPod에는 가린 학습 데이터만 올리고, 학습이 끝나면 지웁니다.
- Claude에는 `agent/privacy.py`의 `outbound`가 만든 요약만 보냅니다.
- `.env`는 git에 올리지 않습니다.
