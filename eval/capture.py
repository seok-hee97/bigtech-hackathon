"""캡처 입력 확인 (기획서 3장 선택 1순위, 부록 D 12단계): 캡처 5장의 글이 맞게 나오는지.

팀이 data/eval/captures/에 캡처와 정답 글을 같은 이름으로 둡니다:
  c01.png + c01.txt (캡처에 보이는 글을 사람이 옮긴 것, 줄바꿈은 상관없음)
캡처는 지어낸 대화로 만들고 실제 사람의 이름·번호를 넣지 않습니다 (원래 이미지가 Claude에 감).

python -m eval.capture            # data/eval/captures, Claude로 옮김 (원래 이미지가 Claude에 감)
python -m eval.capture --local    # 이 컴퓨터 안에서 옮김 (macOS Vision, agent/ocr.py. 화면의 기본 방법)
python -m eval.capture --fake     # 가짜 Claude로 흐름만

맞음 = 띄어쓰기를 뺀 두 글의 비슷한 정도(rapidfuzz ratio)가 95 이상.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from rapidfuzz import fuzz

from agent import ocr
from agent.models import FakeClaude, Reply, fake_names, load_claude

ROOT = Path(__file__).resolve().parents[1]
CAPTURE_DIR = ROOT / "data" / "eval" / "captures"
PASS = 95
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def similarity(got: str, want: str) -> float:
    squash = lambda s: re.sub(r"\s", "", s)  # noqa: E731
    return round(fuzz.ratio(squash(got), squash(want)), 1)


def pairs(directory: Path) -> list[tuple[Path, Path]]:
    out = []
    for image in sorted(p for p in directory.iterdir() if p.suffix.lower() in TYPES):
        answer = image.with_suffix(".txt")
        if not answer.exists():
            raise SystemExit(f"정답 글이 없습니다: {answer.name}")
        out.append((image, answer))
    return out


def check(directory: Path, claude) -> list[dict]:
    rows = []
    for image, answer in pairs(directory):
        want = answer.read_text(encoding="utf-8")
        reply = claude.transcribe(image.read_bytes(), TYPES[image.suffix.lower()])
        score = similarity(reply.value["글"], want)
        rows.append({"capture": image.name, "similarity": score, "ok": score >= PASS, "calls": reply.calls,
                     "got": reply.value["글"]})
    return rows


class LocalReader:
    """check()가 Claude처럼 부를 수 있게 (Claude 호출 수는 0)."""

    def transcribe(self, image: bytes, media_type: str) -> Reply:
        return Reply({"글": ocr.transcribe(image)}, calls=0)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path, nargs="?", default=CAPTURE_DIR)
    parser.add_argument("--fake", action="store_true")
    parser.add_argument("--local", action="store_true", help="이 컴퓨터 안에서 옮김 (macOS Vision)")
    args = parser.parse_args()
    if not args.directory.exists():
        raise SystemExit(f"캡처 폴더가 없습니다: {args.directory}")
    if args.local:
        if not ocr.available():
            raise SystemExit("이 컴퓨터에서는 컴퓨터 안 글 옮기기(macOS의 Vision)를 쓸 수 없습니다")
        rows = check(args.directory, LocalReader())
        result = args.directory / "result_local.json"
    elif not args.fake and "claude" in fake_names():  # eval.run과 같이: 가짜 Claude의 결과를 실제 결과로 적지 않음
        raise SystemExit(".env의 FAKE_MODELS에 claude가 있습니다. 실제 확인에는 빼고, 흐름만 볼 때는 --fake로 돌립니다")
    else:
        rows = check(args.directory, FakeClaude() if args.fake else load_claude())
        result = args.directory / ("result_fake.json" if args.fake else "result.json")
    result.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in rows:
        print(f"{r['capture']}: {r['similarity']} {'맞음' if r['ok'] else '틀림'}")
    print(f"맞음 {sum(r['ok'] for r in rows)} / {len(rows)} (완료 기준: 5장 모두)")


if __name__ == "__main__":
    main()
