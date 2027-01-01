"""High-level layer: types, register allocation and expression lowering.

Everything here follows fixed rules, so that the generated instructions are predictable
and can be shown next to the source line that produced them:

- allocation: parameters with a type take the System V registers in order; variables
  with a type take, in order of declaration, the first free caller-saved register
  (rax, rcx, rdx, rsi, rdi, r8-r11, or xmm/ymm 0-15) that the function does not name
  anywhere. No spill: running out of registers is an error.
- `x = a op b`: `mov x, a ; op x, b` (two-operand x86 form); `x = 0` gives `xor`.
  A subexpression that is not a variable, a constant or a memory operand goes to a
  temporary register. Vectors use the three-operand AVX forms.
- `c + a * b` on vectors is one fused multiply-add (vfmadd231): one rounding instead of two.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Iterator, Mapping, Set
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cpu_lang import calls, isa
from cpu_lang import syntax as s
from cpu_lang.ir import ImmOp, IrInstr, IrLabel, IrNode, IrOperand, JumpTable, LabelOp, MemOp, RegOp
from cpu_lang.registers import REGISTERS, RegClass, RegInfo, reg_info
from cpu_lang.target import X86_64

if TYPE_CHECKING:
    from cpu_lang.sema import _Fn


@dataclass(frozen=True)
class Type:
    name: str
    cls: RegClass
    bits: int
    elem: str | None = None  # "f32" / "f64" for vectors; None: a vector register without element type
    signed: bool = False
    scalar: bool = False  # f32 / f64: one element in lane 0 of an xmm register (ss / sd forms)
    pointee: str | None = None  # ptr<f32>: element type of a typed pointer
    width: int = 64  # integers: bits of the value; held in a 64-bit register, zero- or sign-extended


TYPES = {
    t.name: t
    for t in (
        Type("u64", RegClass.GPR, 64),
        Type("i64", RegClass.GPR, 64, signed=True),
        Type("u32", RegClass.GPR, 64, width=32),
        Type("i32", RegClass.GPR, 64, signed=True, width=32),
        Type("u16", RegClass.GPR, 64, width=16),
        Type("i16", RegClass.GPR, 64, signed=True, width=16),
        Type("u8", RegClass.GPR, 64, width=8),
        Type("i8", RegClass.GPR, 64, signed=True, width=8),
        Type("bool", RegClass.GPR, 64, width=8),  # 0 or 1
        Type("ptr", RegClass.GPR, 64),
        Type("f32x4", RegClass.VEC, 128, "f32"),
        Type("f32x8", RegClass.VEC, 256, "f32"),
        Type("f64x2", RegClass.VEC, 128, "f64"),
        Type("f64x4", RegClass.VEC, 256, "f64"),
        Type("f32", RegClass.VEC, 128, "f32", scalar=True),
        Type("f64", RegClass.VEC, 128, "f64", scalar=True),
        # integer lanes: comparison masks (all ones = -1) and counters, + and - only
        Type("i32x8", RegClass.VEC, 256, "i32"),
        Type("u8x32", RegClass.VEC, 256, "u8"),  # 32 bytes: a search for a byte (vpcmpeqb)
        Type("i64x4", RegClass.VEC, 256, "i64"),
        # NEON (aarch64): 128 bits, the searches of @vectorize (cmeq)
        Type("i32x4", RegClass.VEC, 128, "i32"),
        Type("i64x2", RegClass.VEC, 128, "i64"),
        Type("u8x16", RegClass.VEC, 128, "u8"),
    )
}

ELEM_SIZE = {
    "u8": 1, "u16": 2, "u32": 4, "u64": 8, "i8": 1, "i16": 2, "i32": 4, "i64": 8, "f32": 4, "f64": 8, "bool": 1,
}  # fmt: skip
SIZE_NAME = {1: "byte", 2: "word", 4: "dword", 8: "qword"}
STRUCTS: dict[str, dict[str, tuple[str, int]]] = {}  # struct -> field -> (type, offset); see register_structs


def register_structs(structs: list[s.Struct]) -> list[tuple[int, str]]:
    """Lay out the structs of a program like C: each field aligned on its size, the size
    rounded to the largest alignment. Their names become element types (ptr<P>, [P; 8])."""
    for name in [*STRUCTS, *(k for k in ELEM_SIZE if k.startswith("["))]:
        ELEM_SIZE.pop(name, None)
    STRUCTS.clear()
    STRUCT_ALIGN.clear()
    errors: list[tuple[int, str]] = []
    UNIONS.clear()
    SUBSTRUCTS.clear()
    SHOWN.clear()
    SHOWN.update({st.name: st.instance for st in structs if st.instance})
    NICHES.clear()
    NICHES.update({st.name: st.niche for st in structs if st.niche is not None})
    FRAMES.clear()
    FRAMES.update({st.name: (st.frame[0], dict(st.frame[1])) for st in structs if st.frame is not None})
    names = {st.name for st in structs}
    for st in structs:  # known first: ptr<Node> in Node itself, or in a struct declared before
        ELEM_SIZE.setdefault(st.name, 8)
    for st in _by_dependency(structs, errors):
        if st.union:
            errors += _register_union(st, names)
            continue
        offset, align = 0, 1
        fields: dict[str, tuple[str, int]] = {}
        inner: dict[str, tuple[str, int]] = {}
        for fname, kind in st.fields:
            if kind in STRUCTS:  # a struct or a union by value: its fields, flattened (val.tag, val.Some)
                size, falign = ELEM_SIZE[kind], STRUCT_ALIGN[kind]
                offset = -(-offset // falign) * falign
                inner[fname] = (kind, offset)
                inner |= {f"{fname}.{k}": (sk, offset + so) for k, (sk, so) in SUBSTRUCTS.get(kind, {}).items()}
                fields |= {f"{fname}.{k}": (fk, offset + fo) for k, (fk, fo) in STRUCTS[kind].items()}
                offset += size
                align = max(align, falign)
                continue
            if kind in names:  # a struct of the program not laid out: a cycle, already reported
                continue
            if kind.startswith("["):
                if (laid := _array_layout(kind, names)) is None:
                    errors.append((st.line, f"struct {st.name}: champ '{fname}' de type '{kind}' : un tableau "
                                   "d'entiers, de flottants, de ptr<T> ou structs, de taille constante"))  # fmt: skip
                    continue
                ELEM_SIZE[kind], falign = laid  # its size: the padding and the holes are then right
                offset = -(-offset // falign) * falign
                fields[fname] = (kind, offset)
                offset += laid[0]
                align = max(align, falign)
                continue
            t = type_of(kind)
            if t is None:
                errors.append(
                    (st.line, f"struct {st.name}: champ '{fname}' de type '{kind}' (entier, f32, f64, ptr<T>, struct)")
                )
                continue
            size = _held(kind)
            offset = -(-offset // size) * size
            fields[fname] = (kind, offset)
            offset += size
            align = max(align, size)
        STRUCTS[st.name] = fields
        SUBSTRUCTS[st.name] = inner
        ELEM_SIZE[st.name] = -(-offset // align) * align
        STRUCT_ALIGN[st.name] = align
        errors += _check_layout(st)
    return errors


def _held(kind: str) -> int:
    """The bytes a value takes in a struct: a vector, all its lanes (and its alignment is its size)."""
    t = _vector(kind)
    return t.bits // 8 if t is not None else ELEM_SIZE.get(kind, 8)


def _vector(kind: str) -> Type | None:
    t = type_of(kind)
    return t if t is not None and t.cls is RegClass.VEC and not t.scalar else None


INSIDE = "[]"  # r[i] with the field `data[]`: the element i of the array r[0].data (arrayfields.py)


def _array_layout(kind: str, names: set[str]) -> tuple[int, int] | None:
    """(size, alignment) of `[u64; 4]` in a struct, like C; None: not a field."""
    elem, _, count = kind[1:-1].rpartition("; ")
    if not count.isdigit() or int(count) == 0 or elem.startswith("["):
        return None
    if elem in STRUCTS:
        return ELEM_SIZE[elem] * int(count), STRUCT_ALIGN[elem]
    t = type_of(elem)
    if elem in names or t is None or (t.cls is RegClass.VEC and not t.scalar):
        return None
    size = ELEM_SIZE.get(elem, 8)
    return size * int(count), size


def array_field(struct: str, field: str | None) -> tuple[str, int, int] | None:
    """`data[]`, `data[].x`: (its type, the size of an element, the offset of the first one)."""
    if field is None or INSIDE not in field:
        return None
    path, _, rest = field.partition(INSIDE)
    if (held := STRUCTS.get(struct, {}).get(path)) is None or not held[0].startswith("["):
        return None
    elem = held[0][1:-1].rpartition("; ")[0]
    stride = ELEM_SIZE.get(elem, 8)
    if not rest:
        return elem, stride, held[1]
    inner = field_at(elem, rest.removeprefix("."))
    return (inner[0], stride, held[1] + inner[1]) if inner is not None else None


def field_at(struct: str, field: str) -> tuple[str, int] | None:
    """(type, offset) of a field, of a struct inside (pos), of an element of an array inside (data[])."""
    if (found := array_field(struct, field)) is not None:
        return found[0], found[2]
    return STRUCTS.get(struct, {}).get(field) or SUBSTRUCTS.get(struct, {}).get(field)


def _by_dependency(structs: list[s.Struct], errors: list[tuple[int, str]]) -> list[s.Struct]:
    """A struct after the structs it holds by value; a cycle (A holds B holds A) is an error:
    its size would be infinite (a pointer, ptr<A>, breaks it)."""
    by_name = {st.name: st for st in structs}
    out: list[s.Struct] = []
    state: dict[str, int] = {}

    def visit(st: s.Struct, path: tuple[str, ...]) -> None:
        if state.get(st.name) == 2:
            return
        if state.get(st.name) == 1:
            shown = {n: by_name[n].instance or n for n in (*path, st.name) if n in by_name}
            cycle = " -> ".join(shown[n] for n in (*path[path.index(st.name) :], st.name))
            name = shown[st.name]
            errors.append((st.line, f"struct {name}: se contient par valeur ({cycle}) ; un ptr<{name}> brise le cycle"))
            return
        state[st.name] = 1
        for _, held in st.fields:
            kind = held[1:-1].rpartition("; ")[0] if held.startswith("[") else held
            if kind in by_name:
                visit(by_name[kind], (*path, st.name))
        state[st.name] = 2
        out.append(st)

    for st in structs:
        visit(st, ())
    return out


SUBSTRUCTS: dict[str, dict[str, tuple[str, int]]] = {}  # struct -> field holding a struct -> (struct, offset)
STRUCT_ALIGN: dict[str, int] = {}
UNIONS: set[str] = set()  # tagged unions among STRUCTS: their variants share one offset
SHOWN: dict[str, str] = {}  # Option__u64 -> Option<u64>: an instance of a generic union (generics.py)
FRAMES: dict[str, tuple[str, dict[str, str]]] = {}  # range.frame: (title, field -> why), generators.py
NICHES: dict[str, tuple[str, int]] = {}  # Option<ptr<T>>: no tag, ("None", 0) (enums.py, regunions.py)
LAYOUT_METRICS = ("size", "padding", "align")


def _register_union(st: s.Struct, names: set[str]) -> list[tuple[int, str]]:
    """The tag at offset 0, then every variant at the first offset aligned for all of them;
    the size rounded to the largest alignment (like a C struct { tag; union { ... } })."""
    if st.niche is not None:  # no tag: the payload alone, its spare value for the empty variant
        (fname, kind), *_ = st.fields if st.fields[0][0] != "tag" else st.fields[1:]
        if kind in STRUCTS:  # Option<slice<T>>: the address and the length (slices.py)
            STRUCTS[st.name] = {f"{fname}.{k}": (fk, at) for k, (fk, at) in STRUCTS[kind].items()}
            SUBSTRUCTS[st.name] = {fname: (kind, 0)}
            STRUCT_ALIGN[st.name], ELEM_SIZE[st.name] = STRUCT_ALIGN[kind], ELEM_SIZE[kind]
            return _check_layout(st)
        type_of(kind)  # ptr<Node>: its size known from now on
        STRUCTS[st.name] = {fname: (kind, 0)}
        STRUCT_ALIGN[st.name] = ELEM_SIZE.get(kind, 8)
        ELEM_SIZE[st.name] = ELEM_SIZE.get(kind, 8)
        return _check_layout(st)  # laid out as a struct of one field (not in UNIONS: no tag)
    (_, tag_kind), *variants = st.fields
    errors: list[tuple[int, str]] = []
    align = 1
    inner: dict[str, tuple[str, int]] = {}
    for fname, kind in variants:
        if kind in STRUCTS:  # a struct by value (#392)
            align = max(align, STRUCT_ALIGN[kind])
            continue
        if kind in names:  # a cycle, already reported
            continue
        t = type_of(kind)
        if t is None:
            errors.append((st.line, f"union {st.name}: variante '{fname}' de type '{kind}' (entier, f32, f64, ptr<T>)"))
            continue
        align = max(align, _held(kind))
    tag_size = ELEM_SIZE[tag_kind]
    at = -(-tag_size // align) * align
    fields = {"tag": (tag_kind, 0)}
    for fname, kind in variants:
        if kind in STRUCTS:
            inner[fname] = (kind, at)
            inner |= {f"{fname}.{k}": (sk, at + so) for k, (sk, so) in SUBSTRUCTS.get(kind, {}).items()}
            fields |= {f"{fname}.{k}": (fk, at + fo) for k, (fk, fo) in STRUCTS[kind].items()}
        elif type_of(kind) is not None:
            fields[fname] = (kind, at)
    largest = max((_held(k) for f, k in variants if f in fields or f in inner), default=0)
    STRUCTS[st.name] = fields
    SUBSTRUCTS[st.name] = inner
    STRUCT_ALIGN[st.name] = max(align, tag_size)
    ELEM_SIZE[st.name] = -(-(at + largest) // STRUCT_ALIGN[st.name]) * STRUCT_ALIGN[st.name]
    UNIONS.add(st.name)
    return errors + _check_layout(st)


def struct_sizes(structs: list[s.Struct]) -> dict[str, int]:
    """The size of each struct laid out alone (register_structs), the registries left as they
    were: for a pass before sema.front, whatever the process compiled before (#930). A struct
    whose layout fails (a field of a type not known yet) is left out: its size is unknown."""
    saved = (
        ELEM_SIZE.copy(), STRUCTS.copy(), SUBSTRUCTS.copy(), STRUCT_ALIGN.copy(), UNIONS.copy(), SHOWN.copy(),
        FRAMES.copy(), NICHES.copy(),
    )  # fmt: skip
    try:
        failed = {line for line, _ in register_structs(structs)}
        return {st.name: ELEM_SIZE[st.name] for st in structs if st.line not in failed and st.name in ELEM_SIZE}
    finally:
        for registry in (ELEM_SIZE, STRUCTS, SUBSTRUCTS, STRUCT_ALIGN, UNIONS, SHOWN, FRAMES, NICHES):
            registry.clear()
        ELEM_SIZE.update(saved[0])
        STRUCTS.update(saved[1])
        SUBSTRUCTS.update(saved[2])
        STRUCT_ALIGN.update(saved[3])
        UNIONS.update(saved[4])
        SHOWN.update(saved[5])
        FRAMES.update(saved[6])
        NICHES.update(saved[7])


def size_and_align(kind: str) -> tuple[int, int] | None:
    """Bytes and alignment of a type, as C lays it out (a struct: register_structs)."""
    if kind in STRUCTS:
        return ELEM_SIZE[kind], STRUCT_ALIGN[kind]
    t = type_of(kind)
    if t is None:
        return None
    if t.cls is RegClass.VEC and not t.scalar:
        return t.bits // 8, t.bits // 8
    size = ELEM_SIZE.get(kind, 8)  # ptr, ptr<T>: 8
    return size, size


_CONSTANT_OPS: dict[str, Callable[[int, int], int]] = {
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "/": lambda a, b: a // b,
    "%": lambda a, b: a % b,
    "<<": lambda a, b: a << b if b < 64 else -1,
    ">>": lambda a, b: a >> b,
    "&": lambda a, b: a & b,
    "|": lambda a, b: a | b,
}


def rotation(e: s.BinOp, t: Type) -> tuple[s.Name, int] | None:
    """(x, k) for `(x << a) | (x >> b)` (or the other way round), a + b the width of an unsigned
    32 or 64-bit type: x rotated right by k = b, one instruction (rorx, ror)."""
    if e.op != "|" or t.signed or t.cls is not RegClass.GPR or t.width not in (32, 64) or t.pointee is not None:
        return None
    left, right = e.lhs, e.rhs
    if isinstance(left, s.BinOp) and left.op == ">>":
        left, right = right, left
    match left, right:
        case s.BinOp("<<", s.Name(x), s.Imm(a)), s.BinOp(">>", s.Name(y), s.Imm(b)):
            return (s.Name(x), b) if x == y and a > 0 and b > 0 and a + b == t.width else None
    return None


def turning(e: s.Expr, width: int) -> tuple[s.Name, s.Name, str] | None:
    """(x, k, "rol" or "ror") for `(x << (k & 63)) | (x >> ((64 - k) & 63))` (either way round, 31 and
    32 on 32 bits): x rotated by k modulo its width, what rol and rorv compute."""
    if not (isinstance(e, s.BinOp) and e.op == "|"):
        return None

    def count(c: s.Expr) -> s.Name | None:
        """k, of `k` or `u32(k)`: its low bits are those of k."""
        while isinstance(c, s.Convert) and (t := type_of(c.kind)) is not None and t.cls is RegClass.GPR:
            c = c.arg
        return c if isinstance(c, s.Name) else None

    def masked(c: s.Expr) -> s.Expr | None:
        return c.lhs if isinstance(c, s.BinOp) and c.op == "&" and c.rhs == s.Imm(width - 1) else None

    for main, other in ((e.lhs, e.rhs), (e.rhs, e.lhs)):
        match main, other:
            case (
                s.BinOp("<<" | ">>" as op, s.Name(a), by),
                s.BinOp("<<" | ">>" as back, s.Name(b), rest),
            ) if a == b and op != back:
                k, left = masked(by), masked(rest)
                if k is None or not (isinstance(left, s.BinOp) and left.op == "-" and left.lhs == s.Imm(width)):
                    continue
                inner = masked(left.rhs)
                n = count(k)
                if n is not None and n == count(left.rhs if inner is None else inner):
                    return s.Name(a), n, "rol" if op == "<<" else "ror"
    return None


def _counts(node: object) -> Iterator[str]:
    """The counts of the rotations by a variable in an expression."""
    if isinstance(node, s.BinOp) and (found := turning(node, 64) or turning(node, 32)) is not None:
        yield found[1].ident
        return
    if isinstance(node, tuple):
        for item in node:
            yield from _counts(item)
    elif dataclasses.is_dataclass(node) and not isinstance(node, (Type, type)):
        for field in dataclasses.fields(node):
            yield from _counts(getattr(node, field.name))


def fold_constant(e: s.BinOp) -> s.Expr:
    """`HEAP_SMALL / size_of(T)` once size_of is a number: one constant, not a udiv at run time.
    Only what every integer type computes alike: operands and result from 0 to 2^63.
    `n * size_of(u8)`, `x << (64 - 8 * size_of(u64))`: n, x themselves."""
    if (e.op == "*" and e.rhs == s.Imm(1)) or (e.op in ("<<", ">>", "-", "+") and e.rhs == s.Imm(0)):
        return e.lhs
    if not (isinstance(e.lhs, s.Imm) and isinstance(e.rhs, s.Imm) and e.op in _CONSTANT_OPS):
        return e
    a, b = e.lhs.value, e.rhs.value
    if a < 0 or b < 0 or (b == 0 and e.op in ("/", "%")):
        return e
    r = _CONSTANT_OPS[e.op](a, b)
    return s.Imm(r) if 0 <= r < 1 << 63 else e


def fold_sizes(module: s.Module) -> tuple[s.Module, list[tuple[int, str, s.Function]]]:
    """`size_of(Node)`, `align_of(Node)`: constants, once the structs are laid out."""
    from typing import get_args  # noqa: PLC0415

    from cpu_lang.comptime import map_nodes  # noqa: PLC0415  (comptime imports exprs)

    stmts = get_args(s.Stmt.__value__)
    errors: list[tuple[int, str, s.Function]] = []

    def fold(call: s.FnCall, line: int, f: s.Function) -> s.Expr:
        if call.fn not in ("size_of", "align_of", "offset_of"):
            return call
        arg = call.args[0] if len(call.args) == 1 else None
        if call.fn == "offset_of":  # P.x, a field of `comptime for f in fields(P)`
            struct, _, field = arg.ident.partition(".") if isinstance(arg, s.Name) else ("", "", "")
            if (at := field_at(struct, field)) is None:
                errors.append((line, f"{call} : un champ de `comptime for f in fields(P)`", f))
            return s.Imm(at[1] if at is not None else 0)
        known = size_and_align(arg.ident) if isinstance(arg, s.Name) else None
        if known is None:
            shown = ", ".join(map(str, call.args))
            errors.append((line, f"{call.fn}({shown}) : un type (u32, f64, ptr<T>, une struct ou une union)", f))
            return s.Imm(8)
        return s.Imm(known[0] if call.fn == "size_of" else known[1])

    functions = []
    for f in module.functions:

        def statement(st: s.Stmt, f: s.Function = f) -> s.Stmt:
            line = getattr(st, "line", f.line)
            sized = map_nodes(st, s.FnCall, lambda c: fold(c, line, f))
            return sized if sized is st else map_nodes(sized, s.BinOp, fold_constant)

        body = map_nodes(f.body, stmts, statement)  # nested statements first, each with its own line
        functions.append(dataclasses.replace(f, body=_decided(body) if body is not f.body else body))
    return dataclasses.replace(module, functions=functions), errors


_CONSTANT_TESTS: dict[str, Callable[[int, int], bool]] = {
    "==": lambda a, b: a == b, "!=": lambda a, b: a != b, "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
}  # fmt: skip


def _known_test(c: s.CondExpr) -> bool | None:
    """`size_of(T) == 8 || ...`, size_of known: true or false, None when it is decided at run time."""
    if isinstance(c, s.Cond):
        if isinstance(c.lhs, s.Imm) and isinstance(c.rhs, s.Imm) and c.op in _CONSTANT_TESTS:
            a, b = c.lhs.value, c.rhs.value
            return _CONSTANT_TESTS[c.op](a, b) if a >= 0 and b >= 0 else None
        return None
    if isinstance(c, s.Not):
        inner = _known_test(c.cond)
        return None if inner is None else not inner
    if isinstance(c, s.BoolOp):
        left, right = _known_test(c.lhs), _known_test(c.rhs)
        if left is None or right is None:
            return left if left is (c.op == "||") else None  # the right side is not reached
        return (left and right) if c.op == "&&" else (left or right)
    return None


_BLOCKS = frozenset({"body", "then", "orelse", "latch", "neon", "x86"})  # fields holding statements


def _decided(body: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
    """An `if` decided by a size: the statements of its branch in its place, and nothing after a
    `return` this brings. Each instance of a generic function keeps the code of its type only."""
    out: list[s.Stmt] = []
    for k, st in enumerate(body):
        known = _known_test(st.cond) if isinstance(st, s.If) else None
        if known is None or not isinstance(st, s.If):
            changed = {
                fld.name: _decided(old)
                for fld in dataclasses.fields(st)
                if isinstance(old := getattr(st, fld.name), tuple) and old and fld.name in _BLOCKS
            }
            if isinstance(st, s.Match):
                arms = tuple(dataclasses.replace(a, body=_decided(a.body)) for a in st.arms)
                out.append(dataclasses.replace(st, arms=arms))
                continue
            out.append(dataclasses.replace(st, **changed) if changed else st)  # type: ignore[arg-type]
            continue
        branch = _decided(st.then if known else st.orelse)
        out += branch
        if branch and isinstance(branch[-1], s.Return):
            out += [x for x in body[k + 1 :] if isinstance(x, (s.OverflowMode, s.OptMode))]  # the marks stay paired
            break
    return tuple(out)


def _variants(name: str) -> list[list[tuple[str, str, int]]]:
    """The fields (name, type, offset) of each variant of a union; a struct has several (Some.a, Some.b)."""
    groups: dict[str, list[tuple[str, str, int]]] = {}
    for fname, (kind, at) in STRUCTS[name].items():
        if fname != "tag":
            groups.setdefault(fname.split(".")[0], []).append((fname, kind, at))
    return list(groups.values())


def struct_padding(name: str) -> int:
    """Bytes of a struct that no field uses (holes before fields, and at the end). A union:
    besides its tag, its largest variant (a smaller one leaves more unused, by its nature)."""
    if name in UNIONS:
        used = (sum(ELEM_SIZE.get(k, 8) for _, k, _ in v) for v in _variants(name))
        return ELEM_SIZE[name] - ELEM_SIZE[STRUCTS[name]["tag"][0]] - max(used, default=0)
    return ELEM_SIZE[name] - sum(ELEM_SIZE.get(kind, 8) for kind, _ in STRUCTS[name].values())


def _check_layout(st: s.Struct) -> list[tuple[int, str]]:
    """@expect(padding == 0), @expect(size <= 16), @expect(align == 8) before a struct."""
    values = {"size": ELEM_SIZE[st.name], "padding": struct_padding(st.name), "align": STRUCT_ALIGN[st.name]}
    if st.frame is not None:  # @expect(frame_bytes <= 64) before an async fn (asyncs.py, #206)
        values["frame_bytes"] = values["size"]
    out: list[tuple[int, str]] = []
    for e in st.expects:
        if e.metric not in values or e.word:
            out.append(
                (e.line, f"struct {st.name}: @expect({e.metric} ...) : {', '.join(LAYOUT_METRICS)} et un nombre")
            )
            continue
        got = values[e.metric]
        ok = {"<=": got <= e.value, "<": got < e.value, ">=": got >= e.value, ">": got > e.value,
              "==": got == e.value, "!=": got != e.value}[e.op]  # fmt: skip
        if not ok:
            holes = ", ".join(f"{h} o avant {f}" if f else f"{h} o à la fin" for f, h in struct_holes(st.name) if h)
            detail = f" ; trous : {holes}" if holes else ""
            out.append((e.line, f"struct {st.name}: contrat {e} non tenu (obtenu {got}){detail}"))
    return out


def struct_holes(name: str) -> list[tuple[str | None, int]]:
    """(field, bytes of padding before it), then (None, padding at the end)."""
    out: list[tuple[str | None, int]] = []
    if name in UNIONS:
        end = ELEM_SIZE[STRUCTS[name]["tag"][0]]
        variants = _variants(name)
        if not variants:
            return [("tag", 0), (None, ELEM_SIZE[name] - end)]
        out = [("tag", 0), (variants[0][0][0], variants[0][0][2] - end)]
        largest = max(variants, key=lambda v: v[-1][2] + ELEM_SIZE.get(v[-1][1], 8))  # its own holes, if a struct
        end = largest[0][2]
        for fname, kind, at in largest:
            if at > end:
                out.append((fname, at - end))
            end = at + ELEM_SIZE.get(kind, 8)
        return [*out, (None, ELEM_SIZE[name] - end)]
    end = 0
    for fname, (kind, offset) in STRUCTS[name].items():
        out.append((fname, offset - end))
        end = offset + ELEM_SIZE.get(kind, 8)
    out.append((None, ELEM_SIZE[name] - end))
    return out


def global_alignment(g: s.Global) -> int:
    """Where a global starts: `align N` if given, else 32 bytes from 32 bytes on (a ymm load
    never splits a line), else its element size."""
    if g.align is not None:
        return g.align
    size = ELEM_SIZE[g.kind] * (g.count or 1)
    return 32 if size >= 32 else ELEM_SIZE[g.kind]


def magic_divisor(d: int) -> tuple[int, int, bool]:
    """(m, p, fixup) for an unsigned 64-bit division by d (not a power of two): n // d ==
    high(n * m) >> p (Granlund and Montgomery: 2^(64+p) <= m * d <= 2^(64+p) + 2^p); when no
    such m fits in 64 bits, the 65-bit form with p = ceil(log2 d), fixup True."""
    for p in range(64):
        m = -(-(1 << (64 + p)) // d)
        if m >= 1 << 64:
            break
        if m * d - (1 << (64 + p)) <= 1 << p:
            return m, p, False
    s = (d - 1).bit_length()
    return (1 << 64) * ((1 << s) - d) // d + 1, s, True


def magic_divisor_32(d: int) -> tuple[int, int] | None:
    """(m, p), m < 2^32, with n // d == (n * m) >> (32 + p) for every n < 2^32; None when m needs
    33 bits. The product fits in 64 bits."""
    for p in range(32):
        m = -(-(1 << (32 + p)) // d)
        if m >= 1 << 32:
            return None
        if m * d - (1 << (32 + p)) <= 1 << p:
            return m, p
    return None


def magic_divisor_signed(d: int, width: int) -> tuple[int, int]:
    """(m, p), 0 < m < 2^width, for a signed division by d >= 3, not a power of two, -2^(width-1)
    <= n < 2^(width-1): floor(n * m / 2^(width+p)) is n / d rounded down, one less than the
    truncated quotient when n < 0 (Granlund and Montgomery: 2^(width+p) < m * d <= 2^(width+p) +
    2^(p+1)). Half the range of the unsigned case: m always fits."""
    for p in range(width):
        m = (1 << (width + p)) // d + 1
        if m * d - (1 << (width + p)) <= 1 << (p + 1):
            return m, p
    raise ValueError(d)


COUNT_REG = "rcx"  # rol r, cl: the only register that can hold the count of a rotation
DIV_REGS = frozenset({"rax", "rdx"})  # div / idiv: dividend in rdx:rax, quotient in rax, remainder in rdx


def widens(src: Type, dst: Type) -> bool:
    """A src value, held extended to 64 bits, is already a valid dst value (no instruction).
    Integers only: f32 -> f64 is a vcvtss2sd."""
    if src.cls is RegClass.VEC or dst.cls is RegClass.VEC:
        return src == dst
    if dst.name == "bool":
        return src.name == "bool"
    if dst.width == 64:
        return True
    if src.width == 64:
        return False
    if src.width == dst.width:
        return src.signed == dst.signed
    return src.width < dst.width and (dst.signed or not src.signed)


def ext_load(elem: str) -> tuple[str, int]:
    """Load of a narrow element extended to 64 bits: (mnemonic, destination bits)."""
    t = TYPES[elem]
    if t.width == 32:
        return ("movsxd", 64) if t.signed else ("mov", 32)  # a 32-bit write clears the upper half
    return ("movsx", 64) if t.signed else ("movzx", 32)


def fn_signature(kind: str) -> tuple[list[str], str | None] | None:
    """`fn(u64,ptr<u8>)->u64` (as the parser writes it): its parameter kinds and its result."""
    depth, end = 0, None
    for k, c in enumerate(kind):
        depth += c in "(<"
        depth -= c in ")>"
        if c == ")" and depth == 0:
            end = k
            break
    if not kind.startswith("fn(") or end is None:
        return None
    inner, rest = kind[3:end], kind[end + 1 :]
    params: list[str] = []
    depth, start = 0, 0
    for k, c in enumerate(inner):
        depth += c in "(<"
        depth -= c in ")>"
        if c == "," and depth == 0:
            params.append(inner[start:k])
            start = k + 1
    if inner:
        params.append(inner[start:])
    if rest and not rest.startswith("->"):
        return None
    return params, (rest[2:] or None)


def indirect_signature(call: s.FnCall) -> s.Function | None:
    """The callee of h(x), h of type fn(...): a function without body, as an extern is."""
    sig = fn_signature(call.via or "")
    if sig is None:
        return None
    params, ret = sig
    return s.Function(
        call.fn, tuple(s.Param(f"arg{k + 1}", kind, 0) for k, kind in enumerate(params)), (), 0, ret=ret, extern=True
    )


def type_of(kind: str) -> Type | None:
    """A type name (`f32x8`, `ptr<f32>`), None if it is not one (a register, a mistake)."""
    if kind.startswith("fn(") and fn_signature(kind) is not None:
        ELEM_SIZE.setdefault(kind, 8)  # in an array, a table of functions: 8 bytes each
        return Type(kind, RegClass.GPR, 64)
    if kind.startswith("ptr<") and kind.endswith(">") and kind[4:-1].startswith("fn("):
        type_of(kind[4:-1])  # a table of functions: its elements are known, even before any fn(...) variable
    if kind.startswith("ptr<") and kind.endswith(">") and kind[4:-1].startswith("ptr<"):
        if type_of(kind[4:-1]) is None:
            return None
        ELEM_SIZE.setdefault(kind[4:-1], 8)  # ptr<ptr<u8>>: elements of 8 bytes, each an address
    if kind.startswith("ptr<") and kind.endswith(">") and kind[4:-1] in ELEM_SIZE:
        return Type(kind, RegClass.GPR, 64, pointee=kind[4:-1])
    return TYPES.get(kind)


TYPE_NAMES = ", ".join([*TYPES, "ptr<T>"])

ABI_GPR = X86_64.arg_gpr  # System V integer arguments
ABI_VEC = X86_64.arg_vec  # xmm0-7 / ymm0-7
ARG_REGS = X86_64.arg_regs  # written to set up a call
POOL_GPR = X86_64.pool_gpr  # caller-saved
SAVED_GPR = X86_64.saved_gpr  # callee-saved: push at the entry, pop before ret
POOL_VEC = X86_64.pool_vec


def register_type(info: RegInfo) -> Type:
    """Type of a variable declared with a register (`var i: rax`)."""
    if info.cls is RegClass.GPR:
        return TYPES["u64"] if info.bits == 64 else Type(f"r{info.bits}", RegClass.GPR, info.bits)
    return Type(f"v{info.bits}", RegClass.VEC, info.bits)


def sized(canonical: str, cls: RegClass, bits: int) -> str:
    """Name of the `bits`-wide view of a register (rax, 32 -> eax; zmm3, 256 -> ymm3)."""
    return next(
        name
        for name, info in REGISTERS.items()
        if info.canonical == canonical and info.cls is cls and info.bits == bits and name not in _HIGH_BYTES
    )


_HIGH_BYTES = frozenset({"ah", "bh", "ch", "dh"})


def _pool(t: Type) -> list[str]:
    if t.cls is RegClass.GPR:
        return list(POOL_GPR)
    return [f"zmm{k}" for k in range(POOL_VEC)]


# --- allocation ------------------------------------------------------------------------


def walk(stmts: tuple[s.Stmt, ...]) -> Iterator[s.Stmt]:
    for st in stmts:
        yield st
        if isinstance(st, s.Loop):
            yield from walk(st.body)
            yield from walk(st.latch)
        elif isinstance(st, s.If):
            yield from walk(st.then)
            yield from walk(st.orelse)
        elif isinstance(st, s.Match):
            for arm in st.arms:
                yield from walk(arm.body)


def _names(e: s.Expr | s.Operand | None) -> Iterator[str]:
    match e:
        case s.Name(ident):
            yield ident
        case s.Mem(terms):
            yield from (t.name for t in terms if t.name is not None)
        case s.BinOp(_, lhs, rhs):
            yield from _names(lhs)
            yield from _names(rhs)
        case s.Index(base, index):
            yield base
            yield from _names(index)
        case s.Masked(value, mask):
            yield mask
            yield from _names(value)
        case s.Call(_, arg) | s.Convert(_, arg) | s.Ref(arg):
            yield from _names(arg)
        case s.FnCall(fn, args, via):
            if via is not None:
                yield fn  # an indirect call reads the variable holding the address
            for a in args:
                yield from _names(a)
        case s.Values(args) | s.Atomic(_, args):
            for a in args:
                yield from _names(a)


def address_taken(f: s.Function) -> set[str]:
    """Variables named by `&x`: they live in memory, at a fixed slot of the frame."""
    out: set[str] = set()
    stack: list[object] = [f.body]
    while stack:
        node = stack.pop()
        if isinstance(node, s.Ref) and isinstance(node.target, s.Name):
            out.add(node.target.ident)
        if isinstance(node, (tuple, list)):
            stack.extend(node)
        elif dataclasses.is_dataclass(node) and not isinstance(node, type):
            stack.extend(getattr(node, fl.name) for fl in dataclasses.fields(node))
    return out


def cond_names(c: s.CondExpr) -> Iterator[str]:
    """Variable names a condition reads."""
    match c:
        case s.Cond(lhs, _, rhs):
            yield from _names(lhs)
            yield from _names(rhs)
        case s.BoolOp(_, lhs, rhs):
            yield from cond_names(lhs)
            yield from cond_names(rhs)
        case s.Not(inner):
            yield from cond_names(inner)


def names_of(e: s.Expr | s.Operand | None) -> Iterator[str]:
    """Variable names an expression reads or writes."""
    return _names(e)


def named_registers(f: s.Function, variables: set[str]) -> set[str]:
    """Canonical registers the function names directly (not through a variable)."""
    found: set[str] = set()

    def add(name: str | None) -> None:
        if name is not None and name not in variables and (info := reg_info(name)) is not None:
            found.add(info.canonical)

    for p in f.params:
        add(p.kind)
        add(p.pin)
    for st in walk(f.body):
        match st:
            case s.VarDecl():
                add(st.kind)
                add(st.pin)
                for n in _names(st.init):
                    add(n)
            case s.Instr():
                for o in st.operands:
                    for n in _names(o):
                        add(n)
            case s.Assign():
                for n in (*_names(st.target), *_names(st.value)):
                    add(n)
            case s.Loop(cond=c) | s.If(cond=c):
                for n in cond_names(c):
                    add(n)
            case s.CallStmt(call):
                for n in _names(call):
                    add(n)
            case s.Goto(value=value, base=base):
                for n in _names(value):
                    add(n)
                add(base)
            case s.Return(value) | s.Match(value=value):
                for n in _names(value):
                    add(n)
    return found


@dataclass
class Allocation:
    registers: dict[str, str]  # variable or parameter -> register (only those with a type and no `in`)
    reserved: set[str]  # canonical registers of all variables and the registers named in the code
    errors: list[tuple[int, str]]
    spills: dict[str, int] = dataclasses.field(default_factory=dict)  # variable -> displacement from rsp
    arrays: dict[str, int] = dataclasses.field(default_factory=dict)  # local array -> displacement from rsp
    frame: int = 0  # bytes reserved by `sub rsp, frame` (0: spills in the red zone, below rsp)
    saved: list[str] = dataclasses.field(default_factory=list)  # callee-saved registers taken: push/pop
    # integer parameters beyond the 6th: System V passes them on the stack, at [rsp + 8], [rsp + 16]...
    # at the entry; one in a register is loaded after the prologue, one in memory stays there
    stack_args: dict[str, int] = dataclasses.field(default_factory=dict)
    entry_moves: dict[str, str] = dataclasses.field(default_factory=dict)  # parameter -> its ABI register
    # for the temporaries (sema._Fn.temp): where each variable is live, the position of each
    # statement, and the registers named in the code (never lent)
    spans: dict[str, tuple[int, int]] = dataclasses.field(default_factory=dict)
    segments: dict[str, tuple[tuple[int, int], ...]] = dataclasses.field(default_factory=dict)  # exact
    positions: dict[int, int] = dataclasses.field(default_factory=dict)
    named: frozenset[str] = frozenset()
    addressed: frozenset[str] = frozenset()  # variables whose address is taken (&x): in memory
    why: dict[str, str] = dataclasses.field(default_factory=dict)  # variable in memory -> the reason
    # a call in a @cold block -> (variable, register, slot) saved before it, restored after: the
    # variables live across it in a register it writes (the hot path keeps them there)
    cold_saves: dict[int, list[tuple[str, str, int]]] = dataclasses.field(default_factory=dict)
    # #373: `var buf: [T; n] on stack @max(N)`: the stack pointer moves during the function, its
    # frame is addressed from rbp (sema._with_frame_pointer); the bytes it may take, at most
    dynamic: int = 0
    outgoing: int = 0  # bytes at the bottom of the frame for the stack arguments of the calls

    def entry_offset(self, name: str) -> int:
        """Displacement of a stack argument from rsp once the prologue (push, sub rsp) has run."""
        return self.stack_args[name] + 8 * len(self.saved) + self.frame


def stack_allocs(f: s.Function) -> int:
    """#373: the bytes f's `on stack @max(N)` arrays may take at most (N elements each, and 63 for
    the alignment on 64 bytes); 0: none, rsp fixed after the prologue."""
    total = 0
    for st in walk(f.body):
        if isinstance(st, s.Assign) and isinstance(st.value, s.Atomic) and st.value.fn == "stack_alloc":
            most = st.value.args[1]
            decl = next((d for d in walk(f.body) if isinstance(d, s.VarDecl) and isinstance(st.target, s.Name)
                         and d.name == st.target.ident), None)  # fmt: skip
            size = ELEM_SIZE.get(decl.kind[4:-1], 8) if decl is not None else 8
            total += (most.value if isinstance(most, s.Imm) else 0) * size + 63
    return total


RED_ZONE = X86_64.red_zone  # System V: bytes below rsp that a leaf function may use without moving rsp


def spill_slot(disp: int, t: Type) -> s.Mem:
    if t.scalar:  # f32 / f64: vmovss dword, vmovsd qword
        size = SIZE_NAME[ELEM_SIZE[t.name]]
    else:
        size = "qword" if t.cls is RegClass.GPR else ("ymmword" if t.bits == 256 else "xmmword")
    terms = (s.MemTerm("rsp"),) + ((s.MemTerm(None, disp=disp),) if disp else ())
    return s.Mem(terms, size)


def callees(f: s.Function) -> list[str]:
    """Functions f calls: `call g` written by hand, and typed calls `g(a, n)`."""
    raw = [o.ident for st in walk(f.body) if isinstance(st, s.Instr) and st.mnemonic == "call"
           for o in st.operands if isinstance(o, s.Name)]  # fmt: skip
    return raw + [c.fn for c in fn_calls(f)]


def fn_calls(f: s.Function) -> list[s.FnCall]:
    """Typed calls `g(a, n)`: alone, as the right-hand side of `=`, or returned."""
    return [call for st in walk(f.body) if (call := _call_of(st)) is not None]


def cold_calls(f: s.Function) -> list[tuple[s.Stmt, str]] | None:
    """The calls of f, when all are in @cold blocks: (statement, callee); None if one is not
    (or a `call` written by hand). Without live ranges (labels, goto), the allocator then
    treats f as making no call, and each cold block saves around its call every variable in a
    register the call writes."""
    cold = {id(x) for st in walk(f.body) if isinstance(st, s.If) and st.cold for x in walk(st.then)}
    out: list[tuple[s.Stmt, str]] = []
    for st in walk(f.body):
        if isinstance(st, s.Instr) and st.mnemonic == "call":
            return None
        if (call := _call_of(st)) is not None:
            if id(st) not in cold:
                return None
            out.append((st, call.fn))
    return out or None


def arg_locations(params: tuple[s.Param, ...]) -> dict[str, str | int]:
    """System V: where each typed parameter arrives: a register (sized to its type), or for the
    7th integer and beyond, its displacement from rsp at the entry ([rsp + 8], [rsp + 16]...)."""
    out: dict[str, str | int] = {}
    gpr, vec, stack = 0, 0, 0
    for p in params:
        t = type_of(p.kind)
        cls = t.cls if t is not None else (info.cls if (info := reg_info(p.kind)) is not None else RegClass.GPR)
        if cls is RegClass.GPR:
            if gpr < len(ABI_GPR):
                out[p.name] = ABI_GPR[gpr]
            else:
                stack += 1
                out[p.name] = 8 * stack
            gpr += 1
        else:
            if vec < ABI_VEC:
                out[p.name] = sized(f"zmm{vec}", RegClass.VEC, t.bits if t is not None else 256)
            vec += 1
    return out


# syscall(n, a1, ..., a6) -> i64: a Linux system call, declared by sema.front when a function
# calls it and none is named so. Its arguments go in the kernel's registers (Target.syscall_regs),
# and only Target.syscall_writes is lost: not a call, an instruction (syscall / svc #0).
SYSCALL = s.Function(
    "syscall", (s.Param("n", "u64", 0),), (), 0, ret="i64", extern=True, variadic=True, module="(builtin)"
)
SYSCALL_ARGS = 6


def is_syscall(f: s.Function | None) -> bool:
    return f is not None and f.extern and f.name == "syscall" and f.module == "(builtin)"


# cl_clone3(args) -> i64: clone3 (#190), declared by sema.front when a function calls it (std.thread
# does). Its code is written by the compiler after the functions (codegen.spawn_code): the child
# returns from the system call on its own stack, takes the function and its six arguments from
# there, calls it, then exits; the parent gets the thread's id, or -errno. A call like another,
# to a function of the program, not of the libc.
CL_CLONE3 = s.Function(
    "cl_clone3", (s.Param("args", "ptr<u64>", 0),), (), 0, ret="i64", extern=True, module="(builtin)"
)


# cl_tls_init: the main thread's block for the `tls var` (#192), called first by each @entry
# (threads.tls_entries) and by the harness's; its code: codegen.spawn_code (a weak, empty one in
# a module that has no `tls var`)
CL_TLS_INIT = s.Function("cl_tls_init", (), (), 0, extern=True, module="(builtin)")


def is_builtin(f: s.Function | None) -> bool:
    """syscall, cl_clone3: given by the compiler, not by the libc."""
    return f is not None and f.extern and f.module == "(builtin)"


def _variadic_params(low: Lowerer, call: s.FnCall, fixed: int, line: int) -> tuple[s.Param, ...]:
    """The arguments after the `...` of a variadic function, typed by themselves: a constant is
    an i64, a variable its type. Like C, a float goes as an f64 (no f32: write f64(x))."""
    out: list[s.Param] = []
    for k, a in enumerate(call.args[fixed:]):
        t = TYPES["i64"] if isinstance(a, s.Imm) else low.source_type(a)
        if t.name == "f32":
            raise low.fail(f"{call.fn}: '{a}' est f32 ; un argument variadique flottant est un double en C : f64({a})")
        if t.cls is RegClass.VEC and not t.scalar:
            raise low.fail(f"{call.fn}: '{a}' ({t.name}) : un vecteur ne passe pas par '...'")
        out.append(s.Param(f"...{k}", t.name, line))
    return tuple(out)


def ret_kinds(ret: str | None) -> list[str] | None:
    """`-> (u64, f64)`: ["u64", "f64"]; None for one result or none."""
    if ret is None or not ret.startswith("("):
        return None
    return [k.strip() for k in ret[1:-1].split(",")]


def result_registers(types: list[Type]) -> list[str] | str:
    """Where several results travel, as System V returns a small struct: the integers in rax
    then rdx, the floats in xmm0 then xmm1. A message when they do not fit there."""
    gpr, vec = ["rax", "rdx"], ["xmm0", "xmm1"]
    out: list[str] = []
    for t in types:
        if t.cls is RegClass.VEC and not t.scalar:
            return f"{t.name} : un vecteur est un résultat seul (-> {t.name}), pas dans une liste"
        free = gpr if t.cls is RegClass.GPR else vec
        if not free:
            n = sum(1 for x in types if x.cls is t.cls)
            what, regs = ("entiers", "rax et rdx") if t.cls is RegClass.GPR else ("flottants", "xmm0 et xmm1")
            return (
                f"{n} résultats {what} : {regs} n'en portent que 2. Au-delà, le System V les renvoie en "
                "mémoire (pointeur caché, copie) : passe un ptr<Struct> où la fonction écrit"
            )
        out.append(free.pop(0))
    return out


def _parallel_moves(low: Lowerer, moves: list[tuple[s.Name | s.Mem, str, Type]]) -> None:
    """dest <- register, all at once: a destination that is the source of another move waits
    for it; a swap (q in rdx, r in rax) is an xchg, or goes through a temporary for floats."""

    def mov(dest: s.Name | s.Mem, src: str, t: Type) -> None:
        low.type = t
        if isinstance(dest, s.Mem):
            low.emit("mov" if t.cls is RegClass.GPR else low.mov_mem, low.operand(dest), RegOp(src))
        else:
            low.emit("mov" if t.cls is RegClass.GPR else low.mov_reg, low.reg(dest), RegOp(src))

    def canon(r: str) -> str:
        return reg_info(r).canonical  # type: ignore[union-attr]

    def home(dest: s.Name, t: Type) -> RegOp:
        low.type = t
        return low.reg(dest)

    pending: list[tuple[s.Name, str, Type]] = []
    for dest, src, t in moves:
        if isinstance(dest, s.Mem):
            mov(dest, src, t)  # memory: no register to wait for
            continue
        if home(dest, t).info.canonical != canon(src):
            pending.append((dest, src, t))
    while pending:
        sources = [canon(src) for _, src, _ in pending]
        ready = next((k for k, (d, _, u) in enumerate(pending) if home(d, u).info.canonical not in sources), None)
        if ready is not None:
            mov(*pending.pop(ready))
            continue
        dest, src, t = pending.pop(0)  # a swap
        held = home(dest, t)
        if t.cls is RegClass.GPR:
            low.emit(
                "xchg", RegOp(sized(held.info.canonical, RegClass.GPR, 64)), RegOp(sized(canon(src), RegClass.GPR, 64))
            )
            moved = src  # what was in dest is now in src
        else:
            tmp = low.temp()
            low.emit(low.mov_reg, tmp, held)
            mov(dest, src, t)
            moved = tmp.info.name
        pending = [(d, moved if canon(x) == held.info.canonical else x, u) for d, x, u in pending]
        pending = [(d, x, u) for d, x, u in pending if home(d, u).info.canonical != canon(x)]  # now in place


def return_register(t: Type) -> str:
    """rax for an integer or a pointer, xmm0 / ymm0 for a float or a vector."""
    return "rax" if t.cls is RegClass.GPR else sized("zmm0", RegClass.VEC, t.bits)


def allocate(
    f: s.Function,
    clobbered: set[str] | frozenset[str] = frozenset(),
    *,
    strict: bool = False,
    outgoing: int = 0,
    call_writes: Mapping[str, frozenset[str]] | None = None,
    noreturn: frozenset[str] = frozenset(),
    held: int = 1,
    free_params: bool = False,
    aligned: bool | None = None,
    hungry: Mapping[int, int] | None = None,
) -> Allocation:
    """`clobbered`: registers that the functions f calls may write; used only when nothing else is free.
    `aligned`: rsp 16-aligned at the calls (a frame); `strict` by default, False when the only
    calls are system calls (the kernel does not use our stack).
    `strict` (f makes typed calls): a variable live across a call is not in a register that
    this call writes: its arguments, its result and what the callee writes (`call_writes`,
    by callee; `clobbered` for a callee it does not name). A parameter that arrives in one is
    copied at the entry. `outgoing`: bytes at the bottom of the frame for the stack arguments.
    `hungry`: when given, the registers kept free beyond the first are kept only where they are
    needed: the k-th one is refused to a variable live at a statement that needs more than k
    temporaries (its estimate, or the need recorded for its line: line -> registers). A big
    function with one greedy expression keeps its registers elsewhere."""
    decls = [st for st in walk(f.body) if isinstance(st, s.VarDecl)]
    variables = {p.name for p in f.params} | {d.name for d in decls}
    reserved = named_registers(f, variables)
    dynamic = stack_allocs(f)  # #373: rbp holds the frame, rsp moves under it
    if dynamic:
        reserved = reserved | {"rbp"}
    out = Allocation({}, reserved, [])
    out.dynamic, out.outgoing = dynamic, outgoing
    addressed = address_taken(f)
    out.addressed = frozenset(addressed)
    live = live_ranges(f, noreturn)
    only_cold = cold_calls(f) if live is None and strict else None
    calling = strict and only_cold is None  # a call on the way of every iteration: registers must survive it
    out.named = frozenset(reserved)
    if live is not None:
        out.spans, out.positions, out.segments = live.ranges, live.positions, live.segments

    def crosses_call(name: str) -> bool:
        """Live at a typed call: its register must survive the call."""
        if not calling:
            return False
        return live is None or any(live.across(name, c) for c in live.calls)

    typed = {p.name: type_of(p.kind) for p in f.params} | {d.name: type_of(d.kind) for d in decls}
    wide = frozenset(n for n, t in typed.items() if t is not None and t.cls is RegClass.VEC and t.bits > 128)

    def lost(name: str, writes: Set[str]) -> set[str]:
        """The registers where `name` does not survive a call: all of a vector, vzeroupper included."""
        return calls.lost_wide(writes) if name in wide else set(writes)

    def crossed(name: str) -> set[str]:
        """Registers written by the calls that `name` lives across."""
        if not calling:
            return set()
        if live is None or call_writes is None:
            return lost(name, clobbered)
        out: set[str] = set()
        for c, callee in zip(live.calls, live.callees, strict=True):
            if live.across(name, c):
                out |= lost(name, call_writes.get(callee, clobbered))
        return out

    def calls_across(name: str) -> list[str]:
        """The functions called while `name` is live (its register must survive them)."""
        if not crosses_call(name):
            return []
        if live is None:
            return sorted(callees(f))
        return sorted({g for c, g in zip(live.calls, live.callees, strict=True) if live.across(name, c)})

    has_div = bool(int_divisions(f))

    def at_div(name: str) -> frozenset[str]:
        """The registers it cannot be in, live at an integer division (rax and rdx, which div
        overwrites) or a cas (rax, which cmpxchg takes)."""
        if not has_div:
            return frozenset()
        if live is None:
            return DIV_REGS
        return frozenset().union(*(live.taken_at.get(d, DIV_REGS) for d in live.divs if live.live_at(name, d)))

    def off_count(name: str) -> bool:
        """Live at a rotation by another variable: better not in rcx, where rol wants the count."""
        if live is None or not live.turns:
            return False
        return any(live.live_at(name, at) and by != {name} for at, by in live.turns)

    counting = {n for _, by in live.turns for n in by} if live is not None else set()

    places = arg_locations(f.params)  # System V: the n-th integer argument is in ABI_GPR[n]
    taken: dict[RegClass, list[tuple[str, str]]] = {RegClass.GPR: [], RegClass.VEC: []}  # (variable, register)
    for p in f.params:
        t = type_of(p.kind)
        if t is None or p.pin is not None:
            continue
        abi = places.get(p.name)
        if isinstance(abi, int):
            out.stack_args[p.name] = abi
            continue
        if abi is None:
            out.errors.append((p.line, f"'{p.name}': plus de registre vecteur d'argument System V (pile non gérée)"))
            continue
        canonical = reg_info(abi).canonical  # type: ignore[union-attr]
        if (
            (crosses_call(p.name) and canonical in crossed(p.name))
            or canonical in at_div(p.name)
            or (canonical == COUNT_REG and off_count(p.name))
            or p.name in addressed
        ):
            out.entry_moves[p.name] = abi  # a call or a div would overwrite it: copied elsewhere at the entry
            continue
        if free_params and p.name not in f.hot:  # a @hot variable needs its register: placed like a variable
            out.entry_moves[p.name] = abi
            continue
        out.registers[p.name] = abi
        taken[t.cls].append((p.name, canonical))  # its register is free again after its last use
    if held > 1:
        # a retry short of temporaries: the parameters fill the caller-saved registers that
        # would be kept free; the least used leave their ABI register (copied at the entry,
        # then placed like a variable: callee-saved register or memory)
        use = usage(f)
        params_gpr = {r for _, r in taken[RegClass.GPR]}
        spare = [c for c in POOL_GPR if c not in reserved and c not in params_gpr]
        for name, reg in sorted(taken[RegClass.GPR], key=lambda x: use.get(x[0], 0.0)):
            if len(spare) >= min(MAX_HELD, held):
                break
            out.entry_moves[name] = out.registers.pop(name)
            taken[RegClass.GPR].remove((name, reg))
            spare.append(reg)
    moved = out.stack_args.keys() | out.entry_moves.keys()
    auto: list[tuple[s.VarDecl | s.Param, Type]] = [
        (p, t) for p in f.params if p.name in moved and (t := type_of(p.kind)) is not None
    ]
    auto += [(d, t) for d in decls if (t := type_of(d.kind)) is not None and d.pin is None]
    in_memory: set[str] = {n for n in addressed if n in variables}  # &x: x lives in its slot
    callee: dict[str, str] = {}  # variable -> callee-saved register
    chosen: dict[str, str] = {}  # variable -> caller-saved register
    weight = usage(f)
    order = {d.name: k for k, (d, _) in enumerate(auto)}
    hints = _return_hints(f)  # rax / xmm0: a result of a call, or the value returned
    raw = {n for st in walk(f.body) if isinstance(st, s.Instr) for o in st.operands for n in _names(o)}
    copies = _copies(f)  # `var a = ptr<f32>(raw)`: a may take the register of raw if raw dies there
    sources = _copy_sources(f)  # a -> each b of a copy a = b (an inlined function's result: one per call)
    declared = {p.name: p.kind for p in f.params} | {d.name: d.kind for d in decls}
    writes = _write_positions(f, live) if live is not None else {}

    def same_value(a: str, b: str) -> bool:
        """One is a copy of the other, written there only, and the other is not written while the
        copy lives: both hold the same value, one register (the parameters an inlined function
        receives: `_json_from.1.c = c`)."""
        assert live is not None
        for x, y in ((a, b), (b, a)):
            kx, ky = declared.get(x, ""), declared.get(y, "")
            if copies.get(x) != y or not (kx == ky or (kx.startswith("ptr<") and ky.startswith("ptr<"))):
                continue
            if len(writes.get(x, ())) != 1 or x not in live.ranges:
                continue
            lo, hi = live.ranges[x]
            if writes[x][0] == lo and not any(lo <= w <= hi for w in writes.get(y, ())):
                return True
        return False

    at_calls = set(live.calls) if live is not None else set()
    # (position, temporaries) of the statements that need more than one: where the registers kept
    # free beyond the first must stay free
    greedy: list[tuple[int, int]] = []
    if hungry is not None and live is not None:
        for st in walk(f.body):
            at = live.positions.get(id(st))
            if at is None:
                continue
            k = max(statement_need(st), hungry.get(getattr(st, "line", -1), 0))
            if k > 1:
                greedy.append((at, k))

    def needs_free(name: str) -> int:
        """The most temporaries needed at once while `name` is live (regional mode)."""
        if live is None:
            return max((k for _, k in greedy), default=1)
        return max((k for at, k in greedy if live.live_at(name, at)), default=1)

    def overlap(a: str, b: str) -> bool:
        """Both live somewhere at once (exactly: a variable has holes where it is written again
        before being read)."""
        if live is None:
            return True
        if same_value(a, b):
            return False
        meets = live.meet(a, b)
        if len(meets) != 1 or meets[0][0] != meets[0][1]:
            return bool(meets)
        at = meets[0][0]  # one position only: where one ends and the other begins?
        first, then = (a, b) if live.ends_at(a, at) and live.starts_at(b, at) else (b, a)
        if not (live.ends_at(first, at) and live.starts_at(then, at)):
            return True
        # `t = g(..., r)` with r dead after: r is read before the call, t written after it
        if at in at_calls and then in hints:
            return False
        return first not in sources.get(then, ())  # the copy reads the source, then writes the same register

    regional: list[str] = []  # kept free only where needed (hungry): kept[1:], in order

    def color(names: list[str], regs: list[str], busy: list[tuple[str, str]]) -> tuple[dict[str, str], list[str]]:
        """Each name gets a register that no overlapping variable holds; a register never
        used yet first (variables share one only when they must)."""
        got: dict[str, str] = {}
        failed: list[str] = []
        holders = list(busy)
        for n in names:
            forbid = {r for other, r in holders if overlap(other, n)}
            if regional:  # the k-th kept register: refused where more than k temporaries are needed
                forbid |= set(regional[: needs_free(n) - 1])
            if crosses_call(n):
                forbid |= crossed(n)
            if cls is RegClass.GPR:
                forbid |= at_div(n)
            used = {r for _, r in holders}
            ok = [c for c in regs if c not in forbid]
            hint = hints.get(n, {}).get(cls)
            if cls is RegClass.GPR and off_count(n):
                ok = [c for c in ok if c != COUNT_REG] or ok
            elif cls is RegClass.GPR and n in counting:
                hint = COUNT_REG
            if n in sources:
                hint = next((r for other, r in holders if other in sources[n] and not overlap(other, n)), hint)
            else:  # the source of a copy placed already: the same register, if they may share it
                hint = next((r for other, r in holders if n in sources.get(other, ()) and r in regs), hint)
            reg = (hint if hint in ok else None) or next((c for c in ok if c not in used), None) or next(iter(ok), None)
            if reg is None:
                failed.append(n)
                continue
            got[n] = reg
            holders.append((n, reg))
        return got, failed

    for cls in (RegClass.GPR, RegClass.VEC):
        wanted = [d.name for d, t in auto if t.cls is cls and d.name not in in_memory]
        if not wanted:
            continue
        caller = [c for c in sorted(_pool(Type("", cls, 64)), key=lambda c: c in clobbered) if c not in reserved]
        params_regs = {r for _, r in taken[cls]}
        free = sum(1 for c in caller if c not in params_regs and not (calling and c in clobbered))
        regs = caller
        # integers: as many as the expressions need; vectors: one (their temporaries are rare,
        # and a ymm register held free is an accumulator less for a GEMM kernel)
        need = max(1, min(MAX_HELD, held)) if cls is RegClass.GPR else 1
        # pressure: one register stays free for computations; more when a first attempt ran
        # out of temporaries (sema retries with held > 1)
        regional.clear()
        if len(wanted) > free or (cls is RegClass.GPR and held > 1 and len(wanted) + need > free):
            kept = [c for c in reversed(caller) if c not in params_regs][:need]
            regs = [c for c in caller if c not in kept]
            if cls is RegClass.GPR and greedy and len(kept) > 1:
                # the first stays free everywhere; the others, only where a statement needs them
                regional.extend(kept[1:])
                regs = [c for c in caller if c != kept[0]]
        got, failed = color(wanted, regs, taken[cls])
        if failed:  # the most used first (uses inside loops weigh more; at equal use, the first declared)
            # those that a written instruction names before all: it takes registers only
            ranked = sorted(wanted, key=lambda n: (n not in raw, -weight.get(n, 0.0), order[n]))
            got, failed = color(ranked, regs, taken[cls])

        def to_callee(failed: list[str], cls: RegClass = cls) -> dict[str, str]:
            """The others: a callee-saved register if used in a loop (a push and a pop per call,
            instead of memory accesses at each iteration), or @hot; else memory."""
            # (a name of a written instruction needs a register, however little it weighs: a
            # profile gives 0 to a path that never ran, #550)
            eligible = [n for n in failed if calling or weight.get(n, 0.0) >= LOOP_WEIGHT or n in f.hot or n in raw]
            if cls is not RegClass.GPR or _no_spill(f) or not eligible:
                return {}
            return color(eligible, [c for c in SAVED_GPR if c not in reserved], [])[0]

        got_saved = to_callee(failed)
        if any(n in f.hot and n not in got_saved for n in failed):  # a @hot one left in memory: hot first
            got, failed = color(sorted(wanted, key=lambda n: (n not in f.hot, -weight.get(n, 0.0), order[n])),
                                regs, taken[cls])  # fmt: skip
            got_saved = to_callee(sorted(failed, key=lambda n: (n not in f.hot, n not in raw)))
        if live is not None:  # a copy of a variable put in a callee-saved register: that register
            for x in list(got):
                y = copies.get(x, "")
                src = got_saved.get(y)
                if src is None or not same_value(x, y):
                    continue
                others = [o for o, r in [*taken[cls], *got.items(), *got_saved.items()] if r == src and o not in (x, y)]
                if not any(overlap(o, x) for o in others):
                    got[x] = src
        chosen.update(got)
        taken[cls] += [(n, r) for n, r in got.items()]
        callee.update(got_saved)
        in_memory |= {n for n in failed if n not in callee}
    out.saved = [c for c in SAVED_GPR if c in callee.values() or (dynamic and c == "rbp")]
    kinds = {d.name: t.cls for d, t in auto} | {p.name: t.cls for p in f.params if (t := type_of(p.kind)) is not None}
    held_regs = {n: r for c in taken.values() for n, r in c} | callee
    for n in in_memory:
        out.why[n] = _why_in_memory(
            n, kinds.get(n, RegClass.GPR), addressed=n in addressed, weight=weight, held=held_regs,
            rivals=[m for m in held_regs if kinds.get(m) is kinds.get(n) and overlap(m, n)],
            across=calls_across(n), callee=callee,
        )  # fmt: skip
    spilled = [(d, t) for d, t in auto if d.name in in_memory and d.name not in out.stack_args]
    why = _no_spill(f) if spilled else None
    offsets: dict[str, int] = {}
    sizes: dict[str, int] = {}
    end = 0
    for d, t in spilled:
        size = t.bits // 8
        start = -(-end // size) * size  # aligned on its size
        offsets[d.name] = start
        end = start + size
    for d in decls:  # local arrays: after the spills
        if not d.kind.startswith("["):
            continue
        elem, count = d.kind[1:-1].split("; ")
        type_of(f"ptr<{elem}>")  # [ptr<Node>; 64]: the first use of ptr<Node> as an element
        if elem not in ELEM_SIZE or not count.isdigit():
            continue
        size = ELEM_SIZE[elem] * int(count)
        align = 32 if size >= 32 else ELEM_SIZE[elem]
        start = -(-end // align) * align
        offsets[d.name], sizes[d.name] = start, size
        end = start + size
    saves = _cold_saves(
        f, live, held={n: r for c in taken.values() for n, r in c} | callee, kinds=kinds,
        call_writes=call_writes, clobbered=clobbered, wide=wide,
    )  # fmt: skip
    saves_end = end
    for at, names in saves.items():  # the slots: after the arrays, shared by the cold calls
        offset = end
        for name, _ in names:
            size = 8 if kinds.get(name, RegClass.GPR) is RegClass.GPR else 32
            offset = -(-offset // size) * size
            offsets[f"{at}:{name}"] = offset
            offset += size
        saves_end = max(saves_end, offset)
    end = saves_end
    # a frame when spills cannot use the red zone, or for typed calls (rsp aligned, stack arguments)
    frame = (
        (bool(spilled or sizes) and (bool(callees(f)) or end > RED_ZONE))
        or (strict if aligned is None else aligned)
        or dynamic
    )  # #373: no red zone under a stack that moves
    if frame:  # rsp 16-aligned at the calls: return address + pushes + frame = 0 mod 16
        total = outgoing + end
        out.frame = total + (8 - (total + 8 * len(out.saved)) % 16) % 16
    for d, t in auto:
        if d.name in in_memory and d.name in out.stack_args:
            continue  # stays where the caller put it (see below)
        if d.name in in_memory:
            kind = "entier" if t.cls is RegClass.GPR else "vecteur"
            if why is not None:
                out.errors.append((d.line, f"plus de registre {kind} libre pour '{d.name}' (spill impossible: {why})"))
                continue
            size = t.bits // 8
            # red zone: [rsp - 8], [rsp - 16]...; frame: [rsp + 0], [rsp + 8]...
            out.spills[d.name] = outgoing + offsets[d.name] if frame else -(offsets[d.name] + size)
            continue
        if d.name in callee:
            reserved.add(callee[d.name])
            out.registers[d.name] = sized(callee[d.name], t.cls, t.bits)
            continue
        reserved.add(chosen[d.name])
        out.registers[d.name] = sized(chosen[d.name], t.cls, t.bits)
    for name in out.stack_args:
        if name in in_memory:
            out.spills[name] = out.entry_offset(name)
    for name, size in sizes.items():
        out.arrays[name] = outgoing + offsets[name] if frame else -(offsets[name] + size)
    assert not saves or frame, f"{f.name}: cold saves without a frame"  # they would overwrite the return address
    for at, names in saves.items():  # strict (a typed call): always a frame
        out.cold_saves[at] = [(n, reg, outgoing + offsets[f"{at}:{n}"]) for n, reg in names]
    if free_params:
        return out
    if any(n in in_memory for n in f.hot) and set(out.registers) - set(f.hot):
        # a @hot variable left in memory while a parameter holds a register (all of them, when
        # f has no live ranges: labels, goto): the parameters leave their ABI registers
        again = allocate(f, clobbered, strict=strict, outgoing=outgoing, call_writes=call_writes,
                         noreturn=noreturn, held=held, free_params=True, aligned=aligned, hungry=hungry)  # fmt: skip
        if not any(n in again.why for n in f.hot):
            return again
    elif out.why and live is not None:
        # a variable in memory used more than a parameter that keeps its register all along (n in
        # _json_tape, read twice, against c, the current byte): the parameters leave their ABI
        # registers if less use is left in memory then
        use = usage(f)
        in_regs = [use.get(p.name, 0.0) for p in f.params if p.name in out.registers]
        if in_regs and max(use.get(n, 0.0) for n in out.why) > min(in_regs):
            again = allocate(f, clobbered, strict=strict, outgoing=outgoing, call_writes=call_writes,
                             noreturn=noreturn, held=held, free_params=True, aligned=aligned,
                             hungry=hungry)  # fmt: skip
            if sum(use.get(n, 0.0) for n in again.why) < sum(use.get(n, 0.0) for n in out.why):
                return again
    return out


def _cold_saves(
    f: s.Function,
    live: LiveRanges | None,
    *,
    held: Mapping[str, str],
    kinds: Mapping[str, RegClass],
    call_writes: Mapping[str, frozenset[str]] | None,
    clobbered: set[str] | frozenset[str],
    wide: frozenset[str],
) -> dict[int, list[tuple[str, str]]]:
    """For each call in a @cold block: the variables live across it (before and after) in a
    register it writes, except the one it assigns. Statement id -> [(variable, register)].
    Without live ranges (labels, goto), all of them, when every call of f is cold."""
    if live is None:
        only = cold_calls(f) or []
        sites = [(_FOREVER // 2, callee, id(st)) for st, callee in only]
    else:
        sites = list(live.cold_calls)
    statements = {id(st): st for st in walk(f.body)}
    out: dict[int, list[tuple[str, str]]] = {}
    for at, callee, sid in sites:
        writes = call_writes.get(callee, clobbered) if call_writes is not None else clobbered
        st = statements.get(sid)
        assigned: set[str] = set()
        match st:
            case s.VarDecl(name=name):
                assigned = {name}
            case s.Assign(target=target):
                assigned = set(_names(target))
        # live before and after it; without live ranges, all of them
        across = set(held) if live is None else {n for n in live.ranges if live.across(n, at)}
        halves = calls.lost_wide(writes)
        names = [
            (n, reg)
            for n, reg in held.items()
            if reg in (halves if n in wide else writes) and n in across and n not in assigned
        ]
        if names:
            out[sid] = sorted(names, key=lambda x: (kinds.get(x[0]) is not RegClass.GPR, x[1]))
    return out


def _why_in_memory(
    name: str,
    cls: RegClass,
    *,
    addressed: bool,
    weight: Mapping[str, float],
    held: Mapping[str, str],
    rivals: list[str],
    across: list[str],
    callee: Mapping[str, str],
) -> str:
    """Why the allocator left `name` in memory, in words (for @expect(in_register(...)))."""
    if addressed:
        return f"son adresse est prise (&{name}) : elle vit à son adresse"
    ahead = sorted(rivals, key=lambda m: -weight.get(m, 0.0))
    shown = ", ".join(f"{m} ({held[m]})" for m in ahead[:8]) + (" ..." if len(ahead) > 8 else "")
    if across:
        shown_calls = ", ".join(across)
        if cls is RegClass.VEC:
            return f"vivante à travers l'appel à {shown_calls} : aucun registre vecteur ne survit à un appel (System V)"
        taken = [m for m in ahead if m in callee]
        return (
            f"vivante à travers l'appel à {shown_calls} : seuls les {len(SAVED_GPR)} registres préservés "
            f"({', '.join(SAVED_GPR)}) y survivent, pris par " + (", ".join(f"{m} ({callee[m]})" for m in taken) or "?")
        )
    if weight.get(name, 0.0) < LOOP_WEIGHT:
        return f"utilisée hors des boucles seulement : les registres vont d'abord aux variables des boucles ({shown})"
    kind = "entier" if cls is RegClass.GPR else "vecteur"
    return (
        f"plus de registre {kind} libre : {len(ahead)} variables vivantes en même temps passent avant, les plus "
        f"utilisées (une occurrence pèse 8^profondeur de boucle) : {shown}"
    )


def copy_plan(size: int) -> list[tuple[int, int]]:
    """Pieces of a copy of `size` bytes: (offset, bytes), the widest first (32, 16, 8, 4, 2, 1)."""
    plan: list[tuple[int, int]] = []
    offset = 0
    for n in (32, 16, 8, 4, 2, 1):
        while size - offset >= n:
            plan.append((offset, n))
            offset += n
    return plan


def _shifted(mem: s.Mem, offset: int, size: str) -> s.Mem:
    """mem + offset, accessed with `size`."""
    terms = [t for t in mem.terms if t.name is not None]
    disp = sum(t.disp for t in mem.terms if t.name is None) + offset
    if disp:
        terms.append(s.MemTerm(None, disp=disp))
    return s.Mem(tuple(terms), size, mem.symbol)


FIRST_HELD = 4  # registers kept free for intermediate results when a function runs out of them: at most
MAX_HELD = 9  # and when that is not enough, one more at a time up to here


def _su(e: s.Expr | None) -> int:
    """Registers needed to compute e (Sethi-Ullman): a leaf 1, a + b the larger of the two
    sides, one more when they are equal (the first is held while the second is computed)."""
    match e:
        case s.BinOp(_, lhs, rhs):
            direct = isinstance(rhs, (s.Name, s.Mem, s.FloatLit)) or (isinstance(rhs, s.Imm) and fits32(rhs.value))
            a, b = _su(lhs), 0 if direct else _su(rhs)  # an imm64 goes through a register (movabs)
            return max(a, b) if a != b else a + 1
        case s.Convert(_, arg) | s.Call(_, arg):
            return _su(arg)
        case s.Index(_, index, _):
            return max(1, _su(index))
        case None:
            return 0
    return 1


def _cond_need(c: s.CondExpr) -> int:
    match c:
        case s.Cond(lhs, _, rhs):
            computed = [e for e in (lhs, rhs) if not isinstance(e, (s.Name, s.Imm, s.Mem))]
            if len(computed) == 2:
                return max(_su(lhs), 1 + _su(rhs))  # the first result is held during the second
            return _su(computed[0]) if computed else 0
        case s.BoolOp(_, lhs, rhs):
            return max(_cond_need(lhs), _cond_need(rhs))
        case s.Not(inner):
            return _cond_need(inner)
    return 0


def temp_need(f: s.Function) -> int:
    """Temporaries the statements of f may need at once (an estimate, by expression shape)."""
    return max((statement_need(st) for st in walk(f.body)), default=0)


def statement_need(st: s.Stmt) -> int:
    """Temporaries one statement may need at once (an estimate, by expression shape)."""
    need = 0
    call = getattr(st, "init", None) or getattr(st, "value", None) or getattr(st, "call", None)
    if isinstance(call, s.FnCall) and call.args:
        # arguments computed in their registers, each held once loaded: an argument that
        # needs a temporary (a 64-bit constant) needs one besides its own register
        need = max(need, 1 + max(_su(a) for a in call.args))
    match st:
        # the Lowerer computes the sides of an operation aside before combining them: one
        # more than Sethi-Ullman for a statement (and for x op= e, e itself aside)
        case s.Assign(_, op, value) if isinstance(value, s.BinOp):
            need = max(need, _su(value) + (2 if op else 1))
        case s.Assign(_, op, value) if op:
            need = max(need, 1)
        case s.VarDecl(init=init) if isinstance(init, s.BinOp):
            need = max(need, _su(init) + 1)
        case s.If(cond=c) | s.Loop(cond=c):
            need = max(need, _cond_need(c))
        case s.Return(value) if isinstance(value, s.BinOp):
            need = max(need, _su(value))
    return need


def _return_hints(f: s.Function) -> dict[str, dict[RegClass, str]]:
    """Variables that receive the result of a call, or are returned: in the return register
    (rax / xmm0) they need no copy."""
    names: set[str] = set()
    pairs: dict[str, dict[RegClass, str]] = {}
    for st in walk(f.body):
        match st:
            case s.VarDecl(name=n, init=s.FnCall()) | s.Assign(target=s.Name(n), op="", value=s.FnCall()):
                names.add(n)
            case s.Return(value=s.Name(n)):
                names.add(n)
            case s.Assign(target=s.Values(items), value=s.FnCall()) | s.Return(value=s.Values(items)):
                for k, item in enumerate(items[:2]):  # rax, rdx / xmm0, xmm1 (by position: a guess)
                    if isinstance(item, s.Name):
                        pairs[item.ident] = {RegClass.GPR: ("rax", "rdx")[k], RegClass.VEC: f"zmm{k}"}
    return {n: {RegClass.GPR: "rax", RegClass.VEC: "zmm0"} for n in names} | pairs


def _copy_sources(f: s.Function) -> dict[str, set[str]]:
    """`var a: T = b`, `a = b`, `var a = ptr<f32>(b)`: a -> every b copied into a (the same value,
    maybe another type; an inlined function's result: one b per call)."""
    out: dict[str, set[str]] = {}
    for st in walk(f.body):
        match st:
            case s.VarDecl(name=n, init=s.Name(src)) | s.Assign(target=s.Name(n), op="", value=s.Name(src)):
                pass
            case s.VarDecl(name=n, init=s.Convert(kind, s.Name(src))) if kind.startswith("ptr<"):
                pass
            case s.Assign(target=s.Name(n), op="", value=s.Convert(kind, s.Name(src))) if kind.startswith("ptr<"):
                pass
            case _:
                continue
        out.setdefault(n, set()).add(src)
    return out


def _copies(f: s.Function) -> dict[str, str]:
    """a -> b of the last copy a = b (see _copy_sources)."""
    out: dict[str, str] = {}
    for st in walk(f.body):
        match st:
            case s.VarDecl(name=n, init=s.Name(src)) | s.Assign(target=s.Name(n), op="", value=s.Name(src)):
                out[n] = src
            case s.VarDecl(name=n, init=s.Convert(kind, s.Name(src))) if kind.startswith("ptr<"):
                out[n] = src
            case s.Assign(target=s.Name(n), op="", value=s.Convert(kind, s.Name(src))) if kind.startswith("ptr<"):
                out[n] = src
    return out


_READ_ONLY = (s.If, s.While, s.Loop, s.Match, s.Arm, s.Return, s.Break, s.Continue, s.Goto, s.Label, s.CallStmt)


def _write_positions(f: s.Function, live: LiveRanges) -> dict[str, list[int]]:
    """Where each variable is written, by statement position. A statement that is not a
    declaration, an assignment or a control statement writes, for all we know, every name it holds."""
    out: dict[str, list[int]] = {}
    stack: list[object] = [f.body]
    while stack:
        node = stack.pop()
        if isinstance(node, (tuple, list)):
            stack.extend(node)
            continue
        if not dataclasses.is_dataclass(node) or isinstance(node, type):
            continue
        at = live.positions.get(id(node))
        if at is not None and not isinstance(node, _READ_ONLY):
            match node:
                case s.VarDecl(name=name):
                    names = [name]
                case s.Assign(target=s.Name(name)):
                    names = [name]
                case s.Assign(target=s.Values(items)):
                    names = [x.ident for x in items if isinstance(x, s.Name)]
                case s.Assign():
                    names = []
                case _:
                    names = _all_names(node)
            for name in names:
                out.setdefault(name, []).append(at)
        stack.extend(getattr(node, fl.name) for fl in dataclasses.fields(node))
    return out


def _all_names(node: object) -> list[str]:
    """Every string a node holds (names among them)."""
    found: list[str] = []
    stack: list[object] = [node]
    while stack:
        x = stack.pop()
        if isinstance(x, str):
            found.append(x)
        elif isinstance(x, (tuple, list)):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, fl.name) for fl in dataclasses.fields(x))
    return found


