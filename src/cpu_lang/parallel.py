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

Over slices (#91), `parallel(threads = 4) for (&o, x) in zip(c, a) { o = x * 2 }`: the iterations
are the elements, 0..c.len (zip_shortest: the smallest length); each block a..b of a thread runs
the loop of one thread, unchanged (vectorized), on the sub-slices `c = c[a..b]`, `a = a[a..b]`:
disjoint by construction, so no race, decided at compile time. The iterated slices are not named
in the body (each thread holds a piece of them); a write goes through a place (&o), or p[i] with
i the index of enumerate (the whole slice's: i + a in the thread). Other slices the body reads
are sent whole, as two words. Under bounds(check), the caller tests zip's equal lengths once and
the thread checks as the loop would. `for i in lo..hi { }`: a counted loop, as above.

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
                how = f"écris {t.base}[{self.var}]" if self.var else "écris par un élément de l'itérateur, &o"
                why = f"une écriture que le compilateur ne prouve pas propre à l'itération ; {how}"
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


def _counted(loop: s.For, line: int) -> tuple[str, s.Expr, s.Expr]:
    """for (var i: u64 = lo; i < hi; i += 1): i, lo, hi."""
    init, cond, step = loop.init, loop.cond, loop.step
    if not (isinstance(init, s.VarDecl) and init.kind == "u64" and init.init is not None):
        raise ParallelError("parallel for : for (var i: u64 = lo; i < hi; i += 1)", line)
    var = init.name
    if not (isinstance(cond, s.Cond) and cond.op == "<" and cond.lhs == s.Name(var)):
        raise ParallelError(f"parallel for : la condition est {var} < hi", line)
    if not (isinstance(step, s.Assign) and step.target == s.Name(var) and step.op in ("+", "+=")
            and step.value == s.Imm(1)):  # fmt: skip
        raise ParallelError(f"parallel for : le pas est {var} += 1", line)
    return var, init.init, cond.rhs


def _iterated(it: s.Iter, declared: dict[str, str], line: int) -> None:
    """The iterator's sequences are slices, cut into blocks of elements (not chunks<k>)."""
    if it.kind == "chunks":
        raise ParallelError(f"parallel for {it} : chunks<{it.k}> pas encore coupé entre threads (des blocs de "
                            f"{it.k} éléments) ; écris for x in a", line)  # fmt: skip
    for q in it.seqs:
        if not declared.get(q, "").startswith("slice<"):
            raise ParallelError(f"parallel for {it} : '{q}' n'est pas une tranche (slice<T>)", line)


def _checked(body: tuple[s.Stmt, ...], p: s.Parallel) -> bool:
    """Whether bounds(check) holds where the parallel for is (the markers in order, nested)."""
    modes = ["off"]

    def walk(node: object) -> bool | None:
        if node is p:
            return modes[-1] == "check"
        if isinstance(node, s.BoundsMode):
            if node.mode == "end":
                modes.pop()
            else:
                modes.append(node.mode)
            return None
        if isinstance(node, (tuple, list)):
            for x in node:
                if (r := walk(x)) is not None:
                    return r
            return None
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            for fld in dataclasses.fields(node):
                if (r := walk(getattr(node, fld.name))) is not None:
                    return r
        return None

    return bool(walk(body))


class _Rewriter:
    def __init__(self, module: s.Module) -> None:
        self.extra: list[s.Function] = []
        self.module = module

    def _lengths(self, first: str, other: str, line: int) -> s.If:
        """zip(a, b) under bounds(check): b.len == a.len, or the trap (the harness says both)."""
        sigs = self.module.signatures()
        a, b = s.Name(f"{first}.len"), s.Name(f"{other}.len")
        if "cl_lengths" in sigs:
            trap: s.Stmt = s.CallStmt(s.FnCall("cl_lengths", (s.Imm(line), a, b)), line)
        else:
            trap = s.Instr("ud2", (), line)
        return s.If(s.Cond(b, "!=", a, line), (trap,), (), s.BranchProfile(taken=0.0, bounds=True), line, cold=True)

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
        params = {q.name: q.kind for q in f.params}
        declared = {**params, **_declared(f.body, {})}
        it = loop.source if isinstance(loop, s.ForEach) else None
        if isinstance(loop, s.For):
            var, first, last = _counted(loop, line)
        elif it is None:  # for i in lo..hi: a counted loop in each thread, as above
            if loop.options:
                opt = loop.options[0][0]
                raise ParallelError(f"parallel for {loop.var} in lo..hi : sans option ({opt}) ; sur des tranches, "
                                    "for (&o, x) in zip(c, a), le thread garde la boucle vectorisée", line)  # fmt: skip
            var, first, last = loop.var, loop.lo, loop.hi
        else:  # for (&o, x) in zip(c, a): each thread on its own sub-slices
            var = it.binds[0][0] if it.kind == "enumerate" else ""
            first, last = s.Imm(0), s.Imm(0)  # the length, below (zip_shortest: the smallest)
            _iterated(it, declared, line)
        body = loop.body
        inner = _declared(body, {})
        binds = {n for n, _ in it.binds} if it else set()
        used = _names((body, it.when if it else None), set()) - set(inner) - binds - {var}
        used -= {ident.ident} if ident else set()
        if it and (touched := sorted(used & set(it.seqs))):
            raise ParallelError(f"parallel for {it} : {touched[0]} est coupée entre les threads, chaque thread "
                                "n'en a qu'une sous-tranche ; dans le corps, passe par l'élément", line)  # fmt: skip
        captured = {n: declared[n] for n in sorted(used) if n in declared}
        for n, k in captured.items():
            if k not in INTEGERS and not k.startswith(("ptr<", "slice<")):
                raise ParallelError(f"parallel for : '{n}' est {k} ; un thread reçoit des entiers, des pointeurs et "
                                    "des tranches (passe-le par la mémoire)", line)  # fmt: skip
        check = _Check(var, captured, line)
        check.stmts(body, False)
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
        checked = _checked(f.body, p)
        if checked:  # bounds(check) around the loop: the thread checks too
            head.insert(0, s.BoundsMode("check", line))
        sent: list[s.Expr] = []  # the words after the first four, in order

        def pair(n: str, kind_: str) -> tuple[str, str]:
            """A slice as two words: its pointer and its length, named in the thread."""
            ptr, length = f"{tag}_p{len(sent)}", f"{tag}_l{len(sent)}"
            typed = f"ptr<{kind_[6:-1]}>"
            head.append(s.VarDecl(ptr, typed, line, init=s.Convert(typed, _w(4 + len(sent), args))))
            head.append(_decl(length, _w(5 + len(sent), args), line))
            sent.extend((s.Convert("u64", s.Name(f"{n}.ptr")), s.Name(f"{n}.len")))
            return ptr, length

        for n, kind_ in captured.items():
            if kind_.startswith("slice<"):
                ptr, length = pair(n, kind_)
                head.append(s.VarDecl(n, kind_, line, init=s.Range(ptr, s.Imm(0), s.Name(length))))
                continue
            word = _w(4 + len(sent), args)
            head.append(s.VarDecl(n, kind_, line, init=word if kind_ == "u64" else s.Convert(kind_, word)))
            sent.append(s.Convert("u64", s.Name(n)))
        start, end, n_ = f"{tag}_s", f"{tag}_e", f"{tag}_len"
        s_, e_, len_ = s.Name(start), s.Name(end), s.Name(n_)

        def bin_(name: str, op: str, a: s.Expr, b: s.Expr) -> s.Assign:
            return _assign(name, s.BinOp(op, a, b), line)

        a_, b_ = f"{tag}_a", f"{tag}_b"
        whole: list[s.Stmt] = []  # in the caller, before the words: zip_shortest's length
        if it is None:
            each: list[s.Stmt] = [_for(var, s.Name(a_), s.Name(b_), body, line)]
        else:
            lengths: list[s.Expr] = [s.Name(f"{q}.len") for q in it.seqs]
            last = lengths[0]
            if it.kind == "zip_shortest":
                for other in lengths[1:]:
                    last = s.BinOp("min", last, other)
                whole.append(_decl(f"{tag}_whole", last, line))
                last = s.Name(f"{tag}_whole")
            each = []
            for q in dict.fromkeys(it.seqs):
                ptr, _ = pair(q, declared[q])
                each.append(s.VarDecl(q, declared[q], line, init=s.Range(ptr, s.Name(a_), s.Name(b_))))
            if it.kind == "zip" and checked:  # zip's equal lengths, tested once by the caller
                whole += [self._lengths(it.seqs[0], q, line) for q in it.seqs[1:]]
            shifted = body
            if var:  # enumerate: the index in the whole slice, not in the sub-slice
                shifted = map_nodes(body, s.Name, lambda x: s.BinOp("+", x, s.Name(a_)) if x.ident == var else x)
            each.append(dataclasses.replace(loop, body=shifted))
            # an empty block (more threads than elements) skipped: a loop over slices runs at least once
            each = [s.If(s.Cond(s.Name(a_), "<", s.Name(b_), line), tuple(each), (), None, line)]
        run: list[s.Stmt] = [bin_(a_, "+", lo, s_), bin_(b_, "+", lo, e_), *each]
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

        words = 4 + len(sent)
        cells = f"{tag}_cells"
        k = f"{tag}_k"
        out: list[s.Stmt] = [
            *whole,
            s.VarDecl(args, f"[u64; {words}]", line),
            s.VarDecl(cells, "[u64; 16]", line),  # the next cell alone on its line, wherever the array starts
            s.Assign(s.Index(args, s.Imm(0)), "", s.Convert("u64", first), line),
            s.Assign(s.Index(args, s.Imm(1)), "", s.Convert("u64", last), line),
            s.Assign(s.Index(args, s.Imm(2)), "", s.Convert("u64", options["threads"]), line),
            s.Assign(s.Index(cells, s.Imm(8)), "", s.Imm(0), line),
            s.Assign(s.Index(args, s.Imm(3)), "", s.Convert("u64", s.Ref(s.Index(cells, s.Imm(8)))), line),
        ]
        for j, word in enumerate(sent):
            out.append(s.Assign(s.Index(args, s.Imm(4 + j)), "", word, line))
        spawn = s.Spawn(
            s.FnCall(name, (s.Name(k), s.Ref(s.Index(args, s.Imm(0))))),
            (("stack", options.get("stack", s.Imm(STACK))),),
            line,
        )
        out.append(s.Scope((_for(k, s.Imm(0), options["threads"], (spawn,), line),), line, loop_end(loop)))
        return s.If(s.Cond(s.Imm(1), "==", s.Imm(1), line), tuple(out), (), None, line, block=True)


REDUCED = ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64", "f32", "f64")


def _reduce_threads(red: s.Reduction) -> int | None:
    t = dict(red.options).get("threads")
    if t is None:
        return None
    if not isinstance(t, int) or not 2 <= t <= 64:
        raise ParallelError(f"{red.kind}(..., threads = {t}) : un nombre entre 2 et 64, écrit tel quel", red.line)
    return t


def _bare(node: object, var: str) -> bool:
    """var used elsewhere than as a whole index p[var]."""
    if isinstance(node, s.Index):
        return node.index != s.Name(var) and _bare(node.index, var)
    if isinstance(node, s.Name):
        return node.ident == var
    if isinstance(node, (tuple, list)):
        return any(_bare(x, var) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_bare(getattr(node, f.name), var) for f in dataclasses.fields(node))
    return False


def _combine(kind: str, x: str, y: str, line: int) -> s.Stmt:
    """x = x op y: + for sum and count, the larger or the smaller for max and min."""
    if kind in ("sum", "count"):
        return _assign(x, s.BinOp("+", s.Name(x), s.Name(y)), line)
    op = ">" if kind == "max" else "<"
    return s.If(s.Cond(s.Name(y), op, s.Name(x), line), (_assign(x, s.Name(y), line),), (), None, line)


class _Reducer:
    """`s = sum(i in lo..hi, threads = T) body` (#202): T static blocks, each thread's result on a
    line of its own (slot t at 64 bytes from slot t - 1: no two in one line, wherever the array
    starts), combined by the caller in a pairwise tree, (p0 + p1) + (p2 + p3): the same result
    from one run to the next with the same T."""

    def __init__(self, r: _Rewriter) -> None:
        self.r = r

    def reduce(self, red: s.Reduction, f: Any, threads: int) -> s.Stmt:
        line = red.line
        if red.source is not None:
            raise ParallelError(f"{red.kind}(..., threads = {threads}) : sur un intervalle, i in lo..hi", line)
        declared = {**{q.name: q.kind for q in f.params}, **_declared(f.body, {})}
        kind_ = declared.get(red.target)
        if kind_ not in REDUCED:
            raise ParallelError(f"{red.kind}(..., threads = {threads}) : '{red.target}' est {kind_}, un entier ou "
                                "un flottant", line)  # fmt: skip
        used = _names(red.body, set()) - {red.var}
        captured = {n: declared[n] for n in sorted(used) if n in declared}
        for n, k in captured.items():
            if k not in INTEGERS and not k.startswith("ptr<"):
                raise ParallelError(f"{red.kind}(..., threads = {threads}) : '{n}' est {k} ; un thread reçoit des "
                                    "entiers et des pointeurs", line)  # fmt: skip
        stride = 64 // {"u8": 1, "i8": 1, "u16": 2, "i16": 2, "u32": 4, "i32": 4, "f32": 4}.get(kind_, 8)
        tag = f"red{line}"
        args, tid = f"{tag}_args", f"{tag}_t"
        name = f"__red{line}_{f.name}"
        ptr = f"ptr<{kind_}>"

        def nm(x: str) -> s.Name:
            return s.Name(f"{tag}_{x}")

        def bin_(x: str, op: str, a: s.Expr, b: s.Expr) -> s.Assign:
            return _assign(f"{tag}_{x}", s.BinOp(op, a, b), line)

        def block(t_: s.Expr) -> list[s.Stmt]:
            """lo, hi, T read; tag_a..tag_b: thread t_'s block."""
            return [
                _decl(f"{tag}_len", s.BinOp("-", nm("hi"), nm("lo")), line),
                _decl(f"{tag}_per", s.BinOp("+", nm("len"), nm("n")), line),
                bin_("per", "-", nm("per"), s.Imm(1)),
                bin_("per", "/", nm("per"), nm("n")),
                _decl(f"{tag}_s", s.BinOp("*", t_, nm("per")), line),
                _min(f"{tag}_s", nm("len"), line),
                _decl(f"{tag}_e", s.BinOp("+", nm("s"), nm("per")), line),
                _min(f"{tag}_e", nm("len"), line),
                _decl(f"{tag}_a", s.BinOp("+", nm("lo"), nm("s")), line),
                _decl(f"{tag}_b", s.BinOp("+", nm("lo"), nm("e")), line),
            ]

        if _bare(red.body, red.var):
            raise ParallelError(f"{red.kind}(..., threads = {threads}) : {red.var} seulement en indice, p[{red.var}] "
                                "(chaque thread voit ses pointeurs à partir de son bloc)", line)  # fmt: skip
        head: list[s.Stmt] = [
            _decl(f"{tag}_lo", _w(0, args), line),
            _decl(f"{tag}_hi", _w(1, args), line),
            _decl(f"{tag}_n", _w(2, args), line),
            s.VarDecl(f"{tag}_parts", ptr, line, init=s.Convert(ptr, _w(3, args))),
        ]
        rebased: list[s.Stmt] = []
        for k, (n, kk) in enumerate(captured.items()):
            word = _w(4 + k, args)
            if kk.startswith("ptr<"):  # from the block's first element: the loop runs 0..b - a
                head.append(s.VarDecl(f"{tag}_w{k}", kk, line, init=s.Convert(kk, word)))
                rebased.append(s.VarDecl(n, kk, line, init=s.Ref(s.Index(f"{tag}_w{k}", nm("a")))))
            else:
                head.append(s.VarDecl(n, kk, line, init=word if kk == "u64" else s.Convert(kk, word)))
        acc = f"{tag}_acc"
        options = tuple((k, v) for k, v in red.options if k != "threads")
        inner = dataclasses.replace(red, target=acc, lo=s.Imm(0), hi=nm("cnt"), options=options)
        zero: s.Expr = s.FloatLit(0.0) if kind_.startswith("f") else s.Imm(0)
        work = [
            *block(s.Name(tid)),
            *rebased,
            _decl(f"{tag}_cnt", s.BinOp("-", nm("b"), nm("a")), line),
            s.VarDecl(acc, kind_, line, init=zero),
            _decl(f"{tag}_slot", s.BinOp("*", s.Name(tid), s.Imm(stride)), line),
            s.If(
                s.Cond(nm("a"), "<", nm("b"), line),
                (inner, s.Assign(s.Index(f"{tag}_parts", nm("slot")), "", s.Name(acc), line)),
                (),
                None,
                line,
            ),
        ]
        self.r.extra.append(
            s.Function(
                name,
                (s.Param(tid, "u64", line), s.Param(args, "ptr<u64>", line)),
                (*head, *work),
                line,
                module=f.module,
                source=f.source,
            )
        )
        words = 4 + len(captured)
        cells = f"{tag}_cells"
        k = f"{tag}_k"
        out: list[s.Stmt] = [
            s.VarDecl(args, f"[u64; {words}]", line),
            s.VarDecl(cells, f"[u64; {(threads + 1) * 8}]", line),
            s.Assign(s.Index(args, s.Imm(0)), "", s.Convert("u64", red.lo), line),
            s.Assign(s.Index(args, s.Imm(1)), "", s.Convert("u64", red.hi), line),
            s.Assign(s.Index(args, s.Imm(2)), "", s.Imm(threads), line),
            # the slots from the first line boundary in cells (one line to spare): slot 0 not in the
            # line of args, which every thread reads (#610: false sharing once seen)
            _decl(f"{tag}_base", s.Convert("u64", s.Ref(s.Index(cells, s.Imm(0)))), line),
            bin_("base", "+", nm("base"), s.Imm(63)),
            bin_("base", ">>", nm("base"), s.Imm(6)),
            bin_("base", "<<", nm("base"), s.Imm(6)),
            s.Assign(s.Index(args, s.Imm(3)), "", nm("base"), line),
        ]
        for j, n in enumerate(captured):
            out.append(s.Assign(s.Index(args, s.Imm(4 + j)), "", s.Convert("u64", s.Name(n)), line))
        spawn = s.Spawn(s.FnCall(name, (s.Name(k), s.Ref(s.Index(args, s.Imm(0))))), (("stack", s.Imm(STACK)),), line)
        zeroed = (  # the thread's slot known before it writes part of it (a u32 in its qword)
            _decl(f"{tag}_z", s.BinOp("*", s.Name(k), s.Imm(8)), line),
            s.Assign(s.Index(cells, nm("z")), "", s.Imm(0), line),
            spawn,
        )
        out.append(s.Scope((_for(k, s.Imm(0), s.Imm(threads), zeroed, line),), line, line))
        # the caller: how many blocks are not empty (a suffix of the threads has none), then the tree
        out += [
            _decl(f"{tag}_lo", red.lo, line),
            _decl(f"{tag}_hi", red.hi, line),
            _decl(f"{tag}_n", s.Imm(threads), line),
            *block(s.Imm(0)),
            _decl(f"{tag}_m", s.Imm(0), line),
            s.If(
                s.Cond(nm("per"), "!=", s.Imm(0), line),
                (
                    bin_("m", "+", nm("len"), nm("per")),
                    bin_("m", "-", nm("m"), s.Imm(1)),
                    bin_("m", "/", nm("m"), nm("per")),
                ),
                (),
                None,
                line,
            ),
            s.VarDecl(f"{tag}_parts", ptr, line, init=s.Convert(ptr, _w(3, args))),
            _decl(f"{tag}_step", s.Imm(1), line),
            _decl(f"{tag}_i", s.Imm(0), line),
            _decl(f"{tag}_j", s.Imm(0), line),
            _decl(f"{tag}_p", s.Imm(0), line),
            _decl(f"{tag}_q", s.Imm(0), line),
            _decl(f"{tag}_twice", s.Imm(0), line),
            s.VarDecl(f"{tag}_x", kind_, line, init=zero),
            s.VarDecl(f"{tag}_y", kind_, line, init=zero),
            s.While(
                s.Cond(nm("step"), "<", nm("m"), line),
                (
                    _assign(f"{tag}_i", s.Imm(0), line),
                    bin_("twice", "*", nm("step"), s.Imm(2)),
                    bin_("j", "+", nm("i"), nm("step")),
                    s.While(
                        s.Cond(nm("j"), "<", nm("m"), line),
                        (
                            bin_("p", "*", nm("i"), s.Imm(stride)),
                            bin_("q", "*", nm("j"), s.Imm(stride)),
                            _assign(f"{tag}_x", s.Index(f"{tag}_parts", nm("p")), line),
                            _assign(f"{tag}_y", s.Index(f"{tag}_parts", nm("q")), line),
                            _combine(red.kind, f"{tag}_x", f"{tag}_y", line),
                            s.Assign(s.Index(f"{tag}_parts", nm("p")), "", nm("x"), line),
                            bin_("i", "+", nm("i"), nm("twice")),
                            bin_("j", "+", nm("i"), nm("step")),
                        ),
                        (),
                        line,
                    ),
                    bin_("step", "*", nm("step"), s.Imm(2)),
                ),
                (),
                line,
            ),
            _assign(red.target, zero, line),
            s.If(
                s.Cond(nm("m"), "!=", s.Imm(0), line),
                (_assign(red.target, s.Index(f"{tag}_parts", s.Imm(0)), line),),
                (),
                None,
                line,
            ),
        ]
        return s.If(s.Cond(s.Imm(1), "==", s.Imm(1), line), tuple(out), (), None, line, block=True)


def loop_end(loop: s.For | s.ForEach) -> int:
    return max((getattr(x, "line", loop.line) for x in loop.body), default=loop.line)


def _threaded(node: object) -> bool:
    if isinstance(node, s.Reduction):
        return any(k == "threads" for k, _ in node.options)
    if isinstance(node, (tuple, list)):
        return any(_threaded(x) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_threaded(getattr(node, f.name)) for f in dataclasses.fields(node))
    return False


def rewrite(module: s.Module) -> s.Module:
    """Each parallel for of the functions as a scope of spawns and one function per loop; each
    reduction with `threads = T` as T blocks and a tree (#202)."""
    if not _contains(module.functions, s.Parallel) and not _threaded(module.functions):
        return module
    r = _Rewriter(module)
    red = _Reducer(r)
    functions = []
    for f in module.functions:

        def one(p: s.Parallel, f: s.Function = f) -> s.Stmt:
            return r.parallel(p, f)

        def reduce(x: s.Reduction, f: s.Function = f) -> s.Stmt:
            t = _reduce_threads(x)
            return x if t is None else red.reduce(x, f, t)

        body = map_nodes(f.body, s.Parallel, one)
        functions.append(dataclasses.replace(f, body=map_nodes(body, s.Reduction, reduce)))
    return dataclasses.replace(module, functions=[*functions, *r.extra])


def _contains(node: object, cls: type) -> bool:
    if isinstance(node, cls):
        return True
    if isinstance(node, (tuple, list)):
        return any(_contains(x, cls) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_contains(getattr(node, f.name), cls) for f in dataclasses.fields(node))
    return False
