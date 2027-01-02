// bootstrap/uarchdump.cl : les modèles de microarchitecture écrits en texte, comme
// `python -m cpu_lang.uarchdump` (#947).
//
//   cpu-lang build bootstrap/uarchdump.cl -o uarchdump
//   ./uarchdump           // octet pour octet le texte de Python
//   ./uarchdump --variants --lib src/cpu_lang/lib    // les coûts mesurés, comme --variants
//
// Les tables de bootstrap/uarchtab.cl remplissent le modèle (bootstrap/uarch.cl), puis chaque
// cœur s'écrit un champ par ligne, `chemin=valeur`, dans l'ordre des dataclasses de model.py : un
// tuple `chemin=#N` puis ses éléments `chemin[i]`, un dict `chemin=#N` puis ses entrées par clé
// triée `chemin["clé"]`, None, True/False, les flottants comme repr, les textes entre guillemets
// (\ et " échappés), les ensembles de ports `{2 3 10}`. Codes : 3 ce que l'outil ne sait pas
// faire, 4 la sortie refusée par le noyau.
//
// --variants : les fichiers de uops.info des cœurs qui en lisent (bootstrap/uarchjson.cl, dans
// LIB/../uarch/data), chacun `(Variants clé "fichier")`, son en-tête `info` et ses `instructions`,
// dans l'ordre du JSON, les clés de chaque latence aussi. Codes : 2 un fichier absent ou un argument
// faux.
//
// --costs FICHIER.ir : le coût de chaque instruction d'un texte d'IR (relu par irread.cl), pour
// chaque cœur de sa cible, comme `python -m cpu_lang.uarchdump --costs` : `(IrFunction "nom")`,
// puis `I "mnémonique" CŒUR COÛT` (bootstrap/uacost.cl), COÛT étant None, memory ou
// `ports=[{0 1} {5}] latency=L slots=S busy=B serial=K source="..." form="..." note="..."`.

import std.alloc
// std.json avant tout module qui importe std.float (std.io) : sinon le hachage du profil de
// _json_tape (json.profile) change avec l'ordre des imports et la compilation est refusée (#992)
import std.json
import std.args
import std.array
import std.file
import std.float
import std.io
import std.sys
import irarena
import irschema
import irread
import irwrite
import isa
import isatab
import uacost
import uarch
import uarchjson
import uarchtab

// Le chemin d'une ligne, construit morceau par morceau (`caches[1].`, `costs["add"].`)
struct UdPath {
    buf: ptr<u8>
    n: u64
}

const UD_PATH_BYTES = 1024

fn ud_room(p: ptr<UdPath>, more: u64) {
    if (more > UD_PATH_BYTES - p[0].n) {
        ua_die("uarchdump : chemin trop long\n")
    }
}

fn ud_add(p: ptr<UdPath>, s: slice<u8>) {
    ud_room(p, s.len)
    var b: ptr<u8> = p[0].buf
    for (var i: u64 = 0; i < s.len; i += 1) {
        unsafe { b[p[0].n + i] = s[i] }
    }
    p[0].n = p[0].n + s.len
}

fn ud_byte(p: ptr<UdPath>, c: u8) {
    ud_room(p, 1)
    var b: ptr<u8> = p[0].buf
    unsafe { b[p[0].n] = c }
    p[0].n = p[0].n + 1
}

// `[i]`
fn ud_index(p: ptr<UdPath>, i: u64) {
    var text: [u8; 24]
    var n: u64 = num_write_u64(&text[0], i)
    ud_byte(p, '[')
    ud_add(p, text[..n])
    ud_byte(p, ']')
}

// `["clé"]`
fn ud_key(p: ptr<UdPath>, m: ptr<UaModel>, t: u64) {
    var s: slice<u8> = ua_bytes(m, t)
    ud_add(p, "[\"")
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (s[i] == '\\' || s[i] == '"') {
            ud_byte(p, '\\')
        }
        ud_byte(p, s[i])
    }
    ud_add(p, "\"]")
}

