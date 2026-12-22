"""Arm Neoverse N2: the core of the aarch64 servers (Azure Cobalt 100, the GitHub arm64 runners).

Costs come from LLVM's scheduling model for the N2 (`llvm-mca -mcpu=neoverse-n2`, which follows
the Arm Neoverse N2 Software Optimization Guide): `cpu-lang sim --compare` checks them against it.

Ports (the SWOG's names):
  B0 B1          : branches
  S0 S1 M0 M1    : integer ALU (M0 M1: also multiply; M0: divide, transfers to the FP side)
  V0 V1          : FP / ASIMD (V0: divide, compare, conversions)
  L0 L1 L2       : loads (L0 L1: also store addresses)
  D0 D1          : store data

NEON (128 bits): the lanes are named in each operand (`fadd v16.4s, v17.4s, v18.4s`), costs
keyed `fadd.v` (any lanes) or `fdiv.4s`; a q load is 6 cycles, 7 with a register offset.

A load with a register offset (`ldr x9, [x19, x20, lsl #3]`) takes one more integer uop, as
does the base update of a pre/post-indexed access (`ldp x29, x30, [sp], #48`). No uop cache
entry is shared with fusion: LLVM models none (cmp + b.cc stay two instructions).
"""

from __future__ import annotations

from cpu_lang import isa
from cpu_lang.uarch.model import CacheSpec, Cost, TlbSpec, Uarch

B0, B1, S0, S1, M0, M1, V0, V1, L0, L1, L2, D0, D1 = range(13)
NAMES = ("B0", "B1", "S0", "S1", "M0", "M1", "V0", "V1", "L0", "L1", "L2", "D0", "D1")


def _on(*units: int) -> frozenset[int]:
    return frozenset(units)


INT = (_on(S0, S1, M0, M1),)
MUL = (_on(M0, M1),)
BRANCH = (_on(B0, B1),)
FP = (_on(V0, V1),)
_DIV = "diviseur non pipeliné (modèle LLVM du N2)"
_ATOMIC = "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)"
_NEON_2 = ("fadd", "fsub", "fmaxnm", "fminnm", "faddp", "fmaxnmp", "fminnmp", "movi", "mov", "dup")  # 2 cycles
_TRANSFER = "transfert entier -> flottant par M0 (modèle LLVM : occupe M0 3 cycles)"

