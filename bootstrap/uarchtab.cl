// bootstrap/uarchtab.cl : les tables manuelles des modèles de microarchitecture (#947).
//
// FICHIER GÉNÉRÉ par `python -m cpu_lang.uarchtab --write` depuis les objets Uarch de
// src/cpu_lang/uarch/golden_cove.py, gracemont.py et neoverse_n2.py : ne pas le modifier à la main
// tant qu'ils existent (tests/test_bootstrap_uarch.py vérifie qu'il est à jour). Après le retrait
// du compilateur Python (#263), ce fichier devient la source de vérité, modifié à la main, et le
// générateur est retiré.
//
// Pour chaque dataclass de model.py, une fonction écrit les champs qui ont une valeur par défaut
// (ut_cache_defaults...) ; chaque cœur écrit ensuite ce qui en diffère, ses coûts dans une
// fonction à part, par clé triée. Les coûts mesurés (uops.info) n'y sont pas : ils sont lus au
// démarrage dans les fichiers JSON. Un ensemble de ports est un masque (port p : bit p).

import std.array
import uarch

fn ut_cache_defaults(m: ptr<UaModel>, c: ptr<UaCache>) {
    c[0].name = 0
    c[0].size = 0
    c[0].ways = 0
    c[0].latency = 0
    c[0].fill_bytes_per_cycle = 0
    c[0].shared = 1
    c[0].shared_fill = 0x0  // 0.0
}

fn ut_tlb_defaults(m: ptr<UaModel>, t: ptr<UaTlb>) {
    t[0].l1_4k = 0
    t[0].l1_2m = 0
    t[0].l1_ways = 0
    t[0].stlb = 0
    t[0].stlb_ways = 0
    t[0].stlb_latency = 0
    t[0].walk_latency = 0
    t[0].walkers = 4
}

fn ut_cost_defaults(m: ptr<UaModel>, k: ptr<UaCost>) {
    vec_init(u64, &k[0].ports)
    k[0].latency = 0
    k[0].note = ua_text(m, "")
    k[0].has_slots = 0
    k[0].slots = 0
    k[0].source = ua_text(m, "table")
    k[0].form = ua_text(m, "")
    k[0].busy = 1
    k[0].serial = 0
}

fn ut_uarch_defaults(m: ptr<UaModel>, u: ptr<Uarch>) {
    u[0].key = 0
    u[0].name = 0
    u[0].description = 0
    u[0].port_count = 0
    u[0].issue_width = 0
    u[0].retire_width = 0
    u[0].rob_size = 0
    u[0].scheduler_size = 0
    u[0].load_ports = 0
    u[0].store_addr_ports = 0
    u[0].store_data_ports = 0
    u[0].branch_ports = 0
    u[0].load_latency_gpr = 0
    u[0].load_latency_vec = 0
    u[0].vector_regs = 0
    u[0].avx512 = 0
    u[0].has_llvm_mcpu = 0
    u[0].llvm_mcpu = 0
    u[0].has_uops_data = 0
    u[0].uops_data = 0
    vec_init(UaCache, &u[0].caches)
    u[0].dram_latency = 300
    u[0].fill_buffers = 16
    u[0].store_commit = 0
    u[0].coherence_latency = 100
    u[0].line_transfer = 30
    u[0].smt = 1
    u[0].cas_retry = 0x0  // 0.0
    u[0].lock_herd = 0x0  // 0.0
    u[0].spawn_cycles = 30000
    u[0].join_cycles = 10000
    u[0].futex_wait_cycles = 600
    u[0].futex_wake_cycles = 400
    u[0].wake_latency = 6000
    u[0].forward_fail_penalty = 12
    u[0].locked_reload = 0
    u[0].stores_wait_locked = 0
    u[0].memory_renaming = 0
    u[0].memory_renaming_in_place = 0
    u[0].has_dtlb = 0
    ut_tlb_defaults(m, &u[0].dtlb)
    u[0].has_l1i = 0
    ut_cache_defaults(m, &u[0].l1i)
    u[0].dsb_uops = 0
    u[0].btb_entries = 0
    u[0].dsb_width = 6
    u[0].dsb_window_ways = 0
    u[0].dsb_way_uops = 6
    u[0].dsb_switch_penalty = 0
    vec_init(UaEvent, &u[0].pmu_port_events)
    vec_init(u64, &u[0].pmu_source_events)
    u[0].has_pmu_source_events = 0
    vec_init(u64, &u[0].hybrid_with)
    u[0].imm_fold_limit = 0
    u[0].ports_at_alloc = 0
    vec_init(u64, &u[0].tage_histories)
    u[0].repeat_memory = 0
    u[0].repeat_falloff = 0x3ff0000000000000  // 1.0
    u[0].override_penalty = 0
    u[0].lsd_relock = 0x0  // 0.0
    u[0].imm_fold_ports = 0x0  // {}
    u[0].decode_width = 4
    u[0].fetch_bytes = 16
    u[0].idq_size = 64
    u[0].lsd_uops = 0
    u[0].taken_per_cycle = 1
    u[0].stack_sync_latency = 0
    u[0].lsd_taken_per_cycle = 0
    u[0].lsd_jumps_per_cycle = 0
    u[0].taken_branch_ports = 0x0  // {}
    u[0].mispredict_penalty = 15
    u[0].decode_clusters = 1
    u[0].macro_fusion = 1
    u[0].next_page_prefetch = 0
    u[0].datapath_bits = 256
    u[0].pmu_device = ua_text(m, "cpu_core")
    vec_init(u64, &u[0].port_names)
    vec_init(UaClass, &u[0].port_classes)
    vec_init(UaCost, &u[0].costs)
    vec_init(u64, &u[0].sources)
    u[0].isa = ua_text(m, "x86_64")
}

