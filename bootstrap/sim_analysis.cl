// bootstrap/sim_analysis.cl : les bornes statiques d'une boucle, comme sim/analysis.py (#947,
// étape 3, P2) : port_bound, frontend_bound, dependency_bound (et sa croissance par registre),
// rename_traits et carried_variables (sans les transferts mémoire, qui viennent avec P7).
//
// Un outil (préfixe sim_) : hors du sous-ensemble gelé, compilé par ir.cl ; f64 y est permis. Les
// sommes de flottants suivent sum() de Python (l'algorithme de Neumaier, ab_sum_*) : les bornes
// sont identiques bit pour bit. Le corps abaissé vient de sim_lower.cl (LwCtx.out, LwCtx.uops).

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

const AB_ITERS = 64         // dependency_bound : iterations = 64
const AB_LO = 32
const AB_HI = 63

// sum() de Python sur des flottants : Neumaier, la compensation ajoutée à la fin
struct AbSum {
    hi: f64
    c: f64
}

// Les entrées et les résultats des bornes d'un corps abaissé
struct AbCtx {
    s: ptr<LwCtx>
    h: ptr<Heap>
    hs: ptr<u64>            // les instructions de la boucle (handles de l'arène)
    w: ptr<f64>             // weights (un par LwInstr), alloués par ab_begin
    taken: ptr<f64>         // taken, 0.0 sans
    nw: u64                 // la taille de w et taken
    with_taken: u64         // 1 : port_bound reçoit taken et taken_ports
    taken_ports: u64
    pflat: Vec<u64>         // paths aplatis ; pstart : np + 1 débuts (np = 0 : le corps entier)
    pstart: Vec<u64>
    smask: Vec<u64>         // port_bound : les ensembles de ports
    swt: ptr<f64>           // et leurs poids
    ready_at: Vec<u64>      // dependency_bound, par texte interné : quand la valeur est prête
    ready_key: Vec<u64>     // le nœud qui l'écrit, LW_NONE : jamais écrit
    ready_lo: Vec<u64>      // ready_at à l'itération AB_LO
    order: Vec<u64>         // les registres dans l'ordre de leur première écriture (dict ready)
    nlo: u64                // order.len à l'itération AB_LO
    fin: Vec<u64>           // par nœud (itération, rang dans son chemin) : sa fin
    pred: Vec<u64>          // son prédécesseur sur la chaîne, LW_NONE
    nidx: Vec<u64>          // son indice dans le corps
    nit: Vec<u64>           // son itération
    last: [u64; 64]
    mark: Vec<u64>          // drapeaux par indice du corps ou par texte interné
    seen: Vec<u64>
    ids: Vec<u64>           // listes de textes internés (carried_variables)
    varof: Vec<u64>         // carried_variables : le nom de variable d'un registre, LW_NONE
    pb: f64
    pset: u64
    fb: f64
    db: f64
    rn_merges: f64
    rn_false: f64
    rn_elim: f64
}

fn ab_init(a: ptr<AbCtx>, s: ptr<LwCtx>) {
    a[0].s = s
    a[0].h = s[0].h
    vec_init(u64, &a[0].pflat)
    vec_init(u64, &a[0].pstart)
    vec_init(u64, &a[0].smask)
    vec_init(u64, &a[0].ready_at)
    vec_init(u64, &a[0].ready_key)
    vec_init(u64, &a[0].ready_lo)
    vec_init(u64, &a[0].order)
    vec_init(u64, &a[0].fin)
    vec_init(u64, &a[0].pred)
    vec_init(u64, &a[0].nidx)
    vec_init(u64, &a[0].nit)
    vec_init(u64, &a[0].mark)
    vec_init(u64, &a[0].seen)
    vec_init(u64, &a[0].ids)
    vec_init(u64, &a[0].varof)
    a[0].nw = 0
}

// --- les sommes --------------------------------------------------------------------------------

fn ab_abs(x: f64) -> f64 {
    if (x < 0.0) {
        return 0.0 - x
    }
    return x
}

fn ab_sum_init(t: ptr<AbSum>) {
    t[0].hi = 0.0
    t[0].c = 0.0
}

fn ab_sum_add(t: ptr<AbSum>, x: f64) {
    var hi: f64 = t[0].hi
    var y: f64 = hi + x
    if (ab_abs(hi) >= ab_abs(x)) {
        t[0].c += (hi - y) + x
    } else {
        t[0].c += (x - y) + hi
    }
    t[0].hi = y
}

