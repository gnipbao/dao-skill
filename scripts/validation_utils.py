"""Shared helpers for deterministic Markdown validation."""

from __future__ import annotations

import re


def scan_markdown(text: str) -> tuple[str, bool]:
    """Return visible prose and whether every fenced block was closed."""
    output: list[str] = []
    fence = ""
    in_comment = False
    for line in text.splitlines():
        if fence:
            if re.fullmatch(r" {0,3}" + fence + fence[0] + r"*[ \t]*", line):
                fence = ""
            output.append("")
            continue

        # A literal HTML comment in a code sample must not hide later prose.
        visible = ""
        while line:
            if in_comment:
                _, end, line = line.partition("-->")
                in_comment = not end
            else:
                prefix, start, line = line.partition("<!--")
                visible += prefix
                in_comment = bool(start)

        opener = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", visible)
        if opener and (opener[1][0] == "~" or "`" not in opener[2]):
            fence = opener[1]
            output.append("")
        else:
            output.append(visible)
    return "\n".join(output), not fence


def strip_nonsemantic_markdown(text: str) -> str:
    """Remove HTML comments and fenced code before checking semantic markers."""
    return scan_markdown(text)[0]