fn ud_path(p: ptr<UdPath>) -> slice<u8> {
    unsafe { return slice(p[0].buf, p[0].n) }
}

// --- une ligne : le chemin, le nom du champ, `=`, la valeur ------------------------------------

fn ud_name(w: ptr<Writer>, p: ptr<UdPath>, name: slice<u8>) {
    write_str(w, ud_path(p))
    write_str(w, name)
    write_byte(w, '=')
}

fn ud_int(w: ptr<Writer>, p: ptr<UdPath>, name: slice<u8>, x: u64) {
    ud_name(w, p, name)
    write_u64(w, x)
    write_byte(w, '\n')
}

fn ud_count(w: ptr<Writer>, p: ptr<UdPath>, name: slice<u8>, n: u64) {
    ud_name(w, p, name)
    write_byte(w, '#')
    write_u64(w, n)
    write_byte(w, '\n')
}

fn ud_bool(w: ptr<Writer>, p: ptr<UdPath>, name: slice<u8>, b: bool) {
    ud_name(w, p, name)
    if (b) {
        write_str(w, "True\n")
    } else {
        write_str(w, "False\n")
    }
}

fn ud_none(w: ptr<Writer>, p: ptr<UdPath>, name: slice<u8>) {
    ud_name(w, p, name)
    write_str(w, "None\n")
}

// un flottant donné par les bits de son f64
fn ud_float(w: ptr<Writer>, p: ptr<UdPath>, name: slice<u8>, x: u64) {
    ud_name(w, p, name)
    var text: [u8; 40]
    var n: u64 = float_write_repr_bits(&text[0], x)
    write_str(w, text[..n])
    write_byte(w, '\n')
}

fn ud_quoted(w: ptr<Writer>, m: ptr<UaModel>, t: u64) {
    var s: slice<u8> = ua_bytes(m, t)
    write_byte(w, '"')
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (s[i] == '\\' || s[i] == '"') {
            write_byte(w, '\\')
        }
        write_byte(w, s[i])
    }
    write_byte(w, '"')
}

fn ud_text(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, name: slice<u8>, t: u64) {
    ud_name(w, p, name)
    ud_quoted(w, m, t)
    write_byte(w, '\n')
}

// un texte ou None
fn ud_text_or_none(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, name: slice<u8>, has: bool, t: u64) {
    if (has) {
        ud_text(w, m, p, name, t)
    } else {
        ud_none(w, p, name)
    }
}

// `{2 3 10}`
fn ud_ports(w: ptr<Writer>, mask: u64) {
    write_byte(w, '{')
    var first: bool = 1
    for (var b: u64 = 0; b < 64; b += 1) {
        if ((mask >> b) & 1 != 0) {
            if (!first) {
                write_byte(w, ' ')
            }
            write_u64(w, b)
            first = 0
        }
    }
    write_byte(w, '}')
}

fn ud_mask(w: ptr<Writer>, p: ptr<UdPath>, name: slice<u8>, mask: u64) {
    ud_name(w, p, name)
    ud_ports(w, mask)
    write_byte(w, '\n')
}

// un tuple d'entiers (texts : de textes), `nom=#N` puis `nom[i]=x`
fn ud_ints(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, name: slice<u8>, v: ptr<Vec<u64>>, texts: bool) {
    ud_count(w, p, name, v[0].len)
    var d: ptr<u64> = v[0].data
    var at: u64 = p[0].n
    for (var i: u64 = 0; i < v[0].len; i += 1) {
        ud_add(p, name)
        ud_index(p, i)
        ud_name(w, p, "")
        p[0].n = at
        unsafe { var x: u64 = d[i] }
        if (texts) {
            ud_quoted(w, m, x)
        } else {
            write_u64(w, x)
        }
        write_byte(w, '\n')
    }
}

// --- les dataclasses ---------------------------------------------------------------------------

