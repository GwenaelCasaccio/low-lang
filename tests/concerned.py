"""Which test files a change concerns, from the rules of concerned.toml (`pytest --concerned`)."""

from __future__ import annotations

import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).parent.parent
SRC = "src/cpu_lang/"
DATA = {"uarch/data/": ("uops_info", "costs", "ports_measured", "gracemont*"), "lib/std/ref/": ("against*",)}
EVERYTHING = {"pyproject.toml", "uv.lock", "mise.toml", "tests/conftest.py"}  # what every test stands on


@dataclass
class Choice:
    tests: set[str] = field(default_factory=set)  # file names, test_opt.py
    whole: str | None = None  # why every test is needed: a file without a rule


def rules() -> dict[str, list[str]]:
    """Module -> patterns of test names, the lists (@socle) replaced by what they hold."""
    raw = tomllib.loads((ROOT / "tests/concerned.toml").read_text())
    return {
        module: [p for name in names for p in (raw["listes"][name[1:]] if name.startswith("@") else [name])]
        for module, names in raw["modules"].items()
    }


def files_of(pattern: str) -> set[str]:
    return {p.name for p in (ROOT / "tests").glob(f"test_{pattern}.py")}


def _imports(path: Path) -> set[str]:
    """The files a .cl imports: `import std.mem` is mem."""
    return {m.split(".")[-1] for m in re.findall(r"^import +([\w.]+)", path.read_text(), re.MULTILINE)}


def program_tests(name: str) -> set[str]:
    """The tests that name a program (`sort`: std.sort, sort.cl, "sort"), or one that imports it."""
    programs: dict[str, set[str]] = {}
    for directory in (f"{SRC}lib", "examples", "bench"):
        for p in (ROOT / directory).rglob("*.cl"):
            programs.setdefault(p.stem, set()).update(_imports(p))  # std/sort.cl and bench/sort.cl: one name
    reached = {name}
    while more := {p for p, used in programs.items() if used & reached} - reached:
        reached |= more
    words = "|".join(map(re.escape, sorted(reached)))
    named = re.compile(rf"""\bstd\.({words})\b|\b({words})\.cl\b|["']({words})["']""")
    return {p.name for p in (ROOT / "tests").glob("test_*.py") if named.search(p.read_text())}


def concerned(changed: list[str]) -> Choice:
    """The tests of these files (paths from the root of the repository)."""
    known, choice = rules(), Choice()
    for path in changed:
        p = PurePosixPath(path)
        inside = path.removeprefix(SRC)
        patterns: list[str] | tuple[str, ...] = next((t for d, t in DATA.items() if inside.startswith(d)), ())
        if p.parent.name == "tests" and p.name.startswith("test_"):
            if (ROOT / path).exists():  # not a file removed
                choice.tests.add(p.name)
        elif path in {"tests/concerned.py", "tests/concerned.toml"}:
            choice.tests.add("test_concerned.py")
        elif path in {"tests/durations.json", "tests/durations.py"}:  # the weights of --part
            choice.tests.add("test_parts.py")
        elif path in EVERYTHING:
            choice.whole = path
        elif p.suffix in {".cl", ".profile"}:  # json.profile: the weights of std.json (pgo.py)
            choice.tests |= program_tests(p.stem)
            if p.parent.name == "bootstrap":  # the self-hosted parser reads every bootstrap/*.cl
                choice.tests.add("test_bootstrap_parse.py")
        elif path.startswith(SRC) and p.suffix == ".py":
            if inside.removesuffix(".py") not in known:
                choice.whole = path
            patterns = known.get(inside.removesuffix(".py"), [])
        elif path.startswith(SRC) and inside in known:  # another file of the compiler: grammar.lark
            patterns = known[inside]
        elif path.startswith(SRC) and not patterns:
            choice.whole = path
        for pattern in patterns:
            choice.tests |= files_of(pattern)
    return choice


def changed_files(base: str) -> list[str]:
    """What differs from where the branch left `base`, uncommitted and new files included."""

    def git(*args: str) -> list[str]:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
        return done.stdout.splitlines()

    (start,) = git("merge-base", base, "HEAD")
    return sorted({*git("diff", "--name-only", "--no-renames", start), *git("ls-files", "-o", "--exclude-standard")})