// Golden Cove : Intel Alder Lake P-core (Core 12e gén.)
fn ut_golden_cove(m: ptr<UaModel>) {
    var u: ptr<Uarch> = ua_new(m)
    ut_uarch_defaults(m, u)
    u[0].key = ua_text(m, "golden_cove")
    u[0].name = ua_text(m, "Golden Cove")
    u[0].description = ua_text(m, "Intel Alder Lake P-core (Core 12e gén.)")
    u[0].port_count = 12
    u[0].issue_width = 6
    u[0].retire_width = 8
    u[0].rob_size = 512
    u[0].scheduler_size = 200
    u[0].load_ports = 0x40c  // {2 3 10}
    u[0].store_addr_ports = 0x180  // {7 8}
    u[0].store_data_ports = 0x210  // {4 9}
    u[0].branch_ports = 0x41  // {0 6}
    u[0].load_latency_gpr = 5
    u[0].load_latency_vec = 5
    u[0].vector_regs = 16
    u[0].avx512 = 0
    u[0].has_llvm_mcpu = 1
    u[0].llvm_mcpu = ua_text(m, "alderlake")
    u[0].has_uops_data = 1
    u[0].uops_data = ua_text(m, "adl-p.json")
    var c: ptr<UaCache> = ua_cache(m, &u[0].caches)
    ut_cache_defaults(m, c)
    c[0].name = ua_text(m, "L1")
    c[0].size = 49152
    c[0].ways = 12
    c[0].latency = 5
    c[0].fill_bytes_per_cycle = 0x4043000000000000  // 38.0
    c = ua_cache(m, &u[0].caches)
    ut_cache_defaults(m, c)
    c[0].name = ua_text(m, "L2")
    c[0].size = 1310720
    c[0].ways = 10
    c[0].latency = 15
    c[0].fill_bytes_per_cycle = 0x4034000000000000  // 20.0
    c = ua_cache(m, &u[0].caches)
    ut_cache_defaults(m, c)
    c[0].name = ua_text(m, "L3")
    c[0].size = 18874368
    c[0].ways = 12
    c[0].latency = 60
    c[0].fill_bytes_per_cycle = 0x401c000000000000  // 7.0
    c[0].shared = 12
    c[0].shared_fill = 0x4035000000000000  // 21.0
    u[0].dram_latency = 400
    u[0].store_commit = 6
    u[0].line_transfer = 33
    u[0].smt = 2
    u[0].cas_retry = 0x3fa999999999999a  // 0.05
    u[0].lock_herd = 0x3fe3333333333333  // 0.6
    u[0].spawn_cycles = 38000
    u[0].join_cycles = 18000
    u[0].futex_wait_cycles = 550
    u[0].futex_wake_cycles = 376
    u[0].wake_latency = 5100
    u[0].locked_reload = 17
    u[0].stores_wait_locked = 1
    u[0].memory_renaming = 1
    u[0].has_dtlb = 1
    ut_tlb_defaults(m, &u[0].dtlb)
    u[0].dtlb.l1_4k = 96
    u[0].dtlb.l1_2m = 32
    u[0].dtlb.l1_ways = 6
    u[0].dtlb.stlb = 2048
    u[0].dtlb.stlb_ways = 16
    u[0].dtlb.stlb_latency = 7
    u[0].dtlb.walk_latency = 20
    u[0].dtlb.walkers = 2
    u[0].has_l1i = 1
    ut_cache_defaults(m, &u[0].l1i)
    u[0].l1i.name = ua_text(m, "L1i")
    u[0].l1i.size = 32768
    u[0].l1i.ways = 8
    u[0].l1i.latency = 0
    u[0].l1i.fill_bytes_per_cycle = 0x4040000000000000  // 32.0
    u[0].dsb_uops = 4096
    u[0].btb_entries = 12288
    u[0].dsb_width = 8
    u[0].dsb_window_ways = 5
    u[0].dsb_switch_penalty = 7
    var e: ptr<UaEvent> = ua_event(m, &u[0].pmu_port_events)
    e[0].name = ua_text(m, "p0")
    e[0].config = 434
    e[0].ports = 0x1  // {0}
    e = ua_event(m, &u[0].pmu_port_events)
    e[0].name = ua_text(m, "p1")
    e[0].config = 690
    e[0].ports = 0x2  // {1}
    e = ua_event(m, &u[0].pmu_port_events)
    e[0].name = ua_text(m, "p2 p3 p10")
    e[0].config = 1202
    e[0].ports = 0x40c  // {2 3 10}
    e = ua_event(m, &u[0].pmu_port_events)
    e[0].name = ua_text(m, "p4 p9")
    e[0].config = 4274
    e[0].ports = 0x210  // {4 9}
    e = ua_event(m, &u[0].pmu_port_events)
    e[0].name = ua_text(m, "p5 p11")
    e[0].config = 8370
    e[0].ports = 0x820  // {5 11}
    e = ua_event(m, &u[0].pmu_port_events)
    e[0].name = ua_text(m, "p6")
    e[0].config = 16562
    e[0].ports = 0x40  // {6}
    e = ua_event(m, &u[0].pmu_port_events)
    e[0].name = ua_text(m, "p7 p8")
    e[0].config = 32946
    e[0].ports = 0x180  // {7 8}
    u[0].has_pmu_source_events = 1
    ua_int(m, &u[0].pmu_source_events, 60)
    ua_int(m, &u[0].pmu_source_events, 1145)
    ua_int(m, &u[0].pmu_source_events, 2169)
    ua_int(m, &u[0].pmu_source_events, 424)
    ua_int(m, &u[0].hybrid_with, ua_text(m, "gracemont"))
    u[0].imm_fold_limit = 1023
    ua_int(m, &u[0].tage_histories, 4)
    ua_int(m, &u[0].tage_histories, 10)
    ua_int(m, &u[0].tage_histories, 22)
    ua_int(m, &u[0].tage_histories, 46)
    u[0].repeat_memory = 8192
    u[0].repeat_falloff = 0x4000000000000000  // 2.0
    u[0].override_penalty = 2
    u[0].lsd_relock = 0x402a000000000000  // 13.0
    u[0].imm_fold_ports = 0x863  // {0 1 5 6 11}
    u[0].decode_width = 6
    u[0].fetch_bytes = 32
    u[0].idq_size = 144
    u[0].lsd_uops = 144
    u[0].lsd_taken_per_cycle = 2
    u[0].lsd_jumps_per_cycle = 3
    u[0].mispredict_penalty = 18
    u[0].next_page_prefetch = 1
    ua_int(m, &u[0].sources, ua_text(m, "uops.info (ADL-P)"))
    ua_int(m, &u[0].sources, ua_text(m, "Agner Fog, instruction tables"))
    ua_int(m, &u[0].sources, ua_text(m, "Chips and Cheese, Golden Cove"))
    ut_golden_cove_costs(m, u)
}

