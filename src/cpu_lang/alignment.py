"""Aligned vector moves: `vmovups` becomes `vmovaps` where the address is proven aligned.

On Golden Cove and Gracemont both run the same when the address is aligned; the difference is
what happens when it is not: `vmovups` silently splits a cache line, `vmovaps` faults. Emitting
`vmovaps` where the alignment is *proven* turns a broken hypothesis into a crash instead of a
slowdown nobody sees (and `cpu-lang test` names the pointer, see codegen.check_align).

The proof is syntactic, per function, on the variables (not the registers):

- a base: a parameter `a: ptr<T> align N` that the function never writes;
- an index: a variable whose every write is a constant (`xor i, i`, `mov i, 0`, `i = 0`) or a
  constant step (`add i, 16`, `i += 8`): it is always a multiple of the gcd of those constants;
- `[a + i*4 + 32]` is aligned on W (the vector width in bytes) if N >= W, i*4 is a multiple of
  W and so is the displacement.

Anything else (a call result, a pinned register, xchg...) leaves the move unaligned.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import gcd

from cpu_lang import exprs, isa
from cpu_lang import syntax as s

ALIGNED = {"vmovups": "vmovaps", "vmovupd": "vmovapd"}
_UNKNOWN = -1
_SWAPS = ("xchg", "xadd", "cmpxchg")  # write an operand other than the first


@dataclass(frozen=True)
class Facts:
    bases: dict[str, int]  # parameter -> its alignment (never written)
    multiples: dict[str, int]  # variable -> always a multiple of this (0: always 0)

    def why(self, mem: s.Mem, width: int) -> str | None:
        """A short proof that `mem` is aligned on `width` bytes, or None."""
        if mem.symbol is not None:
            return None
        base = [t.name for t in mem.terms if t.name in self.bases and t.scale == 1]
        if len(base) != 1 or self.bases[base[0]] < width:
            return None
        parts = [f"{base[0]} align {self.bases[base[0]]}"]
        rest = list(mem.terms)
        rest.remove(next(t for t in mem.terms if t.name == base[0]))
        for t in rest:
            if t.name is None:
                if t.disp % width:
                    return None
            elif (g := self.multiples.get(t.name)) is None or (t.scale * g) % width:
                return None
            else:
                parts.append(f"{t.name} multiple de {g}" if g else f"{t.name} = 0")
        return ", ".join(parts)


def facts(f: s.Function) -> Facts:
    written: set[str] = set()
    multiple: dict[str, int] = {}  # gcd of the constants written so far, or _UNKNOWN

    def write(name: str, value: int | None) -> None:
        written.add(name)
        old = multiple.get(name, 0)
        multiple[name] = _UNKNOWN if value is None or old == _UNKNOWN else gcd(old, value)

    pinned = {p.name for p in f.params}  # an index parameter: any value
    for st in exprs.walk(f.body):
        match st:
            case s.VarDecl(name=name, init=init, pin=pin, kind=kind):
                if pin is not None or exprs.type_of(kind) is None:
                    pinned.add(name)  # a named register: implicit writes (div, call) are not seen here
                if init is not None:
                    write(name, init.value if isinstance(init, s.Imm) else None)
            case s.Assign(target=s.Name(name), op=op, value=value):
                constant = value.value if isinstance(value, s.Imm) else None
                write(name, constant if op in ("", "+", "-") else None)
            case s.Instr(mnemonic=m, operands=ops):
                if m in _SWAPS:
                    for o in ops:
                        if isinstance(o, s.Name):
                            write(o.ident, None)
                    continue
                if not ops or not isinstance(ops[0], s.Name) or not isa.semantics(m).dest_written:
                    continue
                name, rest = ops[0].ident, ops[1:]
                if m == "xor" and rest == (ops[0],):
                    write(name, 0)
                elif m in ("add", "sub", "mov") and len(rest) == 1 and isinstance(rest[0], s.Imm):
                    write(name, rest[0].value)
                elif m in ("inc", "dec"):
                    write(name, 1)
                else:
                    write(name, None)
            case s.CallStmt():
                pass  # its result goes to a VarDecl / Assign, seen there
    bases = {p.name: p.align for p in f.params if p.align is not None and p.name not in written}
    multiples = {n: g for n, g in multiple.items() if g != _UNKNOWN and n not in pinned}
    return Facts(bases, multiples)