NEOVERSE_N2 = Uarch(
    key="neoverse_n2",
    name="Neoverse N2",
    description="Arm Neoverse N2 (Azure Cobalt 100, runners arm64 de GitHub)",
    isa="aarch64",
    port_count=13,
    port_names=NAMES,
    issue_width=5,  # instructions (macro-ops) renamed per cycle
    retire_width=8,
    rob_size=160,
    scheduler_size=96,  # approximation: per-port queues in the real core
    load_ports=_on(L0, L1, L2),
    store_addr_ports=_on(L0, L1),
    store_data_ports=_on(D0, D1),
    branch_ports=_on(B0, B1),
    load_latency_gpr=4,
    load_latency_vec=6,
    vector_regs=32,
    avx512=False,
    llvm_mcpu="neoverse-n2",
    # Cobalt 100: 64 KiB L1D, 1 MiB L2 per core, a system level cache shared by the cores.
    # Latencies of the outer levels are approximations (Chips and Cheese, Arm).
    caches=(
        CacheSpec("L1", 64 * 1024, 4, 4, 64.0),
        CacheSpec("L2", 1024 * 1024, 8, 11, 32.0),
        CacheSpec("SLC", 32 * 1024 * 1024, 16, 55, 8.0, shared=64),  # shared; its bandwidth not measured
    ),
    dram_latency=350,
    fill_buffers=20,
    # 48-entry L1 DTLB (fully associative), 1536-entry L2 TLB (SWOG); penalties approximate
    dtlb=TlbSpec(l1_4k=48, l1_2m=48, l1_ways=48, stlb=1536, stlb_ways=6, stlb_latency=5, walk_latency=30),
    # Front-end: 64 KiB L1I, 1.5K-entry macro-op cache delivering 8 per cycle, 5 decoders,
    # one taken branch per cycle; no loop buffer; a misprediction costs about 11 cycles.
    l1i=CacheSpec("L1i", 64 * 1024, 4, 0, 32.0),
    dsb_uops=1536,
    btb_entries=8 * 1024,
    dsb_width=8,
    decode_width=5,
    fetch_bytes=32,
    idq_size=64,
    lsd_uops=0,
    taken_per_cycle=1,
    mispredict_penalty=11,
    macro_fusion=False,
    datapath_bits=128,
    pmu_device="armv8_pmuv3_0",
    line_transfer=10,  # ldaddal on one cell, 4 cores: 90 cycles per operation, so 4 x (13 + 10) (CI)
    cas_retry=0.4,  # cas loop, 4 cores: 293 cycles (CI), 4 x (13 + 2 x 10) x 2.2 = 290; one point only
    lock_herd=0.5,  # estimation, between the two x86 cores: examples/locks.cl measures it on the CI
    port_classes={"alu": (S0, S1, M0, M1)},
    sources=("LLVM, modèle d'ordonnancement Neoverse N2", "Arm Neoverse N2 Software Optimization Guide"),
    costs={
        # --- integer: the computation part; loads, stores and base updates come from the lowering ---
        **{
            m: Cost(INT, 1)
            for m in (
                "mov",
                "movz",
                "movn",
                "movk",
                "add",
                "sub",
                "adds",  # the flags too: r, o = add_overflow(a, b)
                "subs",
                "and",
                "orr",
                "eor",
                "lsl",
                "lsr",
                "asr",
                "ror",
                "cmp",
                "tst",
                "cset",
                "csel",
                "uxtb",
                "uxth",
                "ubfx",  # a bit field: (x >> k) & (2^n - 1)
                "sxtb",
                "sxth",
                "sxtw",
                "adrp",
                "rbit",
                "rev",
                "clz",
            )
        },
        "mul": Cost(MUL, 2),
        "madd": Cost(MUL, 2),
        "msub": Cost(MUL, 2),
        "umulh": Cost(MUL, 3),
        "smull": Cost(MUL, 2),  # 32 x 32 -> 64 bits: mul_overflow on i32 / u32
        "umull": Cost(MUL, 2),
        "smulh": Cost(MUL, 3),
        "udiv": Cost((_on(M0),), 20, _DIV, busy=20),
        "sdiv": Cost((_on(M0),), 20, _DIV, busy=20),
        # --- control ---
        "b": Cost(BRANCH, 1),
        **{f"b.{c}": Cost(BRANCH, 1) for c in isa.A64_CONDITIONS},
        "br": Cost(BRANCH, 1),
        "cbz": Cost(BRANCH, 1),
        "cbnz": Cost(BRANCH, 1),
        "ret": Cost(BRANCH, 1),
        "brk": Cost(BRANCH, 1),  # the overflow(check) trap: never reached while nothing overflows
        # atomics (LSE, acquire + release: seq_cst), measured on the CI's N2 (examples/atomics.cl):
        # ldaddal on one cell 12.97 cycles per iteration, the old value back 12.98; dmb ish after
        # a store 11.98. Two cells: 19.96, not 26: the N2 overlaps atomics on different lines in
        # part, which this model (one at a time) does not
        "ldaddal": Cost((_on(L0, L1, L2),), 9, _ATOMIC, serial=13),
        "casal": Cost((_on(L0, L1, L2),), 9, _ATOMIC, serial=13),
        # the weaker orders (ldadd relaxed, ldadda acquire, ldaddl release; cas, casa, casl): not
        # measured yet, the cost of ldaddal / casal (examples/atomics.cl measures them on the CI)
        **{m: Cost((_on(L0, L1, L2),), 9, _ATOMIC, serial=13) for m in ("ldadd", "ldadda", "ldaddl")},
        **{m: Cost((_on(L0, L1, L2),), 9, _ATOMIC, serial=13) for m in ("cas", "casa", "casl")},
        # swp (atomic_swap): not measured yet, the cost of ldaddal (examples/atomics.cl, swapped)
        **{m: Cost((_on(L0, L1, L2),), 9, _ATOMIC, serial=13) for m in ("swp", "swpa", "swpl", "swpal")},
        "yield": Cost(INT, 1, "yield : un indice pour le cœur, presque une nop (estimation)"),
        "dmb": Cost(INT, 12, "barrière: attend que tout ce qui précède soit fini (mesuré : 12 cycles)", serial=12),
        "bl": Cost((*BRANCH, *INT), 1, "branchement + écriture de x30"),
        "blr": Cost((*BRANCH, *INT), 1, "branchement + écriture de x30"),
        # --- floating point (scalar) ---
        "fmov:vv": Cost(FP, 2),
        "fmov:vr": Cost((_on(M0),), 3, _TRANSFER, busy=3),
        # LLVM: M0 held 3 cycles; Arm's guide: V1, 2 cycles, pipelined. Measured on the CI's N2
        # (search.cl): find 2.09, first_other 2.39 cycles per test; LLVM gives 3.00, this 1.99 / 2.41
        "fmov:rv": Cost((_on(V1),), 2, "transfert flottant -> entier par V1 (guide d'Arm ; LLVM : M0 3 cycles)"),
        "fadd": Cost(FP, 2),
        "fsub": Cost(FP, 2),
        "fmaxnm": Cost(FP, 2),
        "fcsel": Cost(FP, 2, "choix selon les drapeaux (guide d'Arm)"),
        "fminnm": Cost(FP, 2),
        "fmul": Cost(FP, 3),
        "fdiv:32": Cost((_on(V0),), 10, _DIV, busy=10),
        "fdiv:64": Cost((_on(V0),), 15, _DIV, busy=15),
        # #631, guide d'optimisation du N2 : racine sur V0 non pipelinée, arrondis et fmadd sur V0 / V1
        "fsqrt:32": Cost((_on(V0),), 9, _DIV, busy=9),
        "fsqrt:64": Cost((_on(V0),), 16, _DIV, busy=16),
        **{m: Cost(FP, 3, "arrondi à un entier (guide d'Arm)") for m in ("frintm", "frintp", "frintn", "frintz")},
        "fmadd": Cost(FP, 4, "multiplication-addition fusionnée"),
        "fcmp": Cost((_on(V0),), 2),
        "scvtf": Cost((_on(M0),), 3, _TRANSFER, busy=3),
        "ucvtf": Cost((_on(M0),), 3, _TRANSFER, busy=3),
        "fcvtzs": Cost(FP, 3),
        "fcvtzu": Cost(FP, 3),
        "fcvt": Cost((_on(V0),), 3),
        # --- NEON: 128-bit vectors (`fadd.v`: any lanes; `fdiv.4s`: four f32) ---
        **{f"{m}.v": Cost(FP, 2) for m in _NEON_2},
        "fmul.v": Cost(FP, 3),
        "fmla.v": Cost(FP, 4, "multiplication-addition fusionnée : lit son accumulateur"),
        "mul.v": Cost((_on(V0),), 4, "produit entier : V0 seulement"),
        "mla.v": Cost((_on(V0),), 4, "produit entier accumulé : V0 seulement"),
        "fmaxnmv.v": Cost(FP, 4, "réduction des 4 lanes"),
        "fminnmv.v": Cost(FP, 4, "réduction des 4 lanes"),
        "dup.v:vr": Cost((_on(M0),), 3, _TRANSFER, busy=3),
        **{f"{m}.v": Cost(FP, 2) for m in ("cmeq", "fcmeq", "fcmgt", "fcmge", "mvn", "and", "orr")},  # masks
        # integer lanes (a reduction): llvm-mca, neoverse-n2
        **{
            f"{m}.v": Cost(FP, 2)
            for m in (
                "add",
                "sub",
                "eor",
                "uaddw",
                "uaddw2",
                "saddw",
                "saddw2",
                "addp",
                "smax",
                "umax",
                "smin",
                "umin",
                "cmgt",
                "cmhi",
                "cmge",
                "cmhs",
                "bit",
                "umov",
                "uxtl",
            )
        },
        **{
            f"{m}.4s": Cost((_on(V1),), 2, "réduction des 4 lanes entières : V1 seulement")
            for m in ("addv", "smaxv", "umaxv", "sminv", "uminv")
        },
        "ushr.v": Cost((_on(V1),), 2, "décalage à droite de chaque lane : V1 seulement (guide d'Arm)"),
        "shl.v": Cost((_on(V1),), 2, "décalage à gauche de chaque lane : V1 seulement (guide d'Arm)"),
        "shrn.v": Cost((_on(V1),), 2, "décalage à droite et rétrécissement : V1 seulement"),
        # popcount(x): fmov d, x; cnt v.8b (bits set per byte); addv b, v.8b (the bytes added); fmov w, s
        "ext.v": Cost(FP, 2, "octets de deux registres à la suite"),
        "pmull.v": Cost((_on(V0),), 2, "produit sans retenue : V0 seulement (guide d'Arm, LLVM)"),
        "tbl.v": Cost(FP, 2, "table d'un registre (guide d'Arm)"),
        "udot.v": Cost(FP, 3, "4 produits d'octets ajoutés à chaque lane : lit son accumulateur (guide d'Arm)"),
        "cnt.v": Cost(FP, 2, "bits à 1 de chaque octet (modèle LLVM, non mesuré)"),
        "addv.v": Cost((_on(V0, V1), _on(V0, V1)), 4, "somme des lanes : 2 uops (modèle LLVM, non mesuré)"),
        "fdiv.4s": Cost((_on(V0),), 10, _DIV, busy=10),
        "fdiv.2d": Cost((_on(V0),), 15, _DIV, busy=15),
        "fsqrt.4s": Cost((_on(V0),), 11, _DIV, busy=11),
        "fsqrt.2d": Cost((_on(V0),), 16, _DIV, busy=16),
        **{
            f"{m}.v": Cost(FP, 3, "arrondi de chaque lane (guide d'Arm)")
            for m in ("frintm", "frintp", "frintn", "frintz")
        },
    },
)
