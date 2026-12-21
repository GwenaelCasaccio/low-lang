// Le moteur de `cpu-lang test` (#294), sans la libc : chaque test dans son processus, les tranches
// contre une page protégée, et un rapport que testing.py lit.
//
//   tests RAPPORT [DONNÉES]
//
// testing.py compile ce fichier une fois par cible et lui lie deux objets : le programme testé
// (cl_test_0, cl_test_1...) et un module généré qui les appelle (cl_count, cl_call...). Tout ce qui
// n'est pas cl_* reste local à cet objet : le programme testé peut avoir ses propres sys_write.
//
// Le rapport : une ligne par test, `test k exit code` ou `test k signal n`, précédée de ce que le
// processus a écrit avant de s'arrêter (`line 17`, `bounds 12 9 8`...). Un fichier à part : la
// sortie du programme testé n'y touche pas.

import std.mem
import std.num
import std.sys

extern fn cl_count() -> u64
extern fn cl_call(k: u64, data: ?ptr<u8>) -> u64     // 0, ou la ligne de l'assert qui échoue
extern fn cl_fork() -> i64                          // celui de la libc si le programme l'appelle
extern fn cl_flush()                                // vide les tampons de la libc, ou rien

const PAGE = 4096
const GUARDS = 64
const SIGBUS = 7
const SIGSEGV = 11
const SA_FLAGS = 1140850692          // SA_SIGINFO | SA_RESTORER | SA_NODEFER
const O_APPEND = 1024

global _REPORT: [i32; 1]
global _STATUS: [i32; 2]
global _LINE: [u8; 160]
global _GUARDS: [u64; 1]
global _GUARD_PAGE: [u64; GUARDS]
global _GUARD_END: [u64; GUARDS]
global _GUARD_ID: [u64; GUARDS]

fn _kill(pid: i64, sig: u64) -> i64 for x86_64 {
    return syscall(62, pid, sig)
}

fn _kill(pid: i64, sig: u64) -> i64 for aarch64 {
    return syscall(129, pid, sig)
}

fn _wait(pid: i64, status: ptr<i32>) -> i64 for x86_64 {
    return syscall(61, pid, status, 0, 0)
}

fn _wait(pid: i64, status: ptr<i32>) -> i64 for aarch64 {
    return syscall(260, pid, status, 0, 0)
}

// act : le traitant, les drapeaux, le restaurateur (jamais atteint : le traitant ne revient pas), le masque
fn _sigaction(sig: u64, act: ptr<u64>) -> i64 for x86_64 {
    return syscall(13, sig, act, 0, 8)
}

fn _sigaction(sig: u64, act: ptr<u64>) -> i64 for aarch64 {
    return syscall(134, sig, act, 0, 8)
}

// --- le rapport -----------------------------------------------------------------------------

