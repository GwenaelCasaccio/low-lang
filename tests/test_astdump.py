"""The syntax tree as text (#250): the format bootstrap/parse.cl will print too."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import astdump, parser
from cpu_lang import syntax as s
from cpu_lang.cli import app

ROOT = Path(__file__).parent.parent
CORPUS = sorted([*ROOT.glob("examples/*.cl"), *ROOT.glob("src/cpu_lang/lib/std/*.cl"), *ROOT.glob("bootstrap/*.cl")])


def test_a_field_at_its_default_is_skipped_and_the_next_ones_named() -> None:
    assert astdump.node(s.VarDecl("k", "u64", 3, init=s.Imm(0))) == '(VarDecl "k" "u64" 3 init=(Imm 0))'
    assert astdump.node(s.VarDecl("k", "u64", 3)) == '(VarDecl "k" "u64" 3)'
    cond = s.Cond(s.Name("k"), "<", s.Name("s.len"), 4)
    assert astdump.node(s.If(cond, (s.Break(5),), (), None, 4)) == (
        '(If (Cond (Name "k") "<" (Name "s.len") 4) [(Break 5)] [] nil 4)'
    )


def test_strings_none_and_bools() -> None:
    assert astdump.node(s.StrLit('a "b"\n\\')) == '(StrLit "a \\"b\\"\\n\\\\")'
    assert astdump.node((None, True, False, -1)) == "[nil 1 0 -1]"


def test_one_item_a_line_in_order() -> None:
    source = "import std.io\n\nglobal N: u64 = 4\n\nfn f(a: u64) -> u64 {\n    return a + N\n}\n"
    source += '\ntest "t" {\n    assert(f(1) == 5)\n}\n'  # the tests last
    lines = astdump.dump(parser.parse(source, expand=False, imports=False)).splitlines()
    assert lines[0] == '["std.io" 1 nil]'
    assert lines[1] == '(Global "N" "u64" nil [4] 0 3)'
    assert lines[2] == (
        '(Function "f" [(Param "a" "u64" 5)] [(Return (BinOp "+" (Name "a") (Name "N")) 6)] 5 ret="u64")'
    )
    assert lines[3] == '(Test "t" [(Assert (BinOp "==" (FnCall "f" [(Imm 1)]) (Imm 5)) 10)] 9)'


@pytest.mark.parametrize("path", CORPUS, ids=lambda p: p.name)
def test_every_file_of_the_corpus_dumps(path: Path) -> None:
    text = astdump.dump(parser.parse(path.read_text(), expand=False, imports=False))
    assert text.endswith("\n") and "\n\n" not in text


def test_cpu_lang_ast() -> None:
    res = CliRunner().invoke(app, ["ast", str(ROOT / "examples" / "cat.cl")])
    assert res.exit_code == 0, res.output
    assert res.output.splitlines()[0] == '["std.sys" 11 nil]'


def test_the_other_fields_of_the_module_after() -> None:
    """target, uarch, the generic uses: `name=value`, one a line, when not at their default."""
    source = "target x86_64 uarch golden_cove\n\nfn f(v: ptr<Vec<u64>>) {\n}\n"
    lines = astdump.dump(parser.parse(source, expand=False, imports=False)).splitlines()
    assert lines[1:] == ['target="x86_64"', 'uarch="golden_cove"', 'generic_uses=[["Vec" 3]]']


def test_the_time_a_pass_took_is_left_out() -> None:
    """applied=: each Applied without its seconds (measured, never the same twice), as irdump."""
    done = s.Applied("f", 2, "sroa(v)", True, "v : 0 champ(s) en variables ()", (), seconds=0.25)
    text = astdump.dump(s.Module(applied=(done,)))
    assert text == 'applied=[(Applied "f" 2 "sroa(v)" 1 "v : 0 champ(s) en variables ()" [])]\n'
