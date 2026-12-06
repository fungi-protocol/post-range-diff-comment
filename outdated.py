#!/usr/bin/env python3
"""Pick the visible range-diff comments old enough to hide, or of one push.

Reads one GraphQL comment node per line and prints the ids picked, oldest
first: `outdated.py DAYS` or `outdated.py --push BEFORE AFTER`.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone

MARKER = "<!-- post-range-diff-comment "


def main(argv: list[str]) -> int:
    comments = read(sys.stdin)
    if argv[0] == "--push":
        picked = same_push(comments, before=argv[1], after=argv[2])
    else:
        picked = outdated(comments, now=datetime.now(timezone.utc), days=float(argv[0]))
    for node_id in picked:
        print(node_id)
    return 0


def read(lines) -> list[dict]:
    """Parse comment nodes, oldest first.

    GitHub promises no order, and the duplicate check keeps the first, so
    they are sorted by `databaseId`, which grows as comments are created.
    """
    nodes = (json.loads(line) for line in lines if line.strip())
    return sorted(nodes, key=lambda c: c["databaseId"])


def outdated(comments: list[dict], *, now: datetime, days: float) -> list[str]:
    cutoff = now - timedelta(days=days)
    return [
        c["id"]
        for c in comments
        # Only comments this token wrote, so a person's comment is never hidden.
        if c["viewerDidAuthor"]
        and c["body"].startswith(MARKER)
        and not c["isMinimized"]
        and datetime.fromisoformat(c["createdAt"].replace("Z", "+00:00")) <= cutoff
    ]


def same_push(comments: list[dict], *, before: str, after: str) -> list[str]:
    marker = f"{MARKER}before={before} after={after} -->"
    return [
        c["id"]
        for c in comments
        if c["viewerDidAuthor"]
        and c["body"].startswith(marker)
        and not c["isMinimized"]
    ]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
