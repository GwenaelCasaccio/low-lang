// bootstrap/sim_pipeline.cl : la simulation cycle par cycle d'une boucle, comme
// sim/pipeline.simulate (#947, étape 3, P3), chaque chargement servi par le L1 (la latence de son
// uop). Le front-end vient de sim_front.cl (P4) : le flot des itérations (le corps entier, ou le
// chemin droit d'une boucle qui appelle), la source (LSD, cache d'uops, décodeurs), les blocages du
// cache d'instructions (sim_cache.cl). --pipeline garde les défauts de P3 : 200 itérations, le
// corps entier, le cache d'uops (les décodeurs en grappes sur Gracemont, qui n'en a pas).
//
// Un outil (préfixe sim_) : hors du sous-ensemble gelé, compilé par ir.cl ; f64 y est permis. Le
// corps abaissé vient de sim_lower.cl (LwCtx.out, LwCtx.uops), les aides de sim_analysis.cl.
//
// Les états : une instruction par position du flot (FqCtx.sit, FqCtx.sidx), un uop par rang
// (PqCtx.gbase de la position + k). La ROB et
// l'IDQ sont des intervalles du flot : tout y entre et en sort dans l'ordre.

import std.alloc
import std.json
import std.array
import std.hash
import std.io
import std.map
import std.option
import std.sys
import irarena
import irschema
import irread
import irwrite
import isa
import uacost
import uarch
import sim_lower
import sim_analysis
import sim_cache
import sim_front

const PQ_ITERS = 200        // simulate : iterations = 200
const PQ_NONE = 18446744073709551615
const PQ_PORTS = 64

struct PqCtx {
    a: ptr<AbCtx>
    f: ptr<FqCtx>           // le front-end et le flot (FqCtx.sit, FqCtx.sidx)
    u: ptr<Uarch>
    h: ptr<Heap>
    nb: u64                 // la taille du corps
    n: u64                  // la taille du flot
    ng: u64                 // les uops du flot
    // par indice du corps
    need: ptr<u64>          // max(1, fused_uops)
    branch_at: ptr<u64>     // frontend.branch_uop, PQ_NONE
    software: ptr<u64>      // un prefetch logiciel (prefetch*, prfm*)
    stores: ptr<u64>        // un uop std et aucun uop serial : son retrait écrit dans le L1
    // par position du flot
    gbase: ptr<u64>         // le rang de son premier uop
    rename: ptr<u64>
    retire: ptr<u64>
    // par uop du flot
    upos: ptr<u64>          // sa position dans le flot
    lat: ptr<u64>
    ports: ptr<u64>
    disp: ptr<u64>          // PQ_NONE : pas encore parti
    comp: ptr<u64>          // PQ_NONE : pas encore connu
    port: ptr<u64>
    serial: ptr<u64>
    dstart: ptr<u64>        // ses dépendances : deps[dstart .. dstart + dlen], et leur avance
    dlen: ptr<u64>
    deps: Vec<u64>
    adv: Vec<u64>
    rat: ptr<u64>           // par texte interné : l'uop qui l'écrit en dernier, PQ_NONE
    nrat: u64
    sched: Vec<u64>
    elim: Vec<u64>
    fills: Vec<u64>         // les fins des défauts de L1 en vol
    usage: [u64; 64]
    queued: [u64; 64]
    busy_until: [u64; 64]
    rob_full: u64
    miss_cycles: u64
    miss_load: u64
    cycles: u64
}

fn pq_g(p: ptr<u64>, i: u64) -> u64 {
    unsafe { return p[i] }
}

fn pq_s(p: ptr<u64>, i: u64, x: u64) {
    unsafe { p[i] = x }
}

fn pq_new(q: ptr<PqCtx>, n: u64, x: u64) -> ptr<u64> {
    var p: ptr<u64> = alloc_or_exit(u64, q[0].h, n + 1)
    for (var i: u64 = 0; i < n + 1; i += 1) {
        unsafe { p[i] = x }
    }
    return p
}

