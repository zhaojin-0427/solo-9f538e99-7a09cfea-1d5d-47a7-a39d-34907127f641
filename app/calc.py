"""折省走缝的纯几何计算。

所有尺寸均为整数毫米，从起缝点沿展开的缝线量取。一段省道
``[start, end)`` 折合后两端并到同一点，省道内部不参与走缝，
因此折后走缝位置与展开原位之间有一个可逆（折点处一对二）的映射。
"""

from __future__ import annotations

import itertools
from typing import Any

MAX_DARTS = 3
MIN_DART_GAP = 1
MAX_LENGTH = 100_000

SIDE_KEYS = {"a": "side_a", "b": "side_b"}
SIDE_LABELS = {"a": "缝线 A", "b": "缝线 B"}


class ValidationError(ValueError):
    """输入的折法数据不合法。"""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("；".join(errors))


class PositionError(ValueError):
    """某个展开位置不能用于走缝对位。"""


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _validate_side(raw: Any, label: str) -> tuple[dict | None, list[str]]:
    errors: list[str] = []
    if not isinstance(raw, dict):
        return None, [f"{label}：缺少缝线数据"]

    length = _as_int(raw.get("length"))
    if length is None:
        errors.append(f"{label}：缝线长度必须是整数毫米")
    elif length < 1:
        errors.append(f"{label}：缝线长度至少为 1 mm")
    elif length > MAX_LENGTH:
        errors.append(f"{label}：缝线长度不能超过 {MAX_LENGTH} mm")

    darts_raw = raw.get("darts", [])
    if darts_raw is None:
        darts_raw = []
    if not isinstance(darts_raw, list):
        errors.append(f"{label}：省道区间必须是数组")
        darts_raw = []

    parsed: list[tuple[int, int, int]] = []
    for index, item in enumerate(darts_raw, start=1):
        if not isinstance(item, dict):
            errors.append(f"{label}：第 {index} 段省道格式不正确")
            continue
        start = _as_int(item.get("start"))
        end = _as_int(item.get("end"))
        if start is None or end is None:
            errors.append(f"{label}：第 {index} 段省道的起点和终点必须是整数毫米")
            continue
        parsed.append((start, end, index))

    if len(parsed) > MAX_DARTS:
        errors.append(f"{label}：每侧最多 {MAX_DARTS} 段省道")

    length_ok = length is not None and 1 <= length <= MAX_LENGTH
    range_ok = length_ok
    if length_ok:
        for start, end, index in parsed:
            if start < 0 or end > length:
                errors.append(f"{label}：第 {index} 段省道需落在 0–{length} mm 范围内")
                range_ok = False
            elif start >= end:
                errors.append(f"{label}：第 {index} 段省道的终点必须大于起点")
                range_ok = False

    if range_ok and length_ok:
        ordered = sorted(parsed)
        for previous, current in itertools.pairwise(ordered):
            if current[0] - previous[1] < MIN_DART_GAP:
                errors.append(
                    f"{label}：省道之间需至少间隔 {MIN_DART_GAP} mm"
                    f"（第 {previous[2]} 段与第 {current[2]} 段）"
                )
        total_width = sum(end - start for start, end, _ in ordered)
        if total_width >= length:
            errors.append(f"{label}：省道总宽需小于缝线长度，折后至少保留 1 mm 走缝")

    if errors:
        return None, errors

    normalized = {
        "length": length,
        "darts": [
            {"start": start, "end": end}
            for start, end, _ in sorted(parsed, key=lambda item: item[0])
        ],
    }
    return normalized, []


def validate_config(raw: Any) -> dict:
    """校验并规范化整份折法数据，失败时抛出 :class:`ValidationError`。"""

    if not isinstance(raw, dict):
        raise ValidationError(["折法数据格式不正确"])
    if "config" in raw and isinstance(raw["config"], dict):
        raw = raw["config"]

    side_a, errors_a = _validate_side(raw.get("side_a"), "缝线 A")
    side_b, errors_b = _validate_side(raw.get("side_b"), "缝线 B")
    errors = errors_a + errors_b
    if errors:
        raise ValidationError(errors)
    assert side_a is not None and side_b is not None
    return {"side_a": side_a, "side_b": side_b}