// La somme : la compensation ajoutée si elle est non nulle et finie
fn ab_sum_get(t: ptr<AbSum>) -> f64 {
    var c: f64 = t[0].c
    if (c != 0.0 && c - c == 0.0) {
        return t[0].hi + c
    }
    return t[0].hi
}

// (a - b) / d en flottant, a, b, d entiers (une division de Python entre entiers)
fn ab_ratio(a: u64, b: u64, d: u64) -> f64 {
    var den: f64 = f64(d)
    if (a >= b) {
        var up: f64 = f64(a - b)
        return up / den
    }
    var down: f64 = f64(b - a)
    var q: f64 = down / den
    return 0.0 - q
}

// --- le corps ----------------------------------------------------------------------------------

fn ab_li(a: ptr<AbCtx>, i: u64) -> ptr<LwInstr> {
    var s: ptr<LwCtx> = a[0].s
    var d: ptr<LwInstr> = s[0].out.data
    unsafe { return &d[i] }
}

fn ab_uop(a: ptr<AbCtx>, li: ptr<LwInstr>, k: u64) -> ptr<LwUop> {
    var s: ptr<LwCtx> = a[0].s
    var d: ptr<LwUop> = s[0].uops.data
    unsafe { return &d[li[0].uop0 + k] }
}

fn ab_mnemonic(a: ptr<AbCtx>, at: u64) -> slice<u8> {
    var s: ptr<LwCtx> = a[0].s
    unsafe { var h: u64 = a[0].hs[at] }
    var m: slice<u8> = xn_text(s[0].n, xw_get(s[0].n, h, "mnemonic"))
    return m
}

fn ab_isa(a: ptr<AbCtx>) -> ptr<IsaTab> {
    var s: ptr<LwCtx> = a[0].s
    var c: ptr<UcCtx> = s[0].c
    return c[0].t
}

fn ab_w(a: ptr<AbCtx>, i: u64) -> f64 {
    unsafe { return a[0].w[i] }
}

fn ab_taken(a: ptr<AbCtx>, i: u64) -> f64 {
    unsafe { return a[0].taken[i] }
}

fn ab_get(v: ptr<Vec<u64>>, i: u64) -> u64 {
    var d: ptr<u64> = v[0].data
    unsafe { return d[i] }
}

fn ab_set(v: ptr<Vec<u64>>, i: u64, x: u64) {
    var d: ptr<u64> = v[0].data
    unsafe { d[i] = x }
}

// v : n entrées à x
fn ab_fill(a: ptr<AbCtx>, v: ptr<Vec<u64>>, n: u64, x: u64) {
    v[0].len = 0
    for (var i: u64 = 0; i < n; i += 1) {
        vec_push_or_exit(u64, v, a[0].h, x)
    }
}

fn ab_popcount(x: u64) -> u64 {
    var k: u64 = 0
    var y: u64 = x
    while (y != 0) {
        y = y & (y - 1)
        k += 1
    }
    return k
}

// frontend.branch_uop : l'indice du dernier uop d'exécution d'une instruction de contrôle, LW_NONE
fn ab_branch_uop(a: ptr<AbCtx>, li: ptr<LwInstr>) -> u64 {
    var control: u64 = 0
    var t: ptr<IsaTab> = ab_isa(a)
    for (var k: u64 = 0; k < li[0].count; k += 1) {
        var m: slice<u8> = ab_mnemonic(a, li[0].first + k)
        if (is_in(t, m, IS_SET_CONTROL)) {
            control = 1
        }
    }
    if (control == 0) {
        return LW_NONE
    }
    var b: u64 = LW_NONE
    for (var k: u64 = 0; k < li[0].nuops; k += 1) {
        var u: ptr<LwUop> = ab_uop(a, li, k)
        if (u[0].ports != 0 && u[0].kind == LW_EXEC) {
            b = k
        }
    }
    return b
}

// --- les poids ---------------------------------------------------------------------------------

// Les poids du corps de s (s.out) : 1.0 chacun, sans taken ni chemins (les défauts d'analysis.py)
fn ab_begin(a: ptr<AbCtx>, hs: ptr<u64>) {
    var s: ptr<LwCtx> = a[0].s
    var n: u64 = s[0].out.len
    a[0].hs = hs
    a[0].nw = n + 1
    a[0].w = alloc_or_exit(f64, a[0].h, n + 1)
    a[0].taken = alloc_or_exit(f64, a[0].h, n + 1)
    for (var i: u64 = 0; i < n + 1; i += 1) {
        unsafe { a[0].w[i] = 1.0 }
        unsafe { a[0].taken[i] = 0.0 }
    }
    a[0].with_taken = 0
    a[0].taken_ports = 0
    a[0].pflat.len = 0
    a[0].pstart.len = 0
}

