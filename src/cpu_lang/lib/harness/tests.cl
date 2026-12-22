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

// Le tas de garde de std.alloc (heap_init_guard, #85) : un bloc par mmap, à la fin de ses pages,
// une page protégée après lui. Rendu, il est protégé tout entier et gardé en quarantaine (les
// QUARANTINE derniers) ; un plus ancien est rendu au noyau, sa place reprise.
const GHEAP = 8192                   // blocs suivis à la fois (vivants et en quarantaine)
const QUARANTINE = 1024
const G_EMPTY = 0
const G_LIVE = 1
const G_FREED = 2
global _SITE: [u64; 1]               // la ligne de l'appel en cours qui peut allouer (cl_site)
global _G_TOP: [u64; 1]              // places servies une fois
global _G_HOLES: [u64; GHEAP]        // places reprises
global _G_NHOLES: [u64; 1]
global _G_STATE: [u64; GHEAP]
global _G_HEAP: [u64; GHEAP]
global _G_BASE: [u64; GHEAP]         // la première page du mmap
global _G_SPAN: [u64; GHEAP]         // ses octets, page protégée comprise
global _G_ADDR: [u64; GHEAP]         // le bloc rendu à alloc
global _G_BYTES: [u64; GHEAP]
global _G_SITE: [u64; GHEAP]         // la ligne de l'allocation
global _G_FREED: [u64; GHEAP]        // la ligne de la libération
global _G_QUEUE: [u64; QUARANTINE]   // les places en quarantaine, la plus ancienne en tête
global _G_QHEAD: [u64; 1]
global _G_QLEN: [u64; 1]

// tgkill(pid, gettid(), sig) : au thread qui a fauté, pas au processus (kill le remettrait à un
// autre thread plus tard, et exit_group(4) passerait avant : un plantage dans un spawn, #375)
fn _kill(pid: i64, sig: u64) -> i64 for x86_64 {
    return syscall(234, pid, syscall(186), sig)
}