fn ud_cache(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, c: ptr<UaCache>) {
    ud_text(w, m, p, "name", c[0].name)
    ud_int(w, p, "size", c[0].size)
    ud_int(w, p, "ways", c[0].ways)
    ud_int(w, p, "latency", c[0].latency)
    ud_float(w, p, "fill_bytes_per_cycle", c[0].fill_bytes_per_cycle)
    ud_int(w, p, "shared", c[0].shared)
    ud_float(w, p, "shared_fill", c[0].shared_fill)
}

fn ud_tlb(w: ptr<Writer>, p: ptr<UdPath>, t: ptr<UaTlb>) {
    ud_int(w, p, "l1_4k", t[0].l1_4k)
    ud_int(w, p, "l1_2m", t[0].l1_2m)
    ud_int(w, p, "l1_ways", t[0].l1_ways)
    ud_int(w, p, "stlb", t[0].stlb)
    ud_int(w, p, "stlb_ways", t[0].stlb_ways)
    ud_int(w, p, "stlb_latency", t[0].stlb_latency)
    ud_int(w, p, "walk_latency", t[0].walk_latency)
    ud_int(w, p, "walkers", t[0].walkers)
}

fn ud_cost(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, k: ptr<UaCost>) {
    ud_count(w, p, "ports", k[0].ports.len)
    var d: ptr<u64> = k[0].ports.data
    var at: u64 = p[0].n
    for (var i: u64 = 0; i < k[0].ports.len; i += 1) {
        ud_add(p, "ports")
        ud_index(p, i)
        unsafe { ud_mask(w, p, "", d[i]) }
        p[0].n = at
    }
    ud_int(w, p, "latency", k[0].latency)
    ud_text(w, m, p, "note", k[0].note)
    if (k[0].has_slots) {
        ud_int(w, p, "slots", k[0].slots)
    } else {
        ud_none(w, p, "slots")
    }
    ud_text(w, m, p, "source", k[0].source)
    ud_text(w, m, p, "form", k[0].form)
    ud_int(w, p, "busy", k[0].busy)
    ud_int(w, p, "serial", k[0].serial)
}

// caches=#N, puis caches[i].champ
fn ud_caches(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, u: ptr<Uarch>) {
    ud_count(w, p, "caches", u[0].caches.len)
    var d: ptr<UaCache> = u[0].caches.data
    for (var i: u64 = 0; i < u[0].caches.len; i += 1) {
        ud_add(p, "caches")
        ud_index(p, i)
        ud_byte(p, '.')
        unsafe { ud_cache(w, m, p, &d[i]) }
        p[0].n = 0
    }
}

fn ud_events(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, u: ptr<Uarch>) {
    ud_count(w, p, "pmu_port_events", u[0].pmu_port_events.len)
    var d: ptr<UaEvent> = u[0].pmu_port_events.data
    for (var i: u64 = 0; i < u[0].pmu_port_events.len; i += 1) {
        unsafe { var e: ptr<UaEvent> = &d[i] }
        ud_add(p, "pmu_port_events")
        ud_index(p, i)
        ud_count(w, p, "", 3)
        ud_index(p, 0)
        ud_text(w, m, p, "", e[0].name)
        p[0].n = p[0].n - 3
        ud_index(p, 1)
        ud_int(w, p, "", e[0].config)
        p[0].n = p[0].n - 3
        ud_index(p, 2)
        ud_mask(w, p, "", e[0].ports)
        p[0].n = 0
    }
}

fn ud_classes(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, u: ptr<Uarch>) {
    ud_count(w, p, "port_classes", u[0].port_classes.len)
    var d: ptr<UaClass> = u[0].port_classes.data
    for (var i: u64 = 0; i < u[0].port_classes.len; i += 1) {
        unsafe { var c: ptr<UaClass> = &d[i] }
        ud_add(p, "port_classes")
        ud_key(p, m, c[0].name)
        ud_ints(w, m, p, "", &c[0].units, 0)
        p[0].n = 0
    }
}

