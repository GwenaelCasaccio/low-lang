// std.sys : le noyau Linux sans la libc, par syscall(n, ...) (#272).
//
//   import std.sys
//   var n: i64 = sys_write(1, "salut\n", 6)          // un négatif : l'erreur (-9 : EBADF)
//   var fd: i64 = sys_openat(AT_FDCWD, "f.txt", O_RDONLY, 0)
//   var p: i64 = sys_mmap(0, 1 << 20, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
//   sys_exit_group(0)
//
// Chaque fonction est un appel système, rien d'autre : le numéro dans rax (x86-64) ou x8
// (aarch64), les arguments dans les registres du noyau, puis syscall / svc #0. Pas de errno :
// le résultat est celui du noyau, -errno en cas d'erreur. Les numéros diffèrent d'une cible à
// l'autre : une variante par cible (x86-64 : arch/x86/entry/syscalls/syscall_64.tbl ;
// aarch64 : include/uapi/asm-generic/unistd.h). Le simulateur ne voit pas le noyau.
@safety(ptr)
const AT_FDCWD = -100        // openat : un chemin relatif part du répertoire courant
const O_RDONLY = 0
const O_WRONLY = 1
const O_RDWR = 2
const O_CREAT = 64
const O_TRUNC = 512
const PROT_READ = 1
const PROT_WRITE = 2
const PROT_EXEC = 4
const PROT_NONE = 0
const MAP_PRIVATE = 2
const MAP_FIXED = 16
const MAP_ANONYMOUS = 32
const MAP_NORESERVE = 16384        // x86-64 et aarch64 : des adresses, la RAM vient page par page
const MADV_DONTNEED = 4            // les pages rendues au noyau ; relues, elles valent 0
const MREMAP_MAYMOVE = 1
const SEEK_SET = 0
const SEEK_END = 2
const CLOCK_MONOTONIC = 1

// read : les octets lus, 0 en fin de fichier
fn sys_read(fd: i32, buf: ptr<u8>, n: u64) -> i64 for x86_64 {
    return syscall(0, fd, buf, n)
}

fn sys_read(fd: i32, buf: ptr<u8>, n: u64) -> i64 for aarch64 {
    return syscall(63, fd, buf, n)
}

// write : les octets écrits (parfois moins que n)
fn sys_write(fd: i32, buf: ptr<u8>, n: u64) -> i64 for x86_64 {
    return syscall(1, fd, buf, n)
}

fn sys_write(fd: i32, buf: ptr<u8>, n: u64) -> i64 for aarch64 {
    return syscall(64, fd, buf, n)
}

// openat : le descripteur
fn sys_openat(dir: i32, path: ptr<u8>, flags: i32, mode: u32) -> i64 for x86_64 {
    return syscall(257, dir, path, flags, mode)
}

fn sys_openat(dir: i32, path: ptr<u8>, flags: i32, mode: u32) -> i64 for aarch64 {
    return syscall(56, dir, path, flags, mode)
}

// close : 0
fn sys_close(fd: i32) -> i64 for x86_64 {
    return syscall(3, fd)
}

fn sys_close(fd: i32) -> i64 for aarch64 {
    return syscall(57, fd)
}

// lseek : la nouvelle position (-29, ESPIPE : un tube)
fn sys_lseek(fd: i32, off: i64, whence: i32) -> i64 for x86_64 {
    return syscall(8, fd, off, whence)
}

fn sys_lseek(fd: i32, off: i64, whence: i32) -> i64 for aarch64 {
    return syscall(62, fd, off, whence)
}

// mmap : l'adresse (un négatif : l'erreur) ; addr 0 : au choix du noyau (?ptr, #82)
fn sys_mmap(addr: ?ptr<u8>, n: u64, prot: i32, flags: i32, fd: i32, off: u64) -> i64 for x86_64 {
    return syscall(9, addr, n, prot, flags, fd, off)
}

fn sys_mmap(addr: ?ptr<u8>, n: u64, prot: i32, flags: i32, fd: i32, off: u64) -> i64 for aarch64 {
    return syscall(222, addr, n, prot, flags, fd, off)
}

// mprotect : 0
fn sys_mprotect(addr: ptr<u8>, n: u64, prot: i32) -> i64 for x86_64 {
    return syscall(10, addr, n, prot)
}

fn sys_mprotect(addr: ptr<u8>, n: u64, prot: i32) -> i64 for aarch64 {
    return syscall(226, addr, n, prot)
}

// mremap : l'adresse du bloc agrandi ou réduit (MREMAP_MAYMOVE : il peut changer de place)
fn sys_mremap(addr: ptr<u8>, old: u64, n: u64, flags: i32) -> i64 for x86_64 {
    return syscall(25, addr, old, n, flags)
}

