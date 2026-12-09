from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import parser
from cpu_lang.ir import Level
from cpu_lang.sema import analyze

SOMME = """fn somme(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = a[i]
        s += x
    }
    return s
}
"""


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return tmp_path


def test_import_merges_functions_and_marks_their_module(tmp_path: Path) -> None:
    base = _tree(tmp_path, {"outils/somme.cl": SOMME})
    src = "import outils.somme\nglobal t: [u64; 4] = [1, 2, 3, 4]\nfn f() -> u64 {\n    return somme(t, 4)\n}\n"
    program, diags = analyze(parser.parse(src, base=base))
    assert not [d for d in diags if d.level is Level.ERROR]
    by_name = {f.name: f for f in program.functions}
    assert by_name["somme"].module == "outils.somme"
    assert by_name["f"].module is None


def test_the_same_module_twice_is_merged_once(tmp_path: Path) -> None:
    base = _tree(tmp_path, {"s.cl": SOMME, "b.cl": "import s\nfn b() {\n}\n"})
    module = parser.parse("import s\nimport b\nfn f() {\n}\n", base=base)
    assert [f.name for f in module.functions].count("somme") == 1


@pytest.mark.parametrize(
    ("files", "src", "message"),
    [
        ({}, "import nulle.part\n", "module introuvable (nulle/part.cl)"),
        ({"bad.cl": "fn g() -> u64 {\n    return y\n}\n"}, "import bad\n", "bad.cl:2: nom inconnu 'y'"),
        ({"s.cl": SOMME}, "import s\nfn somme() {\n}\n", "la fonction 'somme' est déjà défini(e)"),
        ({"c1.cl": "import c2\n", "c2.cl": "import c1\n"}, "import c1\n", "import circulaire"),
    ],
)
def test_import_errors(tmp_path: Path, files: dict[str, str], src: str, message: str) -> None:
    base = _tree(tmp_path, files)
    with pytest.raises(parser.ParseError) as info:
        parser.parse(src, base=base)
    assert message in info.value.message
    assert info.value.line == 1
