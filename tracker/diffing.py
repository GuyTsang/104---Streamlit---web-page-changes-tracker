from __future__ import annotations

import difflib


def compute_diff_html(before: str, after: str, *, context_lines: int = 3) -> str:
    before_lines = before.splitlines()
    after_lines = after.splitlines()

    differ = difflib.HtmlDiff(tabsize=2, wrapcolumn=120)
    return differ.make_file(
        fromlines=before_lines,
        tolines=after_lines,
        fromdesc="Before",
        todesc="After",
        context=True,
        numlines=context_lines,
    )


def compute_unified_diff(before: str, after: str, *, n: int = 3) -> str:
    before_lines = before.splitlines(keepends=False)
    after_lines = after.splitlines(keepends=False)
    return "\n".join(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile="before",
            tofile="after",
            lineterm="",
            n=n,
        )
    )
