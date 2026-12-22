"""The stack a thread needs (#190), and the spawns that cost more than they bring.

`spawn(stack = N) f(...)` is refused when f may use more than N bytes, and the size found is
written in the assembly, at the top of `__spawn_f`. A spawned function with neither a loop nor a
call is said to cost less than the thread it runs in.

What a function takes, read from its code: the return address (x86-64), its pushes, its
`sub rsp, k` / `sub sp, sp, k` / `stp x29, x30, [sp, -k]!`, the red zone below rsp it writes
(x86-64), the bound of its `on stack @max(N)` arrays (#373), then the most any function it calls
takes. Unknown when it calls through a pointer,
calls the libc, or calls itself (directly or not): the size given is then not checked, a warning
says so; the guard below the stack (1 MiB, #375) still stops an overflow (a SIGSEGV, not a
corruption): an `on stack` array that could jump over it is probed page by page (probes.py).
"""

from __future__ import annotations

from cpu_lang import syntax as s
from cpu_lang.ir import Diagnostic, ImmOp, IrFunction, IrInstr, IrLoop, IrNode, LabelOp, Level, MemOp, RegOp

TOP = 64  # the words thread_make lays at the top: the function, six arguments, one empty word
OWN = {
    "cl_clone3": {"x86_64": 8, "aarch64": 0},
    "cl_tls_init": {"x86_64": 8, "aarch64": 0},
    # the guard heap of the test harness (tests.cl, #85), reached from std.alloc under cpu-lang
    # test: bounds, checked against the harness compiled (tests/test_guard_heap.py)
    "cl_site": {"x86_64": 16, "aarch64": 16},
    "cl_guard_alloc": {"x86_64": 512, "aarch64": 512},
    "cl_guard_free": {"x86_64": 512, "aarch64": 512},
    # the report of a check that fails (`@branch(check) if (...) { ud2 }`, std.handle, std.epoch):
    # under cpu-lang test, the trap becomes a call to it (testing._assumed)
    "cl_shape": {"x86_64": 128, "aarch64": 160},
    # the client request of valgrind (valgrind_*.s, #84), written without a frame
    "cl_vg": {"x86_64": 8, "aarch64": 0},
    # a request of Helgrind / DRD (valgrind_*.s, #92): its six words, and the return address
    "cl_hg": {"x86_64": 64, "aarch64": 48},
}  # the compiler's own code: its return address, or a bound of its stack


# what a thread costs, created then joined (examples/threads.cl, spawn_cost): the threshold below
# which a spawn loses
SPAWN_COST = "environ 11 µs (mmap, clone3, futex, munmap ; i7-1260P, Golden Cove)"


def _all(nodes: list[IrNode]) -> list[IrNode]:
    out: list[IrNode] = []
    for n in nodes:
        out.append(n)
        if isinstance(n, IrLoop):
            out += _all(n.body)
    return out


def _instrs(nodes: list[IrNode]) -> list[IrInstr]:
    out: list[IrInstr] = []
    for n in nodes:
        if isinstance(n, IrInstr):
            out.append(n)
        elif isinstance(n, IrLoop):
            out += _instrs(n.body)
    return out


def _imm(op: object) -> int:
    return op.value if isinstance(op, ImmOp) and isinstance(op.value, int) else 0


def own_bytes(fn: IrFunction) -> int:
    """The bytes of stack fn itself takes, below what its caller had."""
    code = _instrs(fn.body)
    if fn.target == "aarch64":
        frame = 0
        for i in code:
            ops = i.operands
            if i.mnemonic == "stp" and len(ops) == 3 and isinstance(ops[2], MemOp) and ops[2].size == "!":
                frame += -ops[2].disp
            elif i.mnemonic == "sub" and ops and isinstance(ops[0], RegOp) and ops[0].name == "xsp" and not _alloca(i):
                frame += _imm(ops[-1])
        return frame + fn.stack_arrays
    total = 8  # the return address the call pushed
    red = 0
    for i in code:
        ops = i.operands
        if i.mnemonic == "push":
            total += 8
        elif i.mnemonic == "sub" and len(ops) == 2 and isinstance(ops[0], RegOp) and ops[0].name == "rsp":
            total += 0 if _alloca(i) else _imm(ops[1])
        for op in ops:
            if isinstance(op, MemOp) and op.base == "rsp" and op.index is None and op.disp < 0:
                red = max(red, -op.disp)
    return total + red + fn.stack_arrays


def _alloca(i: IrInstr) -> bool:
    """The sub of an `on stack @max(N)` array (#373): counted by its bound, fn.stack_arrays."""
    return "stack_alloc(" in (i.origin or "")