fn ab_end(a: ptr<AbCtx>) {
    dealloc(f64, a[0].h, a[0].w, a[0].nw)
    dealloc(f64, a[0].h, a[0].taken, a[0].nw)
}

// simdump.synthetic_weights : 0.5, 1.0, 1.5 tour à tour, la moitié des branches prises, et (deux
// entrées ou plus) une itération sur deux les entrées paires
fn ab_synthetic(a: ptr<AbCtx>, u: ptr<Uarch>) {
    var s: ptr<LwCtx> = a[0].s
    var n: u64 = s[0].out.len
    for (var i: u64 = 0; i < n; i += 1) {
        var rem: u64 = i % 3
        var num: f64 = f64(rem + 1)
        var x: f64 = num / 2.0
        unsafe { a[0].w[i] = x }
        var li: ptr<LwInstr> = ab_li(a, i)
        if (ab_branch_uop(a, li) != LW_NONE) {
            var half: f64 = x / 2.0
            unsafe { a[0].taken[i] = half }
        } else {
            unsafe { a[0].taken[i] = 0.0 }
        }
    }
    a[0].with_taken = 1
    a[0].taken_ports = u[0].taken_branch_ports
    if (n > 1) {
        vec_push_or_exit(u64, &a[0].pstart, a[0].h, 0)
        for (var i: u64 = 0; i < n; i += 1) {
            vec_push_or_exit(u64, &a[0].pflat, a[0].h, i)
        }
        vec_push_or_exit(u64, &a[0].pstart, a[0].h, n)
        for (var i: u64 = 0; i < n; i += 2) {
            vec_push_or_exit(u64, &a[0].pflat, a[0].h, i)
        }
        vec_push_or_exit(u64, &a[0].pstart, a[0].h, a[0].pflat.len)
    }
}

// --- port_bound --------------------------------------------------------------------------------

fn ab_eps() -> f64 {
    return 1e-9
}

fn ab_set_push(a: ptr<AbCtx>, mask: u64, wt: f64) {
    unsafe { a[0].swt[a[0].smask.len] = wt }
    vec_push_or_exit(u64, &a[0].smask, a[0].h, mask)
}

// analysis.port_bound : le maximum sur les ensembles de ports S des uops restreints à S, divisés
// par |S| ; a.pb et a.pset
fn ab_port_bound(a: ptr<AbCtx>) {
    var s: ptr<LwCtx> = a[0].s
    var n: u64 = s[0].out.len
    var eps: f64 = ab_eps()
    a[0].smask.len = 0
    var cap: u64 = 2 * s[0].uops.len + 1
    a[0].swt = alloc_or_exit(f64, a[0].h, cap)
    for (var i: u64 = 0; i < n; i += 1) {
        var li: ptr<LwInstr> = ab_li(a, i)
        var b: u64 = ab_branch_uop(a, li)
        var wi: f64 = ab_w(a, i)
        for (var k: u64 = 0; k < li[0].nuops; k += 1) {
            var u: ptr<LwUop> = ab_uop(a, li, k)
            if (u[0].ports == 0 || wi <= 0.0) {
                continue
            }
            var t: f64 = 0.0
            if (a[0].with_taken == 1 && k == b && u[0].ports & a[0].taken_ports != 0) {
                t = ab_taken(a, i)
            }
            if (t > 0.0) {
                ab_set_push(a, u[0].ports & a[0].taken_ports, t)
            }
            if (wi - t > eps) {
                ab_set_push(a, u[0].ports, (wi - t) * f64(u[0].busy))
            }
        }
    }
    var used: u64 = 0
    for (var j: u64 = 0; j < a[0].smask.len; j += 1) {
        used = used | ab_get(&a[0].smask, j)
    }
    var ports: [u64; 64]
    var np: u64 = 0
    for (var p: u64 = 0; p < 64; p += 1) {
        if ((used >> p) & 1 != 0) {
            ports[np] = p
            np += 1
        }
    }
    var best: f64 = 0.0
    var best_set: u64 = 0
    var total: AbSum
    for (var mask: u64 = 1; mask < (1 << np); mask += 1) {
        var subset: u64 = 0
        for (var q: u64 = 0; q < np; q += 1) {
            if ((mask >> q) & 1 != 0) {
                subset = subset | (1 << ports[q])
            }
        }
        ab_sum_init(&total)
        for (var j: u64 = 0; j < a[0].smask.len; j += 1) {
            var sm: u64 = ab_get(&a[0].smask, j)
            if ((sm & subset) == sm) {
                unsafe { var x: f64 = a[0].swt[j] }
                ab_sum_add(&total, x)
            }
        }
        var size: u64 = ab_popcount(subset)
        var got: f64 = ab_sum_get(&total)
        var sz: f64 = f64(size)
        var value: f64 = got / sz
        if (value > best + eps) {
            best = value
            best_set = subset
        } else if (ab_abs(value - best) < eps && value > 0.0 && size < ab_popcount(best_set)) {
            best = value
            best_set = subset
        }
    }
    dealloc(f64, a[0].h, a[0].swt, cap)
    a[0].pb = best
    a[0].pset = best_set
}

