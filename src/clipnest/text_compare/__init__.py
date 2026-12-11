"""Line and inline comparison for saved text clips."""

from __future__ import annotations

from difflib import SequenceMatcher


def _comparison_line(line: str, ignore_whitespace: bool) -> str:
    return "".join(line.split()) if ignore_whitespace else line


def _inline_segments(left: str, right: str) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Return text segments, marking changed portions for each side."""
    matcher = SequenceMatcher(a=left, b=right, autojunk=False)
    left_segments: list[dict[str, object]] = []
    right_segments: list[dict[str, object]] = []

    def add(target: list[dict[str, object]], value: str, changed: bool) -> None:
        if not value:
            return
        if target and target[-1]["changed"] == changed:
            target[-1]["text"] = str(target[-1]["text"]) + value
        else:
            target.append({"text": value, "changed": changed})

    for tag, left_start, left_end, right_start, right_end in matcher.get_opcodes():
        add(left_segments, left[left_start:left_end], tag != "equal")
        add(right_segments, right[right_start:right_end], tag != "equal")
    return left_segments, right_segments


def compare_text(left: str, right: str, ignore_whitespace: bool = False) -> dict[str, object]:
    """Compare two texts and return aligned lines and a compact change summary.

    ``lines`` contains aligned rows with 1-based source line numbers (or ``None``
    for a missing side). Each row has ``kind`` (``equal``, ``replace``,
    ``delete`` or ``insert``), ``left_text``, ``right_text``, and inline segment
    arrays. Original strings are returned unchanged for exact copy operations.
    """
    if not isinstance(left, str) or not isinstance(right, str):
        raise ValueError("待比较的内容必须是字符串")
    if not isinstance(ignore_whitespace, bool):
        raise ValueError("忽略空白选项必须是布尔值")

    left_lines = left.splitlines()
    right_lines = right.splitlines()
    left_keys = [_comparison_line(line, ignore_whitespace) for line in left_lines]
    right_keys = [_comparison_line(line, ignore_whitespace) for line in right_lines]
    matcher = SequenceMatcher(a=left_keys, b=right_keys, autojunk=False)
    rows: list[dict[str, object]] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                left_line = left_lines[i1 + offset]
                right_line = right_lines[j1 + offset]
                rows.append({
                    "kind": "equal",
                    "left_line": i1 + offset + 1,
                    "right_line": j1 + offset + 1,
                    "left_text": left_line,
                    "right_text": right_line,
                    "left_segments": [{"text": left_line, "changed": False}],
                    "right_segments": [{"text": right_line, "changed": False}],
                })
            continue

        left_count, right_count = i2 - i1, j2 - j1
        for offset in range(max(left_count, right_count)):
            has_left, has_right = offset < left_count, offset < right_count
            left_line = left_lines[i1 + offset] if has_left else None
            right_line = right_lines[j1 + offset] if has_right else None
            if has_left and has_right:
                left_segments, right_segments = _inline_segments(left_line, right_line)
                kind = "replace"
            elif has_left:
                left_segments, right_segments = ([{"text": left_line, "changed": True}], [])
                kind = "delete"
            else:
                left_segments, right_segments = ([], [{"text": right_line, "changed": True}])
                kind = "insert"
            rows.append({
                "kind": kind,
                "left_line": i1 + offset + 1 if has_left else None,
                "right_line": j1 + offset + 1 if has_right else None,
                "left_text": left_line,
                "right_text": right_line,
                "left_segments": left_segments,
                "right_segments": right_segments,
            })

    changed = [index for index, row in enumerate(rows) if row["kind"] != "equal"]
    return {
        "left": left,
        "right": right,
        "ignore_whitespace": ignore_whitespace,
        "lines": rows,
        "changed_rows": changed,
        "change_count": len(changed),
    }


__all__ = ["compare_text"]
