// Le moteur de `cpu-lang bench`, `bench --against`, `profile -f` et des comparaisons d'`advise`
// (#294), sans la libc : il appelle une fonction avec ses @data et écrit ce qu'il a compté.
//
//   bench TRAVAIL RAPPORT
//
// TRAVAIL (benchrun.py l'écrit) : des u64, puis le contenu des tampons. RAPPORT : une ligne par
// mesure, des entiers bruts (ticks, nanosecondes, événements) ; les cycles, les médianes et les
// moyennes se calculent dans benchrun.py. La sortie de la fonction mesurée n'y touche pas.
//
// Le temps : rdtsc sur x86-64, cntvct_el0 sur aarch64, lisibles par tous. Ils avancent à une
// fréquence fixe, pas à celle du cœur : avant et après les appels de chaque essai, une chaîne
// d'additions dépendantes (un cycle chacune) donne l'horloge du cœur. Deux calibrations qui
// diffèrent de plus de 2 % : l'horloge a changé pendant l'essai, il est refait.
//
// Avant chaque appel, hors du temps compté, les globales et les tampons que la fonction modifie
// retrouvent leur contenu : chaque appel fait le même travail, dans l'état d'où part le
// simulateur. Un tampon que le premier appel laisse intact n'est plus recopié (il garderait dans
// les caches une table que les vrais appels n'y trouvent pas).
//
// @data(threads = N) : N threads, un par CPU, appellent la fonction ensemble ; on mesure le
// premier. Les lignes d'assembleur (horloge, appel avec ses registres, thread sans libc) sont
// dans bench_x86_64.s et bench_aarch64.s.

import std.mem
import std.num
import std.sys

extern fn cl_ticks(f: u64, args: ptr<u64>) -> u64       // les ticks d'un appel de f
extern fn cl_apply(f: u64, args: ptr<u64>, out: ptr<u64>)   // un appel ; out : rax/x0, xmm0/d0
extern fn cl_chain(turns: u64) -> u64                   // 32 additions dépendantes par tour, en ticks
extern fn cl_globals(table: ptr<u64>)                   // (adresse, octets) de chaque globale
extern fn cl_spawn(entry: u64, arg: u64) -> i64         // pthread_create si le programme a la libc
extern fn cl_target() -> u64                            // l'adresse de la fonction mesurée

const PAGE = 4096
const TURNS = 500000                 // x 32 : 16 M cycles, quelques ms
const BUFS = 8
const MAX_THREADS = 64
const GROUP = 8                      // événements par groupe
const NONE = 18446744073709551615    // ni valeur ni événement
const IOC_ENABLE = 9216
const IOC_DISABLE = 9217
const IOC_RESET = 9219

// les mots de TRAVAIL
const J_MODE = 0                     // 0 : temps, 1 : valeurs, 2 : compteurs autour de reps appels
const J_REPS = 1
const J_TRIALS = 2
const J_NBUF = 3
const J_NGLOBAL = 4
const J_THREADS = 5
const J_POINTER = 6                  // 1 : la fonction rend une adresse
const J_NGROUP = 7
const J_KIND = 8                     // 0 : valeur, 1 : globale k, 2 : tampon k, 3 : dans un tampon
const J_VALUE = 14
const J_FLOAT = 20                   // les bits de xmm0-7 / d0-d7
const J_REST = 28                    // CPU des threads, tampons, globales, groupes, contenus

global _REPORT: [i32; 1]
global _LINE: [u8; 512]
global _JOB: [ptr<u64>; 1]
global _BUF: [ptr<u8>; BUFS]
global _IMAGE: [ptr<u8>; BUFS]
global _BYTES: [u64; BUFS]
global _STRIDE: [u64; BUFS]
global _CHANGED: [u64; BUFS]
global _STATE: [u64; 1]              // 0 : aucun appel, 1 : un appel, 2 : les tampons modifiés connus
global _TABLE: [ptr<u64>; 1]         // par globale : adresse, octets
global _SAVED: [ptr<u64>; 1]         // par globale : sa copie, ou 0 (pas à remettre)
global _ARGS: [u64; 14]
global _OUT: [u64; 2]
global _THREAD_ARGS: [u64; 896]      // 14 par thread
global _ARRIVED: [u64; 1] align 64
global _GENERATION: [u64; 1] align 64
global _AFTER: [u64; 1] align 64      // rien d'écrit sur la ligne des deux précédentes