// analysis.frontend_bound : les uops fusionnés (au moins 1) pondérés, sur la largeur d'émission
fn ab_frontend_bound(a: ptr<AbCtx>, u: ptr<Uarch>) {
    var s: ptr<LwCtx> = a[0].s
    var total: AbSum
    ab_sum_init(&total)
    for (var i: u64 = 0; i < s[0].out.len; i += 1) {
        var li: ptr<LwInstr> = ab_li(a, i)
        var f: u64 = li[0].fused
        if (f < 1) {
            f = 1
        }
        ab_sum_add(&total, f64(f) * ab_w(a, i))
    }
    var got: f64 = ab_sum_get(&total)
    var width: f64 = f64(u[0].issue_width)
    a[0].fb = got / width
}

// --- dependency_bound --------------------------------------------------------------------------

// Uop.reads_late : les sources lues tard valent quand l'instruction pidx du corps les écrit
fn ab_reads_late(a: ptr<AbCtx>, u: ptr<LwUop>, pidx: u64) -> bool {
    var li: ptr<LwInstr> = ab_li(a, pidx)
    if (u[0].after == LW_RENAMED) {
        return li[0].renamed != 0
    }
    if (u[0].after == 0) {
        return 1
    }
    var m: slice<u8> = ab_mnemonic(a, li[0].first + li[0].count - 1)
    var t: slice<u8> = lw_name(a[0].s, u[0].after)
    var beg: u64 = 0
    for (var i: u64 = 0; i <= t.len; i += 1) {
        var cut: u64 = 0
        if (i == t.len) {
            cut = 1
        } else if (t[i] == '|') {
            cut = 1
        }
        if (cut == 1) {
            if (uc_same(t[beg..i], m)) {
                return 1
            }
            beg = i + 1
        }
    }
    return 0
}

// Le rang seq du chemin de l'itération it : l'indice dans le corps
fn ab_path_at(a: ptr<AbCtx>, it: u64, seq: u64) -> u64 {
    var np: u64 = 0
    if (a[0].pstart.len > 0) {
        np = a[0].pstart.len - 1
    }
    if (np == 0) {
        return seq
    }
    var p: u64 = it % np
    return ab_get(&a[0].pflat, ab_get(&a[0].pstart, p) + seq)
}

fn ab_path_len(a: ptr<AbCtx>, it: u64) -> u64 {
    var s: ptr<LwCtx> = a[0].s
    if (a[0].pstart.len == 0) {
        return s[0].out.len
    }
    var np: u64 = a[0].pstart.len - 1
    var p: u64 = it % np
    return ab_get(&a[0].pstart, p + 1) - ab_get(&a[0].pstart, p)
}