LOOP_WEIGHT = 8.0  # usage() of one occurrence inside a loop
_FOREVER = 1 << 30


@dataclass
class LiveRanges:
    ranges: dict[str, tuple[int, int]]  # variable -> first and last position where it is live
    calls: list[int]  # positions of the typed calls
    callees: list[str] = dataclasses.field(default_factory=list)  # ... and the function each one calls
    divs: list[int] = dataclasses.field(default_factory=list)  # integer divisions (div uses rax, rdx)
    positions: dict[int, int] = dataclasses.field(default_factory=dict)  # id(statement) -> its position
    # the registers taken at a position of `divs` when not both rax and rdx (cas: rax only)
    taken_at: dict[int, frozenset[str]] = dataclasses.field(default_factory=dict)
    # typed calls in a @cold block: (position, callee, statement id). Not in `calls`: a variable
    # may live across one in a register it writes; that call alone saves and restores it
    cold_calls: list[tuple[int, str, int]] = dataclasses.field(default_factory=list)
    # rotations by a variable (rol r, cl): their position, and the variables that count
    turns: list[tuple[int, frozenset[str]]] = dataclasses.field(default_factory=list)
    # where each variable is really live: runs of positions, in order, disjoint (`ranges` is their
    # hull). A variable carried by a loop covers it; one written again on every path before its
    # next read has a hole there, where its register may hold another
    segments: dict[str, tuple[tuple[int, int], ...]] = dataclasses.field(default_factory=dict)
    flow: Flow | None = None  # by position: what comes in live, goes out live, takes a register

    def pieces(self, name: str) -> tuple[tuple[int, int], ...]:
        got = self.segments.get(name)
        if got is not None:
            return got
        hull = self.ranges.get(name)
        return (hull,) if hull is not None else ()

    def live_at(self, name: str, at: int) -> bool:
        """Live at this position (read, written or carried through it)."""
        if self.flow is not None and at in self.flow.taken:
            return bool(self.flow.taken[at] & self.flow.bits.get(name, 0))
        return any(lo <= at <= hi for lo, hi in self.pieces(name))

    def across(self, name: str, at: int) -> bool:
        """Live before and after this position (by the flow, not the order of the positions):
        what it does (a call) must leave it alone."""
        if self.flow is not None and at in self.flow.taken:
            b = self.flow.bits.get(name, 0)
            return bool(self.flow.came[at] & self.flow.goes[at] & b)
        return any(lo < at < hi for lo, hi in self.pieces(name))

    def meet(self, a: str, b: str) -> list[tuple[int, int]]:
        """Where a and b are both live: runs of positions (empty: they may share a register)."""
        out: list[tuple[int, int]] = []
        for lo1, hi1 in self.pieces(a):
            for lo2, hi2 in self.pieces(b):
                lo, hi = max(lo1, lo2), min(hi1, hi2)
                if lo <= hi:
                    out.append((lo, hi))
        return out

    def ends_at(self, name: str, at: int) -> bool:
        """Read there for the last time: live at `at`, not after it."""
        if self.flow is not None and at in self.flow.taken:
            b = self.flow.bits.get(name, 0)
            return bool(self.flow.taken[at] & b) and not self.flow.goes[at] & b
        return any(hi == at for _, hi in self.pieces(name))

    def starts_at(self, name: str, at: int) -> bool:
        """Given its value there: live at `at`, not coming in live."""
        if self.flow is not None and at in self.flow.taken:
            b = self.flow.bits.get(name, 0)
            return bool(self.flow.taken[at] & b) and not self.flow.came[at] & b
        return any(lo == at for lo, _ in self.pieces(name))