fn ud_costs(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, u: ptr<Uarch>) {
    ud_count(w, p, "costs", u[0].costs.len)
    var d: ptr<UaCost> = u[0].costs.data
    for (var i: u64 = 0; i < u[0].costs.len; i += 1) {
        unsafe { var k: ptr<UaCost> = &d[i] }
        ud_add(p, "costs")
        ud_key(p, m, k[0].key)
        ud_byte(p, '.')
        ud_cost(w, m, p, k)
        p[0].n = 0
    }
}

// Les champs d'Uarch, dans l'ordre de model.py (le chemin est vide : champs du premier niveau)
fn ud_uarch(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, u: ptr<Uarch>) {
    write_str(w, "(Uarch ")
    write_str(w, ua_bytes(m, u[0].key))
    write_str(w, ")\n")
    ud_text(w, m, p, "key", u[0].key)
    ud_text(w, m, p, "name", u[0].name)
    ud_text(w, m, p, "description", u[0].description)
    ud_int(w, p, "port_count", u[0].port_count)
    ud_int(w, p, "issue_width", u[0].issue_width)
    ud_int(w, p, "retire_width", u[0].retire_width)
    ud_int(w, p, "rob_size", u[0].rob_size)
    ud_int(w, p, "scheduler_size", u[0].scheduler_size)
    ud_mask(w, p, "load_ports", u[0].load_ports)
    ud_mask(w, p, "store_addr_ports", u[0].store_addr_ports)
    ud_mask(w, p, "store_data_ports", u[0].store_data_ports)
    ud_mask(w, p, "branch_ports", u[0].branch_ports)
    ud_int(w, p, "load_latency_gpr", u[0].load_latency_gpr)
    ud_int(w, p, "load_latency_vec", u[0].load_latency_vec)
    ud_int(w, p, "vector_regs", u[0].vector_regs)
    ud_bool(w, p, "avx512", u[0].avx512)
    ud_text_or_none(w, m, p, "llvm_mcpu", u[0].has_llvm_mcpu, u[0].llvm_mcpu)
    ud_text_or_none(w, m, p, "uops_data", u[0].has_uops_data, u[0].uops_data)
    ud_caches(w, m, p, u)
    ud_int(w, p, "dram_latency", u[0].dram_latency)
    ud_int(w, p, "fill_buffers", u[0].fill_buffers)
    ud_int(w, p, "store_commit", u[0].store_commit)
    ud_int(w, p, "coherence_latency", u[0].coherence_latency)
    ud_int(w, p, "line_transfer", u[0].line_transfer)
    ud_int(w, p, "smt", u[0].smt)
    ud_float(w, p, "cas_retry", u[0].cas_retry)
    ud_float(w, p, "lock_herd", u[0].lock_herd)
    ud_int(w, p, "spawn_cycles", u[0].spawn_cycles)
    ud_int(w, p, "join_cycles", u[0].join_cycles)
    ud_int(w, p, "futex_wait_cycles", u[0].futex_wait_cycles)
    ud_int(w, p, "futex_wake_cycles", u[0].futex_wake_cycles)
    ud_int(w, p, "wake_latency", u[0].wake_latency)
    ud_int(w, p, "forward_fail_penalty", u[0].forward_fail_penalty)
    ud_int(w, p, "locked_reload", u[0].locked_reload)
    ud_bool(w, p, "stores_wait_locked", u[0].stores_wait_locked)
    ud_bool(w, p, "memory_renaming", u[0].memory_renaming)
    ud_bool(w, p, "memory_renaming_in_place", u[0].memory_renaming_in_place)
    ud_front(w, m, p, u)
}

