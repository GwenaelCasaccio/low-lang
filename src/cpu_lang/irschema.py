"""The classes of the IR as bootstrap/irschema.cl (#947): what bootstrap/irload.cl reads the text
with, generated from the dataclasses of ir.py and syntax.py (those irload.CLASSES holds).

    python -m cpu_lang.irschema --write     # bootstrap/irschema.cl again
    python -m cpu_lang.irschema --check     # exit code 1 if it is not up to date

Each class is written as calls, its fields in the order irdump writes them: `xs_field(n, name,
type, default)`, the type spelled as in Python (`str | nil`, `tuple[int, ...]`, a class or an alias
by its name), the default as irdump writes that value (`nil`, `0`, `"x86_64"`, `[]`, `(Imm 1)`), ""
when the field has none. IrFunction also says from which field on they are all named
(`xs_named`) and the version of the format each group of fields came with (`xs_version`). For the
messages of irload.IrFormatError, `xs_module` gives the module of the classes and enums that follow
(Python spells a class `cpu_lang.ir.Frame`), and `xs_required` the fields without a default in the
order of the class's `__init__` when it is not the order irdump writes them in. Before
the calls, the rank of each class and of each of its fields as constants (`XO_IrInstr`,
`XO_IrInstr_pos`): what ir.cl builds its IR in the arena with.

Once the Python compiler is gone (#263), ir.py goes with it: irschema.cl becomes the source of truth,
edited by hand, and this generator is removed.
"""

from __future__ import annotations

import argparse
import dataclasses
import enum
import sys
import types
import typing
from pathlib import Path
from typing import Any

from cpu_lang import ir, irdump, irload

ROOT = Path(__file__).resolve().parent.parent.parent
OUT = ROOT / "bootstrap" / "irschema.cl"

# the version of the format each group of IrFunction's fields came with (irdump's docstring)
_VERSIONS = (
    (irdump.META_FIELDS, 2),
    (irdump.SOURCE_FIELDS, 3),
    (irdump.SAFETY_FIELDS, 4),
    (irdump.REPORT_FIELDS, 5),
    (tuple(f for f in irdump.ALLOC_FIELDS if f not in irdump.LIVE_FIELDS), 6),
    (irdump.LIVE_FIELDS, 8),
)

HEADER = """\
// bootstrap/irschema.cl : les classes de l'IR, ce que irload.cl lit le texte avec (#947).
//
// FICHIER GÉNÉRÉ par `python -m cpu_lang.irschema --write` depuis les dataclasses de
// src/cpu_lang/ir.py et syntax.py : ne pas le modifier à la main tant qu'elles existent
// (tests/test_irschema.py vérifie qu'il est à jour). Après le retrait du compilateur Python (#263),
// ir.py disparaît : ce fichier devient alors la source de vérité, modifié à la main, et le
// générateur est retiré.
//
// Chaque classe : ses champs dans l'ordre où irdump les écrit, xs_field(n, nom, type, défaut). Le
// type s'écrit comme en Python (`str | nil`, `tuple[int, ...]`, une classe ou un alias par son
// nom), le défaut comme irdump écrit cette valeur (`nil`, `0`, `"x86_64"`, `[]`, `(Imm 1)`), ""
// quand le champ n'en a pas. IrFunction dit en plus à partir de quel champ tous sont nommés
// (xs_named) et la version du format qui a apporté chaque groupe de champs (xs_version). Pour les
// messages d'irload.IrFormatError : xs_module donne le module des classes et des enums qui suivent,
// xs_required les champs sans défaut dans l'ordre du __init__ de la classe, quand ce n'est pas
// celui d'irdump.

import irarena

"""


