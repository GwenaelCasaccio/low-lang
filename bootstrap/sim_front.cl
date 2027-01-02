// bootstrap/sim_front.cl : le front-end de sim/frontend.py (FrontEnd : LSD, cache d'uops et ses
// voies, décodeurs avec fenêtres d'octets ou en grappes, attente des lignes de code), et ses
// aides d'analysis : taken_per_iter, dsb_overflow, delivery_cycles (#947, étape 3, P4).
//
// Un outil (préfixe sim_) : hors du sous-ensemble gelé, compilé par ir.cl. Le flot : une position
// par instruction exécutée (FqCtx.sit : son itération, FqCtx.sidx : son indice dans le corps).
// Aucune mauvaise prédiction ici (stop, late : vides) : le prédicteur viendra avec P5.

import std.alloc
import std.array
import std.io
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

const FQ_NONE = 18446744073709551615
const FQ_DSB = 1
const FQ_MITE = 2
const FQ_LSD = 3
const FQ_WINDOW = 64

struct FqCtx {
    a: ptr<AbCtx>
    u: ptr<Uarch>
    h: ptr<Heap>
    nb: u64
    n: u64
    // le flot
    sit: ptr<u64>
    sidx: ptr<u64>
    // par indice du corps (frontend.units)
    need: ptr<u64>
    branch: ptr<u64>
    always: ptr<u64>
    jump: ptr<u64>
    spans: u64              // 1 : sstart, send connus
    sstart: ptr<u64>
    send: ptr<u64>
    // les voies du cache d'uops (dsb_overflow), FQ_NONE : hors d'une fenêtre qui déborde
    way_w: ptr<u64>
    way_n: ptr<u64>
    // par position
    taken: ptr<u64>
    ready: ptr<u64>
    next_stop: ptr<u64>
    // l'état
    source: u64
    clustered: u64
    pos: u64
    fetch: ptr<HcFetch>
    has_fetch: u64
    checked: u64
    stall_left: u64
    stall_cycles: u64
    use_ways: u64
    wc_win: Vec<u64>        // WayCache : les fenêtres, et pour chacune ses voies tenues
    wc_cnt: Vec<u64>
    wc_held: Vec<u64>       // fenêtre i : wc_held[i * ways .. i * ways + wc_cnt[i]]
    draw: u64
    cur_w: u64
    cur_n: u64
    missed: u64
    on_decoders: u64
    switches: u64
    // les décodeurs en grappes
    starts: Vec<u64>
    block: Vec<u64>
    qs: ptr<u64>
    qn: ptr<u64>
    next_block: u64
    clusters_ready: u64
}

fn fq_g(p: ptr<u64>, i: u64) -> u64 {
    unsafe { return p[i] }
}

fn fq_s(p: ptr<u64>, i: u64, x: u64) {
    unsafe { p[i] = x }
}

fn fq_new(h: ptr<Heap>, n: u64, x: u64) -> ptr<u64> {
    var p: ptr<u64> = alloc_or_exit(u64, h, n + 1)
    for (var i: u64 = 0; i < n + 1; i += 1) {
        unsafe { p[i] = x }
    }
    return p
}

fn fq_vg(v: ptr<Vec<u64>>, i: u64) -> u64 {
    var d: ptr<u64> = v[0].data
    unsafe { return d[i] }
}

fn fq_init(f: ptr<FqCtx>, a: ptr<AbCtx>) {
    f[0].a = a
    f[0].h = a[0].h
    vec_init(u64, &f[0].wc_win)
    vec_init(u64, &f[0].wc_cnt)
    vec_init(u64, &f[0].wc_held)
    vec_init(u64, &f[0].starts)
    vec_init(u64, &f[0].block)
}