// Le TLB, le front-end, la PMU et ce qui suit
fn ud_front(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, u: ptr<Uarch>) {
    if (u[0].has_dtlb) {
        ud_add(p, "dtlb.")
        ud_tlb(w, p, &u[0].dtlb)
        p[0].n = 0
    } else {
        ud_none(w, p, "dtlb")
    }
    if (u[0].has_l1i) {
        ud_add(p, "l1i.")
        ud_cache(w, m, p, &u[0].l1i)
        p[0].n = 0
    } else {
        ud_none(w, p, "l1i")
    }
    ud_int(w, p, "dsb_uops", u[0].dsb_uops)
    ud_int(w, p, "btb_entries", u[0].btb_entries)
    ud_int(w, p, "dsb_width", u[0].dsb_width)
    ud_int(w, p, "dsb_window_ways", u[0].dsb_window_ways)
    ud_int(w, p, "dsb_way_uops", u[0].dsb_way_uops)
    ud_int(w, p, "dsb_switch_penalty", u[0].dsb_switch_penalty)
    ud_events(w, m, p, u)
    if (u[0].has_pmu_source_events) {
        ud_ints(w, m, p, "pmu_source_events", &u[0].pmu_source_events, 0)
    } else {
        ud_none(w, p, "pmu_source_events")
    }
    ud_ints(w, m, p, "hybrid_with", &u[0].hybrid_with, 1)
    ud_int(w, p, "imm_fold_limit", u[0].imm_fold_limit)
    ud_bool(w, p, "ports_at_alloc", u[0].ports_at_alloc)
    ud_ints(w, m, p, "tage_histories", &u[0].tage_histories, 0)
    ud_int(w, p, "repeat_memory", u[0].repeat_memory)
    ud_float(w, p, "repeat_falloff", u[0].repeat_falloff)
    ud_int(w, p, "override_penalty", u[0].override_penalty)
    ud_float(w, p, "lsd_relock", u[0].lsd_relock)
    ud_mask(w, p, "imm_fold_ports", u[0].imm_fold_ports)
    ud_int(w, p, "decode_width", u[0].decode_width)
    ud_int(w, p, "fetch_bytes", u[0].fetch_bytes)
    ud_int(w, p, "idq_size", u[0].idq_size)
    ud_int(w, p, "lsd_uops", u[0].lsd_uops)
    ud_int(w, p, "taken_per_cycle", u[0].taken_per_cycle)
    ud_int(w, p, "stack_sync_latency", u[0].stack_sync_latency)
    ud_int(w, p, "lsd_taken_per_cycle", u[0].lsd_taken_per_cycle)
    ud_int(w, p, "lsd_jumps_per_cycle", u[0].lsd_jumps_per_cycle)
    ud_mask(w, p, "taken_branch_ports", u[0].taken_branch_ports)
    ud_int(w, p, "mispredict_penalty", u[0].mispredict_penalty)
    ud_int(w, p, "decode_clusters", u[0].decode_clusters)
    ud_bool(w, p, "macro_fusion", u[0].macro_fusion)
    ud_bool(w, p, "next_page_prefetch", u[0].next_page_prefetch)
    ud_int(w, p, "datapath_bits", u[0].datapath_bits)
    ud_text(w, m, p, "pmu_device", u[0].pmu_device)
    ud_ints(w, m, p, "port_names", &u[0].port_names, 1)
    ud_classes(w, m, p, u)
    ud_costs(w, m, p, u)
    ud_ints(w, m, p, "sources", &u[0].sources, 1)
    ud_text(w, m, p, "isa", u[0].isa)
}

fn ud_model(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>) {
    write_str(w, "cpu-lang-uarch 1\n")
    var d: ptr<ptr<Uarch>> = m[0].uarchs.data
    for (var i: u64 = 0; i < m[0].uarchs.len; i += 1) {
        unsafe { ud_uarch(w, m, p, d[i]) }
    }
    ud_text(w, m, p, "default", m[0].default_key)
    ud_count(w, p, "defaults", m[0].defaults.len)
    var q: ptr<UaPair> = m[0].defaults.data
    for (var j: u64 = 0; j < m[0].defaults.len; j += 1) {
        unsafe { var e: ptr<UaPair> = &q[j] }
        ud_add(p, "defaults")
        ud_key(p, m, e[0].key)
        ud_text(w, m, p, "", e[0].value)
        p[0].n = 0
    }
}

// --- les variantes (--variants) ------------------------------------------------------------------

