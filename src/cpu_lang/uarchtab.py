"""The hand-written microarchitecture tables as bootstrap/uarchtab.cl (#947): the Uarch objects of
golden_cove.py, gracemont.py and neoverse_n2.py written as cpu-lang code that fills the structs of
bootstrap/uarch.cl.

    python -m cpu_lang.uarchtab --write     # bootstrap/uarchtab.cl again
    python -m cpu_lang.uarchtab --check     # exit code 1 if it is not up to date

For each dataclass of model.py, a function sets the fields that have a default (`ut_cache_defaults`
...); each core is then written as the fields that differ from these defaults, its costs in a
function of their own, by sorted key. The measured costs (uops.info) are not here: they are read
from the JSON files at startup.

Once the Python compiler is gone (#263), uarchtab.cl becomes the source of truth, edited by hand,
and this generator is removed.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
import types
import typing
from pathlib import Path
from struct import pack, unpack
from typing import Any

from cpu_lang import uarch
from cpu_lang.uarch import model
from cpu_lang.uarchdump import quoted

ROOT = Path(__file__).resolve().parent.parent.parent
OUT = ROOT / "bootstrap" / "uarchtab.cl"

# dataclass -> (cl struct, defaults function, variable name in the functions)
# the function of uarch.cl that adds an element to a Vec of each struct
PUSH = {"UaCache": "ua_cache", "UaEvent": "ua_event", "UaClass": "ua_class"}
STRUCTS: dict[type, tuple[str, str, str]] = {
    model.CacheSpec: ("UaCache", "ut_cache_defaults", "c"),
    model.TlbSpec: ("UaTlb", "ut_tlb_defaults", "t"),
    model.Cost: ("UaCost", "ut_cost_defaults", "k"),
    model.Uarch: ("Uarch", "ut_uarch_defaults", "u"),
}
# the tuples of tuples and the dicts that are not costs: their elements as structs of uarch.cl
EVENT = ("UaEvent", ("name", "config", "ports"))  # pmu_port_events
CLASS = ("UaClass", "name", "units")  # port_classes

HEADER = """\
// bootstrap/uarchtab.cl : les tables manuelles des modèles de microarchitecture (#947).
//
// FICHIER GÉNÉRÉ par `python -m cpu_lang.uarchtab --write` depuis les objets Uarch de
// src/cpu_lang/uarch/golden_cove.py, gracemont.py et neoverse_n2.py : ne pas le modifier à la main
// tant qu'ils existent (tests/test_bootstrap_uarch.py vérifie qu'il est à jour). Après le retrait
// du compilateur Python (#263), ce fichier devient la source de vérité, modifié à la main, et le
// générateur est retiré.
//
// Pour chaque dataclass de model.py, une fonction écrit les champs qui ont une valeur par défaut
// (ut_cache_defaults...) ; chaque cœur écrit ensuite ce qui en diffère, ses coûts dans une
// fonction à part, par clé triée. Les coûts mesurés (uops.info) n'y sont pas : ils sont lus au
// démarrage dans les fichiers JSON. Un ensemble de ports est un masque (port p : bit p).

import std.array
import uarch

"""


def _hints(cls: type) -> dict[str, Any]:
    return typing.get_type_hints(cls)


def _optional(tp: Any) -> Any | None:
    """X for `X | None`, else None."""
    if typing.get_origin(tp) in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        if len(args) == 1 and len(typing.get_args(tp)) == 2:
            return args[0]
    return None


def _mask(ports: frozenset[int]) -> str:
    if any(p < 0 or p > 63 for p in ports):
        raise ValueError(f"port hors d'un masque de 64 bits : {sorted(ports)}")
    return f"{sum(1 << p for p in ports):#x}"


def _comment(tp: Any, v: Any) -> str:
    """A port set's ports, a float's value, at the end of the line that writes its bits."""
    if tp == frozenset[int]:
        return f"  // {{{' '.join(str(p) for p in sorted(v))}}}"
    if tp is float:
        return f"  // {v!r}"
    return ""


def _scalar(tp: Any, v: Any, where: str) -> str:
    """The cl expression of a scalar field's value."""
    if tp is bool:
        if not isinstance(v, bool):
            raise ValueError(f"{where} : {v!r} pour un bool")
        return "1" if v else "0"
    if tp is int:
        if isinstance(v, bool) or not isinstance(v, int) or v < 0 or v >= 1 << 63:
            raise ValueError(f"{where} : {v!r} pour un entier positif")
        return str(v)
    if tp is float:  # the bits of the f64: the bootstrap subset has no floats
        if not isinstance(v, float):
            raise ValueError(f"{where} : {v!r} pour un float (écrire {v}.0)")
        return f"{unpack('<Q', pack('<d', v))[0]:#x}"
    if tp is str:
        return f"ua_text(m, {quoted(v)})"
    if tp == frozenset[int]:
        return _mask(v)
    raise ValueError(f"{where} : type non pris en charge {tp!r}")