fn sys_mremap(addr: ptr<u8>, old: u64, n: u64, flags: i32) -> i64 for aarch64 {
    return syscall(216, addr, old, n, flags)
}

// madvise : 0
fn sys_madvise(addr: ptr<u8>, n: u64, advice: i32) -> i64 for x86_64 {
    return syscall(28, addr, n, advice)
}

fn sys_madvise(addr: ptr<u8>, n: u64, advice: i32) -> i64 for aarch64 {
    return syscall(233, addr, n, advice)
}

// mincore : 0 ; un octet par page dans vec, bit 0 : la page est en RAM
fn sys_mincore(addr: ptr<u8>, n: u64, vec: ptr<u8>) -> i64 for x86_64 {
    return syscall(27, addr, n, vec)
}

fn sys_mincore(addr: ptr<u8>, n: u64, vec: ptr<u8>) -> i64 for aarch64 {
    return syscall(232, addr, n, vec)
}

// munmap : 0
fn sys_munmap(addr: ptr<u8>, n: u64) -> i64 for x86_64 {
    return syscall(11, addr, n)
}

fn sys_munmap(addr: ptr<u8>, n: u64) -> i64 for aarch64 {
    return syscall(215, addr, n)
}

// clock_gettime : 0 ; ts[0] secondes, ts[1] nanosecondes
fn sys_clock_gettime(clock: i32, ts: ptr<i64>) -> i64 for x86_64 {
    return syscall(228, clock, ts)
}

fn sys_clock_gettime(clock: i32, ts: ptr<i64>) -> i64 for aarch64 {
    return syscall(113, clock, ts)
}

// getpid : le numéro du processus
fn sys_getpid() -> i64 for x86_64 {
    return syscall(39)
}

fn sys_getpid() -> i64 for aarch64 {
    return syscall(172)
}

// getcwd : le répertoire courant dans buf, fini par un 0 ; rend sa longueur avec le 0 (-34 : ERANGE,
// buf trop petit)
fn sys_getcwd(buf: ptr<u8>, n: u64) -> i64 for x86_64 {
    return syscall(79, buf, n)
}

fn sys_getcwd(buf: ptr<u8>, n: u64) -> i64 for aarch64 {
    return syscall(17, buf, n)
}

// exit_group : jamais : le processus s'arrête
fn sys_exit_group(code: i32) -> i64 for x86_64 {
    return syscall(231, code)
}

fn sys_exit_group(code: i32) -> i64 for aarch64 {
    return syscall(94, code)
}

// futex : attendre que *addr change (FUTEX_WAIT : seulement s'il vaut encore val), réveiller
// (FUTEX_WAKE : au plus val threads) ; timeout : 0, sans limite
const FUTEX_WAIT = 0
const FUTEX_WAKE = 1
const FUTEX_PRIVATE = 128                  // entre les threads d'un processus : sans table partagée

fn sys_futex(addr: ptr<u32>, op: i32, val: u32, timeout: ?ptr<i64>) -> i64 for x86_64 {
    return syscall(202, addr, op, val, timeout)
}

fn sys_futex(addr: ptr<u32>, op: i32, val: u32, timeout: ?ptr<i64>) -> i64 for aarch64 {
    return syscall(98, addr, op, val, timeout)
}

// gettid : l'identifiant du thread qui appelle
fn sys_gettid() -> i64 for x86_64 {
    return syscall(186)
}

fn sys_gettid() -> i64 for aarch64 {
    return syscall(178)
}

// sched_setaffinity, sched_getaffinity : les processeurs où tid peut tourner (0 : le thread qui
// appelle), un bit par processeur dans mask, n octets
fn sys_sched_setaffinity(tid: i64, n: u64, mask: ptr<u64>) -> i64 for x86_64 {
    return syscall(203, tid, n, mask)
}

fn sys_sched_setaffinity(tid: i64, n: u64, mask: ptr<u64>) -> i64 for aarch64 {
    return syscall(122, tid, n, mask)
}

fn sys_sched_getaffinity(tid: i64, n: u64, mask: ptr<u64>) -> i64 for x86_64 {
    return syscall(204, tid, n, mask)
}

fn sys_sched_getaffinity(tid: i64, n: u64, mask: ptr<u64>) -> i64 for aarch64 {
    return syscall(123, tid, n, mask)
}

// getcpu : le processeur où tourne le thread qui appelle (dans *cpu)
fn sys_getcpu(cpu: ptr<u32>, node: ptr<u32>) -> i64 for x86_64 {
    return syscall(309, cpu, node, 0)
}

fn sys_getcpu(cpu: ptr<u32>, node: ptr<u32>) -> i64 for aarch64 {
    return syscall(168, cpu, node, 0)
}