fn _perf_open(attr: ptr<u8>, group: i64) -> i64 for x86_64 {
    return syscall(298, attr, 0, -1, group, 0)
}

fn _perf_open(attr: ptr<u8>, group: i64) -> i64 for aarch64 {
    return syscall(241, attr, 0, -1, group, 0)
}

fn _ioctl(fd: i64, what: u64, arg: u64) -> i64 for x86_64 {
    return syscall(16, fd, what, arg)
}

fn _ioctl(fd: i64, what: u64, arg: u64) -> i64 for aarch64 {
    return syscall(29, fd, what, arg)
}

fn _affinity(set: ptr<u64>) -> i64 for x86_64 {
    return syscall(203, 0, 128, set)
}

fn _affinity(set: ptr<u64>) -> i64 for aarch64 {
    return syscall(122, 0, 128, set)
}

// --- le rapport -----------------------------------------------------------------------------

// `nom a b c`, en une écriture
fn _report(name: slice<u8>, v: ptr<u64>, n: u64) {
    var at: u64 = name.len
    copy_u8(&_LINE[0], name.ptr, at)
    for (var i: u64 = 0; i < n; i += 1) {
        _LINE[at] = ' '
        at += 1
        at += num_write_u64(&_LINE[at], v[i])
    }
    _LINE[at] = '\n'
    sys_write(_REPORT[0], &_LINE[0], at + 1)
}

// ce qui a échoué, et son errno
fn _fail(name: slice<u8>, got: i64) {
    var v: [u64; 1]
    v[0] = u64(0 - got)
    _report(name, v, 1)
    sys_exit_group(3)
}

// --- la mémoire -----------------------------------------------------------------------------

