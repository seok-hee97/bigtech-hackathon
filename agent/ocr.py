"""캡처 이미지 → 글을 이 컴퓨터 안에서 (macOS Vision, 12단계 선택 기능의 기본 방법, 2026-12-06 검토).

원래 이미지를 밖으로 보내지 않습니다. Claude로 옮기기는 글이 이상할 때만 따로 동의받고 씁니다 (app.capture_view).
macOS가 아니거나 pyobjc-framework-Vision이 없으면 쓸 수 없고, 화면은 Claude로 옮기기만 보입니다.

고른 까닭 (캡처 5장, eval.capture와 같은 비슷한 정도): macOS Vision 99.8 (5장 모두 95 이상, 5장에 1.7초),
RapidOCR PP-OCRv5 한국어 80.8 (줄을 통째로 놓침). Claude로 옮기기는 100.0.
"""

from __future__ import annotations

import sys

# 말풍선 나누기 (이미지 너비·높이에 대한 비율)
SIDE_GAP = 0.08  # 가장 왼쪽 줄보다 이만큼 오른쪽에서 시작하고 가장 오른쪽 끝에 붙은 줄은 '나'
LINE_GAP = 0.6  # 위 줄과의 틈이 줄 높이의 이 배보다 작으면 같은 말풍선


class OcrFailed(Exception):
    pass


def available() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        import Vision  # noqa: F401
    except ImportError:
        return False
    return True


def read_lines(image: bytes) -> list[dict]:
    """글 줄마다 {text, x0, x1, y0, y1} (왼쪽 위가 0, 이미지 크기에 대한 비율)."""
    if not available():
        raise OcrFailed("이 컴퓨터에서는 쓸 수 없음 (macOS의 Vision 필요)")
    import Vision
    from Foundation import NSData

    data = NSData.dataWithBytes_length_(image, len(image))
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setRecognitionLanguages_(["ko-KR", "en-US"])
    request.setUsesLanguageCorrection_(True)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise OcrFailed(str(error) if error else "이미지를 읽지 못함")
    lines = []
    for obs in request.results() or []:
        top = obs.topCandidates_(1)
        if not top:
            continue
        box = obs.boundingBox()  # 왼쪽 아래가 0
        lines.append({"text": str(top[0].string()), "x0": box.origin.x, "x1": box.origin.x + box.size.width,
                      "y0": 1 - box.origin.y - box.size.height, "y1": 1 - box.origin.y})
    return lines


def bubbles(lines: list[dict]) -> str:
    """줄을 말풍선으로 묶음. 양쪽 말풍선이 다 있으면(대화) 줄 앞에 '상대:'·'나:'를 붙임 (Claude로 옮길 때와 같은 모양).
    한쪽뿐이면(문자) 붙이지 않음."""
    lines = sorted((ln for ln in lines if ln["text"].strip()), key=lambda ln: (ln["y0"], ln["x0"]))
    if not lines:
        return ""
    left = min(ln["x0"] for ln in lines)
    right = max(ln["x1"] for ln in lines)
    height = sorted(ln["y1"] - ln["y0"] for ln in lines)[len(lines) // 2]

    def side(ln: dict) -> str:
        return "나" if ln["x0"] - left > SIDE_GAP and right - ln["x1"] < SIDE_GAP else "상대"

    groups: list[dict] = []
    for ln in lines:
        who = side(ln)
        if groups and groups[-1]["side"] == who and ln["y0"] - groups[-1]["y1"] < LINE_GAP * height:
            groups[-1]["text"].append(ln["text"].strip())
            groups[-1]["y1"] = max(groups[-1]["y1"], ln["y1"])
        else:
            groups.append({"side": who, "text": [ln["text"].strip()], "y1": ln["y1"]})
    talk = len({g["side"] for g in groups}) == 2
    return "\n".join((f"{g['side']}: " if talk else "") + " ".join(g["text"]) for g in groups)


def transcribe(image: bytes) -> str:
    try:
        return bubbles(read_lines(image))
    except OcrFailed:
        raise
    except Exception as e:  # pyobjc의 다른 오류도 화면에서 '옮기지 못함'으로
        raise OcrFailed(f"{type(e).__name__}: {e}") from e