def _side(config: dict, side: str) -> dict:
    try:
        return config[SIDE_KEYS[side]]
    except KeyError as exc:  # pragma: no cover - 由调用方校验
        raise ValueError(f"未知的缝线侧：{side}") from exc


def dart_width(dart: dict) -> int:
    return dart["end"] - dart["start"]


def total_dart_width(side_data: dict) -> int:
    return sum(dart_width(dart) for dart in side_data["darts"])


def folded_length(side_data: dict) -> int:
    return side_data["length"] - total_dart_width(side_data)


def fold_points(side_data: dict) -> list[dict]:
    """折点：展开原位区间两端在折后并成的同一走缝坐标。"""

    points: list[dict] = []
    consumed = 0
    for dart in side_data["darts"]:
        points.append(
            {
                "walk": dart["start"] - consumed,
                "start": dart["start"],
                "end": dart["end"],
            }
        )
        consumed += dart_width(dart)
    return points


def is_inside_dart(side_data: dict, x: int) -> bool:
    return any(dart["start"] < x < dart["end"] for dart in side_data["darts"])


def dart_at(side_data: dict, x: int) -> dict | None:
    for dart in side_data["darts"]:
        if dart["start"] <= x <= dart["end"]:
            return dart
    return None


def walk_of_flat(side_data: dict, x: int) -> int | None:
    """展开原位 ``x`` 对应的折后走缝距离；省道内部返回 ``None``。"""

    if isinstance(x, bool) or not isinstance(x, int):
        return None
    if x < 0 or x > side_data["length"]:
        return None

    consumed = 0
    for dart in side_data["darts"]:
        start = dart["start"]
        end = dart["end"]
        if x < start:
            return x - consumed
        if x == start:
            return start - consumed
        if x < end:
            return None
        consumed += end - start
        if x == end:
            return x - consumed
    return x - consumed


def flat_positions_for_walk(side_data: dict, walk: int) -> list[dict]:
    """折后走缝距离对应的展开原位。

    普通位置返回一个点；走到折点时返回省道两端两个点（折合后并到一点）。
    """

    folded = folded_length(side_data)
    if isinstance(walk, bool) or not isinstance(walk, int):
        return []
    if walk < 0 or walk > folded:
        return []

    consumed = 0
    for dart in side_data["darts"]:
        fold_walk = dart["start"] - consumed
        if walk < fold_walk:
            return [{"x": walk + consumed, "kind": "plain"}]
        if walk == fold_walk:
            return [
                {"x": dart["start"], "kind": "fold_start"},
                {"x": dart["end"], "kind": "fold_end"},
            ]
        consumed += dart_width(dart)
    return [{"x": walk + consumed, "kind": "plain"}]


def alignment(config: dict) -> dict:
    folded_a = folded_length(config["side_a"])
    folded_b = folded_length(config["side_b"])
    return {
        "state": "ready" if folded_a == folded_b else "paused",
        "folded_a": folded_a,
        "folded_b": folded_b,
        "difference": abs(folded_a - folded_b),
    }


def enrich_side(side_data: dict) -> dict:
    enriched = {
        "length": side_data["length"],
        "darts": [dict(dart) for dart in side_data["darts"]],
    }
    enriched["total_dart_width"] = total_dart_width(side_data)
    enriched["folded_length"] = folded_length(side_data)
    enriched["fold_points"] = fold_points(side_data)
    return enriched


