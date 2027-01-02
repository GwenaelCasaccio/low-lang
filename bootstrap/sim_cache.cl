// bootstrap/sim_cache.cl : la hiérarchie de caches de sim/cache.Hierarchy, côté lecture, et le
// cache d'instructions de sim/icache (CodeFetch, cold_pass), pour le front-end (#947, étape 3, P4).
//
// Un outil (préfixe sim_) : hors du sous-ensemble gelé, compilé par ir.cl. LRU par ensemble (les
// lignes d'un ensemble rangées de la moins récente à la plus récente, comme l'ordre d'un dict
// Python), le prefetch de la ligne suivante dans le L1, le streamer du L2 (32 pages suivies, 8
// lignes d'avance, sans next_page). Les écritures (dirty, writebacks), les TLB et la cohérence
// viendront avec P7.

import std.alloc
import std.array
import std.io
import std.sys
import uarch

const HC_LINE = 64
const HC_PAGE_LINES = 64    // 4096 / 64
const HC_LEVELS = 8
const HC_TRACKED = 32
const HC_DISTANCE = 8
const HC_NONE = 18446744073709551615

struct HcLevel {
    sets: u64
    ways: u64
    latency: u64
    cnt: ptr<u64>       // les lignes de chaque ensemble
    lines: ptr<u64>     // sets * ways : de la moins récente à la plus récente
}

struct HcCache {
    h: ptr<Heap>
    nl: u64
    lv: [HcLevel; 8]
    // le streamer : les pages suivies, de la moins récente à la plus récente
    ns: u64
    page: [u64; 32]
    last: [i64; 32]
    dir: [i64; 32]
    conf: [u64; 32]
    ahead: [i64; 32]
    has_ahead: [u64; 32]
}

fn hc_level(c: ptr<HcCache>, k: u64, size: u64, ways: u64) {
    var lw: u64 = HC_LINE * ways
    var sets: u64 = size / lw
    if (sets < 1) {
        sets = 1
    }
    c[0].lv[k].sets = sets
    c[0].lv[k].ways = ways
    c[0].lv[k].cnt = alloc_or_exit(u64, c[0].h, sets)
    c[0].lv[k].lines = alloc_or_exit(u64, c[0].h, sets * ways)
    for (var s: u64 = 0; s < sets; s += 1) {
        unsafe { c[0].lv[k].cnt[s] = 0 }
    }
}

// Hierarchy((ua.l1i, *ua.caches[1:]), prefetch=True)
fn hc_init_code(c: ptr<HcCache>, h: ptr<Heap>, u: ptr<Uarch>) {
    c[0].h = h
    c[0].ns = 0
    c[0].nl = 0
    hc_level(c, 0, u[0].l1i.size, u[0].l1i.ways)
    c[0].nl = 1
    var d: ptr<UaCache> = u[0].caches.data
    for (var i: u64 = 1; i < u[0].caches.len; i += 1) {
        if (c[0].nl >= HC_LEVELS) {
            eprint("simdump : trop de niveaux de cache (pas encore)\n")
            sys_exit_group(3)
        }
        unsafe { var sz: u64 = d[i].size }
        unsafe { var wy: u64 = d[i].ways }
        hc_level(c, c[0].nl, sz, wy)
        c[0].nl += 1
    }
}

fn hc_free(c: ptr<HcCache>) {
    for (var k: u64 = 0; k < c[0].nl; k += 1) {
        dealloc(u64, c[0].h, c[0].lv[k].cnt, c[0].lv[k].sets)
        dealloc(u64, c[0].h, c[0].lv[k].lines, c[0].lv[k].sets * c[0].lv[k].ways)
    }
    c[0].nl = 0
}

// La position de line dans son ensemble du niveau k, HC_NONE
fn hc_find(c: ptr<HcCache>, k: u64, line: u64) -> u64 {
    var ns: u64 = c[0].lv[k].sets
    var s: u64 = line % ns
    var base: u64 = s * c[0].lv[k].ways
    unsafe { var n: u64 = c[0].lv[k].cnt[s] }
    for (var j: u64 = 0; j < n; j += 1) {
        unsafe { var x: u64 = c[0].lv[k].lines[base + j] }
        if (x == line) {
            return j
        }
    }
    return HC_NONE
}

