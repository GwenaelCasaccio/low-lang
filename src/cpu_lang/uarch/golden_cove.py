"""Intel Golden Cove: the P-cores of Alder Lake (12th gen Core, e.g. i7-1260P).

Costs come first from uops.info measurements (`data/adl-p.json`, see
`uops_info.py`); this manual table is only the fallback for forms uops.info
does not cover.

Ports (uops.info numbering):
  p0 p1 p5 p6 p11 : integer ALU (p0/p6: branches, p1: imul)
  p0 p1           : vector FMA / multiply
  p1 p5           : vector FP add (2-cycle "fast adder")
  p5              : vector shuffles
  p2 p3 p10       : loads
  p7 p8           : store address      p4 p9 : store data

Load latencies: uops.info gives <= 5 cycles for `mov r64, m64`, and
`vfmadd231ps ymm, ymm, m256` memory->result <= 9 = 5 + 4 for vectors.
"""

from __future__ import annotations

from cpu_lang.uarch.model import CacheSpec, Cost, TlbSpec, Uarch, ports

ALU = ports("0156B")
NONE: tuple[frozenset[int], ...] = ()
_DIV = "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)"
_ROTATE = "rotation par cl : une par cycle (mesuré) ; 2 cycles depuis le compte, non modélisés"
_LOCK = "verrouillé: attend que tout ce qui précède soit fini (store buffer vidé), seul pendant 18 cycles (mesuré)"
_FENCE = "barrière: attend que tout ce qui précède soit fini, seule pendant 39 cycles (mesuré)"