fn ut_golden_cove_costs(m: ptr<UaModel>, u: ptr<Uarch>) {
    var k: ptr<UaCost> = ua_cost(m, u, "adc")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "add")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "add:ri")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "add immédiat: éliminé au renommage")
    k = ua_cost(m, u, "and")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "cdq")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "cmp")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "cqo")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "dec")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "div:32")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 12
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 4
    k[0].busy = 6
    k = ua_cost(m, u, "div:64")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 15
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 4
    k[0].busy = 10
    k = ua_cost(m, u, "idiv:32")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 12
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 4
    k[0].busy = 6
    k = ua_cost(m, u, "idiv:64")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 14
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 4
    k[0].busy = 10
    k = ua_cost(m, u, "imul")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x2)  // {1}
    k[0].latency = 3
    k = ua_cost(m, u, "inc")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "ja")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "jae")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "jb")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "jbe")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "je")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "jg")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "jge")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "jl")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "jle")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "jmp")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 1
    k = ua_cost(m, u, "jne")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "lea")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x61)  // {0 5 6}
    k[0].latency = 2
    k[0].note = ua_text(m, "lea base + index*scale: 2 cycles")
    k = ua_cost(m, u, "lock add")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 11
    k[0].note = ua_text(m, "verrouillé: attend que tout ce qui précède soit fini (store buffer vidé), seul pendant 18 cycles (mesuré)")
    k[0].serial = 18
    k = ua_cost(m, u, "lock cmpxchg")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 11
    k[0].note = ua_text(m, "verrouillé: attend que tout ce qui précède soit fini (store buffer vidé), seul pendant 18 cycles (mesuré)")
    k[0].serial = 19
    k = ua_cost(m, u, "lock xadd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 11
    k[0].note = ua_text(m, "verrouillé: attend que tout ce qui précède soit fini (store buffer vidé), seul pendant 18 cycles (mesuré)")
    k[0].serial = 18
    k = ua_cost(m, u, "lock xchg")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 11
    k[0].note = ua_text(m, "verrouillé: attend que tout ce qui précède soit fini (store buffer vidé), seul pendant 18 cycles (mesuré)")
    k[0].serial = 17
    k = ua_cost(m, u, "mfence")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 39
    k[0].note = ua_text(m, "barrière: attend que tout ce qui précède soit fini, seule pendant 39 cycles (mesuré)")
    k[0].serial = 39
    k = ua_cost(m, u, "mov:mi")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "store pur")
    k = ua_cost(m, u, "mov:mr")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "store pur")
    k = ua_cost(m, u, "mov:ri")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "mov:rm")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "load pur")
    k = ua_cost(m, u, "mov:rr")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "move elimination (pas toujours réussie)")
    k = ua_cost(m, u, "movsx")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "movsxd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "movzx")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k = ua_cost(m, u, "neg")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "nop")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k = ua_cost(m, u, "not")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "or")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "pause")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k[0].note = ua_text(m, "pause : rien ne démarre avant 165 cycles (mesuré)")
    k[0].serial = 165
    k = ua_cost(m, u, "ret")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 1
    k = ua_cost(m, u, "rol:rr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k[0].note = ua_text(m, "rotation par cl : une par cycle (mesuré) ; 2 cycles depuis le compte, non modélisés")
    k = ua_cost(m, u, "ror:rr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k[0].note = ua_text(m, "rotation par cl : une par cycle (mesuré) ; 2 cycles depuis le compte, non modélisés")
    k = ua_cost(m, u, "sar")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "shl")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "shr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x41)  // {0 6}
    k[0].latency = 1
    k = ua_cost(m, u, "sub")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "sub:ri")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "sub immédiat: éliminé au renommage")
    k = ua_cost(m, u, "test")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
    k = ua_cost(m, u, "vaddpd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x22)  // {1 5}
    k[0].latency = 2
    k[0].note = ua_text(m, "fast adder Golden Cove")
    k = ua_cost(m, u, "vaddps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x22)  // {1 5}
    k[0].latency = 2
    k[0].note = ua_text(m, "fast adder Golden Cove")
    k = ua_cost(m, u, "vandps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x23)  // {0 1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vbroadcastsd:vm")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "broadcast fait par le port de load")
    k = ua_cost(m, u, "vbroadcastss:vm")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "broadcast fait par le port de load")
    k = ua_cost(m, u, "vbroadcastss:vv")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x20)  // {5}
    k[0].latency = 3
    k = ua_cost(m, u, "vcvtsd2ss")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    ua_int(m, &k[0].ports, 0x20)  // {5}
    k[0].latency = 5
    k = ua_cost(m, u, "vcvtsi2sd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    ua_int(m, &k[0].ports, 0x20)  // {5}
    k[0].latency = 7
    k[0].note = ua_text(m, "entier -> flottant: fusionne dans src1")
    k = ua_cost(m, u, "vcvtsi2ss")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    ua_int(m, &k[0].ports, 0x20)  // {5}
    k[0].latency = 7
    k[0].note = ua_text(m, "entier -> flottant: fusionne dans src1")
    k = ua_cost(m, u, "vcvtss2sd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    ua_int(m, &k[0].ports, 0x20)  // {5}
    k[0].latency = 5
    k = ua_cost(m, u, "vcvttsd2si")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 7
    k = ua_cost(m, u, "vcvttss2si")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 7
    k = ua_cost(m, u, "vdivpd:128")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 13
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 1
    k[0].busy = 4
    k = ua_cost(m, u, "vdivpd:256")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 13
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 1
    k[0].busy = 8
    k = ua_cost(m, u, "vdivps:128")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 11
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 1
    k[0].busy = 4
    k = ua_cost(m, u, "vdivps:256")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 11
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 1
    k[0].busy = 5
    k = ua_cost(m, u, "vdivsd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 13
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 1
    k[0].busy = 4
    k = ua_cost(m, u, "vdivss")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 11
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe p0 plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 1
    k[0].busy = 4
    k = ua_cost(m, u, "vextractf128")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x20)  // {5}
    k[0].latency = 3
    k = ua_cost(m, u, "vextracti128")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x20)  // {5}
    k[0].latency = 3
    k = ua_cost(m, u, "vfmadd132pd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd132ps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd132sd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd132ss")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd213pd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd213ps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd213sd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd213ss")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd231pd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd231ps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd231sd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vfmadd231ss")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vhaddps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    ua_int(m, &k[0].ports, 0x20)  // {5}
    ua_int(m, &k[0].ports, 0x20)  // {5}
    k[0].latency = 6
    k = ua_cost(m, u, "vmovapd")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k = ua_cost(m, u, "vmovaps")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k = ua_cost(m, u, "vmovaps:vv")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "move elimination")
    k = ua_cost(m, u, "vmovdqa")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k = ua_cost(m, u, "vmovdqa:vv")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "move elimination")
    k = ua_cost(m, u, "vmovdqu")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k = ua_cost(m, u, "vmovdqu:vv")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "move elimination")
    k = ua_cost(m, u, "vmovsd:mv")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "store pur")
    k = ua_cost(m, u, "vmovss:mv")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "store pur")
    k = ua_cost(m, u, "vmovupd")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k = ua_cost(m, u, "vmovups")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k = ua_cost(m, u, "vmovups:vv")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "move elimination")
    k = ua_cost(m, u, "vmulpd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vmulps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 4
    k = ua_cost(m, u, "vorps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x23)  // {0 1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vpaddd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x23)  // {0 1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vpaddq")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x23)  // {0 1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vpand")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x23)  // {0 1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vpermilps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x22)  // {1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vpmulld")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 10
    k = ua_cost(m, u, "vpor")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x23)  // {0 1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vpsubd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x23)  // {0 1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vpxor")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x23)  // {0 1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vshufps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x22)  // {1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vsubpd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x22)  // {1 5}
    k[0].latency = 2
    k[0].note = ua_text(m, "fast adder Golden Cove")
    k = ua_cost(m, u, "vsubps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x22)  // {1 5}
    k[0].latency = 2
    k[0].note = ua_text(m, "fast adder Golden Cove")
    k = ua_cost(m, u, "vxorpd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x23)  // {0 1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vxorps")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x23)  // {0 1 5}
    k[0].latency = 1
    k = ua_cost(m, u, "vzeroupper")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k = ua_cost(m, u, "xor")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x863)  // {0 1 5 6 11}
    k[0].latency = 1
}

