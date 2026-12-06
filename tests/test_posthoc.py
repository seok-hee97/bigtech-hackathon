"""사후 실험: 로컬 모델 '최소 주의'를 기존 기록으로 계산 (기획서 6.2, eval/posthoc.py). 파일과 API를 쓰지 않습니다."""

from eval.posthoc import compare, floor, table

GOLD = {"s1": {"scam": True}, "s2": {"scam": True}, "n1": {"scam": False}, "n2": {"scam": False}}


def test_floor_only_raises_below_caution():
    assert floor("낮음", 0.9995, 0.999) == "주의"
    assert floor("확인 부족", 0.9995, 0.999) == "주의"
    assert floor(None, 0.9995, 0.999) == "주의"  # C처럼 답이 없던 기록도 사기 아님에서 올라감
    assert floor("높음", 0.9995, 0.999) == "높음"  # 내리지 않음
    assert floor("낮음", 0.5, 0.999) == "낮음"
    assert floor("낮음", None, 0.999) == "낮음"  # 확률이 없으면 그대로


def test_compare_counts_new_finds_and_new_alarms():
    levels = {"s1": "높음", "s2": "낮음", "n1": "낮음", "n2": "낮음"}
    prob = {"s1": 0.9999, "s2": 0.9999, "n1": 0.9999, "n2": 0.001}
    out = compare(levels, prob, 0.999, GOLD)
    assert out["B"]["recall"] == 0.5 and out["B"]["fpr"] == 0.0
    assert out["floor"]["recall"] == 1.0 and out["floor"]["fpr"] == 0.5
    assert out["changed"] == [("n1", False, "낮음"), ("s2", True, "낮음")]
    text = table([{"set": "t1", "fake": False, "runs": [out]}])
    assert "사기 1건, 새 오경보 1건 (n1)" in text and "결정 규칙에 쓰지 않고" in text
