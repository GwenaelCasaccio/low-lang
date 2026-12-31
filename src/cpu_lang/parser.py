"""Source text -> syntax tree."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from lark import Lark, Token, Transformer, v_args
from lark.exceptions import UnexpectedInput, VisitError
from lark.tree import Meta

from cpu_lang import guards, races, scopes, sharing, variants
from cpu_lang import syntax as s
from cpu_lang.ir import MEMORY_METRICS, Diagnostic

REDUCTIONS = ("sum", "max", "min", "count")
# On an iterator only (iterators.py): the first element that matches, whether one does / all do,
# and a fold in the strict order of the elements.
SEARCHES = ("find", "any", "all")
ITERATOR_ONLY = (*SEARCHES, "fold", "compact")
CONVERSIONS = frozenset({"u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64", "bool", "f32", "f64"})
# one argument, fixed instructions (exprs.py); sqrt ... trunc: #631
BUILTINS = ("hsum", "hmax", "hmin", "splat", "popcount", "mask", "bitcast", *sorted(s.FLOAT_UNARY))


@dataclass(frozen=True)
class _DataAttr:
    items: tuple[tuple[str, int | s.Distribution], ...]


@dataclass(frozen=True)
class _BoundsAttr:
    mode: str


@dataclass(frozen=True)
class _OverflowAttr:
    mode: str


@dataclass(frozen=True)
class _Budget:
    limits: tuple[s.Limit, ...]
    line: int


@dataclass(frozen=True)
class _OptAttr:
    passes: tuple[s.OptPass, ...]


@dataclass(frozen=True)
class _ColdAttr:
    pass


@dataclass(frozen=True)
class _HotAttr:
    names: tuple[str, ...]


OVERFLOW_MODES = ("check", "wrap")


def _refinement(what: str, pred: Any, meta: Meta) -> list[s.Cond]:
    """{ a < b && c <= d }: its comparisons (refine.py), refused when it is anything else."""
    from cpu_lang import refine  # noqa: PLC0415

    conds = refine.conjuncts(pred)
    if conds is None or any(c.signed or c.op == "!=" for c in conds):
        msg = f"{what} {{ {pred} }} : des comparaisons < <= > >= == jointes par &&"
        raise ParseError(msg, meta.line, meta.column)
    return conds


@dataclass(frozen=True)
class _RetType:
    kind: str
    where: tuple[s.Cond, ...] = ()  # -> r: { r < a.len } (refine.py)
    name: str | None = None  # r


@dataclass(frozen=True)
class _ComptimeAttr:
    pass


@dataclass(frozen=True)
class _InlineAttr:
    pass


class _EntryAttr:
    pass


class _UnsafeAttr:
    pass


@dataclass(frozen=True)
class _TrustedAttr:
    reason: str


@dataclass(frozen=True)
class _Safety:
    line: int


@dataclass(frozen=True)
class _AlignAttr:
    align: int


@dataclass(frozen=True)
class _SameAttr:
    name: str


@dataclass(frozen=True)
class _VariantFor:
    names: tuple[str, ...]


@dataclass(frozen=True)
class _Extern:
    function: s.Function


class _Variadic:
    pass


@dataclass(frozen=True)
class _LockOrder:
    """`lock_order m < n[0]`: the locks, in the order they are taken (guards.py, #88)."""

    chain: tuple[str, ...]
    line: int


@dataclass(frozen=True)
class _Import:
    name: str
    line: int
    alias: str | None = None


class ParseError(Exception):
    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(f"{line}:{column}: {message}")
        self.message = message
        self.line = line
        self.column = column


@cache
def _parser() -> Lark:
    grammar = files("cpu_lang").joinpath("grammar.lark").read_text()
    return Lark(grammar, parser="lalr", propagate_positions=True, maybe_placeholders=True)


_REFINED_SLICE = re.compile(r"slice<(.+), (\w+)>")  # a: slice<f32, n>, a parameter (refine.py)
FRAME_BYTES = "frame_bytes"  # @expect(frame_bytes <= 64) before an async fn: the size of its frame (asyncs.py)
VS_C = "vs_c"  # @expect(vs_c <= 1.05) before fn: the call against its C reference (bench --against)
BRANCH_METRICS = ("mispredict_rate", "true_rate")  # @branch(mispredict_rate <= 0.02): per execution


@cache
def _overflow_mode(token: Token, meta: Meta) -> str:
    if str(token) not in OVERFLOW_MODES:
        raise ParseError(f"overflow({token}) : check ou wrap", meta.line, meta.column)
    return str(token)


ITERATORS = ("zip", "zip_shortest", "enumerate", "rev")
# Iterators with no loop form: an error that says why, and what to write instead.
REFUSED = {
    "collect": "rangerait les éléments dans une tranche à allouer : pas d'allocation cachée, écris dans &o",
    "sort": "n'est pas un parcours (plusieurs passes, des échanges) : appelle une fonction de tri",
    "flat_map": "donnerait un nombre d'éléments inconnu par tour : écris deux boucles",
    "map": "s'écrit dans le corps : sum(x in a) f(x), for (&o, x) in zip(c, a) { o = ... }",
    "filter": "s'écrit après l'itérateur : sum(x in a if x > 0) x",
    "chunks": "s'écrit avec sa taille : chunks<8>(a), des f32x8",
}


@dataclasses.dataclass(frozen=True)
class _Filter:
    when: s.BinOp


def _bounds_mode(token: Token, meta: Meta) -> str:
    if str(token) not in ("check", "off"):
        raise ParseError(f"bounds({token}) : check (chaque a[i] comparé à a.len) ou off", meta.line, meta.column)
    return str(token)


def reserved_words() -> frozenset[str]:
    """The keywords of the grammar ("var", "return"...). A size of a memory access (word...) is a
    keyword only before `ptr` or `[` (#722): a name elsewhere."""
    import re  # noqa: PLC0415

    grammar = files("cpu_lang").joinpath("grammar.lark").read_text()
    code = "\n".join(line.split("//", 1)[0] for line in grammar.splitlines())
    return frozenset(re.findall(r'"([a-z_]+)"', code))


CHAR_ESCAPES = {"n": 10, "r": 13, "t": 9, "0": 0, "\\": 92, "'": 39, '"': 34}


def _int(tok: Token) -> int:
    text = str(tok)
    if text.startswith("'"):  # 'a' -> 97, '\n' -> 10, '\x1b' -> 27
        body = text[1:-1]
        if body.startswith("\\x"):
            return int(body[2:], 16)
        return CHAR_ESCAPES[body[1]] if body.startswith("\\") else ord(body)
    return int(text, 0)


ENUM_BASES = ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64")


class _ConstName(str):
    """`const OPS: [u8; 3] = [Op.Push, Op.Add, 0]`: a name among the values, resolved at the end of the file."""

    __slots__ = ()


class _ConstExpr:
    """`const W: [u64; 2] = [Op.Add | 1 << 8, N * 4]`: an expression among the values, folded at the
    end of the file, once the constants it names are known."""

    __slots__ = ("expr",)

    def __init__(self, expr: s.Expr) -> None:
        self.expr = expr

    def __str__(self) -> str:
        return str(self.expr)


class _ConstFill:
    """`const T: [u32; 256] = |i| crc(i)`: the values, computed with the other consts (evaluate.fill)."""

    __slots__ = ("body", "index", "line")

    def __init__(self, index: str, body: s.Expr, line: int) -> None:
        self.index, self.body, self.line = index, body, line

    def __str__(self) -> str:
        return f"|{self.index}| {self.body}"


def _filled(g: s.Global, f: _ConstFill, known: dict[str, int]) -> s.Global:
    from cpu_lang import comptime, evaluate  # noqa: PLC0415

    count = g.count if g.size is None else comptime.size_text(g.size, known, g.line)
    assert count is not None
    values = evaluate.fill(g.name, g.kind, count, f.index, f.body, f.line)
    return dataclasses.replace(g, values=values, count=count)


def _fold(e: _ConstExpr, known: dict[str, int]) -> int | None:
    """Its value, or None while a name in it is not known yet."""
    from cpu_lang import comptime  # noqa: PLC0415

    try:
        if _calls(e.expr):  # a @comptime function, size_of
            return comptime.constant(e.expr, known, 0)
        out = comptime._expr(e.expr, known, 0)
    except comptime.ComptimeError:
        return None
    return out.value if isinstance(out, s.Imm) else None


ENTRY_PARAMS = (("argc", "u64"), ("argv", "ptr<ptr<u8>>"), ("envp", "ptr<ptr<u8>>"))


def _scaled(items: Any, line: int) -> tuple[str, tuple[int, ...]] | None:
    """@data(t = scaling(1, 2, 4, 8)) (#203): the parameter that sets the number of threads."""
    named = [(k, v) for k, v in items if isinstance(v, s.Distribution) and v.kind == "scaling"]
    if not named:
        return None
    name, dist = named[0]
    values = tuple(int(v) for v in dist.args if isinstance(v, (int, float)))
    if len(named) > 1 or not values or values[0] != 1 or list(values) != sorted(set(values)):
        raise ParseError(f"@data({name} = scaling(...)) : des nombres de threads croissants, à partir de 1", line, 1)
    return name, values


def _check_entry(name: str, params: list[s.Param], ret: object, body: tuple[s.Stmt, ...], line: int) -> None:
    """@entry: what the kernel leaves on the stack (argc, then argv, then envp), nothing to return to."""
    want = ENTRY_PARAMS[: len(params)]
    if len(params) > len(ENTRY_PARAMS) or [p.kind for p in params] != [k for _, k in want] or ret is not None:
        shown = ", ".join(f"{n}: {k}" for n, k in ENTRY_PARAMS)
        raise ParseError(f"@entry fn {name} : ({shown}) ou leurs premiers, sans résultat : ce que le noyau "
                         "laisse sur la pile", line, 1)  # fmt: skip
    if (st := _first_return(body)) is not None:
        raise ParseError(f"@entry fn {name} : return n'a nulle part où revenir ; termine par un appel "
                         "système exit (syscall(60, code) sur x86-64, syscall(93, code) sur aarch64)",
                         st.line, 1)  # fmt: skip


def _first_return(node: object) -> s.Return | None:
    if isinstance(node, s.Return):
        return node
    if isinstance(node, (tuple, list)):
        return next((r for x in node if (r := _first_return(x)) is not None), None)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return next((r for f in dataclasses.fields(node) if (r := _first_return(getattr(node, f.name)))), None)
    return None


def _balanced(kind: str, meta: Meta) -> None:
    """ptr<ptr<u8>>: as many `>` as `ptr<` (one token, the regex cannot count them)."""
    if kind.count("<") != kind.replace("->", "").count(">"):  # fn(u64) -> bool: not a closing one
        raise ParseError(f"'{kind}' : autant de '>' que de 'ptr<'", meta.line, meta.column)


def _resolve_label_tables(f: s.Function) -> s.Function:
    """`labels H = [a, b]` then `goto (op) H`: the list written once, the declaration removed."""
    from cpu_lang.comptime import map_nodes  # noqa: PLC0415  (comptime imports this module)

    tables: dict[str, tuple[str, ...]] = {}
    defaults: dict[str, str | None] = {}
    stack: list[object] = [f.body]
    while stack:
        node = stack.pop()
        if isinstance(node, s.LabelTable):
            if node.name in tables:
                raise ParseError(f"labels {node.name} : déjà déclaré dans {f.name}", node.line, 1)
            tables[node.name] = node.labels
            defaults[node.name] = node.default
        if isinstance(node, (tuple, list)):
            stack.extend(node)
        elif dataclasses.is_dataclass(node) and not isinstance(node, type):
            stack.extend(getattr(node, fl.name) for fl in dataclasses.fields(node))

    masks: dict[str, list[int | None]] = {}  # the masked values of the gotos on each table
    for n in _all_nodes(f.body):
        if isinstance(n, s.Goto) and n.table is not None:
            masks.setdefault(n.table, []).append(s.masked_entries(n.value))

    def resolve(g: s.Goto) -> s.Goto:
        if g.table is None:
            return g
        if g.table not in tables:
            raise ParseError(f"goto ({g.value}) {g.table} : pas de `labels {g.table} = [...]` dans {f.name}", g.line, 1)
        labels, default = tables[g.table], defaults[g.table]
        if default is None:
            return dataclasses.replace(g, labels=labels, table=None)
        # one table for every goto on H: as many entries as the widest masked value, d after the labels
        size = max([len(labels), *(n for n in masks.get(g.table, ()) if n is not None)])
        padded = labels + (default,) * (size - len(labels))
        return dataclasses.replace(g, labels=padded, table=None, base=g.table, default=default)

    def declare(t: s.LabelTable) -> s.VarDecl:
        """`labels H = [...] else d`: H, a variable, the table's address (lea / adrp + add, once)."""
        return s.VarDecl(t.name, "u64", t.line, init=s.AddrOf(s.table_symbol(f.name, t.name)))

    def drop(node: Any) -> Any:
        """node without its `labels` declarations, at any depth (H's declaration in place of one
        with `else`)."""
        if isinstance(node, tuple):
            return tuple(
                declare(x) if isinstance(x, s.LabelTable) else drop(x)
                for x in node
                if not isinstance(x, s.LabelTable) or x.default is not None
            )
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            changed = {fl.name: drop(getattr(node, fl.name)) for fl in dataclasses.fields(node)}
            return dataclasses.replace(node, **changed)
        return node

    if not tables:
        return f if not any(isinstance(n, s.Goto) and n.table for n in _all_nodes(f.body)) else _fail_tables(f)
    return dataclasses.replace(f, body=drop(map_nodes(f.body, s.Goto, resolve)))


def _all_nodes(node: object) -> list[object]:
    out: list[object] = []
    stack = [node]
    while stack:
        n = stack.pop()
        out.append(n)
        if isinstance(n, (tuple, list)):
            stack.extend(n)
        elif dataclasses.is_dataclass(n) and not isinstance(n, type):
            stack.extend(getattr(n, fl.name) for fl in dataclasses.fields(n))
    return out


def _fail_tables(f: s.Function) -> s.Function:
    g = next(n for n in _all_nodes(f.body) if isinstance(n, s.Goto) and n.table)
    assert isinstance(g, s.Goto)
    raise ParseError(f"goto ({g.value}) {g.table} : pas de `labels {g.table} = [...]` dans {f.name}", g.line, 1)


def _real(e: s.Expr) -> bool:
    return isinstance(e, s.FloatLit) or (isinstance(e, s.BinOp) and (_real(e.lhs) or _real(e.rhs)))


def _calls(e: s.Expr) -> bool:
    return isinstance(e, s.FnCall) or (isinstance(e, s.BinOp) and (_calls(e.lhs) or _calls(e.rhs)))


def _integers(module: s.Module) -> dict[str, int]:
    from cpu_lang import comptime  # noqa: PLC0415

    return {n: v for n, v in comptime.constants(module).items() if isinstance(v, int)}


def _size_fields(module: s.Module, known: dict[str, int], *, strict: bool = False) -> None:
    """`struct R { data: [u64; N * 2] }`: its count, as soon as N is known. In a generic struct, the
    names that are not its parameters. `strict`: an error, rather than waiting for the imports."""
    from cpu_lang import comptime  # noqa: PLC0415

    def sized(st: s.Struct, name: str, kind: str) -> str:
        if not kind.startswith("["):
            return kind
        elem, _, count = kind[1:-1].rpartition("; ")
        if count.isdigit():
            return kind
        if any(re.search(rf"\b{re.escape(p)}\b", count) for p in st.params):
            words = comptime.constant_names(count) - set(st.params)
            for n in sorted(words & set(known), key=len, reverse=True):
                count = re.sub(rf"(?<![\w.]){re.escape(n)}(?![\w.])", str(known[n]), count)
            return f"[{elem}; {count}]"
        try:
            return f"[{elem}; {comptime.size_text(count, known, st.line)}]"
        except comptime.ComptimeError as e:
            if strict:
                raise ParseError(f"struct {st.name}: champ '{name}' : {e}", st.line, 1) from None
            return kind

    for k, st in enumerate(module.structs):
        if any(kind.startswith("[") for _, kind in st.fields):
            fields = tuple((n, sized(st, n, kind)) for n, kind in st.fields)
            module.structs[k] = dataclasses.replace(st, fields=fields)


def _resolve_const_names(module: s.Module, *, imported: bool = False) -> None:
    """The consts that name others, or call a @comptime function. `imported`: the modules are merged
    in; before, a call the file cannot answer waits for them."""
    from cpu_lang import comptime, evaluate, exprs  # noqa: PLC0415  (they import this module)

    evaluate.register(module)
    known = evaluate.CONSTANTS
    _size_fields(module, known)
    calls = any(
        isinstance(v, _ConstFill) or (isinstance(v, _ConstExpr) and _calls(v.expr))
        for g in module.globals
        for v in g.values
    )
    if calls and exprs.register_structs(
        [st for st in module.structs if not st.params]
    ):  # size_of(P), P the struct of a module not read yet
        exprs.register_structs([])
    progress = True
    while progress:  # a const may name another one, declared later
        progress = False
        for g in module.globals:
            if g.const and g.count is None and g.values and isinstance(g.values[0], int):
                known.setdefault(g.name, g.values[0])
        pending = False
        for k, g in enumerate(module.globals):
            if not any(isinstance(v, (_ConstName, _ConstExpr, _ConstFill)) for v in g.values):
                continue
            if isinstance(fill := g.values[0], _ConstFill):
                try:
                    module.globals[k] = _filled(g, fill, known)
                    progress = True
                    evaluate.register_table(module.globals[k])
                except comptime.ComptimeError, evaluate.EvaluationError:
                    pending = True
                continue
            values = tuple(
                known.get(v) if isinstance(v, _ConstName) else _fold(v, known) if isinstance(v, _ConstExpr) else v
                for v in g.values
            )
            if all(v is not None for v in values):
                module.globals[k] = dataclasses.replace(g, values=values)
                progress = True
                evaluate.register_table(module.globals[k])
            else:
                pending = True
        if not pending:
            return
    g = next(g for g in module.globals if any(isinstance(v, (_ConstName, _ConstExpr, _ConstFill)) for v in g.values))
    if isinstance(fill := g.values[0], _ConstFill):
        if module.imports and not imported:
            return
        try:
            _filled(g, fill, known)
        except (comptime.ComptimeError, evaluate.EvaluationError) as e:
            raise ParseError(f"'{g.name}': {e}", g.line, 1) from None
    bad = next(
        v
        for v in g.values
        if (isinstance(v, _ConstName) and v not in known) or (isinstance(v, _ConstExpr) and _fold(v, known) is None)
    )
    if isinstance(bad, _ConstExpr) and _calls(bad.expr):
        if module.imports and not imported:
            return
        try:
            comptime.constant(bad.expr, known, g.line)
        except comptime.ComptimeError as e:
            raise ParseError(f"'{g.name}': {e}", g.line, 1) from None
    what = "une constante entière de ce fichier" if isinstance(bad, _ConstName) else "calculable à la compilation"
    raise ParseError(f"'{g.name}': '{bad}' n'est pas {what}", g.line, 1)


@v_args(meta=True)
class _ToSyntax(Transformer[Token, s.Module]):
    races = False  # cpu-lang test --helgrind / --drd: each lock section told to valgrind (#92)

    def start(self, meta: Meta, items: list[Any]) -> s.Module:
        module = self._module(items)
        try:
            guards.check(module, self.__dict__.get("held", {}))  # before anything copies the bodies (#87)
            orders = [(i.chain, i.line) for i in items if isinstance(i, _LockOrder)]
            guards.order(orders, self.__dict__.get("nests", []))  # lock_order (#88)
            sharing.check(module)  # local / shared / frozen (#89)
        except guards.GuardError as e:
            raise ParseError(str(e), e.line, 1) from None
        module.generic_uses = list(getattr(self, "generic_uses", []))
        _resolve_const_names(module)
        _size_fields(module, _integers(module), strict=not module.imports)
        module.functions = [_resolve_label_tables(f) for f in module.functions]
        module.impls = [
            dataclasses.replace(i, functions=tuple(_resolve_label_tables(f) for f in i.functions)) for i in module.impls
        ]
        return module

    def _module(self, items: list[Any]) -> s.Module:
        module = s.Module()
        for item in items:
            if isinstance(item, s.Function):
                module.functions.append(item)
            elif isinstance(item, s.Schedule):
                module.schedules.append(item)
            elif isinstance(item, s.Global):
                module.globals.append(item)
            elif isinstance(item, s.Struct):
                module.structs.append(item)
            elif isinstance(item, tuple) and isinstance(item[0], s.Enum):  # enum, or union (+ its tag)
                module.enums.append(item[0])
                module.globals += [
                    s.Global(f"{item[0].constants}.{n}", item[0].base, None, (v,), True, item[0].line)
                    for n, v in item[0].variants
                ]
                if item[1] is not None:
                    module.structs.append(item[1])
            elif isinstance(item, _Extern):
                module.externs.append(item.function)
            elif isinstance(item, _Import):
                module.imports.append((item.name, item.line, item.alias))
            elif isinstance(item, s.Test):
                module.tests.append(item)
            elif isinstance(item, _Budget):
                if module.budget:
                    raise ParseError("@opt_budget : un seul par fichier", item.line, 1)
                module.budget = item.limits
            elif isinstance(item, s.Distinct):
                module.distincts.append(item)
            elif isinstance(item, s.Interface):
                module.interfaces.append(item)
            elif isinstance(item, s.Impl):
                module.impls.append(item)
            elif isinstance(item, _LockOrder):
                continue  # checked by guards.order, in start
            elif isinstance(item, _Safety):
                continue  # each function told, after the loop
            else:
                target, module.uarch = item
                module.target = target or module.target  # `uarch golden_cove` alone: the ISA left open
        if any(isinstance(item, _Safety) for item in items):  # @safety(ptr): the functions of the file
            module.functions = [dataclasses.replace(f, safety=True) for f in module.functions]
            module.impls = [
                dataclasses.replace(i, functions=tuple(dataclasses.replace(f, safety=True) for f in i.functions))
                for i in module.impls
            ]
        return module

    def test_decl(self, meta: Meta, ch: list[Any]) -> s.Test:
        name, body = ch
        return s.Test(self.ginit_str(meta, [name]), body, meta.line)

    def assert_stmt(self, meta: Meta, ch: list[Any]) -> s.Assert:
        return s.Assert(ch[0], meta.line)

    def import_decl(self, meta: Meta, ch: list[Token]) -> _Import:
        name, alias = ch
        if alias is not None and "." in str(alias):
            raise ParseError(f"import {name} as {alias} : un nom simple après as", meta.line, meta.column)
        return _Import(str(name), meta.line, str(alias) if alias is not None else None)

    def uarch_decl(self, meta: Meta, ch: list[Token]) -> tuple[None, str]:
        return None, str(ch[0])

    def target_decl(self, meta: Meta, ch: list[Token | None]) -> tuple[str, str | None]:
        target, uarch = (*ch, None)[:2]  # without `uarch`, lark gives a single child
        return str(target), str(uarch) if uarch is not None else None

    def function(self, meta: Meta, ch: list[Any]) -> s.Function:
        items: tuple[tuple[str, int | s.Distribution], ...] = ()
        expects: list[s.Expect] = []
        hot: tuple[str, ...] = ()
        passes: tuple[s.OptPass, ...] = ()
        inline = comptime = False
        align_loops: int | None = None
        same_as: str | None = None
        entry = unsafe = False
        trusted: str | None = None
        attrs = (
            _DataAttr,
            _OverflowAttr,
            _BoundsAttr,
            _HotAttr,
            _InlineAttr,
            _ComptimeAttr,
            _AlignAttr,
            _SameAttr,
            _EntryAttr,
            _OptAttr,
            _UnsafeAttr,
            _TrustedAttr,
            s.Expect,
        )
        while ch and isinstance(ch[0], attrs):  # either order
            if isinstance(ch[0], _InlineAttr):
                inline = True
            elif isinstance(ch[0], _ComptimeAttr):
                comptime = True
            elif isinstance(ch[0], _EntryAttr):
                entry = True
            elif isinstance(ch[0], _UnsafeAttr):
                unsafe = True
            elif isinstance(ch[0], _TrustedAttr):
                trusted = ch[0].reason
            elif isinstance(ch[0], _SameAttr):
                if same_as is not None:
                    raise ParseError(f"@same_as({ch[0].name}) : une seule référence par fonction", meta.line, 1)
                same_as = ch[0].name
            elif isinstance(ch[0], _AlignAttr):
                align_loops = ch[0].align
            elif isinstance(ch[0], _BoundsAttr):
                ch[-1] = (s.BoundsMode(ch[0].mode, meta.line), *ch[-1])
            elif isinstance(ch[0], _HotAttr):
                hot += tuple(n for n in ch[0].names if n not in hot)
            elif isinstance(ch[0], s.Expect):
                expects.append(ch[0])
            elif isinstance(ch[0], _OptAttr):
                passes += ch[0].passes
            elif isinstance(ch[0], _DataAttr):
                items = ch[0].items
            else:
                ch[-1] = with_mode(ch[-1], ch[0].mode, meta.line)
            ch = ch[1:]
        if passes:
            ch[-1] = _from_start(ch[-1], s.OptMode(passes, meta.line))
        gen, name, *params, body = ch
        only = params.pop().names if params and isinstance(params[-1], _VariantFor) else ()
        ret = params.pop() if params and isinstance(params[-1], _RetType) else None
        if (line := _first_assert(body)) is not None:
            raise ParseError('assert : seulement dans un bloc test (test "nom" { ... })', line, 1)
        looped = _tail_to(body, str(name))  # its loop: return tail to itself (tailcall.py)
        for e in expects:
            if e.metric == VS_C and (e.op not in ("<=", "<") or e.word):
                raise ParseError(f"@expect({e}) : vs_c, le rapport cpu-lang / C, se borne par <= ou < (vs_c <= 1.05)",
                                 e.line, 1)  # fmt: skip
            if e.metric == "scaling" and not (e.arg.isdigit() and int(e.arg) >= 2 and e.op in (">=", ">")):
                raise ParseError(f"@expect({e}) : le speedup à N threads se borne par en dessous, "
                                 "@expect(scaling(8) >= 6)", e.line, 1)  # fmt: skip
            if e.metric == FRAME_BYTES and not (gen is not None and str(gen) == "async"):
                raise ParseError(f"@expect({e}) : frame_bytes borne la frame d'un async fn", e.line, 1)
            if e.metric in MEMORY_METRICS and (e.word or e.arg):
                raise ParseError(
                    f"@expect({e}) : {e.metric} se compare à un nombre (@expect({e.metric} == 0))", e.line, 1
                )
            if e.metric not in ("in_register", VS_C, "scaling", FRAME_BYTES, *MEMORY_METRICS) and not looped:
                why = (
                    "seulement in_register(...), vs_c, scaling(N), leaks, use_after_free, "
                    "ou un contrat de la boucle d'un return tail"
                )
                raise ParseError(f"@expect({e}) avant fn : {why} ; les autres se placent avant une boucle", e.line, 1)
        asynchronous = gen is not None and str(gen) == "async"
        if gen is not None and not asynchronous and ret is None:
            raise ParseError(f"gen fn {name} : écris le type de ce que rend yield, `-> u64`", meta.line, 1)
        if entry:
            _check_entry(str(name), [p for p in params if p is not None], ret, body, meta.line)
        refused = _stack_arrays(body, inline=inline, gen=gen) if _has_stack_array(body) else None  # #373
        if refused is not None:
            raise ParseError(refused[1], refused[0], 1)
        scaled = _scaled(items, meta.line)
        if scaled is not None:  # simulated by default with its largest number of threads
            items = tuple((k, scaled[1][-1] if k == scaled[0] else v) for k, v in items)
        values = tuple((k, v) for k, v in items if isinstance(v, int))
        contents = tuple((k, v) for k, v in items if isinstance(v, s.Distribution))
        return s.Function(
            str(name),
            tuple(p for p in params if p is not None),
            body,
            meta.line,
            values,
            contents,
            ret.kind if ret is not None else None,
            expects=tuple(expects),
            hot=hot,
            only=only,
            inline=inline,
            comptime=comptime,
            align_loops=align_loops,
            same_as=same_as,
            generator=gen is not None and not asynchronous,
            asynchronous=asynchronous,
            entry=entry,
            scaled=scaled,
            ret_where=ret.where if ret is not None else (),
            ret_name=ret.name if ret is not None else None,
            unsafe=unsafe,
            trusted=trusted,
            unsafe_blocks=self._unsafe_blocks(meta),
        )

    def variant_for(self, meta: Meta, ch: list[Token]) -> _VariantFor:
        names = tuple(str(t) for t in ch)
        if len(set(names)) != len(names):
            raise ParseError(f"for {', '.join(names)} : un nom répété", meta.line, meta.column)
        return _VariantFor(names)

    def inline_attr(self, meta: Meta, ch: list[Token]) -> _InlineAttr:
        return _InlineAttr()

    def comptime_attr(self, meta: Meta, ch: list[Token]) -> _ComptimeAttr:
        return _ComptimeAttr()

    def entry_attr(self, meta: Meta, ch: list[Token]) -> _EntryAttr:
        return _EntryAttr()

    def unsafe_attr(self, meta: Meta, ch: list[Token]) -> _UnsafeAttr:
        return _UnsafeAttr()

    def trusted_attr(self, meta: Meta, ch: list[Token]) -> _TrustedAttr:
        reason = self.ginit_str(meta, ch).strip()
        if not reason:
            raise ParseError('@trusted("") : écris pourquoi on peut lui faire confiance', meta.line, 1)
        return _TrustedAttr(reason)

    def safety_decl(self, meta: Meta, ch: list[Token]) -> _Safety:
        if str(ch[0]) != "ptr":
            raise ParseError(
                f"@safety({ch[0]}) : seulement @safety(ptr), les opérations brutes sur pointeur", meta.line, 1
            )
        return _Safety(meta.line)

    def same_attr(self, meta: Meta, ch: list[Token]) -> _SameAttr:
        return _SameAttr(str(ch[0]))

    def align_attr(self, meta: Meta, ch: list[Token]) -> _AlignAttr:
        n = int(ch[0])
        if n not in (16, 32, 64):
            raise ParseError(f"@align_loops({n}) : 16, 32 ou 64 octets", meta.line, meta.column)
        return _AlignAttr(n)

    def hot_attr(self, meta: Meta, ch: list[Token]) -> _HotAttr:
        return _HotAttr(tuple(str(t) for t in ch))

    def extern_decl(self, meta: Meta, ch: list[Any]) -> _Extern:
        trusted, name, *params = ch  # @trusted("why") extern fn: its result's contract admitted (#696)
        ret = params.pop() if params and isinstance(params[-1], _RetType) else None
        if ret is not None and ret.where and trusted is None:
            what = f"{name} -> {ret.name}: {{ ... }}"
            raise ParseError(f"{what} : un résultat raffiné se prouve à chaque return, il faut un corps "
                             "(ou @trusted(\"raison\") devant un extern : le contrat est admis)",
                             meta.line, meta.column)  # fmt: skip
        variadic = bool(params) and isinstance(params[-1], _Variadic)
        if variadic:
            params.pop()
        fixed = tuple(p for p in params if p is not None)
        fn = s.Function(
            str(name), fixed, (), meta.line, ret=ret.kind if ret else None, extern=True, variadic=variadic,
            trusted=trusted.reason if trusted is not None else None,
            ret_where=ret.where if ret is not None else (), ret_name=ret.name if ret is not None else None,
        )  # fmt: skip
        return _Extern(fn)

    def variadic(self, meta: Meta, ch: list[Any]) -> _Variadic:
        return _Variadic()

    def ret_type(self, meta: Meta, ch: list[str]) -> _RetType:
        return _RetType(ch[0])

    def ret_refined(self, meta: Meta, ch: list[Any]) -> _RetType:
        from cpu_lang import refine  # noqa: PLC0415

        name, kind, pred = ch
        conds = _refinement(f"-> {name}:", pred, meta)
        if not any(str(name) in {n.removesuffix(".len") for n in refine.names(c)} for c in conds):  # r.len: #696
            raise ParseError(f"-> {name}: {{ {pred} }} : la condition ne parle pas de {name}", meta.line, meta.column)
        return _RetType(str(kind) if kind is not None else "u64", tuple(conds), str(name))

    def ret_tuple(self, meta: Meta, ch: list[str]) -> _RetType:
        return _RetType(f"({', '.join(str(k) for k in ch)})")

    def return_tuple(self, meta: Meta, ch: list[Any]) -> s.Return:
        return s.Return(s.Values(tuple(ch)), meta.line)

    def multi_assign(self, meta: Meta, ch: list[Any]) -> s.Assign:
        *names, value = ch
        return s.Assign(s.Values(tuple(s.Name(str(n)) for n in names)), "", value, meta.line)

    def var_tuple(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        """var (q: u64, r: u64) = f(x): the declarations, then q, r = f(x)."""
        *pairs, value = ch
        names = [str(n) for n in pairs[0::2]]
        decls: list[s.Stmt] = [s.VarDecl(n, str(k), meta.line) for n, k in zip(names, pairs[1::2], strict=True)]
        return [*decls, s.Assign(s.Values(tuple(s.Name(n) for n in names)), "", value, meta.line)]

    def mode_call(self, meta: Meta, ch: list[Any]) -> s.FnCall:
        mode, name, *args = ch
        call = self.call(meta, [name, *args])
        if not isinstance(call, s.FnCall):
            raise ParseError(f"{mode} {name}(...) : pas une fonction du programme", meta.line, meta.column)
        return dataclasses.replace(call, mode=str(mode))

    def mode_call_stmt(self, meta: Meta, ch: list[Any]) -> s.CallStmt:
        return s.CallStmt(self.mode_call(meta, ch), meta.line)

    def mode_instr(self, meta: Meta, ch: list[Any]) -> s.Instr:
        mode, mnemonic, *ops = ch
        if str(mnemonic).lower() != "call":
            raise ParseError(f"{mode} {mnemonic} : seulement devant un call ({mode} call f)", meta.line, meta.column)
        return dataclasses.replace(self.instr(meta, [mnemonic, *ops]), mode=str(mode))

    def profiled_try(self, meta: Meta, ch: list[Any]) -> s.Stmt:
        """`@branch(taken = 0.2)` before a line with `?`: the profile of its failure branch."""
        profile, st = ch
        value = getattr(st, "init", None) if isinstance(st, s.VarDecl) else getattr(st, "value", None)
        if not isinstance(value, s.Try):
            raise ParseError("@branch devant une ligne : seulement si elle finit par ? (x = f(a)?)", meta.line, 1)
        if profile.expects or not profile.declared:
            raise ParseError("@branch devant un ? : taken ou pattern, sans contrat", meta.line, 1)
        field = "init" if isinstance(st, s.VarDecl) else "value"
        out: s.Stmt = dataclasses.replace(st, **{field: dataclasses.replace(value, profile=profile)})
        return out

    def try_call(self, meta: Meta, ch: list[Any]) -> s.Try:
        call = self.call(meta, ch)
        if not isinstance(call, s.FnCall):
            raise ParseError(
                f"'{call}?' : ? suit l'appel d'une fonction qui rend Option ou Result", meta.line, meta.column
            )
        return s.Try(call, meta.line)

    def try_stmt(self, meta: Meta, ch: list[Any]) -> s.Assign:
        return s.Assign(s.Name("_"), "", self.try_call(meta, ch), meta.line)  # the value dropped (regunions.py)

    def call_stmt(self, meta: Meta, ch: list[Any]) -> s.CallStmt | s.Assign:
        call = self.call(meta, ch)
        if isinstance(call, s.Atomic) and call.fn in ("atomic_load", "rc_dec"):
            raise ParseError(f"'{call}' seul sur sa ligne: son résultat serait perdu", meta.line, meta.column)
        if isinstance(call, s.Atomic):  # atomic_add(c[i], 1), fence(): no result
            return s.Assign(s.Values(()), "", call, meta.line)
        if not isinstance(call, s.FnCall):
            raise ParseError(f"'{call}' seul sur sa ligne: son résultat serait perdu", meta.line, meta.column)
        return s.CallStmt(call, meta.line)

    def return_stmt(self, meta: Meta, ch: list[Any]) -> s.Return:
        return s.Return(ch[0] if ch else None, meta.line)

    def return_cond(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        """return a < b && c: `if (a < b && c) { return 1 }` then `return 0` (#248)."""
        one, zero = s.Return(s.Imm(1), meta.line), s.Return(s.Imm(0), meta.line)
        return [s.If(ch[0], (one,), (), None, meta.line), zero]

    def tail_return(self, meta: Meta, ch: list[Any]) -> s.Return:
        _, name, *args = ch
        call = self.call(meta, [name, *args])
        if not isinstance(call, s.FnCall):
            raise ParseError(f"return tail {name}(...) : pas une fonction du programme", meta.line, meta.column)
        return s.Return(dataclasses.replace(call, mode="tail"), meta.line)

    def overflow_attr(self, meta: Meta, ch: list[Token]) -> _OverflowAttr:
        return _OverflowAttr(_overflow_mode(ch[0], meta))

    def bounds_attr(self, meta: Meta, ch: list[Token]) -> _BoundsAttr:
        return _BoundsAttr(_bounds_mode(ch[0], meta))

    def unsafe_block(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        """`unsafe { ... }` (#696): its statements where it is, not even a label (the code is the
        same as without unsafe); its lines kept for the function (unsafes.py)."""
        body, end = ch[0]
        self.__dict__.setdefault("unsafe", []).append((meta.line, end))
        return list(body)

    def unsafe_expr(self, meta: Meta, ch: list[Any]) -> Any:
        """`unsafe { s[n] }` in an expression (a condition): its line is an unsafe block (#696)."""
        self.__dict__.setdefault("unsafe", []).append((meta.line, meta.line))
        return ch[0]

    def _unsafe_blocks(self, meta: Meta) -> tuple[tuple[int, int], ...]:
        """The unsafe { } blocks read since the start of this function, taken out of the pending list."""
        pending: list[tuple[int, int]] = self.__dict__.get("unsafe", [])
        mine = tuple(b for b in pending if meta.line <= b[0] <= meta.end_line)
        self.__dict__["unsafe"] = [b for b in pending if b not in mine]
        return mine

    def bounds_block(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        mode, body = ch
        return [s.BoundsMode(_bounds_mode(mode, meta), meta.line), *body, s.BoundsMode("end", meta.line)]

    def lock_order_decl(self, meta: Meta, ch: list[Any]) -> _LockOrder:
        if any(isinstance(c, Token) and c.type == "CMPOP" and str(c) != "<" for c in ch):
            msg = "lock_order a < b < c : seulement <, dans l'ordre où ils se prennent"
            raise ParseError(msg, meta.line, meta.column)
        return _LockOrder(tuple(str(c) for c in ch if not (isinstance(c, Token) and c.type == "CMPOP")), meta.line)

    def lock_stmt(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        out = self._lock(meta, ch)
        cell, body = str(ch[0]), ch[2][0]
        locks = self.__dict__.setdefault("locks", {})  # the first statement of each lock: its cell, its line
        nests = self.__dict__.setdefault("nests", [])  # (held, taken inside it, line) for guards.order
        for inner in guards.statements(body):
            if (taken := locks.get(id(inner))) is not None:
                nests.append((cell, *taken))
        locks[id(out[0])] = (cell, meta.line)
        if self.races:
            out = _told(out, ch[0], body, ch[1], line=meta.line, end=ch[2][1])
        return out

    def _lock(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        """lock(m[i]) { body }: take the lock (a cas from 0 to 1, acquire; on failure, wait with
        pause() for a relaxed load to read 0, then try again: test and test-and-set), the body,
        give it back (a release store of 0). The waiting core reads its own copy of the line
        instead of taking it from the holder at each try."""
        cell, spins, (body, end) = ch
        if not isinstance(cell, s.Index):
            raise ParseError(f"lock({cell}) : le verrou est un élément en mémoire, lock(m[i]) (m: ptr<u64>)",
                             meta.line, meta.column)  # fmt: skip
        if (why := _not_in_section(body)) is not None:
            raise ParseError(f"lock({cell}) : {why} dans la section critique", meta.line, meta.column)
        line = meta.line
        writes = spins not in (("seq", "read"),) and (spins is None or spins[0] != "read")
        held = self.__dict__.setdefault("held", {})  # each statement of the body: the lock held (guards.py)
        for st in body:  # a lock inside another: its body is flattened into the outer one, both held
            held.setdefault(id(st), []).append((str(cell), writes))
        match spins:
            case ("ticket", _):
                return _ticket_lock(cell, body, line, end)
            case ("mcs", node):
                return _mcs_lock(cell, node, body, line, end, col=meta.column)
            case ("spin", n):
                return _futex_lock(cell, n, body, line, end, col=meta.column)
            case ("seq", "write"):
                return _seq_write(cell, body, line, end)
            case ("seq", "read"):
                if (why := _writes_memory(body)) is not None:
                    raise ParseError(f"lock({cell}) @seq(read) : {why} (un lecteur n'écrit pas, il peut être refait)",
                                     meta.line, meta.column)  # fmt: skip
                return _seq_read(cell, body, line)
            case ("seq", other):
                raise ParseError(f"lock({cell}) @seq({other}) : @seq(write) ou @seq(read)", meta.line, meta.column)
            case ("read", _):
                return _rw_read(cell, body, line, end)
            case ("write", _):
                return _rw_write(cell, body, line, end)
        ok, v = s.Name(f"lock{line}.ok"), s.Name(f"lock{line}.v")
        take = s.Assign(ok, "", s.Atomic("cas", (cell, s.Imm(0), s.Imm(1)), "acquire", "acquire"), line)
        spin = s.Loop(
            (s.Assign(s.Values(()), "", s.Atomic("pause", ()), line),
             s.Assign(v, "", s.Atomic("atomic_load", (cell,), "relaxed"), line)),
            s.Cond(v, "!=", s.Imm(0), line), (), line, role="attente du verrou",
        )  # fmt: skip
        wait = s.If(s.Cond(ok, "==", s.Imm(0), line), (spin,), (), None, line)
        acquire = s.Loop((take, wait), s.Cond(ok, "==", s.Imm(0), line), (), line, role="prise du verrou")
        release = s.Assign(s.Values(()), "", s.Atomic("atomic_store", (cell, s.Imm(0)), "release", "release"), end)
        return [s.VarDecl(ok.ident, "bool", line), s.VarDecl(v.ident, "u64", line), acquire, *body, release]

    def lock_spin(self, meta: Meta, ch: list[Any]) -> tuple[str, s.Expr]:
        return "spin", ch[0]

    def lock_ticket(self, meta: Meta, ch: list[Any]) -> tuple[str, None]:
        return "ticket", None

    def lock_mcs(self, meta: Meta, ch: list[Any]) -> tuple[str, s.Expr]:
        return "mcs", ch[0]

    def lock_seq(self, meta: Meta, ch: list[Token]) -> tuple[str, str]:
        return "seq", str(ch[0])

    def lock_read(self, meta: Meta, ch: list[Any]) -> tuple[str, None]:
        return "read", None

    def lock_write(self, meta: Meta, ch: list[Any]) -> tuple[str, None]:
        return "write", None

    def section(self, meta: Meta, ch: list[s.Stmt | list[s.Stmt]]) -> tuple[tuple[s.Stmt, ...], int]:
        return self.block(meta, ch), meta.end_line

    def barrier_stmt(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        cell, n = ch
        if not isinstance(cell, s.Index):
            raise ParseError(f"barrier({cell}, ...) : la barrière est un élément en mémoire, barrier(b[i], n)",
                             meta.line, meta.column)  # fmt: skip
        if not isinstance(n, (s.Name, s.Imm)):
            raise ParseError(f"barrier({cell}, {n}) : n est une variable ou une constante", meta.line, meta.column)
        return _barrier(cell, n, meta.line)

    def barrier_tree(self, meta: Meta, ch: list[Any]) -> s.Stmt:
        """barrier(b[i], n) @tree(k, id) (#599): std.thread's barrier_tree(&b[i], n, k, id)."""
        cell, n, k, me = ch
        if not isinstance(cell, s.Index):
            raise ParseError(f"barrier({cell}, ...) : la barrière est un élément en mémoire, barrier(b[i], n)",
                             meta.line, meta.column)  # fmt: skip
        for what, x in (("n", n), ("k", k), ("id", me)):
            if not isinstance(x, (s.Name, s.Imm)):
                raise ParseError(
                    f"barrier(...) @tree : {what} est une variable ou une constante", meta.line, meta.column
                )
        if isinstance(k, s.Imm) and k.value < 2:
            raise ParseError("barrier(...) @tree(k, id) : des groupes de 2 au moins", meta.line, meta.column)
        return s.CallStmt(s.FnCall("barrier_tree", (s.Ref(cell), n, k, me)), meta.line)

    def stack_block(self, meta: Meta, ch: list[Any]) -> s.Stmt:
        """`stack { ... }` (#374): stacksave / stackrestore written out. The stack pointer kept at
        the entry, put back at each exit (the end, a break, a continue, a return): what the
        `on stack` arrays of the body took is given back there, so they may be in a loop.

            stack { body }   ->   { var stack12.sp: u64 = stack_save()
                                    defer stack_restore(stack12.sp)
                                    body }

        One mov each (mov r, rsp / mov rsp, r; sp on aarch64), see exprs.stack_alloc."""
        if not _has_stack_array(tuple(ch[0])):  # nothing taken: a plain block, no mov
            return s.If(s.Cond(s.Imm(1), "==", s.Imm(1), meta.line), tuple(ch[0]), (), None, meta.line, block=True)
        mark = f"stack{meta.line}.sp"
        restore = s.Assign(s.Values(()), "", s.Atomic("stack_restore", (s.Name(mark),)), meta.end_line)
        stmts = (
            s.VarDecl(mark, "u64", meta.line),
            s.Assign(s.Name(mark), "", s.Atomic("stack_save", ()), meta.line),
            s.Defer((restore,), meta.line),
            *ch[0],
        )
        return s.If(s.Cond(s.Imm(1), "==", s.Imm(1), meta.line), stmts, (), None, meta.line, block=True)

    def sstack_stmt(self, meta: Meta, ch: list[Any]) -> s.SStack:
        return s.SStack(ch[0], meta.line, meta.end_line)

    def scope_stmt(self, meta: Meta, ch: list[Any]) -> s.Scope:
        """`@expect(transfers_per_msg <= 0.2, per = n)` before it (#596): checked on the co-simulation."""
        expects = tuple(c for c in ch if isinstance(c, s.Expect))
        for e in expects:
            if e.metric not in SCOPE_METRICS:
                raise ParseError(f"@expect({e}) devant un scope : {', '.join(SCOPE_METRICS)}", e.line, 1)
            races = e.metric in ("races", "lock_cycles")  # #93: counted, `races == 0` reads best
            if e.op not in ("<=", "<", *(("==",) if races else ())) or e.word or e.arg or (races and e.per):
                raise ParseError(f"@expect({e}) devant un scope : une borne haute, {e.metric} <= x", e.line, 1)
            if e.metric.endswith("_per_msg") and not e.per:
                raise ParseError(f"@expect({e}) : divisé par quoi ? écris per = n (n messages, n passages)", e.line, 1)
        line = expects[-1].line + 1 if expects else meta.line
        return s.Scope(ch[-1], line, meta.end_line, expects)

    def spawn_opt(self, meta: Meta, ch: list[Any]) -> tuple[str, s.Expr]:
        return str(ch[0]), ch[1]

    def spawn_any(self, meta: Meta, ch: list[Any]) -> tuple[str, s.Expr]:
        return str(ch[0]), s.FnCall(str(ch[1]), ())

    def parallel_stmt(self, meta: Meta, ch: list[Any]) -> s.Parallel:
        *options, loop = ch
        if isinstance(loop, list):  # for (; c; pas), for (init; c; ): an if around a loop (#722)
            raise ParseError("parallel for : son init et son pas, for (i = a; i < b; i += 1)", meta.line, meta.column)
        return s.Parallel(tuple(options), loop, meta.line)

    def spawn_stmt(self, meta: Meta, ch: list[Any]) -> s.Spawn:
        *options, call = ch
        if not isinstance(call, s.CallStmt) or call.call.mode is not None:
            raise ParseError("spawn : suivi d'un appel, spawn(stack = 65536) f(a, &x)", meta.line, meta.column)
        return s.Spawn(call.call, tuple(options), meta.line)

    def defer_stmt(self, meta: Meta, ch: list[Any]) -> s.Defer:
        return s.Defer(ch[0], meta.line)

    def defer_call(self, meta: Meta, ch: list[Any]) -> s.Defer:
        return s.Defer((ch[0],), meta.line)

    def overflow_block(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        mode, body = ch
        return [s.OverflowMode(_overflow_mode(mode, meta), meta.line), *body, s.OverflowMode("end", meta.line)]

    def opt_attr(self, meta: Meta, ch: list[s.OptPass]) -> _OptAttr:
        return _OptAttr(tuple(ch))

    def opt_pass(self, meta: Meta, ch: list[Any]) -> s.OptPass:
        name, *given = ch
        variable = name not in ("try", "inline")  # sroa(v): renamed with the others; inline(f): a name
        args = tuple(
            s.Name(a.name) if variable and not (a.args or a.limits) else a for a in given if isinstance(a, s.OptPass)
        )
        return s.OptPass(str(name), args, tuple(a for a in given if isinstance(a, tuple)))

    def opt_require(self, meta: Meta, ch: list[s.Expect]) -> s.OptPass:
        return s.OptPass("require", contracts=tuple(ch))

    def contract(self, meta: Meta, ch: list[Token | None]) -> s.Expect:
        core, metric, arg, *rest = ch
        op, value = rest if len(rest) == 2 else (None, None)
        e = s.Expect(str(metric), str(op or ""), 0.0, meta.line, uarch=str(core or ""), arg=str(arg or ""))
        if value is None:  # no worse than without the passes
            return e
        if value.type == "NAME":
            return dataclasses.replace(e, word=str(value))
        return dataclasses.replace(e, value=float(value))

    def opt_most(self, meta: Meta, ch: list[Token]) -> s.Limit:
        name, op, size = (str(c) for c in ch)
        if name not in ("code_bytes", "statements") or op not in ("<", "<="):
            raise ParseError(f"@opt_budget({name} {op} {size}) : code_bytes ou statements, avec <= ou <",
                             meta.line, meta.column)  # fmt: skip
        return s.Limit(name, op, int(size.strip("+%")), size.startswith("+"), meta.line)

    def opt_budget(self, meta: Meta, ch: list[s.Limit]) -> _Budget:
        return _Budget(tuple(ch), meta.line)

    def opt_limit(self, meta: Meta, ch: list[Token]) -> tuple[str, str, int]:
        return str(ch[0]), str(ch[1]), _int(ch[2])

    def opt_block(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        *passes, body = ch
        return [s.OptMode(tuple(passes), meta.line), *body, s.OptMode((), meta.line)]

    def opt_stmt(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        attr, st = ch
        loops = (s.While, s.For, s.ForEach, s.GenFor, s.Loop, s.Reduction)
        held = st if isinstance(st, list) else [st]  # @opt(a) then @opt(b): the marks of b and the loop
        if not isinstance(held[0], (*loops, s.OptMode)):
            raise ParseError("@opt(...) : avant une fonction ou une boucle ; pour un bloc, opt(...) { ... }",
                             meta.line, meta.column)  # fmt: skip
        return [s.OptMode(attr.passes, meta.line), *held, s.OptMode((), meta.line)]

    def data_attr(self, meta: Meta, ch: list[tuple[str, int | s.Distribution]]) -> _DataAttr:
        return _DataAttr(tuple(ch))

    def data_value(self, meta: Meta, ch: list[Token]) -> tuple[str, int]:
        return str(ch[0]), _int(ch[1])

    def data_dist(self, meta: Meta, ch: list[Any]) -> tuple[str, s.Distribution]:
        name, kind, *args = ch
        return str(name), s.Distribution(str(kind), tuple(a for a in args if a is not None))

    def data_global(self, meta: Meta, ch: list[Token]) -> tuple[str, s.Distribution]:
        return str(ch[0]), s.Distribution("global", (), str(ch[1]))

    def pos_int(self, meta: Meta, ch: list[Token]) -> int:
        return _int(ch[0])

    def neg_int(self, meta: Meta, ch: list[Token]) -> int:
        return -_int(ch[0])

    def if_stmt(self, meta: Meta, ch: list[Any]) -> s.If:
        cold = any(isinstance(c, _ColdAttr) for c in ch)
        ch = [c for c in ch if not isinstance(c, _ColdAttr)]
        profile = ch[0] if isinstance(ch[0], s.BranchProfile) else None
        cond, then, *orelse = ch[1:] if profile is not None else ch
        expects: tuple[s.Expect, ...] = ()
        if profile is not None:  # the contracts go to the loop, each on this branch (its line)
            at = _first_line(cond) or meta.line
            expects = tuple(dataclasses.replace(c, at=at) for c in profile.expects)
            profile = dataclasses.replace(profile, expects=()) if profile.declared else None
        return s.If(
            cond, then, orelse[0] if orelse and orelse[0] is not None else (), profile, meta.line, expects, cold
        )

    def comptime_if(self, meta: Meta, ch: list[Any]) -> s.If:
        cond, then, *orelse = ch
        return s.If(cond, then, orelse[0] if orelse else (), None, meta.line, comptime=True)

    def comptime_assert(self, meta: Meta, ch: list[Any]) -> s.If:
        message = self.ginit_str(meta, [ch[1]])
        if not message.strip():
            raise ParseError('comptime assert(condition, "message") : un message vide', meta.line, meta.column)
        return s.If(ch[0], (), (), None, meta.line, comptime=True, refusal=message)

    def comptime_else_if(self, meta: Meta, ch: list[Any]) -> tuple[s.Stmt, ...]:
        cond, then, orelse = ch
        return (s.If(cond, then, orelse if orelse is not None else (), None, meta.line, comptime=True),)

    def cold_attr(self, meta: Meta, ch: list[Any]) -> _ColdAttr:
        return _ColdAttr()

    def match_stmt(self, meta: Meta, ch: list[Any]) -> s.Match:
        assume, lower, value, *arms = ch
        defaults = [a for a in arms if not a.values]
        if len(defaults) > 1 or (defaults and arms[-1].values):
            raise ParseError("match : un seul `else =>`, en dernier", meta.line, meta.column)
        if assume is not None and defaults:
            raise ParseError(f"match assume ({value}) : assume dit qu'aucune autre valeur n'arrive, else la traite ; "
                             "l'un ou l'autre", meta.line, meta.column)  # fmt: skip
        return s.Match(value, tuple(arms), meta.line, lower=lower, assume=assume is not None)

    def match_lower(self, meta: Meta, ch: list[Token]) -> str:
        return str(ch[0])

    def goto_named(self, meta: Meta, ch: list[Any]) -> s.Goto:
        value, table = ch
        return s.Goto(value, (), meta.line, str(table))

    def labels_decl(self, meta: Meta, ch: list[Token]) -> s.LabelTable:
        name, *labels = ch
        return s.LabelTable(str(name), tuple(str(n) for n in labels), meta.line)

    def labels_else(self, meta: Meta, ch: list[Token]) -> s.LabelTable:
        name, *labels, default = ch
        return s.LabelTable(str(name), tuple(str(n) for n in labels), meta.line, str(default))

    def goto_stmt(self, meta: Meta, ch: list[Any]) -> s.Goto:
        value, *labels = ch
        return s.Goto(value, tuple(str(n) for n in labels), meta.line)

    def match_arm(self, meta: Meta, ch: list[Any]) -> s.Arm:
        *values, body = ch
        return s.Arm(tuple(values), body, meta.line)

    def match_else(self, meta: Meta, ch: list[Any]) -> s.Arm:
        return s.Arm((), ch[0], meta.line)

    def else_part(self, meta: Meta, ch: list[tuple[s.Stmt, ...]]) -> tuple[s.Stmt, ...]:
        return ch[0]

    def else_if(self, meta: Meta, ch: list[Any]) -> tuple[s.Stmt, ...]:
        cond, then, orelse = ch
        return (s.If(cond, then, orelse if orelse is not None else (), None, meta.line),)

    def c_or(self, meta: Meta, ch: list[Any]) -> s.BoolOp:
        return s.BoolOp("||", ch[0], ch[1])

    def c_and(self, meta: Meta, ch: list[Any]) -> s.BoolOp:
        return s.BoolOp("&&", ch[0], ch[1])

    def c_not(self, meta: Meta, ch: list[Any]) -> s.Not:
        return s.Not(ch[0])

    def bind(self, meta: Meta, ch: list[Any]) -> s.Bind:
        name, call = ch
        if not isinstance(call, s.FnCall):
            raise ParseError(f"(var {name} = {call}) : l'appel d'une fonction qui rend un Option<T>",
                             meta.line, meta.column)  # fmt: skip
        return s.Bind(str(name), call, meta.line)

    def while_stmt(self, meta: Meta, ch: list[Any]) -> s.While:
        *expects, cond, body = ch
        return s.While(cond, body, (*expects, *_branch_expects(body)), meta.line)

    def vectorized_while(self, meta: Meta, ch: list[Any]) -> s.While:
        count, loop = ch
        assert isinstance(loop, s.While)
        unroll = 1 if count is None else int(count)
        if unroll not in {1, 2, 4}:
            raise ParseError(f"@vectorize(unroll = {unroll}) : 1, 2 ou 4 vecteurs par test", meta.line, meta.column)
        self.no_bind("@vectorize", loop)
        return dataclasses.replace(loop, vectorize=True, unroll=unroll)

    def threaded_while(self, meta: Meta, ch: list[Any]) -> s.While:
        loop = ch[0]
        assert isinstance(loop, s.While)
        if not loop.body or not isinstance(loop.body[-1], s.Match):
            raise ParseError("@threaded : la boucle doit se terminer par un match (le dispatch répliqué)", meta.line, 1)
        self.no_bind("@threaded", loop)
        return dataclasses.replace(loop, threaded=True)

    def no_bind(self, attr: str, loop: s.While) -> None:
        if isinstance(loop.cond, s.Bind):
            raise ParseError(f"{attr} : pas devant while {loop.cond}", loop.line, 1)

    def cfor_stmt(self, meta: Meta, ch: list[Any]) -> s.For | list[s.Stmt]:
        *expects, init, cond, step, body = ch
        every = (*expects, *_branch_expects(body))
        if init is None or step is None:  # for (; c; step), for (init; c; ): `if (c) { do ... }`, step its latch (#722)
            loop = s.Loop(body, cond, every, meta.line, latch=(step,) if step is not None else ())
            return [*([init] if init is not None else []), s.If(cond, (loop,), (), None, meta.line)]
        return s.For(init, cond, step, body, every, meta.line)

    def gen_for(self, meta: Meta, ch: list[Any]) -> s.GenFor:
        k = next(i for i, c in enumerate(ch) if not isinstance(c, s.Expect))
        expects, (var, fn, *args), body = ch[:k], ch[k:-1], ch[-1]
        call = s.FnCall(str(fn), tuple(a for a in args if a is not None))
        return s.GenFor(str(var), call, body, (*expects, *_branch_expects(body)), meta.line)

    def yield_stmt(self, meta: Meta, ch: list[Any]) -> s.Yield:
        return s.Yield(ch[0], meta.line)

    def await_until(self, meta: Meta, ch: list[Any]) -> s.Await:
        return s.Await(None, ch[1], None, meta.line)

    def _await_of(self, meta: Meta, ch: list[Any]) -> s.FnCall:
        call = self.call(meta, ch)
        if not isinstance(call, s.FnCall):
            raise ParseError(f"await {call} : await attend un async fn, ou until(c)", meta.line, meta.column)
        return call

    def await_call(self, meta: Meta, ch: list[Any]) -> s.Await:
        return s.Await(self._await_of(meta, ch), None, None, meta.line)

    def await_decl(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        name, kind, *rest = ch
        return [
            s.VarDecl(str(name), str(kind), meta.line),
            s.Await(self._await_of(meta, rest), None, str(name), meta.line),
        ]

    def await_assign(self, meta: Meta, ch: list[Any]) -> s.Await:
        target, *rest = ch
        if not isinstance(target, s.Name):
            raise ParseError(f"{target} = await ... : le résultat va dans une variable", meta.line, meta.column)
        return s.Await(self._await_of(meta, rest), None, target.ident, meta.line)

    def break_stmt(self, meta: Meta, ch: list[Any]) -> s.Break:
        return s.Break(meta.line)

    def continue_stmt(self, meta: Meta, ch: list[Any]) -> s.Continue:
        return s.Continue(meta.line)

    def branch_attr(self, meta: Meta, ch: list[Any]) -> s.BranchProfile:
        expects = tuple(c for c in ch if isinstance(c, s.Expect))
        fields = dict(c for c in ch if not isinstance(c, s.Expect))
        check = bool(fields.pop("check", False))
        unknown = set(fields) - {"taken", "pattern"}
        if unknown:
            raise ParseError(f"@branch: paramètre inconnu {sorted(unknown)} (taken, pattern)", meta.line, meta.column)
        if check:  # @branch(check): a check written by hand, never taken, counted as one (checks_per_iter)
            if fields or expects:
                raise ParseError("@branch(check) : seul, jamais pris", meta.line, meta.column)
            return s.BranchProfile(taken=0.0, bounds=True)
        pattern = fields.get("pattern")
        if pattern is not None and (not pattern or set(pattern) - {"T", "N"}):
            raise ParseError('@branch: pattern = "TTN" (T: pris, N: non pris)', meta.line, meta.column)
        taken = fields.get("taken")
        if taken is not None and not 0 <= taken <= 1:
            raise ParseError("@branch: taken entre 0% et 100%", meta.line, meta.column)
        if (taken is not None and pattern is not None) or (taken is None and pattern is None and not expects):
            raise ParseError("@branch: donner soit taken, soit pattern (et/ou des contrats)", meta.line, meta.column)
        return s.BranchProfile(taken, pattern, expects)

    def branch_check(self, meta: Meta, ch: list[Token]) -> tuple[str, bool]:
        return ("check", True)

    def branch_contract(self, meta: Meta, ch: list[Token]) -> s.Expect:
        name, op, value = ch
        if str(name) not in BRANCH_METRICS:
            raise ParseError(f"@branch: contrat inconnu '{name}' ({', '.join(BRANCH_METRICS)})", meta.line, meta.column)
        return s.Expect(str(name), str(op), float(str(value)), meta.line)

    def branch_number(self, meta: Meta, ch: list[Token]) -> tuple[str, float]:
        name, value, *percent = ch  # the "%" token is absent when not written
        number = float(str(value))
        return str(name), number / 100 if percent or number > 1 else number

    def branch_string(self, meta: Meta, ch: list[Token]) -> tuple[str, str]:
        return str(ch[0]), str(ch[1])[1:-1]

    def kind(self, meta: Meta, ch: list[Token]) -> str:
        return str(ch[0])

    def struct_decl(self, meta: Meta, ch: list[Any]) -> s.Struct:
        expects = tuple(c for c in ch if isinstance(c, s.Expect))
        name, params, *fields = [c for c in ch if not isinstance(c, s.Expect)]
        names = [f[0] for f in fields]
        if len(set(names)) != len(names):
            raise ParseError(f"struct {name}: champ en double", meta.line, meta.column)
        generic, numbers = params or ((), ())
        return s.Struct(str(name), tuple(fields), meta.line, expects, params=generic, numbers=numbers)

    def distinct_decl(self, meta: Meta, ch: list[Token]) -> s.Distinct:
        name, base = str(ch[0]), str(ch[1])
        if base not in CONVERSIONS or base == "bool":
            msg = f"type {name} = distinct {base} : la base est un entier ou un flottant (u8..i64, f32, f64)"
            raise ParseError(msg, meta.line, 1)
        if name in CONVERSIONS:
            raise ParseError(f"type {name} : nom d'un type de base", meta.line, 1)
        return s.Distinct(name, base, meta.line)

    def enum_decl(self, meta: Meta, ch: list[Any]) -> tuple[s.Enum, None]:
        name, base, *variants = ch
        base = str(base) if base is not None else "u64"
        if base not in ENUM_BASES:
            raise ParseError(f"enum {name}: type de base '{base}' (un entier : u8, u16, u32, u64...)", meta.line, 1)
        out: list[tuple[str, int]] = []
        nxt = 0
        for vname, value in variants:
            nxt = value if value is not None else nxt
            if vname in dict(out):
                raise ParseError(f"enum {name}: variante '{vname}' en double", meta.line, 1)
            if nxt in dict(out).values():
                raise ParseError(f"enum {name}: {vname} = {nxt}, valeur déjà prise", meta.line, 1)
            out.append((vname, nxt))
            nxt += 1
        return s.Enum(str(name), base, tuple(out), meta.line), None

    def variant(self, meta: Meta, ch: list[Token]) -> tuple[str, int | None]:
        name, value = ch
        return str(name), (_int(value) if value is not None else None)

    def union_decl(self, meta: Meta, ch: list[Any]) -> tuple[s.Enum, s.Struct]:
        expects = tuple(c for c in ch if isinstance(c, s.Expect))
        name, params, *variants = [c for c in ch if not isinstance(c, s.Expect)]
        names = [v[0] for v in variants]
        fields = [v for v in variants if v[1] is not None]  # `None`: a tag, no payload
        if len(set(names)) != len(names) or "tag" in names:
            raise ParseError(f"union {name}: variante en double, ou nommée tag (le champ de l'étiquette)", meta.line, 1)
        if len(fields) > 256:
            raise ParseError(f"union {name}: plus de 256 variantes", meta.line, 1)
        tag = s.Enum(
            f"{name}#tag", "u8", tuple((n, k) for k, n in enumerate(names)), meta.line, str(name), f"union {name}"
        )
        types, numbers = params or ((), ())
        st = s.Struct(str(name), (("tag", tag.name), *fields), meta.line, expects, union=True, params=types,
                      numbers=numbers)  # fmt: skip
        return tag, st

    def type_number(self, meta: Meta, ch: list[Token]) -> str:
        return str(_int(ch[0]))

    def union_params(self, meta: Meta, ch: list[Token]) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
        names, kinds = [str(n) for n in ch[::2]], [str(k) for k in ch[1::2]]
        if len(set(names)) != len(names):
            raise ParseError(f"({', '.join(names)}) : un paramètre nommé deux fois", meta.line, meta.column)
        for n, k in zip(names, kinds, strict=True):
            if k != "type" and k not in ENUM_BASES:
                raise ParseError(f"comptime {n}: {k} : le paramètre d'une struct ou d'une union générique est un type "
                                 f"(comptime {n}: type) ou un entier (comptime {n}: u64)",
                                 meta.line, meta.column)  # fmt: skip
        return tuple(names), tuple((n, k) for n, k in zip(names, kinds, strict=True) if k != "type")

    def ufield(self, meta: Meta, ch: list[Any]) -> tuple[str, str | None]:
        return str(ch[0]), str(ch[1]) if ch[1] is not None else None

    def generic_kind(self, meta: Meta, ch: list[Any]) -> str:
        base, *args = ch
        if str(base) == "slice":  # slice<f32, n>: a length, for a parameter (refine.py)
            if len(args) != 2:
                what = f"slice<{', '.join(map(str, args))}> : slice<T> ou slice<T, n>"
                raise ParseError(what, meta.line, meta.column)
            return f"slice<{args[0]}, {args[1]}>"
        # rc<Node, shared>: atomic; biased: plain for the owner thread (#100); frozen: immortal (rcs.py)
        if str(base) == "rc":
            if len(args) != 2 or str(args[1]) not in ("shared", "frozen", "biased"):
                what = f"rc<{', '.join(map(str, args))}> : rc<T>, rc<T, shared>, rc<T, biased> ou rc<T, frozen>"
                raise ParseError(what, meta.line, meta.column)
            return f"rc<{args[0]}, {args[1]}>"
        self._generic_uses().append((str(base), meta.line))
        return f"{base}<{', '.join(map(str, args))}>"

    def sfield(self, meta: Meta, ch: list[Any]) -> tuple[str, str]:
        return str(ch[0]), str(ch[1])

    def array_kind(self, meta: Meta, ch: list[Any]) -> str:
        elem, count = ch
        return f"[{elem}; {count}]"  # a constant expression as written: comptime computes it

    def gval(self, meta: Meta, ch: list[s.Expr]) -> int | float:
        """A literal stays a number; a name or an expression is resolved by _resolve_const_names."""
        match ch[0]:
            case s.Imm(value):
                return value
            case s.FloatLit(value):
                return value
            case s.Name(ident):
                return _ConstName(ident)  # type: ignore[return-value]
        return _ConstExpr(ch[0])  # type: ignore[return-value]

    def neg_float(self, meta: Meta, ch: list[Token]) -> s.FloatLit:
        return s.FloatLit(-self._finite(meta, ch[0]))

    def ginit_list(self, meta: Meta, ch: list[int | float]) -> tuple[int | float, ...]:
        return tuple(ch)

    def ginit_fill(self, meta: Meta, ch: list[Any]) -> _ConstFill:
        return _ConstFill(str(ch[0]), ch[1], meta.line)

    def ginit_str(self, meta: Meta, ch: list[Token]) -> str:
        raw = str(ch[0])[1:-1]
        return raw.encode("latin-1", "backslashreplace").decode("unicode_escape") if "\\" in raw else raw

    def float_lit(self, meta: Meta, ch: list[Token]) -> s.FloatLit:
        return s.FloatLit(self._finite(meta, ch[0]))

    def _finite(self, meta: Meta, token: Token) -> float:
        value = float(token)
        if abs(value) == float("inf"):
            raise ParseError(
                f"{token} : trop grand pour un f64 (au plus 1.7976931348623157e308)", meta.line, meta.column
            )
        return value

    def str_lit(self, meta: Meta, ch: list[Token]) -> s.StrLit:
        return s.StrLit(self.ginit_str(meta, ch))

    def global_decl(self, meta: Meta, ch: list[Any]) -> s.Global:
        sharing, gkind, name, kind, align_tok, guard, init = ch
        line = meta.line
        align = _int(align_tok) if align_tok is not None else None
        if align is not None and (align <= 0 or align & (align - 1) or align > 4096):
            raise ParseError(f"'{name}': align {align} : une puissance de 2, au plus 4096", line, meta.column)
        g = self._global(meta, gkind, name, kind, init)
        return dataclasses.replace(g, align=align, guarded_by=guard, sharing=str(sharing or "local"))

    def guard(self, meta: Meta, ch: list[Any]) -> str:
        return str(ch[0])

    def tls_decl(self, meta: Meta, ch: list[Any]) -> s.Global:
        """`tls var hits: u64`, `tls var buf: [u8; 64]`: one per thread, in .tbss, zeros at the start
        of each thread (#192)."""
        name, kind, align_tok = ch
        g = self.global_decl(meta, [None, Token("GKIND", "global"), name, kind, align_tok, None, None])
        return dataclasses.replace(g, tls=True)

    def _global(self, meta: Meta, gkind: Token, name: Token, kind: str | None, init: Any) -> s.Global:
        const = str(gkind) == "const"
        line = meta.line
        if isinstance(init, str) and not isinstance(init, _ConstName):  # a string: bytes, then a 0 (#865)
            data = init.encode()
            return s.Global(str(name), "u8", len(data) + 1, (*data, 0), const, line, text=init)
        values: tuple[int | float, ...] = init if isinstance(init, tuple) else (() if init is None else (init,))
        if kind is None:
            if init is None or isinstance(init, tuple):
                raise ParseError(f"'{name}': précise le type (`{gkind} {name}: [u32; 4] = [...]`)", line, meta.column)
            kind = "f64" if isinstance(init, float) else "u64"
        if kind == "f32" or kind.startswith("[f32;"):
            for v in values:
                if isinstance(v, float) and (why := s.too_big_for_f32(v)):
                    raise ParseError(f"'{name}': {why}", line, meta.column)
        if isinstance(init, _ConstFill) and not kind.startswith("["):
            raise ParseError(f"'{name}': {init} remplit un tableau ; ici {kind}", line, meta.column)
        if kind.startswith("["):
            elem, count = kind[1:-1].split("; ")
            if not count.isdigit():  # a constant: comptime gives the count
                return s.Global(str(name), elem, len(values), values, const, line, size=count)
            n = int(count)
            if values and len(values) != n and not isinstance(init, _ConstFill):
                raise ParseError(f"'{name}': {len(values)} valeur(s) pour {n} éléments", line, meta.column)
            return s.Global(str(name), elem, n, values, const, line)
        if const and init is None:
            raise ParseError(f"const {name}: une valeur est nécessaire", line, meta.column)
        return s.Global(str(name), str(kind), None, values, const, line)

    def fn_kind(self, meta: Meta, ch: list[Any]) -> str:
        *params, ret = ch
        kinds = [str(p) for p in params if p is not None]
        return f"fn({','.join(kinds)})" + (f"->{ret}" if ret is not None else "")

    def range_kind(self, meta: Meta, ch: list[Any]) -> str:
        base, lo, _, hi = ch
        if str(base) != "index":
            msg = f"'{base}<{lo}..{hi}>' : seul index<lo..hi> prend une plage"
            raise ParseError(msg, meta.line, meta.column)
        return f"index<{lo}..{hi}>"

    def ptr_kind(self, meta: Meta, ch: list[Any]) -> str:
        base, elem = ch
        if str(base) not in (
            "ptr",
            "slice",
            "own",
            "ref",
            "rc",
        ):  # Option<u64>: a generic union, checked by generics.py
            self._generic_uses().append((str(base), meta.line))
        return f"{base}<{elem}>"

    def nullable_kind(self, meta: Meta, ch: list[Any]) -> str:
        base, elem = ch
        if str(base) not in ("ptr", "own", "rc"):  # ?rc<Node>: a field, the end of a list (rcs.py, #99)
            msg = f"'?{base}<{elem}>' : seuls ?ptr<T> (#82), ?own<T> (#660) et ?rc<T> (#99) peuvent être nuls"
            raise ParseError(msg, meta.line, meta.column)
        return f"?{base}<{elem}>"

    def sstack_kind(self, meta: Meta, ch: list[Any]) -> str:
        base, elem, where = ch
        if str(base) not in ("ptr", "slice"):
            msg = f"'{base}<{elem} in {where}>' : seuls ptr<T in R> et slice<T in R> (#372, #78)"
            raise ParseError(msg, meta.line, meta.column)
        return f"{base}<{elem} in {where}>"

    def _generic_uses(self) -> list[tuple[str, int]]:
        if not hasattr(self, "generic_uses"):
            self.generic_uses: list[tuple[str, int]] = []
        return self.generic_uses

    def range_index(self, meta: Meta, ch: list[Any]) -> s.Range:
        head, lo, hi = ch
        return s.Range(str(head)[:-1], lo, hi)

    def index(self, meta: Meta, ch: list[Any]) -> s.Expr:
        head, idx, field, *links = ch
        e: s.Expr = s.Index(str(head)[:-1], idx, str(field) if field is not None else None)
        for j, f in links:
            e = s.Chained(e, j, f)
        return e

    def link(self, meta: Meta, ch: list[Any]) -> tuple[s.Expr, str | None]:
        return ch[0], (str(ch[1]) if ch[1] is not None else None)

    def ref(self, meta: Meta, ch: list[Any]) -> s.Ref:
        return s.Ref(ch[0])

    def ptr_type(self, meta: Meta, ch: list[Token]) -> s.Name:
        _balanced(str(ch[0]), meta)
        self._uses_in(str(ch[0]), meta)
        return s.Name(str(ch[0]))  # only meaningful for size_of / align_of (exprs.fold_sizes)

    def ptr_cast(self, meta: Meta, ch: list[Any]) -> s.Convert:
        head, arg = ch
        kind = str(head)[:-1]  # `ptr<f32>(` -> ptr<f32>
        if "fn(" in kind:  # written as fn_kind writes it: `ptr<fn(u64,ptr<W>)>`
            kind = kind.replace(", ", ",").replace(" -> ", "->")
        _balanced(kind, meta)
        self._uses_in(kind, meta)
        return s.Convert(kind, arg)

    def _uses_in(self, kind: str, meta: Meta) -> None:
        """`ptr<Vec<u64>>`, one token: Vec is a generic use, checked by generics.py."""
        for base in re.findall(r"([A-Za-z_][A-Za-z0-9_]*)<", kind):
            if base not in ("ptr", "slice", "own", "ref"):
                self._generic_uses().append((base, meta.line))

    def call(self, meta: Meta, ch: list[Any]) -> s.Expr:
        """A built-in (hsum(v), max(a, b)) or a call to a function of the program."""
        name, *args = ch
        args = [a for a in args if a is not None]
        if str(name) == "select" and len(args) == 3 and not isinstance(args[0], s.Closure):
            test = args.pop(0)  # a comparison, or a bool: b != 0
            if not isinstance(test, s.BinOp) or test.op not in s.COMPARISONS:
                test = s.BinOp("!=", test, s.Imm(0))
            return s.BinOp("select", test, s.BinOp("pick", *args))
        if str(name) == "masked" and len(args) == 2 and isinstance(args[0], (s.Index, s.Chained)):
            if not isinstance(args[1], s.Name):
                raise ParseError(f"masked(a[i], on) : on est une variable, pas {args[1]}", meta.line, meta.column)
            return s.Masked(args[0], args[1].ident)
        if (c := next((a for a in args if isinstance(a, s.BinOp) and a.op in s.COMPARISONS), None)) is not None:
            raise ParseError(
                f"{name}(... {c} ...) : une comparaison en argument s'écrit dans select(c, x, y) seulement ; "
                f"ailleurs, la ranger avant (var b: bool = {c})",
                meta.line,
                meta.column,
            )
        if str(name) == "fma" and len(args) == 3:  # #631: a * b + c, one rounding, on both targets
            return s.BinOp("fma", s.BinOp("*", args[0], args[1]), args[2])
        if str(name) in BUILTINS:
            if len(args) != 1:
                raise ParseError(f"'{name}' prend un argument", meta.line, meta.column)
            return s.Call(str(name), args[0])
        if str(name) in CONVERSIONS:
            if len(args) != 1:
                raise ParseError(f"'{name}(x)' prend un argument (conversion)", meta.line, meta.column)
            return s.Convert(str(name), args[0])
        if (arity := s.ATOMICS.get(str(name))) is not None:
            order = "local" if str(name) in s.RC_OPS else "seq_cst"
            if len(args) == arity + 1 and isinstance(args[-1], s.Name) and args[-1].ident in s.WORDS:
                order = args.pop().ident  # atomic_store(c[i], v, release)
                if order not in s.ORDERS_OF[str(name)]:
                    allowed = ", ".join(s.ORDERS_OF[str(name)])
                    raise ParseError(f"'{name}' : ordre {order} impossible ({allowed})", meta.line, meta.column)
            if len(args) != arity:
                more = " (+ un ordre : relaxed, acquire, release, seq_cst)" if arity else ""
                raise ParseError(f"'{name}' prend {arity} argument(s){more}", meta.line, meta.column)
            return s.Atomic(str(name), tuple(args), order)
        if str(name) in s.FUNCTIONS and len(args) != 3:  # max(T, a, n): a function (std.reduce)
            if len(args) != 2:
                raise ParseError(f"'{name}(a, b)' prend deux arguments", meta.line, meta.column)
            return s.BinOp(str(name), args[0], args[1])
        return s.FnCall(str(name), tuple(args))

    def truth(self, meta: Meta, ch: list[Any]) -> s.Cond:
        return s.Cond(ch[0], "!=", s.Imm(0), meta.line)

    def compare(self, meta: Meta, ch: list[Any]) -> s.BinOp:
        lhs, op, rhs = ch
        return s.BinOp(str(op), lhs, rhs)

    def param(self, meta: Meta, ch: list[Token | None]) -> s.Param:
        name, mut, kind, pin, align, noalias, copy, check, layout = ch
        length, written = None, str(kind)
        if (m := _REFINED_SLICE.fullmatch(written)) is not None:  # a: slice<f32, n> (refine.py)
            written, length = f"slice<{m.group(1)}>", m.group(2)
        return s.Param(
            str(name), written, meta.line, str(pin) if pin is not None else None,
            _int(align) if align is not None else None, noalias is not None, copy is not None,
            check is not None, layout, mut=mut is not None, length=length,
        )  # fmt: skip

    def refined_param(self, meta: Meta, ch: list[Any]) -> s.Param:
        from cpu_lang import refine  # noqa: PLC0415

        name, kind, pred = ch
        conds = _refinement(f"{name}:", pred, meta)
        if not any(str(name) in {n.removesuffix(".len") for n in refine.names(c)} for c in conds):  # p.len: #696
            raise ParseError(f"{name}: {{ {pred} }} : la condition ne parle pas de {name}", meta.line, meta.column)
        return s.Param(str(name), str(kind) if kind is not None else "u64", meta.line, where=tuple(conds))

    def refined_var(self, meta: Meta, ch: list[Any]) -> s.VarDecl:
        from cpu_lang import refine  # noqa: PLC0415

        name, kind, pred, init = ch
        conds = _refinement(f"var {name}:", pred, meta)
        if not any(str(name) in refine.names(c) for c in conds):
            raise ParseError(f"var {name}: {{ {pred} }} : la condition ne parle pas de {name}", meta.line, meta.column)
        if isinstance(init, s.Atomic):
            raise ParseError(f"var {name}: {{ {pred} }} = {init} : range-le d'abord", meta.line, meta.column)
        kind = str(kind) if kind is not None else "u64"
        return s.VarDecl(str(name), kind, meta.line, None, init, where=tuple(conds))

    def closure(self, meta: Meta, ch: list[Any]) -> s.Closure:
        *names, captured, body = ch
        if len(set(map(str, names))) != len(names):
            raise ParseError(f"|{', '.join(map(str, names))}| : un paramètre nommé deux fois", meta.line, meta.column)
        captures = tuple(c.strip() for c in str(captured).strip("[] \t").split(",")) if captured else ()
        if len(set(captures)) != len(captures):
            raise ParseError(f"[{', '.join(captures)}] : une capture nommée deux fois", meta.line, meta.column)
        if set(captures) & set(map(str, names)):
            raise ParseError(f"[{', '.join(captures)}] : un paramètre de la closure n'est pas capturé", meta.line,
                             meta.column)  # fmt: skip
        return s.Closure(tuple(str(n) for n in names), body, meta.line, captures)

    def type_param(self, meta: Meta, ch: list[Token]) -> s.Param:
        name, kind = ch  # `comptime T: type`, or `comptime T: Shape` (an interface: checked by generics.py)
        return s.Param(str(name), str(kind), meta.line, generic=True)

    def interface_decl(self, meta: Meta, ch: list[Any]) -> s.Interface:
        name, given, *methods = ch
        params, numbers = given if given is not None else ((), ())
        if numbers:
            raise ParseError(f"interface {name} : comptime {numbers[0][0]}: {numbers[0][1]} : le paramètre d'une "
                             "interface est un type", meta.line, meta.column)  # fmt: skip
        return s.Interface(str(name), tuple(methods), meta.line, params)

    def iface_fn(self, meta: Meta, ch: list[Any]) -> s.Method:
        name, *rest = ch
        ret = rest.pop() if rest and isinstance(rest[-1], _RetType) else None
        if ret is not None and ret.where:
            what = f"{name} -> {ret.name}: {{ ... }}"
            raise ParseError(f"{what} : un résultat raffiné se prouve à chaque return, il faut un corps",
                             meta.line, meta.column)  # fmt: skip
        params = tuple(p for p in rest if p is not None)
        return s.Method(str(name), params, ret.kind if ret is not None else None, meta.line)

    def impl_decl(self, meta: Meta, ch: list[Any]) -> s.Impl:
        given = tuple(c for c in ch if isinstance(c, s.Param))
        interface, kind, *functions = [c for c in ch if c is not None and not isinstance(c, s.Param)]
        if (plain := next((x for x in given if not x.generic), None)) is not None:
            raise ParseError(f"impl({plain.name}: {plain.kind}) : seulement des paramètres comptime "
                             f"(comptime T: type)", meta.line, meta.column)  # fmt: skip
        return s.Impl(str(interface), str(kind), tuple(functions), meta.line, given)

    def param_layout(self, meta: Meta, ch: list[Token]) -> str:
        return str(ch[0])

    def block(self, meta: Meta, ch: list[s.Stmt | list[s.Stmt]]) -> tuple[s.Stmt, ...]:
        return tuple(x for c in ch for x in (c if isinstance(c, list) else [c]))

    def var_decl(self, meta: Meta, ch: list[Any]) -> s.VarDecl | list[s.Stmt]:
        name, kind, pin, init = ch
        if isinstance(init, s.Atomic):  # var old: u64 = atomic_add(c[i], 1): declared, then received
            decl = s.VarDecl(str(name), str(kind), meta.line, str(pin) if pin is not None else None)
            return [decl, s.Assign(s.Name(str(name)), "", init, meta.line)]
        return s.VarDecl(str(name), str(kind), meta.line, str(pin) if pin is not None else None, init)

    def stack_array(self, meta: Meta, ch: list[Any]) -> list[s.Stmt]:
        """`var buf: [u8; n] on stack @max(N)` (#373): n elements taken on the stack at run time, given
        back at the return. `buf` is a ptr<u8>; `stack_alloc(n, N)` checks n <= N (the trap
        otherwise), moves the stack pointer down and aligns it on 64 bytes; the function keeps its
        frame from rbp (x86-64) or x29 (aarch64), see exprs.stack_alloc and aarch64.stack_alloc."""
        name, elem, count, most = str(ch[0]), str(ch[1]), ch[2], ch[3]
        if not isinstance(most, (s.Imm, s.Name)):
            raise ParseError(f"@max({most}) : une constante, le nombre d'éléments au plus", meta.line, meta.column)
        out: list[s.Stmt] = [s.VarDecl(name, f"ptr<{elem}>", meta.line)]
        if not isinstance(count, (s.Imm, s.Name)):  # a variable for it: stack_alloc takes names
            n = f"_stack_{name}"
            out.append(s.VarDecl(n, "u64", meta.line, None, count))
            count = s.Name(n)
        out.append(s.Assign(s.Name(name), "", s.Atomic("stack_alloc", (count, most)), meta.line))
        return out

    def assign(self, meta: Meta, ch: list[Any]) -> s.Assign:
        return s.Assign(ch[0], "", ch[1], meta.line)

    def aug_assign(self, meta: Meta, ch: list[Any]) -> s.Assign:
        target, op, value = ch
        return s.Assign(target, str(op)[:-1], value, meta.line)

    def _binop(self, ch: list[Any], op: str | None = None) -> s.BinOp:
        if op is None:
            lhs, tok, rhs = ch
            return s.BinOp(str(tok), lhs, rhs)
        lhs, rhs = ch
        return s.BinOp(op, lhs, rhs)

    def binop_or(self, meta: Meta, ch: list[Any]) -> s.BinOp:
        return self._binop(ch, "|")

    def binop_xor(self, meta: Meta, ch: list[Any]) -> s.BinOp:
        return self._binop(ch, "^")

    def binop_and(self, meta: Meta, ch: list[Any]) -> s.BinOp:
        return self._binop(ch, "&")

    def binop_shift(self, meta: Meta, ch: list[Any]) -> s.BinOp:
        return self._binop(ch)

    def binop_add(self, meta: Meta, ch: list[Any]) -> s.BinOp:
        return self._binop(ch)

    def binop_mul(self, meta: Meta, ch: list[Any]) -> s.BinOp:
        return self._binop(ch, "*")

    def instr(self, meta: Meta, ch: list[Any]) -> s.Instr:
        mnemonic, *ops = ch
        return s.Instr(str(mnemonic).lower(), tuple(o for o in ops if o is not None), meta.line)

    def inline_instr(self, meta: Meta, ch: list[Any]) -> s.Instr:
        return self.instr(meta, ch)

    def loop(self, meta: Meta, ch: list[Any]) -> s.Loop:
        *expects, body, cond = ch
        return s.Loop(body, cond, (*expects, *_branch_expects(body)), meta.line)

    def expect(self, meta: Meta, ch: list[Token]) -> s.Expect:
        core, metric, arg, op, value, per = ch
        uarch = str(core) if core is not None else ""
        of = str(arg) if arg is not None else ""
        by = str(per) if per is not None else ""
        if value.type == "NAME":
            return s.Expect(str(metric), str(op), 0.0, meta.line, word=str(value), uarch=uarch, arg=of, per=by)
        return s.Expect(str(metric), str(op), float(value), meta.line, uarch=uarch, arg=of, per=by)

    def expect_flag(self, meta: Meta, ch: list[Token]) -> s.Expect:
        """@expect(own_lines): a property, without a comparison (op "")."""
        return s.Expect(str(ch[0]), "", 0.0, meta.line)

    def expect_publishes(self, meta: Meta, ch: list[Token]) -> s.Expect:
        """@expect(publishes(data before flag)): the two pointers in word ("data,flag")."""
        return s.Expect("publishes", "", 0.0, meta.line, word=f"{ch[0]},{ch[1]}")

    def expect_in_register(self, meta: Meta, ch: list[Token]) -> s.Expect:
        """@expect(in_register(pc, base)): the names in word ("pc,base")."""
        return s.Expect("in_register", "", 0.0, meta.line, word=",".join(str(t) for t in ch))

    def carries(self, meta: Meta, ch: list[Token]) -> s.Expect:
        """@carries(i, acc): an Expect checked like the others (metric `carries`, the names in word)."""
        return s.Expect("carries", "==", 0.0, meta.line, word=",".join(str(t) for t in ch))

    def cond(self, meta: Meta, ch: list[Any]) -> s.Cond:
        signed = bool(ch) and isinstance(ch[0], Token) and ch[0].type == "SIGNED"
        lhs, op, rhs = ch[1:] if signed else ch
        return s.Cond(lhs, str(op), rhs, meta.line, signed)

    def schedule(self, meta: Meta, ch: list[Any]) -> s.Schedule:
        expects = tuple(c for c in ch if isinstance(c, s.Expect))
        name, function, *args = ch[len(expects) :]
        only = args.pop().names if args and isinstance(args[-1], _VariantFor) else ()
        return s.Schedule(str(name), str(function), tuple(a for a in args if a is not None), expects, meta.line, only)

    def sched_arg(self, meta: Meta, ch: list[Token]) -> tuple[str, int | str | float]:
        if ch[1].type == "FLOAT":
            return str(ch[0]), self._finite(meta, ch[1])
        return str(ch[0]), _int(ch[1]) if ch[1].type == "INT" else str(ch[1])

    def sched_neg(self, meta: Meta, ch: list[Token]) -> tuple[str, float]:
        return str(ch[0]), -self._finite(meta, ch[1])

    def src_range(self, meta: Meta, ch: list[Any]) -> tuple[Any, Any]:
        return ch[0], ch[1]

    def src_each(self, meta: Meta, ch: list[Token]) -> s.Iter:
        return s.Iter("each", (str(ch[0]),), ())

    def src_call(self, meta: Meta, ch: list[Token]) -> s.Iter:
        kind, *seqs = (str(c) for c in ch)
        if kind in REFUSED:
            raise ParseError(f"{kind}(...) {REFUSED[kind]}", meta.line, meta.column)
        if kind not in ITERATORS:
            raise ParseError(f"{kind}(...) : un itérateur ({', '.join(ITERATORS)})", meta.line, meta.column)
        return s.Iter(kind, tuple(seqs), ())

    def src_chunks(self, meta: Meta, ch: list[Token]) -> s.Iter:
        kind, k, *seqs = ch
        if str(kind) != "chunks":
            raise ParseError(f"{kind}<{k}>(...) : seul chunks prend une taille", meta.line, meta.column)
        return s.Iter("chunks", tuple(str(x) for x in seqs), (), k=_int(k))

    def iter_filter(self, meta: Meta, ch: list[Any]) -> _Filter:
        lhs, op, rhs = ch
        return _Filter(s.BinOp(str(op), lhs, rhs))

    @staticmethod
    def _filtered(it: s.Iter | None, rest: list[Any], meta: Meta) -> tuple[s.Iter | None, list[Any]]:
        """The filter after the iterator, if any, moved into it."""
        if not rest or not isinstance(rest[0], _Filter):
            return it, rest
        if it is None:
            raise ParseError("un filtre porte sur un itérateur (x in a if ...), pas sur lo..hi", meta.line, meta.column)
        return dataclasses.replace(it, when=rest[0].when), rest[1:]

    def bind_tuple(self, meta: Meta, ch: list[s.Expr]) -> tuple[s.Expr, ...]:
        return tuple(ch)

    def _source(self, raw: Any, src: Any, meta: Meta) -> tuple[str, Any, Any, s.Iter | None]:
        """(index, lo, hi, None) for `i in lo..hi`; ("", 0, 0, iterator) for the others."""
        binds: list[tuple[str, bool]] = []
        for b in raw if isinstance(raw, tuple) else (raw,):
            match b:
                case s.Name(name) if "." not in name:
                    binds.append((name, False))
                case s.Ref(s.Name(name)) if "." not in name:
                    binds.append((name, True))
                case _:
                    raise ParseError(f"'{b}' : un nom (x) ou une place (&o) avant `in`", meta.line, meta.column)
        if isinstance(src, tuple):
            if len(binds) != 1 or binds[0][1]:
                raise ParseError("i in lo..hi : un seul indice, une valeur", meta.line, meta.column)
            return binds[0][0], src[0], src[1], None
        it = dataclasses.replace(src, binds=tuple(binds))
        want = {"each": 1, "enumerate": 2, "rev": 1}.get(it.kind, len(it.seqs))
        if len(binds) != want:
            raise ParseError(f"{it} : {want} nom(s) attendu(s)", meta.line, meta.column)
        if it.kind == "rev" and len(it.seqs) != 1:
            raise ParseError(f"{it} : rev d'une tranche", meta.line, meta.column)
        if it.kind == "enumerate" and (binds[0][1] or len(it.seqs) != 1):
            raise ParseError(f"{it} : enumerate(a) donne (i, x), l'indice est une valeur", meta.line, meta.column)
        if it.kind.startswith("zip") and len(it.seqs) < 2:
            raise ParseError(f"{it} : zip de deux tranches ou plus", meta.line, meta.column)
        return "", s.Imm(0), s.Imm(0), it

    def red_core(self, meta: Meta, ch: list[Any]) -> s.Reduction:
        target, kind, binds, src, *rest = ch
        var, lo, hi, it = self._source(binds, src, meta)
        it, rest = self._filtered(it, rest, meta)
        body = rest.pop() if rest and not isinstance(rest[-1], tuple) else None
        opts = rest
        if body is None and str(kind) == "compact" and it is not None and len(it.binds) == 1:
            body = s.Name(it.binds[0][0])  # compact(x in a if ..., into = out): the element itself
        if body is None:  # count(x in a if x > 0): the filter is what is counted
            if str(kind) != "count" or it is None or it.when is None:
                raise ParseError(f"{kind}(...) : il manque le corps (ce qui est réduit)", meta.line, meta.column)
            body, it = it.when, dataclasses.replace(it, when=None)
        if it is not None and any(place for _, place in it.binds):
            raise ParseError(f"{kind}({it}) : une réduction lit les éléments, pas de &", meta.line, meta.column)
        if str(kind) not in (*REDUCTIONS, *ITERATOR_ONLY):
            raise ParseError(
                f"réduction inconnue '{kind}' ({', '.join((*REDUCTIONS, *ITERATOR_ONLY))})",
                kind.line or meta.line,
                kind.column or 0,
            )
        if str(kind) in ITERATOR_ONLY and it is None:
            raise ParseError(f"{kind} porte sur un itérateur (x in a), pas sur lo..hi", meta.line, meta.column)
        if not isinstance(target, s.Name):
            raise ParseError(f"{kind}: le résultat doit être une variable", meta.line, meta.column)
        tests = str(kind) in ("count", *SEARCHES)
        predicate = tests and isinstance(body, s.FnCall)  # p(x), p a closure: its comparison (generics.py checks)
        if not predicate and tests != (isinstance(body, s.BinOp) and body.op in s.COMPARISONS):
            what = f"{kind} teste une comparaison (x == c, a[i] > b[i])" if tests else f"{kind}: pas de comparaison"
            raise ParseError(what, meta.line, meta.column)
        return s.Reduction(target.ident, var, lo, hi, tuple(opts), body, meta.line, kind=str(kind), source=it)

    def red_opt(self, meta: Meta, ch: list[Token]) -> tuple[str, int | str]:
        name, value = ch
        return str(name), _int(value) if value.type == "INT" else str(value)

    def reduction(self, meta: Meta, ch: list[s.Reduction]) -> s.Reduction:
        return ch[0]

    def expected_reduction(self, meta: Meta, ch: list[Any]) -> s.Reduction:
        *expects, red = ch
        assert isinstance(red, s.Reduction)
        return dataclasses.replace(red, expects=tuple(expects))

    def for_each(self, meta: Meta, ch: list[Any]) -> s.ForEach:
        k = 0
        while isinstance(ch[k], s.Expect):
            k += 1
        binds, src, *opts, body = ch[k:]
        var, lo, hi, it = self._source(binds, src, meta)
        it, opts = self._filtered(it, opts, meta)
        line = ch[k - 1].line + 1 if k else meta.line  # the `for` line, after its @expect lines
        return s.ForEach(var, lo, hi, tuple(opts), body, line, tuple(ch[:k]), source=it)

    def comptime_for(self, meta: Meta, ch: list[Any]) -> s.ComptimeFor:
        var, lo, hi, step, body = ch
        return s.ComptimeFor(str(var), lo, hi, body, meta.line, step if step is not None else s.Imm(1))

    def comptime_list(self, meta: Meta, ch: list[Any]) -> s.ComptimeFor:
        head, *items, body = ch
        names = head if isinstance(head, tuple) else (str(head),)
        if len(set(names)) != len(names):
            raise ParseError(f"comptime for ({', '.join(names)}) : un nom répété", meta.line, meta.column)
        rows = tuple(item if isinstance(item, tuple) else (item,) for item in items)
        if bad := next((r for r in rows if len(r) != len(names)), None):
            raise ParseError(
                f"comptime for ({', '.join(names)}) : ({', '.join(map(str, bad))}) a {len(bad)} valeurs, "
                f"pour {len(names)} noms", meta.line, meta.column)  # fmt: skip
        return s.ComptimeFor(names[0], s.Imm(0), s.Imm(len(rows)), body, meta.line, others=names[1:], items=rows)

    def comptime_fields(self, meta: Meta, ch: list[Any]) -> s.ComptimeFor:
        var, over, body = ch
        if not isinstance(over, s.FnCall) or over.fn != "fields" or len(over.args) != 1:
            raise ParseError(f"comptime for {var} in {over} : un intervalle (0..n), une liste ([1, 5]) ou fields(P)",
                             meta.line, meta.column)  # fmt: skip
        return s.ComptimeFor(str(var), s.Imm(0), s.Imm(0), body, meta.line, of=str(over.args[0]))

    def field_kind(self, meta: Meta, ch: list[Token]) -> str:
        return f"type_of({ch[0]})"

    def field_place(self, meta: Meta, ch: list[Any]) -> s.FnCall:
        name, *args = ch
        args = [a for a in args if a is not None]
        if str(name) != "field" or len(args) != 2:
            raise ParseError(f"{name}({', '.join(map(str, args))}) : un appel n'est pas une place, on n'y écrit pas "
                             "(sauf field(p, f), f un champ)", meta.line, meta.column)  # fmt: skip
        return s.FnCall("field", tuple(args))

    def cnames(self, meta: Meta, ch: list[Token]) -> tuple[str, ...]:
        return tuple(str(t) for t in ch)

    def ctuple(self, meta: Meta, ch: list[s.Expr]) -> tuple[s.Expr, ...]:
        return tuple(ch)

    def comptime_let(self, meta: Meta, ch: list[Token]) -> s.ComptimeLet:
        name, kind, e = ch
        if kind is None and _real(e):
            raise ParseError(
                f"comptime {name} = {e} : écris le type d'un flottant, comptime {name}: f32 ou f64 = {e}",
                meta.line, meta.column)  # fmt: skip
        if kind is not None:
            return s.ComptimeLet(str(name), e.value if isinstance(e, s.Imm) else e, meta.line, str(kind))
        value = e.value if isinstance(e, s.Imm) else e.ident if isinstance(e, s.Name) else e
        return s.ComptimeLet(str(name), value, meta.line)

    def label(self, meta: Meta, ch: list[Token]) -> s.Label:
        return s.Label(str(ch[0]), meta.line)

    def copy_stmt(self, meta: Meta, ch: list[Any]) -> s.Assign:
        assign = ch[0]
        assert isinstance(assign, s.Assign)
        if assign.op:
            raise ParseError(f"@copy : une affectation simple `p[i] = q[j]` (ici '{assign}')", meta.line, meta.column)
        return dataclasses.replace(assign, op="copy")

    def profiled_instr(self, meta: Meta, ch: list[Any]) -> s.Instr:
        profile, instr = ch
        if profile.expects or not profile.declared:
            raise ParseError("@branch devant une instruction : taken ou pattern, sans contrat", meta.line, meta.column)
        return s.Instr(instr.mnemonic, instr.operands, instr.line, profile)

    def name(self, meta: Meta, ch: list[Token]) -> s.Name:
        return s.Name(str(ch[0]))

    def imm(self, meta: Meta, ch: list[Token]) -> s.Imm:
        return s.Imm(_int(ch[0]))

    def neg_imm(self, meta: Meta, ch: list[Token]) -> s.Imm:
        return s.Imm(-_int(ch[0]))

    def scaled(self, meta: Meta, ch: list[Token]) -> s.MemTerm:
        return s.MemTerm(str(ch[0]), scale=_int(ch[1]))

    def mname(self, meta: Meta, ch: list[Token]) -> s.MemTerm:
        return s.MemTerm(str(ch[0]))

    def mint(self, meta: Meta, ch: list[Token]) -> s.MemTerm:
        return s.MemTerm(None, disp=_int(ch[0]))

    def mem(self, meta: Meta, ch: list[Any]) -> s.Mem:
        size, rest = ch[0], ch[1:]
        terms: list[s.MemTerm] = [rest[0]]
        for op, term in zip(rest[1::2], rest[2::2], strict=True):
            if str(op) == "-":
                if term.name is not None:
                    raise ParseError("un registre ne peut pas être soustrait", meta.line, meta.column)
                terms.append(s.MemTerm(None, disp=-term.disp))
            else:
                terms.append(term)
        return s.Mem(tuple(terms), str(size) if size is not None else None)


def _first_assert(node: object) -> int | None:
    if isinstance(node, s.Assert):
        return node.line
    children: Iterable[object] = ()
    if isinstance(node, (tuple, list)):
        children = node
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        children = (getattr(node, f.name) for f in dataclasses.fields(node))
    return next((line for c in children if (line := _first_assert(c)) is not None), None)


def _tail_to(node: object, name: str) -> bool:
    """A `return tail name(...)` somewhere in the body."""
    if isinstance(node, s.Return):
        return isinstance(node.value, s.FnCall) and node.value.mode == "tail" and node.value.fn == name
    if isinstance(node, (tuple, list)):
        return any(_tail_to(x, name) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_tail_to(getattr(node, f.name), name) for f in dataclasses.fields(node))
    return False


def _told(
    out: list[s.Stmt], cell: s.Expr, body: tuple[s.Stmt, ...], spins: Any, *, line: int, end: int
) -> list[s.Stmt]:
    """A lock section told to Helgrind and DRD (#92): cl_hg(acquired) before its first statement,
    cl_hg(released) after its last. The lock is a cas and a store to them; told, they check what
    it guards, and Helgrind the order locks are taken in. Its own words (atomics, the waiting
    loads) are not checked: said before it is taken. A section run again (@seq(read)) is not a
    lock to them: left as it is."""
    at = [k for k, st in enumerate(out) if any(st is b for b in body)]
    if not at:
        return out
    first, last = at[0], at[-1]
    reads = spins is not None and "read" in spins  # (read, None), (seq, read): a reader
    addr = s.Convert("u64", s.Ref(cell))

    own = [(addr, 16 if spins is not None and spins[0] == "ticket" else 8)]  # @ticket: two words
    if spins is not None and spins[0] == "mcs":  # its node: the next one, the waiting flag
        own.append((s.Convert("u64", spins[1]), 16))
    untracked = [x for a, n in own for x in races.unchecked(a, n, line)]
    name = races.lock_name(cell)
    take = races.tell(races.HG_ACQUIRED, name, s.Imm(0 if reads else 1), line)
    give = races.tell(races.HG_RELEASED, name, s.Imm(0), end)
    return [*untracked, *out[:first], take, *out[first : last + 1], give, *out[last + 1 :]]


_ONE_LINE = re.compile(r"^(\s*)unsafe \{ (.+?) \}(\s*(?://.*)?)$")


def _unsafe_lines(source: str) -> tuple[str, list[tuple[int, int]]]:
    """`unsafe { stmt }` alone on its line (#696, step 3): `stmt`, its line an unsafe block. Any statement
    fits, and no line moves: the std moves to unsafe without shifting the lines cited in the assembly."""
    lines = source.split("\n")
    blocks: list[tuple[int, int]] = []
    for i, line in enumerate(lines):
        if "unsafe {" in line and (m := _ONE_LINE.match(line)) and not m.group(2).endswith("{"):
            lines[i] = m.group(1) + m.group(2) + m.group(3)
            blocks.append((i + 1, i + 1))
    return "\n".join(lines), blocks


def parse(
    source: str,
    *,
    expand: bool = True,
    base: Path | None = None,
    overflow_check: bool = False,
    races: bool = False,
    bounds_check: bool = False,
    unchecked: frozenset[str] = frozenset(),
    imports: bool = True,
    _seen: tuple[Path, ...] = (),
    _loaded: dict[Path, s.Module] | None = None,
) -> s.Module:
    """Source -> syntax tree; with `expand`, comptime and schedules are expanded (see comptime.py).

    `import` statements are resolved from `base` (the directory of the file), then the library.
    `overflow_check` (--overflow-check): every function of the file is @overflow(check), as if
    written so; `@overflow(wrap)` and `overflow(wrap) { }` still wrap. Imported ones keep theirs.
    `races` (cpu-lang test --helgrind / --drd): each lock section of the file told to valgrind.
    Without `imports`, the file's own code only (subset.py checks it)."""
    source, one_line = _unsafe_lines(source)
    try:
        tree = _parser().parse(source + "\n")
    except UnexpectedInput as e:
        import re  # noqa: PLC0415

        pos = e.pos_in_stream or 0
        at = re.match(r"[A-Za-z_][A-Za-z0-9_]*", source[pos:])
        token = str(getattr(e, "token", "")).strip() or (at.group(0) if at else "")
        hint = f" : '{token}' est un mot réservé, choisis un autre nom" if token in reserved_words() else ""
        raise ParseError(f"syntaxe invalide près de {e.get_context(source).strip()!r}{hint}", e.line, e.column) from e
    try:
        syntax = _ToSyntax()
        syntax.races = races
        syntax.__dict__["unsafe"] = list(one_line)
        module = scopes.scoped(syntax.transform(tree))
    except VisitError as e:
        if isinstance(e.orig_exc, ParseError):
            raise e.orig_exc from None
        raise
    if overflow_check:
        module = checked(module)
    if bounds_check:
        module = bounded(module, unchecked)
    if module.imports and imports:
        from cpu_lang import modules  # noqa: PLC0415  (modules imports this module)

        try:
            module = modules.resolve(module, base, _seen=_seen, _loaded=_loaded)
        except modules.ModuleError as e:
            raise ParseError(str(e), e.line, 1) from None
        _resolve_const_names(module, imported=True)
        _size_fields(module, _integers(module), strict=True)
    if not expand:
        return module
    return expand_module(module)


def with_mode(body: tuple[s.Stmt, ...], mode: str, line: int) -> tuple[s.Stmt, ...]:
    """The body in overflow `mode` from its start: after its leading comptime constants, which
    a schedule looks for there."""
    return _from_start(body, s.OverflowMode(mode, line))


def _from_start(body: tuple[s.Stmt, ...], mark: s.Stmt) -> tuple[s.Stmt, ...]:
    k = 0
    while k < len(body) and isinstance(body[k], s.ComptimeLet):
        k += 1
    return (*body[:k], mark, *body[k:])


def checked(module: s.Module) -> s.Module:
    """Every function of the module in overflow(check) mode (its own @overflow comes after)."""
    functions = [
        f if f.extern else dataclasses.replace(f, body=with_mode(f.body, "check", f.line)) for f in module.functions
    ]
    return dataclasses.replace(module, functions=functions)


def bounded(module: s.Module, unchecked: frozenset[str] = frozenset()) -> s.Module:
    """Every function of the module in bounds(check) mode (its own @bounds comes after), but those
    unchecked names: `cpu-lang check --prove` counts what slices.py proves and would test (#696)."""
    functions = [
        f
        if f.extern or f.name in unchecked
        else dataclasses.replace(f, body=_from_start(f.body, s.BoundsMode("check", f.line)))
        for f in module.functions
    ]
    return dataclasses.replace(module, functions=functions)


def select_variants(module: s.Module, machine: variants.Machine | None = None) -> tuple[s.Module, list[Diagnostic]]:
    """The definitions `machine` compiles (default: the machine the file names), see variants.py."""
    try:
        return variants.select(module, machine)
    except variants.VariantError as e:
        raise ParseError(e.message, e.line, 1) from None


def expand_module(module: s.Module, machine: variants.Machine | None = None) -> s.Module:
    from cpu_lang import (  # noqa: PLC0415  # noqa: PLC0415
        asyncs,
        bindings,
        borrows,
        distinct,
        drops,
        enums,
        evaluate,
        exprs,
        fieldloops,
        generators,
        generics,
        inits,
        memunions,
        narrow,
        nulls,
        owns,
        pointers,
        rcs,
        regions,
        regunions,
        sstacks,
        unsafes,
    )
    from cpu_lang.comptime import ComptimeError, answered, decide, expand, settle  # noqa: PLC0415  (comptime imports this module)

    module, _ = select_variants(module, machine)  # already done by the caller that shows the warnings
    try:
        module = sstacks.check(module)  # ptr<T in sstack>: checked as written, then erased (#372)
        module = drops.derive(module)  # impl Drop deduced for a type given to drop(T, ...) without one (#660)
        module = rcs.lower(module)  # rc<T>: Perceus removes what it can, then an own<T> (#99)
        module = owns.check(module)  # own<T>: consumed once on every path, then a ptr<T> (#77)
        module = nulls.check(module)  # ?ptr<T>: tested before use, then a ptr<T> (#82)
    except (sstacks.SStackError, drops.DropError, rcs.RcError, owns.OwnError, nulls.NullError) as e:
        raise ParseError(str(e), e.line, 1) from None
    try:
        module = regions.check(module)  # ptr<T in ar>: an arena's values dead after its reset (#78), then erased
    except regions.RegionError as e:
        raise ParseError(str(e), e.line, 1) from None
    evaluate.register(module)
    try:
        evaluate.check(module)
        module = fieldloops.expand(module)  # fields(P): before the comptime if, which may ask type_of(f)
        module = decide(module, frozenset(exprs.TYPES))  # comptime if: before any check of the branch not taken
        module = generics.instantiate(module, frozenset(exprs.TYPES))  # first: then only functions
        module = distinct.resolve(module)  # what follows sees only the base types
        pointers.check(module)  # p + k: refused, in bytes or in elements
        module = unsafes.mark(module)  # p[i] on a ptr<T>, ptr<T>(u64): listed, a warning outside unsafe (#696)
        inits.check(module)  # a local array or struct read before written: refused (#81)
        narrow.check(module)  # (x + x) >> 1 in u8: refused when the bits lost are read
        module = enums.resolve(module)  # before the folding: match arms still name their variants
        module = settle(answered(module))  # comptime W = 8 * size_of(T), [u8; N * 2]: known from here on
        module = generators.fuse(module)  # for (x in range(0, n)): the generator's body copied in
        module = asyncs.lower(module)  # async fn: X__poll, a state machine, and its frame (#206)
        module = memunions.rewrite(module)  # Option of a struct: its values, written field by field
        module = regunions.rewrite(module)  # Option, Result in registers: their tags still names
        return expand(borrows.check(module))  # mut: checked on the functions as written, noalias deduced
    except (
        ComptimeError, distinct.DistinctError, generics.GenericError, regunions.RegUnionError,
        borrows.BorrowError, bindings.BindingError, generators.GeneratorError, pointers.PointerError,
        narrow.NarrowError, evaluate.EvaluationError, inits.InitError,
    ) as e:  # fmt: skip
        raise ParseError(str(e), e.line, 1) from None


def _first_line(c: object) -> int:
    """The line of the first comparison of a condition: where its branch is."""
    match c:
        case s.Cond(line=line):
            return line
        case s.Not(inner):
            return _first_line(inner)
        case s.BoolOp(_, lhs, _):
            return _first_line(lhs)
    return 0


def _futex_lock(
    cell: s.Index, spins: s.Expr, body: tuple[s.Stmt, ...], line: int, end: int, *, col: int
) -> list[s.Stmt]:
    """lock(m[i]) @spin(N) { body } (#195): 0 free, 1 taken, 2 taken with someone asleep. A cas
    from 0 to 1; else N tries, each after a pause and a relaxed load that reads 0; else the cell
    set to 2 (a cas loop: there is no exchange) and wait(&m[i], 2) until it was 0. The release:
    atomic_add of -1; if it was 2, the cell to 0 and wake(&m[i], 1) (U. Drepper, Futexes are
    tricky, mutex 3). N is written: no heuristic chooses it."""
    if not isinstance(spins, (s.Imm, s.Name)) or (isinstance(spins, s.Imm) and spins.value < 0):
        raise ParseError(f"lock({cell}) @spin({spins}) : un entier, ou une constante", line, col)
    n = f"lock{line}"
    ok, v, k, c = (s.Name(f"{n}.{x}") for x in ("ok", "v", "k", "c"))

    def cas(expected: s.Expr, new: s.Expr, role: str = "") -> s.Atomic:
        return s.Atomic("cas", (cell, expected, new), "acquire", role)

    load = s.Atomic("atomic_load", (cell,), "relaxed")
    pause = s.Assign(s.Values(()), "", s.Atomic("pause", ()), line)
    retry = s.If(s.Cond(v, "==", s.Imm(0), line), (s.Assign(ok, "", cas(s.Imm(0), s.Imm(1)), line),), (), None, line)
    spin = s.Loop(
        (pause, s.Assign(v, "", load, line), retry, s.Assign(k, "+", s.Imm(1), line)),
        s.BoolOp("&&", s.Cond(ok, "==", s.Imm(0), line), s.Cond(k, "<", spins, line)),
        (), line, role="attente du verrou",
    )  # fmt: skip
    # c = the cell before it was set to 2 (an exchange, by cas): 0 means taken
    swapped = s.Name(f"{n}.s")
    exchange = (
        s.Assign(swapped, "", s.Imm(0), line),
        s.Loop(
            (s.Assign(c, "", load, line), s.Assign(swapped, "", cas(c, s.Imm(2)), line)),
            s.Cond(swapped, "==", s.Imm(0), line), (), line, role="le verrou marqué disputé",
        ),
    )  # fmt: skip
    sleep = s.Loop(
        (s.CallStmt(s.FnCall("wait", (s.Ref(cell), s.Imm(2))), line), *exchange),
        s.Cond(c, "!=", s.Imm(0), line), (), line, role="dort sur le verrou",
    )  # fmt: skip
    # s.Loop is a do-while: each one behind its own test
    slow = s.If(
        s.BoolOp("&&", s.Cond(ok, "==", s.Imm(0), line), s.Cond(s.Imm(0), "<", spins, line)),
        (s.Assign(k, "", s.Imm(0), line), spin), (), None, line,
    )  # fmt: skip
    sleeping = s.If(s.Cond(c, "!=", s.Imm(0), line), (sleep,), (), None, line)
    asleep = s.If(s.Cond(ok, "==", s.Imm(0), line), (*exchange, sleeping), (), None, line)
    # ok to 0 first: sete writes its low byte only, the rest would be read across wait and wake
    take = (s.Assign(ok, "", s.Imm(0), line), s.Assign(ok, "", cas(s.Imm(0), s.Imm(1), "acquire"), line))
    old = s.Name(f"{n}.old")
    give = s.Assign(old, "", s.Atomic("atomic_add", (cell, s.Imm((1 << 64) - 1)), "release", "release"), end)
    woken = s.Name(f"{n}.w")
    wake = s.If(
        s.Cond(old, "!=", s.Imm(1), end),
        (s.Assign(s.Values(()), "", s.Atomic("atomic_store", (cell, s.Imm(0)), "release"), end),
         s.Assign(woken, "", s.FnCall("wake", (s.Ref(cell), s.Imm(1))), end)),
        (), None, end,
    )  # fmt: skip
    kinds = ((ok, "bool"), (v, "u64"), (k, "u64"), (c, "u64"), (swapped, "bool"), (old, "u64"), (woken, "u64"))
    decls = [s.VarDecl(x.ident, kind, line) for x, kind in kinds]
    return [*decls, *take, slow, asleep, *body, give, wake]


def _store(cell: s.Index, v: s.Expr, order: str, line: int, role: str = "") -> s.Assign:
    return s.Assign(s.Values(()), "", s.Atomic("atomic_store", (cell, v), order, role), line)


def _spin_until(v: s.Name, load: s.Atomic, cond: s.CondExpr, line: int, role: str) -> s.If:
    """while (cond) { pause() ; v = load }: s.Loop is a do-while, so behind its own test."""
    pause = s.Assign(s.Values(()), "", s.Atomic("pause", ()), line)
    return s.If(cond, (s.Loop((pause, s.Assign(v, "", load, line)), cond, (), line, role=role),), (), None, line)


def _ticket_lock(cell: s.Index, body: tuple[s.Stmt, ...], line: int, end: int) -> list[s.Stmt]:
    """lock(m[i]) @ticket { body } (#196): two words, m[i] the next ticket, m[i + 1] the one served.
    my = atomic_add(m[i], 1) (lock xadd, ldadd), then wait with pause() until an acquire load of
    m[i + 1] reads my ; the release: atomic_store(m[i + 1], my + 1, release). Fair: served in the
    order of the tickets. Each release sends the line to every waiter (they all read it)."""
    n = f"lock{line}"
    my, cur, nxt = (s.Name(f"{n}.{x}") for x in ("my", "cur", "next"))
    served = dataclasses.replace(cell, index=s.BinOp("+", cell.index, s.Imm(1)))
    load = s.Atomic("atomic_load", (served,), "acquire")
    take = s.Assign(my, "", s.Atomic("atomic_add", (cell, s.Imm(1)), "relaxed", "acquire"), line)
    wait = _spin_until(cur, load, s.Cond(cur, "!=", my, line), line, "attente de son ticket")
    give = (s.Assign(nxt, "", s.BinOp("+", my, s.Imm(1)), end), _store(served, nxt, "release", end, "release"))
    decls = [s.VarDecl(x.ident, "u64", line) for x in (my, cur, nxt)]
    return [*decls, take, s.Assign(cur, "", load, line), wait, *body, *give]


def _mcs_lock(cell: s.Index, node: s.Expr, body: tuple[s.Stmt, ...], line: int, end: int, *, col: int) -> list[s.Stmt]:
    """lock(q[i]) @mcs(node) { body } (#196, J. Mellor-Crummey et M. Scott): q[i] holds the last
    waiting node (0: free) ; node, a ptr<u64> the program gives (its own line), node[0] the next
    one, node[1] 1 while it waits. node set, then prev = atomic_swap(q[i], node) ; if there was
    one, prev[0] = node and wait until node[1] reads 0, on its own line. The release: if node[0]
    is 0, a cas of q[i] from node to 0 ; if that fails, someone is linking itself: wait for
    node[0] ; then next[1] = 0, the line of the next one only."""
    if not isinstance(node, s.Name):
        raise ParseError(f"lock({cell}) @mcs({node}) : le maillon est une variable, un ptr<u64>", line, col)
    n = f"lock{line}"
    me, prev, w, nxt, ok = (s.Name(f"{n}.{x}") for x in ("me", "prev", "w", "next", "ok"))
    pp, np = s.Name(f"{n}.pp"), s.Name(f"{n}.np")
    link, flag = s.Index(node.ident, s.Imm(0)), s.Index(node.ident, s.Imm(1))
    wait = _spin_until(w, s.Atomic("atomic_load", (flag,), "acquire"), s.Cond(w, "!=", s.Imm(0), line), line,
                       "attente sur son maillon")  # fmt: skip
    queued = s.If(
        s.Cond(prev, "!=", s.Imm(0), line),
        (s.Assign(pp, "", s.Convert("ptr<u64>", prev), line),
         _store(s.Index(pp.ident, s.Imm(0)), me, "release", line),
         s.Assign(w, "", s.Atomic("atomic_load", (flag,), "acquire"), line), wait),
        (), None, line,
    )  # fmt: skip
    take = (
        _store(link, s.Imm(0), "relaxed", line),
        _store(flag, s.Imm(1), "relaxed", line),
        s.Assign(me, "", s.Convert("u64", node), line),
        s.Assign(prev, "", s.Atomic("atomic_swap", (cell, me), "seq_cst", "acquire"), line),
        queued,
    )
    linking = _spin_until(nxt, s.Atomic("atomic_load", (link,), "acquire"), s.Cond(nxt, "==", s.Imm(0), end), end,
                          "attente du suivant")  # fmt: skip
    alone = s.If(
        s.Cond(nxt, "==", s.Imm(0), end),
        (s.Assign(ok, "", s.Imm(0), end),
         s.Assign(ok, "", s.Atomic("cas", (cell, me, s.Imm(0)), "release", "release"), end),
         s.If(s.Cond(ok, "==", s.Imm(0), end), (linking,), (), None, end)),
        (), None, end,
    )  # fmt: skip
    hand = s.If(
        s.Cond(nxt, "!=", s.Imm(0), end),
        (s.Assign(np, "", s.Convert("ptr<u64>", nxt), end),
         _store(s.Index(np.ident, s.Imm(1)), s.Imm(0), "release", end, "release")),  # handed: given back
        (), None, end,
    )  # fmt: skip
    give = (s.Assign(nxt, "", s.Atomic("atomic_load", (link,), "acquire"), end), alone, hand)
    kinds = ((me, "u64"), (prev, "u64"), (w, "u64"), (nxt, "u64"), (ok, "bool"), (pp, "ptr<u64>"), (np, "ptr<u64>"))
    decls = [s.VarDecl(x.ident, kind, line) for x, kind in kinds]
    return [*decls, *take, *body, *give]


def _pause(line: int) -> s.Assign:
    return s.Assign(s.Values(()), "", s.Atomic("pause", ()), line)


def _seq_write(cell: s.Index, body: tuple[s.Stmt, ...], line: int, end: int) -> list[s.Stmt]:
    """lock(s[i]) @seq(write) { body } (#197): s[i] even while nobody writes. Wait for it to be
    even, then a cas from v to v + 1 ; fence(release) (dmb ish on Arm: the acquire of casa holds
    its read, not its write, before the body's stores; nothing on x86) ; the body ;
    atomic_store(s[i], v + 2, release) (they stay before it). The cas also keeps writers apart."""
    n = f"lock{line}"
    v, odd, nv, ok = (s.Name(f"{n}.{x}") for x in ("v", "odd", "nv", "ok"))
    load = s.Atomic("atomic_load", (cell,), "relaxed")
    wait = s.If(
        s.Cond(odd, "!=", s.Imm(0), line),
        (s.Loop((_pause(line), s.Assign(v, "", load, line), s.Assign(odd, "", s.BinOp("&", v, s.Imm(1)), line)),
                s.Cond(odd, "!=", s.Imm(0), line), (), line, role="attente d'un écrivain"),),
        (), None, line,
    )  # fmt: skip
    take = s.Loop(
        (s.Assign(v, "", load, line), s.Assign(odd, "", s.BinOp("&", v, s.Imm(1)), line), wait,
         s.Assign(nv, "", s.BinOp("+", v, s.Imm(1)), line),
         s.Assign(ok, "", s.Imm(0), line),
         s.Assign(ok, "", s.Atomic("cas", (cell, v, nv), "acquire", "acquire"), line)),
        s.Cond(ok, "==", s.Imm(0), line), (), line, role="prise du seqlock",
    )  # fmt: skip
    give = (s.Assign(nv, "", s.BinOp("+", v, s.Imm(2)), end), _store(cell, nv, "release", end, "release"))
    kinds = ((v, "u64"), (odd, "u64"), (nv, "u64"), (ok, "bool"))
    odd_first = s.Assign(s.Values(()), "", s.Atomic("fence", (), "release"), line)
    return [*(s.VarDecl(x.ident, k, line) for x, k in kinds), take, odd_first, *body, *give]


def _seq_read(cell: s.Index, body: tuple[s.Stmt, ...], line: int) -> list[s.Stmt]:
    """lock(s[i]) @seq(read) { body } (#197): the reader writes nothing. v1 = an acquire load of
    s[i], until it is even ; the body (its loads stay after v1) ; fence(acquire) (dmb ishld on
    Arm: the body's loads stay before what follows ; nothing on x86, whose loads keep their
    order) ; v2 = s[i] ; all again if v2 != v1 (a writer came in between)."""
    n = f"lock{line}"
    v1, v2, odd = (s.Name(f"{n}.{x}") for x in ("v1", "v2", "odd"))
    first = s.Atomic("atomic_load", (cell,), "acquire")
    even = s.Loop(
        (s.Assign(v1, "", first, line), s.Assign(odd, "", s.BinOp("&", v1, s.Imm(1)), line),
         s.If(s.Cond(odd, "!=", s.Imm(0), line), (_pause(line),), (), None, line)),
        s.Cond(odd, "!=", s.Imm(0), line), (), line, role="attente d'un écrivain",
    )  # fmt: skip
    check = (
        s.Assign(s.Values(()), "", s.Atomic("fence", (), "acquire"), line),
        s.Assign(v2, "", s.Atomic("atomic_load", (cell,), "relaxed"), line),
    )
    retry = s.Loop((even, *body, *check), s.Cond(v2, "!=", v1, line), (), line, role="lecture du seqlock")
    return [*(s.VarDecl(x.ident, "u64", line) for x in (v1, v2, odd)), retry]


RW_WRITER = 2  # lock(m[i]) @write: bit 1, an writer waits or holds ; the readers count by 4


def _rw_read(cell: s.Index, body: tuple[s.Stmt, ...], line: int, end: int) -> list[s.Stmt]:
    """lock(m[i]) @read { body } (#197): m[i] = 4 × readers + 2 when a writer waits or holds.
    Wait until bit 1 is clear (a waiting writer goes first), then a cas from v to v + 4 (acquire) ;
    the release: atomic_add(m[i], -4, release)."""
    n = f"lock{line}"
    v, w, nv, ok = (s.Name(f"{n}.{x}") for x in ("v", "w", "nv", "ok"))
    load = s.Atomic("atomic_load", (cell,), "relaxed")
    wait = s.If(
        s.Cond(w, "!=", s.Imm(0), line),
        (s.Loop((_pause(line), s.Assign(v, "", load, line), s.Assign(w, "", s.BinOp("&", v, s.Imm(RW_WRITER)), line)),
                s.Cond(w, "!=", s.Imm(0), line), (), line, role="attente de l'écrivain"),),
        (), None, line,
    )  # fmt: skip
    take = s.Loop(
        (s.Assign(v, "", load, line), s.Assign(w, "", s.BinOp("&", v, s.Imm(RW_WRITER)), line), wait,
         s.Assign(nv, "", s.BinOp("+", v, s.Imm(4)), line),
         s.Assign(ok, "", s.Imm(0), line),
         s.Assign(ok, "", s.Atomic("cas", (cell, v, nv), "acquire", "acquire"), line)),
        s.Cond(ok, "==", s.Imm(0), line), (), line, role="prise en lecture",
    )  # fmt: skip
    give = s.Assign(s.Values(()), "", s.Atomic("atomic_add", (cell, s.Imm((1 << 64) - 4)), "release", "release"), end)
    kinds = ((v, "u64"), (w, "u64"), (nv, "u64"), (ok, "bool"))
    return [*(s.VarDecl(x.ident, k, line) for x, k in kinds), take, *body, give]


def _rw_write(cell: s.Index, body: tuple[s.Stmt, ...], line: int, end: int) -> list[s.Stmt]:
    """lock(m[i]) @write { body } (#197): set bit 1 (a cas from v to v + 2 once no other writer has
    it): new readers wait from then on ; then wait for the readers to leave, until an acquire load
    reads 2 (theirs are release: their reads are over). The release: atomic_store(m[i], 0,
    release): with bit 1 set, nobody else changed it."""
    n = f"lock{line}"
    v, w, nv, ok = (s.Name(f"{n}.{x}") for x in ("v", "w", "nv", "ok"))
    load = s.Atomic("atomic_load", (cell,), "relaxed")
    wait = s.If(
        s.Cond(w, "!=", s.Imm(0), line),
        (s.Loop((_pause(line), s.Assign(v, "", load, line), s.Assign(w, "", s.BinOp("&", v, s.Imm(RW_WRITER)), line)),
                s.Cond(w, "!=", s.Imm(0), line), (), line, role="attente d'un autre écrivain"),),
        (), None, line,
    )  # fmt: skip
    claim = s.Loop(
        (s.Assign(v, "", load, line), s.Assign(w, "", s.BinOp("&", v, s.Imm(RW_WRITER)), line), wait,
         s.Assign(nv, "", s.BinOp("+", v, s.Imm(RW_WRITER)), line),
         s.Assign(ok, "", s.Imm(0), line),
         s.Assign(ok, "", s.Atomic("cas", (cell, v, nv), "relaxed"), line)),
        s.Cond(ok, "==", s.Imm(0), line), (), line, role="l'écrivain s'annonce",
    )  # fmt: skip
    drained = s.Atomic("atomic_load", (cell,), "acquire", "acquire")
    readers = s.If(
        s.Cond(v, "!=", s.Imm(RW_WRITER), line),
        (s.Loop((_pause(line), s.Assign(v, "", s.Atomic("atomic_load", (cell,), "acquire"), line)),
                s.Cond(v, "!=", s.Imm(RW_WRITER), line), (), line, role="attente des lecteurs"),),
        (), None, line,
    )  # fmt: skip
    take = (claim, s.Assign(v, "", drained, line), readers)
    give = _store(cell, s.Imm(0), "release", end, "release")
    kinds = ((v, "u64"), (w, "u64"), (nv, "u64"), (ok, "bool"))
    return [*(s.VarDecl(x.ident, k, line) for x, k in kinds), *take, *body, give]


# before a scope (#596): the lines its threads received, all of them (a total), or divided by `per`
SCOPE_METRICS = ("transfers", "transfers_per_msg", "races", "lock_cycles")  # the last two: #93


def _barrier(cell: s.Index, n: s.Expr, line: int) -> list[s.Stmt]:
    """barrier(b[i], n) (#198), sense-reversing: b[i] counts the arrivals, b[i + 1] is the
    generation. g = an acquire load of b[i + 1] (it cannot change before this thread arrives) ;
    k = atomic_add(b[i], 1) ; the last one (k == n - 1) puts b[i] back to 0, then b[i + 1] to
    g + 1 (release) ; the others wait with pause() for b[i + 1] to change. The line passes once
    per arrival, then once to each waiter: ≈ N transfers."""
    name = f"barrier{line}"
    g, k, last, cur = (s.Name(f"{name}.{x}") for x in ("g", "k", "last", "cur"))
    gen = dataclasses.replace(cell, index=s.BinOp("+", cell.index, s.Imm(1)))
    load = s.Atomic("atomic_load", (gen,), "acquire")
    wait = s.If(
        s.Cond(cur, "==", g, line),
        (s.Loop((_pause(line), s.Assign(cur, "", load, line)), s.Cond(cur, "==", g, line), (), line,
                role="attente de la barrière"),),
        (), None, line,
    )  # fmt: skip
    flip = (
        _store(cell, s.Imm(0), "relaxed", line),
        s.Assign(cur, "", s.BinOp("+", g, s.Imm(1)), line),
        _store(gen, cur, "release", line),
    )
    arrive = s.If(s.Cond(k, "==", last, line), flip, (s.Assign(cur, "", load, line), wait), None, line)
    return [
        *(s.VarDecl(x.ident, "u64", line) for x in (g, k, last, cur)),
        s.Assign(g, "", load, line),
        s.Assign(last, "", s.BinOp("-", n, s.Imm(1)), line),
        s.Assign(k, "", s.Atomic("atomic_add", (cell, s.Imm(1)), "seq_cst", "barrier"), line),
        arrive,
    ]


def _writes_memory(body: tuple[s.Stmt, ...]) -> str | None:
    """What a seqlock reader must not hold: a store to memory or an atomic (it may run twice, and
    a writer may be changing what it reads)."""
    for node in (n for st in body for n in [st, *_nodes(st)]):
        if isinstance(node, s.Assign):
            if isinstance(node.value, s.Atomic):
                return f"une opération atomique ({node.value.fn})"
            targets = node.target.items if isinstance(node.target, s.Values) else (node.target,)
            if any(not isinstance(t, s.Name) for t in targets):
                return f"une écriture en mémoire ('{node.target}')"
    for st in body:
        inner = [getattr(st, a) for a in ("then", "orelse", "body") if isinstance(getattr(st, a, None), tuple)]
        inner += [arm.body for arm in getattr(st, "arms", ())]
        for block in inner:
            if (why := _writes_memory(block)) is not None:
                return why
    return None


def _stack_arrays(
    body: tuple[s.Stmt, ...], *, inline: bool, gen: object, in_loop: bool = False
) -> tuple[int, str] | None:
    """#373: where `on stack @max(N)` cannot go. In a loop, each pass would take more (the arrays are
    given back at the return only); in an @inline function, a gen fn or an async fn, the body is
    copied into another (a loop of its caller, a state machine); with a `return tail`, the callee
    would run on what the jump gave back."""
    for st in body:
        if isinstance(st, s.Assign) and isinstance(st.value, s.Atomic) and st.value.fn == "stack_alloc":
            target = st.target
            if in_loop:
                return (
                    st.line,
                    f"var {target}: ... on stack : dans une boucle, chaque tour en prendrait plus ; avant elle, "
                    "ou dans un bloc stack { } qui rend la pile à chaque tour",
                )
            if inline:
                return st.line, f"var {target}: ... on stack : dans une fonction @inline (recopiée chez qui l'appelle)"
            if gen is not None:
                return (
                    st.line,
                    f"var {target}: ... on stack : dans un {gen} fn (son corps part dans une autre fonction)",
                )
        if isinstance(st, s.Assign) and isinstance(st.value, s.Atomic) and st.value.fn == "stack_save":
            in_loop = False  # stack { } (#374): what follows in this block is given back at its end
        if isinstance(st, s.Return) and isinstance(st.value, s.FnCall) and st.value.mode == "tail":
            return st.line, "return tail dans une fonction aux tableaux sur la pile : ils seraient rendus avant l'appel"
        inner = [getattr(st, a) for a in ("then", "orelse", "body") if isinstance(getattr(st, a, None), tuple)]
        inner += [arm.body for arm in getattr(st, "arms", ())]
        loop = isinstance(st, (s.Loop, s.While, s.For, s.ForEach, s.Reduction, s.GenFor))
        for block in inner:
            if (why := _stack_arrays(block, inline=inline, gen=gen, in_loop=in_loop or loop)) is not None:
                return why
    return None


def _has_stack_array(body: tuple[s.Stmt, ...]) -> bool:
    for st in body:
        if isinstance(st, s.Assign) and isinstance(st.value, s.Atomic) and st.value.fn == "stack_alloc":
            return True
        inner = [getattr(st, a) for a in ("then", "orelse", "body") if isinstance(getattr(st, a, None), tuple)]
        inner += [arm.body for arm in getattr(st, "arms", ())]
        if any(_has_stack_array(b) for b in inner):
            return True
    return False


def _not_in_section(body: tuple[s.Stmt, ...], in_loop: bool = False) -> str | None:
    """What a critical section must not hold: a call (it may take long, or take the lock again),
    a division (tens of cycles), a way out that skips the release (return, goto; break or
    continue outside a loop of the section)."""
    for st in body:
        if isinstance(st, s.CallStmt) and st.call.fn == "cl_hg":  # an inner lock told to valgrind (#92)
            continue
        match st:
            case s.Return():
                return "un return (le verrou ne serait pas rendu)"
            case s.Goto():
                return "un goto (le verrou ne serait pas rendu)"
            case s.Defer():
                return "un defer (il passerait après la libération du verrou)"
            case s.Break() | s.Continue() if not in_loop:
                return "un break / continue (le verrou ne serait pas rendu)"
            case s.CallStmt():
                return "un appel"
        for node in _nodes(st):
            if isinstance(node, s.FnCall):
                return "un appel"
            if isinstance(node, s.BinOp) and node.op in ("/", "%"):
                return "une division"
        inner = [getattr(st, a) for a in ("then", "orelse", "body") if isinstance(getattr(st, a, None), tuple)]
        inner += [arm.body for arm in getattr(st, "arms", ())]
        loop = isinstance(st, (s.Loop, s.While, s.For))
        for block in inner:
            if (why := _not_in_section(block, in_loop or loop)) is not None:
                return why
    return None


def _nodes(st: object) -> list[object]:
    """The expressions of a statement, not those of its nested blocks."""
    out: list[object] = []
    skip = ("then", "orelse", "body", "arms")
    fields = dataclasses.fields(st) if dataclasses.is_dataclass(st) and not isinstance(st, type) else ()
    todo: list[object] = [getattr(st, f.name) for f in fields if f.name not in skip]
    while todo:
        node = todo.pop()
        out.append(node)
        if isinstance(node, tuple):
            todo.extend(node)
        elif dataclasses.is_dataclass(node) and not isinstance(node, type):
            todo.extend(getattr(node, f.name) for f in dataclasses.fields(node))
    return out


def _branch_expects(body: tuple[s.Stmt, ...]) -> list[s.Expect]:
    """The contracts written before the ifs of a loop body (not of an inner loop): checked
    with the loop, each on its branch."""
    out: list[s.Expect] = []
    for st in body:
        if isinstance(st, s.If):
            out += [*st.expects, *_branch_expects(st.then), *_branch_expects(st.orelse)]
        elif isinstance(st, s.Match):
            for arm in st.arms:
                out += _branch_expects(arm.body)
    return out