fn pq_free(q: ptr<PqCtx>, p: ptr<u64>, n: u64) {
    dealloc(u64, q[0].h, p, n + 1)
}

fn pq_wait_locked(u: ptr<Uarch>) -> bool {
    return u[0].stores_wait_locked
}

fn pq_at_alloc(u: ptr<Uarch>) -> bool {
    return u[0].ports_at_alloc
}

fn pq_uop(q: ptr<PqCtx>, idx: u64, k: u64) -> ptr<LwUop> {
    var li: ptr<LwInstr> = ab_li(q[0].a, idx)
    return ab_uop(q[0].a, li, k)
}

fn pq_starts_with(t: slice<u8>, w: slice<u8>) -> bool {
    if (t.len < w.len) {
        return 0
    }
    return uc_same(t[0..w.len], w)
}

// Le port de mask au plus petit (key[p], p)
fn pq_least(mask: u64, key: ptr<u64>) -> u64 {
    var best: u64 = PQ_NONE
    for (var p: u64 = 0; p < PQ_PORTS; p += 1) {
        if ((mask >> p) & 1 != 0) {
            if (best == PQ_NONE) {
                best = p
            } else if (pq_g(key, p) < pq_g(key, best)) {
                best = p
            }
        }
    }
    return best
}

// --- le corps ----------------------------------------------------------------------------------

fn pq_idx(q: ptr<PqCtx>, p: u64) -> u64 {
    return fq_idx(q[0].f, p)
}

fn pq_it(q: ptr<PqCtx>, p: u64) -> u64 {
    return fq_g(q[0].f[0].sit, p)
}

// Le corps abaissé (par indice) et le flot du front-end f (fq_stream fait)
fn pq_body(q: ptr<PqCtx>) {
    var a: ptr<AbCtx> = q[0].a
    var f: ptr<FqCtx> = q[0].f
    var s: ptr<LwCtx> = a[0].s
    var nb: u64 = s[0].out.len
    q[0].nb = nb
    q[0].need = pq_new(q, nb, 0)
    q[0].branch_at = pq_new(q, nb, PQ_NONE)
    q[0].software = pq_new(q, nb, 0)
    q[0].stores = pq_new(q, nb, 0)
    for (var i: u64 = 0; i < nb; i += 1) {
        var li: ptr<LwInstr> = ab_li(a, i)
        pq_s(q[0].need, i, fq_g(f[0].need, i))
        pq_s(q[0].branch_at, i, ab_branch_uop(a, li))
        if (li[0].count > 0) {
            var m0: slice<u8> = ab_mnemonic(a, li[0].first)
            if (pq_starts_with(m0, "prefetch") || pq_starts_with(m0, "prfm")) {
                pq_s(q[0].software, i, 1)
            }
        }
        var std: u64 = 0
        var locked: u64 = 0
        for (var k: u64 = 0; k < li[0].nuops; k += 1) {
            var u: ptr<LwUop> = ab_uop(a, li, k)
            if (u[0].kind == LW_STD) {
                std = 1
            }
            if (u[0].serial != 0) {
                locked = 1
            }
        }
        if (std == 1 && locked == 0) {
            pq_s(q[0].stores, i, 1)
        }
    }
    q[0].n = f[0].n
    q[0].gbase = pq_new(q, q[0].n, 0)
    var ng: u64 = 0
    for (var p: u64 = 0; p < q[0].n; p += 1) {
        pq_s(q[0].gbase, p, ng)
        var li: ptr<LwInstr> = ab_li(a, pq_idx(q, p))
        ng += li[0].nuops
    }
    q[0].ng = ng
}

// --- les états ---------------------------------------------------------------------------------