// frontend.units : pour chaque entrée du corps abaissé de a
fn fq_units(f: ptr<FqCtx>) {
    var a: ptr<AbCtx> = f[0].a
    var s: ptr<LwCtx> = a[0].s
    var t: ptr<IsaTab> = ab_isa(a)
    var nb: u64 = s[0].out.len
    f[0].nb = nb
    f[0].need = fq_new(f[0].h, nb, 0)
    f[0].branch = fq_new(f[0].h, nb, 0)
    f[0].always = fq_new(f[0].h, nb, 0)
    f[0].jump = fq_new(f[0].h, nb, 0)
    for (var i: u64 = 0; i < nb; i += 1) {
        var li: ptr<LwInstr> = ab_li(a, i)
        var need: u64 = li[0].fused
        if (need < 1) {
            need = 1
        }
        fq_s(f[0].need, i, need)
        for (var k: u64 = 0; k < li[0].count; k += 1) {
            var m: slice<u8> = ab_mnemonic(a, li[0].first + k)
            if (is_in(t, m, IS_SET_CONTROL)) {
                fq_s(f[0].branch, i, 1)
                if (!is_in(t, m, IS_SET_BRANCHES)) {
                    fq_s(f[0].always, i, 1)
                }
            }
            if (is_in(t, m, IS_SET_JUMPS)) {
                unsafe { var hh: u64 = a[0].hs[li[0].first + k] }
                var n: ptr<IrNodes> = s[0].n
                if (xn_kind(n, xw_get(n, hh, "table")) != VK_OBJ) {
                    fq_s(f[0].jump, i, 1)
                }
            }
        }
    }
    f[0].spans = 0
    f[0].way_w = fq_new(f[0].h, nb, FQ_NONE)
    f[0].way_n = fq_new(f[0].h, nb, FQ_NONE)
}

// Les octets [start, end) de chaque entrée (analysis : layout.offsets et lengths des instructions)
fn fq_set_spans(f: ptr<FqCtx>, off: ptr<Vec<u64>>, len: ptr<Vec<u64>>) {
    var a: ptr<AbCtx> = f[0].a
    f[0].sstart = fq_new(f[0].h, f[0].nb, 0)
    f[0].send = fq_new(f[0].h, f[0].nb, 0)
    for (var i: u64 = 0; i < f[0].nb; i += 1) {
        var li: ptr<LwInstr> = ab_li(a, i)
        var first: u64 = li[0].first
        var last: u64 = li[0].first + li[0].count - 1
        fq_s(f[0].sstart, i, fq_vg(off, first))
        fq_s(f[0].send, i, fq_vg(off, last) + fq_vg(len, last))
    }
    f[0].spans = 1
}

fn fq_free_units(f: ptr<FqCtx>) {
    var nb: u64 = f[0].nb
    dealloc(u64, f[0].h, f[0].need, nb + 1)
    dealloc(u64, f[0].h, f[0].branch, nb + 1)
    dealloc(u64, f[0].h, f[0].always, nb + 1)
    dealloc(u64, f[0].h, f[0].jump, nb + 1)
    dealloc(u64, f[0].h, f[0].way_w, nb + 1)
    dealloc(u64, f[0].h, f[0].way_n, nb + 1)
    if (f[0].spans == 1) {
        dealloc(u64, f[0].h, f[0].sstart, nb + 1)
        dealloc(u64, f[0].h, f[0].send, nb + 1)
    }
}

// --- le flot -----------------------------------------------------------------------------------

// Le flot de iterations itérations : le chemin path[0..np] à chacune (np = FQ_NONE : le corps entier)
fn fq_stream(f: ptr<FqCtx>, iterations: u64, path: ptr<u64>, np: u64) {
    var per: u64 = f[0].nb
    if (np != FQ_NONE) {
        per = np
    }
    f[0].n = iterations * per
    f[0].sit = fq_new(f[0].h, f[0].n, 0)
    f[0].sidx = fq_new(f[0].h, f[0].n, 0)
    var p: u64 = 0
    for (var it: u64 = 0; it < iterations; it += 1) {
        for (var k: u64 = 0; k < per; k += 1) {
            fq_s(f[0].sit, p, it)
            if (np == FQ_NONE) {
                fq_s(f[0].sidx, p, k)
            } else {
                fq_s(f[0].sidx, p, fq_g(path, k))
            }
            p += 1
        }
    }
    // frontend.taken_flags
    f[0].taken = fq_new(f[0].h, f[0].n, 0)
    for (var k: u64 = 0; k < f[0].n; k += 1) {
        var idx: u64 = fq_g(f[0].sidx, k)
        if (fq_g(f[0].branch, idx) != 0) {
            var t: u64 = 1
            if (fq_g(f[0].always, idx) == 0 && k + 1 < f[0].n) {
                if (fq_g(f[0].sit, k + 1) == fq_g(f[0].sit, k) && fq_g(f[0].sidx, k + 1) == idx + 1) {
                    t = 0
                }
            }
            fq_s(f[0].taken, k, t)
        }
    }
}