// Une exécution de l'instruction idx : son nœud g, ses uops, les registres qu'elle écrit
fn ab_node(a: ptr<AbCtx>, it: u64, idx: u64) {
    var li: ptr<LwInstr> = ab_li(a, idx)
    var g: u64 = a[0].fin.len
    var done_t: [u64; 32]
    var done_s: [u64; 32]
    for (var k: u64 = 0; k < li[0].nuops; k += 1) {
        var u: ptr<LwUop> = ab_uop(a, li, k)
        var start: u64 = 0
        var src: u64 = LW_NONE
        for (var q: u64 = 0; q < u[0].nsrcs; q += 1) {
            var r: u64 = u[0].srcs[q]
            var key: u64 = ab_get(&a[0].ready_key, r)
            var at: u64 = 0
            if (key != LW_NONE) {
                at = ab_get(&a[0].ready_at, r)
                if (r == u[0].late_reg) {
                    var pidx: u64 = idx
                    if (key != g) {
                        pidx = ab_get(&a[0].nidx, key)
                    }
                    if (ab_reads_late(a, u, pidx)) {
                        if (at > u[0].late_n) {
                            at = at - u[0].late_n
                        } else {
                            at = 0
                        }
                    }
                }
                if (at > start) {
                    start = at
                    src = key
                }
            }
        }
        for (var q: u64 = 0; q < u[0].nusrcs; q += 1) {
            var j: u64 = u[0].usrcs[q]
            if (done_t[j] > start || (done_t[j] == start && src == LW_NONE)) {
                start = done_t[j]
                src = done_s[j]
            }
        }
        done_t[k] = start + u[0].latency
        done_s[k] = src
        for (var q: u64 = 0; q < u[0].nwrites; q += 1) {
            var wr: u64 = u[0].writes[q]
            if (ab_get(&a[0].ready_key, wr) == LW_NONE) {
                vec_push_or_exit(u64, &a[0].order, a[0].h, wr)
            }
            ab_set(&a[0].ready_at, wr, start + u[0].latency)
            ab_set(&a[0].ready_key, wr, g)
        }
    }
    var end: u64 = 0
    var esrc: u64 = LW_NONE
    if (li[0].nuops > 0) {
        end = done_t[0]
        esrc = done_s[0]
        for (var k: u64 = 1; k < li[0].nuops; k += 1) {
            if (done_t[k] > end) {
                end = done_t[k]
                esrc = done_s[k]
            }
        }
    }
    vec_push_or_exit(u64, &a[0].fin, a[0].h, end)
    vec_push_or_exit(u64, &a[0].pred, a[0].h, esrc)
    vec_push_or_exit(u64, &a[0].nidx, a[0].h, idx)
    vec_push_or_exit(u64, &a[0].nit, a[0].h, it)
    if (end > a[0].last[it]) {
        a[0].last[it] = end
    }
}

// analysis.dependency_bound, sans transferts mémoire : a.db, la chaîne critique (a.mark, par
// indice du corps) et la croissance de chaque registre de a.order (ab_growth)
fn ab_dependency_bound(a: ptr<AbCtx>) {
    var s: ptr<LwCtx> = a[0].s
    var n: u64 = s[0].out.len
    var names: u64 = s[0].names.len
    ab_fill(a, &a[0].ready_at, names, 0)
    ab_fill(a, &a[0].ready_key, names, LW_NONE)
    ab_fill(a, &a[0].ready_lo, names, 0)
    a[0].order.len = 0
    a[0].nlo = 0
    a[0].fin.len = 0
    a[0].pred.len = 0
    a[0].nidx.len = 0
    a[0].nit.len = 0
    for (var it: u64 = 0; it < AB_ITERS; it += 1) {
        a[0].last[it] = 0
        var plen: u64 = ab_path_len(a, it)
        for (var seq: u64 = 0; seq < plen; seq += 1) {
            ab_node(a, it, ab_path_at(a, it, seq))
        }
        if (it == AB_LO) {
            a[0].nlo = a[0].order.len
            for (var j: u64 = 0; j < a[0].order.len; j += 1) {
                var r: u64 = ab_get(&a[0].order, j)
                ab_set(&a[0].ready_lo, r, ab_get(&a[0].ready_at, r))
            }
        }
    }
    ab_fill(a, &a[0].mark, n, 0)
    var hi: u64 = AB_HI
    var lo: u64 = AB_LO
    var bound: f64 = ab_ratio(a[0].last[hi], a[0].last[lo], hi - lo)
    if (bound < ab_eps()) {
        a[0].db = 0.0
        return
    }
    a[0].db = bound
    var head: u64 = LW_NONE
    var best: u64 = 0
    for (var g: u64 = 0; g < a[0].fin.len; g += 1) {
        if (ab_get(&a[0].nit, g) == hi) {
            var f: u64 = ab_get(&a[0].fin, g)
            if (head == LW_NONE || f > best) {
                head = g
                best = f
            }
        }
    }
    var node: u64 = head
    while (node != LW_NONE) {
        var it: u64 = ab_get(&a[0].nit, node)
        if (it < hi - 3) {
            break
        }
        if (it == hi - 2) {
            ab_set(&a[0].mark, ab_get(&a[0].nidx, node), 1)
        }
        node = ab_get(&a[0].pred, node)
    }
}

