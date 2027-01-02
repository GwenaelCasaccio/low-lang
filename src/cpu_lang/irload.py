"""The IR text read back (#260): the inverse of irdump, for the Python tools to take the program
from the text a compiler wrote (Python's or the self-hosted one) instead of from parser + sema.

The text starts with `cpu-lang-ir N`, the version of the format: 1 (the code), 2 (the code and
its meta fields, irdump.META_FIELDS, and `applied=`), 3 (and where each function comes from,
irdump.SOURCE_FIELDS), 4 (and what the safety checks admit, irdump.SAFETY_FIELDS), 5 (and the
generators copied in, irdump.REPORT_FIELDS), 6 (and where the allocator put the variables,
irdump.ALLOC_FIELDS), 7 (and `structs=`), 8 (and where the variables are live, for DWARF:
irdump.LIVE_FIELDS) or 9 (and `seconds=`, under --validate); a later version is refused. Then
irdump's lines: `(IrFunction ...)` a function, `(Global ...)` a global, `externs=[...]`,
`applied=[...]`, `seconds=[...]` (the time of each pass of `applied=`, into its Applied.seconds),
`structs=[...]`, `target="..."`. A value is rebuilt from the type of the field it fills (a
`[...]` is a list, a tuple or a dict `[[key value] ...]`, a float is written between quotes, a
bool `1` or `0`), so that `irdump.dump(load(text)) == text` and the fields irdump writes compare
equal. The fields it leaves out (folded, raw, sites, the simulator's snapshot) keep their defaults:
analyses, recomputed by the tools; a function's `target` is the program's, its `globals` those
of the program that live in memory (the float literals included), in their order.
"""

from __future__ import annotations

import dataclasses
import enum
import functools
import os
import types
import typing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cpu_lang import ir, irdump, sizes, syntax
from cpu_lang.irdump import (
    ALLOC_FIELDS,
    FUNCTION_FIELDS,
    LIVE_FIELDS,
    META_FIELDS,
    REPORT_FIELDS,
    SAFETY_FIELDS,
    SOURCE_FIELDS,
    VERSION,
)
from cpu_lang.modules import LIB


class IrFormatError(ValueError):
    """The text is not IR this version reads: line and why."""


@dataclass
class _Obj:
    """`(Class a b name=c)` as read, before the type of the field it fills is known."""

    cls: str
    pos: list[Any]
    named: dict[str, Any]


class _Reader:
    """One line's values: `(`, `)`, `[`, `]`, "text", integers, `nil`, `name=`."""

    def __init__(self, text: str, line: int) -> None:
        self.text = text
        self.k = 0
        self.line = line

    def fail(self, why: str) -> IrFormatError:
        return IrFormatError(f"ligne {self.line}, colonne {self.k + 1} : {why}")

    def skip(self) -> None:
        while self.k < len(self.text) and self.text[self.k] == " ":
            self.k += 1

    def word(self) -> str:
        start = self.k
        while self.k < len(self.text) and (self.text[self.k].isalnum() or self.text[self.k] in "_-."):
            self.k += 1
        if start == self.k:
            raise self.fail(f"valeur attendue, lu {self.text[self.k : self.k + 10]!r}")
        return self.text[start : self.k]

    def string(self) -> str:
        self.k += 1
        out: list[str] = []
        while True:
            if self.k >= len(self.text):
                raise self.fail("texte non terminé")
            c = self.text[self.k]
            self.k += 1
            if c == '"':
                return "".join(out)
            if c == "\\":
                e = self.text[self.k : self.k + 1]
                self.k += 1
                if e not in ('"', "\\", "n"):
                    raise self.fail(f"échappement inconnu \\{e}")
                c = "\n" if e == "n" else e
            out.append(c)

    def unclosed(self, closing: str) -> None:
        if self.k >= len(self.text):
            raise self.fail(f"« {closing} » attendu en fin de ligne")

    def value(self) -> Any:
        self.skip()
        c = self.text[self.k : self.k + 1]
        if c == '"':
            return self.string()
        if c == "[":
            self.k += 1
            items: list[Any] = []
            while True:
                self.skip()
                self.unclosed("]")
                if self.text[self.k : self.k + 1] == "]":
                    self.k += 1
                    return items
                items.append(self.value())
        if c == "(":
            self.k += 1
            obj = _Obj(self.word(), [], {})
            while True:
                self.skip()
                self.unclosed(")")
                if self.text[self.k : self.k + 1] == ")":
                    self.k += 1
                    return obj
                start = self.k
                if self.text[self.k : self.k + 1].isalpha():
                    name = self.word()
                    if self.text[self.k : self.k + 1] == "=":
                        if name in obj.named:
                            raise self.fail(f"{obj.cls} : champ {name} donné deux fois")
                        self.k += 1
                        obj.named[name] = self.value()
                        continue
                    self.k = start
                if obj.named:
                    raise self.fail(f"{obj.cls} : un champ sans nom après un champ nommé")
                obj.pos.append(self.value())
        w = self.word()
        if w == "nil":
            return None
        try:
            return int(w)
        except ValueError:
            raise self.fail(f"valeur inconnue {w!r}") from None

    def whole(self) -> Any:
        v = self.value()
        self.skip()
        if self.k != len(self.text):
            raise self.fail("texte après la valeur")
        return v