def map_position(config: dict, side: str, x: int) -> dict:
    """把 ``side`` 上的展开原位映射到对侧的同一走缝距离。"""

    if side not in SIDE_KEYS:
        raise PositionError("缝线侧只能是 a 或 b")
    source_side = _side(config, side)
    target_side_key = "b" if side == "a" else "a"
    target_side = _side(config, target_side_key)

    if isinstance(x, bool) or not isinstance(x, int):
        raise PositionError("原位位置必须是整数毫米")
    if x < 0 or x > source_side["length"]:
        raise PositionError(
            f"{SIDE_LABELS[side]} 原位需在 0–{source_side['length']} mm 范围内"
        )
    if is_inside_dart(source_side, x):
        dart = dart_at(source_side, x)
        assert dart is not None
        raise PositionError(
            f"{SIDE_LABELS[side]} {x} mm 落在省道内部"
            f"（{dart['start']}–{dart['end']} mm），不可选；可点选省道两端。"
        )

    walk = walk_of_flat(source_side, x)
    if walk is None:  # 理论上不会发生，保留防御
        raise PositionError(f"{SIDE_LABELS[side]} {x} mm 不是有效的走缝位置")

    points = flat_positions_for_walk(target_side, walk)
    if not points:
        raise PositionError("对侧找不到同一走缝距离的位置")

    kind_labels = {
        "plain": "原位",
        "fold_start": "省道起端",
        "fold_end": "省道终端",
    }
    for point in points:
        point["label"] = kind_labels[point["kind"]]

    return {
        "source": {"side": side, "x": x, "walk": walk},
        "target": {
            "side": target_side_key,
            "points": points,
            "fold": len(points) > 1,
        },
        "folded_length": folded_length(source_side),
    }


def position_walks(side_data: dict, positions: list[int]) -> list[dict]:
    """逐点给出展开原位的走缝距离；无效位置 ``walk`` 为 ``None``。"""

    result = []
    for x in positions:
        walk = walk_of_flat(side_data, x)
        result.append({"x": x, "walk": walk, "valid": walk is not None})
    return result


def evaluate_mark(
    config: dict, a_positions: list[int], b_positions: list[int]
) -> dict:
    """按当前折法复核一个记号，不修改记号本身的位置。"""

    a_points = position_walks(config["side_a"], a_positions)
    b_points = position_walks(config["side_b"], b_positions)
    walls = [point["walk"] for point in a_points + b_points]
    valid = all(walk is not None for walk in walls)
    same = valid and len(set(walls)) == 1
    if not valid:
        reason = "有位置落入省道内部或超出缝线范围，需重画"
    elif not same:
        reason = (
            "走缝距离不一致（A "
            + "/".join(str(walk) for walk in (p["walk"] for p in a_points))
            + " mm，B "
            + "/".join(str(walk) for walk in (p["walk"] for p in b_points))
            + " mm），需重画"
        )
    else:
        reason = f"同一走缝距离 {walls[0]} mm"
    return {
        "status": "registered" if same else "redraw",
        "walk": walls[0] if same else None,
        "reason": reason,
        "a": a_points,
        "b": b_points,
    }


def _normalize_positions(raw: Any, side_label: str, length: int) -> list[int]:
    if not isinstance(raw, list) or not raw:
        raise PositionError(f"{side_label}：至少需要一个原位")
    if len(raw) > 2:
        raise PositionError(f"{side_label}：单侧最多两个原位（折点两端）")
    positions: list[int] = []
    for value in raw:
        if isinstance(value, bool) or not isinstance(value, int):
            raise PositionError(f"{side_label}：原位必须是整数毫米")
        if value < 0 or value > length:
            raise PositionError(f"{side_label}：原位需在 0–{length} mm 范围内")
        if value in positions:
            raise PositionError(f"{side_label}：原位不能重复")
        positions.append(value)
    return sorted(positions)


def validate_mark_positions(
    config: dict, a_positions: Any, b_positions: Any
) -> tuple[list[int], list[int], int]:
    """校验一个记号能否按当前折法登记，返回规范化位置与共同走缝距离。"""

    a_norm = _normalize_positions(
        a_positions, "A", config["side_a"]["length"]
    )
    b_norm = _normalize_positions(
        b_positions, "B", config["side_b"]["length"]
    )

    for side_key, positions, label in (
        ("side_a", a_norm, "A"),
        ("side_b", b_norm, "B"),
    ):
        side_data = config[side_key]
        for x in positions:
            if is_inside_dart(side_data, x):
                dart = dart_at(side_data, x)
                assert dart is not None
                raise PositionError(
                    f"{label} 位置 {x} mm 落在省道内部"
                    f"（{dart['start']}–{dart['end']} mm），不能登记"
                )

    evaluation = evaluate_mark(config, a_norm, b_norm)
    if evaluation["status"] != "registered":
        raise PositionError(evaluation["reason"].replace("，需重画", "，不能登记"))
    return a_norm, b_norm, evaluation["walk"]
