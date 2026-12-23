// std.work : un pool de threads et le vol de travail (#204), écrits en cpu-lang.
//
//   import std.work
//   var h: Heap
//   heap_init(&h, 1 << 30)
//   var w: Work
//   work_start(&w, &h, 3, PIN_P, 4, PIN_E)     // 3 threads sur des P-cores, 4 sur des E-cores, et
//                                               // celui qui appelle : 8 en tout
//   work_spawn(&w, &task, arg)                  // task(arg, &w) : une tâche, qui peut en lancer d'autres
//   work_wait(&w)                               // celui qui appelle travaille aussi, jusqu'à la fin de tout
//   work_stop(&w, &h)                           // les threads sortent, la mémoire revient au tas
//
// Chaque thread a sa deque de Chase-Lev (WORK_CAP tâches, dans son propre bloc du tas : 32 Kio) : il pousse et reprend en bas, sans cas
// sauf pour la dernière tâche ; un thread sans travail vole en haut de celle d'un autre, par un cas.
// Le haut, le bas et les compteurs du thread sont chacun sur leur ligne. Une deque pleine : la tâche
// tourne tout de suite dans celui qui la lance.
//
// Un thread sans travail tourne WORK_IDLE fois (pause), puis dort sur un futex ; work_spawn en
// réveille un s'il y en a d'endormis (une lecture de sleepers, sans barrière : un réveil peut se
// perdre, le travail se fait quand même, par celui qui appelle work_wait, qui ne dort jamais).
//
// Les compteurs (work_tasks, work_steals, work_cas) : tâches exécutées, vols réussis, cas tentés
// pour voler, sommés sur les threads. steals_per_task = work_steals / work_tasks, cas_per_steal =
// work_cas / work_steals.
@safety(ptr)
import std.alloc
import std.option
import std.thread

const WORK_MAX = 16                        // threads, celui qui appelle compris
const WORK_CAP = 2048                      // tâches par deque (une puissance de 2)
const WORK_WORDS = 4096                    // le bloc d'un thread : 2048 arguments, puis 2048 fonctions
                                           // (32 Kio : une classe du tas, sans mmap)
const WORK_END = 24                        // dans Work.ends, par thread : haut [0], bas [8], compteurs
                                           // [16..18], chacun sur sa ligne
const WORK_STACK = 262144
const WORK_IDLE = 64                       // tours sans travail avant de dormir

tls var _work_me: u64                      // le numéro du thread dans son pool (0 : celui qui appelle)

struct Work {
    n: u64                                 // threads, celui qui appelle compris
    user: u64                              // libre : ce que les tâches partagent
    heads: ?ptr<u64>                       // les threads lancés (std.thread), 0 : aucun
    _p: [u64; 5]
    pending: u64                           // tâches lancées et pas finies (sa ligne)
    _q: [u64; 7]
    stop: u64                              // 1 : les threads sortent (sa ligne)
    _r: [u64; 7]
    sleepers: u64                          // threads endormis sur epoch (sa ligne, avec epoch)
    epoch: u64                             // le futex : + 1 à chaque réveil
    _s: [u64; 6]
    blocks: [u64; 16]                      // le bloc de chaque thread
    ends: [u64; 384]                       // WORK_END mots par thread
}

// le thread me du pool w : prend du travail jusqu'à ce que stop passe à 1
fn _work_thread(at: u64, me: u64, a2: u64, a3: u64, a4: u64, a5: u64) {
    unsafe { var w: ptr<Work> = ptr<Work>(at) }
    _work_me = me
    var stop: u64 = 0
    var idle: u64 = 0
    while (stop == 0) {
        var did: bool = _work_one(w, me)
        if (did) {
            idle = 0
        } else {
            idle += 1
            pause()
        }
        if (idle >= WORK_IDLE) {           // dormir : work_spawn ou work_stop réveillent
            var e: u64 = atomic_load(w[0].epoch, acquire)
            atomic_add(w[0].sleepers, 1)
            stop = atomic_load(w[0].stop, acquire)
            if (stop == 0) {
                wait(&w[0].epoch, e)
            }
            atomic_add(w[0].sleepers, 18446744073709551615)
            idle = 0
        }
        stop = atomic_load(w[0].stop, acquire)
    }
}

