// std.thread : des threads sans la libc (#190), ce que deviennent `scope` et `spawn`.
//
//   scope {
//       spawn(stack = 65536) work(a, &left)
//       spawn(stack = 65536) work(b, &right)
//   }                                     // ici, les deux threads sont finis : left et right sont lus
//
// spawn(stack = N) f(x, y) : une pile de N octets (arrondis à la page) sous une page de garde,
// par mmap (thread_make) ; au sommet, la fonction et ses arguments (six au plus, des entiers ou des
// pointeurs) ; puis clone3 (thread_start), dont le compilateur écrit le code (cl_spawn) : le thread prend ses arguments sur sa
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
// et juste sous le bloc, le sommet de la pile du thread : f, puis ses six arguments.

import std.sys

const THREAD_PAGE = 4096
const THREAD_WORDS = 16                    // le bloc de contrôle : 128 octets
const THREAD_TOP = 8                       // sous le bloc : la fonction, six arguments, un mot vide
// CLONE_VM | CLONE_FS | CLONE_FILES | CLONE_SIGHAND | CLONE_THREAD | CLONE_SYSVSEM
// | CLONE_PARENT_SETTID | CLONE_CHILD_CLEARTID
const CLONE_THREAD_FLAGS = 3477248

/// la zone d'un thread de plus : une pile de stack octets, f à son sommet ; rend l'endroit où poser
/// ses six arguments (des mots : top[0] à top[5]), puis thread_start le lance. Si mmap échoue, le
/// programme s'arrête (code 70) : spawn ne rend rien à tester, et un thread qui manque fausserait
/// tout ce qui suit.
fn thread_make(head: ptr<u64>, stack: u64, f: fn(u64, u64, u64, u64, u64, u64)) -> ptr<u64> {
    var room: u64 = (stack + THREAD_PAGE - 1) & 18446744073709547520
    var size: u64 = THREAD_PAGE + room + THREAD_PAGE          // garde, pile, bloc de contrôle
    var none: ptr<u8> = 0
    var got: i64 = sys_mmap(none, size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (got < 0) {
        var gone: i64 = sys_exit_group(70)
    }
    var base: ptr<u8> = ptr<u8>(got)
    var guard: i64 = sys_mprotect(base, THREAD_PAGE, PROT_NONE)
    var block: ptr<u64> = ptr<u64>(u64(got) + THREAD_PAGE + room)
    var top: ptr<u64> = ptr<u64>(u64(got) + THREAD_PAGE + room - 8 * THREAD_TOP)
    top[6] = u64(f)
    top[7] = 0
    var tid: u64 = u64(block) + 8
    block[0] = u64(head)
    block[1] = 0
    block[2] = size
    block[3] = u64(got)
    block[4] = CLONE_THREAD_FLAGS
    block[5] = 0                           // pidfd
    block[6] = tid                         // child_tid : 0 quand le thread sort
    block[7] = tid                         // parent_tid : écrit avant que clone3 rende la main
    block[8] = 0                           // exit_signal
    block[9] = u64(got) + THREAD_PAGE      // la pile : son bas
    block[10] = room - 8 * THREAD_TOP      // et sa taille : le thread part de top
    block[11] = 0                          // tls
    block[12] = 0
    block[13] = 0
    block[14] = 0
    return top
}

/// lance le thread que thread_make a préparé (ses arguments posés) ; rend la nouvelle tête de la
/// liste : son bloc de contrôle. Si clone3 échoue, le programme s'arrête (code 71).
fn thread_start(top: ptr<u64>) -> ptr<u64> {
    var block: ptr<u64> = ptr<u64>(u64(top) + 8 * THREAD_TOP)
    var r: i64 = cl_spawn(&block[4])
    if (r < 0) {
        var gone: i64 = sys_exit_group(71)
    }
    return block
}

/// attend que le thread du bloc sorte, puis rend sa zone
fn thread_join(block: ptr<u64>) {
    var tid: ptr<u32> = ptr<u32>(u64(block) + 8)
    var t: u64 = atomic_load(block[1], acquire)      // l'identifiant, sur 32 bits : le haut reste 0
    while (t != 0) {
        var none: ptr<i64> = 0
        var waited: i64 = sys_futex(tid, FUTEX_WAIT, u32(t), none)
        t = atomic_load(block[1], acquire)
    }
    var size: u64 = block[2]
    var base: ptr<u8> = ptr<u8>(block[3])
    var gone: i64 = sys_munmap(base, size)
}

/// attend chaque thread de la liste head (la fin d'un scope)
fn thread_join_all(head: ptr<u64>) {
    var p: ptr<u64> = head
    while (u64(p) != 0) {
        var next: ptr<u64> = ptr<u64>(p[0])
        thread_join(p)
        p = next
    }
}