// Gracemont : Intel Alder Lake E-core (Core 12e gén.)
fn ut_gracemont(m: ptr<UaModel>) {
    var u: ptr<Uarch> = ua_new(m)
    ut_uarch_defaults(m, u)
    u[0].key = ua_text(m, "gracemont")
    u[0].name = ua_text(m, "Gracemont")
    u[0].description = ua_text(m, "Intel Alder Lake E-core (Core 12e gén.)")
    u[0].port_count = 15
    u[0].issue_width = 5
    u[0].retire_width = 8
    u[0].rob_size = 256
    u[0].scheduler_size = 150
    u[0].load_ports = 0xc0  // {6 7}
    u[0].store_addr_ports = 0x300  // {8 9}
    u[0].store_data_ports = 0xc00  // {10 11}
    u[0].branch_ports = 0x30  // {4 5}
    u[0].load_latency_gpr = 4
    u[0].load_latency_vec = 9
    u[0].vector_regs = 16
    u[0].avx512 = 0
    u[0].has_llvm_mcpu = 1
    u[0].llvm_mcpu = ua_text(m, "gracemont")
    u[0].has_uops_data = 1
    u[0].uops_data = ua_text(m, "adl-e.json")
    var c: ptr<UaCache> = ua_cache(m, &u[0].caches)
    ut_cache_defaults(m, c)
    c[0].name = ua_text(m, "L1")
    c[0].size = 32768
    c[0].ways = 8
    c[0].latency = 4
    c[0].fill_bytes_per_cycle = 0x4040000000000000  // 32.0
    c = ua_cache(m, &u[0].caches)
    ut_cache_defaults(m, c)
    c[0].name = ua_text(m, "L2")
    c[0].size = 2097152
    c[0].ways = 16
    c[0].latency = 17
    c[0].fill_bytes_per_cycle = 0x4030000000000000  // 16.0
    c[0].shared = 4
    c[0].shared_fill = 0x4030000000000000  // 16.0
    c = ua_cache(m, &u[0].caches)
    ut_cache_defaults(m, c)
    c[0].name = ua_text(m, "L3")
    c[0].size = 18874368
    c[0].ways = 12
    c[0].latency = 75
    c[0].fill_bytes_per_cycle = 0x4018000000000000  // 6.0
    c[0].shared = 12
    c[0].shared_fill = 0x4025000000000000  // 10.5
    u[0].dram_latency = 450
    u[0].fill_buffers = 12
    u[0].store_commit = 8
    u[0].line_transfer = 25
    u[0].cas_retry = 0x3fb999999999999a  // 0.1
    u[0].lock_herd = 0x3fd7ae147ae147ae  // 0.37
    u[0].spawn_cycles = 58000
    u[0].join_cycles = 29000
    u[0].futex_wait_cycles = 948
    u[0].futex_wake_cycles = 680
    u[0].wake_latency = 6570
    u[0].memory_renaming = 1
    u[0].memory_renaming_in_place = 1
    u[0].has_dtlb = 1
    ut_tlb_defaults(m, &u[0].dtlb)
    u[0].dtlb.l1_4k = 64
    u[0].dtlb.l1_2m = 32
    u[0].dtlb.l1_ways = 4
    u[0].dtlb.stlb = 2048
    u[0].dtlb.stlb_ways = 4
    u[0].dtlb.stlb_latency = 8
    u[0].dtlb.walk_latency = 160
    u[0].has_l1i = 1
    ut_cache_defaults(m, &u[0].l1i)
    u[0].l1i.name = ua_text(m, "L1i")
    u[0].l1i.size = 65536
    u[0].l1i.ways = 8
    u[0].l1i.latency = 0
    u[0].l1i.fill_bytes_per_cycle = 0x4040000000000000  // 32.0
    u[0].btb_entries = 5120
    ua_int(m, &u[0].hybrid_with, ua_text(m, "golden_cove"))
    u[0].ports_at_alloc = 1
    ua_int(m, &u[0].tage_histories, 5)
    ua_int(m, &u[0].tage_histories, 15)
    ua_int(m, &u[0].tage_histories, 36)
    ua_int(m, &u[0].tage_histories, 88)
    u[0].repeat_memory = 8192
    u[0].override_penalty = 2
    u[0].decode_width = 3
    u[0].fetch_bytes = 32
    u[0].stack_sync_latency = 1
    u[0].mispredict_penalty = 10
    u[0].decode_clusters = 2
    u[0].macro_fusion = 0
    u[0].next_page_prefetch = 1
    u[0].datapath_bits = 128
    u[0].pmu_device = ua_text(m, "cpu_atom")
    ua_int(m, &u[0].port_names, ua_text(m, "alu0"))
    ua_int(m, &u[0].port_names, ua_text(m, "alu1"))
    ua_int(m, &u[0].port_names, ua_text(m, "alu2"))
    ua_int(m, &u[0].port_names, ua_text(m, "alu3"))
    ua_int(m, &u[0].port_names, ua_text(m, "jmp0"))
    ua_int(m, &u[0].port_names, ua_text(m, "jmp1"))
    ua_int(m, &u[0].port_names, ua_text(m, "ld0"))
    ua_int(m, &u[0].port_names, ua_text(m, "ld1"))
    ua_int(m, &u[0].port_names, ua_text(m, "sta0"))
    ua_int(m, &u[0].port_names, ua_text(m, "sta1"))
    ua_int(m, &u[0].port_names, ua_text(m, "std0"))
    ua_int(m, &u[0].port_names, ua_text(m, "std1"))
    ua_int(m, &u[0].port_names, ua_text(m, "v0"))
    ua_int(m, &u[0].port_names, ua_text(m, "v1"))
    ua_int(m, &u[0].port_names, ua_text(m, "v2"))
    var pc: ptr<UaClass> = ua_class(m, &u[0].port_classes)
    pc[0].name = ua_text(m, "alu")
    vec_init(u64, &pc[0].units)
    ua_int(m, &pc[0].units, 0)
    ua_int(m, &pc[0].units, 1)
    ua_int(m, &pc[0].units, 2)
    ua_int(m, &pc[0].units, 3)
    pc = ua_class(m, &u[0].port_classes)
    pc[0].name = ua_text(m, "branch")
    vec_init(u64, &pc[0].units)
    ua_int(m, &pc[0].units, 4)
    ua_int(m, &pc[0].units, 5)
    pc = ua_class(m, &u[0].port_classes)
    pc[0].name = ua_text(m, "vector")
    vec_init(u64, &pc[0].units)
    ua_int(m, &pc[0].units, 12)
    ua_int(m, &pc[0].units, 13)
    ua_int(m, &pc[0].units, 14)
    ua_int(m, &u[0].sources, ua_text(m, "uops.info (ADL-E)"))
    ua_int(m, &u[0].sources, ua_text(m, "Intel, optimization manual (E-core)"))
    ua_int(m, &u[0].sources, ua_text(m, "Chips and Cheese, Gracemont"))
    ut_gracemont_costs(m, u)
}