fn fq_free_stream(f: ptr<FqCtx>) {
    dealloc(u64, f[0].h, f[0].sit, f[0].n + 1)
    dealloc(u64, f[0].h, f[0].sidx, f[0].n + 1)
    dealloc(u64, f[0].h, f[0].taken, f[0].n + 1)
}

// --- analysis : taken_per_iter, dsb_overflow ---------------------------------------------------

// frontend.taken_per_iter : les exécutions prises par itération de chaque entrée, dans out[0..nb]
// (un seul chemin path[0..np], le même à chaque itération ; np = FQ_NONE : le corps entier)
fn fq_taken_per_iter(f: ptr<FqCtx>, path: ptr<u64>, np: u64, out: ptr<f64>) {
    var nb: u64 = f[0].nb
    for (var i: u64 = 0; i < nb; i += 1) {
        unsafe { out[i] = 0.0 }
    }
    var per: u64 = nb
    if (np != FQ_NONE) {
        per = np
    }
    for (var k: u64 = 0; k < per; k += 1) {
        var idx: u64 = k
        if (np != FQ_NONE) {
            idx = fq_g(path, k)
        }
        if (fq_g(f[0].branch, idx) == 0) {
            continue
        }
        // le suivant : dans l'itération, ou (it + 1, path[0]) après la dernière
        var t: u64 = 1
        if (fq_g(f[0].always, idx) == 0 && k + 1 < per) {
            var nx: u64 = k + 1
            if (np != FQ_NONE) {
                nx = fq_g(path, k + 1)
            }
            if (nx == idx + 1) {
                t = 0
            }
        }
        if (t == 1) {
            unsafe { out[idx] = out[idx] + 1.0 }
        }
    }
}

// frontend.dsb_overflow : way_w, way_n des entrées dans une fenêtre qui déborde ; le nombre
fn fq_dsb_overflow(f: ptr<FqCtx>, w: ptr<f64>, taken: ptr<f64>) -> u64 {
    var u: ptr<Uarch> = f[0].u
    if (u[0].dsb_window_ways == 0 || u[0].dsb_uops == 0 || f[0].spans == 0) {
        return 0
    }
    var nb: u64 = f[0].nb
    // les fenêtres dans l'ordre de leur première entrée exécutée ; leurs entrées triées par début
    var wins: Vec<u64>
    vec_init(u64, &wins)
    for (var k: u64 = 0; k < nb; k += 1) {
        unsafe { var wk: f64 = w[k] }
        if (wk > 0.0) {
            var sk: u64 = fq_g(f[0].sstart, k)
            var win: u64 = sk / FQ_WINDOW
            var dup: bool = 0
            for (var j: u64 = 0; j < wins.len; j += 1) {
                if (fq_vg(&wins, j) == win) {
                    dup = 1
                }
            }
            if (!dup) {
                vec_push_or_exit(u64, &wins, f[0].h, win)
            }
        }
    }
    var ks: ptr<u64> = fq_new(f[0].h, nb, 0)
    var ways: ptr<u64> = fq_new(f[0].h, nb, 0)
    var count: u64 = 0
    for (var j: u64 = 0; j < wins.len; j += 1) {
        var win: u64 = fq_vg(&wins, j)
        var m: u64 = 0
        for (var k: u64 = 0; k < nb; k += 1) {
            unsafe { var wk: f64 = w[k] }
            var sk: u64 = fq_g(f[0].sstart, k)
            var kw: u64 = sk / FQ_WINDOW
            if (wk > 0.0 && kw == win) {
                // insertion stable par début
                var at: u64 = m
                while (at > 0 && fq_g(f[0].sstart, fq_g(ks, at - 1)) > fq_g(f[0].sstart, k)) {
                    fq_s(ks, at, fq_g(ks, at - 1))
                    at -= 1
                }
                fq_s(ks, at, k)
                m += 1
            }
        }
        var nw: u64 = 0
        var uops: u64 = 0
        var prev: u64 = FQ_NONE
        for (var i: u64 = 0; i < m; i += 1) {
            var k: u64 = fq_g(ks, i)
            var need: u64 = fq_g(f[0].need, k)
            var contiguous: bool = 0
            if (prev != FQ_NONE && fq_g(f[0].send, prev) == fq_g(f[0].sstart, k)) {
                unsafe { var tp: f64 = taken[prev] }
                unsafe { var wp: f64 = w[prev] }
                if (tp < wp - 0.000000001) {
                    contiguous = 1
                }
            }
            if (!contiguous || uops + need > u[0].dsb_way_uops) {
                nw += 1
                uops = 0
            }
            uops += need
            fq_s(ways, k, nw)
            prev = k
        }
        if (nw > u[0].dsb_window_ways) {
            for (var i: u64 = 0; i < m; i += 1) {
                var k: u64 = fq_g(ks, i)
                fq_s(f[0].way_w, k, win)
                fq_s(f[0].way_n, k, fq_g(ways, k))
                count += 1
            }
        }
    }
    dealloc(u64, f[0].h, ks, nb + 1)
    dealloc(u64, f[0].h, ways, nb + 1)
    vec_free(u64, &wins, f[0].h)
    return count
}