// La croissance du j-ième registre de a.order : (prêt à AB_HI - prêt à AB_LO) / (AB_HI - AB_LO)
fn ab_growth(a: ptr<AbCtx>, j: u64) -> f64 {
    var r: u64 = ab_get(&a[0].order, j)
    var before: u64 = 0
    if (j < a[0].nlo) {
        before = ab_get(&a[0].ready_lo, r)
    }
    return ab_ratio(ab_get(&a[0].ready_at, r), before, AB_HI - AB_LO)
}

// --- rename_traits -----------------------------------------------------------------------------

fn ab_merge_only_src1(m: slice<u8>) -> bool {
    if (uc_same(m, "vcvtsi2ss") || uc_same(m, "vcvtsi2sd") || uc_same(m, "vcvtss2sd")) {
        return 1
    }
    if (uc_same(m, "vcvtsd2ss") || uc_same(m, "vsqrtss") || uc_same(m, "vsqrtsd")) {
        return 1
    }
    return 0
}

fn ab_contains(t: slice<u8>, w: slice<u8>) -> bool {
    if (w.len > t.len) {
        return 0
    }
    for (var i: u64 = 0; i + w.len <= t.len; i += 1) {
        if (uc_same(t[i..i + w.len], w)) {
            return 1
        }
    }
    return 0
}

fn ab_reg_merges(r: ptr<IsReg>) -> bool {
    return r[0].merges
}

// Le registre canonique de l'opérande i de l'instruction décodée, interné
fn ab_canon(a: ptr<AbCtx>, i: u64) -> u64 {
    var s: ptr<LwCtx> = a[0].s
    var c: ptr<UcCtx> = s[0].c
    var o: ptr<UcOp> = uc_op(&c[0].ops, i)
    var r: ptr<IsReg> = uc_reg(c, o)
    var t: slice<u8> = r[0].canonical
    return lw_intern(s, t)
}

fn ab_op_kind(a: ptr<AbCtx>, i: u64) -> u64 {
    var s: ptr<LwCtx> = a[0].s
    var c: ptr<UcCtx> = s[0].c
    var o: ptr<UcOp> = uc_op(&c[0].ops, i)
    return o[0].kind
}

fn ab_zeroed_has(a: ptr<AbCtx>, r: u64) -> u64 {
    for (var j: u64 = 0; j < a[0].ids.len; j += 1) {
        if (ab_get(&a[0].ids, j) == r) {
            return j
        }
    }
    return LW_NONE
}

// analysis.rename_traits : les fusions de registres partiels, les fausses dépendances et les uops
// éliminés au renommage, pondérés (a.rn_*) ; a.ids tient l'ensemble zeroed
fn ab_rename_traits(a: ptr<AbCtx>) {
    var s: ptr<LwCtx> = a[0].s
    var c: ptr<UcCtx> = s[0].c
    var t: ptr<IsaTab> = ab_isa(a)
    var mg: f64 = 0.0
    var fd: f64 = 0.0
    var el: f64 = 0.0
    a[0].ids.len = 0
    for (var k: u64 = 0; k < s[0].out.len; k += 1) {
        var li: ptr<LwInstr> = ab_li(a, k)
        var wk: f64 = ab_w(a, k)
        var ne: u64 = 0
        for (var q: u64 = 0; q < li[0].nuops; q += 1) {
            var u: ptr<LwUop> = ab_uop(a, li, q)
            if (u[0].kind == LW_ELIM) {
                ne += 1
            }
        }
        el += wk * f64(ne)
        var idiom: u64 = 0
        for (var q: u64 = 0; q < li[0].nnotes; q += 1) {
            var note: slice<u8> = lw_name(s, li[0].notes[q])
            if (ab_contains(note, "zero idiom")) {
                idiom = 1
            }
        }
        for (var j: u64 = 0; j < li[0].count; j += 1) {
            unsafe { var h: u64 = a[0].hs[li[0].first + j] }
            uc_decode(c, s[0].n, h)
            var m: slice<u8> = c[0].mnemonic
            var nops: u64 = c[0].ops.len
            if (ab_merge_only_src1(m) && nops == 3 && ab_op_kind(a, 1) == UC_REG) {
                var src1: u64 = ab_canon(a, 1)
                var real: u64 = LW_NONE
                if (ab_op_kind(a, 2) == UC_REG) {
                    real = ab_canon(a, 2)
                }
                if (ab_zeroed_has(a, src1) == LW_NONE && src1 != real) {
                    fd += wk
                }
            }
            if (nops > 0 && ab_op_kind(a, 0) == UC_REG && is_flags(t, m) & IS_DEST_WRITTEN != 0) {
                var o: ptr<UcOp> = uc_op(&c[0].ops, 0)
                var r: ptr<IsReg> = uc_reg(c, o)
                if (ab_reg_merges(r)) {
                    mg += wk
                }
                var dst: u64 = ab_canon(a, 0)
                var at: u64 = ab_zeroed_has(a, dst)
                if (idiom == 1) {
                    if (at == LW_NONE) {
                        vec_push_or_exit(u64, &a[0].ids, a[0].h, dst)
                    }
                } else if (at != LW_NONE) {
                    ab_set(&a[0].ids, at, ab_get(&a[0].ids, a[0].ids.len - 1))
                    a[0].ids.len -= 1
                }
            }
        }
    }
    a[0].rn_merges = mg
    a[0].rn_false = fd
    a[0].rn_elim = el
}