/// n_p threads épinglés selon pin_p (PIN_P), n_e selon pin_e (PIN_E ; 0 : où le noyau veut), plus
/// celui qui appelle ; faux si n_p + n_e + 1 dépasse WORK_MAX ou si le tas refuse (rien n'est lancé)
fn work_start(w: ptr<Work>, h: ptr<Heap>, n_p: u64, pin_p: u64, n_e: u64, pin_e: u64) -> bool {
    var n: u64 = n_p + n_e + 1
    if (n > WORK_MAX) {
        return 0
    }
    for (var k: u64 = 0; k < n; k += 1) {
        var got: Option<ptr<u64>> = alloc(u64, h, WORK_WORDS)
        if (got.tag == Option.None) {
            for (var back: u64 = 0; back < k; back += 1) {
                unsafe { var old: ptr<u64> = ptr<u64>(w[0].blocks[back]) }
                dealloc(u64, h, old, WORK_WORDS)
            }
            return 0
        }
        w[0].blocks[k] = u64(got.Some)
        var at: u64 = k * WORK_END
        w[0].ends[at] = 1                  // haut et bas partent de 1 : bas - 1 ne passe pas sous 0
        w[0].ends[at + 8] = 1
        w[0].ends[at + 16] = 0
        w[0].ends[at + 17] = 0
        w[0].ends[at + 18] = 0
    }
    w[0].n = n
    w[0].pending = 0
    w[0].stop = 0
    w[0].sleepers = 0
    w[0].epoch = 0
    w[0].heads = 0
    _work_me = 0
    for (var j: u64 = 1; j < n; j += 1) {
        var t: ptr<u64> = thread_make(w[0].heads, WORK_STACK, &_work_thread)
        t[0] = u64(w)
        unsafe { t[1] = j }
        unsafe { t[2] = 0 }
        unsafe { t[3] = 0 }
        unsafe { t[4] = 0 }
        unsafe { t[5] = 0 }
        var pin: u64 = pin_e
        if (j <= n_p) {
            pin = pin_p
        }
        if (pin != 0) {                    // 0 : où le noyau veut
            thread_pin(t, pin, 18446744073709551615)
        }
        w[0].heads = thread_start(t)
    }
    return 1
}

/// une tâche de plus, f(arg, w), en bas de la deque du thread qui appelle
fn work_spawn(w: ptr<Work>, f: fn(u64, ptr<Work>), arg: u64) {
    var me: u64 = _work_me
    unsafe { var d: ptr<u64> = ptr<u64>(w[0].blocks[me]) }
    var x: ptr<u64> = &w[0].ends[me * WORK_END]
    unsafe { var bottom: u64 = x[8] }
    var top: u64 = atomic_load(x[0], acquire)
    var used: u64 = bottom - top
    if (used >= WORK_CAP) {                // pleine : tout de suite, ici
        unsafe { x[16] = x[16] + 1 }
        f(arg, w)
        return
    }
    var slot: u64 = bottom & (WORK_CAP - 1)
    unsafe { d[slot] = arg }
    unsafe { var fs: ptr<fn(u64, ptr<Work>)> = ptr<fn(u64, ptr<Work>)>(u64(d) + 8 * WORK_CAP) }
    unsafe { fs[slot] = f }
    atomic_add(w[0].pending, 1)
    var next: u64 = bottom + 1
    unsafe { atomic_store(x[8], next, release) }
    var asleep: u64 = atomic_load(w[0].sleepers, relaxed)
    if (asleep != 0) {                     // un thread qui dort : un de réveillé
        atomic_add(w[0].epoch, 1)
        var woke: u64 = wake(&w[0].epoch, 1)
    }
}

