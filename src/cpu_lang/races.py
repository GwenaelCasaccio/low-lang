"""`cpu-lang test --helgrind` / `--drd` (#92): the test binary under one of valgrind's race
detectors. They follow pthreads and the instructions; cpu-lang's threads, locks and atomics are
none of the first, so the test binary tells them what each one means, by client requests
(`cl_hg(request, a, b)`, lib/harness/valgrind_*.s), and only that binary:

- a thread's end, before its join (the kernel says it through a futex, which they do not follow):
  happens-before on its control block after its function (cl_clone3, codegen.TOLD_END), and
  happens-after on it once thread_join saw it gone (std.thread, `comptime if (CL_RACES == 1)`);
- a lock section (parser._told): its own words not checked (atomics, the waiting loads), then
  "acquired" after it is taken, "released" before it is given back: what it guards is checked
  against it, and Helgrind sees the order locks are taken in. The lock's name for them is its
  address + 1: never the cell of an atomic told below (DRD refuses one address for both);
- an atomic (told_atomics, here): its cell not checked; a store that releases (release, seq_cst)
  says happens-before on the cell first, a load that acquires (acquire, seq_cst) says
  happens-after on it next. A flag published by a release store then orders what the reader
  does after its acquire load, as the processor does. A lock's own cas and store (their role)
  are not: the section says it.

Helgrind and DRD read the same numbers for all of them but the unchecked range, which has one
of each: both are said.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from cpu_lang import syntax as s

HG_ACQUIRED, HG_RELEASED = 0x48470111, 0x48470112  # ANNOTATE_RWLOCK_ACQUIRED / _RELEASED
HG_BEFORE, HG_AFTER = 0x48470121, 0x48470122  # ANNOTATE_HAPPENS_BEFORE / _AFTER
HG_UNTRACKED, DRD_SUPPRESSED = 0x48470127, 0x44520002  # VALGRIND_HG_DISABLE_CHECKING, DRD_IGNORE_VAR

WRITES = ("atomic_store", "atomic_add", "cas", "atomic_swap")
READS = ("atomic_load", "atomic_add", "cas", "atomic_swap")


def lock_name(cell: s.Expr) -> s.Expr:
    """The lock of cell, for Helgrind and DRD: its address + 1 (see above)."""
    return s.BinOp("+", s.Convert("u64", s.Ref(cell)), s.Imm(1))


def tell(request: int, a: s.Expr, b: s.Expr, line: int) -> s.CallStmt:
    return s.CallStmt(s.FnCall("cl_hg", (s.Imm(request), a, b)), line)


def unchecked(addr: s.Expr, size: int, line: int) -> list[s.CallStmt]:
    """`size` bytes from addr not checked, by either tool."""
    return [tell(r, addr, s.Imm(size), line) for r in (HG_UNTRACKED, DRD_SUPPRESSED)]


def told_atomics(module: s.Module) -> s.Module:
    """Each atomic of the module's functions told to Helgrind and DRD (see above)."""
    functions = [dataclasses.replace(f, body=_block(f.body)) if not f.extern else f for f in module.functions]
    return dataclasses.replace(module, functions=functions)


def _block(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
    out: list[s.Stmt] = []
    for given in stmts:
        st = _inner(given)
        a = st.value if isinstance(st, s.Assign) and isinstance(st.value, s.Atomic) else None
        if a is None or a.fn not in WRITES + READS or not a.args:
            out.append(st)
            continue
        line = st.line
        addr = s.Convert("u64", s.Ref(a.args[0]))
        out += unchecked(addr, 8, line)
        if a.role:  # a lock's own: told by its section (parser._told)
            out.append(st)
            continue
        if a.fn in WRITES and a.order in ("release", "seq_cst"):
            out.append(tell(HG_BEFORE, addr, s.Imm(0), line))
        out.append(st)
        if a.fn in READS and a.order in ("consume", "acquire", "seq_cst"):
            out.append(tell(HG_AFTER, addr, s.Imm(0), line))
    return tuple(out)


def _inner(st: Any) -> Any:
    """st with its blocks told too (if, loops, match arms)."""
    if not dataclasses.is_dataclass(st) or isinstance(st, type):
        return st
    changes: dict[str, Any] = {}
    for f in dataclasses.fields(st):
        v = getattr(st, f.name)
        if isinstance(v, tuple) and v and all(isinstance(x, s.Arm) for x in v):
            changes[f.name] = tuple(dataclasses.replace(x, body=_block(x.body)) for x in v)
        elif isinstance(v, tuple) and v and all(hasattr(x, "line") and not isinstance(x, s.Expect) for x in v):
            changes[f.name] = _block(v)
    return dataclasses.replace(st, **changes) if changes else st