def _classes() -> dict[str, type]:
    """The dataclasses an IR value can be: those of ir.py, then those of syntax.py (Global, Expect...)."""
    return {
        name: x
        for mod in (syntax, ir)
        for name, x in vars(mod).items()
        if isinstance(x, type) and dataclasses.is_dataclass(x) and x.__module__ == mod.__name__
    }


CLASSES = _classes()


@functools.cache
def _hints(cls: type) -> dict[str, Any]:
    mod = __import__(cls.__module__, fromlist=["_"])
    return typing.get_type_hints(cls, vars(mod))


def _order(cls: type) -> tuple[str, ...]:
    """The fields in the order irdump writes them."""
    if cls is ir.IrFunction:
        return FUNCTION_FIELDS
    return tuple(f.name for f in dataclasses.fields(cls) if f.init)


def _build(r: _Reader, v: _Obj) -> Any:
    cls = CLASSES.get(v.cls)
    if cls is None:
        raise r.fail(f"classe inconnue {v.cls}")
    order = _order(cls)
    if len(v.pos) > len(order):
        raise r.fail(f"{v.cls} : {len(v.pos)} champs pour {len(order)}")
    hints = _hints(cls)
    given = dict(zip(order, v.pos, strict=False))
    for name, x in v.named.items():
        if name not in order or name in given:
            raise r.fail(f"{v.cls} : champ {name} inconnu ou donné deux fois")
        given[name] = x
    try:
        return cls(**{name: _value(r, x, hints[name]) for name, x in given.items()})
    except TypeError as e:
        raise r.fail(f"{v.cls} : {e}") from None


