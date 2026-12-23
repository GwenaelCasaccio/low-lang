// std.thread : des threads sans la libc (#190), ce que deviennent `scope` et `spawn`.
//
//   scope {
//       spawn(stack = 65536) work(a, &left)
//       spawn(stack = 65536) work(b, &right)
//   }                                     // ici, les deux threads sont finis : left et right sont lus
//
// spawn(stack = N) f(x, y) : une pile de N octets (arrondis à la page) au-dessus d'une garde de
// THREAD_GUARD octets (1 Mio, PROT_NONE : de l'espace d'adressage, pas de mémoire ; #375 : un
// tableau `on stack @max(N)` plus petit que la garde n'est pas sondé, il ne peut pas la sauter),
// par mmap (thread_make) ; au sommet, la fonction et ses arguments (six au plus, des entiers ou des
// pointeurs) ; puis clone3 (thread_start), dont le compilateur écrit le code (cl_clone3) : le thread prend ses arguments sur sa
// pile, appelle f, puis sort (exit, le thread seul). f ne rend rien : ses résultats passent par
// des pointeurs. Chaque thread est mis en tête de la liste de son scope.
//
// Fin du scope (et chaque sortie : return, break ; un defer) : thread_join_all attend chaque
// thread de la liste. Le noyau écrit 0 dans son identifiant quand il sort (CLONE_CHILD_CLEARTID)
// et réveille qui attend dessus : un futex, rien qui tourne à vide. Puis la pile est rendue
// (munmap). Un programme qui appelle la libc ne crée pas de threads ainsi (son état, errno ou
// malloc, n'existerait pas dans le thread) : spawn y est refusé.
//
// Le bloc de contrôle d'un thread, en haut de sa zone (mots de 8 octets) :
//   [0] le thread suivant de la liste (0 : le dernier)   [1] son identifiant (32 bits, puis 0)
//   [2] la taille de la zone   [3] son adresse   [4..14] struct clone_args (88 octets)
//   [15] l'épinglage demandé (#191) : 0 aucun ; sinon la sorte (1 : P-core, 2 : E-core) et, au-dessus
//   de 8 bits, le rang du processeur plus 1 (0 : tous ceux de la sorte)
// et juste sous le bloc, le sommet de la pile du thread : f, puis ses six arguments.
@safety(ptr)
import std.sys

const THREAD_PAGE = 4096
const THREAD_GUARD = 1048576              // target.stack_guard : ce que les tableaux sur la pile ne sautent pas
const THREAD_WORDS = 16                    // le bloc de contrôle : 128 octets
const THREAD_TOP = 8                       // sous le bloc : la fonction, six arguments, un mot vide
// CLONE_VM | CLONE_FS | CLONE_FILES | CLONE_SIGHAND | CLONE_THREAD | CLONE_SYSVSEM
// | CLONE_PARENT_SETTID | CLONE_CHILD_CLEARTID
const CLONE_THREAD_FLAGS = 3477248
// 1 sous `cpu-lang test --helgrind / --drd` (testing.py, #92) : la fin de chaque thread est dite à
// valgrind (le noyau la signale par un futex, qu'il ne suit pas) ; ailleurs, aucune trace
const CL_RACES = 0
const HG_HAPPENS_AFTER = 1212612898      // 0x48470122, ANNOTATE_HAPPENS_AFTER (helgrind.h, drd.h)

