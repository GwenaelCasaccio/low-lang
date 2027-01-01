"""elfas, the assembler written in cpu-lang (bootstrap/elfas.cl, #257), assembles what cpu-lang
builds: `cpu-lang build`, `test`, `profile` (harness.link) and the code size of @opt. Only the system
linker (ld, or cc for the libc) is still used.

elfas is built once by the Python compiler and kept in the cache: $CPU_LANG_CACHE, else
$XDG_CACHE_HOME/cpu-lang, else ~/.cache/cpu-lang, under a name that holds the hash of its sources
(bootstrap/elf.cl, bootstrap/elfas.cl and the std modules they import) and the machine it runs on.
The compiler is not in the hash: test_bootstrap_elf and the fixpoint rebuild elfas with the
compiler of the commit. $CPU_LANG_ELFAS names a binary already built (the CI's). Building elfas is
the one time `as` assembles: with CPU_LANG_AS=gas (set for that build only), `as` does what elfas
would."""

from __future__ import annotations

import fcntl
import hashlib
import os
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from cpu_lang.target import AARCH64, X86_64, Target

ROOT = Path(__file__).resolve().parent.parent.parent
BOOTSTRAP = ROOT / "bootstrap"
STD = Path(__file__).resolve().parent / "lib"
GAS = "CPU_LANG_AS"  # = gas : `as` assembles (the build of elfas itself)


class ElfasError(Exception):
    pass


def cache_dir() -> Path:
    if (d := os.environ.get("CPU_LANG_CACHE")) is not None:
        return Path(d)
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "cpu-lang"


def host() -> Target:
    """The target of this machine, the one elfas runs on."""
    return AARCH64 if platform.machine().lower() in {"aarch64", "arm64"} else X86_64


def sources() -> list[Path]:
    """elfas.cl, elf.cl and the std modules they reach through their imports."""
    return reached(BOOTSTRAP / "elfas.cl")


def reached(start: Path) -> list[Path]:
    """start and the modules it reaches through its imports (bootstrap/ first, then the std)."""
    seen: list[Path] = []
    todo = [start]
    while todo:
        path = todo.pop()
        if path in seen:
            continue
        seen.append(path)
        for name in re.findall(r"^import\s+([\w.]+)", path.read_text(), re.M):
            local = path.parent / Path(*name.split(".")).with_suffix(".cl")
            todo.append(local if local.is_file() else STD / Path(*name.split(".")).with_suffix(".cl"))
    return sorted(seen)


def key() -> str:
    h = hashlib.sha256()
    for path in sources():
        h.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + path.read_bytes())
    return h.hexdigest()[:16]


def _cached() -> Path:
    return cache_dir() / f"elfas-{host().name}-{key()}"


def ready() -> bool:
    """elfas is there: given, or in the cache (else `as` builds it)."""
    return os.environ.get("CPU_LANG_ELFAS") is not None or _cached().is_file()


def binary() -> Path:
    """elfas for this machine, built if the cache does not hold it (under a lock: the workers of
    pytest -n build it once)."""
    if (given := os.environ.get("CPU_LANG_ELFAS")) is not None:
        return Path(given)
    exe = _cached()
    folder = exe.parent
    folder.mkdir(parents=True, exist_ok=True)
    if exe.is_file():
        return exe
    with (folder / "elfas.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not exe.is_file():
            _build(exe)
    return exe


def _build(exe: Path, target: Target | None = None) -> None:
    """elfas for target (this machine's by default), into exe."""
    with tempfile.TemporaryDirectory(dir=exe.parent) as work:
        made = Path(work) / "elfas"
        cli = "from cpu_lang.cli import app; app()"
        cmd = [sys.executable, "-c", cli, "build", str(BOOTSTRAP / "elfas.cl"), "-o", str(made)]
        cmd += ["--target", (target or host()).name, "--no-debug"]
        done = subprocess.run(cmd, capture_output=True, text=True, check=False, env={**os.environ, GAS: "gas"})
        if done.returncode != 0 or not made.is_file():
            raise ElfasError(f"elfas ne se bâtit pas :\n{done.stdout}{done.stderr}")
        made.replace(exe)


def assemble(target: Target, source: Path, obj: Path, *, keep_labels: bool = False) -> subprocess.CompletedProcess[str]:
    """source (assembly text of `target`) into the object obj; -L: the .L labels stay in its symbols."""
    labels = ["-L"] if keep_labels else []
    if os.environ.get(GAS) == "gas":
        cmd = [*target.assemble, *labels, "-o", str(obj), str(source)]
    else:
        cmd = [str(binary()), str(source), "-o", str(obj), "--target", target.name, *labels]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def main(argv: list[str]) -> int:
    """python -m cpu_lang.elfas key | build TARGET OUT : the cache key; elfas for TARGET (the CI
    builds both, x86_64 and aarch64, once per key)."""
    if argv == ["key"]:
        print(key())
        return 0
    if len(argv) == 3 and argv[0] == "build" and argv[1] in {"x86_64", "aarch64"}:
        out = Path(argv[2]).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        _build(out, X86_64 if argv[1] == "x86_64" else AARCH64)
        return 0
    print("python -m cpu_lang.elfas key | build x86_64|aarch64 FICHIER", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
