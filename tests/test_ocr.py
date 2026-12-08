"""캡처 → 글을 이 컴퓨터 안에서 (agent/ocr.py, macOS Vision, 2026-12-06 검토)."""

from pathlib import Path

import pytest

from agent import ocr

CAPTURES = Path(__file__).resolve().parents[1] / "data" / "eval" / "captures"


def line(text, x0, x1, y0, y1):
    return {"text": text, "x0": x0, "x1": x1, "y0": y0, "y1": y1}


def test_bubbles_label_both_sides_and_join_wrapped_lines():
    # 왼쪽은 상대, 오른쪽 끝에 붙은 것은 나. 줄 사이 틈이 작으면 같은 말풍선 (Claude로 옮길 때와 같은 모양)
    lines = [
        line("안녕하세요 한결로지스", 0.06, 0.53, 0.06, 0.11), line("박팀장입니다", 0.06, 0.25, 0.12, 0.17),
        line("서류는 어디서 받나요?", 0.37, 0.93, 0.45, 0.50),
        line("고객님 만나서", 0.06, 0.40, 0.60, 0.65),
    ]
    assert ocr.bubbles(lines) == "상대: 안녕하세요 한결로지스 박팀장입니다\n나: 서류는 어디서 받나요?\n상대: 고객님 만나서"


def test_bubbles_one_side_has_no_labels():
    # 문자처럼 한쪽뿐이면 '상대:'를 붙이지 않음
    lines = [line("[국외발신] 누리테크 인사팀입니다.", 0.05, 0.53, 0.06, 0.11),
             line("서류전형 합격을 축하드립니다.", 0.05, 0.48, 0.12, 0.17),
             line("http://nuri-interview.example/app", 0.05, 0.57, 0.45, 0.50)]
    assert ocr.bubbles(lines) == ("[국외발신] 누리테크 인사팀입니다. 서류전형 합격을 축하드립니다.\n"
                                  "http://nuri-interview.example/app")
    assert ocr.bubbles([]) == "" and ocr.bubbles([line("  ", 0, 1, 0, 1)]) == ""


def test_not_available_is_a_failure_not_a_crash(monkeypatch):
    monkeypatch.setattr(ocr, "available", lambda: False)
    with pytest.raises(ocr.OcrFailed, match="쓸 수 없음"):
        ocr.transcribe(b"\x89PNG")


@pytest.mark.skipif(not ocr.available(), reason="macOS의 Vision이 없음")
def test_broken_image_is_a_failure():
    with pytest.raises(ocr.OcrFailed):
        ocr.transcribe(b"not an image")


@pytest.mark.skipif(not ocr.available() or not (CAPTURES / "c01.png").exists(), reason="macOS Vision 또는 캡처 없음")
def test_five_captures_like_eval_capture():
    # eval.capture --local과 같은 기준: 띄어쓰기를 뺀 비슷한 정도 95 이상 (2026-12-06: 5장 모두, 평균 99.8)
    from eval.capture import similarity

    for image in sorted(CAPTURES.glob("c0*.png")):
        got = ocr.transcribe(image.read_bytes())
        assert similarity(got, image.with_suffix(".txt").read_text(encoding="utf-8")) >= 95, image.name