fn ud_int_or_none(w: ptr<Writer>, p: ptr<UdPath>, name: slice<u8>, has: bool, x: u64) {
    if (has) {
        ud_int(w, p, name, x)
    } else {
        ud_none(w, p, name)
    }
}

fn ud_latency(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, l: ptr<UaLatency>) {
    ud_count(w, p, "", l[0].count)
    for (var i: u64 = 0; i < l[0].count; i += 1) {
        var key: u64 = (l[0].order >> (4 * i)) & 15
        if (key == UA_LAT_UPPER_BOUND) {
            ud_ints(w, m, p, uj_lat_name(key), &l[0].upper_bound, 1)
        } else {
            ud_int(w, p, uj_lat_name(key), uj_lat_get(l, key))
        }
    }
}

fn ud_variant(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, v: ptr<UaVariant>) {
    ud_text(w, m, p, "form", v[0].form)
    ud_ints(w, m, p, "operands", &v[0].operands, 1)
    ud_ints(w, m, p, "operand_idx", &v[0].operand_idx, 0)
    ud_ints(w, m, p, "flags_idx", &v[0].flags_idx, 0)
    ud_text(w, m, p, "ports", v[0].ports)
    ud_text_or_none(w, m, p, "ports_indexed", v[0].has_ports_indexed, v[0].ports_indexed)
    ud_int_or_none(w, p, "uops", v[0].has_uops, v[0].uops)
    ud_int_or_none(w, p, "slots", v[0].has_slots, v[0].slots)
    ud_int_or_none(w, p, "slots_indexed", v[0].has_slots_indexed, v[0].slots_indexed)
    ud_count(w, p, "latency", v[0].latency.len)
    var d: ptr<UaLatency> = v[0].latency.data
    var at: u64 = p[0].n
    for (var i: u64 = 0; i < v[0].latency.len; i += 1) {
        ud_add(p, "latency")
        ud_index(p, i)
        unsafe { ud_latency(w, m, p, &d[i]) }
        p[0].n = at
    }
    if (v[0].has_throughput) {
        ud_name(w, p, "throughput")
        var text: [u8; 40]
        var n: u64 = float_write_repr_bits(&text[0], v[0].throughput)
        write_str(w, text[..n])
        write_byte(w, '\n')
    } else {
        ud_none(w, p, "throughput")
    }
}

fn ud_uops(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, x: ptr<UaUops>) {
    ud_count(w, p, "info", x[0].info.len)
    var q: ptr<UaPair> = x[0].info.data
    for (var i: u64 = 0; i < x[0].info.len; i += 1) {
        unsafe { var e: ptr<UaPair> = &q[i] }
        ud_add(p, "info")
        ud_key(p, m, e[0].key)
        ud_text(w, m, p, "", e[0].value)
        p[0].n = 0
    }
    ud_count(w, p, "instructions", x[0].names.len)
    var names: ptr<UaMnem> = x[0].names.data
    var vs: ptr<UaVariant> = x[0].variants.data
    for (var j: u64 = 0; j < x[0].names.len; j += 1) {
        unsafe { var n: ptr<UaMnem> = &names[j] }
        ud_add(p, "instructions")
        ud_key(p, m, n[0].name)
        ud_count(w, p, "", n[0].count)
        var at: u64 = p[0].n
        for (var k: u64 = 0; k < n[0].count; k += 1) {
            ud_index(p, k)
            ud_byte(p, '.')
            unsafe { ud_variant(w, m, p, &vs[n[0].first + k]) }
            p[0].n = at
        }
        p[0].n = 0
    }
}

fn ud_variants(w: ptr<Writer>, m: ptr<UaModel>, p: ptr<UdPath>, lib: slice<u8>) {
    write_str(w, "cpu-lang-uarch-variants 1\n")
    var d: ptr<ptr<Uarch>> = m[0].uarchs.data
    for (var i: u64 = 0; i < m[0].uarchs.len; i += 1) {
        unsafe { var u: ptr<Uarch> = d[i] }
        if (u[0].has_uops_data) {
            var x: ptr<UaUops> = uj_load(m, lib, u[0].uops_data)
            write_str(w, "(Variants ")
            write_str(w, ua_bytes(m, u[0].key))
            write_byte(w, ' ')
            ud_quoted(w, m, u[0].uops_data)
            write_str(w, ")\n")
            ud_uops(w, m, p, x)
        }
    }
}

