"""`const T: [u32; 256] = |i| crc(i)`: a table computed from the index (#470)."""

from __future__ import annotations

import zlib
from pathlib import Path

import pytest

from cpu_lang import parser, syntax, testing

from .conftest import compile_source
from .test_comptime_functions import FUNCTIONS, both


def _table(module: syntax.Module, name: str) -> tuple[object, ...]:
    g = next(g for g in module.globals if g.name == name)
    assert g.count == len(g.values)
    return g.values


def test_the_crc32_table_is_the_known_one() -> None:
    module = parser.parse(FUNCTIONS + "const T: [u32; 256] = |i| crc(i)\n")

    def known(i: int) -> int:  # zlib.crc32 of one byte, without its two inversions
        return zlib.crc32(bytes([i ^ 255])) ^ 0xFFFFFFFF ^ 0x00FFFFFF

    assert _table(module, "T") == tuple(known(i) for i in range(256))


def test_the_powers_of_ten_of_std_num() -> None:
    module = parser.parse("import std.num\nfn f() -> u64 {\n    return u64_parse(0, 0)\n}\n", expand=False)
    tables = [g.values for g in module.globals if g.name.endswith("_NUM_POW10")]
    assert tables in ([tuple(10**k for k in range(9))], [])
    source = (Path(parser.__file__).parent / "lib/std/num.cl").read_text()
    assert _table(parser.parse(source), "_NUM_POW10") == tuple(10**k for k in range(9))


def test_tables_of_tables_and_sizes() -> None:
    module = parser.parse(
        "const LAST: [u64; 1] = |i| S[i + 7]\nconst S: [u64; N * 2] = |i| SQ[i] + N\nconst SQ: [u16; 8] = |i| i * i\n"
        "const N = 4\nglobal G: [i8; 4] = |i| i8(i - 2)\nconst B: [bool; 3] = |i| i == 1\n"
    )
    assert _table(module, "S") == tuple(i * i + 4 for i in range(8))
    assert _table(module, "G") == (-2, -1, 0, 1)
    assert _table(module, "B") == (0, 1, 0)
    assert next(g for g in module.globals if g.name == "LAST").values == (53,)


@both
def test_read_at_run_time(tmp_path: Path, target: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(
        FUNCTIONS + "const T: [u32; 256] = |i| crc(i)\nglobal G: [i16; 5] = |i| i16(i * 100 - 200)\n"
        'fn at(i: u64) -> u32 {\n    return T[i]\n}\ntest "table" {\n'
        "    for (var i: u64 = 0; i < 256; i += 1) {\n        var a: u32 = at(i)\n"
        "        var b: u32 = crc(u8(i))\n        assert(a == b)\n    }\n"
        "    var g: i16 = G[0]\n    assert(g == -200)\n}\n"
    )
    outcomes, *_ = testing.run(path, target=target)
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == []
    assert len(outcomes) == 1


def test_an_imported_function_fills_a_table(tmp_path: Path) -> None:
    (tmp_path / "m.cl").write_text(
        "@comptime\nfn m_sq(x: u64) -> u64 {\n    return x * x\n}\nconst M_T: [u64; 3] = |i| m_sq(i)\n"
    )
    source = "import m\nconst T: [u64; 4] = |i| m_sq(i) + 1\nfn f(i: u64) -> u64 {\n    return T[i] + M_T[i]\n}\n"
    program, _ = compile_source(source, base=tmp_path)
    assert {g.name: g.values for g in program.globals} == {"T": (1, 2, 5, 10), "M_T": (0, 1, 4)}


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ("[u8; 20] = |i| i * i", "élément 16 : 256 ne tient pas dans u8"),
        ("[u64; 4] = |i| 10 / i", "division par zéro"),
        ("[u64; 4] = |i| SMALL[i]", "SMALL[2] : hors des 2 éléments"),
        ("[u64; 4] = |i| T[i]", "T n'est ni un tableau local, ni une table const"),
        ("[u64; 4] = |i| plain(i)", "appelle plain, qui n'est pas @comptime"),
        ("[f64; 4] = |i| i", "une table d'entiers"),
        ("[u64; 2000000] = |i| i", "au plus 1048576"),
        ("[u64; M] = |i| i", "M"),
        ("u64 = |i| i", "remplit un tableau"),
    ],
)
def test_refused(table: str, message: str) -> None:
    source = f"const SMALL: [u64; 2] = [1, 2]\nfn plain(x: u64) -> u64 {{\n    return x\n}}\nconst T: {table}\n"
    with pytest.raises(parser.ParseError) as e:
        parser.parse(source)
    assert message in str(e.value)
    assert e.value.line == 5
