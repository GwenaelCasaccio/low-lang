"""Intel Gracemont: the E-cores of Alder Lake (CPUs 8-15 on an i7-1260P).

Measurements: uops.info "ADL-E" (`data/adl-e.json`): uops, throughput and
latencies, but no port information (the E-core has no per-port counters).
The execution uops are assigned to a unit class from the instruction (ALU,
branch, vector), and the number of ports of that class is deduced from the
measured throughput: `add` 0.25 -> 4 ALUs, `imul` 0.5 -> 2, `vaddps ymm`
(2 uops) 1.0 -> 2 vector ports, `vpand ymm` 0.67 -> 3.

Structure (Intel optimization manual, Chips and Cheese):
  - no uop cache: two clusters of 3 decoders; a cluster starts a new block
    after a taken branch, so straight-line code decodes at 3 per cycle; one
    aligned 32-byte window fetched per cycle (measured: a 6-instruction loop
    in one window 1.61 cycles per iteration, across two 2.00);
  - allocation 5 wide, retirement 8, ROB 256;
  - 128-bit vector units and load/store paths: a ymm operation is 2 uops,
    a ymm load or store 2 accesses;
  - 4 ALUs, 2 jump ports, 2 loads, 2 store addresses, 2 store data, 3 vector ports.

Hypotheses: no macro-fusion of cmp+jcc; scheduler size and mispredict
penalty are estimates; load latencies are uops.info upper bounds.
"""

from __future__ import annotations

from cpu_lang.uarch.model import CacheSpec, Cost, TlbSpec, Uarch

NONE: tuple[frozenset[int], ...] = ()  # eliminated at rename: no port

NAMES = (
    "alu0", "alu1", "alu2", "alu3",
    "jmp0", "jmp1",
    "ld0", "ld1",
    "sta0", "sta1",
    "std0", "std1",
    "v0", "v1", "v2",
)  # fmt: skip
ALU = (0, 1, 2, 3)
JUMP = (4, 5)
VECTOR = (12, 13, 14)
_DIV = "diviseur non pipeliné: occupe son port plusieurs cycles (table manuelle, approximation)"
_DIV_MEASURED = "diviseur non pipeliné: occupe son port plusieurs cycles (mesuré, petits opérandes)"
_ROTATE = "rotation par cl : une par cycle (mesuré) ; 2 cycles depuis le compte, non modélisés"
_LOCK = "verrouillé: attend que tout ce qui précède soit fini (store buffer vidé), seul pendant 18 cycles (mesuré)"
_FENCE = "barrière: attend que tout ce qui précède soit fini, seule pendant 16 cycles (mesuré)"