// La ligne à la position j de son ensemble passe la plus récente
fn hc_touch(c: ptr<HcCache>, k: u64, line: u64, j: u64) {
    var ns: u64 = c[0].lv[k].sets
    var s: u64 = line % ns
    var base: u64 = s * c[0].lv[k].ways
    unsafe { var n: u64 = c[0].lv[k].cnt[s] }
    for (var i: u64 = j; i + 1 < n; i += 1) {
        unsafe { c[0].lv[k].lines[base + i] = c[0].lv[k].lines[base + i + 1] }
    }
    unsafe { c[0].lv[k].lines[base + n - 1] = line }
}

// Une ligne absente entre au niveau k, la moins récente sortie si l'ensemble est plein
fn hc_insert(c: ptr<HcCache>, k: u64, line: u64) {
    var ns: u64 = c[0].lv[k].sets
    var s: u64 = line % ns
    var w: u64 = c[0].lv[k].ways
    var base: u64 = s * w
    unsafe { var n: u64 = c[0].lv[k].cnt[s] }
    if (n >= w) {
        for (var i: u64 = 0; i + 1 < n; i += 1) {
            unsafe { c[0].lv[k].lines[base + i] = c[0].lv[k].lines[base + i + 1] }
        }
        n -= 1
    }
    unsafe { c[0].lv[k].lines[base + n] = line }
    unsafe { c[0].lv[k].cnt[s] = n + 1 }
}

// Hierarchy._fetch : line amenée au niveau into et au-dessus ; le niveau qui l'avait
fn hc_fetch(c: ptr<HcCache>, line: u64, into: u64) -> u64 {
    var found: u64 = c[0].nl
    for (var k: u64 = into; k < c[0].nl; k += 1) {
        var j: u64 = hc_find(c, k, line)
        if (j != HC_NONE) {
            hc_touch(c, k, line, j)
            found = k
            break
        }
    }
    var k: u64 = found
    while (k > into) {
        k -= 1
        hc_insert(c, k, line)
    }
    return found
}

// Le streamer : la page la plus récente prend la place d'indice i (retirée de l'ordre)
fn hc_stream_pop(c: ptr<HcCache>, i: u64) {
    for (var j: u64 = i; j + 1 < c[0].ns; j += 1) {
        c[0].page[j] = c[0].page[j + 1]
        c[0].last[j] = c[0].last[j + 1]
        c[0].dir[j] = c[0].dir[j + 1]
        c[0].conf[j] = c[0].conf[j + 1]
        c[0].ahead[j] = c[0].ahead[j + 1]
        c[0].has_ahead[j] = c[0].has_ahead[j + 1]
    }
    c[0].ns -= 1
}

