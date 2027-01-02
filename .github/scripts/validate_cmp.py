"""asm --validate by Python and by ir.cl (--compiler ircl) compared (#931): validate_cmp.py DIR.

DIR holds NAME.python.txt and NAME.ircl.txt, the stderr of each run. The times « (N ms) » are left
out, and the console's wrapping with them. The same text is green; so is an ir.cl refusal, told by
its note « note: compilé par Python (ir.cl : ...) », the rest being Python's. Anything else (another
verdict, another proof text) is red: exit code 1. The refusals are counted."""

from __future__ import annotations

import re
import sys
from pathlib import Path

NOTE = "note: compilé par Python (ir.cl : "


def timeless(text: str) -> str:
    return " ".join(re.sub(r"\(\d+\s+ms\)", "", text).split())


def main(folder: Path) -> int:
    same = refused = 0
    bad = []
    for python in sorted(folder.glob("*.python.txt")):
        name = python.name.removesuffix(".python.txt")
        want = timeless(python.read_text())
        got = (folder / f"{name}.ircl.txt").read_text()
        if got.startswith(NOTE):
            note, _, rest = got.partition("\n")
            print(f"{name} : refusé par ir.cl ({note.removeprefix(NOTE).removesuffix(')')})")
            ok = timeless(rest) == want
            refused += ok
        else:
            ok = timeless(got) == want
            same += ok
        if not ok:
            bad.append(name)
            print(f"{name} : DIFFÉRENT\n  Python : {want}\n  ir.cl  : {timeless(got)}")
    print(f"identiques {same}, refusés par ir.cl {refused}, différents {len(bad)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