// --- FrontEnd ----------------------------------------------------------------------------------

// FrontEnd(stream, units, ua, source, fetch=..., ways=...) ; le flot déjà fait (fq_stream)
fn fq_begin(f: ptr<FqCtx>, source: u64, fetch: ptr<HcFetch>, has_fetch: u64, use_ways: u64) {
    var u: ptr<Uarch> = f[0].u
    var src: u64 = source
    if (src == FQ_DSB && u[0].dsb_uops == 0) {
        src = FQ_MITE
    }
    f[0].source = src
    f[0].clustered = 0
    if (u[0].decode_clusters > 1 || f[0].spans == 0) {
        f[0].clustered = 1
    }
    f[0].pos = 0
    f[0].fetch = fetch
    f[0].has_fetch = has_fetch
    f[0].checked = FQ_NONE
    f[0].stall_left = 0
    f[0].stall_cycles = 0
    f[0].use_ways = 0
    if (use_ways == 1 && src == FQ_DSB && f[0].spans == 1) {
        f[0].use_ways = 1
    }
    f[0].wc_win.len = 0
    f[0].wc_cnt.len = 0
    f[0].wc_held.len = 0
    f[0].draw = 2654435769       // 0x9E3779B9
    f[0].cur_w = FQ_NONE
    f[0].cur_n = FQ_NONE
    f[0].missed = 0
    f[0].on_decoders = 0
    f[0].switches = 0
    f[0].clusters_ready = 0
}

fn fq_end(f: ptr<FqCtx>) {
    if (f[0].clusters_ready == 1) {
        var u: ptr<Uarch> = f[0].u
        dealloc(u64, f[0].h, f[0].ready, f[0].n + 1)
        dealloc(u64, f[0].h, f[0].next_stop, f[0].n + 2)
        dealloc(u64, f[0].h, f[0].qs, u[0].decode_clusters * 6 + 1)
        dealloc(u64, f[0].h, f[0].qn, u[0].decode_clusters + 1)
        f[0].clusters_ready = 0
    }
}

fn fq_pending(f: ptr<FqCtx>) -> bool {
    return f[0].pos < f[0].n
}

fn fq_idx(f: ptr<FqCtx>, p: u64) -> u64 {
    return fq_g(f[0].sidx, p)
}

fn fq_need_at(f: ptr<FqCtx>, p: u64) -> u64 {
    return fq_g(f[0].need, fq_g(f[0].sidx, p))
}

// WayCache.access
fn fq_way_access(f: ptr<FqCtx>, win: u64, w: u64) -> bool {
    var u: ptr<Uarch> = f[0].u
    var ways: u64 = u[0].dsb_window_ways
    var at: u64 = FQ_NONE
    for (var i: u64 = 0; i < f[0].wc_win.len; i += 1) {
        if (fq_vg(&f[0].wc_win, i) == win) {
            at = i
        }
    }
    if (at == FQ_NONE) {
        at = f[0].wc_win.len
        vec_push_or_exit(u64, &f[0].wc_win, f[0].h, win)
        vec_push_or_exit(u64, &f[0].wc_cnt, f[0].h, 0)
        for (var j: u64 = 0; j < ways; j += 1) {
            vec_push_or_exit(u64, &f[0].wc_held, f[0].h, 0)
        }
    }
    var cnt: u64 = fq_vg(&f[0].wc_cnt, at)
    var held: ptr<u64> = f[0].wc_held.data
    for (var j: u64 = 0; j < cnt; j += 1) {
        if (fq_g(held, at * ways + j) == w) {
            return 1
        }
    }
    if (cnt < ways) {
        fq_s(held, at * ways + cnt, w)
        var cd: ptr<u64> = f[0].wc_cnt.data
        fq_s(cd, at, cnt + 1)
    } else {
        f[0].draw = (f[0].draw * 1103515245 + 12345) & 2147483647
        var dr: u64 = f[0].draw >> 16
        var slot: u64 = dr % ways
        fq_s(held, at * ways + slot, w)
    }
    return 0
}