// Hierarchy._prefetch
fn hc_prefetch(c: ptr<HcCache>, line: u64) {
    hc_fetch(c, line + 1, 0)
    if (c[0].nl < 2) {
        return
    }
    var page: u64 = line / HC_PAGE_LINES
    var at: u64 = HC_NONE
    for (var i: u64 = 0; i < c[0].ns; i += 1) {
        if (c[0].page[i] == page) {
            at = i
        }
    }
    if (at == HC_NONE) {
        if (c[0].ns >= HC_TRACKED) {
            hc_stream_pop(c, 0)
        }
        var e: u64 = c[0].ns
        c[0].page[e] = page
        c[0].last[e] = i64(line)
        c[0].dir[e] = 0
        c[0].conf[e] = 0
        c[0].ahead[e] = 0
        c[0].has_ahead[e] = 0
        c[0].ns += 1
        return
    }
    var st_last: i64 = c[0].last[at]
    var st_dir: i64 = c[0].dir[at]
    var st_conf: u64 = c[0].conf[at]
    var st_ahead: i64 = c[0].ahead[at]
    var st_has: u64 = c[0].has_ahead[at]
    hc_stream_pop(c, at)
    var ln: i64 = i64(line)
    var step: i64 = ln - st_last
    var direction: i64 = 0
    if (step > 0) {
        direction = 1
    } else if (step < 0) {
        direction = 0 - 1
    }
    if (direction != 0 && direction == st_dir) {
        st_conf += 1
    } else {
        st_conf = 0
    }
    if (direction != st_dir) {
        st_has = 0
    }
    st_dir = direction
    st_last = ln
    if (st_conf >= 1) {
        var start: i64 = ln + direction
        if (st_has == 1 && (st_ahead - ln) * direction > 0) {
            start = st_ahead + direction
        }
        var stop: i64 = ln + i64(HC_DISTANCE) * direction
        var target: i64 = start
        while ((direction > 0 && target < stop + direction) || (direction < 0 && target > stop + direction)) {
            if (target < 0) {
                break
            }
            var tu: u64 = u64(target)
            var tp: u64 = tu / HC_PAGE_LINES
            if (tp != page) {
                break
            }
            hc_fetch(c, u64(target), 1)
            st_ahead = target
            st_has = 1
            target += direction
        }
    }
    var e: u64 = c[0].ns
    c[0].page[e] = page
    c[0].last[e] = st_last
    c[0].dir[e] = st_dir
    c[0].conf[e] = st_conf
    c[0].ahead[e] = st_ahead
    c[0].has_ahead[e] = st_has
    c[0].ns += 1
}

// Hierarchy.access(address) d'un octet, en lecture : le niveau qui l'a servi
fn hc_access(c: ptr<HcCache>, address: u64) -> u64 {
    var line: u64 = address / HC_LINE
    var j: u64 = hc_find(c, 0, line)
    if (j != HC_NONE) {
        hc_touch(c, 0, line, j)
        return 0
    }
    var found: u64 = hc_fetch(c, line, 0)
    if (found > 0) {
        hc_prefetch(c, line)
    }
    return found
}

// --- icache.CodeFetch --------------------------------------------------------------------------

struct HcFetch {
    u: ptr<Uarch>
    c: HcCache
    lo: ptr<u64>        // les lignes de chaque entrée du corps : lo[i] .. hi[i] inclus
    hi: ptr<u64>
    last: u64           // HC_NONE : aucune
    misses: u64
}

fn hc_fetch_init(f: ptr<HcFetch>, h: ptr<Heap>, u: ptr<Uarch>, lo: ptr<u64>, hi: ptr<u64>) {
    f[0].u = u
    hc_init_code(&f[0].c, h, u)
    f[0].lo = lo
    f[0].hi = hi
    f[0].last = HC_NONE
    f[0].misses = 0
}

fn hc_fetch_free(f: ptr<HcFetch>) {
    hc_free(&f[0].c)
}

// CodeFetch.latency
fn hc_latency(f: ptr<HcFetch>, level: u64) -> u64 {
    if (level == 0) {
        return 0
    }
    var u: ptr<Uarch> = f[0].u
    if (level < u[0].caches.len) {
        var d: ptr<UaCache> = u[0].caches.data
        unsafe { return d[level].latency }
    }
    return u[0].dram_latency
}

// CodeFetch.stall : les cycles d'attente avant de livrer l'entrée idx
fn hc_stall(f: ptr<HcFetch>, idx: u64) -> u64 {
    var worst: u64 = 0
    unsafe { var a: u64 = f[0].lo[idx] }
    unsafe { var b: u64 = f[0].hi[idx] }
    for (var ln: u64 = a; ln <= b; ln += 1) {
        if (ln == f[0].last) {
            continue
        }
        f[0].last = ln
        var level: u64 = hc_access(&f[0].c, ln * HC_LINE)
        if (level != 0) {
            f[0].misses += 1
            var l: u64 = hc_latency(f, level)
            if (l > worst) {
                worst = l
            }
        }
    }
    return worst
}

// CodeFetch.warm sur un ordre (order[0..n])
fn hc_warm(f: ptr<HcFetch>, order: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        unsafe { var idx: u64 = order[i] }
        hc_stall(f, idx)
    }
    f[0].misses = 0
}