// --- --costs ------------------------------------------------------------------------------------

// un texte entre guillemets (uarchdump.quoted : un caractère de contrôle refusé)
fn ud_quoted_bytes(w: ptr<Writer>, s: slice<u8>) {
    write_byte(w, '"')
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (s[i] < 32 || s[i] == 127) {
            uc_refuse("un caractère de contrôle dans un texte")
        }
        if (s[i] == '\\' || s[i] == '"') {
            write_byte(w, '\\')
        }
        write_byte(w, s[i])
    }
    write_byte(w, '"')
}

// uarchdump.cost_text
fn ud_cost_text(w: ptr<Writer>, m: ptr<UaModel>, k: ptr<UaCost>) {
    write_str(w, "ports=[")
    var d: ptr<u64> = k[0].ports.data
    for (var i: u64 = 0; i < k[0].ports.len; i += 1) {
        if (i > 0) {
            write_byte(w, ' ')
        }
        unsafe { ud_ports(w, d[i]) }
    }
    write_str(w, "] latency=")
    write_u64(w, k[0].latency)
    write_str(w, " slots=")
    if (k[0].has_slots) {
        write_u64(w, k[0].slots)
    } else {
        write_str(w, "None")
    }
    write_str(w, " busy=")
    write_u64(w, k[0].busy)
    write_str(w, " serial=")
    write_u64(w, k[0].serial)
    write_str(w, " source=")
    ud_quoted(w, m, k[0].source)
    write_str(w, " form=")
    ud_quoted(w, m, k[0].form)
    write_str(w, " note=")
    ud_quoted(w, m, k[0].note)
}

// Les lignes de l'IrInstr h (la i-ième), une par cœur de la cible (cores : leurs rangs). Décodée
// à nouveau pour chaque cœur : uc_chosen change `imul r, imm` en `imul r, r, imm`
fn ud_instr_costs(w: ptr<Writer>, c: ptr<UcCtx>, n: ptr<IrNodes>, h: u64, cores: ptr<Vec<u64>>, i: u64) {
    var m: ptr<UaModel> = c[0].m
    var d: ptr<ptr<Uarch>> = m[0].uarchs.data
    for (var j: u64 = 0; j < cores[0].len; j += 1) {
        var cd: ptr<u64> = cores[0].data
        unsafe { var u: ptr<Uarch> = d[cd[j]] }
        uc_decode(c, n, h)
        var k: u64 = uc_chosen(c, u)
        write_u64(w, i)
        write_byte(w, ' ')
        ud_quoted_bytes(w, c[0].mnemonic)
        write_byte(w, ' ')
        write_str(w, ua_bytes(m, u[0].key))
        write_byte(w, ' ')
        if (k == UC_NONE) {
            write_str(w, "None")
        } else if (k == UC_MEMORY) {
            write_str(w, "memory")
        } else if (k == UC_OUT) {
            ud_cost_text(w, m, &c[0].out)
        } else {
            ud_cost_text(w, m, uc_cost_at(u, k))
        }
        write_byte(w, '\n')
    }
}

// Les instructions d'une liste de nœuds, les boucles aplaties ; rend le rang de la suivante
fn ud_nodes(w: ptr<Writer>, c: ptr<UcCtx>, n: ptr<IrNodes>, cores: ptr<Vec<u64>>, list: u64, i: u64) -> u64 {
    var at: u64 = i
    for (var k: u64 = 0; k < xn_aux(n, list); k += 1) {
        var h: u64 = xn_word(n, list, 1 + k)
        if (xn_kind(n, h) == VK_OBJ && xn_aux(n, h) == c[0].c_instr) {
            ud_instr_costs(w, c, n, h, cores, at)
            at += 1
        } else if (xn_kind(n, h) == VK_OBJ && xn_aux(n, h) == c[0].c_loop) {
            at = ud_nodes(w, c, n, cores, xw_get(n, h, "body"), at)
        }
    }
    return at
}