fn _kill(pid: i64, sig: u64) -> i64 for aarch64 {
    return syscall(131, pid, syscall(178), sig)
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

// --- le tas de garde (std.alloc, heap_init_guard) ---------------------------------------------

// avant un appel qui peut allouer ou libérer : sa ligne (testing.py l'écrit dans le programme)
fn cl_site(line: u64) {
    _SITE[0] = line
}

fn _guard_slot() -> u64 {
    var n: u64 = _G_NHOLES[0]
    if (n != 0) {
        _G_NHOLES[0] = n - 1
        return _G_HOLES[n - 1]
    }
    var k: u64 = _G_TOP[0]
    if (k == GHEAP) {
        _report("gfull", 2, _SITE[0], GHEAP - QUARANTINE, 0, 0)
        _stop(1)
    }
    _G_TOP[0] = k + 1
    return k
}

// bytes octets alignés sur align, la fin du bloc contre une page protégée. 0 : refusé.
fn cl_guard_alloc(heap: u64, bytes: u64, align: u64) -> u64 {
    var none: ?ptr<u8> = 0
    var span: u64 = (bytes + PAGE - 1) & 18446744073709547520
    var got: i64 = sys_mmap(none, span + PAGE, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (got < 0) {
        return 0
    }
    var base: u64 = u64(got)
    var at: u64 = base + span - bytes
    if (align > 1) {
        at -= at % align
    }
    if (sys_mprotect(ptr<u8>(base + span), PAGE, PROT_NONE) != 0) {
        sys_munmap(ptr<u8>(base), span + PAGE)
        return 0
    }
    var k: u64 = _guard_slot()
    _G_STATE[k] = G_LIVE
    _G_HEAP[k] = heap
    _G_BASE[k] = base
    _G_SPAN[k] = span + PAGE
    _G_ADDR[k] = at
    _G_BYTES[k] = bytes
    _G_SITE[k] = _SITE[0]
    _G_FREED[k] = 0
    return at
}

// Rendre un bloc : protégé tout entier, en quarantaine. Une adresse inconnue, déjà rendue ou une
// autre taille que celle allouée arrêtent le test.
fn cl_guard_free(heap: u64, p: u64, bytes: u64) {
    var found: u64 = GHEAP
    var freed: u64 = GHEAP
    var top: u64 = _G_TOP[0]
    for (var k: u64 = 0; k < top; k += 1) {
        if (_G_ADDR[k] == p && _G_HEAP[k] == heap) {
            if (_G_STATE[k] == G_LIVE) {
                found = k
            }
            if (_G_STATE[k] == G_FREED) {
                freed = k
            }
        }
    }
    if (found == GHEAP) {
        if (freed != GHEAP) {
            _report("gdouble", 3, _SITE[0], _G_SITE[freed], _G_FREED[freed], 0)
        } else {
            _report("gbad", 2, _SITE[0], p, 0, 0)
        }
        _stop(1)
    }
    if (_G_BYTES[found] != bytes) {
        _report("gsize", 3, _SITE[0], bytes, _G_BYTES[found], 0)
        _stop(1)
    }
    sys_mprotect(ptr<u8>(_G_BASE[found]), _G_SPAN[found], PROT_NONE)
    _G_STATE[found] = G_FREED
    _G_FREED[found] = _SITE[0]
    var len: u64 = _G_QLEN[0]
    var head: u64 = _G_QHEAD[0]
    if (len == QUARANTINE) {                       // la plus ancienne sort : rendue au noyau
        var old: u64 = _G_QUEUE[head]
        sys_munmap(ptr<u8>(_G_BASE[old]), _G_SPAN[old])
        _G_STATE[old] = G_EMPTY
        _G_ADDR[old] = 0
        _G_HOLES[_G_NHOLES[0]] = old
        _G_NHOLES[0] += 1
        head = (head + 1) & (QUARANTINE - 1)       // QUARANTINE : une puissance de 2
        len -= 1
    }
    _G_QUEUE[(head + len) & (QUARANTINE - 1)] = found
    _G_QHEAD[0] = head
    _G_QLEN[0] = len + 1
}

// La faute vient-elle d'un bloc du tas de garde ? Le dire, et ne pas revenir.
fn _guard_fault(address: u64) {
    var top: u64 = _G_TOP[0]
    for (var k: u64 = 0; k < top; k += 1) {
        var base: u64 = _G_BASE[k]
        if (_G_STATE[k] != G_EMPTY && address >= base && address < base + _G_SPAN[k]) {
            var end: u64 = _G_ADDR[k] + _G_BYTES[k]
            if (_G_STATE[k] == G_FREED) {
                _report("gfreed", 3, _G_SITE[k], _G_FREED[k], address - _G_ADDR[k], 0)
            } else {
                _report("gover", 3, _G_SITE[k], _G_BYTES[k], address - end, 0)
            }
            sys_exit_group(3)
        }
    }
}

// À la fin d'un test : les blocs encore alloués, par ligne d'allocation (8 lignes au plus).
fn _guard_leaks() {
    var top: u64 = _G_TOP[0]
    var total: u64 = 0
    var sites: [u64; 8]
    var counts: [u64; 8]
    var n: u64 = 0
    for (var k: u64 = 0; k < top; k += 1) {
        if (_G_STATE[k] == G_LIVE) {
            total += 1
            var j: u64 = 0
            while (j < n && sites[j] != _G_SITE[k]) {
                j += 1
            }
            if (j < 8) {
                if (j == n) {
                    sites[j] = _G_SITE[k]
                    counts[j] = 0
                    n += 1
                }
                counts[j] += 1
            }
        }
    }
    if (total == 0) {
        return
    }
    for (var s: u64 = 0; s < n; s += 1) {
        _report("gleak", 2, sites[s], counts[s], 0, 0)
    }
    _report("gleaks", 2, 0, total, 0, 0)
    _stop(1)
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
    _guard_fault(address)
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
    _guard_leaks()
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
        _report("pid", 2, k, u64(pid), 0, 0)      // --memcheck : le journal de valgrind de ce test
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