// --- carried_variables -------------------------------------------------------------------------

// int() de Python sur un texte de chiffres, signe facultatif : (négatif, valeur) ; refusé sinon
fn ab_int(t: slice<u8>) -> (u64, u64) {
    var i: u64 = 0
    var neg: u64 = 0
    if (t.len > 0 && (t[0] == '+' || t[0] == '-')) {
        if (t[0] == '-') {
            neg = 1
        }
        i = 1
    }
    if (i >= t.len) {
        lw_refuse("un emplacement de pile illisible")
    }
    var x: u64 = 0
    while (i < t.len) {
        if (t[i] < '0' || t[i] > '9' || x > 100000000000000) {
            lw_refuse("un emplacement de pile illisible")
        }
        x = x * 10 + u64(t[i] - '0')
        i += 1
    }
    return (neg, x)
}

fn ab_starts(t: slice<u8>, w: slice<u8>) -> bool {
    if (t.len < w.len) {
        return 0
    }
    return uc_same(t[0..w.len], w)
}

// t sans les ']' de la fin (rstrip)
fn ab_rstrip(t: slice<u8>) -> slice<u8> {
    var k: u64 = t.len
    while (k > 0 && t[k - 1] == ']') {
        k -= 1
    }
    var r: slice<u8> = t[0..k]
    return r
}

// La valeur de la clé v (un texte de l'arène) dans le dict d, un handle ; 0 si elle est absente
fn ab_dict_value(n: ptr<IrNodes>, d: u64, v: u64) -> u64 {
    var j: u64 = xn_dict_find(n, d, v)
    if (j == 0) {
        return 0
    }
    return xn_word(n, d, j + 1)
}

// analysis.variable_key : où vit la variable v de la fonction f, interné ; LW_NONE si nulle part
fn ab_variable_key(a: ptr<AbCtx>, f: u64, v: u64) -> u64 {
    var s: ptr<LwCtx> = a[0].s
    var n: ptr<IrNodes> = s[0].n
    var x: u64 = ab_dict_value(n, xw_get(n, f, "allocated"), v)
    if (x != 0) {
        var first: slice<u8> = xn_text(n, x)
        if (first.len == 0) {
            x = 0
        }
    }
    if (x == 0) {
        x = ab_dict_value(n, xw_get(n, f, "names"), v)
        if (x == 0) {
            return LW_NONE
        }
    }
    var place: slice<u8> = xn_text(n, x)
    if (place.len >= 7) {
        var tail: slice<u8> = place[place.len - 7..place.len]
        if (uc_same(tail, " (pile)")) {
            place = place[0..place.len - 7]      // une variable déversée (sema) : son emplacement
        }
    }
    if (ab_starts(place, "[x29, #")) {
        var (neg: u64, mag: u64) = ab_int(ab_rstrip(place[7..place.len]))
        lw_b_reset(s)
        lw_b_add(s, "mem:x29+")
        lw_b_int(s, neg, mag, 0)
        return lw_b_intern(s)
    }
    if (ab_starts(place, "[rsp")) {
        var rest: slice<u8> = ab_rstrip(place[4..place.len])
        var buf: [u8; 64]
        var k: u64 = 0
        for (var i: u64 = 0; i < rest.len; i += 1) {
            if (rest[i] != ' ') {
                if (k >= 64) {
                    lw_refuse("un emplacement de pile illisible")
                }
                buf[k] = rest[i]
                k += 1
            }
        }
        var neg: u64 = 0
        var mag: u64 = 0
        if (k > 0) {
            var (ng: u64, mg: u64) = ab_int(buf[0..k])
            neg = ng
            mag = mg
        }
        lw_b_reset(s)
        lw_b_add(s, "mem:rsp")
        lw_b_int(s, neg, mag, 1)
        return lw_b_intern(s)
    }
    var t: ptr<IsaTab> = ab_isa(a)
    var r: u64 = is_register(t, place)
    if (r == IS_NONE) {
        return LW_NONE
    }
    var reg: ptr<IsReg> = is_reg_at(t, r)
    var canon: slice<u8> = reg[0].canonical
    return lw_intern(s, canon)
}