fn ut_gracemont_costs(m: ptr<UaModel>, u: ptr<Uarch>) {
    var k: ptr<UaCost> = ua_cost(m, u, "cdq")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 1
    k = ua_cost(m, u, "cqo")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 1
    k = ua_cost(m, u, "div:32")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 16
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe son port plusieurs cycles (mesuré, petits opérandes)")
    k[0].has_slots = 1
    k[0].slots = 3
    k[0].busy = 9
    k = ua_cost(m, u, "div:64")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 16
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe son port plusieurs cycles (mesuré, petits opérandes)")
    k[0].has_slots = 1
    k[0].slots = 3
    k[0].busy = 9
    k = ua_cost(m, u, "idiv:32")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 15
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe son port plusieurs cycles (mesuré, petits opérandes)")
    k[0].has_slots = 1
    k[0].slots = 3
    k[0].busy = 9
    k = ua_cost(m, u, "idiv:64")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 15
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe son port plusieurs cycles (mesuré, petits opérandes)")
    k[0].has_slots = 1
    k[0].slots = 3
    k[0].busy = 9
    k = ua_cost(m, u, "jmp")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x30)  // {4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "lea")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 1
    k = ua_cost(m, u, "lock add")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 12
    k[0].note = ua_text(m, "verrouillé: attend que tout ce qui précède soit fini (store buffer vidé), seul pendant 18 cycles (mesuré)")
    k[0].serial = 18
    k = ua_cost(m, u, "lock cmpxchg")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 12
    k[0].note = ua_text(m, "verrouillé: attend que tout ce qui précède soit fini (store buffer vidé), seul pendant 18 cycles (mesuré)")
    k[0].serial = 19
    k = ua_cost(m, u, "lock xadd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 12
    k[0].note = ua_text(m, "verrouillé: attend que tout ce qui précède soit fini (store buffer vidé), seul pendant 18 cycles (mesuré)")
    k[0].serial = 18
    k = ua_cost(m, u, "lock xchg")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 12
    k[0].note = ua_text(m, "verrouillé: attend que tout ce qui précède soit fini (store buffer vidé), seul pendant 18 cycles (mesuré)")
    k[0].serial = 20
    k = ua_cost(m, u, "mfence")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 16
    k[0].note = ua_text(m, "barrière: attend que tout ce qui précède soit fini, seule pendant 16 cycles (mesuré)")
    k[0].serial = 16
    k = ua_cost(m, u, "mov:rr")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "move elimination (pas toujours réussie)")
    k = ua_cost(m, u, "pause")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 1
    k[0].note = ua_text(m, "pause : rien ne démarre avant 62 cycles (mesuré)")
    k[0].serial = 62
    k = ua_cost(m, u, "rol:rr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 1
    k[0].note = ua_text(m, "rotation par cl : une par cycle (mesuré) ; 2 cycles depuis le compte, non modélisés")
    k = ua_cost(m, u, "ror:rr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1)  // {0}
    k[0].latency = 1
    k[0].note = ua_text(m, "rotation par cl : une par cycle (mesuré) ; 2 cycles depuis le compte, non modélisés")
    k = ua_cost(m, u, "vcvtsd2ss")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x7000)  // {12 13 14}
    k[0].latency = 4
    k = ua_cost(m, u, "vcvtsi2sd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x7000)  // {12 13 14}
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 7
    k = ua_cost(m, u, "vcvtsi2ss")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x7000)  // {12 13 14}
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 7
    k = ua_cost(m, u, "vcvtss2sd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x7000)  // {12 13 14}
    k[0].latency = 4
    k = ua_cost(m, u, "vcvttsd2si")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x7000)  // {12 13 14}
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 7
    k = ua_cost(m, u, "vcvttss2si")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x7000)  // {12 13 14}
    ua_int(m, &k[0].ports, 0xf)  // {0 1 2 3}
    k[0].latency = 7
    k = ua_cost(m, u, "vdivpd:128")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1000)  // {12}
    k[0].latency = 14
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe son port plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 1
    k[0].busy = 6
    k = ua_cost(m, u, "vdivpd:256")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1000)  // {12}
    k[0].latency = 14
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe son port plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 2
    k[0].busy = 12
    k = ua_cost(m, u, "vdivps:128")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1000)  // {12}
    k[0].latency = 12
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe son port plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 1
    k[0].busy = 5
    k = ua_cost(m, u, "vdivps:256")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1000)  // {12}
    k[0].latency = 12
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe son port plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 2
    k[0].busy = 10
    k = ua_cost(m, u, "vdivsd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1000)  // {12}
    k[0].latency = 14
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe son port plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 1
    k[0].busy = 6
    k = ua_cost(m, u, "vdivss")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x1000)  // {12}
    k[0].latency = 12
    k[0].note = ua_text(m, "diviseur non pipeliné: occupe son port plusieurs cycles (table manuelle, approximation)")
    k[0].has_slots = 1
    k[0].slots = 1
    k[0].busy = 5
    k = ua_cost(m, u, "vmovsd:mv")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "store pur")
    k = ua_cost(m, u, "vmovss:mv")
    ut_cost_defaults(m, k)
    k[0].latency = 0
    k[0].note = ua_text(m, "store pur")
}

