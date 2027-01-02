// bootstrap/sim_dump.cl : les résultats du simulateur en texte canonique, comme
// `python -m cpu_lang.simdump` (#947, étape 3), octet pour octet.
//
// Un outil (préfixe sim_) : hors du sous-ensemble gelé, compilé par ir.cl.
//   sim_dump --uops FICHIER.ir --lib LIB    l'abaissement de chaque boucle en uops, par cœur (P1)
//   sim_dump --bounds FICHIER.ir --lib LIB  les bornes statiques de chaque boucle, par cœur (P2)
//   sim_dump --pipeline FICHIER.ir --lib LIB  pipeline.simulate sur chaque boucle droite (P3)
//   sim_dump --frontend FICHIER.ir --asm FICHIER.s --lib LIB  le front-end d'analyze_loop (P4) :
//                          le code suivi dans les appelés, sa disposition (le .s du compilateur,
//                          x86-64), le cache d'instructions, la source (LSD, cache d'uops,
//                          décodeurs), puis pipeline.simulate ; mode synthétique, sans interpréteur
// Ce que l'outil ne sait pas encore faire est refusé (code 3), jamais écrit autrement.

import std.alloc
import std.json
import std.args
import std.array
import std.file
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
import std.float
import sim_lower
import sim_analysis
import sim_pipeline
import sim_cache
import sim_front
import sim_code
import elf

const SD_UOPS = 1
const SD_BOUNDS = 2
const SD_PIPELINE = 3
const SD_FRONTEND = 4
const SD_RECORDED = 2       // simdump.RECORDED : les enregistrements des 2 dernières itérations

struct SdLoop {
    mode: u64           // SD_UOPS, SD_BOUNDS, SD_PIPELINE ou SD_FRONTEND
    pq: ptr<PqCtx>
    fq: ptr<FqCtx>
    hf: ptr<HcFetch>
    cq: ptr<CqCtx>
    stext: slice<u8>      // le .s du compilateur (SD_FRONTEND, x86-64)
    has_asm: u64
    on_a64: u64
    f: u64              // la fonction en cours (handle de l'arène)
    ab: ptr<AbCtx>
    hs: Vec<u64>        // les instructions de la boucle (IrLoop.instrs), des handles de l'arène
    targets: Vec<u64>   // targets[i] = 1 : un label (IrLoop.labels) désigne l'instruction i, i > 0
    pending: u64        // un label vient d'être vu : il désigne la prochaine instruction
    c_label: u64
}

fn sd_quoted(w: ptr<Writer>, s: slice<u8>) {
    write_byte(w, '"')
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (s[i] < 32 || s[i] == 127) {
            lw_refuse("un caractère de contrôle dans un texte")
        }
        if (s[i] == '\\' || s[i] == '"') {
            write_byte(w, '\\')
        }
        write_byte(w, s[i])
    }
    write_byte(w, '"')
}

fn sd_bool(w: ptr<Writer>, b: u64) {
    if (b != 0) {
        write_str(w, "True")
    } else {
        write_str(w, "False")
    }
}