def _value(r: _Reader, v: Any, tp: Any) -> Any:
    """v as read, as a value of type tp."""
    if isinstance(tp, typing.TypeAliasType):
        tp = tp.__value__
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if origin in (typing.Union, types.UnionType):
        if v is None and type(None) in args:
            return None
        members = [a for a in args if a is not type(None)]
        if len(members) == 1:
            return _value(r, v, members[0])
        return _value(r, v, _member(r, v, members))
    if tp is Any or tp is object:
        if isinstance(v, _Obj):
            return _build(r, v)
        if isinstance(v, list):
            return [_value(r, x, Any) for x in v]
        return v
    if v is None:
        raise r.fail(f"nil pour un {tp}")
    if isinstance(v, _Obj):
        built = _build(r, v)
        if isinstance(tp, type) and not isinstance(built, tp):
            raise r.fail(f"{v.cls} pour un {tp.__name__}")
        return built
    if origin is dict:
        if not isinstance(v, list) or not all(isinstance(p, list) and len(p) == 2 for p in v):
            raise r.fail("un dict s'écrit [[clé valeur] ...]")
        return {_value(r, k, args[0]): _value(r, x, args[1]) for k, x in v}
    if origin in (list, tuple, frozenset):
        if not isinstance(v, list):
            raise r.fail(f"[...] attendu pour un {tp}")
        if origin is tuple and not (len(args) == 2 and args[1] is Ellipsis):
            if len(args) != len(v):
                raise r.fail(f"{len(v)} valeurs pour un {tp}")
            return tuple(_value(r, x, a) for x, a in zip(v, args, strict=True))
        items = [_value(r, x, args[0]) for x in v]
        return origin(items)
    if tp is range:
        if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) for x in v)):
            raise r.fail("un range s'écrit [début fin]")
        return range(v[0], v[1])
    if tp is bool:
        if v not in (0, 1) or isinstance(v, str):
            raise r.fail(f"booléen attendu, lu {v!r}")
        return bool(v)
    if tp is float:
        if isinstance(v, str):
            try:
                return float(v)
            except ValueError:
                raise r.fail(f"flottant attendu, lu {v!r}") from None
        return v  # an integer value written as one: kept, for the text to be the same
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return tp(v)
    if (tp is int and isinstance(v, int)) or (tp is str and isinstance(v, str)):
        return v
    raise r.fail(f"{v!r} pour un {tp}")


def _member(r: _Reader, v: Any, members: list[Any]) -> Any:
    """Which type of a union the value read is: an object its class, a list the container, an
    integer int (bool, float), a text str (float, an enum)."""

    def base(a: Any) -> Any:
        return typing.get_origin(a) or a

    if isinstance(v, _Obj):
        cls = CLASSES.get(v.cls)
        if cls is not None and cls in members:
            return cls
        return next((a for a in members if a in (Any, object)), cls)
    if isinstance(v, list):
        found = [a for a in members if base(a) in (list, tuple, dict, frozenset)]
    elif isinstance(v, str):
        found = [a for a in members if a is str] or [a for a in members if a is float or _is_enum(a)]
    else:
        found = [a for a in members if a is int] or [a for a in members if a in (bool, float)]
    if not found:
        raise r.fail(f"{v!r} pour un {' | '.join(map(str, members))}")
    return found[0]


def _is_enum(a: Any) -> bool:
    return isinstance(a, type) and issubclass(a, enum.Enum)