// _InstState.complete : la fin de l'instruction en position p, PQ_NONE si un uop n'est pas fini
fn pq_inst_complete(q: ptr<PqCtx>, p: u64) -> u64 {
    var idx: u64 = pq_idx(q, p)
    var li: ptr<LwInstr> = ab_li(q[0].a, idx)
    var g0: u64 = pq_g(q[0].gbase, p)
    var t: u64 = pq_g(q[0].rename, p)
    for (var k: u64 = 0; k < li[0].nuops; k += 1) {
        var c: u64 = pq_g(q[0].comp, g0 + k)
        if (c == PQ_NONE) {
            return PQ_NONE
        }
        if (c > t) {
            t = c
        }
    }
    return t
}

// _UopState.ready_at : quand toutes ses entrées sont là, PQ_NONE si l'une est inconnue
fn pq_ready_at(q: ptr<PqCtx>, g: u64) -> u64 {
    var t: u64 = pq_g(q[0].rename, pq_g(q[0].upos, g)) + 1
    var d0: u64 = pq_g(q[0].dstart, g)
    var dd: ptr<u64> = q[0].deps.data
    var ad: ptr<u64> = q[0].adv.data
    for (var k: u64 = 0; k < pq_g(q[0].dlen, g); k += 1) {
        var c: u64 = pq_g(q[0].comp, pq_g(dd, d0 + k))
        if (c == PQ_NONE) {
            return PQ_NONE
        }
        var late: u64 = pq_g(ad, d0 + k)
        if (c >= late) {
            if (c - late > t) {
                t = c - late
            }
        }
    }
    return t
}

fn pq_alloc(q: ptr<PqCtx>) {
    q[0].rename = pq_new(q, q[0].n, PQ_NONE)
    q[0].retire = pq_new(q, q[0].n, PQ_NONE)
    var ng: u64 = q[0].ng
    q[0].upos = pq_new(q, ng, 0)
    q[0].lat = pq_new(q, ng, 0)
    q[0].ports = pq_new(q, ng, 0)
    q[0].disp = pq_new(q, ng, PQ_NONE)
    q[0].comp = pq_new(q, ng, PQ_NONE)
    q[0].port = pq_new(q, ng, PQ_NONE)
    q[0].serial = pq_new(q, ng, 0)
    q[0].dstart = pq_new(q, ng, 0)
    q[0].dlen = pq_new(q, ng, 0)
    var s: ptr<LwCtx> = q[0].a[0].s
    q[0].nrat = s[0].names.len
    q[0].rat = pq_new(q, q[0].nrat, PQ_NONE)
    q[0].deps.len = 0
    q[0].adv.len = 0
    q[0].sched.len = 0
    q[0].elim.len = 0
    q[0].fills.len = 0
    for (var p: u64 = 0; p < PQ_PORTS; p += 1) {
        q[0].usage[p] = 0
        q[0].queued[p] = 0
        q[0].busy_until[p] = 0
    }
}

fn pq_release(q: ptr<PqCtx>) {
    var nb: u64 = q[0].nb
    var ng: u64 = q[0].ng
    pq_free(q, q[0].need, nb)
    pq_free(q, q[0].branch_at, nb)
    pq_free(q, q[0].software, nb)
    pq_free(q, q[0].stores, nb)
    pq_free(q, q[0].gbase, q[0].n)
    pq_free(q, q[0].rename, q[0].n)
    pq_free(q, q[0].retire, q[0].n)
    pq_free(q, q[0].upos, ng)
    pq_free(q, q[0].lat, ng)
    pq_free(q, q[0].ports, ng)
    pq_free(q, q[0].disp, ng)
    pq_free(q, q[0].comp, ng)
    pq_free(q, q[0].port, ng)
    pq_free(q, q[0].serial, ng)
    pq_free(q, q[0].dstart, ng)
    pq_free(q, q[0].dlen, ng)
    pq_free(q, q[0].rat, q[0].nrat)
}

// --- le renommage ------------------------------------------------------------------------------

