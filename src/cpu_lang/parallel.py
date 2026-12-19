"""`parallel(threads = 8, split = dynamic(4096), id = t) for (var i: u64 = lo; i < hi; i += 1) { }`
(#201): the loop cut between threads, written as a scope and spawns that `cpu-lang expand` shows.

    parallel(threads = T, split = S, id = t)        if (1 == 1) {
    for (var i: u64 = lo; i < hi; i += 1) {   ->        var par7_args: [u64; K]       lo, hi, T, the
        body                                            par7_args[0] = u64(lo) ...    next cell, then
    }                                                   var par7_next: [u64; 8]       each capture
                                                        scope {
                                                            for (var par7_k ...; par7_k < T; ...) {
                                                                spawn(stack = 65536) __par7(par7_k, &par7_args[0])
                                                            }
                                                        }
                                                    }

`__par7(t: u64, args: ptr<u64>)` reads back lo, hi, T and the captures (each variable of the
function the body or the bounds use, converted from its word: integers and pointers only), then
runs the iterations the split gives thread t:

    static          one block of ⌈(hi − lo) / T⌉ iterations per thread: no atomic
    dynamic(C)      blocks of C taken by atomic_add on a cell of its own line: 1 / C atomic per iteration
    guided(C)       blocks of (what is left) / 2T, at least C, taken by a cas

The body is checked (#91): a store into memory through a variable of the function goes to the
iteration's own element, p[i] (or p[i].f), and that pointer is read nowhere else than p[i]; a
variable of the function is not assigned (each thread has its copy); a call cannot take one of
its pointers. A store between a lock's acquire and release is free, an atomic too. Two pointers
of the function to the same memory are not seen (the programmer's to keep apart).

Done first in comptime.expand, before threads.rewrite.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from cpu_lang import syntax as s
from cpu_lang.comptime import map_nodes

STACK = 65536  # each thread's stack when `stack =` is not written
INTEGERS = ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64", "bool")
SPLITS = ("static", "dynamic", "guided")


class ParallelError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _names(node: object, out: set[str]) -> set[str]:
    """Every variable the piece of syntax reads or writes."""
    if isinstance(node, s.Name):
        out.add(node.ident)
    elif isinstance(node, (s.Index, s.Range)):
        out.add(node.base)
    if isinstance(node, (tuple, list)):
        for x in node:
            _names(x, out)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fld in dataclasses.fields(node):
            _names(getattr(node, fld.name), out)
    return out


def _declared(node: object, out: dict[str, str]) -> dict[str, str]:
    """name -> type of each `var` in the piece of syntax."""
    if isinstance(node, s.VarDecl):
        out.setdefault(node.name, node.kind)
    if isinstance(node, (tuple, list)):
        for x in node:
            _declared(x, out)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fld in dataclasses.fields(node):
            _declared(getattr(node, fld.name), out)
    return out


def _has_role(node: object, role: str) -> bool:
    if isinstance(node, s.Atomic) and node.role == role:
        return True
    if isinstance(node, (tuple, list)):
        return any(_has_role(x, role) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_has_role(getattr(node, f.name), role) for f in dataclasses.fields(node))
    return False


class _Check:
    """The body's writes (#91)."""

    def __init__(self, var: str, captured: dict[str, str], line: int) -> None:
        self.var = var
        self.captured = captured
        self.line = line
        self.written: set[str] = set()
        self.reads: list[tuple[str, s.Expr, int]] = []

    def fail(self, why: str, line: int) -> None:
        raise ParallelError(f"parallel for : {why}", line or self.line)

    def own(self, index: s.Expr) -> bool:
        return isinstance(index, s.Name) and index.ident == self.var

    def stmts(self, body: tuple[s.Stmt, ...], held: bool) -> None:
        for st in body:
            if _has_role(st, "acquire"):
                held = True
            self.stmt(st, held)
            if _has_role(st, "release"):
                held = False

    def stmt(self, st: Any, held: bool) -> None:
        line = getattr(st, "line", self.line)
        if isinstance(st, s.Assign):
            self.target(st.target, held, line)
            self.expr(st.value, line)
            return
        if isinstance(st, s.VarDecl):
            if st.init is not None:
                self.expr(st.init, line)
            return
        if isinstance(st, s.CallStmt):
            self.expr(st.call, line)
            return
        for fld in dataclasses.fields(st) if dataclasses.is_dataclass(st) else ():
            v = getattr(st, fld.name)
            if isinstance(v, tuple) and v and all(dataclasses.is_dataclass(x) for x in v):
                if any(isinstance(x, (s.Expect, s.Arm)) for x in v):
                    for x in v:
                        if isinstance(x, s.Arm):
                            self.stmts(x.body, held)
                    continue
                self.stmts(v, held)
            elif dataclasses.is_dataclass(v):
                if isinstance(v, (s.Assign, s.VarDecl, s.CallStmt)):
                    self.stmt(v, held)
                else:
                    self.expr(v, line)

    def target(self, t: Any, held: bool, line: int) -> None:
        if isinstance(t, s.Name):
            if t.ident in self.captured:
                self.fail(f"'{t.ident}' est une variable de la fonction : chaque thread en a sa copie, l'écrire ne "
                          "change rien pour les autres (écris dans la mémoire, p[i])", line)  # fmt: skip
            return
        if isinstance(t, s.Values):
            for x in t.items:
                self.target(x, held, line)
            return
        if isinstance(t, s.Index):
            self.expr(t.index, line)
            if t.base not in self.captured or held:
                return
            if not self.own(t.index):
                why = f"une écriture que le compilateur ne prouve pas propre à l'itération ; écris {t.base}[{self.var}]"
                self.fail(f"{t.base}[{t.index}] : {why}, ou passe par une atomique ou un lock", line)
            self.written.add(t.base)
            return
        if held:
            return
        self.fail(f"{t} : une écriture en mémoire hors de p[{self.var}]", line)

    def expr(self, e: Any, line: int) -> None:
        if isinstance(e, s.Index):
            if e.base in self.captured:
                self.reads.append((e.base, e.index, line))
            self.expr(e.index, line)
            return
        if isinstance(e, s.Atomic):
            for a in e.args[1:]:
                self.expr(a, line)
            return
        if isinstance(e, s.FnCall):
            for a in e.args:
                if isinstance(a, s.Name) and self.captured.get(a.ident, "").startswith("ptr<"):
                    self.fail(f"{e.fn}({a.ident}) : un appel reçoit un pointeur de la fonction, le compilateur ne "
                              "voit pas ce qu'il y écrit", line)  # fmt: skip
                if isinstance(a, s.Ref):
                    self.fail(f"{e.fn}({a}) : un appel reçoit une adresse, le compilateur ne voit pas ce qu'il y "
                              "écrit", line)  # fmt: skip
                self.expr(a, line)
            return
        if isinstance(e, (tuple, list)):
            for x in e:
                self.expr(x, line)
            return
        if dataclasses.is_dataclass(e) and not isinstance(e, type):
            for fld in dataclasses.fields(e):
                self.expr(getattr(e, fld.name), line)

    def finish(self) -> None:
        for base, index, line in self.reads:
            if base in self.written and not self.own(index):
                self.fail(f"{base}[{index}] : {base} est écrit en {base}[{self.var}] par chaque itération, une autre "
                          "case peut être en train de changer (lis-la avant le parallel for)", line)  # fmt: skip