fn sd_ports(w: ptr<Writer>, mask: u64) {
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

// Une liste de textes internés : ["a" "b"]
fn sd_names(w: ptr<Writer>, s: ptr<LwCtx>, xs: ptr<u64>, n: u64) {
    write_byte(w, '[')
    for (var i: u64 = 0; i < n; i += 1) {
        if (i > 0) {
            write_byte(w, ' ')
        }
        unsafe { var k: u64 = xs[i] }
        var t: slice<u8> = lw_name(s, k)
        sd_quoted(w, t)
    }
    write_byte(w, ']')
}

fn sd_kind(w: ptr<Writer>, k: u64) {
    if (k == LW_LOAD) {
        write_str(w, "load")
    } else if (k == LW_EXEC) {
        write_str(w, "exec")
    } else if (k == LW_STA) {
        write_str(w, "sta")
    } else if (k == LW_STD) {
        write_str(w, "std")
    } else {
        write_str(w, "elim")
    }
}

// simdump.uop_text
fn sd_uop(w: ptr<Writer>, s: ptr<LwCtx>, u: ptr<LwUop>) {
    write_str(w, "U ")
    sd_kind(w, u[0].kind)
    write_str(w, " ports=")
    sd_ports(w, u[0].ports)
    write_str(w, " latency=")
    write_u64(w, u[0].latency)
    write_str(w, " srcs=")
    sd_names(w, s, &u[0].srcs[0], u[0].nsrcs)
    write_str(w, " uops=[")
    for (var i: u64 = 0; i < u[0].nusrcs; i += 1) {
        if (i > 0) {
            write_byte(w, ' ')
        }
        write_u64(w, u[0].usrcs[i])
    }
    write_str(w, "] writes=")
    sd_names(w, s, &u[0].writes[0], u[0].nwrites)
    write_str(w, " secondary=")
    sd_bool(w, u[0].secondary)
    write_str(w, " busy=")
    write_u64(w, u[0].busy)
    write_str(w, " serial=")
    write_u64(w, u[0].serial)
    write_str(w, " late={")
    if (u[0].late_reg != LW_NONE) {
        var t: slice<u8> = lw_name(s, u[0].late_reg)
        sd_quoted(w, t)
        write_str(w, ": ")
        write_u64(w, u[0].late_n)
    }
    write_str(w, "} after=")
    if (u[0].after == LW_RENAMED) {
        sd_quoted(w, "renamed store")
    } else {
        var a: slice<u8> = lw_name(s, u[0].after)
        sd_quoted(w, a)
    }
    write_str(w, " folded=")
    sd_bool(w, u[0].folded)
    write_byte(w, '\n')
}

// simdump.lowered_lines : le corps abaissé dans s.out
fn sd_body(w: ptr<Writer>, s: ptr<LwCtx>) {
    var d: ptr<LwInstr> = s[0].out.data
    var ud: ptr<LwUop> = s[0].uops.data
    for (var i: u64 = 0; i < s[0].out.len; i += 1) {
        unsafe { var li: ptr<LwInstr> = &d[i] }
        write_str(w, "L [")
        for (var k: u64 = 0; k < li[0].count; k += 1) {
            if (k > 0) {
                write_byte(w, ' ')
            }
            write_u64(w, li[0].first + k)
        }
        write_str(w, "] fused=")
        write_u64(w, li[0].fused)
        write_str(w, " modeled=")
        sd_bool(w, li[0].modeled)
        write_str(w, " measured=")
        sd_bool(w, li[0].measured)
        write_str(w, " renamed=")
        sd_bool(w, li[0].renamed)
        write_byte(w, '\n')
        for (var k: u64 = 0; k < li[0].nnotes; k += 1) {
            write_str(w, "N ")
            var t: slice<u8> = lw_name(s, li[0].notes[k])
            sd_quoted(w, t)
            write_byte(w, '\n')
        }
        for (var k: u64 = 0; k < li[0].nuops; k += 1) {
            unsafe { var u: ptr<LwUop> = &ud[li[0].uop0 + k] }
            sd_uop(w, s, u)
        }
    }
}

fn sd_float(w: ptr<Writer>, x: f64) {
    var b: [u8; 64]
    var k: u64 = float_write_repr(&b[0], x)
    write_str(w, b[0..k])
}

// simdump._bounds : les lignes head (B ou W), G, R (préfixées) du corps abaissé, avec les poids de a
fn sd_bounds_of(w: ptr<Writer>, a: ptr<AbCtx>, u: ptr<Uarch>, head: slice<u8>, prefix: slice<u8>) {
    var s: ptr<LwCtx> = a[0].s
    ab_port_bound(a)
    ab_frontend_bound(a, u)
    ab_dependency_bound(a)
    write_str(w, head)
    write_str(w, " ports=")
    sd_float(w, a[0].pb)
    write_byte(w, ' ')
    sd_ports(w, a[0].pset)
    write_str(w, " frontend=")
    sd_float(w, a[0].fb)
    write_str(w, " deps=")
    sd_float(w, a[0].db)
    write_str(w, " chain=[")
    var first: u64 = 1
    for (var i: u64 = 0; i < s[0].out.len; i += 1) {
        if (ab_get(&a[0].mark, i) != 0) {
            if (first == 0) {
                write_byte(w, ' ')
            }
            write_u64(w, i)
            first = 0
        }
    }
    write_str(w, "]\n")
    write_str(w, prefix)
    write_str(w, "G {")
    for (var j: u64 = 0; j < a[0].order.len; j += 1) {
        if (j > 0) {
            write_str(w, ", ")
        }
        var t: slice<u8> = lw_name(s, ab_get(&a[0].order, j))
        sd_quoted(w, t)
        write_str(w, ": ")
        sd_float(w, ab_growth(a, j))
    }
    write_str(w, "}\n")
    ab_rename_traits(a)
    write_str(w, prefix)
    write_str(w, "R merges=")
    sd_float(w, a[0].rn_merges)
    write_str(w, " false=")
    sd_float(w, a[0].rn_false)
    write_str(w, " eliminated=")
    sd_float(w, a[0].rn_elim)
    write_byte(w, '\n')
}

// simdump.bounds_lines : les bornes par défaut, ce que la boucle porte, puis les bornes pondérées
fn sd_bounds(w: ptr<Writer>, lp: ptr<SdLoop>, u: ptr<Uarch>) {
    var a: ptr<AbCtx> = lp[0].ab
    var s: ptr<LwCtx> = a[0].s
    ab_begin(a, lp[0].hs.data)
    sd_bounds_of(w, a, u, "B", "")
    ab_carried(a, lp[0].f)
    write_str(w, "C ")
    sd_names(w, s, a[0].ids.data, a[0].ids.len)
    write_byte(w, '\n')
    ab_synthetic(a, u)
    sd_bounds_of(w, a, u, "W", "W")
    ab_end(a)
}

// Un dict de ports trié : {p: X, ...}, les ports p où has[p] != 0
fn sd_port_dict(w: ptr<Writer>, x: ptr<f64>, has: ptr<u64>, n: u64) {
    write_byte(w, '{')
    var first: u64 = 1
    for (var p: u64 = 0; p < n; p += 1) {
        if (pq_g(has, p) != 0) {
            if (first == 0) {
                write_str(w, ", ")
            }
            write_u64(w, p)
            write_str(w, ": ")
            unsafe { var v: f64 = x[p] }
            sd_float(w, v)
            first = 0
        }
    }
    write_byte(w, '}')
}

fn sd_fadd(x: ptr<f64>, i: u64, d: f64) {
    unsafe { x[i] = x[i] + d }
}

// Les ports des uops partis de l'instruction en position p : busy fois chacun (ports), une fois (uops)
fn sd_record_ports(w: ptr<Writer>, q: ptr<PqCtx>, p: u64, busy: u64) {
    var idx: u64 = pq_idx(q, p)
    var li: ptr<LwInstr> = ab_li(q[0].a, idx)
    var g0: u64 = pq_g(q[0].gbase, p)
    write_byte(w, '[')
    var first: u64 = 1
    for (var k: u64 = 0; k < li[0].nuops; k += 1) {
        if (pq_g(q[0].disp, g0 + k) != PQ_NONE) {
            var times: u64 = 1
            if (busy == 1) {
                var u: ptr<LwUop> = ab_uop(q[0].a, li, k)
                times = u[0].busy
            }
            for (var j: u64 = 0; j < times; j += 1) {
                if (first == 0) {
                    write_byte(w, ' ')
                }
                write_u64(w, pq_g(q[0].port, g0 + k))
                first = 0
            }
        }
    }
    write_byte(w, ']')
}

// simdump.result_lines : le résultat de pipeline.simulate (pq_run fait), puis pipeline._summarize
fn sd_result(w: ptr<Writer>, q: ptr<PqCtx>, u: ptr<Uarch>, iters: u64) {
    var a: ptr<AbCtx> = q[0].a
    var h: ptr<Heap> = a[0].h
    var nb: u64 = q[0].nb
    var np: u64 = u[0].port_count
    var ends: ptr<u64> = pq_new(q, iters, 0)
    for (var p: u64 = 0; p < q[0].n; p += 1) {
        var it: u64 = pq_it(q, p)
        if (pq_g(q[0].retire, p) > pq_g(ends, it)) {
            pq_s(ends, it, pq_g(q[0].retire, p))
        }
    }
    var start: u64 = iters / 2
    var span: u64 = iters - 1 - start
    var cpi: f64 = ab_ratio(pq_g(ends, iters - 1), pq_g(ends, start), span)
    write_str(w, "S iterations=")
    write_u64(w, iters)
    write_str(w, " cycles=")
    write_u64(w, q[0].cycles)
    write_str(w, " cpi=")
    sd_float(w, cpi)
    write_str(w, " fetch_stall=")
    write_u64(w, q[0].f[0].stall_cycles)
    write_str(w, " rob_full=")
    write_u64(w, q[0].rob_full)
    write_str(w, " miss_cycles=")
    write_u64(w, q[0].miss_cycles)
    write_str(w, " miss_load=")
    write_u64(w, q[0].miss_load)
    write_str(w, "\nE [")
    for (var it: u64 = 0; it < iters; it += 1) {
        if (it > 0) {
            write_byte(w, ' ')
        }
        write_u64(w, pq_g(ends, it))
    }
    write_str(w, "]\n")
    // l'usage des ports sur la moitié stable
    var niter: u64 = iters - start
    var one: f64 = 1.0
    var den: f64 = f64(niter)
    var inv: f64 = one / den
    var usage: ptr<f64> = alloc_or_exit(f64, h, nb * np + 1)
    var uhas: ptr<u64> = pq_new(q, nb * np, 0)
    var totals: ptr<f64> = alloc_or_exit(f64, h, np + 1)
    var thas: ptr<u64> = pq_new(q, np, 0)
    var disp: ptr<f64> = alloc_or_exit(f64, h, np + 1)
    var dhas: ptr<u64> = pq_new(q, np, 0)
    for (var i: u64 = 0; i < nb * np + 1; i += 1) {
        unsafe { usage[i] = 0.0 }
    }
    for (var i: u64 = 0; i < np + 1; i += 1) {
        unsafe { totals[i] = 0.0 }
        unsafe { disp[i] = 0.0 }
    }
    for (var p: u64 = 0; p < q[0].n; p += 1) {
        if (pq_it(q, p) < start) {
            continue
        }
        var idx: u64 = pq_idx(q, p)
        var li: ptr<LwInstr> = ab_li(a, idx)
        var g0: u64 = pq_g(q[0].gbase, p)
        for (var k: u64 = 0; k < li[0].nuops; k += 1) {
            if (pq_g(q[0].disp, g0 + k) != PQ_NONE) {
                var uop: ptr<LwUop> = ab_uop(a, li, k)
                var port: u64 = pq_g(q[0].port, g0 + k)
                for (var j: u64 = 0; j < uop[0].busy; j += 1) {
                    sd_fadd(usage, idx * np + port, inv)
                    pq_s(uhas, idx * np + port, 1)
                    sd_fadd(totals, port, inv)
                    pq_s(thas, port, 1)
                }
            }
        }
        for (var k: u64 = 0; k < li[0].nuops; k += 1) {
            if (pq_g(q[0].disp, g0 + k) != PQ_NONE) {
                var port: u64 = pq_g(q[0].port, g0 + k)
                sd_fadd(disp, port, inv)
                pq_s(dhas, port, 1)
            }
        }
    }
    write_str(w, "P ")
    sd_port_dict(w, totals, thas, np)
    write_str(w, "\nD ")
    sd_port_dict(w, disp, dhas, np)
    write_byte(w, '\n')
    for (var i: u64 = 0; i < nb; i += 1) {
        write_str(w, "Q ")
        write_u64(w, i)
        write_byte(w, ' ')
        unsafe { var ui: ptr<f64> = &usage[i * np] }
        unsafe { var hi: ptr<u64> = &uhas[i * np] }
        sd_port_dict(w, ui, hi, np)
        write_byte(w, '\n')
    }
    for (var p: u64 = 0; p < q[0].n; p += 1) {
        if (pq_it(q, p) + SD_RECORDED < iters) {
            continue
        }
        var idx: u64 = pq_idx(q, p)
        var li: ptr<LwInstr> = ab_li(a, idx)
        var g0: u64 = pq_g(q[0].gbase, p)
        var first: u64 = PQ_NONE
        for (var k: u64 = 0; k < li[0].nuops; k += 1) {
            var d: u64 = pq_g(q[0].disp, g0 + k)
            if (d != PQ_NONE && (first == PQ_NONE || d < first)) {
                first = d
            }
        }
        write_str(w, "I ")
        write_u64(w, pq_it(q, p))
        write_byte(w, ' ')
        write_u64(w, idx)
        write_byte(w, ' ')
        write_u64(w, pq_g(q[0].rename, p))
        write_byte(w, ' ')
        if (first == PQ_NONE) {
            write_str(w, "None")
        } else {
            write_u64(w, first)
        }
        write_byte(w, ' ')
        write_u64(w, pq_inst_complete(q, p))
        write_byte(w, ' ')
        write_u64(w, pq_g(q[0].retire, p))
        write_byte(w, ' ')
        sd_record_ports(w, q, p, 1)
        write_byte(w, ' ')
        sd_record_ports(w, q, p, 0)
        write_byte(w, '\n')
    }
    dealloc(f64, h, usage, nb * np + 1)
    dealloc(f64, h, totals, np + 1)
    dealloc(f64, h, disp, np + 1)
    pq_free(q, uhas, nb * np)
    pq_free(q, thas, np)
    pq_free(q, dhas, np)
    pq_free(q, ends, iters)
    pq_release(q)
}

// simdump.pipeline_lines : pipeline.simulate avec ses défauts (le corps entier, le cache d'uops)
fn sd_pipeline(w: ptr<Writer>, lp: ptr<SdLoop>, u: ptr<Uarch>) {
    var a: ptr<AbCtx> = lp[0].ab
    var q: ptr<PqCtx> = lp[0].pq
    var f: ptr<FqCtx> = lp[0].fq
    ab_begin(a, lp[0].hs.data)
    f[0].u = u
    fq_units(f)
    if (f[0].nb == 0) {
        lw_refuse("un corps de boucle vide")
    }
    fq_stream(f, PQ_ITERS, f[0].need, FQ_NONE)
    fq_begin(f, FQ_DSB, lp[0].hf, 0, 0)
    pq_run(q, u)
    sd_result(w, q, u, PQ_ITERS)
    fq_end(f)
    fq_free_stream(f)
    fq_free_units(f)
    ab_end(a)
}

// analysis.lsd_replayable : les sauts, branches et appels de la boucle laissent le LSD la rejouer
fn sd_replayable(lp: ptr<SdLoop>, pos: ptr<u64>) -> u64 {
    var q: ptr<CqCtx> = lp[0].cq
    var a: ptr<AbCtx> = lp[0].ab
    var n: ptr<IrNodes> = q[0].n
    for (var k: u64 = q[0].callees_at; k < q[0].ins.len; k += 1) {
        if (cq_g(&q[0].owner, k) == q[0].f) {
            return 0                       // récursif
        }
    }
    for (var k: u64 = 0; k < q[0].ins.len; k += 1) {
        var in_loop: bool = k < q[0].loop_size
        var in_callee: bool = k >= q[0].callees_at
        if (!in_loop && !in_callee) {
            continue
        }
        var h: u64 = cq_g(&q[0].ins, k)
        if (!cq_is(q, h, IS_SET_CONTROL)) {
            continue
        }
        unsafe { var wk: f64 = a[0].w[pos[k]] }
        if (wk <= 0.0) {
            continue                       // jamais exécutée
        }
        if (in_loop && cq_is_back_edge(q, k)) {
            continue
        }
        var m: slice<u8> = cq_mnemonic(q, h)
        if (in_callee && !cq_same(m, "call") && !cq_same(m, "ret")) {
            return 0                       // pas straight
        }
        if (cq_is(q, h, IS_SET_BRANCHES) || cq_same(m, "ret")) {
            continue
        }
        if (cq_is(q, h, IS_SET_JUMPS) && !cq_has_table(q, h)) {
            continue
        }
        if (cq_same(m, "call")) {
            var t: u64 = cq_label_node(q, h)
            if (t != 0) {
                var callee: slice<u8> = xn_text(n, t)
                if (cq_function(q, callee) != CQ_NONE) {
                    continue
                }
            }
        }
        return 0
    }
    return 1
}

fn sd_source(w: ptr<Writer>, src: u64) {
    if (src == FQ_LSD) {
        write_str(w, "lsd")
    } else if (src == FQ_DSB) {
        write_str(w, "dsb")
    } else {
        write_str(w, "mite")
    }
}

// Un CodeFetch chauffé deux fois sur order[0..no]
fn sd_fetch(lp: ptr<SdLoop>, u: ptr<Uarch>, lo: ptr<u64>, hi: ptr<u64>, order: ptr<u64>, no: u64) {
    hc_fetch_init(lp[0].hf, lp[0].ab[0].h, u, lo, hi)
    hc_warm(lp[0].hf, order, no)
    hc_warm(lp[0].hf, order, no)
}

// simdump.frontend_lines : le front-end d'analyze_loop, sans interpréteur
fn sd_frontend(w: ptr<Writer>, lp: ptr<SdLoop>, lnode: u64, u: ptr<Uarch>) {
    var q: ptr<CqCtx> = lp[0].cq
    var a: ptr<AbCtx> = lp[0].ab
    var s: ptr<LwCtx> = a[0].s
    var f: ptr<FqCtx> = lp[0].fq
    var h: ptr<Heap> = a[0].h
    if (cq_loop_code(q, lp[0].f, lnode) != 0) {
        write_str(w, "X ")
        var msg: slice<u8> = cq_error(q)
        sd_quoted(w, msg)
        write_byte(w, '\n')
    }
    var ni: u64 = q[0].ins.len
    var targets: Vec<u64>
    vec_init(u64, &targets)
    cq_targets(q, &targets)
    lw_body(s, u, q[0].ins.data, targets.data, ni)
    vec_free(u64, &targets, h)
    if (u[0].stack_sync_latency != 0) {
        cq_stack_syncs(q, s, u[0].stack_sync_latency)
    }
    var nb: u64 = s[0].out.len
    if (nb == 0) {
        lw_refuse("un corps de boucle vide")
    }
    // position : instruction du code -> entrée du corps
    var pos: ptr<u64> = fq_new(h, ni, 0)
    for (var b: u64 = 0; b < nb; b += 1) {
        var li: ptr<LwInstr> = ab_li(a, b)
        for (var k: u64 = 0; k < li[0].count; k += 1) {
            fq_s(pos, li[0].first + k, b)
        }
    }
    ab_begin(a, q[0].ins.data)
    // le chemin droit (les appelés suivis), en entrées du corps
    var path: Vec<u64>
    vec_init(u64, &path)
    var has_path: u64 = 0
    if (q[0].loop_size < ni && cq_straight_path(q) == 1) {
        has_path = 1
        for (var j: u64 = 0; j < q[0].path.len; j += 1) {
            var b: u64 = fq_g(pos, cq_g(&q[0].path, j))
            var li: ptr<LwInstr> = ab_li(a, b)
            if (path.len == 0 || fq_vg(&path, path.len - 1) != b || li[0].count == 1) {
                vec_push_or_exit(u64, &path, h, b)
            }
        }
        for (var b: u64 = 0; b < nb; b += 1) {
            unsafe { a[0].w[b] = 0.0 }
        }
        for (var j: u64 = 0; j < path.len; j += 1) {
            var b: u64 = fq_vg(&path, j)
            unsafe { a[0].w[b] = a[0].w[b] + 1.0 }
        }
    }
    var np: u64 = FQ_NONE
    if (has_path == 1) {
        np = path.len
    }
    // la disposition
    if (lp[0].on_a64 == 1) {
        cq_layout_a64(q)
    } else {
        if (lp[0].has_asm == 0) {
            lw_refuse("la disposition x86-64 demande le .s du compilateur (--asm)")
        }
        if (cq_layout_x86(q, lp[0].stext) != 0) {
            lw_refuse("le .s ne correspond pas aux fonctions de l'IR")
        }
    }
    write_str(w, "K code=")
    write_u64(w, ni)
    write_str(w, " loop=")
    write_u64(w, q[0].loop_size)
    write_str(w, " body=")
    write_u64(w, nb)
    write_str(w, " owners=[")
    for (var j: u64 = 0; j < q[0].callees.len; j += 1) {
        if (j > 0) {
            write_byte(w, ' ')
        }
        var cn: slice<u8> = xn_text(q[0].n, xw_get(q[0].n, cq_g(&q[0].callees, j), "name"))
        sd_quoted(w, cn)
    }
    write_str(w, "]\n")
    if (has_path == 1) {
        write_str(w, "H [")
        for (var j: u64 = 0; j < path.len; j += 1) {
            if (j > 0) {
                write_byte(w, ' ')
            }
            write_u64(w, fq_vg(&path, j))
        }
        write_str(w, "]\n")
    }
    write_str(w, "O [")
    for (var k: u64 = 0; k < ni; k += 1) {
        if (k > 0) {
            write_byte(w, ' ')
        }
        write_u64(w, cq_g(&q[0].off, k))
    }
    write_str(w, "]\nN [")
    for (var k: u64 = 0; k < ni; k += 1) {
        if (k > 0) {
            write_byte(w, ' ')
        }
        write_u64(w, cq_g(&q[0].len, k))
    }
    write_str(w, "]\n")
    // icache : les lignes de chaque entrée, footprint, cold_pass
    f[0].u = u
    fq_units(f)
    fq_set_spans(f, &q[0].off, &q[0].len)
    var lo: ptr<u64> = fq_new(h, nb, 0)
    var hi: ptr<u64> = fq_new(h, nb, 0)
    for (var b: u64 = 0; b < nb; b += 1) {
        var sb: u64 = fq_g(f[0].sstart, b)
        var eb: u64 = fq_g(f[0].send, b) - 1
        var lb: u64 = sb / 64
        var hb: u64 = eb / 64
        fq_s(lo, b, lb)
        fq_s(hi, b, hb)
    }
    var all: Vec<u64>
    vec_init(u64, &all)
    var uops: u64 = 0
    var sites: u64 = 0
    var owners: Vec<u64>
    vec_init(u64, &owners)
    for (var b: u64 = 0; b < nb; b += 1) {
        unsafe { var wb: f64 = a[0].w[b] }
        if (wb <= 0.0) {
            continue
        }
        for (var ln: u64 = fq_g(lo, b); ln <= fq_g(hi, b); ln += 1) {
            var dup: bool = 0
            for (var j: u64 = 0; j < all.len; j += 1) {
                if (fq_vg(&all, j) == ln) {
                    dup = 1
                }
            }
            if (!dup) {
                vec_push_or_exit(u64, &all, h, ln)
            }
        }
        uops += fq_g(f[0].need, b)
        var li: ptr<LwInstr> = ab_li(a, b)
        for (var k: u64 = 0; k < li[0].count; k += 1) {
            if (cq_is(q, cq_g(&q[0].ins, li[0].first + k), IS_SET_CONTROL)) {
                sites += 1
            }
        }
        var o: u64 = cq_g(&q[0].owner, li[0].first)
        var dup: bool = 0
        for (var j: u64 = 0; j < owners.len; j += 1) {
            if (fq_vg(&owners, j) == o) {
                dup = 1
            }
        }
        if (!dup) {
            vec_push_or_exit(u64, &owners, h, o)
        }
    }
    var nsets: u64 = 1
    var l1i_lines: u64 = 0
    var l1i_ways: u64 = 0
    if (u[0].has_l1i) {
        var isz: u64 = u[0].l1i.size
        var iw: u64 = 64 * u[0].l1i.ways
        nsets = isz / iw
        l1i_lines = isz / 64
        l1i_ways = u[0].l1i.ways
    }
    var worst: u64 = 0
    for (var j: u64 = 0; j < all.len; j += 1) {
        var c: u64 = 0
        for (var i: u64 = 0; i < all.len; i += 1) {
            var li0: u64 = fq_vg(&all, i)
            var lj0: u64 = fq_vg(&all, j)
            var set_i: u64 = li0 % nsets
            var set_j: u64 = lj0 % nsets
            if (set_i == set_j) {
                c += 1
            }
        }
        if (c > worst) {
            worst = c
        }
    }
    var fits_l1i: u64 = 0
    if (l1i_lines == 0 || (all.len <= l1i_lines && worst <= l1i_ways)) {
        fits_l1i = 1
    }
    var fits_dsb: u64 = 0
    if (u[0].dsb_uops > 0 && uops <= u[0].dsb_uops) {
        fits_dsb = 1
    }
    var fits_btb: u64 = 0
    if (u[0].btb_entries == 0 || sites <= u[0].btb_entries) {
        fits_btb = 1
    }
    var cold_lines: u64 = 0
    var cold_cycles: u64 = 0
    if (u[0].has_l1i) {
        hc_fetch_init(lp[0].hf, h, u, lo, hi)
        var per: u64 = nb
        if (has_path == 1) {
            per = path.len
        }
        for (var j: u64 = 0; j < per; j += 1) {
            var b: u64 = j
            if (has_path == 1) {
                b = fq_vg(&path, j)
            }
            cold_cycles += hc_stall(lp[0].hf, b)
        }
        cold_lines = lp[0].hf[0].misses
        hc_fetch_free(lp[0].hf)
    }
    write_str(w, "F bytes=")
    write_u64(w, all.len * 64)
    write_str(w, " lines=")
    write_u64(w, all.len)
    write_str(w, " uops=")
    write_u64(w, uops)
    write_str(w, " branches=")
    write_u64(w, sites)
    write_str(w, " functions=")
    write_u64(w, owners.len)
    write_str(w, " worst_set=")
    write_u64(w, worst)
    write_str(w, " l1i=")
    sd_bool(w, fits_l1i)
    write_str(w, " dsb=")
    sd_bool(w, fits_dsb)
    write_str(w, " btb=")
    sd_bool(w, fits_btb)
    write_str(w, " cold_lines=")
    write_u64(w, cold_lines)
    write_str(w, " cold_cycles=")
    write_u64(w, cold_cycles)
    write_byte(w, '\n')
    vec_free(u64, &all, h)
    vec_free(u64, &owners, h)
    // l'ordre de chauffe du cache d'instructions : les chemins des itérations (ou le corps, une fois)
    var use_fetch: u64 = 0
    var order: Vec<u64>
    vec_init(u64, &order)
    if (fits_l1i == 0 && u[0].has_l1i) {
        use_fetch = 1
        if (has_path == 1) {
            for (var it: u64 = 0; it < PQ_ITERS; it += 1) {
                for (var j: u64 = 0; j < path.len; j += 1) {
                    vec_push_or_exit(u64, &order, h, fq_vg(&path, j))
                }
            }
        } else {
            for (var b: u64 = 0; b < nb; b += 1) {
                vec_push_or_exit(u64, &order, h, b)
            }
        }
    }
    // la source
    var loop_uops: u64 = 0
    for (var b: u64 = 0; b < nb; b += 1) {
        loop_uops += fq_g(f[0].need, b)
    }
    var replayable: u64 = sd_replayable(lp, pos)
    var taken: ptr<f64> = alloc_or_exit(f64, h, nb + 1)
    fq_taken_per_iter(f, path.data, np, taken)
    var nways: u64 = fq_dsb_overflow(f, a[0].w, taken)
    var source: u64 = FQ_DSB
    if (u[0].lsd_uops != 0 && replayable == 1 && loop_uops <= u[0].lsd_uops && nways == 0) {
        source = FQ_LSD
    } else if (u[0].dsb_uops == 0 || fits_dsb == 0) {
        source = FQ_MITE
    }
    var use_ways: u64 = 0
    if (source == FQ_DSB) {
        use_ways = 1
    }
    fq_stream(f, PQ_ITERS, path.data, np)
    if (use_fetch == 1) {
        sd_fetch(lp, u, lo, hi, order.data, order.len)
    }
    fq_begin(f, source, lp[0].hf, use_fetch, use_ways)
    var delivery: f64 = fq_delivery(f, PQ_ITERS)
    fq_end(f)
    if (use_fetch == 1) {
        hc_fetch_free(lp[0].hf)
    }
    write_str(w, "T [")
    for (var b: u64 = 0; b < nb; b += 1) {
        if (b > 0) {
            write_byte(w, ' ')
        }
        unsafe { var tb: f64 = taken[b] }
        sd_float(w, tb)
    }
    write_str(w, "]\nW {")
    var firstw: bool = 1
    for (var b: u64 = 0; b < nb; b += 1) {
        if (fq_g(f[0].way_w, b) != FQ_NONE) {
            if (!firstw) {
                write_str(w, ", ")
            }
            firstw = 0
            write_u64(w, b)
            write_str(w, ": ")
            write_u64(w, fq_g(f[0].way_w, b))
            write_byte(w, ' ')
            write_u64(w, fq_g(f[0].way_n, b))
        }
    }
    write_str(w, "}\nV source=")
    sd_source(w, source)
    write_str(w, " replayable=")
    sd_bool(w, replayable)
    write_str(w, " delivery=")
    sd_float(w, delivery)
    write_byte(w, '\n')
    // pipeline.simulate, avec un front-end neuf
    if (use_fetch == 1) {
        sd_fetch(lp, u, lo, hi, order.data, order.len)
    }
    fq_begin(f, source, lp[0].hf, use_fetch, use_ways)
    var qq: ptr<PqCtx> = lp[0].pq
    pq_run(qq, u)
    sd_result(w, qq, u, PQ_ITERS)
    fq_end(f)
    if (use_fetch == 1) {
        hc_fetch_free(lp[0].hf)
    }
    fq_free_stream(f)
    fq_free_units(f)
    dealloc(f64, h, taken, nb + 1)
    dealloc(u64, h, lo, nb + 1)
    dealloc(u64, h, hi, nb + 1)
    dealloc(u64, h, pos, ni + 1)
    vec_free(u64, &order, h)
    vec_free(u64, &path, h)
    ab_end(a)
}

// IrLoop.instrs et IrLoop.labels : les instructions de la liste de nœuds l, aplaties
fn sd_flatten(c: ptr<UcCtx>, n: ptr<IrNodes>, h: ptr<Heap>, lp: ptr<SdLoop>, l: u64) {
    for (var k: u64 = 0; k < xn_aux(n, l); k += 1) {
        var x: u64 = xn_word(n, l, 1 + k)
        if (xn_kind(n, x) != VK_OBJ) {
            lw_refuse("un nœud de boucle inconnu")
        }
        var cls: u64 = xn_aux(n, x)
        if (cls == c[0].c_instr) {
            vec_push_or_exit(u64, &lp[0].hs, h, x)
            vec_push_or_exit(u64, &lp[0].targets, h, lp[0].pending)
            lp[0].pending = 0
        } else if (cls == c[0].c_loop || cls == lp[0].c_label) {
            sd_target(lp, h)
            if (cls == c[0].c_loop) {
                sd_flatten(c, n, h, lp, xw_get(n, x, "body"))
            }
        } else {
            lw_refuse("un nœud de boucle inconnu")
        }
    }
}

// Un label désigne l'instruction qui suit (la prochaine poussée), sauf la première
fn sd_target(lp: ptr<SdLoop>, h: ptr<Heap>) {
    if (lp[0].hs.len > 0) {
        lp[0].pending = 1
    }
}

// Les boucles de la liste de nœuds l, dans l'ordre d'IrFunction.loops (une boucle, puis celles
// de son corps) ; k : le rang de la prochaine
fn sd_loops(w: ptr<Writer>, s: ptr<LwCtx>, cores: ptr<Vec<u64>>, lp: ptr<SdLoop>, l: u64, k: u64) -> u64 {
    var c: ptr<UcCtx> = s[0].c
    var n: ptr<IrNodes> = s[0].n
    var m: ptr<UaModel> = c[0].m
    var at: u64 = k
    for (var j: u64 = 0; j < xn_aux(n, l); j += 1) {
        var x: u64 = xn_word(n, l, 1 + j)
        if (xn_kind(n, x) == VK_OBJ && xn_aux(n, x) == c[0].c_loop) {
            lp[0].hs.len = 0
            lp[0].targets.len = 0
            lp[0].pending = 0
            var body: u64 = xw_get(n, x, "body")
            sd_flatten(c, n, s[0].h, lp, body)
            var label: slice<u8> = xn_text(n, xw_get(n, x, "label"))
            var d: ptr<ptr<Uarch>> = m[0].uarchs.data
            for (var i: u64 = 0; i < cores[0].len; i += 1) {
                var cd: ptr<u64> = cores[0].data
                unsafe { var u: ptr<Uarch> = d[cd[i]] }
                write_str(w, "(IrLoop ")
                write_u64(w, at)
                write_byte(w, ' ')
                sd_quoted(w, label)
                write_byte(w, ' ')
                write_str(w, ua_bytes(m, u[0].key))
                write_str(w, ")\n")
                if (lp[0].mode == SD_FRONTEND) {
                    sd_frontend(w, lp, x, u)
                    continue
                }
                lw_body(s, u, lp[0].hs.data, lp[0].targets.data, lp[0].hs.len)
                if (lp[0].mode == SD_UOPS) {
                    sd_body(w, s)
                } else if (lp[0].mode == SD_BOUNDS) {
                    sd_bounds(w, lp, u)
                } else {
                    sd_pipeline(w, lp, u)
                }
            }
            at = sd_loops(w, s, cores, lp, body, at + 1)
        }
    }
    return at
}

// Le texte du fichier path (le .s), ou la sortie (code 2)
fn sd_map_text(path: ptr<u8>) -> slice<u8> {
    var (sa: ptr<u8>, sl: i64) = file_map(path)
    if (sl < 0) {
        eprint("simdump : lecture impossible du .s\n")
        sys_exit_group(2)
    }
    var t: slice<u8> = slice(sa, u64(sl))
    return t
}

// Les boucles du fichier, abaissées (SD_UOPS) ou bornées (SD_BOUNDS)
fn sd_run(w: ptr<Writer>, m: ptr<UaModel>, lib: slice<u8>, file: ptr<u8>, mode: u64, stext: ptr<u8>, has_asm: u64) {
    var (src: ptr<u8>, len: i64) = file_map(file)
    if (len < 0) {
        eprint("simdump : lecture impossible\n")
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
    var s: ptr<LwCtx> = alloc_or_exit(LwCtx, m[0].h, 1)
    lw_init(s, &c, n)
    var lp: SdLoop
    vec_init(u64, &lp.hs)
    vec_init(u64, &lp.targets)
    lp.c_label = xr_class(n, "IrLabel")
    lp.mode = mode
    lp.ab = alloc_or_exit(AbCtx, m[0].h, 1)
    ab_init(lp.ab, s)
    var fq: FqCtx
    var hf: HcFetch
    var cq: CqCtx
    lp.fq = &fq
    lp.hf = &hf
    lp.cq = &cq
    fq_init(lp.fq, lp.ab)
    lp.pq = alloc_or_exit(PqCtx, m[0].h, 1)
    pq_init(lp.pq, lp.ab, lp.fq)
    cq_init(lp.cq, n, m[0].h, &t, prog)
    var target: slice<u8> = xn_text(n, xw_get(n, prog, "target"))
    lp.on_a64 = 0
    if (uc_same(target, "aarch64")) {
        lp.on_a64 = 1
    }
    lp.has_asm = has_asm
    lp.stext = ""
    if (has_asm == 1) {
        lp.stext = sd_map_text(stext)
    }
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
    if (mode == SD_UOPS) {
        write_str(w, "cpu-lang-sim-uops 1\n")
    } else if (mode == SD_BOUNDS) {
        write_str(w, "cpu-lang-sim-bounds 1\n")
    } else if (mode == SD_PIPELINE) {
        write_str(w, "cpu-lang-sim-pipeline 1\n")
    } else {
        write_str(w, "cpu-lang-sim-frontend 1\n")
    }
    var fns: u64 = xw_get(n, prog, "functions")
    for (var i: u64 = 0; i < xn_aux(n, fns); i += 1) {
        var f: u64 = xn_word(n, fns, 1 + i)
        write_str(w, "(IrFunction ")
        var name: slice<u8> = xn_text(n, xw_get(n, f, "name"))
        sd_quoted(w, name)
        write_str(w, ")\n")
        lp.f = f
        sd_loops(w, s, &cores, &lp, xw_get(n, f, "body"), 0)
    }
}

fn sd_usage() -> i32 {
    eprint("simdump : --uops|--bounds|--pipeline|--frontend FICHIER.ir [--asm FICHIER.s] --lib LIB\n")
    return 2
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var a: Args
    args_init(&a, u64(argc), argv)
    var file: slice<u8> = ""
    var has_file: bool = 0
    var mode: u64 = 0
    var has_lib: bool = 0
    var stext: slice<u8> = ""
    var has_asm: u64 = 0
    var lib: slice<u8> = ""
    var k: u64 = args_next(&a)
    while (k != ARG_END) {
        if (k == ARG_POS) {
            return sd_usage()
        } else if (args_is(&a, "uops") || args_is(&a, "bounds") || args_is(&a, "pipeline") || args_is(&a, "frontend")) {
            if (has_file) {
                return sd_usage()
            }
            mode = SD_BOUNDS
            if (args_is(&a, "uops")) {
                mode = SD_UOPS
            } else if (args_is(&a, "pipeline")) {
                mode = SD_PIPELINE
            } else if (args_is(&a, "frontend")) {
                mode = SD_FRONTEND
            }
            if (!args_value(&a)) {
                return sd_usage()
            }
            file = a.value
            has_file = 1
        } else if (args_is(&a, "asm")) {
            if (!args_value(&a)) {
                return sd_usage()
            }
            stext = a.value
            has_asm = 1
        } else if (args_is(&a, "lib")) {
            if (!args_value(&a)) {
                return sd_usage()
            }
            lib = a.value
            has_lib = 1
        } else {
            return sd_usage()
        }
        k = args_next(&a)
    }
    if (!has_file || !has_lib) {
        return sd_usage()
    }
    var h: Heap
    if (heap_init(&h, 1 << 30) == 0) {
        ua_no_memory()
    }
    var m: UaModel
    ua_init(&m, &h)
    uarch_tables(&m)
    var out: [u8; 65536]
    var w: Writer
    writer_init(&w, 1, out[..])
    sd_run(&w, &m, lib, file.ptr, mode, stext.ptr, has_asm)
    if (writer_flush(&w) == 0) {
        eprint("simdump : écriture impossible\n")
        return 4
    }
    return 0
}
