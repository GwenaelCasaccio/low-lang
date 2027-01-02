// bootstrap/uarch.cl : les modèles de microarchitecture en mémoire, comme uarch/model.py (#947).
//
// Un Uarch par cœur (golden_cove, gracemont, neoverse_n2), rempli par les tables de
// bootstrap/uarchtab.cl (générées depuis les objets Python tant qu'ils existent). Tout vit sur le tas
// (std.alloc) du UaModel, rien dans une grande table statique :
//   - un champ entier ou booléen de Python est un champ u64 ou bool ; un flottant, les bits de son
//     f64 dans un u64 (pas de flottant dans le sous-ensemble du bootstrap), écrits par
//     float_write_repr_bits ;
//   - un texte est un numéro dans la table des textes du modèle (ua_text : chaque texte une seule
//     fois, 0 est le texte vide) ;
//   - un ensemble de ports (frozenset[int]) est un masque u64, le port p au bit p ;
//   - un champ `X | None` est le champ X plus has_<champ> (0 : None) ;
//   - un tuple est un Vec, un dict un Vec de ses entrées (dans l'ordre des clés, comme les tables
//     les écrivent), les coûts indexés en plus par une table de hachage (cost_index, clé -> rang).
//
// Les champs suivent l'ordre des dataclasses de model.py, que bootstrap/uarchdump.cl écrit.

import std.alloc
// std.json avant tout module qui importe std.float (std.io) : sinon le hachage du profil de
// _json_tape (json.profile) change avec l'ordre des imports et la compilation est refusée (#992)
import std.json
import std.array
import std.hash
import std.io
import std.map
import std.option
import std.sys

struct UaCache {
    name: u64
    size: u64
    ways: u64
    latency: u64
    fill_bytes_per_cycle: u64      // bits du f64
    shared: u64
    shared_fill: u64      // bits du f64
}

struct UaTlb {
    l1_4k: u64
    l1_2m: u64
    l1_ways: u64
    stlb: u64
    stlb_ways: u64
    stlb_latency: u64
    walk_latency: u64
    walkers: u64
}

// Un coût : Cost de model.py, plus sa clé dans la table (`mov:rr`, `div:32`, `lock add`)
struct UaCost {
    key: u64
    ports: Vec<u64>
    latency: u64
    note: u64
    has_slots: bool
    slots: u64
    source: u64
    form: u64
    busy: u64
    serial: u64
}

// Un compteur par port de la PMU : (nom, config brute, ports couverts)
struct UaEvent {
    name: u64
    config: u64
    ports: u64
}

// Une classe d'unités (port_classes) : son nom et ses ports
struct UaClass {
    name: u64
    units: Vec<u64>
}

// Une paire de textes (DEFAULTS : la cible, le cœur simulé)
struct UaPair {
    key: u64
    value: u64
}

struct Uarch {
    key: u64
    name: u64
    description: u64
    port_count: u64
    issue_width: u64
    retire_width: u64
    rob_size: u64
    scheduler_size: u64
    load_ports: u64
    store_addr_ports: u64
    store_data_ports: u64
    branch_ports: u64
    load_latency_gpr: u64
    load_latency_vec: u64
    vector_regs: u64
    avx512: bool
    has_llvm_mcpu: bool
    llvm_mcpu: u64
    has_uops_data: bool
    uops_data: u64
    caches: Vec<UaCache>
    dram_latency: u64
    fill_buffers: u64
    store_commit: u64
    coherence_latency: u64
    line_transfer: u64
    smt: u64
    cas_retry: u64      // bits du f64
    lock_herd: u64      // bits du f64
    spawn_cycles: u64
    join_cycles: u64
    futex_wait_cycles: u64
    futex_wake_cycles: u64
    wake_latency: u64
    forward_fail_penalty: u64
    locked_reload: u64
    stores_wait_locked: bool
    memory_renaming: bool
    memory_renaming_in_place: bool
    has_dtlb: bool
    dtlb: UaTlb
    has_l1i: bool
    l1i: UaCache
    dsb_uops: u64
    btb_entries: u64
    dsb_width: u64
    dsb_window_ways: u64
    dsb_way_uops: u64
    dsb_switch_penalty: u64
    pmu_port_events: Vec<UaEvent>
    has_pmu_source_events: bool
    pmu_source_events: Vec<u64>
    hybrid_with: Vec<u64>
    imm_fold_limit: u64
    ports_at_alloc: bool
    tage_histories: Vec<u64>
    repeat_memory: u64
    repeat_falloff: u64      // bits du f64
    override_penalty: u64
    lsd_relock: u64      // bits du f64
    imm_fold_ports: u64
    decode_width: u64
    fetch_bytes: u64
    idq_size: u64
    lsd_uops: u64
    taken_per_cycle: u64
    stack_sync_latency: u64
    lsd_taken_per_cycle: u64
    lsd_jumps_per_cycle: u64
    taken_branch_ports: u64
    mispredict_penalty: u64
    decode_clusters: u64
    macro_fusion: bool
    next_page_prefetch: bool
    datapath_bits: u64
    pmu_device: u64
    port_names: Vec<u64>
    port_classes: Vec<UaClass>
    costs: Vec<UaCost>
    sources: Vec<u64>
    isa: u64
    cost_index: Map<Str, u64>
}