def _callees(fn: IrFunction) -> list[str | None]:
    """The functions fn calls; None: one it cannot name (a call through a register)."""
    out: list[str | None] = []
    for i in _instrs(fn.body):
        tail = getattr(i, "tail", False) and i.mnemonic in ("jmp", "b")
        if i.mnemonic in ("call", "bl", "blr") or tail:
            target = i.operands[0] if i.operands else None
            out.append(target.label if isinstance(target, LabelOp) else None)
    return out


def needs(functions: list[IrFunction]) -> dict[str, int | str]:
    """Each function's stack, with what it calls: bytes, or why it is not known."""
    by_name = {f.name: f for f in functions}
    found: dict[str, int | str] = {}

    def need(name: str, path: tuple[str, ...]) -> int | str:
        if name in found:
            return found[name]
        if name in path:
            return f"{name} s'appelle lui-même"
        if name in OWN:
            target = functions[0].target if functions else "x86_64"
            return OWN[name][target]
        fn = by_name.get(name)
        if fn is None:
            return f"{name} n'est pas une fonction du programme"
        deepest = 0
        for callee in _callees(fn):
            if callee is None:
                found[name] = f"{name} appelle par un pointeur"
                return found[name]
            got = need(callee, (*path, name))
            if isinstance(got, str):
                found[name] = got
                return got
            deepest = max(deepest, got)
        found[name] = own_bytes(fn) + deepest
        return found[name]

    for f in functions:
        need(f.name, ())
    return found


PINNED = {"pcore": "golden_cove", "ecore": "gracemont"}  # x86-64, Alder Lake: the model of each kind


def _pinned(functions: list[IrFunction], spawns: tuple[s.SpawnSite, ...]) -> list[Diagnostic]:
    """A function every spawn pins to one kind of core: simulated and measured on that core (#191)."""
    diags: list[Diagnostic] = []
    target = functions[0].target if functions else "x86_64"
    kinds: dict[str, set[str | None]] = {}
    for site in spawns:
        if site.pin == "ecore" and target != "x86_64":
            why = f"spawn {site.function} : pin = ecore, mais {target} n'a qu'une sorte de cœur"
            diags.append(Diagnostic(Level.ERROR, site.line, f"{why} ; écris pcore(i) ou pcore(*)", file=site.source))
        kinds.setdefault(site.function, set()).add(site.pin)
    for f in functions:
        pins = kinds.get(f.name, set())
        if target == "x86_64" and len(pins) == 1 and (pin := next(iter(pins))) in PINNED:
            f.core = PINNED[pin]  # pin = auto: placement.py decides
    return diags


def check(
    functions: list[IrFunction], spawns: tuple[s.SpawnSite, ...], consts: dict[str, int], tls: int = 0
) -> list[Diagnostic]:
    """Each spawn against what its function needs, plus its `tls var` block (tls bytes, taken at the
    bottom of its stack: codegen.tls_block); the size found noted at the top of __spawn_f."""
    diags: list[Diagnostic] = []
    if not spawns:
        return diags
    found = needs(functions)
    by_name = {f.name: f for f in functions}
    diags += _pinned(functions, spawns)
    for site in spawns:
        wrapper = by_name.get(f"__spawn_{site.function}")
        if wrapper is None:
            continue
        f = by_name.get(site.function)
        if f is not None and not any(isinstance(n, IrLoop) for n in _all(f.body)) and not _callees(f):
            diags.append(Diagnostic(Level.WARNING, site.line, f"spawn {site.function} : {site.function} n'a ni boucle "
                                    f"ni appel, quelques cycles ; créer et attendre un thread en coûte {SPAWN_COST}",
                                    file=site.source))  # fmt: skip
        need = found.get(wrapper.name, "")
        given = site.stack.value if isinstance(site.stack, s.Imm) else None
        if isinstance(site.stack, s.Name):
            given = consts.get(site.stack.ident)
        if isinstance(need, str):
            diags.append(Diagnostic(Level.WARNING, site.line, f"spawn {site.function} : la pile ne se calcule pas "
                                    f"({need}) : stack = {site.stack} non vérifié", file=site.source))  # fmt: skip
            continue
        args = f"{TOP} pour ses arguments" + (f", {tls} pour ses tls var" if tls else "")
        note = f"pile : {site.function} (et __spawn_{site.function}) prend au plus {need} octets, et {args}"
        if note not in wrapper.fused:
            wrapper.fused = (*wrapper.fused, note)
        least = need + TOP + tls
        if given is None:
            why = f"spawn {site.function} : stack = {site.stack} n'est pas une constante : {least} octets au moins"
            diags.append(Diagnostic(Level.WARNING, site.line, f"{why}, non vérifié", file=site.source))
        elif given < least:
            diags.append(Diagnostic(Level.ERROR, site.line, f"spawn {site.function} : stack = {given}, il en faut "
                                    f"{least} ({need} pour {site.function} et ce qu'il appelle, {args})",
                                    file=site.source))  # fmt: skip
    return diags