// FrontEnd._look_up
fn fq_look_up(f: ptr<FqCtx>, idx: u64) -> bool {
    var w: u64 = FQ_NONE
    var n: u64 = FQ_NONE
    if (f[0].use_ways == 1) {
        w = fq_g(f[0].way_w, idx)
        n = fq_g(f[0].way_n, idx)
    }
    if (w == FQ_NONE || (w == f[0].cur_w && n == f[0].cur_n)) {
        f[0].cur_w = w
        f[0].cur_n = n
        return 1
    }
    f[0].cur_w = w
    f[0].cur_n = n
    return fq_way_access(f, w, n)
}

// FrontEnd._fetched
fn fq_fetched(f: ptr<FqCtx>) -> bool {
    if (f[0].has_fetch == 0 || f[0].checked == f[0].pos) {
        return 1
    }
    f[0].checked = f[0].pos
    f[0].stall_left = hc_stall(f[0].fetch, fq_idx(f, f[0].pos))
    return f[0].stall_left == 0
}

// Les positions livrées à l'IDQ : [pos avant, pos après) ; rend leurs uops (fused)
fn fq_lsd(f: ptr<FqCtx>, room0: u64) -> u64 {
    var u: ptr<Uarch> = f[0].u
    var room: u64 = room0
    var out: u64 = 0
    var count: u64 = 0
    var uops: u64 = 0
    var inner: u64 = 0
    var taken: u64 = 0
    var turned: bool = 0
    while (f[0].pos < f[0].n) {
        var need: u64 = fq_need_at(f, f[0].pos)
        var lim: u64 = u[0].issue_width
        if (room < lim) {
            lim = room
        }
        if ((uops + need > lim && count > 0) || need > room) {
            break
        }
        var nx: u64 = f[0].pos + 1
        var back_edge: bool = 0
        if (nx < f[0].n && fq_g(f[0].sit, nx) != fq_g(f[0].sit, f[0].pos)) {
            back_edge = 1
        }
        if (back_edge && turned) {
            break
        }
        if (back_edge) {
            turned = 1
        }
        count += 1
        out += need
        uops += need
        room -= need
        f[0].pos += 1
        if (fq_g(f[0].taken, f[0].pos - 1) != 0 && u[0].lsd_taken_per_cycle != 0) {
            taken += 1
            if (!back_edge && fq_g(f[0].jump, fq_idx(f, f[0].pos - 1)) == 0) {
                inner += 1
            }
            if (inner >= u[0].lsd_taken_per_cycle || taken >= u[0].lsd_jumps_per_cycle) {
                break
            }
        }
    }
    return out
}

fn fq_dsb(f: ptr<FqCtx>, room0: u64) -> u64 {
    var u: ptr<Uarch> = f[0].u
    var room: u64 = room0
    var out: u64 = 0
    var count: u64 = 0
    var uops: u64 = 0
    var taken: u64 = 0
    while (f[0].pos < f[0].n) {
        if (!fq_fetched(f)) {
            break
        }
        if (f[0].missed == 1 || !fq_look_up(f, fq_idx(f, f[0].pos))) {
            f[0].missed = 0
            if (count > 0) {
                f[0].missed = 1
            } else {
                f[0].on_decoders = 1
                f[0].switches += 1
                f[0].stall_left = u[0].dsb_switch_penalty
            }
            break
        }
        var need: u64 = fq_need_at(f, f[0].pos)
        var lim: u64 = u[0].dsb_width
        if (room < lim) {
            lim = room
        }
        if (uops + need > lim && count > 0) {
            break
        }
        if (need > room) {
            break
        }
        count += 1
        out += need
        uops += need
        room -= need
        f[0].pos += 1
        if (fq_g(f[0].taken, f[0].pos - 1) != 0) {
            taken += 1
            if (taken >= u[0].taken_per_cycle) {
                break
            }
        }
    }
    return out
}