def _name(tp: Any, aliases: dict[str, str], enums: dict[str, tuple[str, str]]) -> str:
    """tp as the schema writes it; the aliases and the enums met are added to `aliases`, `enums`."""
    if isinstance(tp, typing.TypeAliasType):
        if tp.__name__ not in aliases:
            aliases[tp.__name__] = ""  # being written: a recursive alias refers to itself
            aliases[tp.__name__] = _name(tp.__value__, aliases, enums)
        return tp.__name__
    if tp is type(None):
        return "nil"
    if tp is Any or tp is object:
        return "any"
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if origin in (typing.Union, types.UnionType):
        return " | ".join(_name(a, aliases, enums) for a in args)
    if origin is tuple and len(args) == 2 and args[1] is Ellipsis:
        return f"tuple[{_name(args[0], aliases, enums)}, ...]"
    if origin in (list, tuple, dict, frozenset):
        return f"{origin.__name__}[{', '.join(_name(a, aliases, enums) for a in args)}]"
    if tp in (int, bool, float, str, range):
        return str(tp.__name__)
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        if tp.__name__ not in enums:
            enums[tp.__name__] = (tp.__module__, irdump.node([m.value for m in tp]))
        return tp.__name__
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        if irload.CLASSES.get(tp.__name__) is not tp:
            raise ValueError(f"{tp.__name__} : pas dans irload.CLASSES")
        return tp.__name__
    raise ValueError(f"type non pris en charge par le schéma : {tp!r}")


def _required(cls: type) -> list[str]:
    """The fields without a default, in the order of the class's __init__ (its TypeError names them so)."""
    return [
        f.name
        for f in dataclasses.fields(cls)
        if f.init and f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING
    ]


def _default(f: dataclasses.Field[Any]) -> str:
    if f.default is not dataclasses.MISSING:
        return irdump.node(f.default)
    if f.default_factory is not dataclasses.MISSING:
        return irdump.node(f.default_factory())
    return ""


def _quoted(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def schema() -> str:
    """The text of bootstrap/irschema.cl."""
    aliases: dict[str, str] = {}
    enums: dict[str, tuple[str, str]] = {}
    body: list[str] = []
    ranks: list[str] = []
    module = ""
    for rank, (cname, cls) in enumerate(irload.CLASSES.items()):
        ranks.append(f"const XO_{cname} = {rank}")
        hints = irload._hints(cls)
        fields = {f.name: f for f in dataclasses.fields(cls)}
        if cls.__module__ != module:
            module = cls.__module__
            body.append(f"    xs_module(n, {_quoted(module)})")
        body.append(f"    xs_class(n, {_quoted(cname)})")
        required = _required(cls)
        if required != [name for name in irload._order(cls) if name in required]:
            body.append(f"    xs_required(n, {_quoted(' '.join(required))})")
        version = 1
        for k, name in enumerate(irload._order(cls)):
            ranks.append(f"const XO_{cname}_{name} = {k}")
            if cls is ir.IrFunction:
                if name == irdump.META_FIELDS[0]:
                    body.append("    xs_named(n)")
                v = next((v for group, v in _VERSIONS if name in group), 1)
                if v != version:
                    body.append(f"    xs_version(n, {v})")
                    version = v
            tp = _quoted(_name(hints[name], aliases, enums))
            body.append(f"    xs_field(n, {_quoted(name)}, {tp}, {_quoted(_default(fields[name]))})")
    head = [
        line
        for n, (mod, v) in enums.items()
        for line in (f"    xs_module(n, {_quoted(mod)})", f"    xs_enum(n, {_quoted(n)}, {_quoted(v)})")
    ]
    head += [f"    xs_alias(n, {_quoted(n)}, {_quoted(v)})" for n, v in aliases.items()]
    lines = [
        HEADER.rstrip("\n"),
        "",
        "// le rang de chaque classe (XO_Classe) et de chacun de ses champs (XO_Classe_champ) : ce que",
        "// ir.cl construit dans l'arène avec (xb_obj, xb_put)",
        *ranks,
        "",
        "// les enums (leurs valeurs), les alias de types (IrNode, Expr...), puis chaque classe de irload.CLASSES",
        "fn irschema(n: ptr<IrNodes>) {",
        *head,
        *body,
        "}",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.irschema", description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="réécrit bootstrap/irschema.cl")
    mode.add_argument("--check", action="store_true", help="code 1 s'il n'est pas à jour")
    a = ap.parse_args(argv)
    text = schema()
    if a.write:
        OUT.write_text(text)
        return 0
    if not OUT.is_file() or OUT.read_text() != text:
        print(f"{OUT.relative_to(ROOT)} n'est pas à jour : python -m cpu_lang.irschema --write", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