// Neoverse N2 : Arm Neoverse N2 (Azure Cobalt 100, runners arm64 de GitHub)
fn ut_neoverse_n2(m: ptr<UaModel>) {
    var u: ptr<Uarch> = ua_new(m)
    ut_uarch_defaults(m, u)
    u[0].key = ua_text(m, "neoverse_n2")
    u[0].name = ua_text(m, "Neoverse N2")
    u[0].description = ua_text(m, "Arm Neoverse N2 (Azure Cobalt 100, runners arm64 de GitHub)")
    u[0].port_count = 13
    u[0].issue_width = 5
    u[0].retire_width = 8
    u[0].rob_size = 160
    u[0].scheduler_size = 96
    u[0].load_ports = 0x700  // {8 9 10}
    u[0].store_addr_ports = 0x300  // {8 9}
    u[0].store_data_ports = 0x1800  // {11 12}
    u[0].branch_ports = 0x3  // {0 1}
    u[0].load_latency_gpr = 4
    u[0].load_latency_vec = 6
    u[0].vector_regs = 32
    u[0].avx512 = 0
    u[0].has_llvm_mcpu = 1
    u[0].llvm_mcpu = ua_text(m, "neoverse-n2")
    var c: ptr<UaCache> = ua_cache(m, &u[0].caches)
    ut_cache_defaults(m, c)
    c[0].name = ua_text(m, "L1")
    c[0].size = 65536
    c[0].ways = 4
    c[0].latency = 4
    c[0].fill_bytes_per_cycle = 0x4050000000000000  // 64.0
    c = ua_cache(m, &u[0].caches)
    ut_cache_defaults(m, c)
    c[0].name = ua_text(m, "L2")
    c[0].size = 1048576
    c[0].ways = 8
    c[0].latency = 11
    c[0].fill_bytes_per_cycle = 0x4040000000000000  // 32.0
    c = ua_cache(m, &u[0].caches)
    ut_cache_defaults(m, c)
    c[0].name = ua_text(m, "SLC")
    c[0].size = 33554432
    c[0].ways = 16
    c[0].latency = 55
    c[0].fill_bytes_per_cycle = 0x4020000000000000  // 8.0
    c[0].shared = 64
    u[0].dram_latency = 350
    u[0].fill_buffers = 20
    u[0].line_transfer = 10
    u[0].cas_retry = 0x3fd999999999999a  // 0.4
    u[0].lock_herd = 0x3fe0000000000000  // 0.5
    u[0].has_dtlb = 1
    ut_tlb_defaults(m, &u[0].dtlb)
    u[0].dtlb.l1_4k = 48
    u[0].dtlb.l1_2m = 48
    u[0].dtlb.l1_ways = 48
    u[0].dtlb.stlb = 1536
    u[0].dtlb.stlb_ways = 6
    u[0].dtlb.stlb_latency = 5
    u[0].dtlb.walk_latency = 30
    u[0].has_l1i = 1
    ut_cache_defaults(m, &u[0].l1i)
    u[0].l1i.name = ua_text(m, "L1i")
    u[0].l1i.size = 65536
    u[0].l1i.ways = 4
    u[0].l1i.latency = 0
    u[0].l1i.fill_bytes_per_cycle = 0x4040000000000000  // 32.0
    u[0].dsb_uops = 1536
    u[0].btb_entries = 8192
    u[0].dsb_width = 8
    u[0].decode_width = 5
    u[0].fetch_bytes = 32
    u[0].mispredict_penalty = 11
    u[0].macro_fusion = 0
    u[0].datapath_bits = 128
    u[0].pmu_device = ua_text(m, "armv8_pmuv3_0")
    ua_int(m, &u[0].port_names, ua_text(m, "B0"))
    ua_int(m, &u[0].port_names, ua_text(m, "B1"))
    ua_int(m, &u[0].port_names, ua_text(m, "S0"))
    ua_int(m, &u[0].port_names, ua_text(m, "S1"))
    ua_int(m, &u[0].port_names, ua_text(m, "M0"))
    ua_int(m, &u[0].port_names, ua_text(m, "M1"))
    ua_int(m, &u[0].port_names, ua_text(m, "V0"))
    ua_int(m, &u[0].port_names, ua_text(m, "V1"))
    ua_int(m, &u[0].port_names, ua_text(m, "L0"))
    ua_int(m, &u[0].port_names, ua_text(m, "L1"))
    ua_int(m, &u[0].port_names, ua_text(m, "L2"))
    ua_int(m, &u[0].port_names, ua_text(m, "D0"))
    ua_int(m, &u[0].port_names, ua_text(m, "D1"))
    var pc: ptr<UaClass> = ua_class(m, &u[0].port_classes)
    pc[0].name = ua_text(m, "alu")
    vec_init(u64, &pc[0].units)
    ua_int(m, &pc[0].units, 2)
    ua_int(m, &pc[0].units, 3)
    ua_int(m, &pc[0].units, 4)
    ua_int(m, &pc[0].units, 5)
    ua_int(m, &u[0].sources, ua_text(m, "LLVM, modèle d'ordonnancement Neoverse N2"))
    ua_int(m, &u[0].sources, ua_text(m, "Arm Neoverse N2 Software Optimization Guide"))
    u[0].isa = ua_text(m, "aarch64")
    ut_neoverse_n2_costs(m, u)
}