GOLDEN_COVE = Uarch(
    key="golden_cove",
    name="Golden Cove",
    description="Intel Alder Lake P-core (Core 12e gén.)",
    port_count=12,
    issue_width=6,
    retire_width=8,
    rob_size=512,
    scheduler_size=200,
    load_ports=frozenset({2, 3, 10}),
    store_addr_ports=frozenset({7, 8}),
    store_data_ports=frozenset({4, 9}),
    branch_ports=frozenset({0, 6}),
    load_latency_gpr=5,
    load_latency_vec=5,
    vector_regs=16,
    avx512=False,  # disabled on Alder Lake client parts
    llvm_mcpu="alderlake",
    uops_data="adl-p.json",
    # i7-1260P. Latencies and bandwidths are approximations (Chips and Cheese, Intel):
    # the L3 is shared with the other cores, DRAM is LPDDR5/DDR4 depending on the laptop.
    # fill bandwidth: L2->L1 64 B/cycle at peak, 38 sustained (measured, bench --method tsc, data
    # in the L2: a sum of products reads 256 B in 6.6-7.5 cycles, a copy fills 128 B and writes
    # back 64 B in 4.5-5.1); L3->L2 ~20 B/cycle per core, DRAM->L3 ~7 B/cycle per core
    caches=(
        CacheSpec("L1", 48 * 1024, 12, 5, 38.0),
        CacheSpec("L2", 1280 * 1024, 10, 15, 20.0),
        # shared by the 12 cores; DRAM -> L3 for all: 4 P-cores summing 8 MiB each (32 MiB, beyond
        # the L3) take 24.3 cycles per 128 bytes, 21 bytes per cycle together (i7-1260P, LPDDR5)
        CacheSpec("L3", 18 * 1024 * 1024, 12, 60, 7.0, shared=12, shared_fill=21.0),
    ),
    dram_latency=400,
    fill_buffers=16,
    store_commit=6,  # store puis mfence : 45 cycles mesurés, 39 sans le store (i7-1260P)
    line_transfer=33,  # lock add on one cell, 2 P-cores: 107 cycles per operation, 4: 187 (i7-1260P)
    spawn_cycles=38_000,  # a scope of one spawn: 56 000 cycles, of two: 94 000 (i7-1260P, P-cores)
    join_cycles=18_000,
    futex_wait_cycles=550,  # examples/wait.cl: wait_passes, wake_alone (i7-1260P, P-core)
    futex_wake_cycles=376,
    wake_latency=5_100,  # ball: 5 500 cycles per pass, the wake included
    # cas loop (old = c[0] ; cas), i7-1260P: 2 P-cores 161 to 194 cycles, 4: 285 to 655 (noisy);
    # the line comes twice (load, then cas): 2 x (19 + 2 x 33) x 1.05 = 178, 4: 371
    smt=2,  # the core's two threads share ports, caches, buffers; a line does not move between them
    cas_retry=0.05,
    lock_herd=0.6,  # lock(m[0]) { c[0] += 1 }: 2 P-cores 88 to 122 cycles (104), 4: 498 to 677 (582)
    stores_wait_locked=True,  # store + lock xchg: 22.4 cycles, lock xchg alone 17.0 (i7-1260P)
    locked_reload=17,  # lock xadd then a load of its cell: 39 cycles a turn (36 simulated), cas + retry 33 (34)
    # data TLBs (Intel optimization manual, Chips and Cheese): 96-entry load DTLB for 4 KiB pages,
    # 32 for 2 MiB, 2048-entry STLB. Penalties are approximations, to calibrate (no PMU access).
    # walk and walkers fitted (bench --method tsc, i7-1260P): 65 536 random reads of 4 MiB of lines
    # spread over 8 192 pages (beyond the STLB), dependent 79.5 cycles each (80.9 simulated),
    # independent 9.88 (9.92): the walks overlap two at a time
    dtlb=TlbSpec(l1_4k=96, l1_2m=32, l1_ways=6, stlb=2048, stlb_ways=16, stlb_latency=7, walk_latency=20, walkers=2),
    # Front-end (Intel optimization manual, Chips and Cheese): uop cache 4K uops, 8 uops/cycle;
    # 6 legacy decoders fed by 32 aligned bytes/cycle; 144-entry uop queue; one taken branch
    # per cycle; taken branches execute on p6 only (p0 handles predicted not-taken ones).
    l1i=CacheSpec("L1i", 32 * 1024, 8, 0, 32.0),
    dsb_uops=4096,
    btb_entries=12 * 1024,
    dsb_width=8,
    # measured (idq.dsb_uops, idq.mite_uops, dsb2mite_switches.penalty_cycles, i7-1260P): a 64-byte
    # window of k blocks each ending in a taken jmp stays in the uop cache up to k = 5, not at 6
    # (also 6 one-instruction blocks: ways, not uops; 3 blocks of 12 uops: 6 ways of 6); then
    # about 7 cycles per switch to the decoders (vm.cl, run_switch: 1.8 cycles per iteration)
    dsb_window_ways=5,
    dsb_way_uops=6,
    dsb_switch_penalty=7,
    # measured (uops_executed.thread, uops_issued.any): n `add reg, 1` per turn, one alone is
    # executed, 2 of 8 and 3.8 of 16 too (about one per cycle); add reg, 2047 and beyond: never
    # folded (127 and 1000: in part, here folded)
    # a branch taken once every P turns of a loop (2 branches per turn): learned up to P = 24,
    # missed once per period from P = 32 (branch-misses); lengths searched to give the same bounds
    tage_histories=(4, 10, 22, 46),
    # measured (branch-misses, #555): one branch over a random array of n bytes, the array read
    # again and again; taken 50 %: 0.0004 mispredictions per pass at n = 4096, 0.010 at 8192, 0.37
    # at 16 384, 0.47 at 65 536; taken 10 %: 0.002, 0.044, 0.076, 0.136
    repeat_memory=8192,
    repeat_falloff=2.0,
    # measured (lsd.uops, idq.dsb_uops, #555): a branch over a random array read again and again,
    # its path rare in 1, 3, 10, 25 % of the turns (so changing in 2, 5.8, 18, 37.5 %): 77, 46,
    # 14, 0 % of the uops from the LSD, the rest from the uop cache
    lsd_relock=13.0,
    override_penalty=2,
    imm_fold_limit=1023,
    imm_fold_ports=frozenset({0, 1, 5, 6, 11}),
    # uops_dispatched.port_* (event 0xb2): some counters cover several ports
    # cpu_clk_unhalted.thread_p, idq.mite_uops, idq.dsb_uops, lsd.uops
    pmu_source_events=(0x3C, 0x479, 0x879, 0x1A8),
    hybrid_with=("gracemont",),
    next_page_prefetch=True,  # the P-cores of Alder Lake, next to its E-cores
    pmu_port_events=(
        ("p0", 0x01B2, frozenset({0})),
        ("p1", 0x02B2, frozenset({1})),
        ("p2 p3 p10", 0x04B2, frozenset({2, 3, 10})),
        ("p4 p9", 0x10B2, frozenset({4, 9})),
        ("p5 p11", 0x20B2, frozenset({5, 11})),
        ("p6", 0x40B2, frozenset({6})),
        ("p7 p8", 0x80B2, frozenset({7, 8})),
    ),
    decode_width=6,
    fetch_bytes=32,
    idq_size=144,
    lsd_uops=144,  # the LSD replays loops that fit in the IDQ
    # the uop cache follows one taken branch per cycle (measured: under 1 cycle each up to 32 taken
    # branches in a loop, 1.2 from 64 to 128, 1.8 at 256: the BTB levels, not modeled); from the
    # LSD, 2 per cycle, executed on p0 and p6 alike (uops_dispatched: 4.00 and 4.01 for 8 taken)
    taken_per_cycle=1,
    # the LSD replays direct calls too (lsd.uops equal to the uops issued: a loop calling f1, which
    # calls f0, up to 5 levels deep). It follows 2 taken branches inside a turn per cycle, the
    # back-edge besides: a call to a leaf, 3 taken branches and 6 uops, 1.01 cycles per turn; each
    # call level more, its call and its ret, 1 cycle more (2.02, 3.02 ...); 8 inner jcc taken 4.05
    lsd_taken_per_cycle=2,
    # jmps, one per 64-byte window, all from the LSD: 2, 4, 6, 8, 12 and 16 in a turn, 1.00, 1.73,
    # 2.33, 3.00, 4.51 and 6.00 cycles: 3 taken per cycle, the back-edge among them
    lsd_jumps_per_cycle=3,
    # the same chains with `sub rsp, 8` / `add rsp, 8` around each call: no slower than without
    # (2.02, 3.02 ... cycles per iteration both ways): no sync cost measured (stack_sync_latency 0)
    # calibrated (calibrate's mispredict probe, bench --method tsc, i7-1260P): a xorshift bit, 50 %
    # mispredicted, 16.8-17.1 cycles per iteration measured: the simulation matches at 18
    mispredict_penalty=18,
    # measured (bench --method tsc, i7-1260P): store [rsp - 8] then load [rsp - 8] then imul,
    # 2.8-3.0 cycles per iteration, as the imul alone; through [rdi + r8*8], 6 (forwarding 5)
    memory_renaming=True,
    sources=("uops.info (ADL-P)", "Agner Fog, instruction tables", "Chips and Cheese, Golden Cove"),
    costs={
        # --- integer ---
        "mov:rr": Cost(NONE, 0, "move elimination (pas toujours réussie)"),
        "mov:ri": Cost(ALU, 1),
        "mov:rm": Cost(NONE, 0, "load pur"),
        "mov:mr": Cost(NONE, 0, "store pur"),
        "mov:mi": Cost(NONE, 0, "store pur"),
        "movzx": Cost(NONE, 0),
        "movsx": Cost(ALU, 1),
        "movsxd": Cost(ALU, 1),
        "lea": Cost(ports("056"), 2, "lea base + index*scale: 2 cycles"),
        "add:ri": Cost(NONE, 0, "add immédiat: éliminé au renommage"),
        "sub:ri": Cost(NONE, 0, "sub immédiat: éliminé au renommage"),
        "add": Cost(ALU, 1),
        "sub": Cost(ALU, 1),
        "and": Cost(ALU, 1),
        "or": Cost(ALU, 1),
        "xor": Cost(ALU, 1),
        "adc": Cost(ports("06"), 1),
        "inc": Cost(ALU, 1),
        "dec": Cost(ALU, 1),
        "neg": Cost(ALU, 1),
        "not": Cost(ALU, 1),
        "cmp": Cost(ALU, 1),
        "test": Cost(ALU, 1),
        "imul": Cost(ports("1"), 3),
        "shl": Cost(ports("06"), 1),
        "shr": Cost(ports("06"), 1),
        "sar": Cost(ports("06"), 1),
        # by cl (uops.info's table here has the immediate forms only): measured on an i7-1260P, one
        # per cycle in a chain as side by side, 2 micro-operations; 2 cycles from the count
        "rol:rr": Cost((*ports("06"), *ports("06")), 1, _ROTATE),
        "ror:rr": Cost((*ports("06"), *ports("06")), 1, _ROTATE),
        "nop": Cost(NONE, 0),
        "ret": Cost(ports("6"), 1),
        "jmp": Cost(ports("6"), 1),
        # branches (a macro-fused cmp+jcc becomes a single p0/p6 uop, see lowering)
        **{j: Cost(ports("06"), 1) for j in ("jb", "jbe", "ja", "jae", "je", "jne", "jl", "jle", "jg", "jge")},
        # --- vector moves ---
        "vmovups:vv": Cost(NONE, 0, "move elimination"),
        "vmovaps:vv": Cost(NONE, 0, "move elimination"),
        "vmovdqu:vv": Cost(NONE, 0, "move elimination"),
        "vmovdqa:vv": Cost(NONE, 0, "move elimination"),
        "vmovss:mv": Cost(NONE, 0, "store pur"),
        "vmovsd:mv": Cost(NONE, 0, "store pur"),
        "vmovups": Cost(NONE, 0),
        "vmovaps": Cost(NONE, 0),
        "vmovupd": Cost(NONE, 0),
        "vmovapd": Cost(NONE, 0),
        "vmovdqu": Cost(NONE, 0),
        "vmovdqa": Cost(NONE, 0),
        "vbroadcastss:vm": Cost(NONE, 0, "broadcast fait par le port de load"),
        "vbroadcastsd:vm": Cost(NONE, 0, "broadcast fait par le port de load"),
        "vbroadcastss:vv": Cost(ports("5"), 3),
        "vzeroupper": Cost(NONE, 0),
        # --- vector arithmetic ---
        "vaddps": Cost(ports("15"), 2, "fast adder Golden Cove"),
        "vaddpd": Cost(ports("15"), 2, "fast adder Golden Cove"),
        "vsubps": Cost(ports("15"), 2, "fast adder Golden Cove"),
        "vsubpd": Cost(ports("15"), 2, "fast adder Golden Cove"),
        "vmulps": Cost(ports("01"), 4),
        "vmulpd": Cost(ports("01"), 4),
        "vandps": Cost(ports("015"), 1),
        "vorps": Cost(ports("015"), 1),
        "vxorps": Cost(ports("015"), 1),
        "vxorpd": Cost(ports("015"), 1),
        "vpand": Cost(ports("015"), 1),
        "vpor": Cost(ports("015"), 1),
        "vpxor": Cost(ports("015"), 1),
        "vpaddd": Cost(ports("015"), 1),
        "vpaddq": Cost(ports("015"), 1),
        "vpsubd": Cost(ports("015"), 1),
        "vpmulld": Cost(ports("01", "01"), 10),
        "vhaddps": Cost(ports("01", "5", "5"), 6),
        "vshufps": Cost(ports("15"), 1),
        "vpermilps": Cost(ports("15"), 1),
        "vextractf128": Cost(ports("5"), 3),
        "vextracti128": Cost(ports("5"), 3),
        **{f"vfmadd{v}{t}": Cost(ports("01"), 4) for v in ("132", "213", "231") for t in ("ps", "pd", "ss", "sd")},
        # --- division and conversions (not in the extracted uops.info data; Agner Fog, uops.info ADL-P).
        # The divider is not pipelined: its uop holds p0 for `busy` cycles (reciprocal
        # throughput), so that a second division waits for the first one.
        "div:32": Cost(ports("0"), 12, _DIV, slots=4, busy=6),
        "div:64": Cost(ports("0"), 15, _DIV, slots=4, busy=10),
        # idiv measured on an i7-1260P (bench --method tsc, dividend < 2^17): 12 and 14 cycles of
        # latency, not 13 and 18 (div and the throughputs: as in the table, within 1 %)
        "idiv:32": Cost(ports("0"), 12, _DIV, slots=4, busy=6),
        "idiv:64": Cost(ports("0"), 14, _DIV, slots=4, busy=10),
        # --- atomics, measured on an i7-1260P (core cycles, one cell in L1, no other core): an
        # independent lock add / xadd every 18 cycles, two cells 36 (never together), cmpxchg 19,
        # the old value of xadd 16 cycles after its operand; mfence 39 cycles. Younger loads of
        # other cells go on meanwhile (8 of them: still 18), integer work only in part (40 add: 25)
        "lock add": Cost(ports("0156B"), 11, _LOCK, serial=18),
        "lock xadd": Cost(ports("0156B"), 11, _LOCK, serial=18),
        "lock cmpxchg": Cost(ports("0156B"), 11, _LOCK, serial=19),
        # atomic_store seq_cst: lock xchg alone every 16.95 cycles; after a plain store 22.4 (the
        # store written once the xchg is over: stores_wait_locked)
        "lock xchg": Cost(ports("0156B"), 11, _LOCK, serial=17),
        # a spin-wait hint: a loop of pause, 164.7 cycles a turn (i7-1260P); nothing after it starts
        "pause": Cost(ports("0156B"), 1, "pause : rien ne démarre avant 165 cycles (mesuré)", serial=165),
        "mfence": Cost(ports("0156B"), 39, _FENCE, serial=39),  # done (retired) after the 39 cycles
        "cqo": Cost(ports("06"), 1),
        "cdq": Cost(ports("06"), 1),
        "vdivss": Cost(ports("0"), 11, _DIV, slots=1, busy=4),
        "vdivps:128": Cost(ports("0"), 11, _DIV, slots=1, busy=4),
        "vdivps:256": Cost(ports("0"), 11, _DIV, slots=1, busy=5),
        "vdivsd": Cost(ports("0"), 13, _DIV, slots=1, busy=4),
        "vdivpd:128": Cost(ports("0"), 13, _DIV, slots=1, busy=4),
        "vdivpd:256": Cost(ports("0"), 13, _DIV, slots=1, busy=8),
        "vcvtsi2ss": Cost(ports("01", "5"), 7, "entier -> flottant: fusionne dans src1"),
        "vcvtsi2sd": Cost(ports("01", "5"), 7, "entier -> flottant: fusionne dans src1"),
        "vcvttss2si": Cost(ports("01", "0"), 7),
        "vcvttsd2si": Cost(ports("01", "0"), 7),
        "vcvtss2sd": Cost(ports("01", "5"), 5),
        "vcvtsd2ss": Cost(ports("01", "5"), 5),
    },
)