// `nom a b c`, les n premiers nombres, en une écriture
fn _report(name: slice<u8>, n: u64, a: u64, b: u64, c: u64, d: u64) {
    var v: [u64; 4]
    v[0] = a
    v[1] = b
    v[2] = c
    v[3] = d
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

fn _stop(code: i32) {
    cl_flush()
    sys_exit_group(code)
}

// --- appelés par le programme testé, jamais de retour ---------------------------------------

// bounds(check) : a[i] avec i >= a.len
fn cl_bounds(line: u64, index: u64, length: u64) {
    _report("bounds", 3, line, index, length, 0)
    _stop(6)
}

// bounds(check) : zip(a, b) de longueurs différentes
fn cl_lengths(line: u64, first: u64, other: u64) {
    _report("lengths", 3, line, first, other, 0)
    _stop(6)
}

// une longueur qu'un itérateur demande (1 : chunks sans reste, 2 : la place de compact), ou 3 :
// match assume, une valeur sans bras ; 4 : une vérification écrite (@branch(check), std.handle)
fn cl_shape(line: u64, what: u64, a: u64, b: u64) {
    _report("shape", 4, line, what, a, b)
    _stop(6)
}

// `p: ptr<T> align N` a reçu une adresse mal alignée (testé à l'entrée de la fonction)
fn cl_misaligned(line: u64, align: u64, address: u64) {
    _report("misaligned", 3, line, align, address, 0)
    _stop(2)
}

// --- les tranches contre leur page ----------------------------------------------------------

// bytes octets de src, copiés. id < 2^32 : une tranche, sa fin contre une page protégée. Sinon
// un autre tampon : placé à offset dans sa page, comme dans la simulation, de la place après.
fn cl_place(src: ptr<u8>, bytes: u64, id: u64, align: u64, offset: u64) -> ptr<u8> {
    var none: ?ptr<u8> = 0
    var span: u64 = (bytes + PAGE - 1) & 18446744073709547520
    var got: i64 = sys_mmap(none, span + 2 * PAGE, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (got < 0) {
        sys_exit_group(5)
    }
    var base: u64 = u64(got)
    if (id >= 4294967296) {
        var room: ptr<u8> = ptr<u8>(base + offset)
        copy_u8(room, src, bytes)
        return room
    }
    var page: u64 = base + span
    var at: u64 = page - bytes
    at -= at % align
    copy_u8(ptr<u8>(at), src, bytes)
    if (sys_mprotect(ptr<u8>(page), PAGE, PROT_NONE) != 0) {
        sys_exit_group(5)
    }
    var g: u64 = _GUARDS[0]
    if (g < GUARDS) {
        _GUARD_PAGE[g] = page
        _GUARD_END[g] = at + bytes
        _GUARD_ID[g] = id
        _GUARDS[0] = g + 1
    }
    return ptr<u8>(at)
}

// SIGSEGV, SIGBUS : une page protégée (laquelle, et de combien), ou un plantage ordinaire. Ne
// revient jamais. info[2] : l'adresse touchée (si_addr).
fn _on_fault(sig: u64, info: ptr<u64>, context: u64) {
    var address: u64 = info[2]
    for (var g: u64 = 0; g < _GUARDS[0]; g += 1) {
        var page: u64 = _GUARD_PAGE[g]
        if (address >= page && address < page + PAGE) {
            _report("guard", 2, _GUARD_ID[g], address - _GUARD_END[g], 0, 0)
            sys_exit_group(3)
        }
    }
    var act: [u64; 4]
    _action(act, 0)                                // SIG_DFL : le processus meurt de ce signal
    _sigaction(sig, act)
    _kill(sys_getpid(), sig)
    sys_exit_group(4)
}

fn _action(act: ptr<u64>, handler: u64) {
    act[0] = handler
    act[1] = SA_FLAGS
    act[2] = 0
    act[3] = 0
}

// --- les tests ------------------------------------------------------------------------------

fn _child(k: u64, data: ?ptr<u8>) {
    var line: u64 = cl_call(k, data)
    if (line != 0) {
        _report("line", 1, line, 0, 0, 0)          // un code de sortie s'arrête à 255
        _stop(1)
    }
    _stop(0)
}

fn cl_main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc < 2) {
        return 2
    }
    var none: ?ptr<u8> = 0
    var report: i64 = sys_openat(AT_FDCWD, argv[1], O_WRONLY | O_CREAT | O_APPEND, 420)
    if (report < 0) {
        return 2
    }
    _REPORT[0] = i32(report)
    var data: ?ptr<u8> = none           // sans fichier de données : 0
    if (argc > 2) {
        var fd: i64 = sys_openat(AT_FDCWD, argv[2], O_RDONLY, 0)
        if (fd < 0) {
            return 2
        }
        var size: i64 = sys_lseek(i32(fd), 0, SEEK_END)
        if (size > 0) {
            var at: i64 = sys_mmap(none, u64(size), PROT_READ, MAP_PRIVATE, i32(fd), 0)
            if (at < 0) {
                return 2
            }
            data = ptr<u8>(at)
        }
    }
    var act: [u64; 4]
    var handler: fn(u64, ptr<u64>, u64) = &_on_fault
    _action(act, u64(handler))
    _sigaction(SIGSEGV, act)
    _sigaction(SIGBUS, act)
    var failed: i32 = 0
    var count: u64 = cl_count()
    for (var k: u64 = 0; k < count; k += 1) {
        cl_flush()
        var pid: i64 = cl_fork()
        if (pid < 0) {
            return 2
        }
        if (pid == 0) {
            _child(k, data)
        }
        while (_wait(pid, _STATUS) == -4) {        // EINTR
        }
        var status: u64 = u64(u32(_STATUS[0]))
        var sig: u64 = status & 127
        if (sig != 0) {
            _report("signal", 2, k, sig, 0, 0)
        } else {
            _report("exit", 2, k, (status >> 8) & 255, 0, 0)
        }
        if (status != 0) {
            failed = 1
        }
    }
    return failed
}
