// bootstrap/sim_pipeline.cl : la simulation cycle par cycle d'une boucle, comme
// sim/pipeline.simulate (#947, étape 3, P3), avec ses défauts : 200 itérations, le corps entier à
// chaque itération (une boucle droite), le cache d'uops (les décodeurs en grappes sur un cœur qui
// n'en a pas, Gracemont), chaque chargement servi par le L1 (la latence de son uop).
//
// Un outil (préfixe sim_) : hors du sous-ensemble gelé, compilé par ir.cl ; f64 y est permis. Le
// corps abaissé vient de sim_lower.cl (LwCtx.out, LwCtx.uops), les aides de sim_analysis.cl.
//
// Les états : une instruction par position du flot (itération * taille du corps + indice), un uop
// par PQ rang (itération * uops d'une itération + premier uop de l'instruction + k). La ROB et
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

const PQ_ITERS = 200        // simulate : iterations = 200
const PQ_NONE = 18446744073709551615
const PQ_PORTS = 64

struct PqCtx {
    a: ptr<AbCtx>
    u: ptr<Uarch>
    h: ptr<Heap>
    nb: u64                 // la taille du corps
    nu: u64                 // les uops d'une itération
    n: u64                  // la taille du flot (PQ_ITERS * nb)
    ng: u64                 // les uops du flot (PQ_ITERS * nu)
    // par indice du corps
    uoff: ptr<u64>          // le premier uop de l'instruction dans l'itération
    need: ptr<u64>          // max(1, fused_uops)
    branch_at: ptr<u64>     // frontend.branch_uop, PQ_NONE
    software: ptr<u64>      // un prefetch logiciel (prefetch*, prfm*)
    stores: ptr<u64>        // un uop std et aucun uop serial : son retrait écrit dans le L1
    // par position du flot
    taken: ptr<u64>
    rename: ptr<u64>
    retire: ptr<u64>
    ready: ptr<u64>         // décodeurs en grappes : l'instruction est décodée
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
    starts: Vec<u64>        // décodeurs en grappes : les débuts de blocs
    qs: ptr<u64>            // leurs files : 2 entrées (début, fin, bloc) par grappe
    qn: ptr<u64>
    next_block: u64
    usage: [u64; 64]
    queued: [u64; 64]
    busy_until: [u64; 64]
    fpos: u64               // le front-end : la prochaine position à livrer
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

fn pq_body(q: ptr<PqCtx>) {
    var a: ptr<AbCtx> = q[0].a
    var s: ptr<LwCtx> = a[0].s
    var t: ptr<IsaTab> = ab_isa(a)
    var nb: u64 = s[0].out.len
    q[0].nb = nb
    q[0].uoff = pq_new(q, nb, 0)
    q[0].need = pq_new(q, nb, 0)
    q[0].branch_at = pq_new(q, nb, PQ_NONE)
    q[0].software = pq_new(q, nb, 0)
    q[0].stores = pq_new(q, nb, 0)
    var branch: ptr<u64> = pq_new(q, nb, 0)
    var always: ptr<u64> = pq_new(q, nb, 0)
    var nu: u64 = 0
    for (var i: u64 = 0; i < nb; i += 1) {
        var li: ptr<LwInstr> = ab_li(a, i)
        pq_s(q[0].uoff, i, nu)
        nu += li[0].nuops
        var f: u64 = li[0].fused
        if (f < 1) {
            f = 1
        }
        pq_s(q[0].need, i, f)
        pq_s(q[0].branch_at, i, ab_branch_uop(a, li))
        for (var k: u64 = 0; k < li[0].count; k += 1) {
            var m: slice<u8> = ab_mnemonic(a, li[0].first + k)
            if (is_in(t, m, IS_SET_CONTROL)) {
                pq_s(branch, i, 1)
                if (!is_in(t, m, IS_SET_BRANCHES)) {
                    pq_s(always, i, 1)
                }
            }
        }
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
    q[0].nu = nu
    q[0].n = PQ_ITERS * nb
    q[0].ng = PQ_ITERS * nu
    // frontend.taken_flags : le corps entier à chaque itération, la branche de la dernière entrée
    // saute (à l'itération suivante, ou à la fin du flot), une autre seulement si elle saute
    // toujours (jmp, call, ret)
    q[0].taken = pq_new(q, q[0].n, 0)
    for (var p: u64 = 0; p < q[0].n; p += 1) {
        var idx: u64 = p % nb
        if (pq_g(branch, idx) != 0) {
            if (pq_g(always, idx) != 0 || idx + 1 == nb) {
                pq_s(q[0].taken, p, 1)
            }
        }
    }
    pq_free(q, branch, nb)
    pq_free(q, always, nb)
}

// --- le front-end ------------------------------------------------------------------------------

fn pq_dsb(q: ptr<PqCtx>, room0: u64) -> u64 {
    var u: ptr<Uarch> = q[0].u
    var room: u64 = room0
    var out: u64 = 0
    var uops: u64 = 0
    var taken: u64 = 0
    var width: u64 = u[0].dsb_width
    while (q[0].fpos < q[0].n) {
        var need: u64 = pq_g(q[0].need, q[0].fpos % q[0].nb)
        var lim: u64 = width
        if (room < lim) {
            lim = room
        }
        if (uops + need > lim && out > 0) {
            break
        }
        if (need > room) {
            break
        }
        out += need
        uops += need
        room -= need
        q[0].fpos += 1
        if (pq_g(q[0].taken, q[0].fpos - 1) != 0) {
            taken += 1
            if (taken >= u[0].taken_per_cycle) {
                break
            }
        }
    }
    return out
}

// FrontEnd._clusters sans disposition du code : un bloc par branche prise, un morceau par bloc
fn pq_clusters_init(q: ptr<PqCtx>) {
    var u: ptr<Uarch> = q[0].u
    q[0].ready = pq_new(q, q[0].n, 0)
    q[0].starts.len = 0
    vec_push_or_exit(u64, &q[0].starts, q[0].h, 0)
    for (var k: u64 = 0; k < q[0].n; k += 1) {
        if (pq_g(q[0].taken, k) != 0) {
            vec_push_or_exit(u64, &q[0].starts, q[0].h, k + 1)
        }
    }
    q[0].qs = pq_new(q, u[0].decode_clusters * 6, 0)
    q[0].qn = pq_new(q, u[0].decode_clusters, 0)
    q[0].next_block = 0
}

fn pq_clusters_end(q: ptr<PqCtx>) {
    var u: ptr<Uarch> = q[0].u
    pq_free(q, q[0].ready, q[0].n)
    pq_free(q, q[0].qs, u[0].decode_clusters * 6)
    pq_free(q, q[0].qn, u[0].decode_clusters)
}

// La file c : retire son premier morceau
fn pq_pop(q: ptr<PqCtx>, c: u64) {
    var b: u64 = c * 6
    pq_s(q[0].qs, b, pq_g(q[0].qs, b + 3))
    pq_s(q[0].qs, b + 1, pq_g(q[0].qs, b + 4))
    pq_s(q[0].qs, b + 2, pq_g(q[0].qs, b + 5))
    pq_s(q[0].qn, c, pq_g(q[0].qn, c) - 1)
}

fn pq_clusters(q: ptr<PqCtx>, room0: u64) -> u64 {
    var u: ptr<Uarch> = q[0].u
    var nq: u64 = u[0].decode_clusters
    var n: u64 = q[0].n
    var ns: u64 = q[0].starts.len
    var j: u64 = q[0].next_block
    if (j < ns) {
        var st: u64 = ab_get(&q[0].starts, j)
        if (st < n) {
            var c: u64 = j % nq
            var len: u64 = pq_g(q[0].qn, c)
            if (len < 2) {
                var end: u64 = n
                if (j + 1 < ns) {
                    end = ab_get(&q[0].starts, j + 1)
                }
                var at: u64 = c * 6 + len * 3
                pq_s(q[0].qs, at, st)
                pq_s(q[0].qs, at + 1, end)
                pq_s(q[0].qs, at + 2, j)
                pq_s(q[0].qn, c, len + 1)
                q[0].next_block = j + 1
            }
        }
    }
    for (var c: u64 = 0; c < nq; c += 1) {
        var decoded: u64 = 0
        var b: u64 = c * 6
        while (pq_g(q[0].qn, c) > 0) {
            var p: u64 = pq_g(q[0].qs, b)
            var end: u64 = pq_g(q[0].qs, b + 1)
            var blk: u64 = pq_g(q[0].qs, b + 2)
            while (p < end && decoded + 1 <= u[0].decode_width) {
                pq_s(q[0].ready, p, 1)
                decoded += 1
                p += 1
            }
            if (p < end) {
                pq_s(q[0].qs, b, p)
                break
            }
            pq_pop(q, c)
            if (pq_g(q[0].qn, c) == 0) {
                break
            }
            if (pq_g(q[0].qs, b + 2) != blk) {
                break
            }
        }
    }
    var room: u64 = room0
    var out: u64 = 0
    while (q[0].fpos < n) {
        if (pq_g(q[0].ready, q[0].fpos) == 0) {
            break
        }
        var need: u64 = pq_g(q[0].need, q[0].fpos % q[0].nb)
        if (need > room) {
            break
        }
        out += need
        room -= need
        q[0].fpos += 1
    }
    return out
}

// --- les états ---------------------------------------------------------------------------------

// _InstState.complete : la fin de l'instruction en position p, PQ_NONE si un uop n'est pas fini
fn pq_inst_complete(q: ptr<PqCtx>, p: u64) -> u64 {
    var idx: u64 = p % q[0].nb
    var li: ptr<LwInstr> = ab_li(q[0].a, idx)
    var g0: u64 = (p / q[0].nb) * q[0].nu + pq_g(q[0].uoff, idx)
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
    pq_free(q, q[0].uoff, nb)
    pq_free(q, q[0].need, nb)
    pq_free(q, q[0].branch_at, nb)
    pq_free(q, q[0].software, nb)
    pq_free(q, q[0].stores, nb)
    pq_free(q, q[0].taken, q[0].n)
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
    var pidx: u64 = pq_g(q[0].upos, w) % q[0].nb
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
    var idx: u64 = p % q[0].nb
    var g0: u64 = (p / q[0].nb) * q[0].nu + pq_g(q[0].uoff, idx)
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
        if (k == pq_g(q[0].branch_at, idx) && pq_g(q[0].taken, p) != 0) {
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
    var dsb: u64 = 0
    if (u[0].dsb_uops != 0) {
        dsb = 1
    } else {
        pq_clusters_init(q)
    }
    var l1: u64 = u[0].load_latency_gpr
    if (u[0].load_latency_vec > l1) {
        l1 = u[0].load_latency_vec
    }
    var idq_uops: u64 = 0
    var rob_head: u64 = 0      // la ROB : les positions [rob_head, next) ; l'IDQ : [next, fpos)
    var next: u64 = 0
    var rob_uops: u64 = 0
    var serial_until: u64 = 0
    var committed: u64 = 0
    var cycle: u64 = 0
    q[0].fpos = 0
    q[0].rob_full = 0
    q[0].miss_cycles = 0
    q[0].miss_load = 0
    while (q[0].fpos < n || next < q[0].fpos || rob_head < next) {
        // --- le retrait
        var nr: u64 = 0
        while (rob_head < next && nr < u[0].retire_width) {
            var done: u64 = pq_inst_complete(q, rob_head)
            if (done == PQ_NONE || done > cycle || pq_g(q[0].rename, rob_head) >= cycle) {
                break
            }
            pq_s(q[0].retire, rob_head, cycle)
            var idx: u64 = rob_head % nb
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
            var idx: u64 = p % nb
            var k: u64 = g - (p / nb) * q[0].nu - pq_g(q[0].uoff, idx)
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
        while (next < q[0].fpos && slots > 0) {
            var idx: u64 = next % nb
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
        if (dsb == 1) {
            idq_uops += pq_dsb(q, u[0].idq_size - idq_uops)
        } else {
            idq_uops += pq_clusters(q, u[0].idq_size - idq_uops)
        }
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
    if (dsb == 0) {
        pq_clusters_end(q)
    }
}

fn pq_init(q: ptr<PqCtx>, a: ptr<AbCtx>) {
    q[0].a = a
    q[0].h = a[0].h
    vec_init(u64, &q[0].deps)
    vec_init(u64, &q[0].adv)
    vec_init(u64, &q[0].sched)
    vec_init(u64, &q[0].elim)
    vec_init(u64, &q[0].fills)
    vec_init(u64, &q[0].starts)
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