// membarrier : une barrière mémoire sur chaque processeur qui fait tourner un thread du
// processus (une interruption à chacun), pour qu'un côté rare paie la barrière d'un côté
// fréquent (std.hazard, #98). Avant MEMBARRIER_CMD_PRIVATE_EXPEDITED, le processus s'inscrit par
// MEMBARRIER_CMD_REGISTER_PRIVATE_EXPEDITED. 0 : faite ; -22 (EINVAL) : commande inconnue du noyau
const MEMBARRIER_CMD_PRIVATE_EXPEDITED = 8
const MEMBARRIER_CMD_REGISTER_PRIVATE_EXPEDITED = 16

fn sys_membarrier(cmd: i32, flags: u32) -> i64 for x86_64 {
    return syscall(324, cmd, flags, 0)
}

fn sys_membarrier(cmd: i32, flags: u32) -> i64 for aarch64 {
    return syscall(283, cmd, flags, 0)
}

// --- les processus (std.proc, #947) ----------------------------------------------------------
const O_CLOEXEC = 524288           // pipe2, openat : fermé par execve
const SIGCHLD = 17                 // clone : le signal au parent quand l'enfant finit (fork)
const SIGKILL = 9
const EINTR = -4                   // un signal a interrompu l'appel : le refaire
const POLLIN = 1
const POLLOUT = 4
const POLLERR = 8
const POLLHUP = 16

// pipe2 : deux descripteurs dans fds[0] (lecture) et fds[1] (écriture)
fn sys_pipe2(fds: ptr<i32>, flags: i32) -> i64 for x86_64 {
    return syscall(293, fds, flags)
}

fn sys_pipe2(fds: ptr<i32>, flags: i32) -> i64 for aarch64 {
    return syscall(59, fds, flags)
}

// dup3 : old recopié sur new (new fermé d'abord) ; flags 0 : new survit à execve
fn sys_dup3(old: i32, new: i32, flags: i32) -> i64 for x86_64 {
    return syscall(292, old, new, flags)
}

fn sys_dup3(old: i32, new: i32, flags: i32) -> i64 for aarch64 {
    return syscall(24, old, new, flags)
}

// clone(SIGCHLD) sans pile neuve : fork. 0 dans l'enfant, son numéro dans le parent. (aarch64 n'a
// pas d'appel fork ; les deux cibles rangent autrement les arguments suivants, tous 0 ici.)
fn sys_fork() -> i64 for x86_64 {
    return syscall(56, SIGCHLD, 0, 0, 0, 0)
}

fn sys_fork() -> i64 for aarch64 {
    return syscall(220, SIGCHLD, 0, 0, 0, 0)
}

// execve : ne revient qu'en cas d'échec (-2 : ENOENT, -13 : EACCES) ; argv et envp finis par 0
fn sys_execve(path: ptr<u8>, argv: ptr<u64>, envp: ptr<u64>) -> i64 for x86_64 {
    return syscall(59, path, argv, envp)
}

fn sys_execve(path: ptr<u8>, argv: ptr<u64>, envp: ptr<u64>) -> i64 for aarch64 {
    return syscall(221, path, argv, envp)
}

// wait4 : attendre l'enfant pid ; son état dans *status (wstatus du noyau)
fn sys_wait4(pid: i64, status: ptr<i32>, options: i32) -> i64 for x86_64 {
    return syscall(61, pid, status, options, 0)
}

fn sys_wait4(pid: i64, status: ptr<i32>, options: i32) -> i64 for aarch64 {
    return syscall(260, pid, status, options, 0)
}

// ppoll sans limite de temps ni masque : fds, n struct pollfd (fd i32, events i16, revents i16)
fn sys_ppoll(fds: ptr<u64>, n: u64) -> i64 for x86_64 {
    return syscall(271, fds, n, 0, 0, 8)
}

fn sys_ppoll(fds: ptr<u64>, n: u64) -> i64 for aarch64 {
    return syscall(73, fds, n, 0, 0, 8)
}

// kill : le signal sig au processus pid
fn sys_kill(pid: i64, sig: i32) -> i64 for x86_64 {
    return syscall(62, pid, sig)
}

fn sys_kill(pid: i64, sig: i32) -> i64 for aarch64 {
    return syscall(129, pid, sig)
}

// rt_sigaction : act et old, 4 mots (gestionnaire, drapeaux, restorer, masque) ; SIG_IGN = 1
const SIGPIPE = 13

fn sys_rt_sigaction(sig: i32, act: ?ptr<u64>, old: ?ptr<u64>) -> i64 for x86_64 {
    return syscall(13, sig, act, old, 8)
}

fn sys_rt_sigaction(sig: i32, act: ?ptr<u64>, old: ?ptr<u64>) -> i64 for aarch64 {
    return syscall(134, sig, act, old, 8)
}