def _w(k: int, args: str) -> s.Expr:
    return s.Index(args, s.Imm(k))


def _for(var: str, lo: s.Expr, hi: s.Expr, body: tuple[s.Stmt, ...], line: int) -> s.For:
    return s.For(
        s.VarDecl(var, "u64", line, init=lo),
        s.Cond(s.Name(var), "<", hi, line),
        s.Assign(s.Name(var), "+", s.Imm(1), line),
        body,
        (),
        line,
    )


def _assign(name: str, value: s.Expr, line: int) -> s.Assign:
    return s.Assign(s.Name(name), "", value, line)


def _decl(name: str, value: s.Expr, line: int) -> s.VarDecl:
    return s.VarDecl(name, "u64", line, init=value)


def _min(name: str, bound: s.Expr, line: int) -> s.If:
    return s.If(s.Cond(s.Name(name), ">", bound, line), (_assign(name, bound, line),), (), None, line)


def _split(split: Any, line: int) -> tuple[str, s.Expr | None]:
    if isinstance(split, s.Name) and split.ident == "static":
        return "static", None
    if isinstance(split, s.FnCall) and split.fn in ("dynamic", "guided") and len(split.args) == 1:
        return split.fn, split.args[0]
    raise ParallelError(f"parallel : split = {split} ; écris static, dynamic(C) ou guided(C)", line)