// une tâche prise en bas de sa propre deque, ou volée en haut d'une autre, exécutée ; faux sans rien
fn _work_one(w: ptr<Work>, me: u64) -> bool {
    unsafe { var d: ptr<u64> = ptr<u64>(w[0].blocks[me]) }
    var x: ptr<u64> = &w[0].ends[me * WORK_END]
    unsafe { var bottom: u64 = x[8] - 1 }
    unsafe { atomic_store(x[8], bottom, relaxed) }
    fence()
    var top: u64 = atomic_load(x[0], relaxed)
    if (top <= bottom) {
        var slot: u64 = bottom & (WORK_CAP - 1)
        unsafe { var arg: u64 = d[slot] }
        unsafe { var fs: ptr<fn(u64, ptr<Work>)> = ptr<fn(u64, ptr<Work>)>(u64(d) + 8 * WORK_CAP) }
        unsafe { var f: fn(u64, ptr<Work>) = fs[slot] }
        var mine: bool = 1
        if (top == bottom) {               // la dernière : un voleur peut la prendre aussi
            var next: u64 = top + 1
            mine = cas(x[0], top, next)
            var back: u64 = bottom + 1
            unsafe { atomic_store(x[8], back, relaxed) }
        }
        if (mine) {
            unsafe { x[16] = x[16] + 1 }
            f(arg, w)
            atomic_add(w[0].pending, 18446744073709551615)
            return 1
        }
        return 0
    }
    var undo: u64 = bottom + 1
    unsafe { atomic_store(x[8], undo, relaxed) }
    // rien chez soi : voler, en commençant par le suivant
    var n: u64 = w[0].n
    var v: u64 = me + 1
    for (var k: u64 = 1; k < n; k += 1) {
        if (v >= n) {
            v = 0
        }
        var y: ptr<u64> = &w[0].ends[v * WORK_END]
        var vt: u64 = atomic_load(y[0], acquire)
        fence()
        unsafe { var vbot: u64 = atomic_load(y[8], acquire) }
        if (vt < vbot) {
            unsafe { var e: ptr<u64> = ptr<u64>(w[0].blocks[v]) }
            var vslot: u64 = vt & (WORK_CAP - 1)
            unsafe { var varg: u64 = e[vslot] }
            unsafe { var vfs: ptr<fn(u64, ptr<Work>)> = ptr<fn(u64, ptr<Work>)>(u64(e) + 8 * WORK_CAP) }
            unsafe { var vf: fn(u64, ptr<Work>) = vfs[vslot] }
            unsafe { x[18] = x[18] + 1 }
            var vnext: u64 = vt + 1
            var got: bool = cas(y[0], vt, vnext)
            if (got) {
                unsafe { x[17] = x[17] + 1 }
                unsafe { x[16] = x[16] + 1 }
                vf(varg, w)
                atomic_add(w[0].pending, 18446744073709551615)
                return 1
            }
        }
        v += 1
    }
    return 0
}

/// celui qui appelle travaille aussi, jusqu'à ce que toutes les tâches lancées soient finies
fn work_wait(w: ptr<Work>) {
    var left: u64 = atomic_load(w[0].pending, acquire)
    while (left != 0) {
        var did: bool = _work_one(w, 0)
        if (did == 0) {
            pause()
        }
        left = atomic_load(w[0].pending, acquire)
    }
}

/// les threads sortent (après work_wait), la mémoire revient au tas
fn work_stop(w: ptr<Work>, h: ptr<Heap>) {
    atomic_store(w[0].stop, 1, release)
    atomic_add(w[0].epoch, 1)
    var woke: u64 = wake(&w[0].epoch, WORK_MAX)
    thread_join_all(w[0].heads)
    for (var k: u64 = 0; k < w[0].n; k += 1) {
        unsafe { var d: ptr<u64> = ptr<u64>(w[0].blocks[k]) }
        dealloc(u64, h, d, WORK_WORDS)
    }
}

// la somme d'un compteur (16 : tâches, 17 : vols réussis, 18 : cas tentés) sur les threads
fn _work_count(w: ptr<Work>, which: u64) -> u64 {
    var total: u64 = 0
    for (var k: u64 = 0; k < w[0].n; k += 1) {
        var at: u64 = k * WORK_END + which
        total += w[0].ends[at]
    }
    return total
}

/// tâches exécutées
fn work_tasks(w: ptr<Work>) -> u64 {
    return _work_count(w, 16)
}

/// vols réussis
fn work_steals(w: ptr<Work>) -> u64 {
    return _work_count(w, 17)
}

/// cas tentés pour voler
fn work_cas(w: ptr<Work>) -> u64 {
    return _work_count(w, 18)
}

// la somme de 1 à n par des tâches qui se coupent en deux jusqu'à 64 nombres
fn _work_sum(arg: u64, w: ptr<Work>) {
    var lo: u64 = arg >> 32
    var hi: u64 = arg & 4294967295
    if (hi - lo <= 64) {
        var s: u64 = 0
        for (var i: u64 = lo; i < hi; i += 1) {
            s += i
        }
        unsafe { var out: ptr<u64> = ptr<u64>(w[0].user) }
        atomic_add(out[0], s)
        return
    }
    var mid: u64 = (lo + hi) >> 1
    var left: u64 = (lo << 32) | mid
    var right: u64 = (mid << 32) | hi
    work_spawn(w, &_work_sum, left)
    _work_sum(right, w)
}

test "work : une somme coupée en tâches, sur 3 threads" {
    var h: Heap
    assert(heap_init(&h, 1 << 26))
    var w: Work
    assert(work_start(&w, &h, 0, 0, 2, 0))
    var total: [u64; 8]
    total[0] = 0
    w.user = u64(&total[0])
    work_spawn(&w, &_work_sum, 1 << 32 | 100001)
    work_wait(&w)
    assert(total[0] == 5000050000)
    assert(work_tasks(&w) >= 1000)
    var steals: u64 = work_steals(&w)
    var tries: u64 = work_cas(&w)
    assert(steals <= tries)
    work_stop(&w, &h)
}