// FrontEnd._mite, décodeurs non groupés (les octets de chaque entrée connus)
fn fq_mite_plain(f: ptr<FqCtx>, room0: u64) -> u64 {
    var u: ptr<Uarch> = f[0].u
    var room: u64 = room0
    var out: u64 = 0
    var decoded: u64 = 0
    var window_end: u64 = FQ_NONE
    var fb: u64 = u[0].fetch_bytes
    while (f[0].pos < f[0].n) {
        if (!fq_fetched(f)) {
            break
        }
        var idx: u64 = fq_idx(f, f[0].pos)
        var start: u64 = fq_g(f[0].sstart, idx)
        var end: u64 = fq_g(f[0].send, idx)
        if (window_end == FQ_NONE) {
            var e1: u64 = end - 1
            var wq: u64 = e1 / fb
            window_end = (wq + 1) * fb
        } else if (start >= window_end || end > window_end) {
            break
        }
        var need: u64 = fq_g(f[0].need, idx)
        if (decoded + 1 > u[0].decode_width || need > room) {
            break
        }
        out += need
        decoded += 1
        room -= need
        f[0].pos += 1
        if (fq_g(f[0].taken, f[0].pos - 1) != 0) {
            break
        }
    }
    return out
}

// La fenêtre de fetch_bytes qui tient la fin de l'entrée en position k, FQ_NONE sans octets
fn fq_window(f: ptr<FqCtx>, k: u64) -> u64 {
    if (f[0].spans == 0) {
        return FQ_NONE
    }
    var u: ptr<Uarch> = f[0].u
    var idx: u64 = fq_idx(f, k)
    var end: u64 = fq_g(f[0].send, idx)
    var lim: u64 = fq_g(f[0].sstart, idx) + 15
    if (lim < end) {
        end = lim
    }
    var e1: u64 = end - 1
    var fb: u64 = u[0].fetch_bytes
    var win: u64 = e1 / fb
    return win
}

// FrontEnd._clusters, la première fois : les morceaux
fn fq_clusters_init(f: ptr<FqCtx>) {
    var u: ptr<Uarch> = f[0].u
    var n: u64 = f[0].n
    var h: ptr<Heap> = f[0].h
    f[0].ready = fq_new(h, n, 0)
    var starts: Vec<u64>
    vec_init(u64, &starts)
    vec_push_or_exit(u64, &starts, h, 0)
    for (var k: u64 = 0; k < n; k += 1) {
        var cut: bool = fq_g(f[0].taken, k) != 0
        if (cut) {
            vec_push_or_exit(u64, &starts, h, k + 1)
        } else if (k + 1 < n) {
            var wk: u64 = fq_window(f, k)
            if (wk != FQ_NONE && fq_window(f, k + 1) != wk) {
                vec_push_or_exit(u64, &starts, h, k + 1)
            }
        }
    }
    f[0].starts.len = 0
    f[0].block.len = 0
    var block: u64 = 0
    var fb: u64 = u[0].fetch_bytes
    for (var j: u64 = 0; j < starts.len; j += 1) {
        var start: u64 = fq_vg(&starts, j)
        var entered: bool = j == 0
        if (start > 0 && fq_g(f[0].taken, start - 1) != 0) {
            entered = 1
        }
        if (j > 0 && start > 0 && fq_g(f[0].taken, start - 1) != 0) {
            block += 1
        }
        if (entered && start < n && f[0].spans == 1) {
            var first_at: u64 = fq_g(f[0].sstart, fq_idx(f, start))
            var sw: u64 = first_at / fb
            if (sw != fq_window(f, start)) {
                vec_push_or_exit(u64, &f[0].starts, h, start)
                vec_push_or_exit(u64, &f[0].block, h, block)
            }
        }
        vec_push_or_exit(u64, &f[0].starts, h, start)
        vec_push_or_exit(u64, &f[0].block, h, block)
    }
    vec_free(u64, &starts, h)
    f[0].qs = fq_new(h, u[0].decode_clusters * 6, 0)
    f[0].qn = fq_new(h, u[0].decode_clusters, 0)
    f[0].next_block = 0
    // aucun arrêt (stop) : next_stop[k] = n
    f[0].next_stop = fq_new(h, n + 1, n)
    f[0].clusters_ready = 1
}

fn fq_pop(f: ptr<FqCtx>, c: u64) {
    var b: u64 = c * 6
    fq_s(f[0].qs, b, fq_g(f[0].qs, b + 3))
    fq_s(f[0].qs, b + 1, fq_g(f[0].qs, b + 4))
    fq_s(f[0].qs, b + 2, fq_g(f[0].qs, b + 5))
    fq_s(f[0].qn, c, fq_g(f[0].qn, c) - 1)
}