// --- les coûts mesurés (uops.info), lus par bootstrap/uarchjson.cl -------------------------------

// Les clés d'une latence (un dict du JSON), numérotées dans UaLatency.order
const UA_LAT_FROM = 1
const UA_LAT_TO = 2
const UA_LAT_REG = 3
const UA_LAT_MEM = 4
const UA_LAT_ADDR = 5
const UA_LAT_SAME_REG = 6
const UA_LAT_UPPER_BOUND = 7

// Une latence d'une variante : ses clés dans l'ordre du JSON (4 bits chacune, la première en bas),
// leurs valeurs ; une clé absente n'est pas dans order
struct UaLatency {
    order: u64
    count: u64
    from_op: u64
    to_op: u64
    reg: u64
    mem: u64
    addr: u64
    same_reg: u64
    upper_bound: Vec<u64>
}

// Une variante mesurée d'une instruction : Variant de costs.py, un champ X | None en has_<champ>
struct UaVariant {
    form: u64
    operands: Vec<u64>
    operand_idx: Vec<u64>
    flags_idx: Vec<u64>
    ports: u64
    has_ports_indexed: bool
    ports_indexed: u64
    has_uops: bool
    uops: u64
    has_slots: bool
    slots: u64
    has_slots_indexed: bool
    slots_indexed: u64
    latency: Vec<UaLatency>
    has_throughput: bool
    throughput: u64          // les bits du f64
}

// Un mnémonique : ses variantes, variants[first .. first + count]
struct UaMnem {
    name: u64
    first: u64
    count: u64
}

// Un fichier de uops.info lu (costs.load) : son en-tête (data_info), ses mnémoniques dans l'ordre du
// JSON, indexés par nom (index : nom -> rang dans names). Les textes restent dans doc.text
struct UaUops {
    file: u64
    info: Vec<UaPair>
    names: Vec<UaMnem>
    variants: Vec<UaVariant>
    index: Map<Str, u64>
    doc: JsonDoc
}

// Les modèles : les textes, les cœurs dans l'ordre d'UARCHS, DEFAULT et DEFAULTS, les fichiers de
// uops.info déjà lus
struct UaModel {
    h: ptr<Heap>
    texts: Vec<Str>
    text_index: Map<Str, u64>
    uarchs: Vec<ptr<Uarch>>
    default_key: u64
    defaults: Vec<UaPair>
    uops: Vec<ptr<UaUops>>
}

fn ua_init(m: ptr<UaModel>, h: ptr<Heap>) {
    m[0].h = h
    vec_init(Str, &m[0].texts)
    map_init(Str, u64, &m[0].text_index)
    vec_init(ptr<Uarch>, &m[0].uarchs)
    m[0].default_key = 0
    vec_init(UaPair, &m[0].defaults)
    vec_init(ptr<UaUops>, &m[0].uops)
    var e: slice<u8> = ""
    var k: Str
    k.ptr = e.ptr
    k.len = 0
    vec_push_or_exit(Str, &m[0].texts, h, k)   // le texte 0 : le texte vide
}

// Le numéro du texte s, ajouté s'il est neuf. Ses octets doivent vivre autant que le modèle.
fn ua_text(m: ptr<UaModel>, s: slice<u8>) -> u64 {
    if (s.len == 0) {
        return 0
    }
    var k: Str
    k.ptr = s.ptr
    k.len = s.len
    var o: Option<u64> = map_get(Str, u64, &m[0].text_index, k)
    if (o.tag == Option.Some) {
        return o.Some
    }
    var n: u64 = m[0].texts.len
    vec_push_or_exit(Str, &m[0].texts, m[0].h, k)
    map_put_or_exit(Str, u64, &m[0].text_index, m[0].h, k, n)
    return n
}

// Les octets du texte t
fn ua_bytes(m: ptr<UaModel>, t: u64) -> slice<u8> {
    var d: ptr<Str> = m[0].texts.data
    unsafe { var k: ptr<Str> = &d[t] }
    unsafe { return slice(k[0].ptr, k[0].len) }
}

// Une place de plus à la fin de v, à remplir (valable jusqu'au prochain ajout dans v)
fn ua_cache(m: ptr<UaModel>, v: ptr<Vec<UaCache>>) -> ptr<UaCache> {
    var o: Option<ptr<UaCache>> = vec_grow(UaCache, v, m[0].h, 1)
    if (o.tag == Option.None) {
        ua_no_memory()
    }
    return o.Some
}