fn _pages(bytes: u64) -> ptr<u8> {
    var none: ?ptr<u8> = 0
    var got: i64 = sys_mmap(none, bytes + PAGE, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (got < 0) {
        _fail("memory", got)
    }
    return ptr<u8>(got)
}

fn _prepare(job: ptr<u64>) -> ptr<u64> {
    var nbuf: u64 = job[J_NBUF]
    var nglobal: u64 = job[J_NGLOBAL]
    var threads: u64 = job[J_THREADS]
    var at: u64 = J_REST + threads
    for (var k: u64 = 0; k < nbuf; k += 1) {
        var bytes: u64 = job[at]
        var offset: u64 = job[at + 1]
        var stride: u64 = job[at + 2]
        var total: u64 = (offset + bytes + stride * threads + 8192 + PAGE - 1) & 18446744073709547520
        var p: ptr<u8> = _pages(total)
        fill_bytes(p, 0, total)                    // chaque page a sa place, comme après memset
        _BUF[k] = &p[offset]
        _BYTES[k] = bytes
        _STRIDE[k] = stride
        at += 3
    }
    if (nglobal > 0) {
        var table: ptr<u64> = ptr<u64>(_pages(16 * nglobal))
        var saved: ptr<u64> = ptr<u64>(_pages(8 * nglobal))
        _TABLE[0] = table
        _SAVED[0] = saved
        cl_globals(table)
        for (var g: u64 = 0; g < nglobal; g += 1) {
            if (job[at + g] != 0) {
                var size: u64 = table[2 * g + 1]
                var kept: ptr<u8> = _pages(size)
                copy_u8(kept, ptr<u8>(table[2 * g]), size)
                saved[g] = u64(kept)
            }
        }
    }
    return &job[at + nglobal]
}

fn _images(job: ptr<u64>, contents: ptr<u8>) {
    var at: u64 = 0
    var nbuf: u64 = job[J_NBUF]
    for (var k: u64 = 0; k < nbuf; k += 1) {
        var bytes: u64 = _BYTES[k]
        var image: ptr<u8> = _pages(bytes)
        copy_u8(image, &contents[at], bytes)
        _IMAGE[k] = image
        at += bytes
    }
}

fn _arguments(job: ptr<u64>) {
    for (var i: u64 = 0; i < 6; i += 1) {
        var v: u64 = job[J_VALUE + i]
        var kind: u64 = job[J_KIND + i]
        if (kind == 1) {
            var table: ptr<u64> = _TABLE[0]
            v = table[2 * v]
        } else if (kind == 2) {
            v = u64(_BUF[v])
        } else if (kind == 3) {
            v = u64(_BUF[v >> 32]) + (v & 4294967295)
        }
        _ARGS[i] = v
    }
    for (var x: u64 = 0; x < 8; x += 1) {
        _ARGS[6 + x] = job[J_FLOAT + x]
    }
}

// Les globales et les tampons comme avant le premier appel.
fn _restore(nbuf: u64, nglobal: u64) {
    var table: ptr<u64> = _TABLE[0]
    var saved: ptr<u64> = _SAVED[0]
    for (var g: u64 = 0; g < nglobal; g += 1) {
        if (saved[g] != 0) {
            copy_u8(ptr<u8>(table[2 * g]), ptr<u8>(saved[g]), table[2 * g + 1])
        }
    }
    var state: u64 = _STATE[0]
    for (var k: u64 = 0; k < nbuf; k += 1) {
        if (state == 1) {
            var order: i64 = compare(u8, _BUF[k], _IMAGE[k], _BYTES[k])
            _CHANGED[k] = select(order != 0, 1, 0)
        }
        if (state == 0 || _CHANGED[k] != 0) {
            copy_u8(_BUF[k], _IMAGE[k], _BYTES[k])
        }
    }
    if (state < 2) {
        _STATE[0] = state + 1
    }
}

// --- le temps -------------------------------------------------------------------------------

fn _now() -> u64 {
    var ts: [i64; 2]
    sys_clock_gettime(1, ts)                       // CLOCK_MONOTONIC
    return u64(ts[0]) * 1000000000 + u64(ts[1])
}

// v[0] : les ticks de la chaîne, v[1] : ses nanosecondes
fn _clock(v: ptr<u64>) {
    var before: u64 = _now()
    v[0] = cl_chain(TURNS)
    v[1] = _now() - before
}

// Une barrière qui tourne : endormis, les threads se réveilleraient à des dizaines de
// microsecondes d'écart, une bonne part d'un appel.
fn _meet(threads: u64) {
    var round: u64 = atomic_load(_GENERATION[0], acquire)
    var before: u64 = atomic_add(_ARRIVED[0], 1)
    if (before + 1 == threads) {
        atomic_store(_ARRIVED[0], 0, release)
        var next: u64 = round + 1
        atomic_store(_GENERATION[0], next, release)
        return
    }
    var now: u64 = atomic_load(_GENERATION[0], acquire)
    while (now == round) {
        pause()
        now = atomic_load(_GENERATION[0], acquire)
    }
}

fn _pin(cpu: u64) {
    var set: [u64; 16]
    for (var i: u64 = 0; i < 16; i += 1) {
        set[i] = 0
    }
    set[(cpu >> 6) & 15] = 1 << (cpu & 63)
    var got: i64 = _affinity(set)
    if (got < 0) {
        _fail("cpu", got)
    }
}

// Les autres threads : essai après essai, jusqu'à la fin du processus.
fn _worker(t: u64) {
    var job: ptr<u64> = _JOB[0]
    var threads: u64 = job[J_THREADS]
    var reps: u64 = job[J_REPS]
    var f: u64 = cl_target()
    var clock: [u64; 2]
    var out: [u64; 2]
    _pin(job[J_REST + t])
    while (threads > 1) {
        _meet(threads)                             // calibrés ensemble : l'horloge baisse quand
        _clock(clock)                              // plusieurs cœurs travaillent
        for (var r: u64 = 0; r < reps; r += 1) {
            _meet(threads)                         // le premier a remis les données
            cl_apply(f, &_THREAD_ARGS[14 * t], out)
            _meet(threads)
        }
        _meet(threads)
        _clock(clock)
    }
}

fn _start_threads(job: ptr<u64>) {
    var threads: u64 = job[J_THREADS]
    for (var t: u64 = 0; t < threads; t += 1) {
        for (var i: u64 = 0; i < 14; i += 1) {
            var v: u64 = _ARGS[i]
            if (i < 6) {
                var kind: u64 = job[J_KIND + i]
                var value: u64 = job[J_VALUE + i]
                if (kind == 2) {
                    v += t * _STRIDE[value]
                } else if (kind == 3) {
                    v += t * _STRIDE[value >> 32]
                }
            }
            _THREAD_ARGS[14 * t + i] = v
        }
    }
    _pin(job[J_REST])
    var entry: fn(u64) = &_worker
    for (var w: u64 = 1; w < threads; w += 1) {
        var got: i64 = cl_spawn(u64(entry), w)
        if (got < 0) {
            _fail("thread", got)
        }
    }
}

// trié sur place (tri de Shell : quelques dizaines d'appels en général)
fn _order(a: ptr<u64>, n: u64) {
    var gap: u64 = n / 2
    while (gap > 0) {
        for (var i: u64 = gap; i < n; i += 1) {
            var x: u64 = a[i]
            var j: u64 = i
            while (j >= gap && a[j - gap] > x) {
                a[j] = a[j - gap]
                j -= gap
            }
            a[j] = x
        }
        gap = gap / 2
    }
}

fn _less(t: u64, empty: u64) -> u64 {
    if (t > empty) {
        return t - empty
    }
    return 0
}

fn _empty() {
    return
}

fn _time(job: ptr<u64>) {
    var f: u64 = cl_target()
    var reps: u64 = job[J_REPS]
    var trials: u64 = job[J_TRIALS]
    var threads: u64 = job[J_THREADS]
    var nbuf: u64 = job[J_NBUF]
    var nglobal: u64 = job[J_NGLOBAL]
    var nothing: fn() = &_empty
    var empty: u64 = NONE
    for (var i: u64 = 0; i < 1000; i += 1) {
        var e: u64 = cl_ticks(u64(nothing), _ARGS)
        empty = min(empty, e)
    }
    var v: [u64; 5]
    v[0] = empty
    _report("empty", v, 1)
    for (var w: u64 = 0; w < 20; w += 1) {         // une horloge stable avant le premier essai
        _clock(&v[1])
    }
    var each: ptr<u64> = ptr<u64>(8)       // un seul thread : jamais lu (ptr<T> n'est jamais nul, #82)
    if (threads > 1) {
        each = ptr<u64>(_pages(8 * reps))
        _start_threads(job)
    }
    var rejected: u64 = 0
    var done: u64 = 0
    while (done < trials) {
        if (threads > 1) {
            _meet(threads)
        }
        _clock(&v[1])
        var fastest: u64 = NONE
        for (var r: u64 = 0; r < reps; r += 1) {
            _restore(nbuf, nglobal)
            if (threads > 1) {
                _meet(threads)
                var together: u64 = cl_ticks(f, _ARGS)
                each[r] = _less(together, empty)
                _meet(threads)
            } else {
                var alone: u64 = cl_ticks(f, _ARGS)
                alone = _less(alone, empty)
                fastest = min(fastest, alone)
            }
        }
        if (threads > 1) {                         // la médiane : l'appel le plus rapide serait
            _meet(threads)                         // celui que les autres n'ont pas gêné
            _order(each, reps)
            fastest = each[reps / 2]
        }
        _clock(&v[3])
        var a: u64 = v[1]
        var b: u64 = v[3]
        var gap: u64 = max(a, b) - min(a, b)
        if (gap * 100 > a + b && rejected < 10 * trials) {
            rejected += 1                          // l'horloge a bougé de plus de 2 %
        } else {
            v[0] = fastest
            _report("trial", v, 5)
            done += 1
        }
    }
    v[0] = rejected
    _report("rejected", v, 1)
}

// --- les compteurs --------------------------------------------------------------------------

// Un groupe : n, les appels, puis (type, config) par événement. Ouverts ensemble ; where[e] : la
// place de l'événement e dans la lecture, ou NONE. Le descripteur du premier, ou -errno.
fn _open(group: ptr<u64>, where: ptr<u64>) -> i64 {
    var attr: [u64; 16]
    var n: u64 = group[0]
    var leader: i64 = -1
    var at: u64 = 0
    for (var e: u64 = 0; e < n; e += 1) {
        for (var i: u64 = 0; i < 16; i += 1) {
            attr[i] = 0
        }
        attr[0] = group[2 + 2 * e] | 128 << 32     // type, taille
        attr[1] = group[3 + 2 * e]
        attr[4] = 8                                // PERF_FORMAT_GROUP
        attr[5] = 96                               // sans le noyau ni l'hyperviseur
        if (e == 0) {
            attr[5] = 97                           // à l'arrêt
        }
        var fd: i64 = _perf_open(ptr<u8>(&attr[0]), leader)
        where[e] = NONE
        if (fd >= 0) {
            where[e] = at
            at += 1
        } else if (e == 0) {
            return fd
        }
        if (e == 0) {
            leader = fd
        }
    }
    return leader
}

// les comptes depuis la dernière lecture, dans l'ordre des événements, puis remis à zéro
fn _take(leader: i64, n: u64, where: ptr<u64>, into: ptr<u64>) {
    var d: [u64; 9]
    var got: i64 = sys_read(i32(leader), ptr<u8>(&d[0]), 72)
    for (var e: u64 = 0; e < n; e += 1) {
        into[e] = NONE
        if (got > 0 && where[e] != NONE) {
            into[e] = d[1 + where[e]]
        }
    }
    _ioctl(leader, IOC_RESET, 1)
}

// Après les essais, des passes à part : l'ioctl autour de chaque appel entre dans le noyau, ce
// qui dérange les caches et les prédicteurs. `base` : 1000 appels vides, `count` : la fonction.
fn _count(job: ptr<u64>, groups: ptr<u64>) {
    var f: u64 = cl_target()
    var nothing: fn() = &_empty
    var where: [u64; GROUP]
    var v: [u64; GROUP]
    var group: ptr<u64> = groups
    var ngroup: u64 = job[J_NGROUP]
    for (var g: u64 = 0; g < ngroup; g += 1) {
        var n: u64 = group[0]
        var calls: u64 = group[1]
        var leader: i64 = _open(group, where)
        if (leader < 0) {
            return
        }
        for (var i: u64 = 0; i < 1000; i += 1) {
            _ioctl(leader, IOC_ENABLE, 1)
            cl_apply(u64(nothing), _ARGS, _OUT)
            _ioctl(leader, IOC_DISABLE, 1)
        }
        _take(leader, n, where, v)
        _report("base", v, n)
        for (var r: u64 = 0; r < calls; r += 1) {
            _restore(job[J_NBUF], job[J_NGLOBAL])
            _ioctl(leader, IOC_ENABLE, 1)
            cl_apply(f, _ARGS, _OUT)
            _ioctl(leader, IOC_DISABLE, 1)
        }
        _take(leader, n, where, v)
        _report("count", v, n)
        sys_close(i32(leader))
        group = &group[2 + 2 * n]
    }
}

// Le premier groupe autour de reps appels à la suite, une ligne par essai. Rien n'est remis.
fn _loop(job: ptr<u64>, group: ptr<u64>) {
    var f: u64 = cl_target()
    var reps: u64 = job[J_REPS]
    var trials: u64 = job[J_TRIALS]
    var where: [u64; GROUP]
    var v: [u64; GROUP]
    var n: u64 = group[0]
    _restore(job[J_NBUF], job[J_NGLOBAL])
    var leader: i64 = _open(group, where)
    if (leader < 0) {
        _fail("perf", leader)
    }
    for (var t: u64 = 0; t < trials; t += 1) {
        _ioctl(leader, IOC_ENABLE, 1)
        for (var r: u64 = 0; r < reps; r += 1) {
            cl_apply(f, _ARGS, _OUT)
        }
        _ioctl(leader, IOC_DISABLE, 1)
        _take(leader, n, where, v)
        _report("count", v, n)
    }
}

// --- les valeurs ----------------------------------------------------------------------------

// Une adresse rendue : le tampon et la place dedans, sinon NONE (elle change d'un processus à
// l'autre).
fn _inside(p: u64, nbuf: u64) -> u64 {
    if (p == 0) {
        return 0
    }
    for (var k: u64 = 0; k < nbuf; k += 1) {
        var start: u64 = u64(_BUF[k])
        if (p >= start && p <= start + _BYTES[k]) {
            return (k + 1) << 48 | (p - start)
        }
    }
    return NONE
}

// `value entier flottant` par appel (reps appels, chacun sur les données de départ), puis les
// tampons, tels quels.
fn _values(job: ptr<u64>) {
    var nbuf: u64 = job[J_NBUF]
    var reps: u64 = job[J_REPS]
    for (var r: u64 = 0; r < reps; r += 1) {
        _restore(nbuf, job[J_NGLOBAL])
        cl_apply(cl_target(), _ARGS, _OUT)
        if (job[J_POINTER] != 0) {
            _OUT[0] = _inside(_OUT[0], nbuf)
        }
        _report("value", _OUT, 2)
    }
    _report("buffers", _OUT, 0)
    for (var k: u64 = 0; k < nbuf; k += 1) {
        var at: u64 = 0
        var bytes: u64 = _BYTES[k]
        while (at < bytes) {
            var p: ptr<u8> = _BUF[k]
            var got: i64 = sys_write(_REPORT[0], &p[at], bytes - at)
            if (got <= 0) {
                sys_exit_group(3)
            }
            at += u64(got)
        }
    }
}

fn cl_bench(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc < 3) {
        return 2
    }
    var none: ?ptr<u8> = 0
    var report: i64 = sys_openat(AT_FDCWD, argv[2], O_WRONLY | O_CREAT | O_TRUNC, 420)
    if (report < 0) {
        return 2
    }
    _REPORT[0] = i32(report)
    var fd: i64 = sys_openat(AT_FDCWD, argv[1], O_RDONLY, 0)
    if (fd < 0) {
        _fail("job", fd)
    }
    var size: i64 = sys_lseek(i32(fd), 0, SEEK_END)
    var at: i64 = sys_mmap(none, u64(size), PROT_READ, MAP_PRIVATE, i32(fd), 0)
    if (at < 0) {
        _fail("job", at)
    }
    var job: ptr<u64> = ptr<u64>(at)
    _JOB[0] = job
    var groups: ptr<u64> = _prepare(job)
    var rest: ptr<u64> = groups
    var ngroup: u64 = job[J_NGROUP]
    for (var g: u64 = 0; g < ngroup; g += 1) {
        rest = &rest[2 + 2 * rest[0]]
    }
    _images(job, ptr<u8>(rest))
    _arguments(job)
    var mode: u64 = job[J_MODE]
    if (mode == 0) {
        _time(job)
        _count(job, groups)
    } else if (mode == 1) {
        _values(job)
    } else {
        _loop(job, groups)
    }
    _report("end", _OUT, 0)
    return 0
}