class _Fn:
    """The lines of one generated function and the pointer variables it declared."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.declared: set[str] = set()

    def put(self, line: str) -> None:
        self.lines.append(f"    {line}")

    def point(self, var: str, struct: str, expr: str) -> None:
        if var in self.declared:
            self.put(f"{var} = {expr}")
        else:
            self.declared.add(var)
            self.put(f"var {var}: ptr<{struct}> = {expr}")


def _field(fn: _Fn, target: str, name: str, tp: Any, v: Any, *, where: str) -> None:
    """Lines that write v into the field `target.name` (target: `u[0]`, `c[0]`...)."""
    inner = _optional(tp)
    if inner is not None:
        fn.put(f"{target}.has_{name} = {0 if v is None else 1}")
        if v is not None:
            _field(fn, target, name, inner, v, where=where)
        return
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if tp in (bool, int, float, str) or tp == frozenset[int]:
        fn.put(f"{target}.{name} = {_scalar(tp, v, where)}{_comment(tp, v)}")
    elif isinstance(tp, type) and tp in STRUCTS:  # embedded (dtlb, l1i)
        _defaults_call(fn, tp, f"&{target}.{name}")
        _instance(fn, f"{target}.{name}", v, where)
    elif origin is tuple:
        elem = args[0]
        for i, x in enumerate(v):
            w = f"{where}[{i}]"
            if elem in STRUCTS:
                struct, _, var = STRUCTS[elem]
                fn.point(var, struct, f"{PUSH[struct]}(m, &{target}.{name})")
                _defaults_call(fn, elem, var)
                _instance(fn, f"{var}[0]", x, w)
            elif all(a in (int, Ellipsis) for a in args):
                fn.put(f"ua_int(m, &{target}.{name}, {_scalar(int, x, w)})")
            elif elem is str:
                fn.put(f"ua_int(m, &{target}.{name}, {_scalar(str, x, w)})")
            elif elem == frozenset[int]:
                fn.put(f"ua_int(m, &{target}.{name}, {_mask(x)}){_comment(elem, x)}")
            elif typing.get_origin(elem) is tuple and name == "pmu_port_events":
                struct, names = EVENT
                fn.point("e", struct, f"{PUSH[struct]}(m, &{target}.{name})")
                for fname, ftp, fx in zip(names, typing.get_args(elem), x, strict=True):
                    fn.put(f"e[0].{fname} = {_scalar(ftp, fx, w)}{_comment(ftp, fx)}")
            else:
                raise ValueError(f"{where} : tuple non pris en charge {tp!r}")
    elif origin is dict and name == "port_classes":
        struct, key, units = CLASS
        for k in sorted(v):
            fn.point("pc", struct, f"{PUSH[struct]}(m, &{target}.{name})")
            fn.put(f"pc[0].{key} = {_scalar(str, k, where)}")
            fn.put(f"vec_init(u64, &pc[0].{units})")
            for x in v[k]:
                fn.put(f"ua_int(m, &pc[0].{units}, {_scalar(int, x, where)})")
    else:
        raise ValueError(f"{where} : type non pris en charge {tp!r}")


def _defaults_call(fn: _Fn, cls: type, pointer: str) -> None:
    fn.put(f"{STRUCTS[cls][1]}(m, {pointer})")


def _instance(fn: _Fn, target: str, v: Any, where: str, skip: tuple[str, ...] = ()) -> None:
    """The fields of the dataclass v that differ from their defaults (all the fields without one)."""
    hints = _hints(type(v))
    for f in dataclasses.fields(v):
        if f.name in skip:
            continue
        x = getattr(v, f.name)
        if f.default is not dataclasses.MISSING and type(x) is type(f.default) and x == f.default:
            continue
        if f.default_factory is not dataclasses.MISSING and x == f.default_factory():
            continue
        _field(fn, target, f.name, hints[f.name], x, where=f"{where}.{f.name}")


def _zero(tp: Any) -> tuple[str, ...]:
    """What a field without a default starts as, before the instance writes it: 0, or an empty Vec."""
    inner = _optional(tp)
    if inner is not None:
        raise ValueError(f"un champ {tp!r} sans défaut")
    origin = typing.get_origin(tp)
    if origin in (tuple, dict):
        return ()
    return ("0",)


def _vec_type(name: str, tp: Any) -> str:
    inner = _optional(tp)
    tp = inner if inner is not None else tp
    if typing.get_origin(tp) is dict:
        return "UaCost" if name == "costs" else CLASS[0]
    elem = typing.get_args(tp)[0]
    if elem in STRUCTS:
        return STRUCTS[elem][0]
    if typing.get_origin(elem) is tuple:
        return EVENT[0]
    return "u64"


def _defaults(cls: type) -> list[str]:
    """fn ut_X_defaults(m, x): every field at its default (0 or an empty Vec when it has none)."""
    struct, fname, var = STRUCTS[cls]
    fn = _Fn()
    hints = _hints(cls)
    for f in dataclasses.fields(cls):
        tp = hints[f.name]
        inner = _optional(tp)
        container = inner if inner is not None else tp
        if typing.get_origin(container) in (tuple, dict):
            fn.put(f"vec_init({_vec_type(f.name, tp)}, &{var}[0].{f.name})")
        if f.default is not dataclasses.MISSING:
            if inner is not None and f.default is None:
                fn.put(f"{var}[0].has_{f.name} = 0")
                if isinstance(inner, type) and inner in STRUCTS:
                    _defaults_call(fn, inner, f"&{var}[0].{f.name}")
                elif typing.get_origin(inner) is not tuple:
                    fn.put(f"{var}[0].{f.name} = 0")
            else:
                _field(fn, f"{var}[0]", f.name, tp, f.default, where=f"{cls.__name__}.{f.name}")
        elif f.default_factory is not dataclasses.MISSING:
            if f.default_factory() not in ((), {}, frozenset()):
                raise ValueError(f"{cls.__name__}.{f.name} : défaut non vide")
            if tp == frozenset[int]:
                fn.put(f"{var}[0].{f.name} = 0")
        else:
            for z in _zero(tp):
                fn.put(f"{var}[0].{f.name} = {z}")
    return [f"fn {fname}(m: ptr<UaModel>, {var}: ptr<{struct}>) {{", *fn.lines, "}"]


def _uarch(u: model.Uarch) -> list[str]:
    main = _Fn()
    main.declared.add("u")
    main.put("var u: ptr<Uarch> = ua_new(m)")
    _defaults_call(main, model.Uarch, "u")
    _instance(main, "u[0]", u, u.key, skip=("costs",))
    main.put(f"ut_{u.key}_costs(m, u)")
    costs = _Fn()
    for key in sorted(u.costs):
        costs.point("k", "UaCost", f"ua_cost(m, u, {quoted(key)})")
        _defaults_call(costs, model.Cost, "k")
        _instance(costs, "k[0]", u.costs[key], f"{u.key}.costs[{key!r}]")
    return [
        f"// {u.name} : {u.description}",
        f"fn ut_{u.key}(m: ptr<UaModel>) {{",
        *main.lines,
        "}",
        "",
        f"fn ut_{u.key}_costs(m: ptr<UaModel>, u: ptr<Uarch>) {{",
        *costs.lines,
        "}",
    ]


def table() -> str:
    """The text of bootstrap/uarchtab.cl."""
    out = [HEADER.rstrip("\n"), ""]
    for cls in STRUCTS:
        out += _defaults(cls)
        out.append("")
    for u in uarch.UARCHS.values():
        if not u.key.isidentifier():
            raise ValueError(f"clé de cœur {u.key!r} : pas un identifiant")
        out += _uarch(u)
        out.append("")
    out += [
        "// Les cœurs dans l'ordre d'UARCHS, le cœur par défaut, celui de chaque cible (DEFAULTS)",
        "fn uarch_tables(m: ptr<UaModel>) {",
        *(f"    ut_{k}(m)" for k in uarch.UARCHS),
        f"    m[0].default_key = ua_text(m, {quoted(uarch.DEFAULT)})",
        *(f"    ua_pair(m, {quoted(k)}, {quoted(uarch.DEFAULTS[k])})" for k in sorted(uarch.DEFAULTS)),
        "}",
    ]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.uarchtab", description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="réécrit bootstrap/uarchtab.cl")
    mode.add_argument("--check", action="store_true", help="code 1 s'il n'est pas à jour")
    a = ap.parse_args(argv)
    text = table()
    if a.write:
        OUT.write_text(text)
        return 0
    if not OUT.is_file() or OUT.read_text() != text:
        print(f"{OUT.relative_to(ROOT)} n'est pas à jour : python -m cpu_lang.uarchtab --write", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
