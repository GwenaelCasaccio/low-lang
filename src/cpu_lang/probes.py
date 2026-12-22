"""Stack probes (#375): an `on stack @max(N)` array that could jump over the guard under a stack
is probed first, one write per page, in order.

Nothing is mapped for target.stack_guard bytes under a stack (Linux keeps stack_guard_gap under
the main stack, std.thread reserves as much under its own). A function whose arrays take less
than that, bounds added (N elements of T each, 63 for the alignment), moves the stack pointer
down without a probe: past the end of the stack, it lands in the guard, and the next access
faults (a SIGSEGV, not a corruption). A function whose arrays may take more has each of them
probed before it is taken:

    var _probe1: u64 = stack_save()          // the stack pointer, not moved yet
    var _probe1_left: u64 = n                // at most N: more goes to stack_alloc's trap
    if (_probe1_left > N) { _probe1_left = N }
    _probe1_left = _probe1_left * size_of(T)
    while (_probe1_left > 4096) {
        _probe1 -= 4096
        _probe1_left -= 4096
        stack_probe(_probe1)                 // mov qword [p], 0 ; str xzr, [x]
    }
    buf = stack_alloc(n, N)

The pages are touched from the top down, under the stack pointer (dead memory: nothing to keep
there), so the first one past the end faults in the guard. The rule is fixed, written in the
report (f.sites), and the probes are a loop the simulator counts like any other.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from cpu_lang import syntax as s
from cpu_lang.target import Target

PAGE = 4096


def _bound(st: s.Assign, kinds: dict[str, str], sizes: dict[str, int]) -> int:
    """The bytes an array takes at most: N elements and the alignment on 64 bytes."""
    assert isinstance(st.value, s.Atomic) and isinstance(st.target, s.Name)
    most = st.value.args[1]
    kind = kinds.get(st.target.ident, "ptr<u64>")
    return (most.value if isinstance(most, s.Imm) else 0) * sizes.get(kind[4:-1], 8) + 63


def _allocs(body: object) -> list[s.Assign]:
    found: list[s.Assign] = []
    stack: list[Any] = [body]
    while stack:
        x = stack.pop()
        if isinstance(x, s.Assign) and isinstance(x.value, s.Atomic) and x.value.fn == "stack_alloc":
            found.append(x)
        elif isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return found


def _decls(body: object) -> dict[str, str]:
    out: dict[str, str] = {}
    stack: list[Any] = [body]
    while stack:
        x = stack.pop()
        if isinstance(x, s.VarDecl):
            out[x.name] = x.kind
        if isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return out


def _probe(st: s.Assign, k: int, size: int) -> list[s.Stmt]:
    """The probes before one array: n taken at most @max (more goes to stack_alloc's trap), its
    pages touched from the top down. Written as the parser writes a while: if, then do-while."""
    assert isinstance(st.value, s.Atomic)
    at, left, line = f"_probe{k}", f"_probe{k}_left", st.line
    count, most = st.value.args
    if isinstance(count, s.Imm):
        bytes_: s.Expr = s.Imm(min(count.value, most.value if isinstance(most, s.Imm) else count.value) * size)
        clamp: list[s.Stmt] = []
    else:
        bytes_ = s.BinOp("*", s.Name(left), s.Imm(size))
        clamp = [
            s.VarDecl(left, "u64", line, None, count),
            s.If(s.Cond(s.Name(left), ">", most, line), (s.Assign(s.Name(left), "", most, line),), (), None, line),
        ]
    test = s.Cond(s.Name(left), ">", s.Imm(PAGE), line)
    body = (
        s.Assign(s.Name(at), "-", s.Imm(PAGE), line),
        s.Assign(s.Name(left), "-", s.Imm(PAGE), line),
        s.Assign(s.Values(()), "", s.Atomic("stack_probe", (s.Name(at),)), line),
    )
    start = (
        [s.VarDecl(left, "u64", line, None, bytes_)]
        if not clamp
        else [*clamp, s.Assign(s.Name(left), "", bytes_, line)]
    )
    return [
        s.VarDecl(at, "u64", line),
        s.Assign(s.Name(at), "", s.Atomic("stack_save", ()), line),
        *start,
        s.If(test, (s.Loop(body, test, (), line),), (), None, line),
    ]


def insert(module: s.Module, target: Target, sizes: dict[str, int]) -> s.Module:
    """The probes of the functions whose arrays may jump over the guard; the rule said in f.sites."""
    functions = []
    for f in module.functions:
        allocs = _allocs(f.body)
        if not allocs:
            functions.append(f)
            continue
        kinds = _decls(f.body)
        total = sum(_bound(a, kinds, sizes) for a in allocs)
        guard = target.stack_guard
        if total < guard:
            why = f"{total} octets au plus, moins que la garde ({guard >> 10} Kio) : pas de sondage"
            sites = tuple((a.line, str(a.target), why) for a in allocs)
            functions.append(dataclasses.replace(f, sites=(*f.sites, *sites)))
            continue
        ids = {id(a): k for k, a in enumerate(allocs, 1)}

        def block(stmts: tuple[Any, ...], ids: dict[int, int] = ids, kinds: dict[str, str] = kinds) -> tuple[Any, ...]:
            out: list[Any] = []
            for st in stmts:
                if id(st) in ids:
                    assert isinstance(st.target, s.Name)
                    size = sizes.get(kinds.get(st.target.ident, "ptr<u64>")[4:-1], 8)
                    out.extend(_probe(st, ids[id(st)], size))
                out.append(st)
            return tuple(out)

        why = f"{total} octets au plus, la garde en a {guard >> 10} Kio : sondé, une écriture par page (4096 octets)"
        notes = [(a.line, str(a.target), why) for a in allocs]
        functions.append(dataclasses.replace(f, body=_blocks(f.body, block), sites=(*f.sites, *notes)))
    return dataclasses.replace(module, functions=functions)


def _blocks(node: Any, fn: Any) -> Any:
    """Each tuple of statements under node rebuilt by fn, innermost first."""
    if isinstance(node, tuple):
        items = tuple(_blocks(x, fn) for x in node)
        node = node if all(a is b for a, b in zip(items, node, strict=True)) else items
        return fn(node) if node and all(hasattr(x, "line") for x in node) else node
    if dataclasses.is_dataclass(node) and not isinstance(node, type) and hasattr(node, "line"):
        changed = {}
        for fld in dataclasses.fields(node):
            old = getattr(node, fld.name)
            new = _blocks(old, fn)
            if new is not old:
                changed[fld.name] = new
        return dataclasses.replace(node, **changed) if changed else node
    return node