def load(text: str, base: Path | None = None, lib: Path | None = None) -> ir.Program:
    """The program a text of irdump (or of bootstrap/ir.cl) describes. With `base`, the compiled
    file's folder, each `source` becomes the path of its file again, found as an import is: under
    `base`, else under `lib` (cpu-lang's library by default); without, it stays as written."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines or not lines[0].startswith("cpu-lang-ir "):
        raise IrFormatError("ligne 1 : « cpu-lang-ir N » attendu en tête")
    version = lines[0].removeprefix("cpu-lang-ir ")
    if version not in [str(v) for v in range(1, VERSION + 1)]:
        raise IrFormatError(f"ligne 1 : version {version} inconnue (ce cpu-lang lit de 1 à {VERSION})")
    program = ir.Program([])
    hints = _hints(ir.Program)
    seconds: tuple[float, ...] | None = None
    seconds_line = 0
    for k, line in enumerate(lines[1:], start=2):
        if line.startswith("("):
            r = _Reader(line, k)
            item = _value(r, r.whole(), Any)
            if isinstance(item, ir.IrFunction):
                program.functions.append(item)
            elif isinstance(item, syntax.Global):
                program.globals.append(item)
            else:
                raise r.fail(f"une fonction ou une globale attendue, lu {type(item).__name__}")
            continue
        name, eq, rest = line.partition("=")
        if not eq or name not in ("externs", "applied", "seconds", "structs", "target"):
            raise IrFormatError(f"ligne {k} : ligne inconnue {line[:40]!r}")
        r = _Reader(rest, k)
        if name == "seconds":
            seconds, seconds_line = _value(r, r.whole(), tuple[float, ...]), k
            continue
        setattr(program, name, _value(r, r.whole(), hints[name]))
    if seconds is not None:
        if version in [str(v) for v in range(1, 9)]:
            raise IrFormatError(f"version {version} : une ligne de la version 9 (seconds=)")
        if len(seconds) != len(program.applied):
            said = f"{len(seconds)} durées pour {len(program.applied)} passes"
            raise IrFormatError(f"ligne {seconds_line} : seconds= : {said}")
        timed = zip(program.applied, seconds, strict=True)
        program.applied = tuple(dataclasses.replace(a, seconds=t) for a, t in timed)
    if version == "1" and (program.applied or any(_has(f, META_FIELDS) for f in program.functions)):
        raise IrFormatError("version 1 : des champs de la version 2 (meta, applied=)")
    if version in ("1", "2") and any(_has(f, SOURCE_FIELDS) for f in program.functions):
        raise IrFormatError(f"version {version} : des champs de la version 3 (source, variables, names)")
    if version in ("1", "2", "3") and any(_has(f, SAFETY_FIELDS) for f in program.functions):
        raise IrFormatError(f"version {version} : des champs de la version 4 (unsafe_blocks, unsafe, trusted, borrows)")
    if version in ("1", "2", "3", "4") and any(_has(f, REPORT_FIELDS) for f in program.functions):
        raise IrFormatError(f"version {version} : des champs de la version 5 (fused)")
    if version in ("1", "2", "3", "4", "5", "6", "7") and any(_has(f, LIVE_FIELDS) for f in program.functions):
        raise IrFormatError(f"version {version} : des champs de la version 8 (spans, segments)")
    if version in ("1", "2", "3", "4", "5") and any(_has(f, ALLOC_FIELDS) for f in program.functions):
        raise IrFormatError(f"version {version} : des champs de la version 6 (allocated, frame_arrays)")
    if version in ("1", "2", "3", "4", "5", "6") and program.structs:
        raise IrFormatError(f"version {version} : une ligne de la version 7 (structs=)")
    symbols = [g for g in program.globals if g.symbol]
    layouts = sizes.table(program.structs)
    for f in program.functions:
        f.target = program.target
        f.layouts = layouts  # the structs' sizes (sizes.size), for the interpreter
        f.globals = {g.name: g for g in symbols}  # the program's globals in memory (sema, aarch64.lower)
        if base is not None and f.source is not None:
            inside = os.path.normpath(base / f.source)
            f.source = inside if Path(inside).is_file() else os.path.normpath((lib or LIB).resolve() / f.source)
    return program


# what the compiler found on the way that the IR does not carry (#260): views.fold's folded
# variables, what bounds(check) did with each access, the raw pointer operations. Recomputed from
# the source, as cpu-lang check does.
ANALYSES = ("folded", "sites", "raw")


def through(program: ir.Program, base: Path | None = None) -> ir.Program:
    """`--via ir` (#260): the program the tools work on taken from its IR text: written, then
    read back, so that the code, the allocation, the contracts and the globals are the text's; its
    analyses (ANALYSES) come from `program`, the one compiled from the source, function by function."""
    back = load(irdump.dump(program, base), base)
    for f, g in zip(back.functions, program.functions, strict=True):
        assert f.name == g.name, (f.name, g.name)
        for name in ANALYSES:
            setattr(f, name, getattr(g, name))
    return back


def _has(f: ir.IrFunction, fields: tuple[str, ...]) -> bool:
    defaults = ir.IrFunction(name="", body=[], line=0)
    return any(getattr(f, name) != getattr(defaults, name) for name in fields)