fn ud_ir_costs(w: ptr<Writer>, m: ptr<UaModel>, lib: slice<u8>, file: ptr<u8>) {
    var (src: ptr<u8>, len: i64) = file_map(file)
    if (len < 0) {
        eprint("uarchdump : lecture impossible\n")
        sys_exit_group(2)
    }
    var n: ptr<IrNodes> = alloc_or_exit(IrNodes, m[0].h, 1)
    xn_init(n)
    xr_schema(n)
    var (prog: u64, version: u64) = xr_program(n, slice(src, u64(len)))
    var t: IsaTab
    is_init(&t, m[0].h)
    isa_tables(&t)
    var c: UcCtx
    uc_init(&c, m, &t, n, lib)
    var target: slice<u8> = xn_text(n, xw_get(n, prog, "target"))
    var cores: Vec<u64>
    vec_init(u64, &cores)
    var d: ptr<ptr<Uarch>> = m[0].uarchs.data
    for (var i: u64 = 0; i < m[0].uarchs.len; i += 1) {
        unsafe { var u: ptr<Uarch> = d[i] }
        var arch: slice<u8> = ua_bytes(m, u[0].isa)
        if (uc_same(arch, target)) {
            vec_push_or_exit(u64, &cores, m[0].h, i)
        }
    }
    write_str(w, "cpu-lang-uarch-costs 1\n")
    var fns: u64 = xw_get(n, prog, "functions")
    for (var i: u64 = 0; i < xn_aux(n, fns); i += 1) {
        var f: u64 = xn_word(n, fns, 1 + i)
        write_str(w, "(IrFunction ")
        var name: slice<u8> = xn_text(n, xw_get(n, f, "name"))
        ud_quoted_bytes(w, name)
        write_str(w, ")\n")
        ud_nodes(w, &c, n, &cores, xw_get(n, f, "body"), 0)
    }
}

fn ud_usage() -> i32 {
    eprint("uarchdump : [--variants --lib LIB | --costs FICHIER.ir --lib LIB]\n")
    return 2
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var a: Args
    args_init(&a, u64(argc), argv)
    var variants: bool = 0
    var costs: bool = 0
    var file: slice<u8> = ""
    var has_lib: bool = 0
    var lib: slice<u8> = ""
    var k: u64 = args_next(&a)
    while (k != ARG_END) {
        if (k == ARG_POS) {
            return ud_usage()
        } else if (args_is(&a, "variants")) {
            variants = 1
        } else if (args_is(&a, "costs")) {
            if (!args_value(&a)) {
                return ud_usage()
            }
            file = a.value
            costs = 1
        } else if (args_is(&a, "lib")) {
            if (!args_value(&a)) {
                return ud_usage()
            }
            lib = a.value
            has_lib = 1
        } else {
            return ud_usage()
        }
        k = args_next(&a)
    }
    if ((variants || costs) && !has_lib || variants && costs) {
        return ud_usage()
    }
    var h: Heap
    if (heap_init(&h, 1 << 30) == 0) {
        ua_no_memory()
    }
    var m: UaModel
    ua_init(&m, &h)
    uarch_tables(&m)
    var p: UdPath
    p.buf = alloc_or_exit(u8, &h, UD_PATH_BYTES)
    p.n = 0
    var out: [u8; 65536]
    var w: Writer
    writer_init(&w, 1, out[..])
    if (costs) {
        ud_ir_costs(&w, &m, lib, file.ptr)
    } else if (variants) {
        ud_variants(&w, &m, &p, lib)
    } else {
        ud_model(&w, &m, &p)
    }
    if (writer_flush(&w) == 0) {
        eprint("uarchdump : écriture impossible\n")
        return 4
    }
    return 0
}
