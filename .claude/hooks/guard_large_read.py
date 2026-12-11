"""Claude Code PreToolUse hook: refuse whole reads of large source files.

Every model call re-reads the agent's context, so reading a 5,000-line file
whole costs tens of thousands of tokens on every later call. This hook lets a
Read through when the file is small or when the call asks for a bounded range
(offset/limit), and otherwise asks the agent to grep first.

Exit code 2 blocks the call and shows stderr to the agent; 0 lets it through.
"""

import json
import os
import sys

MAX_WHOLE_LINES = 400   # files up to this size may be read whole
MAX_RANGE_LINES = 600   # largest range one Read may ask for
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf", ".ipynb"}


def count_lines(path: str, stop_after: int) -> int:
    lines = 0
    with open(path, "rb") as handle:
        for _ in handle:
            lines += 1
            if lines > stop_after:
                break
    return lines


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    tool_input = payload.get("tool_input") or {}
    path = tool_input.get("file_path") or ""
    if not path or os.path.splitext(path)[1].lower() in SKIP_SUFFIXES or not os.path.isfile(path):
        return 0
    limit = tool_input.get("limit")
    if isinstance(limit, int) and 0 < limit <= MAX_RANGE_LINES:
        return 0
    lines = count_lines(path, max(MAX_WHOLE_LINES, MAX_RANGE_LINES))
    if lines <= MAX_WHOLE_LINES:
        return 0
    print(
        f"{os.path.basename(path)} has more than {MAX_WHOLE_LINES} lines. "
        f"Find what you need with `grep -n` (Grep tool), then Read it with offset and "
        f"limit <= {MAX_RANGE_LINES}. See the budget section of the deepdeck-learner-overview skill.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