@dataclasses.dataclass
class Flow:
    """The exact liveness at each position, as bit sets (`bits`: a variable's bit)."""

    bits: dict[str, int]
    came: dict[int, int]  # live when the statement starts (and holding a value)
    goes: dict[int, int]  # live when it is done
    taken: dict[int, int]  # in a register there: came, read or written


def int_divisions(f: s.Function) -> list[s.Assign | s.VarDecl]:
    """Integer divisions and remainders (`q = a / b`, `x %= n`): rax and rdx are taken there."""
    kinds = {p.name: p.kind for p in f.params} | {d.name: d.kind for d in walk(f.body) if isinstance(d, s.VarDecl)}
    out: list[s.Assign | s.VarDecl] = []
    modes = ["wrap"]
    for st in walk(f.body):
        if isinstance(st, s.OverflowMode):
            modes.pop() if st.mode == "end" else modes.append(st.mode)
            continue
        if modes[-1] == "check" and isinstance(st, (s.Assign, s.VarDecl)) and _u64_product(st, kinds):
            out.append(st)  # overflow(check): x = a * b on u64 is a mul
            continue
        if isinstance(st, s.VarDecl) and isinstance(st.init, s.BinOp) and st.init.op in s.DIVLIKE:
            t = type_of(st.kind)
            if t is not None and t.cls is RegClass.GPR:
                out.append(st)
            continue
        if not isinstance(st, s.Assign):
            continue
        if not st.op and isinstance(st.value, s.Atomic) and st.value.fn == "cas":
            out.append(st)  # lock cmpxchg: the expected value in rax
            continue
        divides = st.op in ("/", "%") or (
            not st.op and isinstance(st.value, s.BinOp) and st.value.op in {*s.DIVLIKE, "mul_overflow"}
        )  # mul_overflow: unsigned, `mul` (rdx:rax)
        if not divides:
            continue
        kind = _written_kind(st.target, kinds)
        if kind is None:  # a global: the operands say whether it is a float division
            sides = (st.value.lhs, st.value.rhs) if isinstance(st.value, s.BinOp) and not st.op else (st.value,)
            floats = any(isinstance(x, s.FloatLit) or _written_kind(x, kinds) in ("f32", "f64") for x in sides)
            integer = not floats
        else:
            t = type_of(kind)
            integer = t is not None and t.cls is RegClass.GPR
        if integer:
            out.append(st)
    return out


def _written_kind(e: s.Expr, kinds: dict[str, str]) -> str | None:
    """Type of a variable, of an element (of a pointer or of a local array) or of a struct field.
    None: not known from the function alone (a global)."""
    match e:
        case s.Name(ident):
            return kinds.get(ident)
        case s.Index(base, _, field):
            if (seen := view_elem(field)) is not None:
                return seen
            kind = kinds.get(base, "")
            if kind.startswith("ptr<"):
                elem = kind[4:-1]
            elif kind.startswith("[") and ";" in kind:
                elem = kind[1 : kind.index(";")].strip()
            else:
                return None
            return (field_at(elem, field or "") or (None, 0))[0] if elem in STRUCTS else elem
    return None


def _u64_product(st: s.Assign | s.VarDecl, kinds: dict[str, str]) -> bool:
    """`x = a * b` / `x *= b` with x a u64 (variable or element) and no constant operand."""
    if isinstance(st, s.VarDecl):
        st = s.Assign(s.Name(st.name), "", st.init if st.init is not None else s.Imm(0), st.line)
    if _written_kind(st.target, kinds) not in ("u64", None):  # None: a global, perhaps a u64
        return False
    if st.op == "*":
        operands: tuple[s.Expr, ...] = (st.value,)
    elif not st.op and isinstance(st.value, s.BinOp) and st.value.op == "*":
        operands = (st.value.lhs, st.value.rhs)
    else:
        return False
    return not any(isinstance(x, s.Imm) for x in operands)


NORETURN = "noreturn"  # `extern fn abort() -> noreturn`


def _call_of(st: s.Stmt) -> s.FnCall | None:
    match st:
        case s.CallStmt(call) | s.VarDecl(init=s.FnCall() as call) | s.Assign(value=s.FnCall() as call):
            return call
        case s.Return(value=s.FnCall() as call):
            return call
    return None


def dead_end_calls(f: s.Function, noreturn: frozenset[str]) -> set[int]:
    """Calls after which nothing of the function is read: a call to abort(), and the calls
    before it in the same block when no statement in between reads a variable
    (`write(2, "...", 30) ; abort()`). No value needs to survive them. Also a call in tail
    position, `return f(x)` or `f(x)` then `return`: after it the function only returns, so a
    variable read further down the text (on the other path of an if) need not survive it:
    a slow path in a call keeps the fast path free of callee-saved registers."""
    out: set[int] = set()

    def block(stmts: tuple[s.Stmt, ...]) -> None:
        for st in stmts:
            for v in vars(st).values() if dataclasses.is_dataclass(st) else ():
                if isinstance(v, tuple) and v and all(dataclasses.is_dataclass(x) for x in v):
                    block(v)  # nested blocks (if, loops)
        for k, st in enumerate(stmts):
            if isinstance(st, s.Return) and isinstance(st.value, s.FnCall):
                out.add(id(st))
            nxt = stmts[k + 1] if k + 1 < len(stmts) else None
            if isinstance(st, s.CallStmt) and isinstance(nxt, s.Return) and nxt.value is None:
                out.add(id(st))
        end = next((k for k, st in enumerate(stmts) if (c := _call_of(st)) and c.fn in noreturn), None)
        if end is None:
            return
        out.add(id(stmts[end]))
        if any(True for _ in _names(_call_of(stmts[end]))):
            return  # abort(x): x must survive what comes before
        for st in reversed(stmts[:end]):
            call = _call_of(st)
            if call is None or not isinstance(st, s.CallStmt):
                return  # anything else (a variable written, a loop...): stop there
            out.add(id(st))
            if any(True for _ in _names(call)):
                return  # its arguments are read: what is before must survive

    block(f.body)
    return out


def _written_whole(st: s.Instr, kinds: Mapping[str, str]) -> str | None:
    """The variable that a written instruction sets without reading it (`tzcnt k, m`): like `k = ...`.
    Not a u8 or a u16: an instruction may write the low bits of the register and keep the others."""
    sem = isa.semantics(st.mnemonic)
    whole = sem.known and sem.dest_written and not sem.dest_read
    if not (whole or isa.writes_first(st.mnemonic, len(st.operands))) or not st.operands:
        return None
    first, *others = st.operands
    if not isinstance(first, s.Name) or any(first.ident in _names(o) for o in others):
        return None
    t = type_of(kinds.get(first.ident, ""))
    return first.ident if t is not None and (t.cls is RegClass.VEC or t.width >= 32) else None


def live_ranges(
    f: s.Function, noreturn: frozenset[str] = frozenset(), alias: Mapping[str, str] | None = None
) -> LiveRanges | None:
    """Where each variable is live, on the statements in order (one position each). A range
    that touches a loop covers the whole loop (the value may come back by the back-edge),
    unless the variable is not used before the loop and, in the loop, is first written by a
    statement that runs at every iteration, or each time its other uses do (the same branch of
    an if, of a match), and, when the loop has a break or a continue of its own (they could skip
    that write), it is not read after the loop: then each iteration starts it afresh.
    A `jmp` to a label further down (what @inline makes of a return in a loop) skips statements,
    like a break out of every loop around it: the ranges, intervals of positions, still hold.
    None when the function has any other jump: every variable is then live everywhere.
    `alias` (views.aliases, aarch64): a name -> the variable it stands for, declared nowhere; a
    read of the name is a read of that variable, which stays live until then."""
    occurrences: dict[str, list[tuple[int, bool, tuple[int, ...]]]] = {}  # (position, pure write, path)
    alias = alias or {}
    for p in f.params:
        occurrences[p.name] = [(0, True, ())]
    loops: dict[int, tuple[int, int]] = {}  # construct id -> (start, end); ifs have no entry
    calls: list[int] = []
    callees: list[str] = []
    dead = dead_end_calls(f, noreturn)
    divs: list[int] = []
    dividing = {id(st) for st in int_divisions(f)}
    jumpy: set[int] = set()  # loops with their own break / continue
    left: set[int] = set()  # loops that a jmp leaves: only what is read after them sees the skipped writes
    declared: dict[str, int] = {}
    pos = 1
    path: list[int] = []
    loop_ids: set[int] = set()
    ids = 0
    ahead: set[str] = set()  # the labels jumped to, not met yet
    placed: set[str] = set()
    label_at: dict[str, int] = {}
    loop_end: dict[int, int] = {}  # id(loop) -> the position of its test

    def touch(names: Iterator[str], *, write: bool = False) -> None:
        for n in names:
            occurrences.setdefault(n, []).append((pos, write, tuple(path)))
            if n in alias:
                occurrences.setdefault(alias[n], []).append((pos, False, tuple(path)))

    def assign(target: s.Expr, op: str, value: s.Expr) -> None:
        read = set(_names(value))
        if isinstance(target, s.Name) and not op and target.ident not in read:
            touch(iter(read))
            touch(iter([target.ident]), write=True)
        elif (
            isinstance(target, s.Values)
            and not op
            and all(isinstance(x, s.Name) and x.ident not in read for x in target.items if x is not None)
        ):  # q, r = divmod(a, b): both written
            touch(iter(read))
            touch((x.ident for x in target.items if isinstance(x, s.Name)), write=True)
        else:
            touch(_names(target))
            touch(iter(read))

    kinds = {p.name: p.kind for p in f.params} | {d.name: d.kind for d in walk(f.body) if isinstance(d, s.VarDecl)}
    positions: dict[int, int] = {}
    taken_at: dict[int, frozenset[str]] = {}
    cold_calls: list[tuple[int, str, int]] = []
    cold = 0  # depth of @cold blocks around the statement
    turns: list[tuple[int, frozenset[str]]] = []

    def call_at(callee: str, st: s.Stmt) -> None:
        if cold:
            cold_calls.append((pos, callee, id(st)))
        else:
            calls.append(pos)
            callees.append(callee)

    def visit(stmts: tuple[s.Stmt, ...]) -> bool:
        nonlocal pos, ids, cold
        for st in stmts:
            positions[id(st)] = pos
            if isinstance(st, (s.VarDecl, s.Assign, s.Return)) and (by := frozenset(_counts(st))):
                turns.append((pos, by))
            match st:
                case s.Label(name=name):
                    placed.add(name)
                    ahead.discard(name)
                    label_at[name] = pos
                case s.Goto():
                    return False
                case s.Instr("jmp", (s.Name(name),)) if name not in placed:
                    ahead.add(name)
                    left.update(k for k in path if k in loop_ids)
                case s.Instr(mnemonic=m) if m == "jmp" or m.startswith("j"):
                    return False
                case s.Instr(operands=ops):
                    result = _written_whole(st, kinds)
                    for o in ops[result is not None :]:
                        touch(_names(o))
                    if result is not None:
                        touch(iter([result]), write=True)
                case s.VarDecl(name=name, init=None):
                    declared.setdefault(name, pos)  # no value yet: not live
                case s.VarDecl(name=name, init=init):
                    touch(_names(init))
                    touch(iter([name]), write=True)
                    if isinstance(init, s.FnCall) and id(st) not in dead:
                        call_at(init.fn, st)
                    if id(st) in dividing:
                        divs.append(pos)
                case s.Assign(target, op, value):
                    assign(target, op, value)
                    if isinstance(value, s.FnCall) and id(st) not in dead:
                        call_at(value.fn, st)
                    if id(st) in dividing:
                        divs.append(pos)
                    if isinstance(value, s.Atomic):  # cas: lock cmpxchg takes rax only
                        taken_at[pos] = frozenset({"rax"})
                case s.CallStmt(call):
                    touch(_names(call))
                    if id(st) not in dead:  # abort() and what leads to it: nothing to keep across
                        call_at(call.fn, st)
                case s.Return(value):
                    touch(_names(value))
                    if isinstance(value, s.FnCall) and id(st) not in dead:
                        call_at(value.fn, st)
                case s.Break() | s.Continue():
                    if inner := [k for k in path if k in loop_ids]:
                        jumpy.add(inner[-1])
                case s.Loop(body=body, cond=c, latch=latch):
                    ids += 1
                    me, start = ids, pos
                    loop_ids.add(me)
                    path.append(me)
                    pos += 1
                    if not visit(body) or not visit(latch):
                        return False
                    touch(cond_names(c))
                    path.pop()
                    loops[me] = (start, pos)
                    loop_end[id(st)] = pos
                case s.If(cond=c, then=then, orelse=orelse, cold=is_cold):
                    touch(cond_names(c))
                    ids += 1
                    path.append(ids)
                    pos += 1
                    cold += is_cold
                    if not visit(then):
                        return False
                    cold -= is_cold
                    ids += 1
                    path[-1] = ids  # the else is another place: what one branch writes, it does not see
                    if not visit(orelse):
                        return False
                    path.pop()
                case s.Match(value=value, arms=arms):  # like an if with several branches
                    touch(_names(value))
                    path.append(0)
                    pos += 1
                    for a in arms:
                        ids += 1
                        path[-1] = ids
                        if not visit(a.body):
                            return False
                    path.pop()
            pos += 1
        return True

    if not visit(f.body) or ahead:  # ahead: a jump out of the function, or a register
        return None

    def fresh_each_iteration(occ: list[tuple[int, bool, tuple[int, ...]]], loop: int) -> bool:
        start, end = loops[loop]
        # a break or a continue (like a jmp out) may skip the write: only a value read after the loop
        # can then come from an earlier iteration
        if any(p < start or (p > end and (loop in left or loop in jumpy)) for p, _, _ in occ):
            return False
        inside = [o for o in occ if start <= o[0] <= end]
        if not inside:
            return True
        p0, write, where = min(inside)
        if not write or any(p == p0 and not w for p, w, _ in inside):
            return False
        if loop not in where:
            return True
        # under an if: only when every other use is in the same branch, so after the same write
        # (do-while bodies run at least once: no condition)
        branch = max((k for k in range(where.index(loop) + 1, len(where)) if where[k] not in loops), default=-1) + 1
        return all(at[:branch] == where[:branch] for _, _, at in inside)

    ranges: dict[str, tuple[int, int]] = {}
    for n, at in declared.items():
        occurrences.setdefault(n, [(at, True, ())])  # declared, never used
    for n, occ in occurrences.items():
        lo, hi = min(p for p, _, _ in occ), max(p for p, _, _ in occ)
        changed = True
        while changed:  # a range that touches a loop covers it (nested loops: until stable)
            changed = False
            for k, (start, end) in loops.items():
                if lo <= end and start <= hi and (lo > start or hi < end) and not fresh_each_iteration(occ, k):
                    lo, hi = min(lo, start), max(hi, end)
                    changed = True
        ranges[n] = (lo, hi)
    segments, flow = _exact(f.body, positions, (loop_end, label_at), occurrences)
    for n, pieces in segments.items():  # the hull of where it is really live (within the range above)
        ranges[n] = (pieces[0][0], pieces[-1][1])
    return LiveRanges(ranges, calls, callees, divs, positions, taken_at, cold_calls, turns, segments, flow)


def _exact(
    body: tuple[s.Stmt, ...],
    positions: dict[int, int],
    marks: tuple[dict[int, int], dict[str, int]],
    occurrences: dict[str, list[tuple[int, bool, tuple[int, ...]]]],
) -> tuple[dict[str, tuple[tuple[int, int], ...]], Flow]:
    """Where each variable is live, exactly: the flow between the positions (an if goes to both
    branches, a loop's test back to its start and on, break / continue / jmp to their targets, a
    return nowhere), then the classic backward dataflow (live in = read, or live out and not
    written). A variable occupies its register where it is live in, or written. `marks`: the
    position of each loop's test (by loop id), of each label."""
    loop_end, label_at = marks
    succ: dict[int, list[int]] = {}
    out_of_body = -1

    def edge(a: int, b: int) -> None:
        if b != out_of_body:
            succ.setdefault(a, []).append(b)

    def flow(stmts: tuple[s.Stmt, ...], nxt: int, brk: int, cont: int) -> int:
        """Edges of `stmts`, whose end goes to `nxt`; the position where they start."""
        for st in reversed(stmts):
            nxt = one(st, nxt, brk, cont)
        return nxt

    def one(st: s.Stmt, nxt: int, brk: int, cont: int) -> int:
        at = positions[id(st)]
        match st:
            case s.Return():
                pass
            case s.Break():
                edge(at, brk)
            case s.Continue():
                edge(at, cont)
            case s.Instr("jmp", (s.Name(name),)) if name in label_at:
                edge(at, label_at[name])
            case s.If(then=then, orelse=orelse):
                edge(at, flow(then, nxt, brk, cont))
                edge(at, flow(orelse, nxt, brk, cont))
            case s.Match(arms=arms):
                for a in arms:
                    edge(at, flow(a.body, nxt, brk, cont))
                if all(a.values for a in arms):  # no else: a value of no arm goes on
                    edge(at, nxt)
            case s.Loop(body=inner, latch=latch):
                test = loop_end[id(st)]
                latch_at = flow(latch, test, nxt, test)
                body_at = flow(inner, latch_at, nxt, latch_at)
                edge(at, body_at)
                edge(test, at)  # the back-edge: to the loop's label, then its body
                edge(test, nxt)
            case _:
                edge(at, nxt)
        return at

    edge(0, flow(body, out_of_body, out_of_body, out_of_body))  # the parameters, written at 0
    bit = {n: 1 << k for k, n in enumerate(occurrences)}
    use: dict[int, int] = {}
    defs: dict[int, int] = {}
    for n, occ in occurrences.items():
        for at, write, _ in occ:
            table = defs if write else use
            table[at] = table.get(at, 0) | bit[n]
    nodes = sorted({0, *positions.values(), *loop_end.values()})
    pred: dict[int, list[int]] = {}
    for a, bs in succ.items():
        for b in bs:
            pred.setdefault(b, []).append(a)
    live_in = dict.fromkeys(nodes, 0)
    pending = list(nodes)  # popped from the end: backward
    waiting = set(pending)
    while pending:
        at = pending.pop()
        waiting.discard(at)
        after = 0
        for b in succ.get(at, ()):
            after |= live_in.get(b, 0)
        now = use.get(at, 0) | (after & ~defs.get(at, 0))
        if now != live_in[at]:
            live_in[at] = now
            for a in pred.get(at, ()):
                if a not in waiting:
                    waiting.add(a)
                    pending.append(a)
    # forward: what may hold a value (written, or read: a partial write keeps the rest). Where a
    # variable holds none yet on any path, it is not live, whatever is read later
    held = dict.fromkeys(nodes, 0)
    pending = list(reversed(nodes))  # popped from the end: forward
    waiting = set(pending)
    while pending:
        at = pending.pop()
        waiting.discard(at)
        came = 0
        for a in pred.get(at, ()):
            came |= held[a] | defs.get(a, 0) | use.get(a, 0)
        if came != held[at]:
            held[at] = came
            for b in succ.get(at, ()):
                if b not in waiting:
                    waiting.add(b)
                    pending.append(b)
    names = {b: n for n, b in bit.items()}
    arriving = {at: live_in[at] & held[at] for at in nodes}
    leaving: dict[int, int] = {}
    for at in nodes:
        after = 0
        for b in succ.get(at, ()):
            after |= arriving.get(b, 0)
        leaving[at] = after
    taken = {at: arriving[at] | use.get(at, 0) | defs.get(at, 0) for at in nodes}
    opened: dict[str, int] = {}
    found: dict[str, list[tuple[int, int]]] = {}
    before = 0
    previous = 0
    for at in nodes:
        here = taken[at]
        for b in _bits(before & ~here):  # ended at the previous node
            n = names[b]
            found.setdefault(n, []).append((opened.pop(n), previous))
        for b in _bits(here & ~before):
            opened[names[b]] = at
        before, previous = here, at
    for n, lo in opened.items():
        found.setdefault(n, []).append((lo, previous))
    return {n: tuple(p) for n, p in found.items()}, Flow(bit, arriving, leaving, taken)


def _bits(x: int) -> Iterator[int]:
    while x:
        low = x & -x
        yield low
        x ^= low


def usage(f: s.Function) -> dict[str, float]:
    """How much each name is used: an occurrence weighs 8 ** (loop depth); in a @cold block,
    64 times less (as if two loops further out). With a profile (f.counts, pgo.py): the runs of
    its block per call of the function, the blocks numbered as pgo.blocks numbers them."""
    out: dict[str, float] = {}
    counts = f.counts
    block = 0

    def count(names: Iterator[str], w: float) -> None:
        for n in names:
            out[n] = out.get(n, 0.0) + w

    def weight(depth: int, scale: float, here: int) -> float:
        return counts[here] if counts else 8.0**depth * scale

    def visit(stmts: tuple[s.Stmt, ...], depth: int, scale: float, here: int) -> None:
        nonlocal block
        w = weight(depth, scale, here)
        for st in stmts:
            match st:
                case s.Instr(operands=ops):
                    for o in ops:
                        count(_names(o), w)
                case s.Assign(target, _, value):
                    count(_names(target), w)
                    count(_names(value), w)
                case s.VarDecl(init=init):
                    count(_names(init), w)
                case s.CallStmt(call):
                    count(_names(call), w)
                case s.Return(value):
                    count(_names(value), w)
                case s.Loop(body=body, cond=c, latch=latch):
                    block += 1
                    inner = block
                    visit(body, depth + 1, scale, inner)
                    visit(latch, depth + 1, scale, inner)
                    count(cond_names(c), weight(depth + 1, scale, inner))
                case s.If(cond=c, then=then, orelse=orelse, cold=cold):
                    count(cond_names(c), w)
                    block += 1
                    visit(then, depth, scale / 64 if cold else scale, block)
                    if orelse:
                        block += 1
                        visit(orelse, depth, scale, block)
                case s.Goto(value=value, base=base):
                    count(iter([*_names(value), *([base] if base else [])]), w)
                case s.Match(value=value, arms=arms):
                    count(_names(value), w)
                    for a in arms:
                        block += 1
                        visit(a.body, depth, scale, block)

    visit(f.body, 0, 1.0, 0)
    return out


def _no_spill(f: s.Function) -> str | None:
    """Why spilled variables cannot get a fixed place relative to rsp, if they cannot."""
    if any(isinstance(st, s.Instr) and st.mnemonic in {"push", "pop"} for st in walk(f.body)):
        return "push/pop déplacent rsp"
    return None


# --- expressions -----------------------------------------------------------------------

_NO_REX = frozenset({"rax", "rbx", "rcx", "rdx", "rsi", "rdi", "rbp", "rsp"})  # encodable with ah..dh

INT_OPS = {"+": "add", "-": "sub", "*": "imul", "&": "and", "|": "or", "^": "xor", "<<": "shl"}
# min / max on integers: t = a, then cmp t, b and cmov<cc> t, b when b must win (unsigned, signed).
SELECT = {"min": {False: "a", True: "g"}, "max": {False: "b", True: "l"}}
VEC_OPS = {"+": "vadd", "-": "vsub", "*": "vmul", "/": "vdiv", "max": "vmax", "min": "vmin"}
SETCC = {"<": "setb", "<=": "setbe", ">": "seta", ">=": "setae", "==": "sete", "!=": "setne"}
# keep(a op b, x): the cmov that puts 0 when the comparison does not hold (the opposite condition).
KEEP = {"<": "ae", "<=": "a", ">": "be", ">=": "b", "==": "ne", "!=": "e"}
KEEP_SIGNED = {"<": "ge", "<=": "g", ">": "le", ">=": "l", "==": "ne", "!=": "e"}
SETCC_SIGNED = {"<": "setl", "<=": "setle", ">": "setg", ">=": "setge", "==": "sete", "!=": "setne"}
HORIZONTAL = {"hsum": "add", "hmax": "max", "hmin": "min"}  # across the lanes of a vector
MASKED_LANES = {"f32": 32, "i32": 32, "f64": 64, "i64": 64}  # lanes a mask selects (vmaskmovps, vmaskmovpd)
INT_LANES = {"i32": "f32", "i64": "f64"}  # integer lanes -> the floats whose comparison they hold
INT_LANE_ELEMS = {
    "i32": ("u32", "i32"),
    "i64": ("u64", "i64"),
    "u8": ("u8", "i8"),
}  # integer lanes: the elements they load as is