// L'avance de la source r d'un uop (pipeline._advance) quand l'uop w l'écrit
fn pq_advance(q: ptr<PqCtx>, u: ptr<LwUop>, r: u64, w: u64) -> u64 {
    if (u[0].late_reg == LW_NONE || u[0].late_reg != r) {
        return 0
    }
    var pidx: u64 = pq_idx(q, pq_g(q[0].upos, w))
    if (ab_reads_late(q[0].a, u, pidx)) {
        return u[0].late_n
    }
    return 0
}

// Les uops de l'instruction en position p, renommés au cycle cycle ; fold : un add replié a déjà
// été exécuté ce cycle. Rend fold.
fn pq_rename_one(q: ptr<PqCtx>, p: u64, cycle: u64, fold0: u64) -> u64 {
    var u: ptr<Uarch> = q[0].u
    var h: ptr<Heap> = q[0].h
    var fold: u64 = fold0
    var idx: u64 = pq_idx(q, p)
    var g0: u64 = pq_g(q[0].gbase, p)
    var li: ptr<LwInstr> = ab_li(q[0].a, idx)
    pq_s(q[0].rename, p, cycle)
    for (var k: u64 = 0; k < li[0].nuops; k += 1) {
        var uop: ptr<LwUop> = ab_uop(q[0].a, li, k)
        var g: u64 = g0 + k
        pq_s(q[0].upos, g, p)
        pq_s(q[0].dstart, g, q[0].deps.len)
        for (var j: u64 = 0; j < uop[0].nsrcs; j += 1) {
            var r: u64 = uop[0].srcs[j]
            var w: u64 = pq_g(q[0].rat, r)
            if (w != PQ_NONE) {
                vec_push_or_exit(u64, &q[0].deps, h, w)
                vec_push_or_exit(u64, &q[0].adv, h, pq_advance(q, uop, r, w))
            }
        }
        for (var j: u64 = 0; j < uop[0].nusrcs; j += 1) {
            vec_push_or_exit(u64, &q[0].deps, h, g0 + uop[0].usrcs[j])
            vec_push_or_exit(u64, &q[0].adv, h, 0)
        }
        var nd: u64 = q[0].deps.len - pq_g(q[0].dstart, g)
        pq_s(q[0].dlen, g, nd)
        var latency: u64 = uop[0].latency
        var ports: u64 = uop[0].ports
        if (uop[0].folded != 0 && fold == 0) {
            fold = 1
            ports = u[0].imm_fold_ports
            latency = 0
        }
        if (k == pq_g(q[0].branch_at, idx) && fq_g(q[0].f[0].taken, p) != 0) {
            if (ports & u[0].taken_branch_ports != 0) {
                ports = ports & u[0].taken_branch_ports
            }
        }
        if (pq_at_alloc(u) && ab_popcount(ports) > 1) {
            ports = 1 << pq_least(ports, &q[0].queued[0])
        }
        if (ab_popcount(ports) == 1) {
            var one: u64 = pq_least(ports, &q[0].queued[0])
            q[0].queued[one] += 1
        }
        pq_s(q[0].lat, g, latency)
        pq_s(q[0].ports, g, ports)
        pq_s(q[0].serial, g, uop[0].serial)
        if (ports != 0) {
            vec_push_or_exit(u64, &q[0].sched, h, g)
        } else if (nd > 0) {
            vec_push_or_exit(u64, &q[0].elim, h, g)
        } else {
            pq_s(q[0].comp, g, cycle)
        }
        for (var j: u64 = 0; j < uop[0].nwrites; j += 1) {
            pq_s(q[0].rat, uop[0].writes[j], g)
        }
    }
    return fold
}

// --- la simulation -----------------------------------------------------------------------------

