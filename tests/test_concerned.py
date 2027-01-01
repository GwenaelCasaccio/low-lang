"""pytest --concerned: the rules of concerned.toml stay complete, and choose what they say."""

from __future__ import annotations

from .concerned import ROOT, SRC, concerned, files_of, rules


def test_every_module_has_a_rule() -> None:
    modules = {str(p.relative_to(ROOT / SRC))[:-3] for p in (ROOT / SRC).rglob("*.py")}
    others = {name for name in rules() if "." in name}  # grammar.lark: a file of the compiler, not a module
    assert modules - set(rules()) == set(), "module sans règle : l'ajouter à tests/concerned.toml"
    assert set(rules()) - modules - others == set(), "règle d'un module qui n'existe plus"
    assert all((ROOT / SRC / name).exists() for name in others), "règle d'un fichier qui n'existe plus"


def test_every_rule_names_tests_that_exist() -> None:
    missing = {(module, p) for module, patterns in rules().items() for p in patterns if not files_of(p)}
    assert not missing
    assert all(rules().values())


def test_a_module_gives_its_tests() -> None:
    choice = concerned([f"{SRC}defer.py"])
    assert choice.whole is None and choice.tests == {"test_defer.py"}


def test_the_grammar_gives_the_tests_of_the_parser() -> None:
    choice = concerned([f"{SRC}grammar.lark"])
    assert choice.whole is None and {"test_parser.py", "test_reprint.py"} <= choice.tests


def test_a_test_gives_itself_and_a_text_nothing() -> None:
    assert concerned(["tests/test_lsd.py", "README.md"]).tests == {"test_lsd.py"}
    assert concerned(["tests/test_removed_long_ago.py"]).tests == set()
    assert concerned(["tests/durations.json"]).tests == {"test_parts.py"}


def test_a_library_gives_the_tests_of_what_imports_it() -> None:
    assert "test_text.py" in concerned([f"{SRC}lib/std/utf8.cl"]).tests
    assert {"test_text.py", "test_string.py"} <= concerned([f"{SRC}lib/std/mem.cl"]).tests


def test_without_a_rule_everything_runs() -> None:
    assert concerned([f"{SRC}brand_new.py"]).whole == f"{SRC}brand_new.py"
    assert concerned(["pyproject.toml"]).whole == "pyproject.toml"