def float_lanes(name: str) -> str:
    """The float type whose lanes are as wide as name's: i64x4 -> f64x4, f32 -> f32 (#381)."""
    return name.replace("i64", "f64").replace("i32", "f32")


def same_bits(t: Type, at: Type) -> bool:
    """bitcast between t and at (#381): a float and an integer, as many bits, lanes as wide."""

    def kind(x: Type) -> tuple[bool, int, int] | None:  # (float, lane bits, lanes)
        if x.cls is RegClass.GPR and x.pointee is None and x.name != "bool":
            return False, x.width, 1
        if x.elem in ("f32", "f64", "i32", "i64"):
            lane = 64 if x.elem in ("f64", "i64") else 32
            return x.elem.startswith("f"), lane, 1 if x.scalar else x.bits // lane
        return None

    a, b = kind(t), kind(at)
    return a is not None and b is not None and a[0] != b[0] and a[1:] == b[1:]


BUILTINS = (*HORIZONTAL, "splat", "popcount", "mask", "bitcast", *sorted(s.FLOAT_UNARY))
VEC_BITWISE = {"&": "vandps", "|": "vorps", "^": "vxorps"}
INT_BITWISE = {"&": "vpand", "|": "vpor", "^": "vpxor"}  # integer lanes (AVX2)


def _leaves(e: s.Expr) -> Iterator[str]:
    """Variables used as values (not as addresses)."""
    match e:
        case s.Name(ident):
            yield ident
        case s.BinOp(_, lhs, rhs):
            yield from _leaves(lhs)
            yield from _leaves(rhs)


class _LoweringError(Exception):
    pass


def _view32[O: IrOperand](op: O) -> O:
    """The 32-bit form of an operand: rax -> eax, qword [m] -> dword [m]."""
    if isinstance(op, RegOp) and op.info.cls is RegClass.GPR and op.info.bits == 64:
        return RegOp(sized(op.info.canonical, RegClass.GPR, 32))  # type: ignore[return-value]
    if isinstance(op, MemOp) and op.size == "qword":
        return dataclasses.replace(op, size="dword")
    return op


VIEW = "@"  # the field of an access of another type, its index in bytes: p[n - 16].@f32 (views.py)


def view_elem(field: str | None) -> str | None:
    """f32 for the field `@f32`, None for an ordinary one."""
    return field.removeprefix(VIEW) if field is not None and field.startswith(VIEW) else None


def affine(e: s.Expr) -> tuple[dict[str, int], int] | None:
    """e as sum(coef * name) + constant, None if it is not affine."""
    match e:
        case s.Name(ident):
            return {ident: 1}, 0
        case s.Imm(v):
            return {}, v
        case s.BinOp("+" | "-" as op, lhs, rhs):
            a, b = affine(lhs), affine(rhs)
            if a is None or b is None:
                return None
            sign = 1 if op == "+" else -1
            names = dict(a[0])
            for n, c in b[0].items():
                names[n] = names.get(n, 0) + sign * c
            return names, a[1] + sign * b[1]
        case s.BinOp("*", lhs, rhs):
            a, b = affine(lhs), affine(rhs)
            if a is None or b is None or (a[0] and b[0]):
                return None
            (k, (names, c)) = (a[1], b) if not a[0] else (b[1], a)
            return {n: k * v for n, v in names.items()}, k * c
    return None


def fits32(v: int) -> bool:
    return -(1 << 31) <= v < (1 << 31)


