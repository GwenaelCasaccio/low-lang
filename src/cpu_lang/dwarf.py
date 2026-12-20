"""DWARF for gdb: functions, parameters and variables, where the allocator put them.

`build` emits `.file` / `.loc` (the line table, written by the assembler); this module adds
`.debug_info` and `.debug_abbrev`, written by hand as gcc does: a compile unit, a subprogram
per function, and for each variable its type and its place, which the compiler knows
exactly: a register for the whole function (`DW_OP_reg`), or a slot of the frame
(`[rsp + k]` after the prologue: `DW_OP_breg7`). Described as C, so that gdb evaluates
`print m->slots[i].value` or `print buf[3]`.

Limits (said in docs/reference-fr.md): a register shared by two variables whose lives do not overlap
shows the value of the one that is live; in the prologue (before the copies and the pushes)
a variable is not yet in its place; vectors (f32x8...) are not described.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from cpu_lang import exprs
from cpu_lang.ir import IrFunction, IrInstr, IrLoop, IrNode, Program
from cpu_lang.registers import reg_info

# System V x86-64 DWARF register numbers
_GPR = ["rax", "rdx", "rcx", "rbx", "rsi", "rdi", "rbp", "rsp", *(f"r{n}" for n in range(8, 16))]
DW_REG = {name: k for k, name in enumerate(_GPR)}
DW_REG |= {f"zmm{n}": (17 + n if n < 16 else 67 + n - 16) for n in range(32)}  # xmm0..15, then xmm16..31

# tags, attributes, forms
_TAG = {"cu": 0x11, "base": 0x24, "ptr": 0x0F, "struct": 0x13, "member": 0x0D, "array": 0x01, "range": 0x21,
        "sub": 0x2E, "param": 0x05, "var": 0x34}  # fmt: skip
_ABBREVS: list[tuple[str, bool, list[tuple[int, int]]]] = [  # (tag, children, [(attribute, form)])
    ("cu", True, [(0x25, 0x08), (0x13, 0x05), (0x03, 0x08), (0x1B, 0x08), (0x11, 0x01), (0x12, 0x07), (0x10, 0x17)]),
    ("base", False, [(0x03, 0x08), (0x3E, 0x0B), (0x0B, 0x0B)]),  # name, encoding, byte_size
    ("ptr", False, [(0x0B, 0x0B), (0x49, 0x13)]),  # byte_size, type
    ("ptr", False, [(0x0B, 0x0B)]),  # void *
    ("struct", True, [(0x03, 0x08), (0x0B, 0x0F)]),  # name, byte_size
    ("member", False, [(0x03, 0x08), (0x49, 0x13), (0x38, 0x0F)]),  # name, type, offset
    ("array", True, [(0x49, 0x13)]),
    ("range", False, [(0x37, 0x0F)]),  # count
    # external, name, decl_file, decl_line, low_pc, high_pc (length), type
    ("sub", True, [(0x3F, 0x19), (0x03, 0x08), (0x3A, 0x0F), (0x3B, 0x0F), (0x11, 0x01), (0x12, 0x07), (0x49, 0x13)]),
    ("sub", True, [(0x3F, 0x19), (0x03, 0x08), (0x3A, 0x0F), (0x3B, 0x0F), (0x11, 0x01), (0x12, 0x07)]),
    ("param", False, [(0x03, 0x08), (0x3A, 0x0F), (0x3B, 0x0F), (0x49, 0x13), (0x02, 0x18)]),
    ("var", False, [(0x03, 0x08), (0x3A, 0x0F), (0x3B, 0x0F), (0x49, 0x13), (0x02, 0x18)]),
    # in a register: valid over a range only (a location list in .debug_loc)
    ("param", False, [(0x03, 0x08), (0x3A, 0x0F), (0x3B, 0x0F), (0x49, 0x13), (0x02, 0x17)]),
    ("var", False, [(0x03, 0x08), (0x3A, 0x0F), (0x3B, 0x0F), (0x49, 0x13), (0x02, 0x17)]),
    ("array", True, [(0x49, 0x13), (0x2107, 0x19)]),  # DW_AT_GNU_vector: f32x8, gdb prints its lanes
]
(CU, BASE, PTR, VOID_PTR, STRUCT, MEMBER, ARRAY, RANGE, SUB, SUB_VOID, PARAM, VAR, PARAM_LIST, VAR_LIST,
 VECTOR) = range(1, 16)  # fmt: skip

DW_ATE_BOOLEAN, DW_ATE_FLOAT, DW_ATE_SIGNED, DW_ATE_UNSIGNED = 0x02, 0x04, 0x05, 0x07
DW_LANG_C99 = 0x0C


def end_label(fn: IrFunction) -> str:
    return f".Ldbg_end_{fn.name}"


@dataclass
class Plan:
    """Where each register variable holds its value: over its live range as the allocator
    computed it (the statements from its definition to its last use, a loop it lives across
    included), which is where the allocator kept its register for it. Elsewhere the register
    may hold another variable, or what a call left there: gdb says <optimized out> rather
    than show it."""

    ranges: dict[str, list[tuple[str, str]]]  # variable -> [(start label, end label)]; []: never valid
    marks: dict[int, str]  # id(instruction) -> label to emit before it


CALLER_SAVED = frozenset({"rax", "rcx", "rdx", "rsi", "rdi", "r8", "r9", "r10", "r11"})
CFI_UNDEFINED = ("rcx", "rdx", "rsi", "rdi", "r8", "r9", "r10", "r11", *(f"xmm{n}" for n in range(16)))


def plan(fn: IrFunction) -> Plan:
    instrs: list[IrInstr] = []

    def walk(nodes: list[IrNode]) -> None:
        for n in nodes:
            if isinstance(n, IrInstr):
                instrs.append(n)
            elif isinstance(n, IrLoop):
                walk(n.body)

    walk(fn.body)
    # the statement of each instruction; a loop test or an epilogue (-1) belongs with the one before
    at: list[int | None] = []
    current: int | None = None
    for i in instrs:
        if i.pos is not None and i.pos >= 0:
            current = i.pos
        at.append(current)
    body = next((k for k, p in enumerate(at) if p is not None), len(instrs))  # after the prologue
    params = {v for v, _, _, param in fn.variables if param}
    marks: dict[int, str] = {}

    def label(k: int) -> str:
        if k >= len(instrs):
            return end_label(fn)
        return marks.setdefault(id(instrs[k]), f".Ldbg_{fn.name}_{k}")

    ranges: dict[str, list[tuple[str, str]]] = {}
    for name in (v for v, *_ in fn.variables if _place(fn, v) is not None):
        if fn.spans is None:  # live ranges unknown (goto): each variable has its own place
            ranges[name] = [(label(body), label(len(instrs)))]
            continue
        span = fn.spans.get(name)
        if span is None:
            ranges[name] = []
            continue
        info = reg_info(fn.names[name]) if name in fn.names else None  # None: in memory, kept across calls
        caller_saved = info is not None and (info.canonical in CALLER_SAVED or info.canonical.startswith("zmm"))
        where = (fn.segments or {}).get(name) or (span,)  # exactly: holes where its register serves another
        valid = [False] * len(instrs)
        for n, (lo, end) in enumerate(where):
            hi = end
            if info is None and n == len(where) - 1:  # a slot of its own in the frame: its last value stays
                hi = max((p for p in at if p is not None), default=end)
            for k, p in enumerate(at):
                if p is None:
                    continue
                if name in params and n == 0:
                    valid[k] = valid[k] or p <= hi
                elif lo < p <= hi:
                    valid[k] = True  # at lo: the statement that gives it its value
            if not (name in params and n == 0) and any(at[k] == lo for k in range(len(instrs))):
                # its definition: valid after the last instruction of the defining statement
                last = max(k for k in range(len(instrs)) if at[k] == lo)
                for k in range(last + 1, len(instrs)):
                    if at[k] is not None and at[k] == lo:
                        valid[k] = True
            if caller_saved:  # its last statement: until a call there overwrites the register
                calls = [k for k in range(len(instrs)) if at[k] == hi and instrs[k].mnemonic == "call"]
                for k in (k for k in range(len(instrs)) if at[k] == hi and calls and k > calls[0]):
                    valid[k] = False  # the call itself: still there (the caller's frame: .cfi_undefined)
        pieces: list[tuple[str, str]] = []
        k = 0
        while k < len(instrs):
            if valid[k]:
                j = k
                while j < len(instrs) and valid[j]:
                    j += 1
                pieces.append((label(k), label(j)))
                k = j
            else:
                k += 1
        ranges[name] = pieces
    return Plan(ranges, marks)


@dataclass
class _Types:
    """Type DIEs, each once, labelled `.Ldbg_tN`; emitted after the functions."""

    out: list[str] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)

    def ref(self, kind: str) -> str | None:
        """Label of the DIE of `kind`, None if gdb is not told about it (a vector)."""
        if kind in self.labels:
            return self.labels[kind]
        label = f".Ldbg_t{len(self.labels)}"
        self.labels[kind] = label  # before the parts: a struct may point to itself (ptr<Node> in Node)
        body = self._die(kind)
        if body is None:
            del self.labels[kind]
            return None
        self.out += [f"{label}:", *body]
        return label

    def _die(self, kind: str) -> list[str] | None:
        if reg_info(kind) is not None:  # `p: rdi`: a register named as the type, 64 bits
            kind = "u64"
        if kind == "ptr" or kind.startswith("fn("):
            return [f"    .uleb128 {VOID_PTR}", "    .byte 8"]
        if kind.startswith("ptr<") and kind.endswith(">"):
            target = self.ref(kind[4:-1])
            if target is None:
                return [f"    .uleb128 {VOID_PTR}", "    .byte 8"]
            return [f"    .uleb128 {PTR}", "    .byte 8", f"    .long {target} - .Ldbg_info"]
        if kind.startswith("[") and kind.endswith("]") and "; " in kind:
            elem, count = kind[1:-1].split("; ")
            target = self.ref(elem)
            if target is None or not count.isdigit():
                return None
            return [f"    .uleb128 {ARRAY}", f"    .long {target} - .Ldbg_info", f"    .uleb128 {RANGE}",
                    f"    .uleb128 {count}", "    .byte 0"]  # fmt: skip
        if kind in exprs.STRUCTS:
            return self._struct(kind)
        if kind == "bool":
            return [f"    .uleb128 {BASE}", '    .string "bool"', f"    .byte {DW_ATE_BOOLEAN}", "    .byte 1"]
        t = exprs.TYPES.get(kind)
        if t is None:
            return None
        if t.elem is not None and not t.scalar:  # f32x8 in ymm1: a vector of 8 floats (DW_OP_reg18 + 32 bytes: ymm1)
            target = self.ref(t.elem)
            if target is None or t.elem not in exprs.ELEM_SIZE:
                return None
            lanes = t.bits // (8 * exprs.ELEM_SIZE[t.elem])
            return [f"    .uleb128 {VECTOR}", f"    .long {target} - .Ldbg_info", f"    .uleb128 {RANGE}",
                    f"    .uleb128 {lanes}", "    .byte 0"]  # fmt: skip
        encoding = DW_ATE_FLOAT if t.scalar else (DW_ATE_SIGNED if t.signed else DW_ATE_UNSIGNED)
        size = (32 if t.elem == "f32" else 64) // 8 if t.scalar else t.width // 8
        return [f"    .uleb128 {BASE}", f'    .string "{kind}"', f"    .byte {encoding}", f"    .byte {size}"]

    def _struct(self, name: str) -> list[str]:
        fields = {k: v for k, v in exprs.STRUCTS[name].items() if "." not in k}
        fields |= {k: v for k, v in exprs.SUBSTRUCTS.get(name, {}).items() if "." not in k}  # a struct inside
        size = exprs.ELEM_SIZE.get(name, 0)
        out = [f"    .uleb128 {STRUCT}", f'    .string "{name}"', f"    .uleb128 {size}"]
        for fname, (fkind, offset) in sorted(fields.items(), key=lambda kv: kv[1][1]):
            target = self.ref(fkind)
            if target is not None:
                out += [f"    .uleb128 {MEMBER}", f'    .string "{fname}"', f"    .long {target} - .Ldbg_info",
                        f"    .uleb128 {offset}"]  # fmt: skip
        return [*out, "    .byte 0"]


def _register(fn: IrFunction, name: str) -> list[int] | None:
    """DW_OP_reg of the register of `name`, None if it is not in a register."""
    if name in fn.names and (info := reg_info(fn.names[name])) is not None and info.canonical in DW_REG:
        n = DW_REG[info.canonical]
        return [0x50 + n] if n < 32 else [0x90, *_uleb(n)]
    return None


def _memory(fn: IrFunction, name: str) -> list[int] | None:
    """DWARF expression of the slot of the frame of `name` (a spill, a local array, a stack
    argument): from the CFA (the caller's rsp before the call, which .cfi_* follows), so that
    it holds wherever rsp is. [rsp + disp] after the prologue = CFA - (8 + pushes + frame) + disp."""
    slot = next((sl for sl in (fn.stack.slots if fn.stack else []) if sl.name == name), None)
    if slot is None or fn.stack is None:
        return None
    body = 8 + 8 * len(fn.stack.saved) + fn.stack.frame
    return [0x9C, 0x11, *_sleb(slot.disp - body), 0x22]  # DW_OP_call_frame_cfa, DW_OP_consts, DW_OP_plus


def _place(fn: IrFunction, name: str) -> list[int] | None:
    return _register(fn, name) or _memory(fn, name)


def _uleb(n: int) -> list[int]:
    out = []
    while True:
        byte, n = n & 0x7F, n >> 7
        out.append(byte | (0x80 if n else 0))
        if not n:
            return out


def _sleb(n: int) -> list[int]:
    out = []
    while True:
        byte, n = n & 0x7F, n >> 7
        done = (n == 0 and not byte & 0x40) or (n == -1 and byte & 0x40)
        out.append(byte | (0 if done else 0x80))
        if done:
            return out


def _quoted(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def sections(program: Program, files: dict[str, int], main: str, plans: dict[str, Plan]) -> list[str]:
    """`.debug_abbrev`, `.debug_info` and `.debug_loc` for the functions of `program` (already
    emitted with their end labels and the labels of `plans`); `files`: path -> number of its `.file`."""
    types = _Types()
    body: list[str] = []
    loc: list[str] = ["", '    .section .debug_loc,"",@progbits']
    base = program.functions[0].name  # addresses of a location list: from the start of the unit
    for fn in program.functions:
        number = files.get(os.path.realpath(fn.source) if fn.source else main, 1)
        ret = types.ref(fn.ret) if fn.ret else None
        body += [f"    .uleb128 {SUB if ret else SUB_VOID}", f'    .string "{fn.name}"', f"    .uleb128 {number}"]
        body += [f"    .uleb128 {fn.line}", f"    .quad {fn.name}", f"    .quad {end_label(fn)} - {fn.name}"]
        if ret:
            body.append(f"    .long {ret} - .Ldbg_info")
        for name, kind, line, param in fn.variables:
            if not name.isidentifier() or name.startswith("__"):
                continue
            target, place = types.ref(kind), _place(fn, name)
            if target is None or place is None:
                continue
            head = f".Ldbg_loc{len(loc)}"  # valid over its range only: a location list
            loc.append(f"{head}:")
            for lo, hi in plans[fn.name].ranges.get(name, []):
                loc += [f"    .quad {lo} - {base}", f"    .quad {hi} - {base}",
                        f"    .short {len(place)}", f"    .byte {', '.join(map(str, place))}"]  # fmt: skip
            loc.append("    .quad 0, 0")
            body += [f"    .uleb128 {PARAM_LIST if param else VAR_LIST}", f'    .string "{name}"',
                     f"    .uleb128 {number}", f"    .uleb128 {line}", f"    .long {target} - .Ldbg_info",
                     f"    .long {head}"]  # fmt: skip
        body.append("    .byte 0")
    abbrev = ["", '    .section .debug_abbrev,"",@progbits', ".Ldbg_abbrev:"]
    for code, (tag, children, attrs) in enumerate(_ABBREVS, 1):
        abbrev += [f"    .uleb128 {code}", f"    .uleb128 {_TAG[tag]}", f"    .byte {int(children)}"]
        abbrev += [f"    .uleb128 {a}, {f}" for a, f in attrs] + ["    .byte 0, 0"]
    abbrev.append("    .byte 0")
    first, last = program.functions[0], program.functions[-1]
    info = [
        "",
        '    .section .debug_info,"",@progbits',
        ".Ldbg_info:",
        "    .long .Ldbg_info_end - .Ldbg_info_start",
        ".Ldbg_info_start:",
        "    .short 4",  # DWARF 4
        "    .long .Ldbg_abbrev",
        "    .byte 8",
        f"    .uleb128 {CU}",
        '    .string "cpu-lang"',
        f"    .short {DW_LANG_C99}",  # C: gdb evaluates m->slots[i].value
        f"    .string {_quoted(main)}",
        f"    .string {_quoted(str(Path.cwd()))}",
        f"    .quad {first.name}",
        f"    .quad {end_label(last)} - {first.name}",
        "    .long .Ldbg_line",
        *body,
        *types.out,
        "    .byte 0",
        ".Ldbg_info_end:",
        "",
        '    .section .debug_line,"",@progbits',  # filled by the assembler from .file / .loc
        ".Ldbg_line:",
    ]
    return abbrev + info + loc
