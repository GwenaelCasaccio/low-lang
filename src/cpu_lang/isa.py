"""Architectural semantics of instructions: which operands are read and written.

Costs (uops, ports, latencies) are not here: they depend on the microarchitecture
and live in `cpu_lang.uarch`.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Semantics:
    arity: tuple[int, ...]
    dest_written: bool = True  # operand 0 is written
    dest_read: bool = False  # operand 0 is also an input
    writes_flags: bool = False
    reads_flags: bool = False
    zero_idiom: bool = False  # `xor r, r` style: result independent of the inputs
    ones_idiom: bool = False  # `vpcmpeqd r, r, r`: every bit set whatever r held, but a uop executes
    fuses_with_jcc: bool = False  # macro-fusion candidate (cmp/test/add/sub/and/inc/dec)
    address_only: bool = False  # memory operand is an address, not an access (lea)
    branch: bool = False
    known: bool = True
    implicit_reads: tuple[str, ...] = ()  # canonical registers read without being named (div: rdx:rax)
    implicit_writes: tuple[str, ...] = ()
    src_written: bool = False  # operand 1 is also written (xadd: the old value)


def _sem(**kw: object) -> Semantics:
    return Semantics(**kw)  # type: ignore[arg-type]


_MOVE = _sem(arity=(2,))
_ALU_RMW = _sem(arity=(2,), dest_read=True, writes_flags=True)
_AVX3 = _sem(arity=(3,))  # non-destructive VEX 3-operand form
_FMA = _sem(arity=(3,), dest_read=True)

JCC = frozenset(
    {
        "jo",
        "jno",
        "jb",
        "jnae",
        "jc",
        "jae",
        "jnb",
        "jnc",
        "je",
        "jz",
        "jne",
        "jnz",
        "jbe",
        "jna",
        "ja",
        "jnbe",
        "js",
        "jns",
        "jp",
        "jpe",
        "jnp",
        "jpo",
        "jl",
        "jnge",
        "jge",
        "jnl",
        "jle",
        "jng",
        "jg",
        "jnle",
    }
)

TABLE: dict[str, Semantics] = {
    # --- integer ---
    "mov": _MOVE,
    "movzx": _MOVE,
    "movsx": _MOVE,
    "movsxd": _MOVE,
    "lea": _sem(arity=(2,), address_only=True),
    "add": _sem(arity=(2,), dest_read=True, writes_flags=True, fuses_with_jcc=True),
    "sub": _sem(arity=(2,), dest_read=True, writes_flags=True, fuses_with_jcc=True, zero_idiom=True),
    "and": _sem(arity=(2,), dest_read=True, writes_flags=True, fuses_with_jcc=True),
    "or": _ALU_RMW,
    "xor": _sem(arity=(2,), dest_read=True, writes_flags=True, zero_idiom=True),
    "adc": _sem(arity=(2,), dest_read=True, writes_flags=True, reads_flags=True),
    "inc": _sem(arity=(1,), dest_read=True, writes_flags=True, fuses_with_jcc=True),
    "dec": _sem(arity=(1,), dest_read=True, writes_flags=True, fuses_with_jcc=True),
    "neg": _sem(arity=(1,), dest_read=True, writes_flags=True),
    "not": _sem(arity=(1,), dest_read=True),
    "imul": _sem(arity=(2,), dest_read=True, writes_flags=True),
    "popcnt": _sem(arity=(2,), writes_flags=True),
    "tzcnt": _sem(arity=(2,), writes_flags=True),  # index of the lowest set bit (64 when none)
    # div r: rdx:rax / r -> quotient in rax, remainder in rdx (the operand is only read)
    **{
        d: _sem(
            arity=(1,),
            dest_written=False,
            dest_read=True,
            writes_flags=True,
            implicit_reads=("rax", "rdx"),
            implicit_writes=("rax", "rdx"),
        )
        for d in ("div", "idiv")
    },
    # mul r: rdx:rax = rax * r (unsigned, 128 bits); the language writes it for mulhi(a, b)
    "mul": _sem(
        arity=(1,),
        dest_written=False,
        dest_read=True,
        writes_flags=True,
        implicit_reads=("rax",),
        implicit_writes=("rax", "rdx"),
    ),
    "cqo": _sem(arity=(0,), dest_written=False, implicit_reads=("rax",), implicit_writes=("rdx",)),
    "cdq": _sem(arity=(0,), dest_written=False, implicit_reads=("rax",), implicit_writes=("rdx",)),
    "shl": _ALU_RMW,
    "shr": _ALU_RMW,
    "sar": _ALU_RMW,
    "rol": _ALU_RMW,  # rotations: hashes (rol h, 5), byte order
    "ror": _ALU_RMW,
    "sbb": _sem(arity=(2,), dest_read=True, writes_flags=True, reads_flags=True),
    "bswap": _sem(arity=(1,), dest_read=True),  # byte order reversed (big-endian data)
    "lzcnt": _sem(arity=(2,), writes_flags=True),  # leading zeros (64 when 0): log2, normalisation
    # bsf / bsr: destination unchanged when the source is 0, so also read (a dependency on it)
    "bsf": _sem(arity=(2,), dest_read=True, writes_flags=True),
    "bsr": _sem(arity=(2,), dest_read=True, writes_flags=True),
    "bt": _sem(arity=(2,), dest_written=False, dest_read=True, writes_flags=True),  # CF = bit
    # BMI1 / BMI2 (Alder Lake: both cores): bit fields without a chain of and / shift / not
    "andn": _sem(arity=(3,), writes_flags=True),  # d = ~a & b
    "blsr": _sem(arity=(2,), writes_flags=True),  # lowest set bit cleared: x & (x - 1)
    "blsi": _sem(arity=(2,), writes_flags=True),  # lowest set bit alone: x & -x
    "blsmsk": _sem(arity=(2,), writes_flags=True),  # up to the lowest set bit: x ^ (x - 1)
    "bzhi": _sem(arity=(3,), writes_flags=True),  # bits from index n up cleared
    "pdep": _sem(arity=(3,)),  # bits of a deposited where the mask has ones
    "pext": _sem(arity=(3,)),  # bits of a under the mask, packed
    "shlx": _sem(arity=(3,)),  # shifts by any register (not only cl), no flags: no dependency on them
    "shrx": _sem(arity=(3,)),
    "sarx": _sem(arity=(3,)),
    "rorx": _sem(arity=(3,)),  # rotation by an immediate into another register, no flags
    "prefetcht0": _sem(arity=(1,), dest_written=False),  # a line brought into L1 (no register written)
    "prefetcht1": _sem(arity=(1,), dest_written=False),  # ... into L2
    "prefetcht2": _sem(arity=(1,), dest_written=False),
    "prefetchnta": _sem(arity=(1,), dest_written=False),  # ... without polluting the caches (streaming)
    "pause": _sem(arity=(0,), dest_written=False),  # a spin-wait loop: yields to the other thread
    "ud2": _sem(arity=(0,), dest_written=False),  # the trap of overflow(check): SIGILL
    # atomics (the lock prefix: the cache line held, the store buffer drained, a full barrier)
    "lock add": _sem(arity=(2,), dest_read=True, writes_flags=True),
    "lock xadd": _sem(arity=(2,), dest_read=True, writes_flags=True, src_written=True),  # src = old value
    "lock cmpxchg": _sem(
        arity=(2,), dest_read=True, writes_flags=True, implicit_reads=("rax",), implicit_writes=("rax",)
    ),
    # atomic_store(c[i], v) seq_cst: xchg with memory is locked even without the prefix (written)
    "lock xchg": _sem(arity=(2,), dest_read=True, src_written=True),  # src = old value
    "mfence": _sem(arity=(0,), dest_written=False),
    "cmp": _sem(arity=(2,), dest_written=False, dest_read=True, writes_flags=True, fuses_with_jcc=True),
    "test": _sem(arity=(2,), dest_written=False, dest_read=True, writes_flags=True, fuses_with_jcc=True),
    "nop": _sem(arity=(0,), dest_written=False),
    "ret": _sem(arity=(0,), dest_written=False, branch=True),
    "call": _sem(arity=(1,), dest_written=False, branch=True),
    # Linux: the number in rax, the arguments in rdi, rsi, rdx, r10, r8, r9 (IrInstr.reads: those
    # the call passes); rcx (the return address) and r11 (the flags) lost
    "syscall": _sem(arity=(0,), dest_written=False, implicit_reads=("rax",), implicit_writes=("rax", "rcx", "r11")),
    "push": _sem(arity=(1,), dest_written=False),
    "pop": _sem(arity=(1,)),
    "jmp": _sem(arity=(1,), dest_written=False, branch=True),
    # --- vector moves ---
    "vmovups": _MOVE,
    "vmovaps": _MOVE,
    "vmovupd": _MOVE,
    "vmovapd": _MOVE,
    "vmovdqu": _MOVE,
    "vmovdqa": _MOVE,
    "vmovss": _MOVE,  # load form only: m32 -> xmm (the 3-register form merges)
    "vmovsd": _MOVE,
    "vmovshdup": _MOVE,
    "vmovsldup": _MOVE,
    "vbroadcastss": _MOVE,
    "vbroadcastsd": _MOVE,
    "vzeroupper": _sem(arity=(0,), dest_written=False),
    # --- vector arithmetic ---
    "vaddps": _AVX3,
    "vaddpd": _AVX3,
    "vsubps": _AVX3,
    "vsubpd": _AVX3,
    "vmulps": _AVX3,
    "vmulpd": _AVX3,
    "vandps": _AVX3,
    "vorps": _AVX3,
    "vpand": _AVX3,
    "vpor": _AVX3,
    "vpaddd": _AVX3,
    "vpcmpgtd": _AVX3,
    "vpcmpeqd": _sem(arity=(3,), ones_idiom=True),  # lane > lane (signed): all ones / zeros (masks of tail = mask)
    "vpcmpgtq": _AVX3,
    "vpcmpeqb": _sem(arity=(3,), ones_idiom=True),  # byte == byte: 0xff / 0x00 (32 lanes in a ymm)
    "vpcmpgtb": _AVX3,  # byte > byte (signed)
    "vpcmpeqq": _AVX3,
    "vpaddb": _AVX3,
    "vpsubb": _AVX3,
    "vpminub": _AVX3,  # unsigned byte minimum: a zero byte search (vpminub then vpcmpeqb with 0)
    "vpmaxub": _AVX3,
    "vpandn": _AVX3,  # ~a & b
    "vandnps": _AVX3,
    "vpshufb": _AVX3,  # a byte table lookup per lane (16 entries): classification, nibble counts
    "vpalignr": _sem(arity=(4,)),  # per 128-bit lane, a above b, shifted right by an immediate: 16 bytes of both
    "vpclmulqdq": _sem(arity=(4,)),  # product without carries of two qwords (the immediate picks them): prefix xor
    "vpsadbw": _AVX3,  # sums of |a - b| over 8 bytes: byte sums (with b = 0)
    **{f"vp{op}{t}": _AVX3 for op in ("sll", "srl") for t in ("d", "q")},  # by an immediate (or xmm)
    "vpsrad": _AVX3,
    "vptest": _sem(arity=(2,), dest_written=False, dest_read=True, writes_flags=True),  # ZF: a & b == 0
    "vpblendvb": _sem(arity=(4,)),  # per byte: the mask's top bit picks a or b
    "vblendvps": _sem(arity=(4,)),
    "vblendvpd": _sem(arity=(4,)),
    "vsqrtps": _MOVE,
    "vsqrtpd": _MOVE,
    "vsqrtss": _AVX3,
    "vsqrtsd": _AVX3,
    "vroundps": _sem(arity=(3,)),  # rounding mode as immediate (floor 9, ceil 10, trunc 11)
    "vroundpd": _sem(arity=(3,)),
    "vroundss": _sem(arity=(4,)),  # #631: a, its upper lanes from b, the mode as immediate
    "vroundsd": _sem(arity=(4,)),
    "vcvtdq2ps": _MOVE,  # i32 lanes -> f32
    "vcvttps2dq": _MOVE,  # f32 lanes -> i32 (truncated)
    "vinsertf128": _sem(arity=(4,)),
    "vinserti128": _sem(arity=(4,)),
    "vperm2f128": _sem(arity=(4,)),
    "vpermps": _AVX3,  # any lane from any lane (index vector first)
    "vpermd": _AVX3,
    "vpbroadcastb": _MOVE,
    "vpbroadcastd": _MOVE,
    "vpbroadcastq": _MOVE,
    "vmaskmovps": _AVX3,  # load: dest, mask, [m]; store: [m], mask, src (lanes off: untouched)
    "vmaskmovpd": _AVX3,
    "vpaddq": _AVX3,
    "vpsubd": _AVX3,
    "vpsubq": _AVX3,
    "vpshufd": _sem(arity=(3,)),
    "vmovd": _MOVE,
    "vmovq": _MOVE,
    "vpmulld": _AVX3,
    "vxorps": _sem(arity=(3,), zero_idiom=True),
    "vxorpd": _sem(arity=(3,), zero_idiom=True),
    "vpxor": _sem(arity=(3,), zero_idiom=True),
    "vhaddps": _AVX3,
    **{f"v{op}{t}": _AVX3 for op in ("add", "sub", "mul", "div") for t in ("ss", "sd")},  # upper lanes from src1
    "vdivps": _AVX3,
    "vdivpd": _AVX3,
    # conversions: int -> float merges into src1 (vxorps it first), float -> int truncates
    "vcvtsi2ss": _AVX3,
    "vcvtsi2sd": _AVX3,
    "vcvtss2sd": _AVX3,
    "vcvtsd2ss": _AVX3,
    "vcvttss2si": _MOVE,
    "vcvttsd2si": _MOVE,
    **{f"v{op}{t}": _AVX3 for op in ("max", "min") for t in ("ps", "pd", "ss", "sd")},
    # compare two floats into the flags as an unsigned comparison would (jb, ja, je); unordered (NaN): ZF=PF=CF=1
    **{f"vucomis{t}": _sem(arity=(2,), dest_written=False, dest_read=True, writes_flags=True) for t in ("s", "d")},
    "vmovhlps": _AVX3,
    **{f"vcmp{t}": _sem(arity=(4,)) for t in ("ps", "pd", "ss", "sd")},  # predicate as immediate
    "vmovmskps": _MOVE,  # sign bit of each lane -> bits of a general register
    "vmovmskpd": _MOVE,
    "vpmovmskb": _MOVE,  # top bit of each byte -> 32 bits of a general register
    "vunpckhps": _AVX3,
    "vunpckhpd": _AVX3,
    "vshufps": _sem(arity=(4,)),
    "vpermilps": _sem(arity=(3,)),
    "vextractf128": _sem(arity=(3,)),
    "vextracti128": _sem(arity=(3,)),
    **{f"vfmadd{v}{t}": _FMA for v in ("132", "213", "231") for t in ("ps", "pd", "ss", "sd")},
    **{j: _sem(arity=(1,), dest_written=False, reads_flags=True, branch=True) for j in JCC},
}

CONDITIONS = [j[1:] for j in JCC]
TABLE |= {f"set{c}": _sem(arity=(1,), reads_flags=True) for c in CONDITIONS}
TABLE |= {f"cmov{c}": _sem(arity=(2,), dest_read=True, reads_flags=True) for c in CONDITIONS}

# Written by hand, they write their first operand only and read the others (both targets): what
# fields.py and the variables kept in memory need to know. Any other may write several.
ONE_RESULT = frozenset(
    {"vpcmpeqb", "vpmovmskb", "vmovd", "tzcnt", "cmeq", "cmhs", "shrn", "fmov", "rbit", "clz", "rev"}
)

STACK = frozenset({"push", "pop", "call", "ret"})  # implicit rsp-relative memory access
# aarch64: b.cc reads the flags (NZCV) of the last cmp / tst / fcmp
A64_CONDITIONS = ("eq", "ne", "lo", "hs", "ls", "hi", "lt", "ge", "le", "gt", "mi", "pl", "vs", "vc")
JCC_A64 = frozenset(f"b.{c}" for c in A64_CONDITIONS)
CBZ_A64 = frozenset({"cbz", "cbnz"})  # cbz x9, label: jumps when x9 == 0 (no flags); the label is operand 0
BRANCHES = JCC | JCC_A64 | CBZ_A64  # conditional jumps, either instruction set
JUMPS = frozenset({"jmp", "b"})  # unconditional, to a label
CALLS = frozenset({"call", "bl", "blr"})
SYSCALLS = frozenset({"syscall", "svc"})  # the kernel: its code is not known
CONTROL = BRANCHES | JUMPS | CALLS | {"ret", "br"}  # br: aarch64's jump through a register (a match)

UNKNOWN = Semantics(arity=(), dest_read=True, known=False)


# aarch64, instructions written in a program (aarch64._RAW): they set their first operand without reading
# it. Not `bit` nor `udot`, which read it; `and` has three operands here, two on x86.
WRITES_FIRST = frozenset({"cmeq", "cmgt", "cmge", "cmhi", "cmhs", "fcmeq", "fcmgt", "fcmge", "mvn", "and", "orr",
                          "shrn", "ushr", "shl", "fmov", "umov", "rbit", "clz", "rev", "cnt", "tbl", "ext", "pmull",
                          "addp", "uaddw", "uaddw2", "saddw", "saddw2",
                          *(f"{s}{m}{v}" for s in "su" for m in ("max", "min") for v in ("", "v"))})  # fmt: skip


def writes_first(mnemonic: str, operands: int) -> bool:
    """Whether this aarch64 instruction sets its first operand whole, whatever it held."""
    return mnemonic in WRITES_FIRST and (mnemonic != "and" or operands == 3)


def semantics(mnemonic: str) -> Semantics:
    return TABLE.get(mnemonic, UNKNOWN)
