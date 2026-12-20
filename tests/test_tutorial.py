"""The tutorial (docs/tutorial/*.md) stays true: each ```cl block is a whole file that compiles
(x86-64); one with `test "..."` blocks runs them, and each must pass. A block that shows an
error on purpose is fenced ```cl-error and only checked to fail. Other fences (```sh, ```text,
```asm) are not compiled."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cpu_lang import parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError

TUTORIAL = Path(__file__).parent.parent / "docs" / "tutorial"
FENCE = re.compile(r"^```(cl|cl-error)\n(.*?)^```$", re.M | re.S)


def _blocks() -> list[tuple[str, int, str, str]]:
    found = []
    for path in sorted(TUTORIAL.glob("*.md")):
        text = path.read_text()
        for m in FENCE.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            found.append((path.name, line, m.group(1), m.group(2)))
    return found


BLOCKS = _blocks()


@pytest.mark.parametrize(("name", "line", "fence", "code"), BLOCKS, ids=[f"{b[0]}:{b[1]}" for b in BLOCKS])
def test_each_example_of_the_tutorial(name: str, line: int, fence: str, code: str, tmp_path: Path) -> None:
    path = tmp_path / "example.cl"
    path.write_text(code)
    if fence == "cl-error":
        try:
            _, diags = sema.analyze(parser.parse(code, base=tmp_path))
        except ParseError:
            return
        assert [d for d in diags if d.level is Level.ERROR], f"{name}:{line} should not compile"
        return
    if 'test "' in code:
        outcomes, diags, _ = testing.run(path, target="x86_64")
        assert not [d for d in diags if d.level is Level.ERROR], (name, line, diags)
        assert outcomes and all(o.ok for o in outcomes), (name, line, [o for o in outcomes if not o.ok])
        return
    _, diags = sema.analyze(parser.parse(code, base=tmp_path))
    assert not [d for d in diags if d.level is Level.ERROR], (name, line, diags)