fn pq_simulate(q: ptr<PqCtx>) {
    var u: ptr<Uarch> = q[0].u
    var h: ptr<Heap> = q[0].h
    var a: ptr<AbCtx> = q[0].a
    var nb: u64 = q[0].nb
    var n: u64 = q[0].n
    var f: ptr<FqCtx> = q[0].f
    var l1: u64 = u[0].load_latency_gpr
    if (u[0].load_latency_vec > l1) {
        l1 = u[0].load_latency_vec
    }
    var idq_uops: u64 = 0
    var rob_head: u64 = 0      // la ROB : les positions [rob_head, next) ; l'IDQ : [next, f.pos)
    var next: u64 = 0
    var rob_uops: u64 = 0
    var serial_until: u64 = 0
    var committed: u64 = 0
    var cycle: u64 = 0
    q[0].rob_full = 0
    q[0].miss_cycles = 0
    q[0].miss_load = 0
    while (f[0].pos < n || next < f[0].pos || rob_head < next) {
        // --- le retrait
        var nr: u64 = 0
        while (rob_head < next && nr < u[0].retire_width) {
            var done: u64 = pq_inst_complete(q, rob_head)
            if (done == PQ_NONE || done > cycle || pq_g(q[0].rename, rob_head) >= cycle) {
                break
            }
            pq_s(q[0].retire, rob_head, cycle)
            var idx: u64 = pq_idx(q, rob_head)
            if (pq_g(q[0].stores, idx) != 0) {
                var after: u64 = cycle
                if (pq_wait_locked(u) && serial_until > cycle) {
                    after = serial_until
                }
                committed = after + u[0].store_commit
            }
            rob_uops -= pq_g(q[0].need, idx)
            rob_head += 1
            nr += 1
        }
        // --- les uops éliminés : prêts dès leurs entrées
        var ke: u64 = 0
        for (var i: u64 = 0; i < q[0].elim.len; i += 1) {
            var g: u64 = ab_get(&q[0].elim, i)
            var t: u64 = pq_g(q[0].rename, pq_g(q[0].upos, g))
            var d0: u64 = pq_g(q[0].dstart, g)
            var dd: ptr<u64> = q[0].deps.data
            var known: u64 = 1
            for (var k: u64 = 0; k < pq_g(q[0].dlen, g); k += 1) {
                var c: u64 = pq_g(q[0].comp, pq_g(dd, d0 + k))
                if (c == PQ_NONE) {
                    known = 0
                } else if (c > t) {
                    t = c
                }
            }
            if (known == 1) {
                pq_s(q[0].comp, g, t)
            } else {
                ab_set(&q[0].elim, ke, g)
                ke += 1
            }
        }
        q[0].elim.len = ke
        // --- le départ (le plus ancien d'abord)
        var free: u64 = 0
        for (var p: u64 = 0; p < u[0].port_count; p += 1) {
            if (q[0].busy_until[p] <= cycle) {
                free = free | (1 << p)
            }
        }
        var kf: u64 = 0
        for (var i: u64 = 0; i < q[0].fills.len; i += 1) {
            var c: u64 = ab_get(&q[0].fills, i)
            if (c > cycle) {
                ab_set(&q[0].fills, kf, c)
                kf += 1
            }
        }
        q[0].fills.len = kf
        for (var i: u64 = 0; i < q[0].sched.len; i += 1) {
            var g: u64 = ab_get(&q[0].sched, i)
            var ready: u64 = pq_ready_at(q, g)
            if (ready == PQ_NONE || ready > cycle) {
                continue
            }
            var ports: u64 = pq_g(q[0].ports, g)
            var choices: u64 = ports & free
            if (choices == 0) {
                continue
            }
            var p: u64 = pq_g(q[0].upos, g)
            var idx: u64 = pq_idx(q, p)
            var k: u64 = g - pq_g(q[0].gbase, p)
            var uop: ptr<LwUop> = pq_uop(q, idx, k)
            var serial: u64 = pq_g(q[0].serial, g)
            if (serial != 0) {
                if (cycle < serial_until || rob_head != p || cycle < committed) {
                    continue
                }
            }
            var lat: u64 = pq_g(q[0].lat, g)
            var miss: u64 = 0
            if (uop[0].kind == LW_LOAD && lat > l1 && uop[0].secondary == 0) {
                miss = 1
            }
            if (miss == 1 && q[0].fills.len >= u[0].fill_buffers) {
                continue
            }
            var port: u64 = pq_least(choices, &q[0].usage[0])
            if (ab_popcount(ports) == 1) {
                q[0].queued[port] -= 1
            }
            free = free ^ (1 << port)      // port est dans free
            q[0].usage[port] += uop[0].busy
            if (uop[0].busy > 1) {
                q[0].busy_until[port] = cycle + uop[0].busy
            }
            var done: u64 = cycle + lat
            pq_s(q[0].port, g, port)
            pq_s(q[0].disp, g, cycle)
            if (serial != 0) {
                serial_until = cycle + serial
            }
            if (miss == 1) {
                vec_push_or_exit(u64, &q[0].fills, h, done)
            }
            if (pq_g(q[0].software, idx) != 0 && uop[0].kind == LW_LOAD) {
                if (cycle + l1 < done) {
                    done = cycle + l1
                }
            }
            pq_s(q[0].comp, g, done)
        }
        var ks: u64 = 0
        for (var i: u64 = 0; i < q[0].sched.len; i += 1) {
            var g: u64 = ab_get(&q[0].sched, i)
            if (pq_g(q[0].disp, g) == PQ_NONE) {
                ab_set(&q[0].sched, ks, g)
                ks += 1
            }
        }
        q[0].sched.len = ks
        // --- le renommage
        var slots: u64 = u[0].issue_width
        var fold: u64 = 0
        while (next < f[0].pos && slots > 0) {
            var idx: u64 = pq_idx(q, next)
            var li: ptr<LwInstr> = ab_li(a, idx)
            var need: u64 = pq_g(q[0].need, idx)
            if (need > slots && slots < u[0].issue_width) {
                break
            }
            if (rob_uops + need > u[0].rob_size) {
                q[0].rob_full += 1
                break
            }
            if (q[0].sched.len + li[0].nuops > u[0].scheduler_size) {
                break
            }
            idq_uops -= need
            if (need >= slots) {
                slots = 0           // Python : slots négatif (un uop plus large que issue_width)
            } else {
                slots -= need
            }
            fold = pq_rename_one(q, next, cycle, fold)
            rob_uops += need
            next += 1
        }
        // --- le front-end
        idq_uops += fq_deliver(f, u[0].idq_size - idq_uops)
        var inflight: u64 = 0
        for (var i: u64 = 0; i < q[0].fills.len; i += 1) {
            if (ab_get(&q[0].fills, i) > cycle) {
                inflight += 1
            }
        }
        if (inflight > 0) {
            q[0].miss_cycles += 1
            q[0].miss_load += inflight
        }
        cycle += 1
    }
    q[0].cycles = cycle
}

fn pq_init(q: ptr<PqCtx>, a: ptr<AbCtx>, f: ptr<FqCtx>) {
    q[0].a = a
    q[0].f = f
    q[0].h = a[0].h
    vec_init(u64, &q[0].deps)
    vec_init(u64, &q[0].adv)
    vec_init(u64, &q[0].sched)
    vec_init(u64, &q[0].elim)
    vec_init(u64, &q[0].fills)
}

// pipeline.simulate du corps abaissé de a (ab_begin fait) sur le cœur u ; pq_release ensuite
fn pq_run(q: ptr<PqCtx>, u: ptr<Uarch>) {
    q[0].u = u
    if (u[0].port_count > PQ_PORTS) {
        lw_refuse("plus de 64 ports")
    }
    pq_body(q)
    if (q[0].nb == 0) {
        lw_refuse("un corps de boucle vide")
    }
    pq_alloc(q)
    pq_simulate(q)
}