class _Rewriter:
    def __init__(self, module: s.Module) -> None:
        self.extra: list[s.Function] = []
        self.module = module

    def parallel(self, p: s.Parallel, f: Any) -> s.Stmt:
        line = p.line
        options = dict(p.options)
        unknown = [k for k in options if k not in ("threads", "split", "id", "stack")]
        if unknown:
            raise ParallelError(f"parallel : option inconnue '{unknown[0]}' (threads, split, id, stack)", line)
        if "threads" not in options:
            raise ParallelError("parallel : écris le nombre de threads, parallel(threads = 8)", line)
        kind, chunk = _split(options.get("split", s.Name("static")), line)
        ident = options.get("id")
        if ident is not None and not isinstance(ident, s.Name):
            raise ParallelError(f"parallel : id = {ident} ; écris id = t, le nom du numéro du thread", line)
        loop = p.loop
        init, cond, step = loop.init, loop.cond, loop.step
        if not (isinstance(init, s.VarDecl) and init.kind == "u64" and init.init is not None):
            raise ParallelError("parallel for : for (var i: u64 = lo; i < hi; i += 1)", line)
        var = init.name
        if not (isinstance(cond, s.Cond) and cond.op == "<" and cond.lhs == s.Name(var)):
            raise ParallelError(f"parallel for : la condition est {var} < hi", line)
        if not (isinstance(step, s.Assign) and step.target == s.Name(var) and step.op in ("+", "+=")
                and step.value == s.Imm(1)):  # fmt: skip
            raise ParallelError(f"parallel for : le pas est {var} += 1", line)
        params = {q.name: q.kind for q in f.params}
        declared = {**params, **_declared(f.body, {})}
        inner = _declared(loop.body, {})
        used = _names((loop.body,), set()) - set(inner) - {var} - ({ident.ident} if ident else set())
        captured = {n: declared[n] for n in sorted(used) if n in declared}
        for n, k in captured.items():
            if k not in INTEGERS and not k.startswith("ptr<"):
                raise ParallelError(f"parallel for : '{n}' est {k} ; un thread reçoit des entiers et des pointeurs "
                                    "(passe-le par la mémoire)", line)  # fmt: skip
        check = _Check(var, captured, line)
        check.stmts(loop.body, False)
        check.finish()

        tag = f"par{line}"
        args, tid = f"{tag}_args", ident.ident if ident else f"{tag}_t"
        name = f"__par{line}_{f.name}"
        lo, hi, nthreads, cell = (s.Name(f"{tag}_{x}") for x in ("lo", "hi", "n", "next"))
        head: list[s.Stmt] = [
            _decl(lo.ident, _w(0, args), line),
            _decl(hi.ident, _w(1, args), line),
            _decl(nthreads.ident, _w(2, args), line),
            s.VarDecl(cell.ident, "ptr<u64>", line, init=s.Convert("ptr<u64>", _w(3, args))),
        ]
        for k, (n, kind_) in enumerate(captured.items()):
            word = _w(4 + k, args)
            head.append(s.VarDecl(n, kind_, line, init=word if kind_ == "u64" else s.Convert(kind_, word)))
        start, end, n_ = f"{tag}_s", f"{tag}_e", f"{tag}_len"
        body = loop.body
        s_, e_, len_ = s.Name(start), s.Name(end), s.Name(n_)

        def bin_(name: str, op: str, a: s.Expr, b: s.Expr) -> s.Assign:
            return _assign(name, s.BinOp(op, a, b), line)

        a_, b_ = f"{tag}_a", f"{tag}_b"
        run: list[s.Stmt] = [
            bin_(a_, "+", lo, s_),
            bin_(b_, "+", lo, e_),
            _for(var, s.Name(a_), s.Name(b_), body, line),
        ]
        work: list[s.Stmt] = [
            *(_decl(x, s.Imm(0), line) for x in (start, end, a_, b_)),
            _decl(n_, s.BinOp("-", hi, lo), line),
        ]
        if kind == "static":
            per = f"{tag}_per"
            work += [
                _decl(per, s.BinOp("+", len_, nthreads), line),
                bin_(per, "-", s.Name(per), s.Imm(1)),
                bin_(per, "/", s.Name(per), nthreads),
                bin_(start, "*", s.Name(tid), s.Name(per)),
                _min(start, len_, line),
                bin_(end, "+", s_, s.Name(per)),
                _min(end, len_, line),
                *run,
            ]
        else:
            assert chunk is not None
            c_ = f"{tag}_c"
            work.append(_decl(c_, chunk, line))
            size_c = s.Name(c_)
            slot = s.Index(cell.ident, s.Imm(0))
            if kind == "dynamic":
                take = _assign(start, s.Atomic("atomic_add", (slot, size_c), "relaxed"), line)
                work += [
                    take,
                    s.While(
                        s.Cond(s_, "<", len_, line),
                        (bin_(end, "+", s_, size_c), _min(end, len_, line), *run, take),
                        (),
                        line,
                    ),
                ]
            else:
                got, size, twice = f"{tag}_got", f"{tag}_size", f"{tag}_twice"
                load = _assign(start, s.Atomic("atomic_load", (slot,), "relaxed"), line)
                work += [
                    _decl(size, s.Imm(0), line),
                    _decl(twice, s.BinOp("*", nthreads, s.Imm(2)), line),
                    s.VarDecl(got, "bool", line, init=s.Imm(0)),
                    load,
                    s.While(
                        s.Cond(s_, "<", len_, line),
                        (
                            bin_(size, "-", len_, s_),
                            bin_(size, "/", s.Name(size), s.Name(twice)),
                            s.If(
                                s.Cond(s.Name(size), "<", size_c, line), (_assign(size, size_c, line),), (), None, line
                            ),
                            bin_(end, "+", s_, s.Name(size)),
                            _min(end, len_, line),
                            _assign(got, s.Atomic("cas", (slot, s_, e_), "relaxed"), line),
                            s.If(s.Cond(s.Name(got), "!=", s.Imm(0), line), tuple(run), (), None, line),
                            load,
                        ),
                        (),
                        line,
                    ),
                ]
        fn = s.Function(
            name,
            (s.Param(tid, "u64", line), s.Param(args, "ptr<u64>", line)),
            (*head, *work),
            line,
            module=f.module,
            source=f.source,
        )
        self.extra.append(fn)

        words = 4 + len(captured)
        cells = f"{tag}_cells"
        k = f"{tag}_k"
        out: list[s.Stmt] = [
            s.VarDecl(args, f"[u64; {words}]", line),
            s.VarDecl(cells, "[u64; 16]", line),  # the next cell alone on its line, wherever the array starts
            s.Assign(s.Index(args, s.Imm(0)), "", s.Convert("u64", init.init), line),
            s.Assign(s.Index(args, s.Imm(1)), "", s.Convert("u64", cond.rhs), line),
            s.Assign(s.Index(args, s.Imm(2)), "", s.Convert("u64", options["threads"]), line),
            s.Assign(s.Index(cells, s.Imm(8)), "", s.Imm(0), line),
            s.Assign(s.Index(args, s.Imm(3)), "", s.Convert("u64", s.Ref(s.Index(cells, s.Imm(8)))), line),
        ]
        for j, n in enumerate(captured):
            out.append(s.Assign(s.Index(args, s.Imm(4 + j)), "", s.Convert("u64", s.Name(n)), line))
        spawn = s.Spawn(
            s.FnCall(name, (s.Name(k), s.Ref(s.Index(args, s.Imm(0))))),
            (("stack", options.get("stack", s.Imm(STACK))),),
            line,
        )
        out.append(s.Scope((_for(k, s.Imm(0), options["threads"], (spawn,), line),), line, loop_end(loop)))
        return s.If(s.Cond(s.Imm(1), "==", s.Imm(1), line), tuple(out), (), None, line)


def loop_end(loop: s.For) -> int:
    return max((getattr(x, "line", loop.line) for x in loop.body), default=loop.line)


def rewrite(module: s.Module) -> s.Module:
    """Each parallel for of the functions as a scope of spawns and one function per loop."""
    if not _contains(module.functions, s.Parallel):
        return module
    r = _Rewriter(module)
    functions = []
    for f in module.functions:

        def one(p: s.Parallel, f: s.Function = f) -> s.Stmt:
            return r.parallel(p, f)

        functions.append(dataclasses.replace(f, body=map_nodes(f.body, s.Parallel, one)))
    return dataclasses.replace(module, functions=[*functions, *r.extra])


def _contains(node: object, cls: type) -> bool:
    if isinstance(node, cls):
        return True
    if isinstance(node, (tuple, list)):
        return any(_contains(x, cls) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_contains(getattr(node, f.name), cls) for f in dataclasses.fields(node))
    return False