// Une place de plus à la fin de v, à remplir (valable jusqu'au prochain ajout dans v)
fn ua_cost_slot(m: ptr<UaModel>, v: ptr<Vec<UaCost>>) -> ptr<UaCost> {
    var o: Option<ptr<UaCost>> = vec_grow(UaCost, v, m[0].h, 1)
    if (o.tag == Option.None) {
        ua_no_memory()
    }
    return o.Some
}

// Une place de plus à la fin de v, à remplir (valable jusqu'au prochain ajout dans v)
fn ua_event(m: ptr<UaModel>, v: ptr<Vec<UaEvent>>) -> ptr<UaEvent> {
    var o: Option<ptr<UaEvent>> = vec_grow(UaEvent, v, m[0].h, 1)
    if (o.tag == Option.None) {
        ua_no_memory()
    }
    return o.Some
}

// Une place de plus à la fin de v, à remplir (valable jusqu'au prochain ajout dans v)
fn ua_class(m: ptr<UaModel>, v: ptr<Vec<UaClass>>) -> ptr<UaClass> {
    var o: Option<ptr<UaClass>> = vec_grow(UaClass, v, m[0].h, 1)
    if (o.tag == Option.None) {
        ua_no_memory()
    }
    return o.Some
}

// Une place de plus à la fin de v, à remplir (valable jusqu'au prochain ajout dans v)
fn ua_pair_slot(m: ptr<UaModel>, v: ptr<Vec<UaPair>>) -> ptr<UaPair> {
    var o: Option<ptr<UaPair>> = vec_grow(UaPair, v, m[0].h, 1)
    if (o.tag == Option.None) {
        ua_no_memory()
    }
    return o.Some
}

// Une place de plus à la fin de v, à remplir (valable jusqu'au prochain ajout dans v)
fn ua_latency_slot(m: ptr<UaModel>, v: ptr<Vec<UaLatency>>) -> ptr<UaLatency> {
    var o: Option<ptr<UaLatency>> = vec_grow(UaLatency, v, m[0].h, 1)
    if (o.tag == Option.None) {
        ua_no_memory()
    }
    return o.Some
}

// Une place de plus à la fin de v, à remplir (valable jusqu'au prochain ajout dans v)
fn ua_variant_slot(m: ptr<UaModel>, v: ptr<Vec<UaVariant>>) -> ptr<UaVariant> {
    var o: Option<ptr<UaVariant>> = vec_grow(UaVariant, v, m[0].h, 1)
    if (o.tag == Option.None) {
        ua_no_memory()
    }
    return o.Some
}

// Une place de plus à la fin de v, à remplir (valable jusqu'au prochain ajout dans v)
fn ua_mnem_slot(m: ptr<UaModel>, v: ptr<Vec<UaMnem>>) -> ptr<UaMnem> {
    var o: Option<ptr<UaMnem>> = vec_grow(UaMnem, v, m[0].h, 1)
    if (o.tag == Option.None) {
        ua_no_memory()
    }
    return o.Some
}

fn ua_no_memory() {
    ua_die("uarch : mémoire refusée\n")
}

fn ua_int(m: ptr<UaModel>, v: ptr<Vec<u64>>, x: u64) {
    vec_push_or_exit(u64, v, m[0].h, x)
}

// Un cœur neuf, ajouté au modèle ; ses champs sont à écrire (ut_uarch_defaults d'abord)
fn ua_new(m: ptr<UaModel>) -> ptr<Uarch> {
    var u: ptr<Uarch> = alloc_or_exit(Uarch, m[0].h, 1)
    map_init(Str, u64, &u[0].cost_index)
    vec_push_or_exit(ptr<Uarch>, &m[0].uarchs, m[0].h, u)
    return u
}

// Le coût de clé key, ajouté à la fin de u.costs et indexé ; ses champs sont à écrire
// (ut_cost_defaults d'abord). Une clé déjà là : refusée, comme un dict Python n'en a qu'une.
fn ua_cost(m: ptr<UaModel>, u: ptr<Uarch>, key: slice<u8>) -> ptr<UaCost> {
    var t: u64 = ua_text(m, key)
    var k: Str
    k.ptr = key.ptr
    k.len = key.len
    if (map_has(Str, u64, &u[0].cost_index, k)) {
        ua_die("uarch : un coût écrit deux fois\n")
    }
    map_put_or_exit(Str, u64, &u[0].cost_index, m[0].h, k, u[0].costs.len)
    var c: ptr<UaCost> = ua_cost_slot(m, &u[0].costs)
    c[0].key = t
    return c
}

fn ua_pair(m: ptr<UaModel>, key: slice<u8>, value: slice<u8>) {
    var p: ptr<UaPair> = ua_pair_slot(m, &m[0].defaults)
    p[0].key = ua_text(m, key)
    p[0].value = ua_text(m, value)
}

// Code 3 : ce que l'outil ne sait pas faire (pas une erreur de l'entrée)
fn ua_die(s: slice<u8>) {
    eprint(s)
    sys_exit_group(3)
}