// Les clés du dict d : leur emplacement (ab_variable_key) désigne la variable, la dernière gagne
fn ab_names_of(a: ptr<AbCtx>, f: u64, d: u64) {
    var s: ptr<LwCtx> = a[0].s
    var n: ptr<IrNodes> = s[0].n
    for (var i: u64 = 0; i < xn_aux(n, d); i += 1) {
        var v: u64 = xn_word(n, d, 1 + 2 * i)
        var key: u64 = ab_variable_key(a, f, v)
        if (key != LW_NONE) {
            var vt: slice<u8> = xn_text(n, v)
            vec_push_or_exit(u64, &a[0].seen, a[0].h, key)
            vec_push_or_exit(u64, &a[0].seen, a[0].h, lw_intern(s, vt))
        }
    }
}

fn ab_less(a: ptr<AbCtx>, x: u64, y: u64) -> bool {
    var p: slice<u8> = lw_name(a[0].s, x)
    var q: slice<u8> = lw_name(a[0].s, y)
    var k: u64 = p.len
    if (q.len < k) {
        k = q.len
    }
    for (var i: u64 = 0; i < k; i += 1) {
        if (p[i] != q[i]) {
            return p[i] < q[i]
        }
    }
    return p.len < q.len
}

// analysis.carried_variables, sans transferts : dans a.ids, les textes internés triés
fn ab_carried(a: ptr<AbCtx>, f: u64) {
    var s: ptr<LwCtx> = a[0].s
    var n: ptr<IrNodes> = s[0].n
    a[0].seen.len = 0
    ab_names_of(a, f, xw_get(n, f, "allocated"))
    ab_names_of(a, f, xw_get(n, f, "names"))
    var names: u64 = s[0].names.len
    ab_fill(a, &a[0].varof, names, LW_NONE)
    for (var j: u64 = 0; j + 1 < a[0].seen.len; j += 2) {
        ab_set(&a[0].varof, ab_get(&a[0].seen, j), ab_get(&a[0].seen, j + 1))
    }
    // written (mark : 1) ; read_first (mark : 2 si pas encore écrit), dans a.seen
    ab_fill(a, &a[0].mark, names, 0)
    a[0].seen.len = 0
    for (var i: u64 = 0; i < s[0].out.len; i += 1) {
        var li: ptr<LwInstr> = ab_li(a, i)
        for (var k: u64 = 0; k < li[0].nuops; k += 1) {
            var u: ptr<LwUop> = ab_uop(a, li, k)
            for (var q: u64 = 0; q < u[0].nsrcs; q += 1) {
                var r: u64 = u[0].srcs[q]
                if (ab_get(&a[0].mark, r) == 0) {
                    ab_set(&a[0].mark, r, 2)
                    vec_push_or_exit(u64, &a[0].seen, a[0].h, r)
                }
            }
            for (var q: u64 = 0; q < u[0].nwrites; q += 1) {
                var wr: u64 = u[0].writes[q]
                ab_set(&a[0].mark, wr, ab_get(&a[0].mark, wr) | 1)
            }
        }
    }
    a[0].ids.len = 0
    for (var j: u64 = 0; j < a[0].seen.len; j += 1) {
        var r: u64 = ab_get(&a[0].seen, j)
        if (ab_get(&a[0].mark, r) & 1 != 0 && r != s[0].flags_id) {
            var x: u64 = ab_get(&a[0].varof, r)
            if (x == LW_NONE) {
                x = r
            }
            // insertion triée, sans doublon (un texte interné une fois : même rang, même texte)
            var at: u64 = a[0].ids.len
            var dup: u64 = 0
            for (var q: u64 = 0; q < a[0].ids.len; q += 1) {
                if (ab_get(&a[0].ids, q) == x) {
                    dup = 1
                }
            }
            if (dup == 0) {
                vec_push_or_exit(u64, &a[0].ids, a[0].h, x)
                while (at > 0 && ab_less(a, x, ab_get(&a[0].ids, at - 1))) {
                    ab_set(&a[0].ids, at, ab_get(&a[0].ids, at - 1))
                    at -= 1
                }
                ab_set(&a[0].ids, at, x)
            }
        }
    }
}