class Lowerer:
    """Lowers one assignment to instructions, all tagged with the source statement."""

    def __init__(self, fn: _Fn, stmt: s.Assign) -> None:
        self.fn, self.line, self.origin = fn, stmt.line, str(stmt)
        self.out: list[IrInstr] = []
        self.type = TYPES["u64"]
        self.w32 = False  # integers of 32 bits or less: computed with the 32-bit registers (eax...)
        self.narrow: dict[s.Mem, str] = {}  # a[i] of a ptr<u8>...: element type (loaded with movzx...)
        self.cmp_signed = False  # b = x < y: setl rather than setb
        self.index_temps: list[str] = []  # p[i].x with a 16-byte struct: i*2 computed aside
        self.scaled: dict[tuple[str, int], s.MemTerm] = {}  # computed once per statement
        self.mem_types: dict[s.Mem, Type] = {}  # type of a converted operand that is in memory

    def fail(self, msg: str) -> _LoweringError:
        self.fn.error(self.line, msg)
        return _LoweringError()

    # --- helpers -----------------------------------------------------------------------
    def operand(self, e: s.Operand) -> IrOperand:
        op = self.fn.resolve(e, self.line)
        if op is None:
            raise _LoweringError
        return op

    def reg(self, e: s.Name) -> RegOp:
        op = self.operand(e)
        assert isinstance(op, RegOp)
        return op

    def reads(self, e: s.Expr) -> set[str]:
        out: set[str] = set()
        for n in _names(e):
            if (info := reg_info(self.fn.names.get(n, n))) is not None:
                out.add(info.canonical)
        return out

    def text(self, op: IrOperand) -> str:
        def name(reg: str) -> str:
            info = reg_info(reg)
            lent = info is not None and info.canonical in self.fn.lent  # a dead variable's register, as a temporary
            var = self.fn.owner.get(info.canonical) if info is not None and not lent else None
            return var if var is not None else reg  # also for a narrower view (xor i, i on eax)

        match op:
            case RegOp(r):
                return name(r)
            case ImmOp(v):
                return str(v)
            case MemOp() if op.symbol is not None:
                disp = f" {'-' if op.disp < 0 else '+'} {abs(op.disp)}" if op.disp else ""
                return f"{op.size + ' ' if op.size else ''}[{op.symbol}{disp}]"
            case MemOp():
                parts = [name(op.base)] if op.base else []
                if op.index:
                    parts.append(name(op.index) if op.scale == 1 else f"{name(op.index)}*{op.scale}")
                body = " + ".join(parts)
                if op.disp or not parts:
                    body = f"{body} {'-' if op.disp < 0 else '+'} {abs(op.disp)}" if parts else str(op.disp)
                return f"{op.size + ' ' if op.size else ''}[{body}]"
        return str(op)

    def emit(self, mnemonic: str, *ops: IrOperand) -> None:
        if self.w32:
            ops = tuple(_view32(o) for o in ops)
        text = f"{mnemonic} {', '.join(self.text(o) for o in ops)}".rstrip()
        ir = IrInstr(mnemonic, ops, self.line, text, origin=self.origin)
        self.fn.track(ir)
        self.out.append(ir)

    def temp(self) -> RegOp:
        reg = self.fn.temp(self.type.cls, self.type.bits)
        if reg is None:
            raise self.fail(f"'{self.origin}': plus de registre libre pour un résultat intermédiaire")
        return RegOp(reg)

    def temp_vec(self) -> RegOp:
        """A 128-bit vector temporary, whatever the type of the expression (int_hsum into a GPR)."""
        reg = self.fn.temp(RegClass.VEC, 128)
        if reg is None:
            raise self.fail(f"'{self.origin}': plus de registre vecteur libre pour un résultat intermédiaire")
        return RegOp(reg)

    def release(self, r: RegOp) -> None:
        self.fn.release(r.name)

    # --- types ---------------------------------------------------------------------------
    def check(self, e: s.Expr) -> None:
        t = self.type
        match e:
            case s.Name(ident):
                other = self.fn.var_type(ident, self.line)
                if other is None:
                    raise _LoweringError
                if (
                    other.cls is not t.cls
                    or other.bits != t.bits
                    or other.scalar != t.scalar
                    or (t.elem and other.elem and other.elem != t.elem)
                ):
                    raise self.fail(f"types incompatibles: '{ident}' est {other.name}, l'expression est {t.name}")
                self.check_width(other, str(e))
            case s.Convert(kind, arg, at):
                self.check_convert(kind, arg, at if isinstance(at, Type) else None)
            case s.Imm(v) if t.cls is RegClass.GPR and t.width < 64:
                lo = -(1 << (t.width - 1)) if t.signed else 0
                hi = 1 if t.name == "bool" else (1 << (t.width - 1 if t.signed else t.width)) - 1
                if not lo <= v <= hi:
                    raise self.fail(f"{v} hors de l'intervalle de {t.name} ({lo}..{hi})")
            case s.Index(base, index, field):
                self.check_index(base, index, field)
            case s.Ref(target):
                self.check_ref(target)
            case s.Masked(s.Index(base, index, field), mask):
                self.check_index(base, index, field)
                self.check_mask(mask)
            case s.Call(name, arg):
                self.check_call(name, arg)
            case s.FnCall():
                raise self.fail(f"'{e}': un appel doit être seul à droite de '=' ou après return")
            case s.FloatLit(v) if e.kind is not None and t.elem in ("f32", "f64") and t.elem != e.kind:
                raise self.fail(f"{v!r} est une constante comptime {e.kind}, l'expression est en {t.elem} : "
                                f"écris {t.elem}(...)")  # fmt: skip
            case s.FloatLit(v) if t.cls is RegClass.GPR:
                raise self.fail(f"{v!r} : littéral flottant dans une expression {t.name} (entière)")
            case s.FloatLit(v) if t.elem == "f32" and (why := s.too_big_for_f32(v)):
                raise self.fail(why)
            case s.FloatLit() if t.elem not in ("f32", "f64"):
                raise self.fail(f"'{e}' : type d'élément inconnu pour {t.name}")
            case s.Imm(v) if t.cls is RegClass.VEC and v != 0 and not t.scalar and t.elem not in INT_LANES:
                raise self.fail("vecteur: seule la constante 0 est possible (pas de diffusion implicite)")
            case s.Imm(v) if t.elem in INT_LANES and not -(1 << (ELEM_SIZE[t.elem] * 8 - 1)) <= v < 1 << (
                ELEM_SIZE[t.elem] * 8
            ):
                raise self.fail(f"{v} ne tient pas dans une voie {t.elem}")
            case s.BinOp(op, lhs, rhs):
                if t.cls is RegClass.VEC and t.elem is None:
                    raise self.fail(f"type d'élément inconnu pour {t.name}: déclare par ex. `var x: f32x8 in ymm0`")
                if op in s.COMPARISONS:
                    (self.check_compare_int if t.cls is RegClass.GPR else self.check_compare)(e)
                    return
                if op == "keep":  # made by iterators.py: an integer, a comparison then a value
                    if t.cls is not RegClass.GPR or not isinstance(lhs, s.BinOp) or lhs.op not in s.COMPARISONS:
                        raise self.fail(f"'{e}': keep(comparaison, entier)")
                    self.check_compare_int(lhs, loads=True)
                    self.check(rhs)
                    return
                if op == "select" and t.cls is RegClass.VEC:  # #381: floats or vectors, lane by lane
                    self.check_select_lanes(e)
                    return
                if op == "select":  # on variables and constants (conditions.py)
                    if t.cls is not RegClass.GPR:
                        raise self.fail(f"'{e}': select choisit entre entiers ou pointeurs, ici {t.name}")
                    assert isinstance(lhs, s.BinOp) and isinstance(rhs, s.BinOp)
                    self.check_compare_int(lhs)
                    self.check(rhs.lhs)
                    self.check(rhs.rhs)
                    return
                if op == "fma":  # #631: fma(a, b, c), parsed as fma(a * b, c)
                    if t.elem not in ("f32", "f64"):
                        raise self.fail(f"fma(a, b, c) : des flottants, l'expression est {t.name}")
                    self.check(lhs)
                    self.check(rhs)
                    return
                if op == "mulhi" and (t.cls is not RegClass.GPR or t.width != 64 or t.signed):
                    raise self.fail(f"'{e}': mulhi prend deux u64 (les 64 bits hauts du produit), ici {t.name}")
                if t.cls is RegClass.GPR and op in s.DIVLIKE:
                    what = (
                        "un produit haut s'écrit seul, h = mulhi(a, b) (mul"
                        if op == "mulhi"
                        else ("une division entière s'écrit seule, q = a / b (div")
                    )
                    raise self.fail(f"'{e}': {what} lit rdx:rax et écrit rax, rdx)")
                if t.cls is RegClass.VEC and op == "%":
                    raise self.fail("'%' : entiers seulement")
                if t.name == "bool" and op not in ("", "&", "|", "^"):  # "": p[i] = b
                    raise self.fail(f"bool: seulement &, |, ^ (pas '{op}')")
                if t.elem == "u8" and t.cls is RegClass.VEC and op not in ("", "+", "-", "&", "|", "^"):
                    raise self.fail(f"{t.name}: seuls +, -, &, |, ^ (vpaddb, vpsubb, vpand...), pas '{op}'")
                if t.elem in INT_LANES and op in ("<<", ">>"):  # #628: each lane, by a constant
                    bits = 64 if t.elem == "i64" else 32
                    if not isinstance(rhs, s.Imm) or not 0 <= rhs.value < bits:
                        raise self.fail(f"'{e}': un vecteur se décale d'une constante, de 0 à {bits - 1}")
                    self.check(lhs)
                    return
                if t.elem in INT_LANES and op not in ("", "+", "-", "&", "|", "^") and (op, t.elem) != ("*", "i32"):
                    raise self.fail(
                        f"{t.name}: seuls +, -, &, |, ^, << et >> d'une constante (vpaddd, vpsubd, vpand, "
                        f"vpsllq...), et * en i32x8, pas '{op}'"
                    )
                if op in s.OVERFLOW:
                    raise self.fail(f"'{e}' rend deux valeurs : il s'écrit seul, `r, o = {e}`")
                if op in s.FUNCTIONS and t.elem not in ("f32", "f64") and not (op in SELECT and t.cls is RegClass.GPR):
                    raise self.fail(f"{op}(a, b): flottants seulement (f32, f64, f32x8...), l'expression est {t.name}")
                if t.cls is RegClass.VEC and op in ("<<", ">>"):
                    raise self.fail("décalage de vecteur non pris en charge")
                self.check(lhs)
                self.check(rhs)

    def check_select_lanes(self, e: s.BinOp) -> None:
        """select(a < b, x, y) on floats or vectors: a and b floats with lanes as wide as x's."""
        t = self.type
        cond, pick = e.lhs, e.rhs
        assert isinstance(cond, s.BinOp) and isinstance(pick, s.BinOp)
        if t.elem not in ("f32", "f64", "i32", "i64") or cond.op not in s.COMPARISONS:
            raise self.fail(
                f"'{e}': select choisit entre flottants, vecteurs de flottants ou d'entiers de 32 / 64 bits"
            )
        for side in (cond.lhs, cond.rhs):
            if isinstance(side, s.Name) and self.source_type(side).cls is RegClass.GPR:
                raise self.fail(
                    f"'{e}': entre flottants ou vecteurs, select suit une comparaison de flottants ; "
                    f"'{side}' est {self.source_type(side).name}"
                )
        self.type = TYPES[float_lanes(t.name)]
        try:
            self.check_compare(cond)
        finally:
            self.type = t
        self.check(pick.lhs)
        self.check(pick.rhs)

    def check_bitcast(self, arg: s.Expr) -> None:
        """bitcast(x): x's bits, as many, read as the other kind (float <-> integer, lane by lane)."""
        t, at = self.type, self.source_type(arg)
        if not same_bits(t, at):
            raise self.fail(
                f"bitcast({arg}) : {at.name} en {t.name}, il faut autant de bits, un flottant et un entier"
                " (f64 et u64, f32x8 et i32x8...)"
            )
        self.type = at
        try:
            self.check(arg)
        finally:
            self.type = t

    def check_compare(self, e: s.BinOp) -> None:
        """Floats compared lane by lane; the mask has the floats' type, or integer lanes (i32x8:
        -1 where true, to be added up with vpsubd)."""
        t = self.type
        floats = INT_LANES.get(t.elem or "", t.elem)
        if floats not in ("f32", "f64") or (t.scalar and t.elem in INT_LANES):
            raise self.fail(f"comparaison '{e.op}': flottants seulement (masque f32x8, i32x8...), ici {t.name}")
        if t.elem in INT_LANES:
            self.type = TYPES["f32x8" if floats == "f32" else "f64x4"]
        try:
            self.check(e.lhs)
            self.check(e.rhs)
        finally:
            self.type = t

    def element(self, base: str, field: str | None, *, whole: bool = False) -> tuple[str, int, int]:
        """What base[i] (or base[i].field) designates: element type, stride, field offset.
        `whole`: a struct element itself is allowed (&p[i], its address)."""
        bt = self.fn.var_type(base, self.line)
        if bt is None:
            raise _LoweringError
        if bt.pointee is None:
            raise self.fail(f"'{base}[...]': '{base}' n'est pas un pointeur typé (déclare par ex. `{base}: ptr<f32>`)")
        if (view := view_elem(field)) is not None:
            return view, 1, 0
        stride = ELEM_SIZE[bt.pointee]
        if (inside := array_field(bt.pointee, field)) is not None:
            if inside[0] in STRUCTS and not whole:
                inner = ", ".join(STRUCTS[inside[0]])
                shown = (field or "").replace(INSIDE, "[...]")
                raise self.fail(f"'{base}[...].{shown}' est une struct {inside[0]} : choisis un champ ({inner})")
            return inside
        if bt.pointee in STRUCTS:
            fields = STRUCTS[bt.pointee]
            if field is None and whole:
                return bt.pointee, stride, 0
            if whole and field in SUBSTRUCTS.get(bt.pointee, {}):  # &p[i].pos: a struct inside
                kind, offset = SUBSTRUCTS[bt.pointee][field]
                return kind, stride, offset
            if field in SUBSTRUCTS.get(bt.pointee, {}):
                kind = SUBSTRUCTS[bt.pointee][field][0]
                inner = ", ".join(f"{field}.{k}" for k in STRUCTS[kind])
                raise self.fail(
                    f"'{base}[...].{field}' est une struct {kind} : choisis un champ ({inner}), "
                    f"ou copie-la entière (@copy puis v = {base}[...].{field}, v: {kind})"
                )
            if field is None:
                raise self.fail(f"'{base}[...]' est une struct {bt.pointee} : choisis un champ ({', '.join(fields)})")
            if field not in fields:
                raise self.fail(f"struct {bt.pointee} : pas de champ '{field}' ({', '.join(fields)})")
            kind, offset = fields[field]
            lanes = _vector(kind)
            return (lanes.elem or kind) if lanes is not None else kind, stride, offset
        if field is not None:
            raise self.fail(f"'{base}' pointe des {bt.pointee} : pas de champ '.{field}'")
        return bt.pointee, stride, 0

    def vector_field(self, base: str, field: str | None) -> Type | None:
        """The type of p[i].v, a field that holds a vector: read and written whole."""
        bt = self.fn.var_type(base, self.line)
        held = field_at(bt.pointee or "", field) if bt is not None and field is not None else None
        return _vector(held[0]) if held is not None else None

    def check_index(self, base: str, index: s.Expr, field: str | None = None) -> None:
        t = self.type
        elem, _, _ = self.element(base, field)
        what = str(s.Index(base, index, field))
        if (held := self.vector_field(base, field)) is not None and held.name != t.name:
            raise self.fail(f"types incompatibles: '{what}' est {held.name}, l'expression est {t.name}")
        same_bits = INT_LANE_ELEMS.get(t.elem or "", ()) if t.cls is RegClass.VEC else ()
        if t.cls is RegClass.VEC and t.elem != elem and elem not in same_bits:
            raise self.fail(f"types incompatibles: '{what}' est {elem}, l'expression est {t.name}")
        if t.cls is RegClass.GPR:
            if elem in ("f32", "f64"):
                raise self.fail(f"'{what}' est {elem}: convertis avec {t.name}({what})")
            et = type_of(elem)
            assert et is not None
            self.check_width(et, what)
        self.index_mem(base, index, field, validate=True)  # reports a non-affine index

    def check_width(self, other: Type, what: str) -> None:
        """An integer expression reads narrower integers freely (they are held extended), a
        wider one only through an explicit conversion."""
        t = self.type
        if t.cls is not RegClass.GPR or other.cls is not RegClass.GPR:
            return
        if t.name == "bool" and other.name != "bool":
            raise self.fail(f"'{what}' est {other.name}, l'expression est bool : compare (b = {what} != 0)")
        if other.width > t.width:
            raise self.fail(
                f"'{what}' est {other.name}, plus large que {t.name} : conversion explicite {t.name}({what})"
            )

    def source_type(self, e: s.Expr) -> Type:
        """Type an expression is computed in when nothing imposes one (argument of a conversion)."""
        match e:
            case s.Name(ident):
                t = self.fn.var_type(ident, self.line)
                if t is None:
                    raise _LoweringError
                return t
            case s.Index(base, _, field):
                return type_of(self.element(base, field)[0]) or TYPES["u64"]
            case s.Masked(value, _):
                return self.source_type(value)
            case s.Convert(kind, _):
                return type_of(kind) or TYPES["u64"]
            case s.FloatLit():
                return TYPES["f64"]  # like C: 0.5 is a double
            case s.Ref():
                return type_of(f"ptr<{self.ref_elem(e)}>") or TYPES["ptr"]
            case s.Mem() if e in self.mem_types:
                return self.mem_types[e]
            case s.BinOp(_, lhs, rhs) if isinstance(lhs, (s.Imm, s.FloatLit)) != isinstance(rhs, (s.Imm, s.FloatLit)):
                return self.source_type(rhs if isinstance(lhs, (s.Imm, s.FloatLit)) else lhs)  # 0.5 * x: x's type
            case s.BinOp(_, lhs, rhs):
                a, b = self.source_type(lhs), self.source_type(rhs)
                if a.cls is RegClass.VEC or b.cls is RegClass.VEC:
                    return a if a.cls is RegClass.VEC else b
                return a if a.width >= b.width else b
        return TYPES["u64"]

    def check_convert(self, kind: str, arg: s.Expr, at: Type | None = None) -> None:
        if kind.startswith("ptr<"):
            self.check_ptr_cast(kind, arg)
            return
        t, kt = self.type, TYPES[kind]
        if t.cls is RegClass.VEC and kt != t:
            raise self.fail(f"'{kind}(...)' dans une expression {t.name} : le résultat doit être {t.name}")
        if t.cls is RegClass.GPR:
            if kt.cls is not RegClass.GPR:
                raise self.fail(f"'{kind}(...)' est un flottant, l'expression est {t.name}")
            self.check_width(kt, f"{kind}(...)")
        at = at or self.source_type(arg)
        if at.cls is RegClass.VEC and not at.scalar:
            raise self.fail(f"'{kind}({arg})': conversion de vecteur non prise en charge")
        self.type = at
        try:
            self.check(arg)
        finally:
            self.type = t

    def check_ptr_cast(self, kind: str, arg: s.Expr) -> None:
        """`ptr<f32>(p)`: p is a pointer (or a 64-bit integer: an address); same register, no
        instruction. The result is used where a ptr<f32> is expected."""
        t, kt = self.type, type_of(kind)
        if kt is None:
            raise self.fail(f"'{kind}(...)' : type d'élément inconnu ({', '.join(ELEM_SIZE)})")
        if t.cls is not RegClass.GPR or t.width != 64:
            raise self.fail(f"'{kind}(...)' est une adresse, l'expression est {t.name}")
        if t.pointee is not None and t.name != kind:
            raise self.fail(f"'{kind}(...)' : l'expression attend un {t.name}")
        at = self.source_type(arg)
        if at.cls is not RegClass.GPR or at.width != 64 or (at.pointee is None and at.name not in ("u64", "i64")):
            raise self.fail(f"'{kind}({arg})' : convertit un pointeur ou une adresse u64, pas un {at.name}")
        self.type = at
        try:
            self.check(arg)
        finally:
            self.type = t

    def check_compare_int(self, e: s.BinOp, *, loads: bool = False) -> None:
        """b = x < y: cmp + setcc. Operands: variables or constants, or one 64-bit element
        (a[i] > lim: cmp qword ptr [...], reg, x86 takes one memory operand); signed if one is.
        `loads`: a narrower element is loaded in a register first (int_keep)."""
        signed = False
        kinds = [self.fn.var_type(o.ident, self.line) for o in (e.lhs, e.rhs) if isinstance(o, s.Name)]
        if len(kinds) == 2 and kinds[0] is not None and kinds[0] == kinds[1] and kinds[0].scalar:
            return  # two f32 or two f64: float_setcc
        memory = [o for o in (e.lhs, e.rhs) if isinstance(o, s.Index)]
        for o in (e.lhs, e.rhs):
            if isinstance(o, s.Index) and len(memory) == 1 and (et := self.elem_type(o)).cls is RegClass.GPR:
                if et.width != 64 and not loads:
                    raise self.fail(f"'{e}': un élément {et.name} se charge d'abord (cmp sur 64 bits seulement)")
                self.index_mem(o.base, o.index, o.field, validate=True)
                signed |= et.signed
            elif isinstance(o, s.Name):
                ot = self.fn.var_type(o.ident, self.line)
                if ot is None:
                    raise _LoweringError
                if ot.cls is not RegClass.GPR:
                    raise self.fail(f"'{e}': comparaison d'entiers, '{o}' est {ot.name}")
                signed |= ot.signed
            elif not isinstance(o, s.Imm):
                raise self.fail(f"'{e}': compare des variables ou des constantes (charge d'abord '{o}')")
        if isinstance(e.lhs, s.Imm) and isinstance(e.rhs, s.Imm):
            raise self.fail(f"'{e}': deux constantes")
        self.cmp_signed = signed

    def index_mem(
        self, base: str, index: s.Expr, field: str | None = None, *, validate: bool = False, whole: bool = False
    ) -> s.Mem:
        """`a[i + 8]` with a: ptr<f32> -> `[a + i*4 + 32]`; `p[i].y` with a 16-byte struct ->
        `lea t, [i + i]` then `[p + t*8 + 4]` (x86 scales stop at 8)."""
        elem, stride, offset = self.element(base, field, whole=whole)
        size = ELEM_SIZE.get(elem, 8)  # a ptr<T> field: 8
        form = affine(index)
        what = str(s.Index(base, index, field))
        if form is None:
            raise self.fail(f"'{what}': l'indice doit être de la forme i, i + k, k*i + c")
        names = {n: c for n, c in form[0].items() if c}
        if base.startswith("&"):  # a global array at a constant place (views.globals_at): [rip + G + k]
            disp = form[1] * stride + offset
            place = (s.MemTerm(None, disp=disp),) if disp else ()
            if self.type.cls is RegClass.GPR and size < 8:
                mem = s.Mem(place, SIZE_NAME[size], base[1:])
                self.narrow[mem] = elem
                return mem
            return s.Mem(place, None, base[1:])
        terms = [s.MemTerm(self.in_register(base, validate))]
        if base in self.fn.arrays:  # a local array: [rsp + i*4 + its displacement]
            terms = [s.MemTerm("rsp"), s.MemTerm(None, disp=self.fn.arrays[base])]
        if len(names) > 1 and not validate:
            terms.append(self.summed_index(names, stride))
        for n, c in names.items() if len(names) == 1 else ():
            scale = c * stride
            if scale in (1, 2, 4, 8):
                terms.append(s.MemTerm(self.in_register(n, validate), scale=scale))
            elif not validate:
                terms.append(self.scaled_index(n, scale))
        disp = form[1] * stride + offset
        if disp:
            terms.append(s.MemTerm(None, disp=disp))
        if self.type.cls is RegClass.GPR and size < 8:
            mem = s.Mem(tuple(terms), SIZE_NAME[size])
            self.narrow[mem] = elem
            return mem
        return s.Mem(tuple(terms))

    def constant(self, value: float | int) -> s.Mem:
        """A float literal: a constant in .rodata, read from memory like a global (x86 has no
        float immediate). A scalar: 4 / 8 bytes; a vector: the value in every lane (32 bytes
        for f32x8), so that it folds into the instruction: vmulps ymm0, ymm0, [rip + .LC0]."""
        t = self.type
        assert t.elem is not None
        lanes = 1 if t.scalar else t.bits // (8 * ELEM_SIZE[t.elem])
        key = (t.elem, lanes, value, str(value))  # str: -0.0 and 0.0 are equal keys otherwise
        if key not in self.fn.pool:
            name = f".LC{len(self.fn.pool)}"
            self.fn.pool[key] = s.Global(name, t.elem, lanes, (value,) * lanes, True, self.line)
        size = SIZE_NAME[ELEM_SIZE[t.elem]] if t.scalar else None
        return s.Mem((), size, self.fn.pool[key].name)

    def in_register(self, name: str, validate: bool = False) -> str:
        """A base or an index of an address: a variable kept in memory (spill) is loaded into a
        temporary first (`mov t, [rsp + 16]`, then `[t + i*8]`): x86 addresses only read registers.
        The temporary lives until the end of the statement, like those of scaled_index."""
        if validate or name not in self.fn.spills:
            return name
        if (name, 0) in self.scaled:
            reg = self.scaled[name, 0].name
            assert reg is not None
            return reg
        reg = self.fn.temp(RegClass.GPR, 64)
        if reg is None:
            raise self.fail(f"'{self.origin}': plus de registre libre pour charger '{name}' (en mémoire)")
        self.index_temps.append(reg)
        if (symbol := self.fn.addresses.get(name)) is not None:  # a global's address: recomputed, not reloaded
            self.raw("lea", RegOp(reg), MemOp("rip", None, 1, 0, None, symbol))
        else:
            self.raw("mov", RegOp(reg), self.operand(self.fn.unspill(s.Name(name))))
        self.scaled[name, 0] = s.MemTerm(reg)
        return reg

    def scaled_index(self, name: str, scale: int) -> s.MemTerm:
        """i * scale as an address term when scale is not 1, 2, 4 or 8: one lea when scale is
        k * (1, 2, 4, 8) with k in 2, 3, 4, 5, 8, 9 (`lea t, [i + i*2]` then `[p + t*8]`),
        else mov + imul. The temporary lives until the end of the statement."""
        if (name, scale) in self.scaled:
            return self.scaled[name, scale]
        reg = self.fn.temp(RegClass.GPR, 64)
        if reg is None:
            raise self.fail(f"'{self.origin}': plus de registre libre pour l'indice {name} × {scale}")
        self.index_temps.append(reg)
        t = RegOp(reg)
        src = self.operand(self.fn.unspill(s.Name(name)))
        if not isinstance(src, RegOp):  # in memory (spill): loaded first, lea only reads registers
            self.raw("mov", t, src)
            src = t
        for k in (2, 4, 8, 3, 5, 9):
            rest = scale // k
            if scale % k == 0 and rest in (1, 2, 4, 8) and isinstance(src, RegOp):
                r = src.info.canonical
                # i*2 as [i + i]: [i*2] has no base, so a 32-bit displacement (8 bytes; measured
                # on Gracemont, 16-byte structs: 4.39 -> 3.87 cycles per element)
                mem = MemOp(r, r, 1) if k == 2 else MemOp(None, r, k) if k in (4, 8) else MemOp(r, r, k - 1)
                self.raw("lea", t, mem)
                term = s.MemTerm(reg, scale=rest)
                break
        else:
            self.raw("mov", t, src)
            self.raw("imul", t, ImmOp(scale))
            term = s.MemTerm(reg, scale=1)
        self.scaled[name, scale] = term
        return term

    def summed_index(self, names: dict[str, int], stride: int) -> s.MemTerm:
        """i + j, i - j, i + 2*j as an address term: an x86 address takes one index besides its
        base, so the sum is computed aside (`lea t, [i + j]`, then `[a + t*4]`). The temporary
        lives until the end of the statement: a[i + j] read then written adds once."""
        key = " + ".join(f"{c}*{n}" for n, c in names.items())
        if (key, stride) in self.scaled:
            return self.scaled[key, stride]
        unit = math.gcd(*names.values())
        parts = sorted(((c // unit, n) for n, c in names.items()), key=lambda part: part[0] != 1)  # i before -j, 2*j
        t = RegOp(self.index_temp(key))
        sources = [(c, self.operand(self.fn.unspill(s.Name(n)))) for c, n in parts]
        (c0, first), (c1, second), *rest = sources
        if c0 == 1 and c1 in (1, 2, 4, 8) and isinstance(first, RegOp) and isinstance(second, RegOp):
            self.raw("lea", t, MemOp(first.info.canonical, second.info.canonical, c1))
        else:
            self.raw("mov", t, first)
            if c0 != 1:
                self.raw("imul", t, ImmOp(c0))
            rest = [(c1, second), *rest]
        for c, src in rest:
            if c in (1, -1):
                self.raw("add" if c == 1 else "sub", t, src)
            elif c in (2, 4, 8) and isinstance(src, RegOp):
                self.raw("lea", t, MemOp(t.info.canonical, src.info.canonical, c))
            else:
                u = RegOp(self.index_temp(key))
                self.raw("mov", u, src)
                self.raw("imul", u, ImmOp(c))
                self.raw("add", t, u)
        scale = unit * stride
        if scale not in (1, 2, 4, 8):
            self.raw("imul", t, ImmOp(scale))
            scale = 1
        self.scaled[key, stride] = s.MemTerm(t.name, scale=scale)
        return self.scaled[key, stride]

    def index_temp(self, what: str) -> str:
        reg = self.fn.temp(RegClass.GPR, 64)
        if reg is None:
            raise self.fail(f"'{self.origin}': plus de registre libre pour l'indice {what}")
        self.index_temps.append(reg)
        return reg

    def overwritten(self, canonical: str) -> None:
        """An argument goes into this register: a base or an index held there is loaded again if
        another argument reads it."""
        for reg in [r for r in self.index_temps if reg_info(r).canonical == canonical]:  # type: ignore[union-attr]
            self.index_temps.remove(reg)
            self.fn.release(reg)
            self.scaled = {k: term for k, term in self.scaled.items() if term.name != reg}

    def release_index_temps(self) -> None:
        for reg in self.index_temps:
            self.fn.release(reg)
        self.index_temps.clear()
        self.scaled.clear()

    def indexed(self, e: s.Expr) -> s.Expr:
        """e with every a[i] replaced by its memory operand."""
        match e:
            case s.Index(base, index, field):
                return self.index_mem(base, index, field)
            case s.Masked(s.Index(base, index, field), mask):
                return s.Masked(self.index_mem(base, index, field), mask)
            case s.FloatLit(v):
                return self.constant(v)
            case s.Imm(v) if v != 0 and self.type.cls is RegClass.VEC and self.type.scalar:
                return self.constant(float(v))  # x * 2 on an f32: 2.0, a constant of .rodata
            case s.Imm(v) if v != 0 and self.type.elem in INT_LANES and not self.type.scalar:
                return self.constant(v)  # #381: k + 1000 on an i64x4, the constant in every lane
            case s.BinOp(op, lhs, rhs) if op in s.COMPARISONS and self.type.elem in INT_LANES:
                lanes = self.type  # a mask of integer lanes compares floats: 3.0 is a float constant
                self.type = TYPES["f32x8" if lanes.elem == "i32" else "f64x4"]
                try:
                    return s.BinOp(op, self.indexed(lhs), self.indexed(rhs))
                finally:
                    self.type = lanes
            case s.BinOp("<<" | ">>" as op, lhs, s.Imm() as by) if self.type.elem in INT_LANES:
                return s.BinOp(op, self.indexed(lhs), by)  # a shift's count stays an immediate (#628)
            case s.BinOp(op, lhs, rhs):
                return s.BinOp(op, self.indexed(lhs), self.indexed(rhs))
            case s.Call(name, arg):
                return s.Call(name, self.indexed(arg))
            case s.Convert(kind, arg) if kind.startswith("ptr<"):
                return self.indexed(arg)  # the same value, seen as another pointer: no instruction
            case s.Convert(kind, arg, known):
                t = self.type
                at = known if isinstance(known, Type) else self.source_type(arg)  # known: a second pass (_load)
                if isinstance(arg, s.Name) and at.cls is RegClass.GPR is TYPES[kind].cls and widens(at, TYPES[kind]):
                    return arg  # already a valid value of the wider type: no instruction
                self.type = at
                try:
                    inner = self.fn.unspill(self.indexed(arg))
                    if isinstance(inner, s.Mem):
                        self.mem_types[inner] = at  # a spilled f32: still converted as an f32
                    return s.Convert(kind, inner, at)
                finally:
                    self.type = t
        return e

    def check_mask(self, mask: str) -> None:
        mt = self.fn.var_type(mask, self.line)
        if mt is None:
            raise _LoweringError
        if mt.cls is not RegClass.VEC or mt.scalar or mt.bits != self.type.bits:
            raise self.fail(f"masque '{mask}' : {mt.name}, un vecteur de la largeur de {self.type.name} est attendu")
        lane = MASKED_LANES.get(self.type.elem or "")
        if lane is None or lane != MASKED_LANES.get(mt.elem or ""):
            raise self.fail(f"masque '{mask}' : {mt.name}, des voies de 32 ou 64 bits comme {self.type.name}")

    def check_call(self, name: str, arg: s.Expr) -> None:
        if name not in BUILTINS:
            raise self.fail(f"fonction intégrée inconnue '{name}' (disponible: {', '.join(BUILTINS)})")
        if name == "mask" and isinstance(arg, s.Imm):  # mask(8): every lane on
            t = self.type
            count = t.bits // (64 if t.elem in ("f64", "i64") else 32)
            if t.elem not in MASKED_LANES or t.scalar or arg.value != count:
                raise self.fail(f"mask({arg}) : une constante vaut toutes les voies ; sinon une variable entière")
            return
        if name == "mask":  # mask(n): lanes 0 .. n-1 on (n below the lane count)
            at = self.fn.var_type(arg.ident, self.line) if isinstance(arg, s.Name) else None
            if at is None or at.cls is not RegClass.GPR or self.type.elem not in MASKED_LANES or self.type.scalar:
                raise self.fail(f"mask({arg}) : un entier (variable) vers un vecteur f32x8, f64x4, i32x8 ou i64x4")
            return
        splat = name == "splat"
        if splat and isinstance(arg, s.Index):  # splat(a[k]): broadcast by the load port
            self.check_index(arg.base, arg.index)
            if self.type.scalar or self.type.cls is not RegClass.VEC:
                raise self.fail(f"splat({arg}) est un vecteur, l'expression est {self.type.name}")
            return
        if name == "popcount":
            self.check_popcount(arg)
            return
        if name == "bitcast":
            self.check_bitcast(arg)
            return
        if name in s.FLOAT_UNARY:  # #631: the argument has the expression's type
            if self.type.elem not in ("f32", "f64"):
                raise self.fail(
                    f"{name}(x) : un flottant ou un vecteur de flottants, l'expression est {self.type.name}"
                )
            self.check(arg)
            return
        if not isinstance(arg, s.Name):
            raise self.fail(f"{name}: l'argument doit être une variable {'scalaire' if splat else 'vecteur'}")
        at = self.fn.var_type(arg.ident, self.line)
        if at is None:
            raise _LoweringError
        t = self.type
        if splat and at.cls is RegClass.GPR and at.width == 32 and t.elem == "i32" and t.bits == 256:
            return  # an i32 / u32 into i32x8: vmovd + vpbroadcastd
        if splat and at.cls is RegClass.GPR and at.width == 64 and at.pointee is None and t.elem == "i64":
            return  # a u64 / i64 into i64x4: vmovq + vpbroadcastq
        if splat and at.cls is RegClass.GPR and at.width == 8 and t.elem == "u8":
            return  # a u8 / i8 into u8x32, u8x16: vmovd + vpbroadcastb
        if splat:
            if not at.scalar:
                raise self.fail(
                    f"splat: '{arg.ident}' est {at.name}, un scalaire f32 / f64 (ou i32 vers i32x8) est attendu"
                )
            if t.cls is not RegClass.VEC or t.scalar or t.elem != at.elem:
                raise self.fail(f"splat({arg.ident}) est un vecteur de {at.elem}, l'expression est {t.name}")
            if at.elem == "f64" and t.bits != 256:
                raise self.fail("splat: f64 seulement vers f64x4 (vbroadcastsd n'a pas de forme xmm)")
            return
        if at.cls is not RegClass.VEC or at.scalar or at.elem is None:
            raise self.fail(f"{name}: '{arg.ident}' est {at.name}, un vecteur f32xN / f64xN est attendu")
        if at.elem in INT_LANES:
            if name != "hsum" or t.cls is not RegClass.GPR:
                raise self.fail(f"{name}({arg.ident}): un {at.name} se somme (hsum) vers un entier u64 / i64")
            return
        if not t.scalar or t.elem != at.elem:
            raise self.fail(f"{name}({arg.ident}) est un {at.elem} scalaire, l'expression est {t.name}")

    def check_popcount(self, arg: s.Expr) -> None:
        if not isinstance(arg, s.Name):
            raise self.fail(
                "popcount: l'argument doit être une variable (un entier de 32 ou 64 bits, ou un masque f32x8, f64x4)"
            )
        at = self.fn.var_type(arg.ident, self.line)
        if at is None:
            raise _LoweringError
        if at.cls is RegClass.GPR and at.pointee is None and at.width in (32, 64):  # popcnt: the bits set
            if self.type.cls is not RegClass.GPR:
                raise self.fail(f"popcount({arg.ident}) est un entier, l'expression est {self.type.name}")
            return
        if at.cls is RegClass.GPR:
            raise self.fail(f"popcount: '{arg.ident}' est {at.name} : un entier de 32 ou 64 bits (u32, u64, i32, i64)")
        if at.elem not in ("f32", "f64"):
            raise self.fail(f"popcount: '{arg.ident}' est {at.name}, un masque flottant est attendu")
        if self.type.cls is not RegClass.GPR:
            raise self.fail(f"popcount({arg.ident}) est un entier, l'expression est {self.type.name}")

    def int_hsum(self, e: s.Call, t: RegOp) -> None:
        """Sum of the integer lanes of a vector into a general register.

        i32x8: vextracti128 + vpaddd: 4 lanes; vpshufd (swap halves) + vpaddd: 2; vpshufd + vpaddd: 1;
        vmovd (32 bits, zero-extended). i64x4: vextracti128 + vpaddq; vpshufd + vpaddq; vmovq."""
        assert isinstance(e.arg, s.Name)  # check_call
        acc = self.lanes_of(e.arg)
        at = self.fn.var_type(e.arg.ident, self.line)
        assert at is not None
        q = at.elem == "i64"
        add = "vpaddq" if q else "vpaddd"
        x = RegOp(sized(acc.info.canonical, RegClass.VEC, 128))
        tmp = self.temp_vec()
        self.emit("vextracti128", tmp, acc, ImmOp(1))
        self.emit(add, tmp, tmp, x)
        tmp2 = self.temp_vec()
        steps = (0x4E,) if q else (0x4E, 0xB1)  # swap 64-bit halves, then 32-bit pairs
        for imm in steps:
            self.emit("vpshufd", tmp2, tmp, ImmOp(imm))
            self.emit(add, tmp, tmp, tmp2)
        self.release(tmp2)
        if q:
            self.emit("vmovq", t, tmp)
        else:
            self.emit("vmovd", RegOp(sized(t.info.canonical, RegClass.GPR, 32)), tmp)
        self.release(tmp)
        if e.arg.ident in self.fn.spills:
            self.release(acc)

    def lanes_of(self, v: s.Name) -> RegOp:
        """The register of a vector whose lanes are added: one that lives in memory (live across a
        call, its address taken) is loaded first, to release after."""
        slot = self.fn.spills.get(v.ident)
        at = self.fn.var_type(v.ident, self.line)
        if slot is None or at is None:
            return self.reg(v)
        wide = RegOp(sized(self.temp_vec().info.canonical, RegClass.VEC, at.bits))
        self.emit("vmovups", wide, self.operand(slot))
        return wide

    def popcount(self, e: s.Call, t: RegOp) -> None:
        """Bits set in an integer: popcnt (32 or 64 bits). Lanes set in a mask: vmovmskps (one bit
        per lane) then popcnt; a scalar: the bit of lane 0."""
        if not isinstance(e.arg, s.Name):
            raise self.fail(f"popcount: '{e.arg}' est en mémoire (spill) : popcount lit un registre")
        at = self.fn.var_type(e.arg.ident, self.line)
        assert at is not None
        if at.cls is RegClass.GPR:
            src = self.operand(e.arg)  # a register, or the variable's slot (popcnt reads memory too)
            if isinstance(src, RegOp):
                src = RegOp(sized(src.info.canonical, RegClass.GPR, at.width))
            # popcnt r32 for 32 bits: writing 32 bits clears the upper half
            self.raw("popcnt", RegOp(sized(t.info.canonical, RegClass.GPR, at.width)), src)
            return
        src = self.reg(e.arg)
        low = RegOp(sized(t.info.canonical, RegClass.GPR, 32))  # writing 32 bits clears the upper half
        self.emit("vmovmskpd" if at.elem == "f64" else "vmovmskps", low, src)
        if at.scalar:  # the other lanes are not part of the value
            self.emit("and", low, ImmOp(1))
        else:
            self.emit("popcnt", low, low)

    # --- integers --------------------------------------------------------------------------
    def raw(self, mnemonic: str, *ops: IrOperand) -> None:
        """emit with the registers as given (not their 32-bit views)."""
        w32, self.w32 = self.w32, False
        try:
            self.emit(mnemonic, *ops)
        finally:
            self.w32 = w32

    def gen_typed(self, e: s.Expr, t: RegOp) -> None:
        """e into t, extended to 64 bits as its type requires (movzx / movsx after a narrow
        computation; nothing for u32: a 32-bit write clears the upper half)."""
        ty = self.type
        if ty.cls is not RegClass.GPR:
            self.gen_vec(e, t)
            return
        if ty.width == 64:
            self.gen_int(e, t)
            return
        if isinstance(e, s.Imm) and e.value:
            self.raw("mov", RegOp(sized(t.info.canonical, RegClass.GPR, 32)) if e.value > 0 else t, ImmOp(e.value))
            return
        if self.canonical(e, ty):  # a copy or a load that is already in the 64-bit form
            self.gen_int(e, t)
            return
        self.w32 = True
        try:
            self.gen_int(e, t)
        finally:
            self.w32 = False
        self.normalize(ty, t)

    def canonical(self, e: s.Expr, ty: Type) -> bool:
        match e:
            case s.Name(ident):
                other = self.fn.var_type(ident, self.line)
                return other is not None and widens(other, ty)
            case s.Mem() if e in self.narrow:
                return widens(TYPES[self.narrow[e]], ty)
            case s.Convert(kind, _):
                return kind.startswith("ptr<") or widens(TYPES[kind], ty)
            case s.Imm():
                return True
            case s.BinOp(op) if op in s.COMPARISONS:
                return True  # 0 or 1
            case s.BinOp("select", _, s.BinOp("pick", x, y)):
                return self.canonical(x, ty) and self.canonical(y, ty)  # one of the two, whole
            case s.BinOp("&" | "|" | "^", x, y):  # of two extended values: extended
                return ty.name == "bool" or (
                    (ty.width < 32 or ty.signed) and self.canonical(x, ty) and self.canonical(y, ty)
                )
        return False

    def normalize(self, ty: Type, t: RegOp, *, force: bool = False) -> None:
        """Bring t back to the canonical form of ty (after a narrow computation or a narrowing)."""
        c = t.info.canonical
        if ty.cls is not RegClass.GPR or ty.width == 64 or ty.name == "bool":
            return
        r32 = RegOp(sized(c, RegClass.GPR, 32))
        if ty.width == 32 and not ty.signed:
            trap = self.fn.label("overflow")  # a jump to the trap after the operation: look past it
            last = next((i for i in reversed(self.out) if not (i.operands and i.operands[0] == LabelOp(trap))), None)
            wrote32 = (
                not force
                and last is not None
                and last.operands
                and isinstance(last.operands[0], RegOp)
                and last.operands[0].name == r32.name
                and isa.semantics(last.mnemonic).dest_written
            )
            if not wrote32:
                self.raw("mov", r32, r32)  # clears the upper half
            return
        low = RegOp(sized(c, RegClass.GPR, ty.width))
        if ty.signed:
            self.raw("movsxd" if ty.width == 32 else "movsx", RegOp(sized(c, RegClass.GPR, 64)), low)
        else:
            self.raw("movzx", r32, low)

    def gen_int(self, e: s.Expr, t: RegOp) -> None:
        match e:
            case s.BinOp(op) if op in s.COMPARISONS:
                self.setcc(e, t)
            case s.BinOp("keep"):
                self.int_keep(e, t)
            case s.BinOp("select"):
                self.int_choose(e, t)
            case s.BinOp():
                self.int_binop(e, t)
            case s.Mem() if e in self.narrow:
                mnemonic, bits = ext_load(self.narrow[e])
                self.raw(mnemonic, RegOp(sized(t.info.canonical, RegClass.GPR, bits)), self.operand(e))
            case s.Name(ident) if ident in self.fn.arrays:  # a local array as a value: its address
                self.raw(
                    "lea",
                    RegOp(sized(t.info.canonical, RegClass.GPR, 64)),
                    MemOp("rsp", None, 1, self.fn.arrays[ident]),
                )
            case s.AddrOf(symbol, tls=True):  # this thread's copy: fs:0 holds the block's address (#192)
                r64 = RegOp(sized(t.info.canonical, RegClass.GPR, 64))
                self.raw("mov", r64, MemOp(None, None, 1, 0, "qword", segment="fs"))
                self.raw("lea", r64, MemOp(r64.name, None, 1, 0, None, f"{symbol}@tpoff"))
            case s.AddrOf(symbol):
                self.raw(
                    "lea", RegOp(sized(t.info.canonical, RegClass.GPR, 64)), MemOp("rip", None, 1, 0, None, symbol)
                )
            case s.Ref(target):
                self.gen_ref(target, RegOp(sized(t.info.canonical, RegClass.GPR, 64)))
            case s.Convert(kind, arg, at):
                self.convert_int(TYPES[kind], arg, t, at if isinstance(at, Type) else None)
            case s.Imm(0):
                low = RegOp(sized(t.info.canonical, RegClass.GPR, 32))
                self.emit("xor", low, low)  # zero idiom: no dependency, no execution port
            case s.Name() if self.reg(e).info.canonical == t.info.canonical:
                pass
            case s.Name() | s.Imm() | s.Mem():
                self.emit("mov", t, self.operand(e))
            case s.Call("popcount"):
                self.popcount(e, t)
            case s.Call("bitcast", arg):  # #381
                self.int_bitcast(arg, t)
            case s.Call("hsum"):
                self.int_hsum(e, t)
            case _:
                raise self.fail(f"'{e}': pas d'abaissement pour un entier")

    def ref_elem(self, e: s.Ref) -> str:
        """Type of what &x points to."""
        match e.target:
            case s.Index(base, _, field):
                kind = self.element(base, field, whole=True)[0]
                return kind[1:-1].rpartition("; ")[0] if kind.startswith("[") else kind  # &p[i].data: to its first
            case s.Name(ident) if ident in self.fn.arrays:
                return (self.fn.var_type(ident, self.line) or TYPES["ptr"]).pointee or "u8"
            case s.Name(ident):
                t = self.fn.var_type(ident, self.line)
                return t.name if t is not None else "u64"
        return "u8"

    def check_ref(self, target: s.Expr) -> None:
        t = self.type
        if t.cls is not RegClass.GPR or t.width != 64:
            raise self.fail(f"'&{target}' est une adresse (64 bits), l'expression est {t.name}")
        if not isinstance(target, (s.Name, s.Index)):
            raise self.fail(f"'&{target}' : l'adresse d'une variable, de p[i] ou de p[i].champ")
        if isinstance(target, s.Index):
            self.index_mem(target.base, target.index, target.field, validate=True, whole=True)
        elem = self.ref_elem(s.Ref(target))
        if t.pointee is not None and t.pointee not in (elem, "u8"):
            raise self.fail(f"types incompatibles : '&{target}' pointe sur {elem}, l'expression est {t.name}")

    def gen_ref(self, target: s.Expr, t: RegOp) -> None:
        """&p[i].f: the lea of its memory operand; &x: the lea of x's slot in the frame."""
        match target:
            case s.Index(base, index, field):
                outer = self.type
                self.type = TYPES["u64"]  # a full address: no narrow access size
                try:
                    mem = self.index_mem(base, index, field, whole=True)
                finally:
                    self.type = outer
                self.raw("lea", t, self.operand(s.Mem(mem.terms, None, mem.symbol)))
            case s.Name(ident) if ident in self.fn.arrays:
                self.raw("lea", t, MemOp("rsp", None, 1, self.fn.arrays[ident]))
            case s.Name(ident) if ident in self.fn.spills:
                slot = self.fn.spills[ident]
                assert isinstance(slot, s.Mem)
                note = f"'{ident}' vit en mémoire : son adresse est prise, chaque lecture est un chargement"
                if note not in self.origin:
                    self.origin = f"{self.origin}  [{note}]"
                self.raw("lea", t, self.operand(s.Mem(slot.terms)))
            case _:
                raise self.fail(f"'&{target}' : pas d'adresse (registre nommé ?)")

    def int_simple(self, e: s.Expr) -> bool:
        if isinstance(e, s.Mem):
            return e not in self.narrow
        if isinstance(e, s.Name) and e.ident in self.fn.arrays:
            return False
        if isinstance(e, s.Imm) and self.type.width == 32 and 0 <= e.value < (1 << 32):
            return True  # a 32-bit operation: 0xffffffff is the imm32 -1, nothing to load
        return isinstance(e, s.Name) or (isinstance(e, s.Imm) and fits32(e.value))

    def setcc(self, e: s.BinOp, t: RegOp) -> None:
        """t = (a op b): cmp + setcc into the low byte; t zeroed first when the comparison
        does not read it (no movzx, no dependency on its old value)."""
        lhs, rhs, op = e.lhs, e.rhs, e.op
        held = self.float_held(lhs) or self.float_held(rhs)
        if held is not None and isinstance(lhs, (s.Name, s.Mem)) and isinstance(rhs, (s.Name, s.Mem)):
            self.float_setcc(lhs, op, rhs, held, t)  # two f32 or two f64, maybe one spilled (#823)
            return
        if isinstance(lhs, s.Imm):
            lhs, rhs, op = rhs, lhs, {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op, op)
        c = t.info.canonical
        if isinstance(lhs, s.Mem) and isinstance(rhs, s.Mem):  # two spilled variables: one loaded in t
            if c in self.reads(rhs):
                raise self.fail(f"'{e}': deux opérandes en mémoire, x86 n'en compare qu'un")
            r64 = RegOp(sized(c, RegClass.GPR, 64))
            self.raw("mov", r64, self.operand(lhs))
            self.raw("cmp", r64, self.operand(rhs))
            low = RegOp(sized(c, RegClass.GPR, 8))
            self.raw((SETCC_SIGNED if self.cmp_signed else SETCC)[op], low)
            self.raw("movzx", RegOp(sized(c, RegClass.GPR, 32)), low)
            return
        low, r32 = RegOp(sized(c, RegClass.GPR, 8)), RegOp(sized(c, RegClass.GPR, 32))
        a = self.operand(lhs)  # type: ignore[arg-type]
        b = self.operand(rhs)  # type: ignore[arg-type]
        if isinstance(a, MemOp) and isinstance(b, ImmOp):  # cmp qword ptr [...], 0: the size is not implied
            a = dataclasses.replace(a, size="qword")
        zero_first = c not in self.reads(e)
        if zero_first:
            self.raw("xor", r32, r32)
        self.raw("cmp", a, b)
        self.raw((SETCC_SIGNED if self.cmp_signed else SETCC)[op], low)
        if not zero_first:
            self.raw("movzx", r32, low)

    def float_held(self, e: s.Expr) -> Type | None:
        """The type of a scalar float variable, in its register or spilled (its slot), else None."""
        if isinstance(e, s.Name):
            held = self.fn.var_type(e.ident, self.line)
            return held if held is not None and held.scalar else None
        if isinstance(e, s.Mem):
            for name, slot in self.fn.spills.items():
                if slot == e:
                    return self.float_held(s.Name(name))
        return None

    def float_setcc(self, lhs: s.Name | s.Mem, op: str, rhs: s.Name | s.Mem, held: Type, t: RegOp) -> None:
        """t = (x op y), false with a NaN but for != (as in C). An order: vucomis then seta / setae,
        whose flags say false when unordered (x < y: y > x). ==, !=: the mask of vcmp, its low bit.
        A spilled side is read from its slot as the second operand; first, it is loaded (#823)."""
        suffix = "sd" if held.elem == "f64" else "ss"
        c = t.info.canonical
        r32 = RegOp(sized(c, RegClass.GPR, 32))
        a_e, b_e = (lhs, rhs) if op in (">", ">=", "==", "!=") else (rhs, lhs)
        if op in ("==", "!=") and isinstance(a_e, s.Mem) and isinstance(b_e, s.Name):
            a_e, b_e = b_e, a_e
        loaded: RegOp | None = None
        if isinstance(a_e, s.Mem):
            loaded = a = self.temp_vec()
            self.raw(f"vmov{suffix}", loaded, self.operand(a_e))
        else:
            a = RegOp(sized(self.reg(a_e).info.canonical, RegClass.VEC, 128))
        b: IrOperand = (
            self.operand(b_e)
            if isinstance(b_e, s.Mem)
            else RegOp(sized(self.reg(b_e).info.canonical, RegClass.VEC, 128))
        )
        if op in ("==", "!="):
            mask = self.temp_vec()
            self.raw(f"vcmp{suffix}", mask, a, b, ImmOp(0 if op == "==" else 4))
            self.raw("vmovd", r32, mask)
            self.raw("and", r32, ImmOp(1))
            self.release(mask)
        else:
            self.raw("xor", r32, r32)
            self.raw(f"vucomi{suffix}", a, b)
            self.raw("seta" if op in (">", "<") else "setae", RegOp(sized(c, RegClass.GPR, 8)))
        if loaded is not None:
            self.release(loaded)

    def convert_int(self, kt: Type, arg: s.Expr, t: RegOp, at: Type | None = None) -> None:
        """t = kt(arg): an integer narrowed or widened (movzx / movsx / mov r32, r32), or a
        float truncated toward zero (vcvttss2si, like C). `at`: the type of arg as written;
        arg itself may have lost it (i16(x) of an i8 is x, a variable in memory its slot)."""
        outer, w32 = self.type, self.w32
        at = at or self.source_type(arg)
        self.type, self.w32 = at, False
        try:
            if at.cls is RegClass.VEC:
                v = self.reg(arg) if isinstance(arg, s.Name) else self.temp()
                if not isinstance(arg, s.Name):
                    self.gen_vec(arg, v)
                cvt = "vcvttsd2si" if at.elem == "f64" else "vcvttss2si"
                self.raw(
                    cvt,
                    RegOp(sized(t.info.canonical, RegClass.GPR, 64)),
                    RegOp(sized(v.info.canonical, RegClass.VEC, 128)),
                )
                if not isinstance(arg, s.Name):
                    self.release(v)
                if kt.width < 64:
                    self.normalize(kt, t, force=True)
                return
            self.gen_typed(arg, t)
            if not widens(at, kt):
                self.normalize(kt, t, force=True)
        finally:
            self.type, self.w32 = outer, w32

    def convert_float(self, kt: Type, arg: s.Expr, t: RegOp, at: Type | None = None) -> None:
        """t = f32(arg): from an integer, vxorps (breaks the dependency on t's old value) then
        vcvtsi2ss; from the other float precision, vcvtsd2ss / vcvtss2sd."""
        outer = self.type
        at = at or self.source_type(arg)
        x = RegOp(sized(t.info.canonical, RegClass.VEC, 128))
        try:
            if at.cls is RegClass.GPR and isinstance(arg, s.Name):  # already 64-bit: converted in place
                self.emit("vxorps", x, x, x)
                g64 = RegOp(sized(self.reg(arg).info.canonical, RegClass.GPR, 64))
                self.emit("vcvtsi2sd" if kt.elem == "f64" else "vcvtsi2ss", x, x, g64)
                return
            if at.cls is RegClass.GPR:
                self.type = at
                g = self.fn.temp(RegClass.GPR, 64)
                if g is None:
                    raise self.fail(f"'{self.origin}': plus de registre libre pour un résultat intermédiaire")
                try:
                    self.gen_typed(arg, RegOp(g))
                    self.type = outer
                    self.emit("vxorps", x, x, x)
                    self.emit("vcvtsi2sd" if kt.elem == "f64" else "vcvtsi2ss", x, x, RegOp(g))
                finally:
                    self.fn.release(g)
                return
            self.type = at
            self.gen_vec(arg, t)
            if at.elem != kt.elem:
                self.emit("vcvtss2sd" if kt.elem == "f64" else "vcvtsd2ss", x, x, x)
        finally:
            self.type = outer

    def turn(self, e: s.BinOp, t: RegOp) -> bool:
        """A rotation by a variable: rol t, cl. Two micro-operations on the P-core, one on the E-core,
        one rotation per cycle on both (measured), against nine instructions and 3.5 cycles for the
        two shifts. Not when rcx holds something else (False: the two shifts)."""
        ty = self.type
        if ty.signed or ty.cls is not RegClass.GPR or ty.pointee is not None or self.checks("-"):
            return False
        if ty.width not in (32, 64) or (found := turning(e, ty.width)) is None:
            return False
        x, k, way = found
        kt = self.fn.var_type(k.ident, self.line)
        if self.fn.var_type(x.ident, self.line) != ty or kt is None or kt.cls is not RegClass.GPR:
            return False
        src, by = self.operand(x), self.operand(k)
        if not (isinstance(src, RegOp) and isinstance(by, RegOp)):
            return False

        def view(r: str, bits: int = ty.width) -> RegOp:
            return RegOp(sized(r, RegClass.GPR, bits))

        tc, kc = t.info.canonical, by.info.canonical
        taken = False
        if COUNT_REG not in (tc, kc):
            if not self.fn.take(COUNT_REG):
                return False
            taken = True
        out = self.temp() if tc == COUNT_REG else t  # the count is there: rotated elsewhere
        to = out.info.canonical
        if to == kc:  # k = rotl(x, k): the count read first
            self.raw("mov", view(COUNT_REG, 32), view(kc, 32))
        if to != src.info.canonical:
            self.raw("mov", view(to), view(src.info.canonical))
        if COUNT_REG != kc != to:
            self.raw("mov", view(COUNT_REG, 32), view(kc, 32))
        self.raw(way, view(to), view(COUNT_REG, 8))
        if taken:
            self.fn.release(COUNT_REG)
        if to != tc:
            self.raw("mov", view(tc), view(to))
            self.release(out)
        return True

    def int_binop(self, e: s.BinOp, t: RegOp) -> None:
        if self.turn(e, t):
            return
        lhs, rhs = e.lhs, e.rhs
        tc = t.info.canonical
        if tc in self.reads(rhs):
            if (e.op in s.COMMUTATIVE or e.op in SELECT) and tc not in self.reads(lhs):
                lhs, rhs = rhs, lhs
            elif (
                isinstance(lhs, s.Name)
                and self.int_simple(lhs)
                and self.reg(lhs).info.canonical == tc
                and e.op in ("+", "-", "&", "|", "^")
            ):  # x = x op (... x ...): the right side aside (or read in place), then op on x itself
                self.int_apply(e.op, t, rhs)
                self.trap_on_overflow(e.op)
                return
            else:  # the destination is read on the right: compute aside, then copy
                tmp = self.temp()
                self.int_binop(e, tmp)
                self.emit("mov", t, tmp)
                self.release(tmp)
                return
        if e.op == "*" and self.checks(e.op) and not self.type.signed:
            self.checked_unsigned_mul(lhs, rhs, t)
            return
        k = _log2(lhs if isinstance(lhs, s.Imm) else rhs) if e.op == "*" else 0
        if k and k < self.type.width and not self.checks(e.op):
            # x * 2^k: shl (1 cycle) rather than imul (3); the same bits, wrapping included
            self.int_binop(s.BinOp("<<", rhs if isinstance(lhs, s.Imm) else lhs, s.Imm(k)), t)
            return
        if self.bitfield(e, t):
            return
        if (turned := rotation(e, self.type)) is not None and self.fn.var_type(turned[0].ident, self.line) == self.type:
            src, bits = self.operand(turned[0]), self.type.width
            if isinstance(src, RegOp):
                to, of = (RegOp(sized(r.info.canonical, RegClass.GPR, bits)) for r in (t, src))
                self.emit("rorx", to, of, ImmOp(turned[1]))  # 32 bits: the upper half cleared
                return
        if e.op in SELECT:
            self.int_select(e.op, lhs, rhs, t)
            return
        self.gen_int(lhs, t)
        if e.op in ("<<", ">>") and isinstance(rhs, s.Imm):
            mnemonic = "shl" if e.op == "<<" else ("sar" if self.type.signed else "shr")
            self.emit(mnemonic, t, ImmOp(rhs.value & 63))
            return
        if e.op in ("<<", ">>"):  # by a variable: shlx (BMI2), any register for the count, no flags
            mnemonic = "shlx" if e.op == "<<" else ("sarx" if self.type.signed else "shrx")
            count = self.operand(rhs) if isinstance(rhs, s.Name) and self.int_simple(rhs) else None
            if isinstance(count, RegOp):
                self.emit(mnemonic, t, t, count)
                return
            tmp = self.temp()
            self.gen_int(rhs, tmp)
            self.emit(mnemonic, t, t, tmp)
            self.release(tmp)
            return
        self.int_apply(e.op, t, rhs)
        self.trap_on_overflow(e.op)

    def bitfield(self, e: s.BinOp, t: RegOp) -> bool:
        """`x & m` and `(x >> k) & m`, m = 2^n - 1, x in a register: the field without copying x.
        A byte, a word, a dword: movzx / mov r32 (one instruction instead of mov + and). Shifted:
        bits 8 to 15 of rax..rdx into eax..edi, `movzx ecx, ah` (LuaJIT's decoding); otherwise
        rorx (BMI2: rotates into another register, no flags) then movzx / and: two instead of
        mov, shr, and."""
        rhs = e.rhs
        if e.op != "&" or not isinstance(rhs, s.Imm) or self.type.signed or self.type.cls is not RegClass.GPR:
            return False
        m = rhs.value
        n = m.bit_length()
        if m <= 0 or m != (1 << n) - 1 or n > 32:
            return False
        src, k = e.lhs, 0
        shift = src
        if isinstance(shift, s.BinOp) and shift.op == ">>" and isinstance(shift.rhs, s.Imm):
            src, k = shift.lhs, shift.rhs.value
            if not 0 < k < 64 or k + n > 64:
                return False
        if not isinstance(src, s.Name) or src.ident in self.fn.arrays:
            return False
        kind = self.fn.var_type(src.ident, self.line)
        reg = self.operand(src)
        if kind is None or kind.signed or kind.cls is not RegClass.GPR or not isinstance(reg, RegOp):
            return False
        width = {8: 8, 16: 16, 32: 32}.get(n)
        if k == 0 and width is None:
            return False  # mov + and: the general form
        sc, tc = reg.info.canonical, t.info.canonical
        t32 = RegOp(sized(tc, RegClass.GPR, 32))
        if k == 0:
            assert width is not None
            self.emit("mov" if width == 32 else "movzx", t32, RegOp(sized(sc, RegClass.GPR, width)))
            return True
        high = {"rax": "ah", "rbx": "bh", "rcx": "ch", "rdx": "dh"}
        if k == 8 and n == 8 and sc in high and tc in _NO_REX:  # ah cannot be encoded with a REX prefix
            self.emit("movzx", t32, RegOp(high[sc]))
            return True
        t64 = RegOp(sized(tc, RegClass.GPR, 64))
        self.emit("rorx", t64, RegOp(sized(sc, RegClass.GPR, 64)), ImmOp(k))
        if width == 32:
            self.emit("mov", t32, t32)
        elif width is not None:
            self.emit("movzx", t32, RegOp(sized(tc, RegClass.GPR, width)))
        else:
            self.emit("and", t64, ImmOp(m))
        return True

    def int_select(self, op: str, lhs: s.Expr, rhs: s.Expr, t: RegOp) -> None:
        """t = min(a, b) / max(a, b) on integers, without a branch: mov, cmp, cmov (3 instructions,
        no misprediction; the cmov is on the dependency chain). Narrow values are kept in their
        canonical 64-bit form (zero- or sign-extended): the full compare orders them, and the
        result, one of the two, needs no normalization. cmov takes no immediate: a constant is
        loaded aside first."""
        if isinstance(lhs, s.Imm) and not isinstance(rhs, s.Imm):
            lhs, rhs = rhs, lhs
        self.gen_int(lhs, t)
        cc = SELECT[op][self.type.signed]
        if isinstance(rhs, s.Name) and self.int_simple(rhs) and isinstance(self.operand(rhs), RegOp):
            src = self.operand(rhs)
            self.emit("cmp", t, src)
            self.emit(f"cmov{cc}", t, src)
            return
        tmp = self.temp()
        self.gen_int(rhs, tmp)
        self.emit("cmp", t, tmp)
        self.emit(f"cmov{cc}", t, tmp)
        self.release(tmp)

    def int_choose(self, e: s.BinOp, t: RegOp) -> None:
        """t = select(a op b, x, y): cmp a, b; mov t, y; cmov<cc> t, x. The cmp first: t may hold a
        or b, and mov leaves the flags alone. t already x, or x a constant: the opposite condition
        and the other value (cmov takes no immediate)."""
        cond, pick = e.lhs, e.rhs
        assert isinstance(cond, s.BinOp) and isinstance(pick, s.BinOp)
        holds, fails = (SETCC_SIGNED, KEEP_SIGNED) if self.cmp_signed else (SETCC, KEEP)
        lhs, op, rhs = cond.lhs, cond.op, cond.rhs
        if isinstance(lhs, s.Imm):
            lhs, rhs, op = rhs, lhs, {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op, op)
        a, b = self.operand(lhs), self.operand(rhs)  # type: ignore[arg-type]
        x, y = self.operand(pick.lhs), self.operand(pick.rhs)  # type: ignore[arg-type]
        t64 = RegOp(sized(t.info.canonical, RegClass.GPR, 64))

        def in_t(o: IrOperand) -> bool:
            return isinstance(o, RegOp) and o.info.canonical == t.info.canonical

        base, src, cc = y, x, holds[op].removeprefix("set")
        if in_t(x) or (isinstance(x, ImmOp) and not in_t(y)):
            base, src, cc = x, y, fails[op]
        temps: list[RegOp] = []
        if isinstance(a, MemOp) and isinstance(b, MemOp):  # two spilled variables: cmp takes one
            temps.append(self.temp())
            a64 = RegOp(sized(temps[-1].info.canonical, RegClass.GPR, 64))
            self.raw("mov", a64, a)
            a = a64
        if isinstance(src, ImmOp):
            temps.append(self.temp())
            src64 = RegOp(sized(temps[-1].info.canonical, RegClass.GPR, 64))
            self.raw("mov", src64, src)
            src = src64
        if isinstance(a, MemOp) and isinstance(b, ImmOp):
            a = dataclasses.replace(a, size="qword")
        self.raw("cmp", a, b)
        if not in_t(base):
            self.raw("mov", t64, base)
        self.raw(f"cmov{cc}", t64, src)
        for tmp in temps:
            self.release(tmp)

    def int_keep(self, e: s.BinOp, t: RegOp) -> None:
        """t = keep(x > lim, x): x where the comparison holds, else 0. x is loaded once into t,
        the comparison reads t in its place (the same element), and the cmov of the opposite
        condition puts a zeroed register: mov, xor (no uop past rename), cmp, cmov."""
        cond, x = e.lhs, e.rhs
        assert isinstance(cond, s.BinOp)
        if t.info.canonical in self.reads(cond):  # the destination is compared: compute aside
            tmp = self.temp()
            self.int_keep(e, tmp)
            self.emit("mov", t, tmp)
            self.release(tmp)
            return
        signed = self.type.signed or any(  # checked before (check): signed if one side is
            (isinstance(o, s.Name) and (ot := self.fn.var_type(o.ident, self.line)) is not None and ot.signed)
            or (isinstance(o, s.Mem) and o in self.narrow and TYPES[self.narrow[o]].signed)
            for o in (cond.lhs, cond.rhs)
        )
        lhs, op, rhs = cond.lhs, cond.op, cond.rhs
        loaded: list[RegOp] = []

        def side(o: s.Expr) -> IrOperand:
            if o == x:
                return t
            if not isinstance(o, s.Mem) or o not in self.narrow:
                return self.operand(o)  # type: ignore[arg-type]
            loaded.append(self.temp())  # a narrow element: extended to 64 bits, as the variables are
            mnemonic, bits = ext_load(self.narrow[o])
            self.raw(mnemonic, RegOp(sized(loaded[-1].info.canonical, RegClass.GPR, bits)), self.operand(o))
            return loaded[-1]

        self.gen_int(x, t)
        if isinstance(lhs, s.Imm):
            lhs, rhs, op = rhs, lhs, {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op, op)
        a, b = side(lhs), side(rhs)
        if isinstance(a, MemOp) and isinstance(b, ImmOp):
            a = dataclasses.replace(a, size="qword")
        zero = self.temp()
        low = RegOp(sized(zero.info.canonical, RegClass.GPR, 32))
        self.raw("xor", low, low)
        self.raw("cmp", a, b)  # whole: every value is held extended
        self.raw(f"cmov{(KEEP_SIGNED if signed else KEEP)[op]}", t, zero)
        self.release(zero)
        for tmp in loaded:
            self.release(tmp)

    def int_apply(self, op: str, t: RegOp, rhs: s.Expr) -> None:
        """t = t op rhs (rhs as an operand, or computed aside)."""
        if self.int_simple(rhs):
            self.emit(INT_OPS[op], t, self.operand(rhs))  # type: ignore[arg-type]
            return
        tmp = self.temp()
        self.gen_int(rhs, tmp)
        self.emit(INT_OPS[op], t, tmp)
        self.release(tmp)

    def checked_unsigned_mul(self, lhs: s.Expr, rhs: s.Expr, t: RegOp) -> None:
        """An unsigned product in a checked region: imul leaves no flag for it. By a constant c,
        a bound tested before (cmp t, max // c + ja: one fused uop); u32 by u32, the exact
        64-bit product, whose upper half must be zero. u64 by u64 takes mul (assign())."""
        if isinstance(lhs, s.Imm):
            lhs, rhs = rhs, lhs
        bits = self.type.width
        if bits < 32:
            self.trap_on_overflow("*")  # refused there: no flag at that width
        mask = (1 << bits) - 1
        self.gen_int(lhs, t)
        if isinstance(rhs, s.Imm):
            c = rhs.value & mask
            if c > 1:
                bound = mask // c
                if bound < 1 << 31 or (bits == 32 and bound < 1 << 32):
                    self.emit("cmp", t, ImmOp(bound))
                else:
                    tmp = self.temp()
                    self.emit("mov", tmp, ImmOp(bound))
                    self.emit("cmp", t, tmp)
                    self.release(tmp)
                self.jump_to_trap("ja")
            self.int_apply("*", t, rhs)
            return
        if bits == 64:
            raise self.fail(
                f"'{self.origin}': overflow(check) : un produit u64 de deux variables s'écrit seul, "
                "`x = a * b` (mul : rdx:rax, comme une division), ou dans overflow(wrap) { }"
            )
        w32, self.w32 = self.w32, False  # u32: kept zero-extended, the 64-bit product is exact
        try:
            self.int_apply("*", t, rhs)
            tmp = self.temp()
            self.emit("mov", tmp, t)
            self.emit("shr", tmp, ImmOp(32))  # ZF: the upper half is zero
            self.release(tmp)
        finally:
            self.w32 = w32
        self.jump_to_trap("jne")  # past it, the upper half is zero: nothing to clear

    def u64_product(self, stmt: s.Assign, t: Type) -> tuple[s.Expr, s.Expr] | None:
        """`x = a * b`, `x *= b` on u64 variables in a checked region: the operands (else None)."""
        self.type = t
        if t.name != "u64" or not self.checks("*"):
            return None
        pair: tuple[s.Expr, s.Expr]
        if stmt.op == "*":
            pair = (stmt.target, stmt.value)
        elif not stmt.op and isinstance(stmt.value, s.BinOp) and stmt.value.op == "*":
            pair = (stmt.value.lhs, stmt.value.rhs)
        else:
            return None
        if any(isinstance(x, s.Imm) for x in pair):
            return None  # by a constant: a bound, checked_unsigned_mul
        for x in pair:
            if not isinstance(x, (s.Name, s.Index)):
                raise self.fail(f"'{stmt}': un produit u64 vérifié porte sur des variables (calcule '{x}' avant)")
            self.check(x)
        return pair

    def checks(self, op: str) -> bool:
        """An integer + - * that overflow(check) applies to here (not an address)."""
        t = self.type
        if not self.fn.checked or op not in ("+", "-", "*"):
            return False
        return t.cls is RegClass.GPR and t.pointee is None and t.name not in ("ptr", "bool")

    def jump_to_trap(self, jcc: str) -> None:
        ir = IrInstr(jcc, (LabelOp(self.fn.label("overflow")),), self.line, f"{jcc} <débordement>", origin=self.origin)
        self.fn.track(ir)
        self.out.append(ir)
        self.fn.trap_used = True

    def trap_on_overflow(self, op: str) -> None:
        """In a checked region (@overflow(check), overflow(check) { }): right after an integer
        + - *, a jump on the flag it wrote to the trap at the end of the function (jo: signed;
        jc: unsigned, the carry or the borrow). Never taken while nothing overflows: predicted,
        but one more uop when it does not fuse with the operation."""
        if not self.checks(op):
            return  # not checked here, or an address: not an integer that can overflow
        t = self.type
        if t.width < 32:
            raise self.fail(
                f"'{self.origin}': overflow(check) sur {t.name} : calculé en 32 bits, le débordement à "
                f"{t.width} bits ne laisse pas de flag (entiers de 32 ou 64 bits seulement)"
            )
        self.jump_to_trap("jo" if t.signed else "jc")  # an unsigned *: checked_unsigned_mul

    # --- vectors ---------------------------------------------------------------------------
    @property
    def suffix(self) -> str:
        wide = self.type.elem in ("f64", "i64")  # integer lanes: their loads and compares use the float forms
        if self.type.scalar:
            return "sd" if wide else "ss"
        return "pd" if wide else "ps"

    @property
    def mov_reg(self) -> str:
        """Register copy (a scalar is copied with its whole xmm register: no merge dependency)."""
        return "vmovapd" if self.type.elem in ("f64", "i64") else "vmovaps"

    @property
    def mov_mem(self) -> str:
        """Load / store: vmovss / vmovsd for a scalar (only the element is read or written)."""
        return f"vmov{self.suffix}" if self.type.scalar else f"vmovu{self.suffix}"

    def mov_mem_at(self, mem: s.Expr | s.Operand) -> str:
        """vmovaps / vmovapd where the address is proven aligned on the vector (alignment.py):
        a misaligned pointer then faults instead of silently splitting cache lines."""
        from cpu_lang import alignment  # noqa: PLC0415

        mov = self.mov_mem
        if self.type.scalar or not isinstance(mem, s.Mem) or mov not in alignment.ALIGNED:
            return mov
        width = self.type.bits // 8
        if (why := self.fn.aligned.why(mem, width)) is None:
            return mov
        note = f"aligné sur {width} o prouvé ({why})"
        if note not in self.origin:
            self.origin = f"{self.origin}  [{note} : {alignment.ALIGNED[mov]}]"
        return alignment.ALIGNED[mov]

    def horizontal(self, e: s.Call, t: RegOp) -> None:
        """Sum (max, min) of the lanes of a vector into lane 0 of t; the vector is not modified.

        f32x8: vextractf128 (high half) + vaddps: 4 lanes; vmovhlps + vaddps: 2; vmovshdup + vaddss: 1.
        f64x4: vextractf128 + vaddpd: 2; vunpckhpd + vaddsd: 1.  (vmaxps ... for hmax.)"""
        assert isinstance(e.arg, s.Name)  # check_call
        op = HORIZONTAL[e.fn]
        acc = self.lanes_of(e.arg)
        x = RegOp(sized(acc.info.canonical, RegClass.VEC, 128))
        f64 = self.type.elem == "f64"
        packed, single = (f"v{op}pd", f"v{op}sd") if f64 else (f"v{op}ps", f"v{op}ss")
        src = x
        if acc.info.bits == 256:
            self.emit("vextractf128", t, acc, ImmOp(1))
            self.emit(packed, t, t, x)
            src = t
        tmp = self.temp()
        if f64:
            self.emit("vunpckhpd", tmp, src, src)
            self.emit(single, t, src, tmp)
        else:
            self.emit("vmovhlps", tmp, src, src)
            self.emit(packed, t, src, tmp)
            self.emit("vmovshdup", tmp, t)
            self.emit(single, t, t, tmp)
        self.release(tmp)
        if e.arg.ident in self.fn.spills:
            self.release(acc)

    def splat(self, e: s.Call, t: RegOp) -> None:
        """A scalar copied into every lane: vbroadcastss / vbroadcastsd (from a register or memory)."""
        mnemonic = "vbroadcastsd" if self.type.elem == "f64" else "vbroadcastss"
        if self.type.elem in ("i32", "u8", "i64"):  # an integer: into the vector unit first (vmovd), then every lane
            low = RegOp(sized(t.info.canonical, RegClass.VEC, 128))
            broadcast, size = {"i32": ("vpbroadcastd", "dword"), "u8": ("vpbroadcastb", "byte"),
                               "i64": ("vpbroadcastq", "qword")}[self.type.elem]  # fmt: skip
            if isinstance(e.arg, s.Name):
                wide = self.type.elem == "i64"
                src = RegOp(sized(self.reg(e.arg).info.canonical, RegClass.GPR, 64 if wide else 32))
                self.raw("vmovq" if wide else "vmovd", low, src)
                self.emit(broadcast, t, low)
            else:
                assert isinstance(e.arg, s.Mem)
                self.emit(broadcast, t, self.operand(dataclasses.replace(e.arg, size=size)))
            return
        if isinstance(e.arg, s.Name):
            src = self.reg(e.arg)
            self.emit(mnemonic, t, RegOp(sized(src.info.canonical, RegClass.VEC, 128)))
        else:  # spilled scalar: the load port broadcasts
            assert isinstance(e.arg, s.Mem)
            self.emit(mnemonic, t, self.operand(e.arg))

    def gen_vec(self, e: s.Expr, t: RegOp) -> None:
        match e:
            case s.BinOp("select", s.BinOp() as cond, s.BinOp("pick", x, y)):  # #381
                self.vec_select(cond, x, y, t)
            case s.BinOp():
                self.vec_binop(e, t)
            case s.Imm():
                self.emit("vxorps", t, t, t)  # zero idiom
            case s.Name() if self.reg(e).info.canonical == t.info.canonical:
                pass
            case s.Name():
                self.emit(self.mov_reg, t, self.reg(e))
            case s.Mem():
                self.emit(self.mov_mem_at(e), t, self.operand(e))
            case s.Call("splat"):
                self.splat(e, t)
            case s.Call("mask", s.Imm()):
                self.emit("vpcmpeqd", t, t, t)  # equal to itself: every bit set, whatever it held
            case s.Call("mask", s.Name() as n):
                self.lane_mask(n, t)
            case s.Call(fn, arg) if fn in s.FLOAT_UNARY:  # #631
                self.float_unary(fn, arg, t)
            case s.Call("bitcast", arg):  # #381
                self.vec_bitcast(arg, t)
            case s.Masked(s.Mem() as mem, mask):  # a[i] already replaced by its address (indexed)
                self.emit(f"vmaskmov{self.suffix}", t, self.reg(s.Name(mask)), self.operand(mem))
            case s.Call():
                self.horizontal(e, t)
            case s.Convert(kind, arg, at):
                self.convert_float(TYPES[kind], arg, t, at if isinstance(at, Type) else None)
            case _:
                raise self.fail(f"'{e}' : pas de forme vecteur")  # never a register left as it was

    def vec_select(self, cond: s.BinOp, x: s.Expr, y: s.Expr, t: RegOp) -> None:
        """select(a < b, x, y): the mask of vcmp, then vblendv (x where the mask has its sign bit)."""
        outer = self.type
        mask = self.temp()
        temps = [mask]
        self.type = TYPES[float_lanes(outer.name)]
        try:
            self.gen_vec(cond, mask)
        finally:
            self.type = outer
        b = self.vec_source(y, memory=False, temps=temps)
        a = self.vec_source(x, memory=True, temps=temps)
        self.emit("vblendvpd" if outer.elem in ("f64", "i64") else "vblendvps", t, b, a, mask)
        for tmp in temps:
            self.release(tmp)

    def vec_bitcast(self, arg: s.Expr, t: RegOp) -> None:
        """A float (or vector) from the bits of arg: vmovq / vmovd from a general register, nothing
        between vectors (the same register, read with other lanes)."""
        outer, at = self.type, self.source_type(arg)
        self.type = at
        try:
            if at.cls is RegClass.VEC:
                self.gen_vec(arg, t)
                return
            g = self.fn.temp(RegClass.GPR, 64)
            if g is None:
                raise self.fail(f"'{self.origin}': plus de registre libre pour un résultat intermédiaire")
            try:
                self.gen_typed(arg, RegOp(g))
                x = RegOp(sized(t.info.canonical, RegClass.VEC, 128))
                if at.width == 64:
                    self.emit("vmovq", x, RegOp(g))
                else:
                    self.emit("vmovd", x, RegOp(sized(g, RegClass.GPR, 32)))
            finally:
                self.fn.release(g)
        finally:
            self.type = outer

    def int_bitcast(self, arg: s.Expr, t: RegOp) -> None:
        """An integer from the bits of a float: vmovq / vmovd (i32: then sign-extended)."""
        outer, at = self.type, self.source_type(arg)
        self.type = at
        temps: list[RegOp] = []
        try:
            x = self.vec_source(arg, memory=False, temps=temps)
            assert isinstance(x, RegOp)
            low = RegOp(sized(x.info.canonical, RegClass.VEC, 128))
            if outer.width == 64:
                self.emit("vmovq", RegOp(sized(t.info.canonical, RegClass.GPR, 64)), low)
            else:
                self.emit("vmovd", RegOp(sized(t.info.canonical, RegClass.GPR, 32)), low)
        finally:
            self.type = outer
            for tmp in temps:
                self.release(tmp)
        if outer.signed and outer.width == 32:
            self.normalize(outer, t, force=True)

    def float_unary(self, fn: str, arg: s.Expr, t: RegOp) -> None:
        """sqrt(x): vsqrtps / vsqrtsd ; floor, ceil, round, trunc: vroundps / vroundsd and the mode as
        immediate. The scalar forms take their upper lanes from a second source: the argument itself."""
        temps: list[RegOp] = []
        src = self.vec_source(arg, memory=not self.type.scalar, temps=temps)
        mode = () if fn == "sqrt" else (ImmOp(s.ROUNDINGS[fn]),)
        name = "vsqrt" if fn == "sqrt" else "vround"
        if self.type.scalar:
            self.emit(name + self.suffix, t, src, src, *mode)
        else:
            self.emit(name + self.suffix, t, src, *mode)
        for tmp in temps:
            self.release(tmp)

    def struct_of(self, e: s.Expr) -> str | None:
        """p[i] of a ptr<Struct> or an array of structs, or p[i].pos, a struct held inside
        one: the struct's name."""
        if not isinstance(e, s.Index):
            return None
        bt = self.fn.types.get(e.base)
        if bt is None or bt.pointee not in STRUCTS:
            return None
        if e.field is None:
            return bt.pointee
        inner = field_at(bt.pointee, e.field)
        return inner[0] if inner is not None and inner[0] in STRUCTS else None

    def struct_copy(self, stmt: s.Assign) -> list[IrInstr]:
        """`@copy p[i] = q[j]`: the struct copied by pieces, the widest first (ymm 32 bytes,
        xmm 16, then 8 / 4 / 2 / 1 through a general register). Without @copy, an error that
        says what the copy costs: a struct is never copied silently."""
        try:
            name = self.struct_of(stmt.target)
            src = self.struct_of(stmt.value)
            if name is None or src != name:
                what = f"struct {name}" if name else "un élément de struct"
                raise self.fail(
                    f"'{stmt}' : copie d'une struct vers {what} du même type (p[i] = q[j], p[i].pos = v[0])"
                )
            assert isinstance(stmt.target, s.Index) and isinstance(stmt.value, s.Index)
            size = ELEM_SIZE[name]
            plan = copy_plan(size)
            pieces = " + ".join(f"{n} o" for _, n in plan)
            if stmt.op != "copy":
                raise self.fail(
                    f"'{stmt}' copie une struct {name} entière : {size} octets, {len(plan)} load(s) et "
                    f"{len(plan)} store(s) ({pieces}). Écris @copy sur la ligne d'avant pour l'accepter"
                )
            self.origin = f"{stmt}  [struct {name} : {size} o en {len(plan)} morceau(x), {pieces}]"
            self.type = TYPES["f32x8"]  # element addresses without a size (no narrow read)
            dst = self.index_mem(stmt.target.base, stmt.target.index, stmt.target.field, whole=True)
            srcm = self.index_mem(stmt.value.base, stmt.value.index, stmt.value.field, whole=True)
            vec = gpr = None
            first = len(self.out)
            for offset, n in plan:
                size_name = {32: "ymmword", 16: "xmmword"}.get(n) or SIZE_NAME[n]
                if n >= 16:
                    vec = vec or self.fn.temp(RegClass.VEC, 256)
                    if vec is None:
                        raise self.fail(f"'{stmt}': plus de registre libre pour un résultat intermédiaire")
                    reg = RegOp(sized(reg_info(vec).canonical, RegClass.VEC, n * 8))  # type: ignore[union-attr]
                    mov = "vmovups"
                    self.fn.uses_ymm |= n == 32  # vzeroupper before ret
                else:
                    gpr = gpr or self.fn.temp(RegClass.GPR, 64)
                    if gpr is None:
                        raise self.fail(f"'{stmt}': plus de registre libre pour un résultat intermédiaire")
                    reg = RegOp(sized(reg_info(gpr).canonical, RegClass.GPR, n * 8))  # type: ignore[union-attr]
                    mov = "mov"
                self.emit(mov, reg, self.operand(_shifted(srcm, offset, size_name)))
                self.emit(mov, self.operand(_shifted(dst, offset, size_name)), reg)
            for r in (vec, gpr):
                if r is not None:
                    self.fn.release(r)
            self.out[first] = dataclasses.replace(self.out[first], copy=size)  # one copy (copies_per_iter)
        except _LoweringError:
            pass
        finally:
            self.release_index_temps()
        return self.out

    def masked_store(self, target: s.Masked, value: s.Expr) -> list[IrInstr]:
        """`c[i] = v` on the lanes of the mask only: vmaskmovps [c + i*4], mask, v."""
        try:
            if not isinstance(value, s.Name) or not isinstance(target.value, s.Index):
                raise self.fail(f"'{target} = {value}' : une variable vecteur vers un élément")
            t = self.fn.var_type(value.ident, self.line)
            if t is None:
                raise _LoweringError
            self.type = t
            idx = target.value
            self.check_index(idx.base, idx.index, idx.field)
            self.check_mask(target.mask)
            mem = self.operand(self.index_mem(idx.base, idx.index, idx.field))
            self.emit(f"vmaskmov{self.suffix}", mem, self.reg(s.Name(target.mask)), self.reg(value))
        except _LoweringError:
            pass
        finally:
            self.release_index_temps()
        return self.out

    def lane_mask(self, n: s.Name, t: RegOp) -> None:
        """mask(n): lane k all ones when k < n. n is broadcast, then compared to the constant
        0, 1, 2... (.rodata): vmovd + vpbroadcastd + vpcmpgtd (q for f64x4). n < 2^31."""
        wide = self.type.elem in ("f64", "i64")
        lanes = self.type.bits // (64 if wide else 32)
        src = self.reg(n)
        low = RegOp(sized(t.info.canonical, RegClass.VEC, 128))
        if wide:
            self.emit("vmovq", low, RegOp(sized(src.info.canonical, RegClass.GPR, 64)))
            self.emit("vpbroadcastq", t, low)
        else:
            self.emit("vmovd", low, RegOp(sized(src.info.canonical, RegClass.GPR, 32)))
            self.emit("vpbroadcastd", t, low)
        elem = "i64" if wide else "i32"
        key = (f"iota.{elem}", lanes, 0.0, "")
        if key not in self.fn.pool:
            name = f".LC{len(self.fn.pool)}"
            self.fn.pool[key] = s.Global(name, "u64" if wide else "u32", lanes, tuple(range(lanes)), True, self.line)
        iota = self.operand(s.Mem((), None, self.fn.pool[key].name))
        self.emit("vpcmpgtq" if wide else "vpcmpgtd", t, t, iota)

    def vec_source(self, e: s.Expr, *, memory: bool, temps: list[RegOp]) -> IrOperand:
        """A register (or, as the last operand, a memory location) holding e."""
        if isinstance(e, s.Name):
            return self.reg(e)
        if memory and isinstance(e, s.Mem):
            return self.operand(e)
        tmp = self.temp()
        temps.append(tmp)
        self.gen_vec(e, tmp)
        return tmp

    def vec_binop(self, e: s.BinOp, t: RegOp) -> None:
        if e.op in s.COMPARISONS and self.type.elem in INT_LANES:  # the operands are floats
            mask = self.type
            self.type = TYPES["f32x8" if mask.elem == "i32" else "f64x4"]
            try:
                self.vec_binop(e, t)
            finally:
                self.type = mask
            return
        tc = t.info.canonical
        if e.op == "fma":  # #631: what a * b + c already is on x86 (vfmadd231)
            assert isinstance(e.lhs, s.BinOp)
            self.fma(e.lhs, e.rhs, t)
            return
        for prod, add in ((e.rhs, e.lhs), (e.lhs, e.rhs)):
            if e.op == "+" and isinstance(prod, s.BinOp) and prod.op == "*" and self.type.elem not in INT_LANES:
                self.fma(prod, add, t)
                return
        if e.op in ("<<", ">>") and self.type.elem in INT_LANES and isinstance(e.rhs, s.Imm):  # #628
            shift_temps: list[RegOp] = []
            src = (
                self.reg(e.lhs)
                if isinstance(e.lhs, s.Name)
                else self.vec_source(e.lhs, memory=False, temps=shift_temps)
            )
            kind = "vpsll" if e.op == "<<" else "vpsrl"  # >>: zeros in (no vpsraq before AVX-512)
            self.emit(kind + ("q" if self.type.elem == "i64" else "d"), t, src, ImmOp(e.rhs.value))
            for tmp in shift_temps:
                self.release(tmp)
            return
        lhs, rhs = e.lhs, e.rhs
        if e.op in s.COMMUTATIVE and not isinstance(lhs, s.Name) and isinstance(rhs, s.Name):
            lhs, rhs = rhs, lhs  # keep the memory operand last: it folds into the instruction
        temps: list[RegOp] = []
        if isinstance(lhs, s.Name):
            a: IrOperand = self.reg(lhs)
        elif tc not in self.reads(rhs):
            self.gen_vec(lhs, t)
            a = t
        else:
            a = self.vec_source(lhs, memory=False, temps=temps)
        b = self.vec_source(rhs, memory=True, temps=temps)
        if e.op in s.COMPARISONS:
            self.emit(f"vcmp{self.suffix}", t, a, b, ImmOp(s.COMPARISONS[e.op]))
        elif self.type.elem == "u8":  # bytes: integer forms (vsubps would subtract floats)
            self.emit(INT_BITWISE.get(e.op) or ("vpaddb" if e.op == "+" else "vpsubb"), t, a, b)
        elif self.type.elem in INT_LANES and e.op in VEC_BITWISE:  # masks combined: count(x in a if ...)
            self.emit(INT_BITWISE[e.op], t, a, b)
        elif self.type.elem == "i32" and e.op == "*":
            self.emit("vpmulld", t, a, b)
        elif self.type.elem in INT_LANES:
            self.emit(("vpadd" if e.op == "+" else "vpsub") + ("q" if self.type.elem == "i64" else "d"), t, a, b)
        else:
            self.emit(VEC_BITWISE.get(e.op) or VEC_OPS[e.op] + self.suffix, t, a, b)
        for tmp in temps:
            self.release(tmp)

    def fma(self, prod: s.BinOp, add: s.Expr, t: RegOp) -> None:
        tc = t.info.canonical
        a_e, b_e = prod.lhs, prod.rhs
        if isinstance(a_e, s.Mem) and not isinstance(b_e, s.Mem):
            a_e, b_e = b_e, a_e
        add_is_dest = isinstance(add, s.Name) and self.reg(add).info.canonical == tc
        if not add_is_dest and tc in self.reads(a_e) | self.reads(b_e):
            tmp = self.temp()  # the destination is a factor: compute aside, then copy
            self.fma(prod, add, tmp)
            self.emit(self.mov_reg, t, tmp)
            self.release(tmp)
            return
        temps: list[RegOp] = []
        a = self.vec_source(a_e, memory=False, temps=temps)
        b = self.vec_source(b_e, memory=True, temps=temps)
        if not add_is_dest:
            self.gen_vec(add, t)
        self.emit(f"vfmadd231{self.suffix}", t, a, b)
        for tmp in temps:
            self.release(tmp)

    # --- statements ------------------------------------------------------------------------
    def assign(self, stmt: s.Assign) -> list[IrInstr]:
        """Types are checked on the statement as written; then variables kept in memory
        (spilled) become memory operands, and an assignment to one of them a store."""
        if isinstance(stmt.target, s.Masked):
            return self.masked_store(stmt.target, stmt.value)
        if stmt.op == "copy" or (not stmt.op and self.struct_of(stmt.target) is not None):
            return self.struct_copy(stmt)
        try:
            if isinstance(stmt.target, s.Name):
                t = self.fn.var_type(stmt.target.ident, self.line)
                if t is None:
                    raise _LoweringError
            elif (
                isinstance(stmt.target, s.Index)
                and (whole := self.vector_field(stmt.target.base, stmt.target.field)) is not None
            ):
                t = whole  # p[i].v = ...: every lane
            elif isinstance(stmt.target, s.Index) and (et := self.elem_type(stmt.target)).cls is RegClass.GPR:
                t = et  # a[i] = ... on a ptr<u8>: the value is a u8 (stored with mov byte)
                held = self._known_type(stmt.value.ident) if isinstance(stmt.value, s.Name) and not stmt.op else None
                if held is not None and held.cls is RegClass.VEC and et.name in INT_LANE_ELEMS.get(held.elem or "", ()):
                    t = held  # a[i] = v (i64x4) on a ptr<u64>: 4 elements at once (vmovdqu)
            else:
                typed = [t for n in _leaves(stmt.value) if (t := self._known_type(n)) is not None]
                t = typed[0] if typed else TYPES["u64"]
                vector = next((x for x in typed if x.cls is RegClass.VEC and not x.scalar), None)
                if isinstance(stmt.target, s.Index) and vector is None:
                    elem, _, _ = self.element(stmt.target.base, stmt.target.field)
                    t = TYPES.get(elem, t)  # a[i] = f32(i), a[i] = 2.0: one element, of its type
                elif vector is not None:
                    t = vector  # a[i] = v (f32x8): 8 elements at once
            self.type = t
            element = isinstance(stmt.target, s.Index)
            written = (
                stmt.target.base.removeprefix("&") if isinstance(stmt.target, s.Index) else str(stmt.target)
            )  # &G: G in place
            entry = stmt.value == s.AddrOf(written)  # its address, set at the entry (in a register or in memory)
            if written in self.fn.readonly and not entry and (element or written in self.fn.spills):
                raise self.fail(f"'{written}' est une constante (.rodata) : on ne l'écrit pas")
            if (pair := self.u64_product(stmt, t)) is not None:  # checked: mul, rdx:rax, then jc
                a, b = (self.fn.unspill(self.indexed(x)) for x in pair)
                self.unsigned_mul_overflow(stmt.target, a, b)
                self.jump_to_trap("jc")
                return self.out
            div = stmt.op if stmt.op in ("/", "%") else None
            if not stmt.op and isinstance(stmt.value, s.BinOp) and stmt.value.op in s.DIVLIKE:
                div = stmt.value.op
            if div is not None and t.cls is RegClass.GPR:
                a, b = (stmt.target, stmt.value) if stmt.op else (stmt.value.lhs, stmt.value.rhs)  # type: ignore[union-attr]
                self.divide(stmt, div, a, b)
                return self.out
            if isinstance(stmt.target, s.Name) and t.pointee is not None and stmt.op in ("+", "-"):
                if isinstance(stmt.value, s.Name) and stmt.op == "+":
                    self.advance_by(stmt.target, stmt.value, t.pointee)
                    return self.out
                stmt = self.advance(stmt, t.pointee)
            self.check(
                s.BinOp(stmt.op, stmt.target, stmt.value) if stmt.op or isinstance(stmt.target, s.Index) else stmt.value
            )
            target = self.fn.unspill(self.indexed(stmt.target))
            assert isinstance(target, (s.Name, s.Mem))
            stmt = s.Assign(target, stmt.op, self.fn.unspill(self.indexed(stmt.value)), stmt.line)
            value: s.Expr = s.BinOp(stmt.op, stmt.target, stmt.value) if stmt.op else stmt.value
            if isinstance(stmt.target, s.Name):
                self.gen_typed(value, self.reg(stmt.target))
            else:
                self.store(stmt, value)
        except _LoweringError:
            return []
        finally:
            self.release_index_temps()
        return self.out

    def elem_type(self, e: s.Index) -> Type:
        """Type of a[i] / p[i].x (a struct field or an element); vectors: their own type."""
        bt = self.fn.var_type(e.base, self.line)
        if bt is None or bt.pointee is None:
            return TYPES["f32x8"]  # not a typed pointer: reported by check_index
        kind = (field_at(bt.pointee, e.field or "") or ("u64", 0))[0] if bt.pointee in STRUCTS else bt.pointee
        t = type_of(view_elem(e.field) or kind)
        return t if t is not None and t.cls is RegClass.GPR else TYPES["f32x8"]

    def divide(self, stmt: s.Assign, op: str, a: s.Expr, b: s.Expr) -> None:
        """q = a / b, r = a % b on integers. By a power of two (unsigned): shr / and, like a
        compiler. Otherwise div / idiv: the dividend in rdx:rax (xor edx, edx or cqo), the
        quotient comes back in rax, the remainder in rdx (the allocator keeps them free here).
        32 bits or less: the 32-bit forms (div ecx: shorter latency than div rcx)."""
        t = self.type
        for x in (a, b):
            if not isinstance(x, (s.Name, s.Imm, s.Index)):
                raise self.fail(
                    f"'{stmt}': une division porte sur des variables ou des constantes (calcule '{x}' avant)"
                )
            self.check(x)
        if op == "mulhi" and (t.signed or t.width != 64):
            raise self.fail(f"'{stmt}': mulhi prend deux u64 (les 64 bits hauts du produit), ici {t.name}")
        if isinstance(b, s.Imm) and op != "mulhi":
            if b.value == 0:
                raise self.fail(f"'{stmt}': division par zéro")
            if b.value > 0 and b.value & (b.value - 1) == 0 and not t.signed:
                k = b.value.bit_length() - 1
                value: s.Expr = s.BinOp(">>", a, s.Imm(k)) if op == "/" else s.BinOp("&", a, s.Imm(b.value - 1))
                self.finish(stmt.target, value)
                return
        live = self.fn.live_temps
        busy = [r for r in DIV_REGS if r not in live]
        live.update(busy)  # before the addresses: an index temporary in rax would be lost to the dividend (#755)
        temps: list[RegOp] = []
        try:
            a = self.fn.unspill(self.indexed(a))
            b = self.fn.unspill(self.indexed(b))
            if isinstance(b, s.Name) and self.reg(b).info.canonical in DIV_REGS:
                raise self.fail(f"'{stmt}': le diviseur est dans {self.reg(b).info.canonical}, que div écrit")
            if isinstance(b, s.Imm) and op != "mulhi" and not t.signed and 0 < b.value < 1 << 64:
                self.divide_by_constant(stmt, op, a, b.value, temps)
                return
            if isinstance(b, s.Imm) and t.signed and -(1 << 63) <= b.value < 1 << 63:
                self.divide_signed_by_constant(stmt, op, a, b.value, temps)
                return
            self.w32 = t.width <= 32
            rax, rdx = RegOp("rax"), RegOp("rdx")
            self.gen_int(a, rax)
            if isinstance(b, s.Name):
                d: IrOperand = self.reg(b)
            elif isinstance(b, s.Mem) and b not in self.narrow:
                d = dataclasses.replace(self.operand(b), size="dword" if self.w32 else "qword")  # type: ignore[arg-type]
            else:
                tmp = self.temp()
                temps.append(tmp)
                self.gen_int(b, tmp)
                d = tmp
            if op == "mulhi":  # rdx:rax = rax * d, unsigned: the high half
                self.emit("mul", d)
                self.w32 = False
                self.finish_reg(stmt.target, rdx, normalize=False)
                return
            if t.signed:
                self.emit("cdq" if self.w32 else "cqo")
            else:
                self.raw("xor", RegOp("edx"), RegOp("edx"))
            self.emit("idiv" if t.signed else "div", d)
            self.w32 = False
            result = rax if op == "/" else rdx
            self.finish_reg(stmt.target, result, normalize=t.signed and t.width < 64)
        finally:
            self.w32 = False
            for tmp in temps:
                self.release(tmp)
            for r in busy:
                live.discard(r)

    def divide_by_constant(self, stmt: s.Assign, op: str, a: s.Expr, d: int, temps: list[RegOp]) -> None:
        """Unsigned a / d, a % d by a constant, as compilers do: a multiplication by a magic
        number (mul: 3-4 cycles; div: 14-18). q = high(a * m) >> p, or, when m needs 65 bits,
        t = high(a * m), q = (((a - t) >> 1) + t) >> (p - 1); a % d = a - q * d."""
        m, p, fixup = magic_divisor(d)
        if op == "/" and isinstance(a, s.Name) and self.type.width == 64 and self.reg(a).info.canonical not in DIV_REGS:
            n = self.reg(a)  # mul reads it, nothing writes it
        else:
            n = self.temp()
            temps.append(n)
            self.gen_int(a, n)  # zero-extended to 64 bits: the 64-bit magic number serves every width
        rax, rdx = RegOp("rax"), RegOp("rdx")
        self.raw("mov", rax, ImmOp(m))
        self.raw("mul", n)  # rdx:rax = m * a
        if fixup:
            self.raw("mov", rax, n)
            self.raw("sub", rax, rdx)
            self.raw("shr", rax, ImmOp(1))
            self.raw("add", rax, rdx)
            q, shift = rax, p - 1
        else:
            q, shift = rdx, p
        if shift:
            self.raw("shr", q, ImmOp(shift))
        if op == "/":
            self.finish_reg(stmt.target, q, normalize=False)
            return
        if d < 1 << 31:
            self.raw("imul", q, q, ImmOp(d))
        else:
            other = rax if q is rdx else rdx
            self.raw("mov", other, ImmOp(d))
            self.raw("imul", q, other)
        self.raw("sub", n, q)  # the remainder: a - q * d
        self.finish_reg(stmt.target, n, normalize=False)

    def divide_signed_by_constant(self, stmt: s.Assign, op: str, a: s.Expr, d: int, temps: list[RegOp]) -> None:
        """Signed a / d, a % d by a constant, truncated like idiv. By a power of two: sar, after
        adding d - 1 to a negative a (its sign, shifted). Otherwise floor(a * m / 2^k), plus one
        when a < 0: imul on 32 bits or less; on 64 bits the signed high half is the unsigned one
        (mul) less m when a < 0. Never a trap: the least i64 / -1 wraps (idiv: SIGFPE)."""
        n, size = self.temp(), abs(d)
        temps.append(n)
        self.gen_int(a, n)  # sign-extended to 64 bits
        rax, rdx = RegOp("rax"), RegOp("rdx")
        if size & (size - 1) == 0:
            k = size.bit_length() - 1
            if op == "%" and k == 0:
                self.raw("xor", RegOp("eax"), RegOp("eax"))
                self.finish_reg(stmt.target, rax, normalize=False)
                return
            if k:
                self.raw("mov", rax, n)
                if k > 1:
                    self.raw("sar", rax, ImmOp(63))
                self.raw("shr", rax, ImmOp(64 - k))
                self.raw("add", rax, n)
            if op == "%":  # a - (a rounded towards 0 to a multiple of d)
                if k < 32:
                    self.raw("and", rax, ImmOp(-size))
                else:
                    self.raw("shr", rax, ImmOp(k))
                    self.raw("shl", rax, ImmOp(k))
                self.raw("sub", n, rax)
                self.finish_reg(stmt.target, n, normalize=False)
                return
            q = rax if k else n
            if k:
                self.raw("sar", q, ImmOp(k))
            if d < 0:
                self.raw("neg", q)
            self.finish_reg(stmt.target, q, normalize=d == -1 and self.type.width < 64)
            return
        if self.type.width <= 32 and size < 1 << 31:
            m, p = magic_divisor_signed(size, 32)
            if m < 1 << 31:
                self.raw("imul", rax, n, ImmOp(m))
            else:
                self.raw("mov", rax, ImmOp(m))
                self.raw("imul", rax, n)
            self.raw("sar", rax, ImmOp(32 + p))
            q, sign = rax, rdx
        else:
            m, p = magic_divisor_signed(size, 64)
            less = self.temp()
            temps.append(less)
            self.raw("mov", rax, ImmOp(m))
            self.raw("mov", less, n)
            self.raw("sar", less, ImmOp(63))
            self.raw("and", less, rax)
            self.raw("mul", n)  # rdx:rax = m * a, a read as unsigned
            self.raw("sub", rdx, less)
            if p:
                self.raw("sar", rdx, ImmOp(p))
            q, sign = rdx, rax
        self.raw("mov", sign, n)
        self.raw("sar", sign, ImmOp(63))
        if op == "/" and d < 0:  # -(q - sign)
            self.raw("sub", sign, q)
            self.finish_reg(stmt.target, sign, normalize=False)
            return
        self.raw("sub", q, sign)
        if op == "/":
            self.finish_reg(stmt.target, q, normalize=False)
            return
        if size < 1 << 31:
            self.raw("imul", q, q, ImmOp(size))
        else:
            self.raw("mov", sign, ImmOp(size))
            self.raw("imul", q, sign)
        self.raw("sub", n, q)
        self.finish_reg(stmt.target, n, normalize=False)

    def finish(self, target: s.Expr, value: s.Expr) -> None:
        """target = value (already checked)."""
        home = self.fn.unspill(self.indexed(target))
        value = self.fn.unspill(self.indexed(value))
        if isinstance(home, s.Name):
            self.gen_typed(value, self.reg(home))
        else:
            assert isinstance(home, s.Mem)
            self.store(s.Assign(home, "", value, self.line), value)

    def finish_reg(self, target: s.Expr, src: RegOp, *, normalize: bool) -> None:
        """target = src (a register holding the result)."""
        home = self.fn.unspill(self.indexed(target))
        if isinstance(home, s.Name):
            dest = self.reg(home)
            if dest.info.canonical != src.info.canonical:
                self.raw("mov", dest, src)
            if normalize:
                self.normalize(self.type, dest, force=True)
            return
        if normalize:
            self.normalize(self.type, src, force=True)
        assert isinstance(home, s.Mem)
        mem = self.operand(home)
        assert isinstance(mem, MemOp)
        if home in self.narrow:
            size = ELEM_SIZE[self.narrow[home]]
            self.raw("mov", mem, RegOp(sized(src.info.canonical, RegClass.GPR, size * 8)))
        else:
            self.raw("mov", dataclasses.replace(mem, size="qword"), src)

    def advance_by(self, target: s.Name, count: s.Name, elem: str) -> None:
        """`a += n` on a ptr<f32>, n a variable: `lea a, [a + n*4]` (one instruction, flags untouched)."""
        ct = self.fn.var_type(count.ident, self.line)
        if ct is None:
            raise _LoweringError
        if ct.cls is not RegClass.GPR or ct.pointee is not None or ct.name == "ptr":
            raise self.fail(f"'{target} += {count}': '{count}' doit être un entier (nombre d'éléments)")
        size = ELEM_SIZE[elem]
        a_mem, n_mem = target.ident in self.fn.spills, count.ident in self.fn.spills
        if size not in (1, 2, 4, 8) and not a_mem:  # a struct of 16 bytes: n*16 aside (lea / imul)
            a = self.reg(target)
            term = self.scaled_index(count.ident, size)
            self.emit("lea", a, MemOp(a.info.canonical, term.name, term.scale))
            self.release_index_temps()
            return
        if not a_mem and not n_mem:
            a, n = self.reg(target), self.reg(count)
            self.emit("lea", a, MemOp(a.info.canonical, n.info.canonical, size))
            return
        # a variable in memory (spill): lea reads registers, so through a temporary
        tmp = self.fn.temp(RegClass.GPR, 64)
        if tmp is None:
            raise self.fail(f"'{target} += {count}': plus de registre libre pour un résultat intermédiaire")
        t = RegOp(tmp)
        try:
            if not a_mem:  # mov t, n ; lea a, [a + t*4]
                a = self.reg(target)
                self.emit("mov", t, self.operand(self.fn.unspill(count)))
                self.emit("lea", a, MemOp(a.info.canonical, tmp, size))
            else:  # t = n*4 ; add a, t (in memory)
                if n_mem:
                    self.emit("mov", t, self.operand(self.fn.unspill(count)))
                    self.emit("shl", t, ImmOp(size.bit_length() - 1))
                else:
                    self.emit("lea", t, MemOp(None, self.reg(count).info.canonical, size))
                self.emit("add", self.operand(self.fn.unspill(target)), t)
        finally:
            self.fn.release(tmp)

    def advance(self, stmt: s.Assign, elem: str) -> s.Assign:
        """`a += 6` on a ptr<f32> moves by 6 elements: `add a, 24` (like C)."""
        if not isinstance(stmt.value, s.Imm):
            raise self.fail(f"'{stmt}': un pointeur typé avance d'une constante ou d'une variable (+= n)")
        return s.Assign(stmt.target, stmt.op, s.Imm(stmt.value.value * ELEM_SIZE[elem]), stmt.line)

    def held_low(self, value: s.Expr) -> RegOp | None:
        """The register whose low bits are the narrow value to store: an integer variable, or its
        conversion to a type at least as wide as the element, u32(x): the store cuts it by itself."""
        if isinstance(value, s.Convert) and TYPES[value.kind].cls is RegClass.GPR:
            if TYPES[value.kind].width < self.type.width:
                return None
            value = value.arg
        if not isinstance(value, s.Name) or value.ident in self.fn.arrays or value.ident in self.fn.spills:
            return None
        t = self.fn.types.get(value.ident)
        return self.reg(value) if t is not None and t.cls is RegClass.GPR else None

    def store(self, stmt: s.Assign, value: s.Expr) -> None:
        # Index, Masked: replaced in assign(); Values: sema; Chained: conditions.py
        assert not isinstance(stmt.target, (s.Index, s.Masked, s.Values, s.Chained))
        mem = self.operand(stmt.target)
        assert isinstance(mem, MemOp)
        if self.type.cls is RegClass.VEC:
            if isinstance(value, s.Name):
                self.emit(self.mov_mem_at(stmt.target), mem, self.reg(value))
                return
            tmp = self.temp()
            self.gen_vec(value, tmp)
            self.emit(self.mov_mem_at(stmt.target), mem, tmp)
            self.release(tmp)
            return
        rhs = stmt.value
        if self.type.width < 64:  # narrow: computed in a register, extended, then stored
            assert isinstance(stmt.target, s.Mem)
            element = stmt.target in self.narrow
            if element and isinstance(rhs, s.Imm) and not stmt.op:
                self.raw("mov", mem, ImmOp(rhs.value & ((1 << self.type.width) - 1)))
                return
            if element and (held := self.held_low(value)) is not None:
                self.raw("mov", mem, RegOp(sized(held.info.canonical, RegClass.GPR, self.type.width)))
                return
            tmp = self.temp()
            self.gen_typed(value, tmp)
            if element:
                self.raw("mov", mem, RegOp(sized(tmp.info.canonical, RegClass.GPR, self.type.width)))
            else:  # a spilled variable: its slot holds the 64-bit form
                self.raw("mov", dataclasses.replace(mem, size="qword"), tmp)
            self.release(tmp)
            return
        qword = dataclasses.replace(mem, size=mem.size or "qword")
        named = isinstance(rhs, s.Name) and rhs.ident not in self.fn.arrays  # a local array: its address, by lea
        direct = named or (isinstance(rhs, s.Imm) and fits32(rhs.value))
        if direct and stmt.op in ("", "+", "-", "&", "|", "^"):
            target = qword if isinstance(rhs, s.Imm) else mem
            self.emit(INT_OPS[stmt.op] if stmt.op else "mov", target, self.operand(rhs))  # type: ignore[arg-type]
            self.trap_on_overflow(stmt.op)
            return
        tmp = self.temp()
        self.gen_int(value, tmp)
        self.emit("mov", mem, tmp)
        self.release(tmp)

    def overflow(self, stmt: s.Assign) -> list[IrInstr]:
        """r, o = add_overflow(a, b): the operation as `r = a + b` would do it (add, sub, imul;
        unsigned *: mul, rdx:rax), then the flag it leaves: seto (signed), setc (unsigned:
        the carry, the borrow, a high half that is not zero). The check is one instruction
        after the operation, nothing more: the language only names the flag. 8 and 16 bits have
        no flag here (computed wider): the result extended from its width, compared."""
        assert isinstance(stmt.target, s.Values) and isinstance(stmt.value, s.BinOp)
        e = stmt.value
        try:
            items = stmt.target.items
            if len(items) != 2 or not all(isinstance(x, s.Name) for x in items):
                raise self.fail(f"'{stmt}': deux variables reçoivent le résultat et le débordement, `r, o = {e}`")
            r, o = items
            assert isinstance(r, s.Name) and isinstance(o, s.Name)
            t, ot = self.fn.var_type(r.ident, self.line), self.fn.var_type(o.ident, self.line)
            if t is None or ot is None:
                raise _LoweringError
            if t.cls is not RegClass.GPR or t.pointee is not None or t.name in ("bool", "ptr"):
                raise self.fail(f"'{stmt}': {e.op} porte sur des entiers, '{r}' est {t.name}")
            if ot.name != "bool":
                raise self.fail(f"'{stmt}': '{o}' reçoit le débordement, un bool ; il est {ot.name}")
            for x in (e.lhs, e.rhs):
                if not isinstance(x, (s.Name, s.Imm)):
                    raise self.fail(f"'{stmt}': porte sur des variables ou des constantes (calcule '{x}' avant)")
            self.type = t
            self.check(e.lhs)
            self.check(e.rhs)
            op = s.OVERFLOW[e.op]
            a, b = self.fn.unspill(e.lhs), self.fn.unspill(e.rhs)
            unsigned_mul = op == "*" and not t.signed
            home, o_home = self.fn.unspill(r), self.fn.unspill(o)
            # o zeroed before (xor: no dependency on its old value, which setcc would merge),
            # when nothing the operation reads or writes is in its register
            zeroed = None
            if isinstance(o_home, s.Name):
                c = self.reg(o_home).info.canonical
                taken = self.reads(e) | (self.reads(home) if isinstance(home, s.Name) else set())
                if c not in taken and not (unsigned_mul and c in DIV_REGS):
                    zeroed = c
                    self.raw("xor", RegOp(sized(c, RegClass.GPR, 32)), RegOp(sized(c, RegClass.GPR, 32)))
                    self.fn.live_temps.add(c)  # no temporary of the operation in it
            try:
                if t.width < 32:  # exact on 64 bits: overflowed when it is not its own low bits, extended
                    exact = self.temp()
                    self.int_binop(s.BinOp(op, a, b), exact)
                    dest = self.reg(home) if isinstance(home, s.Name) else self.temp()
                    low = RegOp(sized(exact.info.canonical, RegClass.GPR, t.width))
                    if t.signed:
                        self.raw("movsx", dest, low)
                    else:
                        self.raw("movzx", RegOp(sized(dest.info.canonical, RegClass.GPR, 32)), low)
                    self.raw("cmp", dest, exact)
                    self.release(exact)
                    self.overflow_flag("setne", o, zeroed is not None)
                    if not isinstance(home, s.Name):
                        self.finish_reg(r, dest, normalize=False)
                        self.release(dest)
                    return self.out
                if unsigned_mul:
                    self.unsigned_mul_overflow(r, a, b)
                    self.overflow_flag("setc", o, zeroed is not None)
                    return self.out
                dest = self.reg(home) if isinstance(home, s.Name) else self.temp()
                self.w32 = t.width == 32
                try:
                    self.int_binop(s.BinOp(op, a, b), dest)
                finally:
                    self.w32 = False
            finally:
                if zeroed is not None:
                    self.fn.live_temps.discard(zeroed)
            self.overflow_flag("seto" if t.signed else "setc", o, zeroed is not None)
            if t.signed and t.width == 32:
                self.normalize(t, dest, force=True)
            if not isinstance(home, s.Name):
                self.finish_reg(r, dest, normalize=False)
                self.release(dest)
        except _LoweringError:
            return []
        return self.out

    def atomic(self, stmt: s.Assign) -> list[IrInstr]:
        """atomic_add(c[i], v): lock add ; old = atomic_add(c[i], v): lock xadd (the old value
        comes back in the register) ; ok = cas(c[i], e, n): lock cmpxchg (e in rax) + sete ;
        fence(): mfence. A lock instruction is a full barrier: the store buffer drained first."""
        e = stmt.value
        assert isinstance(e, s.Atomic)
        try:
            result = None if isinstance(stmt.target, s.Values) and not stmt.target.items else stmt.target
            if stmt.op or (result is not None and not isinstance(result, s.Name)):
                raise self.fail(f"'{stmt}': le résultat de {e.fn} va dans une variable, `x = {e}`")
            if e.fn == "fence":
                if result is not None:
                    raise self.fail(f"'{stmt}': fence() ne rend rien")
                if e.order == "seq_cst":  # fence(acquire / release): x86 keeps that order, nothing to emit
                    self.raw("mfence")
                return self.out
            if e.fn == "pause":  # a spin-wait loop: lets the other hyperthread run, saves power
                if result is not None:
                    raise self.fail(f"'{stmt}': pause() ne rend rien")
                self.raw("pause")
                return self.out
            if e.fn == "stack_alloc":
                assert isinstance(result, s.Name)
                self.stack_alloc(result, e.args[0], e.args[1])
                return self.out
            if e.fn == "stack_probe":  # #375: one page under the stack touched, in order (probes.py)
                self.type = TYPES["u64"]
                at = self.fn.unspill(e.args[0])
                base = self.reg(at) if isinstance(at, s.Name) else None
                if base is None:
                    raise self.fail(f"'{e}' : l'adresse dans une variable")
                self.raw("mov", MemOp(base.name, None, size="qword"), ImmOp(0))
                return self.out
            if e.fn in ("stack_save", "stack_restore"):  # stack { } (#374): one mov each
                self.type = TYPES["u64"]
                name = result if e.fn == "stack_save" else e.args[0]
                assert isinstance(name, s.Name)
                mark = self.fn.unspill(name)
                op = self.reg(mark) if isinstance(mark, s.Name) else self.operand(mark)
                if e.fn == "stack_save":
                    self.raw("mov", op, RegOp("rsp"))
                else:
                    self.raw("mov", RegOp("rsp"), op)
                return self.out
            if e.fn == "atomic_store" and result is not None:
                raise self.fail(f"'{stmt}': atomic_store ne rend rien")
            if e.fn == "atomic_load" and result is None:
                raise self.fail(f"'{stmt}': le résultat de atomic_load va dans une variable")
            cell, *args = e.args
            if not isinstance(cell, s.Index):
                raise self.fail(f"'{e}': porte sur un élément en mémoire, `{e.fn}(c[i], ...)` (c: ptr<u64>)")
            elem, _, _ = self.element(cell.base, cell.field)
            if elem not in ("u64", "i64"):
                raise self.fail(f"'{e}': '{cell}' est {elem} ; les opérations atomiques portent sur des u64 / i64")
            self.type = TYPES[elem]
            for x in args:
                if not isinstance(x, (s.Name, s.Imm)):
                    raise self.fail(f"'{e}': porte sur des variables ou des constantes (calcule '{x}' avant)")
                self.check(x)
            if result is not None:
                rt = self.fn.var_type(result.ident, self.line)
                if rt is None:
                    raise _LoweringError
                want = "bool" if e.fn == "cas" else elem
                if rt.name != want and not (want != "bool" and rt.name in ("u64", "i64")):
                    what = "la réussite, un bool" if want == "bool" else f"l'ancienne valeur, un {want}"
                    raise self.fail(f"'{stmt}': '{result}' reçoit {what} ; il est {rt.name}")
            if e.fn in s.RC_OPS:
                self.rc_op(e, cell, result)
            elif e.fn == "atomic_add":
                self.atomic_add(cell, args[0], result)
            elif e.fn == "atomic_swap":
                self.atomic_swap(cell, args[0], result)
            elif e.fn == "atomic_load":
                assert result is not None
                self.atomic_load(cell, result, e.order)
            elif e.fn == "atomic_store":
                self.atomic_store(cell, args[0], e.order)
            else:
                self.cas(cell, args[0], args[1], result)
            if e.role:  # lock(m[i]) { }: the instruction that takes or gives back the lock
                k = max(k for k, i in enumerate(self.out) if i.atomic or i.mnemonic.startswith("lock "))
                self.out[k] = dataclasses.replace(self.out[k], section=e.role)
        except _LoweringError:
            return []
        return self.out

    def stack_alloc(self, result: s.Name, count: s.Expr, most: s.Expr) -> None:
        """`var buf: [T; n] on stack @max(N)` (#373): n > N goes to the trap; then sub rsp, n *
        size_of(T), and rsp, -64 (the start aligned on 64 bytes, rsp still on 16 at the calls),
        buf = rsp. The function addresses its frame from rbp from its prologue on (sema._with_frame):
        rsp moves under it; mov rsp, rbp gives it all back before the epilogue."""
        rt = self.fn.var_type(result.ident, self.line)
        if rt is None or not rt.name.startswith("ptr<"):
            raise _LoweringError
        size = ELEM_SIZE.get(rt.name[4:-1], 8)
        if not isinstance(most, s.Imm):
            raise self.fail(f"@max({most}) : une constante, le nombre d'éléments au plus")
        self.type = TYPES["u64"]
        home = self.fn.unspill(result)
        dest = self.reg(home) if isinstance(home, s.Name) else self.temp()
        rsp = RegOp("rsp")
        if isinstance(count, s.Imm):
            if count.value > most.value:
                raise self.fail(f"{count.value} éléments, plus que @max({most.value})")
            self.raw("sub", rsp, ImmOp(-(-count.value * size // 64) * 64))
        else:
            n = self.fn.unspill(count)
            src = self.reg(n) if isinstance(n, s.Name) else None
            if src is None:
                raise self.fail(f"'{count}' : le nombre d'éléments dans une variable")
            self.raw("cmp", src, ImmOp(most.value))
            self.jump_to_trap("ja")  # more than @max: the stack would go past what was counted
            self.raw("mov", dest, src)
            if size > 1:
                self.raw("imul", dest, dest, ImmOp(size))
            self.raw("sub", rsp, dest)
        self.raw("and", rsp, ImmOp(-64))
        self.raw("mov", dest, rsp)
        if not isinstance(home, s.Name):
            self.finish_reg(result, dest, normalize=False)
            self.release(dest)

    def cell(self, cell: s.Index) -> MemOp:
        mem = self.operand(self.fn.unspill(self.index_mem(cell.base, cell.index, cell.field)))
        assert isinstance(mem, MemOp)
        return dataclasses.replace(mem, size="qword")

    def marked(self) -> None:
        """The instruction just emitted is an atomic access (a plain mov that other cores see whole)."""
        self.out[-1] = dataclasses.replace(self.out[-1], atomic=True)

    def atomic_load(self, cell: s.Index, result: s.Name, order: str = "seq_cst") -> None:
        """x86 (TSO): every aligned load is atomic and acquires; seq_cst too (the stores pay).
        consume: the same mov, not counted as an atomic (#97)."""
        mem = self.cell(cell)
        home = self.fn.unspill(result)
        dest = self.reg(home) if isinstance(home, s.Name) else self.temp()
        self.raw("mov", dest, mem)
        if order == "consume":
            self.out[-1] = dataclasses.replace(self.out[-1], consume=True)
        else:
            self.marked()
        if not isinstance(home, s.Name):
            self.finish_reg(result, dest, normalize=False)
            self.release(dest)

    def atomic_store(self, cell: s.Index, v: s.Expr, order: str) -> None:
        """relaxed / release: a plain mov (TSO keeps the stores in order); seq_cst: lock xchg, a
        full barrier (a later load must not pass the store: mov alone would let it)."""
        mem = self.cell(cell)
        value = self.fn.unspill(v)
        if order != "seq_cst":
            if isinstance(value, s.Imm) and fits32(value.value):
                self.raw("mov", mem, ImmOp(value.value))
            elif isinstance(value, s.Name):
                self.raw("mov", mem, self.reg(value))
            else:
                tmp = self.temp()
                self.gen_int(value, tmp)
                self.raw("mov", mem, tmp)
                self.release(tmp)
            self.marked()
            return
        tmp = self.temp()  # xchg gives the old value back in its register: a copy
        self.gen_int(value, tmp)
        self.raw("lock xchg", mem, tmp)
        self.release(tmp)

    def rc_op(self, e: s.Atomic, cell: s.Index, result: s.Name | None) -> None:
        """rc_inc(c[i]): add qword [c], 1 ; n = rc_dec(c[i]): mov n, [c] ; sub n, 1 ; mov [c], n.
        shared: lock add [c], 1 ; mov n, -1 ; lock xadd [c], n ; sub n, 1. The first one is
        marked: one rc operation (rc_ops_per_iter)."""
        if e.fn == "rc_dec" and result is None:
            raise self.fail(f"'{e}': le compte qui reste va dans une variable, `n = {e}`")
        if e.fn == "rc_inc" and result is not None:
            raise self.fail(f"'{e}': rc_inc ne rend rien")
        start = len(self.out)
        mem = self.cell(cell)
        if e.fn == "rc_inc":
            self.raw("lock add" if e.order == "shared" else "add", mem, ImmOp(1))
        else:
            assert result is not None
            home = self.fn.unspill(result)
            in_place = isinstance(home, s.Name) and self.reg(home).info.canonical not in self.reads(cell)
            dest = self.reg(home) if in_place and isinstance(home, s.Name) else self.temp()
            if e.order == "shared":
                self.raw("mov", dest, ImmOp(-1))
                self.raw("lock xadd", mem, dest)  # dest: the count before
                self.raw("sub", dest, ImmOp(1))
            else:
                self.raw("mov", dest, mem)
                self.raw("sub", dest, ImmOp(1))
                self.raw("mov", mem, dest)
            if not in_place:
                self.finish_reg(result, dest, normalize=False)
                self.release(dest)
        self.out[start] = dataclasses.replace(self.out[start], rc=True)

    def atomic_add(self, cell: s.Index, v: s.Expr, result: s.Name | None) -> None:
        mem = self.cell(cell)
        value = self.fn.unspill(v)
        if result is None:  # nothing comes back: lock add [m], v
            if isinstance(value, s.Imm) and fits32(value.value):
                self.raw("lock add", mem, ImmOp(value.value))
            elif isinstance(value, s.Name):
                self.raw("lock add", mem, self.reg(value))
            else:
                tmp = self.temp()
                self.gen_int(value, tmp)
                self.raw("lock add", mem, tmp)
                self.release(tmp)
            return
        home = self.fn.unspill(result)
        in_place = isinstance(home, s.Name) and self.reg(home).info.canonical not in self.reads(cell)
        dest = self.reg(home) if in_place and isinstance(home, s.Name) else self.temp()
        self.gen_int(value, dest)
        self.raw("lock xadd", mem, dest)  # dest: the value before the addition
        if not in_place:
            self.finish_reg(result, dest, normalize=False)
            self.release(dest)

    def atomic_swap(self, cell: s.Index, v: s.Expr, result: s.Name | None) -> None:
        """old = atomic_swap(c[i], v): xchg [m], r, locked even without the prefix (written lock
        xchg, as atomic_store seq_cst): r = old, [m] = v. A full barrier whatever the order."""
        mem = self.cell(cell)
        value = self.fn.unspill(v)
        home = self.fn.unspill(result) if result is not None else None
        in_place = isinstance(home, s.Name) and self.reg(home).info.canonical not in self.reads(cell)
        dest = self.reg(home) if in_place and isinstance(home, s.Name) else self.temp()
        self.gen_int(value, dest)
        self.raw("lock xchg", mem, dest)
        if not in_place:
            if result is not None:
                self.finish_reg(result, dest, normalize=False)
            self.release(dest)

    def cas(self, cell: s.Index, expected: s.Expr, new: s.Expr, result: s.Name | None) -> None:
        """lock cmpxchg [m], n: if [m] == rax then [m] = n (ZF = 1), else rax = [m]."""
        live = self.fn.live_temps
        busy = [] if "rax" in live else ["rax"]
        live.update(busy)
        try:
            for x in (cell, expected, new):
                if "rax" in self.reads(x):
                    raise self.fail(f"'{self.origin}': '{x}' est dans rax, que cmpxchg prend")
            mem = self.cell(cell)
            self.gen_int(self.fn.unspill(expected), RegOp("rax"))
            n = self.fn.unspill(new)
            src = self.reg(n) if isinstance(n, s.Name) else self.temp()
            if not isinstance(n, s.Name):
                self.gen_int(n, src)
            self.raw("lock cmpxchg", mem, src)
            if not isinstance(n, s.Name):
                self.release(src)
            if result is not None:
                self.overflow_flag("sete", result, False)
        finally:
            live.difference_update(busy)

    def unsigned_mul_overflow(self, r: s.Expr, a: s.Expr, b: s.Expr) -> None:
        """mul: rdx:rax = rax * b, CF (and OF) set when rdx, the high half, is not zero."""
        live = self.fn.live_temps
        busy = [x for x in DIV_REGS if x not in live]
        live.update(busy)
        temps: list[RegOp] = []
        try:
            if isinstance(b, s.Name) and self.reg(b).info.canonical in DIV_REGS:
                if isinstance(a, s.Name) and self.reg(a).info.canonical not in DIV_REGS:
                    a, b = b, a  # commutative: the operand mul reads in place is the other one
                else:
                    raise self.fail(f"'{self.origin}': '{b}' est dans {self.reg(b).info.canonical}, que mul écrit")
            rax = RegOp("rax")
            self.w32 = self.type.width == 32
            self.gen_int(a, rax)
            if isinstance(b, s.Name):
                d: IrOperand = self.reg(b)
            elif isinstance(b, s.Mem):
                d = dataclasses.replace(self.operand(b), size="dword" if self.w32 else "qword")  # type: ignore[arg-type]
            else:
                tmp = self.temp()
                temps.append(tmp)
                self.gen_int(b, tmp)
                d = tmp
            self.emit("mul", d)
            self.w32 = False
            self.finish_reg(r, rax, normalize=False)  # mov: the flags stay
        finally:
            self.w32 = False
            for tmp in temps:
                self.release(tmp)
            for x in busy:
                live.discard(x)

    def overflow_flag(self, setcc: str, o: s.Name, zeroed: bool) -> None:
        """o = the flag: setcc into its low byte, zeroed before the operation, or else
        extended after (movzx: a xor between the operation and setcc would write the flags)."""
        home = self.fn.unspill(o)
        dest = self.reg(home) if isinstance(home, s.Name) else self.temp()
        c = dest.info.canonical
        low = RegOp(sized(c, RegClass.GPR, 8))
        if not zeroed:
            self.fn.defined.add(c)  # setcc merges with the old value, movzx drops it
        self.raw(setcc, low)
        if not zeroed:
            self.raw("movzx", RegOp(sized(c, RegClass.GPR, 32)), low)
        if not isinstance(home, s.Name):
            mem = self.operand(home)
            assert isinstance(mem, MemOp)
            self.raw("mov", dataclasses.replace(mem, size="qword"), dest)
            self.release(dest)

    def _known_type(self, name: str) -> Type | None:
        if name in self.fn.types:
            return self.fn.types[name]
        info = reg_info(name)
        return register_type(info) if info is not None and info.cls is RegClass.VEC else None


def lower_assign(fn: _Fn, stmt: s.Assign) -> list[IrInstr]:
    return Lowerer(fn, stmt).assign(stmt)


def lower_overflow(fn: _Fn, stmt: s.Assign) -> list[IrInstr]:
    return Lowerer(fn, stmt).overflow(stmt)


def lower_atomic(fn: _Fn, stmt: s.Assign) -> list[IrInstr]:
    return Lowerer(fn, stmt).atomic(stmt)


# --- calls and returns -------------------------------------------------------------------


def _lowerer(fn: _Fn, line: int, origin: str) -> Lowerer:
    low = Lowerer(fn, s.Assign(s.Name("_"), "", s.Imm(0), line))
    low.origin = origin
    return low


def _load(low: Lowerer, e: s.Expr, t: Type, dest: RegOp) -> None:
    """e (checked against t) computed into dest."""
    low.type = t
    low.check(e)
    value = low.fn.unspill(low.indexed(e))
    low.gen_typed(value, dest)


def _tail_stack_args(
    low: Lowerer,
    call: s.FnCall,
    stack: list[tuple[s.Expr, Type, str | int]],
    typed: list[tuple[s.Expr, Type, str | int]],
    held: list[tuple[RegOp, int]],
) -> None:
    """return tail g(..., x7, x8): each stack argument goes where our caller put ours (`place`
    bytes above the return address). A parallel copy: one of ours kept in memory may still be
    read there by another argument (`tail g(..., y, x)` from f(..., x, y)). An argument whose place
    nobody pending reads is stored at once; otherwise one is computed into a register, held, and
    stored after the register arguments (`held`): the cycle is broken."""
    fn = low.fn
    entry = 8 * len(fn.alloc.saved) + fn.alloc.frame  # our return address, from rsp

    def reads(a: s.Expr) -> set[int]:  # places of ours read from memory
        return {fn.alloc.stack_args[n] for n in _names(a) if n in fn.alloc.stack_args and n not in fn.alloc.registers}

    pending = list(stack)
    registers = [reads(a) for a, _, place in typed if isinstance(place, str)]
    while pending:
        free = next(
            (
                item
                for item in pending
                if not any(item[2] in reads(other[0]) for other in pending if other is not item)
                and not any(item[2] in r for r in registers)
            ),
            None,
        )
        a, t, place = free if free is not None else pending[0]
        pending.remove((a, t, place))
        assert isinstance(place, int)
        if t.cls is not RegClass.GPR:
            raise low.fail(f"return tail {call.fn}(...) : un flottant sur la pile, pas encore")
        low.type = t
        slot = MemOp("rsp", None, 1, place + entry, "qword")
        if free is not None and isinstance(a, s.Imm) and fits32(a.value):
            low.emit("mov", slot, ImmOp(a.value))
            continue
        if free is not None and isinstance(a, s.Name) and a.ident in fn.alloc.registers and a.ident not in fn.arrays:
            low.check(a)
            low.emit("mov", slot, low.reg(a))
            continue
        tmp = low.temp()
        _load(low, a, t, tmp)
        if free is not None:
            low.emit("mov", slot, RegOp(sized(tmp.info.canonical, RegClass.GPR, 64)))
            low.release(tmp)
        else:
            held.append((tmp, place))


def _load_register_args(low: Lowerer, args: list[tuple[s.Expr, Type, str]], loaded: list[str]) -> None:
    """The register arguments, as a parallel copy: a variable may sit in the register of another
    argument (k in rsi, passed in rcx, while rsi receives another value). An argument is loaded
    once no other pending argument still reads its destination; in a cycle (rsi <-> rcx), one
    is first computed into a temporary, and copied to its register at the end."""
    fn = low.fn

    def dest(place: str, t: Type) -> RegOp:
        return RegOp(sized(reg_info(place).canonical, t.cls, t.bits))  # type: ignore[union-attr]

    def reads(a: s.Expr) -> set[str]:
        regs = (fn.names.get(n) for n in _names(a))
        return {info.canonical for r in regs if r is not None and (info := reg_info(r)) is not None}

    def done(d: RegOp) -> None:
        fn.live_temps.add(d.info.canonical)  # loaded: no temporary may take it
        loaded.append(d.info.canonical)

    pending = [(a, t, dest(place, t), reads(a)) for a, t, place in args]
    deferred: list[tuple[RegOp, RegOp, Type]] = []

    def flush() -> None:
        """A deferred argument goes to its register as soon as no pending one reads it."""
        for item in list(deferred):
            tmp, d, t = item
            if not any(d.info.canonical in r for *_, r in pending):
                low.type = t
                low.overwritten(d.info.canonical)
                low.emit("mov" if t.cls is RegClass.GPR else low.mov_reg, d, tmp)
                low.release(tmp)
                done(d)
                deferred.remove(item)

    while pending:
        flush()
        k = next(
            (
                k
                for k, (_, _, d, _) in enumerate(pending)
                if not any(d.info.canonical in r for j, (_, _, _, r) in enumerate(pending) if j != k)
            ),
            None,
        )
        if k is not None:
            a, t, d, _ = pending.pop(k)
            low.type = t
            if not isinstance(a, s.Index):  # a load alone reads its address, then writes d: mov rdx, [rdx + 8]
                low.overwritten(d.info.canonical)
            mine = d.info.canonical not in fn.live_temps
            fn.live_temps.add(d.info.canonical)  # its destination: no temporary of its computation may take it
            try:
                _load(low, a, t, d)
            finally:
                if mine:
                    fn.live_temps.discard(d.info.canonical)
            low.overwritten(d.info.canonical)
            done(d)
            continue
        a, t, d, _ = pending.pop(0)  # a cycle: this one through a temporary
        targets = {p[2].info.canonical for p in pending} - fn.live_temps
        fn.live_temps |= targets  # the temporary must not be a register still to be loaded
        low.type = t
        try:
            tmp = low.temp()
        finally:
            fn.live_temps -= targets
        _load(low, a, t, tmp)
        deferred.append((tmp, d, t))
    flush()
    assert not deferred


def lower_call(
    fn: _Fn, call: s.FnCall, line: int, origin: str, target: s.Name | s.Values | None = None
) -> list[IrInstr]:
    """`target = f(args)` or `f(args)`: arguments in the System V places (integers beyond the 6th
    at the bottom of the frame, [rsp], [rsp + 8]...), call, result from rax / xmm0."""
    low = _lowerer(fn, line, origin)
    callee = indirect_signature(call) if call.via is not None else fn.signatures.get(call.fn)
    if callee is None:
        fn.error(line, f"appel: fonction inconnue '{call.fn}'")
        return []
    if len(call.args) != len(callee.params) and not (callee.variadic and len(call.args) > len(callee.params)):
        at_least = "au moins " if callee.variadic else ""
        fn.error(line, f"{call.fn} attend {at_least}{len(callee.params)} argument(s), {len(call.args)} donné(s)")
        return []
    kernel = is_syscall(callee)
    if kernel and len(call.args) > 1 + SYSCALL_ARGS:
        fn.error(line, f"syscall : le numéro et au plus {SYSCALL_ARGS} arguments, {len(call.args) - 1} donnés")
        return []
    loaded: list[str] = []
    # the variable receiving the result is written by the call: while the arguments load, its
    # register may hold a temporary (unless an argument reads that variable, or another one that
    # ends here in the same register)
    spare = None
    if isinstance(target, s.Name) and target.ident not in {n for a in call.args for n in _names(a)}:
        reg = fn.names.get(target.ident)
        info = reg_info(reg) if reg is not None else None
        shared = info is not None and any(info.canonical in low.reads(a) for a in call.args)
        if info is not None and not shared and info.cls is RegClass.GPR and target.ident in fn.alloc.registers:
            spare = info.canonical
            fn.spare.add(spare)
    try:
        params = callee.params + _variadic_params(low, call, len(callee.params), line)
        if kernel:  # the number, then the arguments: in the kernel's registers, none on the stack
            places: dict[str, str | int] = {p.name: r for p, r in zip(params, X86_64.syscall_regs, strict=False)}
        else:
            places = arg_locations(params)
        if (
            callee.variadic
            and not kernel
            and any(isinstance(places[p.name], int) for p in params[len(callee.params) :])
        ):
            raise low.fail(f"{call.fn}: trop d'arguments variadiques (au-delà des registres : non géré)")
        typed: list[tuple[s.Expr, Type, str | int]] = []
        for p, a in zip(params, call.args, strict=True):
            t = type_of(p.kind)
            if t is None or p.pin is not None or p.name not in places:
                raise low.fail(f"{call.fn}: le paramètre '{p.name}' ({p.kind}) n'a pas de type: appel typé impossible")
            typed.append((a, t, places[p.name]))
        tail = call.mode == "tail" and any(isinstance(place, int) for _, _, place in typed)
        held: list[tuple[RegOp, int]] = []  # return tail g(..., x7): x7 computed, stored once all are read
        blocked: set[str] = set()
        if tail:  # their temporaries: not a register of an argument (loaded next, over them)
            blocked = {reg_info(place).canonical for _, _, place in typed if isinstance(place, str)}  # type: ignore[union-attr]
            blocked -= fn.live_temps
            fn.live_temps |= blocked
        if tail:
            _tail_stack_args(low, call, [(a, t, place) for a, t, place in typed if isinstance(place, int)], typed, held)
        for a, t, place in typed:  # stack arguments first: their temporary may be any free register
            if isinstance(place, int) and tail:
                continue
            if isinstance(place, int):
                slot = MemOp("rsp", None, 1, place - 8, "qword")  # [rsp + 8] at the entry is [rsp] at the call
                if isinstance(a, s.Imm) and fits32(a.value):
                    low.emit("mov", slot, ImmOp(a.value))
                    continue
                if (
                    isinstance(a, s.Name)
                    and a.ident not in fn.spills
                    and a.ident not in fn.arrays
                    and t.cls is RegClass.GPR
                ):
                    low.type = t
                    low.check(a)
                    low.emit("mov", slot, low.reg(a))
                    continue
                low.type = t
                tmp = low.temp()
                _load(low, a, t, tmp)
                low.emit("mov", slot, tmp)
                low.release(tmp)
        reg_args = [(a, t, place) for a, t, place in typed if isinstance(place, str)]
        target_op: RegOp | LabelOp | None = None
        if call.via is not None:  # the address: in its register if no argument overwrites it, else via r11
            where = fn.names.get(call.fn)
            info = reg_info(where) if where is not None and call.fn not in fn.spills else None
            dests = {reg_info(place).canonical for _, _, place in reg_args}  # type: ignore[union-attr]
            if info is not None and info.cls is RegClass.GPR and info.canonical not in dests | {"rax"}:
                target_op = RegOp(info.canonical)
            else:
                reg_args.append((s.Name(call.fn), TYPES["u64"], "r11"))
                target_op = RegOp("r11")
        fn.live_temps -= blocked
        _load_register_args(low, reg_args, loaded)
        for tmp, place in held:
            # where our caller put our own stack arguments: g finds them at [rsp + place] once our
            # epilogue has run, as if our caller had called it (tail_refusal: room enough)
            slot = MemOp("rsp", None, 1, place + 8 * len(fn.alloc.saved) + fn.alloc.frame, "qword")
            low.emit("mov", slot, RegOp(sized(tmp.info.canonical, RegClass.GPR, 64)))
            low.release(tmp)
        if kernel:
            ir = IrInstr(
                "syscall", (), line, "syscall",
                origin=f"{origin}  [appel système : le noyau, que le simulateur ne voit pas ; rcx, r11 écrasés]",
                reads=X86_64.syscall_regs[1 : len(call.args)],
            )  # fmt: skip
        else:
            if callee.variadic:  # System V: al = number of vector registers used by a variadic call
                vectors = sum(1 for _, t, place in typed if isinstance(place, str) and t.cls is RegClass.VEC)
                if vectors:
                    low.emit("mov", RegOp("eax"), ImmOp(vectors))
                else:
                    low.emit("xor", RegOp("eax"), RegOp("eax"))
            results = results_of(callee.ret)
            label = LabelOp(
                call.fn,
                callee.extern and not is_builtin(callee),
                noreturn=callee.ret == NORETURN,
                results=tuple(results) if results else (),
            )
            if target_op is not None:
                ir = IrInstr("call", (target_op,), line, f"call {call.fn}", origin=f"{origin}  [appel indirect]")
            else:
                ir = IrInstr("call", (label,), line, f"call {call.fn}", origin=origin)
        fn.track(ir)
        low.out.append(ir)
    except _LoweringError:
        return []
    finally:
        for r in loaded:
            fn.live_temps.discard(r)
        low.release_index_temps()
        if spare is not None:
            fn.spare.discard(spare)
    if isinstance(target, s.Values):
        _receive(low, call, callee, target)
        return low.out
    if target is not None and ret_kinds(callee.ret) is not None:
        fn.error(line, f"{call.fn} renvoie {callee.ret} : reçois-les tous, `a, b = {call}`")
        return low.out
    if target is not None:
        result = type_of(callee.ret) if callee.ret is not None else None
        if callee.ret == NORETURN:
            fn.error(line, f"{call.fn} ne revient pas (-> noreturn) : pas de résultat")
            return low.out
        if result is None:
            fn.error(line, f"{call.fn} ne renvoie rien (déclare `-> type`)")
            return low.out
        try:
            low.type = result
            low.check(target)
            src = RegOp(return_register(result))
            home = fn.unspill(target)
            if isinstance(home, s.Mem):
                low.emit("mov" if result.cls is RegClass.GPR else low.mov_mem, low.operand(home), src)
            elif low.reg(home).info.canonical != src.info.canonical:
                low.emit("mov" if result.cls is RegClass.GPR else low.mov_reg, low.reg(home), src)
        except _LoweringError:
            pass
    return low.out


def results_of(ret: str | None) -> list[str] | None:
    """The registers of the results of `-> (u64, f64)`; None for one result, or a bad list."""
    kinds = ret_kinds(ret)
    if kinds is None:
        return None
    types = [type_of(k) for k in kinds]
    if any(x is None for x in types):
        return None
    regs = result_registers(types)  # type: ignore[arg-type]
    return regs if isinstance(regs, list) else None


def _receive(low: Lowerer, call: s.FnCall, callee: s.Function, target: s.Values) -> None:
    """`q, r = f(x)`: the results, from rax / rdx / xmm0 / xmm1 into the variables."""
    fn = low.fn
    kinds = ret_kinds(callee.ret)
    if kinds is None:
        what = callee.ret or "rien"
        fn.error(low.line, f"{call.fn} renvoie {what} : un seul résultat, `x = {call}`")
        return
    if len(kinds) != len(target.items):
        fn.error(low.line, f"{call.fn} renvoie {len(kinds)} valeurs ({callee.ret}), {len(target.items)} reçue(s)")
        return
    regs = results_of(callee.ret)
    if regs is None:
        return  # reported with the callee
    moves: list[tuple[s.Name | s.Mem, str, Type]] = []
    try:
        for item, kind, reg in zip(target.items, kinds, regs, strict=True):
            t = type_of(kind)
            assert t is not None and isinstance(item, s.Name)
            if fn.types.get(item.ident) != t:
                have = fn.types.get(item.ident)
                raise low.fail(f"'{item}' est {have.name if have else 'inconnu'}, {call.fn} renvoie là un {kind}")
            low.type = t
            low.check(item)
            moves.append((fn.unspill(item), reg, t))  # rax / rdx, xmm0 / xmm1: full width
        low.origin = (
            f"{low.origin}  [résultats : "
            + ", ".join(f"{item} <- {reg}" for item, reg in zip(target.items, regs, strict=True))
            + "]"
        )
        _parallel_moves(low, moves)
    except _LoweringError:
        pass


def _return_values(low: Lowerer, values: s.Values) -> None:
    """`return (q, r)`: each value into its result register, all at once (a value that is not
    a variable is computed aside first: the result registers may still hold the others)."""
    fn = low.fn
    types = fn.rets or []
    if len(values.items) != len(types):
        raise low.fail(f"{low.origin} : {len(values.items)} valeur(s), la fonction en renvoie {len(types)}")
    regs = result_registers(types)
    assert isinstance(regs, list)  # checked with the signature
    sized_regs = regs  # rax / rdx, xmm0 / xmm1
    busy = {reg_info(r).canonical for r in sized_regs} - fn.live_temps  # type: ignore[union-attr]
    fn.live_temps |= busy  # the temporaries keep away from the result registers
    temps: list[RegOp] = []
    moves: list[tuple[s.Name | s.Mem, str, Type]] = []
    try:
        for item, t, reg in zip(values.items, types, sized_regs, strict=True):
            if isinstance(item, s.FnCall):
                raise low.fail(f"'{item}' dans return (...) : mets d'abord le résultat dans une variable")
            low.type = t
            low.check(item)
            value = fn.unspill(low.indexed(item))
            if isinstance(value, s.Name) and value.ident in fn.types:
                src = low.reg(value)
            else:
                src = low.temp()
                temps.append(src)
                _load(low, value, t, src)
            low.release_index_temps()
            moves.append((s.Name(reg), src.info.name, t))
        low.origin = f"{low.origin}  [résultats dans {', '.join(regs)}]"
        fn.live_temps -= busy
        _parallel_moves(low, moves)  # the destinations: registers named directly
    finally:
        fn.live_temps -= busy
        for tmp in temps:
            low.release(tmp)


def tail_refusal(fn: _Fn, call: s.FnCall) -> str | None:
    """Why `return tail g(x)` cannot be a jmp to g, or None. Self calls are loops by now
    (tailcall.py); here, a call to another function: its arguments in registers, the epilogue,
    then jmp g, g returning straight to our caller."""
    callee = fn.signatures.get(call.fn)
    if call.via is not None:
        return "appel indirect, pas encore"
    if callee is None:
        return None  # reported by the call
    places = arg_locations(callee.params)
    needed = max((place for place in places.values() if isinstance(place, int)), default=0)
    ours = max(fn.alloc.stack_args.values(), default=0)
    if needed > ours:
        return (
            f"{needed // 8} argument(s) sur la pile, nous n'en avons reçu que {ours // 8} : leur place, celle "
            "de nos propres arguments, manque"
        )
    if callee.variadic and needed:
        return "un argument variadique sur la pile, pas encore"
    return None  # an address in our frame among the arguments: refused before (frames.py)


def _tail_jump(fn: _Fn, stmt: s.Return, out: list[IrInstr]) -> list[IrInstr]:
    call = stmt.value
    assert isinstance(call, s.FnCall)
    if (why := tail_refusal(fn, call)) is not None:
        fn.error(stmt.line, f"return tail {call.fn}(...) : {why}")
        return out
    label = out[-1].operands[0]
    callee = fn.signatures.get(call.fn)
    places = arg_locations(callee.params).values() if callee is not None else ()
    args = tuple(reg_info(r).canonical for r in places if isinstance(r, str))  # type: ignore[union-attr]
    jump = IrInstr("jmp", (label,), stmt.line, f"jmp {call.fn}", origin=f"{stmt}  [appel terminal : {call.fn} "
                   "revient directement à notre appelant]", tail=True, args=args)  # fmt: skip
    fn.track(jump)
    return [*out[:-1], jump]


def lower_return(fn: _Fn, stmt: s.Return) -> list[IrInstr]:
    """`return e`: e in rax / xmm0, then ret (the epilogue is added before every ret)."""
    low = _lowerer(fn, stmt.line, str(stmt))
    result = fn.ret
    if isinstance(stmt.value, s.FnCall) and stmt.value.mode == "tail" and fn.rets is not None:
        # return tail g(x), both `-> (a, b)` alike: g's results are already where ours go
        callee = fn.signatures.get(stmt.value.fn)
        kinds = ret_kinds(callee.ret) if callee is not None else None
        if kinds is None or [type_of(k) for k in kinds] != fn.rets:
            fn.error(stmt.line, f"return tail {stmt.value.fn}(...) : {stmt.value.fn} ne rend pas les mêmes valeurs")
            return []
        out = lower_call(fn, stmt.value, stmt.line, str(stmt))
        return _tail_jump(fn, stmt, out) if out and out[-1].mnemonic == "call" else out
    if isinstance(stmt.value, s.Values) or fn.rets is not None:
        if not isinstance(stmt.value, s.Values):
            what = "rien" if stmt.value is None else f"une seule valeur ({stmt.value})"
            fn.error(stmt.line, f"return {what} : la fonction renvoie {len(fn.rets or [])} valeurs, return (a, b)")
            return []
        if fn.rets is None:
            fn.error(stmt.line, "return (a, b) : la fonction doit le déclarer, `-> (u64, u64)`")
            return []
        try:
            _return_values(low, stmt.value)
        except _LoweringError:
            return []
        finally:
            low.release_index_temps()
        ir = IrInstr("ret", (), stmt.line, "ret", origin=str(stmt))
        fn.track(ir)
        low.out.append(ir)
        return low.out
    if result is None and isinstance(stmt.value, s.FnCall) and stmt.value.mode == "tail":
        # return tail g(x) in a function without result: g must have none either
        callee = fn.signatures.get(stmt.value.fn)
        out = lower_call(fn, stmt.value, stmt.line, str(stmt))
        if callee is not None and callee.ret is not None:
            fn.error(stmt.line, f"{stmt.value.fn} renvoie {callee.ret}, la fonction ne renvoie rien")
        elif out and out[-1].mnemonic == "call":
            return _tail_jump(fn, stmt, out)
        return out
    if stmt.value is None:
        if result is not None:
            fn.error(stmt.line, f"return sans valeur dans une fonction qui renvoie {result.name}")
    elif result is None:
        fn.error(stmt.line, "return avec une valeur: la fonction ne déclare pas de type de retour (`-> type`)")
    elif isinstance(stmt.value, s.FnCall):
        out = lower_call(fn, stmt.value, stmt.line, str(stmt))
        callee = fn.signatures.get(stmt.value.fn)
        if callee is not None and (callee.ret is None or type_of(callee.ret) != result):
            fn.error(stmt.line, f"{stmt.value.fn} renvoie {callee.ret or 'rien'}, la fonction renvoie {result.name}")
        elif stmt.value.mode == "tail" and out and out[-1].mnemonic == "call":
            return _tail_jump(fn, stmt, out)
        low.out = out
    else:
        try:
            dest = RegOp(return_register(result))
            low.type = result
            low.check(stmt.value)
            value = fn.unspill(low.indexed(stmt.value))
            # AVX forms have 3 operands: `vmulss xmm0, xmm0, x` is fine in one instruction
            one_vec_op = (
                result.cls is RegClass.VEC
                and isinstance(value, s.BinOp)
                and not isinstance(value.lhs, s.BinOp)
                and not isinstance(value.rhs, s.BinOp)
            )
            # integers: int_binop already copes with a destination it reads (computed aside if needed)
            in_place = result.cls is RegClass.GPR or one_vec_op
            if not isinstance(value, s.Name) and not in_place and dest.info.canonical in low.reads(value):
                tmp = low.temp()  # the result register is read by the expression
                _load(low, value, result, tmp)
                low.emit("mov" if result.cls is RegClass.GPR else low.mov_reg, dest, tmp)
                low.release(tmp)
            else:
                # the result is built in rax / xmm0 itself: no temporary may borrow it meanwhile (the
                # register of a variable dead here is lent: f3 of fuzz seed 2648, i8 max into rax)
                busy = dest.info.canonical not in fn.live_temps
                if busy:
                    fn.live_temps.add(dest.info.canonical)
                try:
                    _load(low, value, result, dest)
                finally:
                    if busy:
                        fn.live_temps.discard(dest.info.canonical)
        except _LoweringError:
            return []
        finally:
            low.release_index_temps()
    ir = IrInstr("ret", (), stmt.line, "ret", origin=str(stmt))
    fn.track(ir)
    low.out.append(ir)
    return low.out


MAX_TABLE = s.MAX_TABLE  # entries of a jump table at most
MIN_TABLE = 4  # fewer values: compares
masked_entries = s.masked_entries


def tree_compares(n: int) -> int:
    """Compares on the longest path of a `match lower(tree)` over n values: the middle one, then
    the larger half; three values or fewer, one by one."""
    return n if n <= 3 else 1 + tree_compares(max(n // 2, n - n // 2 - 1))


def lower_match_dispatch(
    fn: _Fn,
    stmt: s.Match,
    labels: list[str],
    end: str,
    table_label: str,
    *,
    copy: int | None = None,
    what: str = "match",
    dispatch: bool = False,
    base: s.Name | None = None,
) -> list[IrNode]:
    """The jump to the arm of `match (v)`.

    Dense values (at least MIN_TABLE, the span at most twice their number): a jump table, as
    gcc builds it, `idx = v - lo ; cmp idx, span - 1 ; ja else ; lea t, [rip + table] ;
    movsxd r, dword [t + idx*4] ; add t, r ; jmp t` (one indirect jump: predicted by target).
    Otherwise `cmp v, k ; je arm` for each value, then `jmp else` (conditional jumps).
    `match lower(...)` chooses instead (planning.py): `table` (even sparse: the holes go to
    else), `chain` (even dense), `tree`: a binary search, `cmp v, k ; je arm ; ja right` on the
    middle value, three values or fewer compared one by one (log2 levels, not one per value)."""
    low = _lowerer(fn, stmt.line, f"{what} ({stmt.value})")
    cases: dict[int, int] = {}  # value -> arm
    for j, arm in enumerate(stmt.arms):
        for case in arm.values:
            if not isinstance(case, s.Imm):
                fn.error(arm.line, f"match : '{case}' n'est pas une constante entière (un entier, une const)")
                return []
            if case.value in cases:
                fn.error(arm.line, f"match : la valeur {case.value} apparaît deux fois")
                return []
            cases[case.value] = j
    default = next((labels[j] for j, arm in enumerate(stmt.arms) if not arm.values), end)
    note = f" ; copie du dispatch après le bras {copy} (@threaded)" if copy is not None else ""
    if stmt.enum is not None:
        note += f" ; {stmt.enum} : {stmt.total - len(stmt.missing)}/{stmt.total} variantes"
        # its arms checked for both targets before the lowering: enums.check_matches
    if stmt.assume:
        note += f" ; supposé dans {stmt.enum}" if stmt.enum is not None else " ; valeur supposée parmi les bras"
    temps: list[str] = []

    def temp() -> RegOp:
        r = fn.temp(RegClass.GPR, 64)
        if r is None:
            raise low.fail(f"match ({stmt.value}) : plus de registre libre pour l'aiguillage")
        temps.append(r)
        return RegOp(r)

    def jump(mnemonic: str, label: str, text: str) -> None:
        ir = IrInstr(mnemonic, (LabelOp(label),), stmt.line, text, origin=low.origin)
        fn.track(ir)
        low.out.append(ir)

    try:
        if isinstance(stmt.value, s.FnCall):
            raise low.fail(f"match ({stmt.value}) : mets d'abord le résultat dans une variable")
        t = low.source_type(stmt.value) if not isinstance(stmt.value, s.Imm) else TYPES["u64"]
        if t.cls is not RegClass.GPR:
            raise low.fail(f"match ({stmt.value}) : une valeur entière (ici {t.name})")
        low.type = TYPES["i64" if t.signed else "u64"]
        value = fn.unspill(stmt.value)
        if isinstance(value, s.Name) and value.ident in fn.types:
            v = RegOp(sized(low.reg(value).info.canonical, RegClass.GPR, 64))
        else:
            v = temp()
            low.check(stmt.value)
            _load(low, low.indexed(stmt.value), low.type, v)
            low.release_index_temps()
        values = sorted(cases)
        lo, hi = (values[0], values[-1]) if values else (0, -1)
        span = hi - lo + 1
        lower = stmt.lower if what == "match" else None
        dense = len(values) >= MIN_TABLE and span <= 2 * len(values) and span <= MAX_TABLE
        if lower == "table" and not (values and span <= MAX_TABLE):
            raise low.fail(
                f"match lower(table) ({stmt.value}) : {span} entrées de {lo} à {hi} (au plus {MAX_TABLE})"
                if values
                else f"match lower(table) ({stmt.value}) : aucune valeur"
            )
        if lower == "table":
            note += f" ; lower(table) : {span - len(values)} trou(s) vers else" if span > len(values) else ""
        if what == "goto" or lower == "table" or (lower is None and dense):
            entries = masked_entries(stmt.value)
            bounded = entries is not None and lo >= 0 and (hi < entries or (lo == 0 and entries <= span))
            if bounded:  # x & (2^n - 1): every value has its entry, no bound to check
                assert entries is not None
                if hi < entries:
                    lo, hi, span = 0, entries - 1, entries
                note += " ; valeur masquée : sans borne"
            if base is not None:
                note += f" ; table partagée, son adresse dans {base.ident}"
            low.origin = f"{what} ({stmt.value})  [table de sauts : {span} entrées, 1 saut indirect{note}]"
            idx = v
            if lo:
                idx = temp()
                low.emit("mov", idx, v)
                low.emit("sub" if lo > 0 else "add", idx, ImmOp(abs(lo)))
            if stmt.assume and not bounded:  # match assume: a value outside is impossible, written
                bounded = True
                note += " : sans borne"
                low.origin = f"{what} ({stmt.value})  [table de sauts : {span} entrées, 1 saut indirect{note}]"
            if not bounded:
                low.emit("cmp", idx, ImmOp(span - 1))
                jump("ja", default, f"ja <match: hors table, {default.rsplit('_', 1)[-1]}>")
            targets = tuple(labels[cases[k]] if k in cases else default for k in range(lo, hi + 1))
            if base is not None:  # jmp [H + idx*8]: the address of the target, read from the table
                held = RegOp(sized(low.reg(base).info.canonical, RegClass.GPR, 64))
                table = JumpTable(table_label, targets, idx.info.canonical, absolute=True)
                where = MemOp(held.name, sized(idx.info.canonical, RegClass.GPR, 64), 8, 0, "qword")
                ir = IrInstr("jmp", (where,), stmt.line, f"jmp <table {base.ident}>", origin=low.origin,
                             table=table, dispatch=dispatch)  # fmt: skip
                fn.track(ir)
                low.out.append(ir)
                if all(t.label != table_label for t in fn.tables):
                    fn.tables.append(table)
                return list(low.out)
            start, offset = temp(), temp()
            low.emit("lea", start, MemOp("rip", None, 1, 0, None, table_label))
            low.emit("movsxd", offset, MemOp(start.name, idx.name, 4, 0, "dword"))
            low.emit("add", start, offset)
            table = JumpTable(table_label, targets, idx.info.canonical)
            ir = IrInstr(
                "jmp", (start,), stmt.line, f"jmp <table du {what}>", origin=low.origin, table=table, dispatch=dispatch
            )
            fn.track(ir)
            low.out.append(ir)
            fn.tables.append(table)
        else:

            def compare(k: int) -> None:
                if fits32(k):
                    low.emit("cmp", v, ImmOp(k))
                else:
                    wide = temp()
                    low.emit("mov", wide, ImmOp(k))
                    low.emit("cmp", v, wide)

            def chain(part: list[int]) -> None:
                last = part[-1] if stmt.assume and default == end and part else None
                for k in part:
                    if k == last:  # match assume: the only value left, no compare
                        jump("jmp", labels[cases[k]], f"jmp <match: {k}, supposé>")
                        return
                    compare(k)
                    jump("je", labels[cases[k]], f"je <match: {k}>")
                jump("jmp", default, "jmp <match: aucune valeur>")

            def tree(part: list[int]) -> None:
                if len(part) <= 3:
                    chain(part)
                    return
                mid = len(part) // 2
                right = f"{table_label}_t{len(places)}"
                places.append((-1, right))
                compare(part[mid])
                jump("je", labels[cases[part[mid]]], f"je <match: {part[mid]}>")
                jump(
                    "jg" if low.type.signed else "ja",
                    right,
                    f"{'jg' if low.type.signed else 'ja'} <match: > {part[mid]}>",
                )
                tree(part[:mid])
                places[places.index((-1, right))] = (len(low.out), right)
                tree(part[mid + 1 :])

            places: list[tuple[int, str]] = []  # labels of the tree: (position in low.out, name)
            if lower == "tree":
                low.origin = (
                    f"match ({stmt.value})  [lower(tree) : arbre de comparaisons, {len(values)} valeur(s), "
                    f"{tree_compares(len(values))} comparaison(s) au plus{note}]"
                )
                tree(values)
            else:
                why = "lower(chain)" if lower == "chain" else "valeurs dispersées"
                runs = [arm.runs for arm in stmt.arms]
                if what == "match" and any(r is not None for r in runs):  # pgo.py: the most run first
                    values = sorted(values, key=lambda k: -(runs[cases[k]] or 0.0))
                    why += ", les plus fréquentes d'abord (profil)"
                low.origin = f"match ({stmt.value})  [{len(values)} comparaison(s) : {why}{note}]"
                chain(values)
            if places:
                out: list[IrNode] = []
                for k, ir in enumerate(low.out):
                    out.extend(IrLabel(name) for pos, name in places if pos == k)  # a subtree starts here
                    out.append(ir)
                return out
    except _LoweringError:
        pass
    finally:
        for r in temps:
            fn.release(r)
    return list(low.out)


def _trivial(e: s.Expr) -> bool:
    return isinstance(e, (s.Name, s.Imm, s.Mem))


def lower_cond_sides(fn: _Fn, c: s.Cond) -> tuple[list[IrInstr], s.Cond, list[str]] | None:
    """The sides of a comparison made comparable by one cmp / vucomis:

    - a variable, a register, a constant: as they are;
    - `a[i] op x` on integers: against a constant, the element is compared in place
      (`cmp byte ptr [a + i], 0`); otherwise it is loaded (movzx...) into a temporary;
    - any other expression (`a + b`, `a[i] * 2.0`, `f32(n)`, `1.5`): computed into a temporary
      of its type, at the point of the test (so `i < n && a[i] + 1 != 0` reads a[i] only when
      i < n). A literal takes the type of the other side: `x > 0` on an f32 is `x > 0.0`.

    Calls and divisions are not computed here: sema moves them to a variable first (they
    clobber registers, which the allocator must know). Returns the instructions, the
    comparison on operands, and the temporaries (busy until the cmp is emitted, then to
    release). None after an error (reported)."""
    if isinstance(c.lhs, s.Imm) and not isinstance(c.rhs, s.Imm):  # 5 < x: cmp wants the constant second
        c = dataclasses.replace(c, lhs=c.rhs, rhs=c.lhs, op=MIRRORED[c.op])
    wide = [x for x in (c.lhs, c.rhs) if isinstance(x, s.Imm) and not fits32(x.value)]
    if wide or isinstance(c.lhs, s.Imm):  # cmp takes a sign-extended imm32: a wider one goes to a register
        return _cond_with_registers(fn, c)
    if _trivial(c.lhs) and _trivial(c.rhs) and not (_float_operand(fn, c.lhs) or _float_operand(fn, c.rhs)):
        return [], c, []
    low = _lowerer(fn, c.line, str(c))
    sides: list[s.Operand] = []
    temps: list[str] = []

    def own_type(e: s.Expr) -> Type | None:
        if isinstance(e, (s.Imm, s.FloatLit)):
            return None
        if isinstance(e, s.Name) and e.ident not in fn.types:
            return None  # a register named directly
        return low.source_type(e)

    try:
        for written, other in ((c.lhs, c.rhs), (c.rhs, c.lhs)):
            side = _same_bits(fn, written)
            mine, theirs = own_type(side), own_type(other)
            t = mine or theirs or (TYPES["f64"] if isinstance(side, s.FloatLit) else TYPES["u64"])
            floating = t.cls is RegClass.VEC
            if isinstance(side, s.Imm) and floating:
                side = s.FloatLit(float(side.value))  # x > 0 on a float: 0.0
            if isinstance(side, (s.Name, s.Imm, s.Mem)):
                sides.append(side)
                continue
            if isinstance(side, s.Index) and not floating:
                elem, _, _ = low.element(side.base, side.field)
                et = type_of(elem)
                if et is None or et.cls is not RegClass.GPR:
                    raise low.fail(f"({c}): comparaison d'entiers, '{side}' est {elem}")
                low.type = et
                low.check_index(side.base, side.index, side.field)
                mem = low.index_mem(side.base, side.index, side.field)
                if isinstance(other, s.Imm) or (
                    mem not in low.narrow and _trivial(other) and not isinstance(other, s.Mem)
                ):
                    sides.append(mem if mem.size else dataclasses.replace(mem, size="qword"))
                    # its index (TABS[x].len: x*3 aside) is read by the cmp itself: busy until then,
                    # or a spilled variable on the other side would be reloaded into it
                    temps.extend(low.index_temps)
                    low.index_temps.clear()
                    continue
                tmp = fn.temp(RegClass.GPR, 64)
                if tmp is None:
                    raise low.fail(f"({c}): plus de registre libre pour charger '{side}'")
                temps.append(tmp)
                low.gen_int(mem, RegOp(tmp))
                fn.types[tmp] = TYPES["i64" if et.signed else "u64"]
                sides.append(s.Name(tmp))
                continue
            if not floating and t.width < 64:
                t = TYPES["i64" if t.signed else "u64"]  # compared on 64 bits
            if floating and not t.scalar:
                raise low.fail(f"({c}): '{side}' est un vecteur {t.name} : une condition compare des scalaires")
            tmp = fn.temp(t.cls, 64 if not floating else 128)
            if tmp is None:
                raise low.fail(f"({c}): plus de registre libre pour calculer '{side}'")
            temps.append(tmp)
            _load(low, side, t, RegOp(tmp))
            low.release_index_temps()
            fn.types[tmp] = t
            sides.append(s.Name(tmp))
    except _LoweringError:
        for tmp in temps:
            fn.release(tmp)
            fn.types.pop(tmp, None)
        return None
    finally:
        low.release_index_temps()
    typed = [x for e in (c.lhs, c.rhs) if (x := own_type(e)) is not None]
    signed = c.signed or any(x.signed and x.cls is RegClass.GPR for x in typed)
    return low.out, dataclasses.replace(c, lhs=sides[0], rhs=sides[1], signed=signed), temps


def _log2(e: s.Expr) -> int:
    """k for a constant 2^k (k >= 1), else 0."""
    if isinstance(e, s.Imm) and e.value > 1 and e.value & (e.value - 1) == 0:
        return e.value.bit_length() - 1
    return 0


def _same_bits(fn: _Fn, e: s.Expr) -> s.Expr:
    """`u64(b)` of a 64-bit unsigned variable (a pointer, a u64): the same register, compared as
    it is (`cmp r8, [rsp + 48]`, not `mov r9, r8` first)."""
    if isinstance(e, s.Convert) and e.kind == "u64" and isinstance(e.arg, s.Name):
        t = fn.var_type(e.arg.ident, 0)
        if t is not None and t.cls is RegClass.GPR and t.width == 64 and not t.signed:
            return e.arg
    return e


MIRRORED = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "==": "==", "!=": "!="}


def _cond_with_registers(fn: _Fn, c: s.Cond) -> tuple[list[IrInstr], s.Cond, list[str]] | None:
    """A constant that cmp cannot take (wider than imm32, or both sides constant): loaded
    into a temporary with mov (movabs for 64 bits), the rest as usual."""
    low = _lowerer(fn, c.line, str(c))
    lhs_type = None if _trivial(c.lhs) or isinstance(c.lhs, s.Imm) else low.source_type(c.lhs)
    if isinstance(c.rhs, s.Imm) and lhs_type is not None and lhs_type.cls is RegClass.GPR and lhs_type.width == 64:
        # `(p7 >> p6) * x < (1 << 40)`: the expression first, then the constant: the temporaries
        # of the expression are free again when the constant takes its register
        first = lower_cond_sides(fn, dataclasses.replace(c, rhs=s.Imm(0)))
        if first is None:
            return None
        tmp = fn.temp(RegClass.GPR, 64)
        if tmp is None:
            fn.error(c.line, f"({c}): plus de registre libre pour la constante {c.rhs.value}")
            for t in first[2]:
                fn.release(t)
            return None
        fn.types[tmp] = TYPES["u64"]
        load = IrInstr("mov", (RegOp(tmp), ImmOp(c.rhs.value)), c.line, f"mov {tmp}, {c.rhs.value}")
        fn.track(load)
        return [*first[0], load], dataclasses.replace(first[1], rhs=s.Name(tmp)), [*first[2], tmp]
    instrs: list[IrInstr] = []
    temps: list[str] = []
    sides: list[s.Expr] = []
    for k, side in enumerate((c.lhs, c.rhs)):
        if isinstance(side, s.Imm) and (not fits32(side.value) or k == 0):
            tmp = fn.temp(RegClass.GPR, 64)
            if tmp is None:
                fn.error(c.line, f"({c}): plus de registre libre pour la constante {side.value}")
                for t in temps:
                    fn.release(t)
                return None
            temps.append(tmp)
            low.emit("mov", RegOp(tmp), ImmOp(side.value))
            fn.types[tmp] = TYPES["u64"]
            sides.append(s.Name(tmp))
        else:
            sides.append(side)
    instrs += low.out
    rest = lower_cond_sides(fn, dataclasses.replace(c, lhs=sides[0], rhs=sides[1]))
    if rest is None:
        for t in temps:
            fn.release(t)
            fn.types.pop(t, None)
        return None
    return instrs + rest[0], rest[1], temps + rest[2]


def _float_operand(fn: _Fn, e: s.Expr) -> bool:
    """A variable of float type compared to an integer constant: the constant becomes a float."""
    return isinstance(e, s.Name) and (t := fn.types.get(e.ident)) is not None and t.name in ("f32", "f64")