fn ut_neoverse_n2_costs(m: ptr<UaModel>, u: ptr<Uarch>) {
    var k: ptr<UaCost> = ua_cost(m, u, "add")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "add.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "addp.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "adds")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "addv.4s")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x80)  // {7}
    k[0].latency = 2
    k[0].note = ua_text(m, "réduction des 4 lanes entières : V1 seulement")
    k = ua_cost(m, u, "addv.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 4
    k[0].note = ua_text(m, "somme des lanes : 2 uops (modèle LLVM, non mesuré)")
    k = ua_cost(m, u, "adrp")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "and")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "and.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "asr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "b")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.eq")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.ge")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.gt")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.hi")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.hs")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.le")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.lo")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.ls")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.lt")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.mi")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.ne")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.pl")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.vc")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "b.vs")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "bit.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "bl")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k[0].note = ua_text(m, "branchement + écriture de x30")
    k = ua_cost(m, u, "blr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k[0].note = ua_text(m, "branchement + écriture de x30")
    k = ua_cost(m, u, "br")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "brk")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "cas")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "casa")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "casal")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "casl")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "cbnz")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "cbz")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "clz")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "cmeq.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "cmge.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "cmgt.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "cmhi.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "cmhs.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "cmp")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "cnt.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k[0].note = ua_text(m, "bits à 1 de chaque octet (modèle LLVM, non mesuré)")
    k = ua_cost(m, u, "csel")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "cset")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "dmb")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 12
    k[0].note = ua_text(m, "barrière: attend que tout ce qui précède soit fini (mesuré : 12 cycles)")
    k[0].serial = 12
    k = ua_cost(m, u, "dup.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "dup.v:vr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x10)  // {4}
    k[0].latency = 3
    k[0].note = ua_text(m, "transfert entier -> flottant par M0 (modèle LLVM : occupe M0 3 cycles)")
    k[0].busy = 3
    k = ua_cost(m, u, "eor")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "eor.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "ext.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k[0].note = ua_text(m, "octets de deux registres à la suite")
    k = ua_cost(m, u, "fadd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fadd.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "faddp.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fcmeq.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fcmge.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fcmgt.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fcmp")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 2
    k = ua_cost(m, u, "fcsel")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k[0].note = ua_text(m, "choix selon les drapeaux (guide d'Arm)")
    k = ua_cost(m, u, "fcvt")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 3
    k = ua_cost(m, u, "fcvtzs")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k = ua_cost(m, u, "fcvtzu")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k = ua_cost(m, u, "fdiv.2d")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 15
    k[0].note = ua_text(m, "diviseur non pipeliné (modèle LLVM du N2)")
    k[0].busy = 15
    k = ua_cost(m, u, "fdiv.4s")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 10
    k[0].note = ua_text(m, "diviseur non pipeliné (modèle LLVM du N2)")
    k[0].busy = 10
    k = ua_cost(m, u, "fdiv:32")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 10
    k[0].note = ua_text(m, "diviseur non pipeliné (modèle LLVM du N2)")
    k[0].busy = 10
    k = ua_cost(m, u, "fdiv:64")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 15
    k[0].note = ua_text(m, "diviseur non pipeliné (modèle LLVM du N2)")
    k[0].busy = 15
    k = ua_cost(m, u, "fmadd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 4
    k[0].note = ua_text(m, "multiplication-addition fusionnée")
    k = ua_cost(m, u, "fmaxnm")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fmaxnm.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fmaxnmp.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fmaxnmv.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 4
    k[0].note = ua_text(m, "réduction des 4 lanes")
    k = ua_cost(m, u, "fminnm")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fminnm.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fminnmp.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fminnmv.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 4
    k[0].note = ua_text(m, "réduction des 4 lanes")
    k = ua_cost(m, u, "fmla.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 4
    k[0].note = ua_text(m, "multiplication-addition fusionnée : lit son accumulateur")
    k = ua_cost(m, u, "fmov:rv")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x80)  // {7}
    k[0].latency = 2
    k[0].note = ua_text(m, "transfert flottant -> entier par V1 (guide d'Arm ; LLVM : M0 3 cycles)")
    k = ua_cost(m, u, "fmov:vr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x10)  // {4}
    k[0].latency = 3
    k[0].note = ua_text(m, "transfert entier -> flottant par M0 (modèle LLVM : occupe M0 3 cycles)")
    k[0].busy = 3
    k = ua_cost(m, u, "fmov:vv")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fmul")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k = ua_cost(m, u, "fmul.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k = ua_cost(m, u, "frintm")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k[0].note = ua_text(m, "arrondi à un entier (guide d'Arm)")
    k = ua_cost(m, u, "frintm.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k[0].note = ua_text(m, "arrondi de chaque lane (guide d'Arm)")
    k = ua_cost(m, u, "frintn")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k[0].note = ua_text(m, "arrondi à un entier (guide d'Arm)")
    k = ua_cost(m, u, "frintn.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k[0].note = ua_text(m, "arrondi de chaque lane (guide d'Arm)")
    k = ua_cost(m, u, "frintp")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k[0].note = ua_text(m, "arrondi à un entier (guide d'Arm)")
    k = ua_cost(m, u, "frintp.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k[0].note = ua_text(m, "arrondi de chaque lane (guide d'Arm)")
    k = ua_cost(m, u, "frintz")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k[0].note = ua_text(m, "arrondi à un entier (guide d'Arm)")
    k = ua_cost(m, u, "frintz.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k[0].note = ua_text(m, "arrondi de chaque lane (guide d'Arm)")
    k = ua_cost(m, u, "fsqrt.2d")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 16
    k[0].note = ua_text(m, "diviseur non pipeliné (modèle LLVM du N2)")
    k[0].busy = 16
    k = ua_cost(m, u, "fsqrt.4s")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 11
    k[0].note = ua_text(m, "diviseur non pipeliné (modèle LLVM du N2)")
    k[0].busy = 11
    k = ua_cost(m, u, "fsqrt:32")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 9
    k[0].note = ua_text(m, "diviseur non pipeliné (modèle LLVM du N2)")
    k[0].busy = 9
    k = ua_cost(m, u, "fsqrt:64")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 16
    k[0].note = ua_text(m, "diviseur non pipeliné (modèle LLVM du N2)")
    k[0].busy = 16
    k = ua_cost(m, u, "fsub")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "fsub.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "ldadd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "ldadda")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "ldaddal")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "ldaddl")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "lsl")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "lsr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "madd")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x30)  // {4 5}
    k[0].latency = 2
    k = ua_cost(m, u, "mla.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 4
    k[0].note = ua_text(m, "produit entier accumulé : V0 seulement")
    k = ua_cost(m, u, "mov")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "mov.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "movi.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "movk")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "movn")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "movz")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "msub")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x30)  // {4 5}
    k[0].latency = 2
    k = ua_cost(m, u, "mul")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x30)  // {4 5}
    k[0].latency = 2
    k = ua_cost(m, u, "mul.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 4
    k[0].note = ua_text(m, "produit entier : V0 seulement")
    k = ua_cost(m, u, "mvn.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "orr")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "orr.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "pmull.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x40)  // {6}
    k[0].latency = 2
    k[0].note = ua_text(m, "produit sans retenue : V0 seulement (guide d'Arm, LLVM)")
    k = ua_cost(m, u, "rbit")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "ret")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3)  // {0 1}
    k[0].latency = 1
    k = ua_cost(m, u, "rev")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "ror")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "saddw.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "saddw2.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "scvtf")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x10)  // {4}
    k[0].latency = 3
    k[0].note = ua_text(m, "transfert entier -> flottant par M0 (modèle LLVM : occupe M0 3 cycles)")
    k[0].busy = 3
    k = ua_cost(m, u, "sdiv")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x10)  // {4}
    k[0].latency = 20
    k[0].note = ua_text(m, "diviseur non pipeliné (modèle LLVM du N2)")
    k[0].busy = 20
    k = ua_cost(m, u, "shl.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x80)  // {7}
    k[0].latency = 2
    k[0].note = ua_text(m, "décalage à gauche de chaque lane : V1 seulement (guide d'Arm)")
    k = ua_cost(m, u, "shrn.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x80)  // {7}
    k[0].latency = 2
    k[0].note = ua_text(m, "décalage à droite et rétrécissement : V1 seulement")
    k = ua_cost(m, u, "smax.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "smaxv.4s")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x80)  // {7}
    k[0].latency = 2
    k[0].note = ua_text(m, "réduction des 4 lanes entières : V1 seulement")
    k = ua_cost(m, u, "smin.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "sminv.4s")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x80)  // {7}
    k[0].latency = 2
    k[0].note = ua_text(m, "réduction des 4 lanes entières : V1 seulement")
    k = ua_cost(m, u, "smulh")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x30)  // {4 5}
    k[0].latency = 3
    k = ua_cost(m, u, "smull")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x30)  // {4 5}
    k[0].latency = 2
    k = ua_cost(m, u, "sub")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "sub.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "subs")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "swp")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "swpa")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "swpal")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "swpl")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x700)  // {8 9 10}
    k[0].latency = 9
    k[0].note = ua_text(m, "atomique: attend que tout ce qui précède soit fini, seule 13 cycles (mesuré sur le N2 de la CI)")
    k[0].serial = 13
    k = ua_cost(m, u, "sxtb")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "sxth")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "sxtw")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "tbl.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k[0].note = ua_text(m, "table d'un registre (guide d'Arm)")
    k = ua_cost(m, u, "tst")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "uaddw.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "uaddw2.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "ubfx")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "ucvtf")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x10)  // {4}
    k[0].latency = 3
    k[0].note = ua_text(m, "transfert entier -> flottant par M0 (modèle LLVM : occupe M0 3 cycles)")
    k[0].busy = 3
    k = ua_cost(m, u, "udiv")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x10)  // {4}
    k[0].latency = 20
    k[0].note = ua_text(m, "diviseur non pipeliné (modèle LLVM du N2)")
    k[0].busy = 20
    k = ua_cost(m, u, "udot.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 3
    k[0].note = ua_text(m, "4 produits d'octets ajoutés à chaque lane : lit son accumulateur (guide d'Arm)")
    k = ua_cost(m, u, "umax.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "umaxv.4s")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x80)  // {7}
    k[0].latency = 2
    k[0].note = ua_text(m, "réduction des 4 lanes entières : V1 seulement")
    k = ua_cost(m, u, "umin.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "uminv.4s")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x80)  // {7}
    k[0].latency = 2
    k[0].note = ua_text(m, "réduction des 4 lanes entières : V1 seulement")
    k = ua_cost(m, u, "umov.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "umulh")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x30)  // {4 5}
    k[0].latency = 3
    k = ua_cost(m, u, "umull")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x30)  // {4 5}
    k[0].latency = 2
    k = ua_cost(m, u, "ushr.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x80)  // {7}
    k[0].latency = 2
    k[0].note = ua_text(m, "décalage à droite de chaque lane : V1 seulement (guide d'Arm)")
    k = ua_cost(m, u, "uxtb")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "uxth")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k = ua_cost(m, u, "uxtl.v")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0xc0)  // {6 7}
    k[0].latency = 2
    k = ua_cost(m, u, "yield")
    ut_cost_defaults(m, k)
    ua_int(m, &k[0].ports, 0x3c)  // {2 3 4 5}
    k[0].latency = 1
    k[0].note = ua_text(m, "yield : un indice pour le cœur, presque une nop (estimation)")
}

// Les cœurs dans l'ordre d'UARCHS, le cœur par défaut, celui de chaque cible (DEFAULTS)
fn uarch_tables(m: ptr<UaModel>) {
    ut_golden_cove(m)
    ut_gracemont(m)
    ut_neoverse_n2(m)
    m[0].default_key = ua_text(m, "golden_cove")
    ua_pair(m, "aarch64", "neoverse_n2")
    ua_pair(m, "x86_64", "golden_cove")
}