GRACEMONT = Uarch(
    key="gracemont",
    name="Gracemont",
    description="Intel Alder Lake E-core (Core 12e gén.)",
    port_count=len(NAMES),
    issue_width=5,
    retire_width=8,
    rob_size=256,
    scheduler_size=150,
    load_ports=frozenset({6, 7}),
    store_addr_ports=frozenset({8, 9}),
    store_data_ports=frozenset({10, 11}),
    branch_ports=frozenset(JUMP),
    load_latency_gpr=4,  # uops.info: mov r64, m64 address -> result <= 4
    load_latency_vec=9,  # uops.info: vmovups ymm, m256 address -> result <= 9 (two 128-bit loads)
    vector_regs=16,
    avx512=False,
    llvm_mcpu="gracemont",
    uops_data="adl-e.json",
    # L2 shared by a cluster of 4 E-cores; L3 shared with the P-cores (slower from the E-cores).
    caches=(
        CacheSpec("L1", 32 * 1024, 8, 4, 32.0),
        # the L2 of a cluster of 4 E-cores, and its link to the L3: 4 cores summing 2 MiB each from
        # the L3, 32.3 cycles per 128 bytes, 16 bytes per cycle together (i7-1260P)
        CacheSpec("L2", 2 * 1024 * 1024, 16, 17, 16.0, shared=4, shared_fill=16.0),
        # 8 MiB each from the DRAM: 48.9 cycles per 128 bytes at 4 cores, 10.5 bytes per cycle
        CacheSpec("L3", 18 * 1024 * 1024, 12, 75, 6.0, shared=12, shared_fill=10.5),
    ),
    dram_latency=450,
    # data TLBs (Intel, Chips and Cheese): 64-entry DTLB, 2048-entry 4-way STLB; approximations
    # walk and walkers fitted (bench --method tsc, i7-1260P): the same reads, dependent 199 cycles
    # each (197 simulated; 58 over 1 024 pages, within the STLB), independent 32.1 (30.6)
    dtlb=TlbSpec(l1_4k=64, l1_2m=32, l1_ways=4, stlb=2048, stlb_ways=4, stlb_latency=8, walk_latency=160, walkers=4),
    fill_buffers=12,
    store_commit=8,  # store puis mfence : 24 cycles mesurés, 16 sans le store (i7-1260P)
    line_transfer=25,  # lock add on one cell, 2 E-cores of a cluster: 82 cycles, 4: 176 (i7-1260P)
    spawn_cycles=58_000,  # a scope of one spawn: 87 000 cycles, of two: 145 000 (i7-1260P, E-cores)
    join_cycles=29_000,
    futex_wait_cycles=948,  # examples/wait.cl: wait_passes, wake_alone (i7-1260P, E-core)
    futex_wake_cycles=680,
    wake_latency=6_570,  # ball: 7 250 cycles per pass, the wake included
    cas_retry=0.1,  # cas loop: 2 E-cores 150 to 165 cycles (152 simulated), 4: 323 to 367 (359)
    lock_herd=0.37,  # lock(m[0]) { c[0] += 1 }: 2 E-cores 95 to 131 cycles (88), 4: 352 to 430 (371)
    l1i=CacheSpec("L1i", 64 * 1024, 8, 0, 32.0),
    dsb_uops=0,  # no uop cache
    btb_entries=5 * 1024,
    decode_width=3,  # per cluster
    decode_clusters=2,
    # a branch the fast predictor gets wrong and the TAGE right: delivery stops 2 cycles. Measured
    # (i7-1260P, a cmp [m], 0 / jne over one add, well predicted): 2.09 cycles always taken or never,
    # 2.59 alternating; the sw series (a[i] == 0 one time in 100 to 2) -1 to -9% with 2, -12 to -17% with 1
    override_penalty=2,
    fetch_bytes=32,
    idq_size=64,
    taken_per_cycle=1,
    # measured (perf stat, i7-1260P): f1 .. f5 each `sub rsp, 8; call; add rsp, 8; ret`, the loop
    # calling the deepest: 3, 5, 8, 12, 16, 20 cycles per iteration. With push / pop instead (the
    # stack engine's own), 3, 5, 7, 9, 11, 13: one per taken branch. Each sub or add after a call
    # or a ret waits a sync uop: 2 cycles per explicit write, 4 per level, the chain through rsp
    stack_sync_latency=1,
    mispredict_penalty=10,  # calibrated as on Golden Cove: 16.0 cycles measured, matched at 10
    memory_renaming=True,  # measured: the same probe at 4.96 cycles, the imul alone at 4.98
    memory_renaming_in_place=True,  # add [rsi], r10 repeated: 1.15 cycles (7.1 on Golden Cove)
    macro_fusion=False,
    datapath_bits=128,
    pmu_device="cpu_atom",
    ports_at_alloc=True,
    hybrid_with=("golden_cove",),  # the E-cores of Alder Lake, next to its P-cores
    # measured (bench --method tsc): a sum over 4 MiB (L3) costs what it does over 512 KiB (L2),
    # 1.36 cycles; weighted over 131 072 structs, 3.86 (24 bytes) and 3.77 (16 bytes), what it
    # costs in L1 (3.78, 3.87): the start of each page is not missed, the stream goes on into it
    next_page_prefetch=True,
    # the same loop: learned up to P = 44, missed from P = 48 (lengths searched to give the same bounds)
    tage_histories=(5, 15, 36, 88),
    # the same measure as Golden Cove's (#555); taken 50 %: 0.004 at n = 4096, 0.039 at 8192, 0.26 at
    # 16 384, 0.46 at 65 536; taken 10 %: 0.018, 0.029, 0.044, 0.082 (it forgets more slowly)
    repeat_memory=8192,
    repeat_falloff=1.0,
    port_names=NAMES,
    port_classes={"alu": ALU, "branch": JUMP, "vector": VECTOR},
    sources=("uops.info (ADL-E)", "Intel, optimization manual (E-core)", "Chips and Cheese, Gracemont"),
    costs={
        # fallback only, for forms uops.info does not cover
        # move elimination (#542), measured on an i7-1260P E-core: add + 2 chained mov r, r cost
        # the add alone (1.00 cycle), + 4 mov 1.50, + 6 mov 1.80: eliminated, not always
        "mov:rr": Cost(NONE, 0, "move elimination (pas toujours réussie)"),
        "lea": Cost((frozenset(ALU),), 1),
        "jmp": Cost((frozenset(JUMP),), 1),
        # by cl, measured on an i7-1260P: one per cycle, chained or not (so one port)
        "rol:rr": Cost((frozenset({ALU[0]}),), 1, _ROTATE),
        "ror:rr": Cost((frozenset({ALU[0]}),), 1, _ROTATE),
        "vmovss:mv": Cost((), 0, "store pur"),
        "vmovsd:mv": Cost((), 0, "store pur"),
        # division: the divider is not pipelined, its uop holds the port `busy` cycles. Measured
        # on an i7-1260P (bench --method tsc, dividend < 2^17, divisor 1 or 3): 32 and 64 bits
        # cost the same, 16 cycles of latency (15 signed) and one division every 9 cycles
        # (Agner Fog's 12 / 15 / 18 overestimated the throughput bound by a third)
        "div:32": Cost((frozenset({ALU[0]}),), 16, _DIV_MEASURED, slots=3, busy=9),
        "div:64": Cost((frozenset({ALU[0]}),), 16, _DIV_MEASURED, slots=3, busy=9),
        "idiv:32": Cost((frozenset({ALU[0]}),), 15, _DIV_MEASURED, slots=3, busy=9),
        "idiv:64": Cost((frozenset({ALU[0]}),), 15, _DIV_MEASURED, slots=3, busy=9),
        # atomics, measured on an i7-1260P E-core: lock add / xadd every 18 cycles (two cells: 36),
        # cmpxchg 19, mfence 16 (cheaper than on the P-core: 39)
        "lock add": Cost((frozenset(ALU),), 12, _LOCK, serial=18),
        "lock xadd": Cost((frozenset(ALU),), 12, _LOCK, serial=18),
        "lock cmpxchg": Cost((frozenset(ALU),), 12, _LOCK, serial=19),
        # atomic_store seq_cst: lock xchg every 19.7 cycles, 19.4 after a plain store (overlapped)
        "lock xchg": Cost((frozenset(ALU),), 12, _LOCK, serial=20),
        "pause": Cost((frozenset(ALU),), 1, "pause : rien ne démarre avant 62 cycles (mesuré)", serial=62),  # 61.75
        "mfence": Cost((frozenset(ALU),), 16, _FENCE, serial=16),
        "cqo": Cost((frozenset(ALU),), 1),
        "cdq": Cost((frozenset(ALU),), 1),
        **{d: Cost((frozenset({VECTOR[0]}),), 12, _DIV, slots=1, busy=5) for d in ("vdivss", "vdivps:128")},
        "vdivps:256": Cost((frozenset({VECTOR[0]}),), 12, _DIV, slots=2, busy=10),
        **{d: Cost((frozenset({VECTOR[0]}),), 14, _DIV, slots=1, busy=6) for d in ("vdivsd", "vdivpd:128")},
        "vdivpd:256": Cost((frozenset({VECTOR[0]}),), 14, _DIV, slots=2, busy=12),
        **{
            c: Cost((frozenset(VECTOR), frozenset(ALU)), 7)
            for c in ("vcvtsi2ss", "vcvtsi2sd", "vcvttss2si", "vcvttsd2si")
        },
        **{c: Cost((frozenset(VECTOR),), 4) for c in ("vcvtss2sd", "vcvtsd2ss")},
    },
)