/// la zone d'un thread de plus : une pile de stack octets, f à son sommet ; rend l'endroit où poser
/// ses six arguments (des mots : top[0] à top[5]), puis thread_start le lance. Si mmap échoue, le
/// programme s'arrête (code 70) : spawn ne rend rien à tester, et un thread qui manque fausserait
/// tout ce qui suit.
fn thread_make(head: ?ptr<u64>, stack: u64, f: fn(u64, u64, u64, u64, u64, u64)) -> ptr<u64> {
    var room: u64 = (stack + THREAD_PAGE - 1) & 18446744073709547520
    var size: u64 = THREAD_GUARD + room + THREAD_PAGE         // garde, pile, bloc de contrôle
    var none: ?ptr<u8> = 0
    var got: i64 = sys_mmap(none, size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (got < 0) {
        var gone: i64 = sys_exit_group(70)
    }
    unsafe { var base: ptr<u8> = ptr<u8>(got) }
    var guard: i64 = sys_mprotect(base, THREAD_GUARD, PROT_NONE)
    unsafe { var block: ptr<u64> = ptr<u64>(u64(got) + THREAD_GUARD + room) }
    unsafe { var top: ptr<u64> = ptr<u64>(u64(got) + THREAD_GUARD + room - 8 * THREAD_TOP) }
    unsafe { top[6] = u64(f) }
    unsafe { top[7] = 0 }
    var tid: u64 = u64(block) + 8
    block[0] = u64(head)
    unsafe { block[1] = 0 }
    unsafe { block[2] = size }
    unsafe { block[3] = u64(got) }
    unsafe { block[4] = CLONE_THREAD_FLAGS }
    unsafe { block[5] = 0 }                           // pidfd
    unsafe { block[6] = tid }                         // child_tid : 0 quand le thread sort
    unsafe { block[7] = tid }                         // parent_tid : écrit avant que clone3 rende la main
    unsafe { block[8] = 0 }                           // exit_signal
    unsafe { block[9] = u64(got) + THREAD_GUARD }     // la pile : son bas
    unsafe { block[10] = room - 8 * THREAD_TOP }      // et sa taille : le thread part de top
    unsafe { block[11] = 0 }                          // tls
    unsafe { block[12] = 0 }
    unsafe { block[13] = 0 }
    unsafe { block[14] = 0 }
    unsafe { block[15] = 0 }
    return top
}

// --- l'épinglage (#191) -----------------------------------------------------------------------
//
// spawn(stack = N, pin = pcore(2)) : le thread naît sur le 3e processeur logique de type P (avec
// l'hyperthreading, deux par cœur) ; pin = ecore(*) : sur n'importe quel E-core. Les listes sont lues
// une fois, dans /sys/devices/cpu_core/cpus et cpu_atom/cpus (Alder Lake) ; ailleurs, chaque
// processeur en ligne compte comme un P-core et il n'y a pas d'E-core. Le parent écrit le masque
// dans le bloc (PIN_MASK) et son adresse sous la pile du thread (top[7]) ; le thread, avant
// d'appeler sa fonction, se le donne (sched_setaffinity(0), cl_clone3) : une seule migration, la
// sienne. Avant #205, le parent prenait lui-même l'affinité pour le clone, puis reprenait la
// sienne : deux migrations, ≈ 750 000 cycles vers un E-core.

const PIN_P = 1
const PIN_E = 2
const CPU_WORDS = 16                       // 1024 processeurs : le masque que le noyau attend
const PIN_MASK = 16                        // le masque du thread, dans son bloc (mots 16 à 31)
global _CPUS: [u64; 33]                    // [0] lu ? puis les masques P [1..17), E [17..33)

// la liste "0-3,8-11" du fichier path dans mask (un littéral : .asciz, terminé par 0) ; faux s'il n'existe pas
fn _cpu_list(path: ptr<u8>, mask: ptr<u64>) -> bool {
    var fd: i64 = sys_openat(AT_FDCWD, path, O_RDONLY, 0)
    if (fd < 0) {
        return 0
    }
    var text: [u8; 256]
    var n: i64 = sys_read(i32(fd), &text[0], 255)
    var closed: i64 = sys_close(i32(fd))
    if (n <= 0) {
        return 0
    }
    var first: u64 = 0
    var value: u64 = 0
    var range: bool = 0
    for (var i: u64 = 0; i <= u64(n); i += 1) {
        var c: u64 = 10
        if (i < u64(n)) {
            c = u64(text[i])
        }
        if (c >= 48 && c <= 57) {
            value = value * 10 + c - 48
        } else if (c == 45) {
            first = value
            value = 0
            range = 1
        } else {
            if (!range) {
                first = value
            }
            for (var k: u64 = first; k <= value && k < 64 * CPU_WORDS; k += 1) {
                unsafe { mask[k >> 6] |= u64(1) << (k & 63) }
            }
            value = 0
            range = 0
            if (c == 10) {
                break
            }
        }
    }
    return 1
}

fn _thread_topology() {
    if (_CPUS[0] != 0) {
        return
    }
    var hybrid: bool = _cpu_list("/sys/devices/cpu_core/cpus", &_CPUS[1])
    if (hybrid) {
        var atoms: bool = _cpu_list("/sys/devices/cpu_atom/cpus", &_CPUS[17])
    } else {
        var online: bool = _cpu_list("/sys/devices/system/cpu/online", &_CPUS[1])
    }
    _CPUS[0] = 1
}

/// le thread préparé par thread_make naîtra sur un processeur de la sorte kind (PIN_P, PIN_E) : le
/// rang-ième (en partant de 0), ou n'importe lequel si rang vaut 2^64 - 1
fn thread_pin(top: ptr<u64>, kind: u64, rank: u64) {
    unsafe { var block: ptr<u64> = ptr<u64>(u64(top) + 8 * THREAD_TOP) }
    unsafe { block[15] = kind | ((rank + 1) << 8) }
}

// le masque de la demande pin dans mask ; faux si la machine n'a aucun processeur de cette sorte
fn _pin_mask(pin: u64, mask: ptr<u64>) -> bool {
    _thread_topology()
    var from: u64 = 1
    if ((pin & 255) == PIN_E) {
        from = 17
    }
    var rank: u64 = pin >> 8                 // 0 : tous
    var seen: u64 = 0
    var found: bool = 0
    for (var w: u64 = 0; w < CPU_WORDS; w += 1) {
        var bits: u64 = _CPUS[from + w]
        unsafe { mask[w] = 0 }
        if (rank == 0) {
            unsafe { mask[w] = bits }
            if (bits != 0) {
                found = 1
            }
        } else {
            while (bits != 0) {
                var low: u64 = bits & (0 - bits)
                seen += 1
                if (seen == rank) {
                    unsafe { mask[w] = low }
                    found = 1
                }
                bits = bits ^ low
            }
        }
    }
    return found
}

/// lance le thread que thread_make a préparé (ses arguments posés) ; rend la nouvelle tête de la
/// liste : son bloc de contrôle. Si clone3 échoue, le programme s'arrête (code 71) ; s'il n'y a pas
/// de processeur où l'épingler, ou si le noyau refuse l'affinité : code 72.
fn thread_start(top: ptr<u64>) -> ptr<u64> {
    unsafe { var block: ptr<u64> = ptr<u64>(u64(top) + 8 * THREAD_TOP) }
    unsafe { var pin: u64 = block[15] }
    if (pin != 0) {                        // le masque dans le bloc : le thread le prend en naissant (#205)
        unsafe { var mask: ptr<u64> = ptr<u64>(u64(block) + 8 * PIN_MASK) }
        var any: bool = _pin_mask(pin, mask)
        if (!any) {
            var said: i64 = sys_write(2, "spawn : aucun processeur de cette sorte sur cette machine (pin)\n", 64)
            var gone3: i64 = sys_exit_group(72)
        }
        unsafe { top[7] = u64(mask) }
    }
    unsafe { var r: i64 = cl_clone3(&block[4]) }
    if (r < 0) {
        var gone: i64 = sys_exit_group(71)
    }
    return block
}

/// attend que le thread du bloc sorte, puis rend sa zone
fn thread_join(block: ptr<u64>) {
    unsafe { var tid: ptr<u32> = ptr<u32>(u64(block) + 8) }
    unsafe { var t: u64 = atomic_load(block[1], acquire) }      // l'identifiant, sur 32 bits : le haut reste 0
    while (t != 0) {
        var none: ?ptr<i64> = 0
        var waited: i64 = sys_futex(tid, FUTEX_WAIT, u32(t), none)
        unsafe { t = atomic_load(block[1], acquire) }
    }
    comptime if (CL_RACES == 1) {          // ce que le thread a fait avant de sortir, vu d'ici (#92)
        cl_hg(HG_HAPPENS_AFTER, u64(block), 0)
    }
    unsafe { var size: u64 = block[2] }
    unsafe { var base: ptr<u8> = ptr<u8>(block[3]) }
    var gone: i64 = sys_munmap(base, size)
}

/// attend chaque thread de la liste head (la fin d'un scope)
fn thread_join_all(head: ?ptr<u64>) {     // 0 : la liste vide
    var p: ?ptr<u64> = head
    while (p != 0) {
        unsafe { var next: ?ptr<u64> = ptr<u64>(p[0]) }
        thread_join(p)
        p = next
    }
}

// --- wait / wake (#194) : dormir sur une cellule, la réveiller --------------------------------
//
// wait(&c[0], v) : dort tant que c[0] vaut v ; rend tout de suite s'il vaut déjà autre chose.
// wake(&c[0], n) : réveille au plus n threads qui dorment sur c[0], rend combien. C'est le futex
// du noyau (FUTEX_WAIT_PRIVATE, FUTEX_WAKE_PRIVATE) : il compare le demi-mot bas de la cellule,
// 32 bits. wait peut rendre sans réveil (un signal) : relis la cellule et attends de nouveau.
// Le prix : un appel système à chaque fois, même sans personne à réveiller (voir le README).

fn wait(p: ptr<u64>, expected: u64) {
    unsafe { var half: ptr<u32> = ptr<u32>(u64(p)) }
    var none: ?ptr<i64> = 0
    var low: u32 = u32(expected & 4294967295)
    var got: i64 = sys_futex(half, FUTEX_WAIT | FUTEX_PRIVATE, low, none)
}

fn wake(p: ptr<u64>, n: u64) -> u64 {
    unsafe { var half: ptr<u32> = ptr<u32>(u64(p)) }
    var none: ?ptr<i64> = 0
    var count: u32 = u32(n & 4294967295)
    var got: i64 = sys_futex(half, FUTEX_WAKE | FUTEX_PRIVATE, count, none)
    if (got < 0) {
        return 0
    }
    return u64(got)
}

// --- la barrière en arbre (#599) : barrier(b[i], n) @tree(k, id) -------------------------------
//
// Les n threads (id de 0 à n − 1) forment des groupes de k : le compteur de chaque groupe est seul
// sur sa ligne, et le dernier arrivé d'un groupe monte d'un niveau (les groupes de k groupes...).
// Le dernier arrivé à la racine avance la génération, b[i + 1], que tous attendent (pause). Une
// ligne ne reçoit plus que k arrivées, au lieu de n : la chaîne d'arrivées a log_k(n) étages.
// La place : b[i], b[i + 1], puis une ligne de 8 mots par nœud, à partir de b[i + 8] : 8 × (1 +
// les nœuds) mots, les nœuds étant ⌈n/k⌉ + ⌈n/k²⌉ + ... + 1 (au plus n/(k − 1) + log_k(n)).

fn barrier_tree(b: ptr<u64>, n: u64, k: u64, id: u64) {
    unsafe { var g: u64 = atomic_load(b[1], acquire) }
    var below: u64 = n                     // les membres du niveau : des threads, puis des nœuds
    var j: u64 = id / k                    // le nœud du niveau
    var first: u64 = 0                     // le premier nœud du niveau
    while (1) {
        var up: u64 = below + k - 1
        var nodes: u64 = up / k
        var size: u64 = below - j * k
        if (size > k) {
            size = k
        }
        var at: u64 = 8 * (first + j + 1)
        unsafe { var arrived: u64 = atomic_add(b[at], 1) }
        if (arrived + 1 != size) {         // pas le dernier du groupe : la génération suivante
            unsafe { var cur: u64 = atomic_load(b[1], acquire) }
            while (cur == g) {
                pause()
                unsafe { cur = atomic_load(b[1], acquire) }
            }
            return
        }
        unsafe { atomic_store(b[at], 0, relaxed) }    // le dernier : le compteur prêt pour le passage suivant
        if (nodes == 1) {                  // la racine : tous sont là
            var next: u64 = g + 1
            unsafe { atomic_store(b[1], next, release) }
            return
        }
        first += nodes
        below = nodes
        j = j / k
    }
}