fn fq_clusters(f: ptr<FqCtx>, room0: u64) -> u64 {
    var u: ptr<Uarch> = f[0].u
    if (f[0].clusters_ready == 0) {
        fq_clusters_init(f)
    }
    var nq: u64 = u[0].decode_clusters
    var n: u64 = f[0].n
    var ns: u64 = f[0].starts.len
    var barrier: u64 = fq_g(f[0].next_stop, f[0].pos)
    var j: u64 = f[0].next_block
    if (j < ns) {
        var st: u64 = fq_vg(&f[0].starts, j)
        if (st < n && st <= barrier) {
            var blk: u64 = fq_vg(&f[0].block, j)
            var c: u64 = blk % nq
            var len: u64 = fq_g(f[0].qn, c)
            if (len < 2) {
                var end: u64 = n
                if (j + 1 < ns) {
                    end = fq_vg(&f[0].starts, j + 1)
                }
                var at: u64 = c * 6 + len * 3
                fq_s(f[0].qs, at, st)
                fq_s(f[0].qs, at + 1, end)
                fq_s(f[0].qs, at + 2, blk)
                fq_s(f[0].qn, c, len + 1)
                f[0].next_block = j + 1
            }
        }
    }
    for (var c: u64 = 0; c < nq; c += 1) {
        var decoded: u64 = 0
        var b: u64 = c * 6
        while (fq_g(f[0].qn, c) > 0) {
            var p: u64 = fq_g(f[0].qs, b)
            var end: u64 = fq_g(f[0].qs, b + 1)
            var blk: u64 = fq_g(f[0].qs, b + 2)
            while (p < end && decoded + 1 <= u[0].decode_width) {
                fq_s(f[0].ready, p, 1)
                decoded += 1
                p += 1
            }
            if (p < end) {
                fq_s(f[0].qs, b, p)
                break
            }
            fq_pop(f, c)
            if (fq_g(f[0].qn, c) == 0) {
                break
            }
            if (fq_g(f[0].qs, b + 2) != blk) {
                break
            }
        }
    }
    var room: u64 = room0
    var out: u64 = 0
    while (f[0].pos < n && fq_g(f[0].ready, f[0].pos) != 0) {
        if (!fq_fetched(f)) {
            break
        }
        var need: u64 = fq_need_at(f, f[0].pos)
        if (need > room) {
            break
        }
        out += need
        room -= need
        f[0].pos += 1
    }
    return out
}

fn fq_mite(f: ptr<FqCtx>, room: u64) -> u64 {
    if (f[0].clustered == 1) {
        return fq_clusters(f, room)
    }
    return fq_mite_plain(f, room)
}

// FrontEnd.deliver : les uops livrés ce cycle (les positions : jusqu'à f.pos)
fn fq_deliver(f: ptr<FqCtx>, room: u64) -> u64 {
    if (f[0].stall_left > 0) {
        f[0].stall_left -= 1
        f[0].stall_cycles += 1
        return 0
    }
    if (f[0].source == FQ_LSD) {
        return fq_lsd(f, room)
    }
    if (f[0].source == FQ_DSB && f[0].on_decoders == 1) {
        var p0: u64 = f[0].pos
        var out: u64 = fq_mite(f, room)
        for (var p: u64 = p0; p < f[0].pos; p += 1) {
            fq_look_up(f, fq_idx(f, p))
        }
        if (f[0].pos > p0 && fq_g(f[0].taken, f[0].pos - 1) != 0 && f[0].pos < f[0].n) {
            f[0].on_decoders = 0
            if (!fq_look_up(f, fq_idx(f, f[0].pos))) {
                f[0].on_decoders = 1
            }
            f[0].missed = 0
        }
        return out
    }
    if (f[0].source == FQ_DSB) {
        return fq_dsb(f, room)
    }
    return fq_mite(f, room)
}

// frontend.delivery_cycles : le front-end seul, jamais arrêté ; cycles par itération
fn fq_delivery(f: ptr<FqCtx>, iterations: u64) -> f64 {
    var u: ptr<Uarch> = f[0].u
    var cycles: u64 = 0
    while (fq_pending(f)) {
        fq_deliver(f, u[0].idq_size)
        cycles += 1
    }
    if (iterations == 0) {
        return 0.0
    }
    var c: f64 = f64(cycles)
    var d: f64 = f64(iterations)
    return c / d
}
