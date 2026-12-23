// std.uring : les entrées-sorties par io_uring, attendues par des async fn (#207).
//
//   import std.uring
//   var r: Ring
//   uring_init(&r, 64)                          // faux : pas d'io_uring (noyau, seccomp)
//   async fn reader(r: ptr<Ring>, fd: i32, buf: ptr<u8>, n: u64) {
//       var got: i64 = await uring_read(r, fd, buf, n, 0)
//       ...
//   }
//   var ts: Tasks
//   task_init(&ts)
//   var a: reader.frame = reader(&r, fd, &buf[0], 4096)
//   task_add(&ts, &a)
//   uring_run(&r, &ts)                          // les tâches, et le noyau entre deux tours
//   uring_close(&r)
//
// Deux anneaux partagés avec le noyau : on écrit les requêtes (SQE) dans l'un, il écrit les fins
// (CQE) dans l'autre. Ce sont des anneaux SPSC, ceux de std.chan : un indice de tête et un de
// queue, chacun écrit par un seul côté. Ils sont sur 32 bits : publiés par fence(release) puis
// une écriture, lus par une lecture puis fence(acquire) (les atomiques portent sur 64 bits). uring_read pose sa requête, puis attend sa fin par until : sa case (slot) dans Ring,
// où uring_run range le résultat. uring_run reprend chaque tâche à son tour, puis fait UN appel
// io_uring_enter : il donne au noyau toutes les requêtes du tour, et attend au moins une fin
// quand il y a des requêtes en vol et aucune fin à lire. Le coût affiché : un appel système par
// tour, pour toutes les requêtes du tour (uring_enters le compte).
@safety(ptr)
import std.sys
import std.task
import std.option

const URING_SLOTS = 64                     // requêtes en vol au plus (une case chacune)
const IORING_OFF_SQES = 268435456          // mmap : le tableau des SQE
const IORING_OP_READ = 22
const IORING_ENTER_GETEVENTS = 1
const IORING_FEAT_SINGLE_MMAP = 1          // les deux anneaux dans un seul mmap (Linux 5.4)
const MAP_SHARED = 1
const MAP_POPULATE = 32768

struct Ring {
    fd: i64
    ring: u64                              // les deux anneaux : un mmap
    ring_size: u64
    sqes: u64                              // les SQE : un autre
    sqes_size: u64
    sq_head: u64                           // les adresses des champs du noyau
    sq_tail: u64
    sq_array: u64
    cq_head: u64
    cq_tail: u64
    cqes: u64
    sq_mask: u64
    cq_mask: u64
    pending: u64                           // requêtes écrites, pas encore données au noyau
    inflight: u64                          // données, leur fin pas encore lue
    free: u64                              // les cases libres, un bit chacune
    enters: u64                            // appels à io_uring_enter
    requests: u64                          // requêtes posées
    results: [i64; 64]
    ready: [u64; 64]
}

fn _uring_setup(entries: u32, params: ptr<u32>) -> i64 {
    return syscall(425, entries, params)    // le même numéro sur x86-64 et aarch64
}

fn _uring_enter(fd: i64, submit: u64, wait: u64, flags: u64) -> i64 {
    return syscall(426, fd, submit, wait, flags, 0, 0)
}

/// l'anneau, entries requêtes (une puissance de 2, URING_SLOTS au moins) ; faux si le noyau refuse
fn uring_init(r: mut ptr<Ring>, entries: u32) -> bool {
    var p: [u32; 30]                       // struct io_uring_params : 120 octets
    for (var i: u64 = 0; i < 30; i += 1) {
        p[i] = 0
    }
    var fd: i64 = _uring_setup(entries, &p[0])
    if (fd < 0) {
        return 0
    }
    if ((p[5] & IORING_FEAT_SINGLE_MMAP) == 0) {
        var closed: i64 = sys_close(i32(fd))
        return 0
    }
    var sq_entries: u64 = u64(p[0])
    var cq_entries: u64 = u64(p[1])
    var size: u64 = u64(p[16]) + 4 * sq_entries          // sq_off.array, puis un u32 par entrée
    var cq_size: u64 = u64(p[25]) + 16 * cq_entries      // cq_off.cqes, puis 16 octets par fin
    if (cq_size > size) {
        size = cq_size
    }
    var none: ?ptr<u8> = 0
    var rw: i32 = PROT_READ | PROT_WRITE
    var shared: i32 = MAP_SHARED | MAP_POPULATE
    var ring: i64 = sys_mmap(none, size, rw, shared, i32(fd), 0)
    var sqes: i64 = sys_mmap(none, 64 * sq_entries, rw, shared, i32(fd), IORING_OFF_SQES)
    if (ring < 0 || sqes < 0) {
        var closed2: i64 = sys_close(i32(fd))
        return 0
    }
    var base: u64 = u64(ring)
    r[0].fd = fd
    r[0].ring = base
    r[0].ring_size = size
    r[0].sqes = u64(sqes)
    r[0].sqes_size = 64 * sq_entries
    r[0].sq_head = base + u64(p[10])
    r[0].sq_tail = base + u64(p[11])
    r[0].sq_array = base + u64(p[16])
    r[0].cq_head = base + u64(p[20])
    r[0].cq_tail = base + u64(p[21])
    r[0].cqes = base + u64(p[25])
    unsafe { var sq_mask: ptr<u32> = ptr<u32>(base + u64(p[12])) }
    unsafe { var cq_mask: ptr<u32> = ptr<u32>(base + u64(p[22])) }
    r[0].sq_mask = u64(sq_mask[0])
    r[0].cq_mask = u64(cq_mask[0])
    r[0].pending = 0
    r[0].inflight = 0
    r[0].free = 18446744073709551615
    r[0].enters = 0
    r[0].requests = 0
    return 1
}

fn uring_close(r: mut ptr<Ring>) {
    unsafe { var a: i64 = sys_munmap(ptr<u8>(r[0].sqes), r[0].sqes_size) }
    unsafe { var b: i64 = sys_munmap(ptr<u8>(r[0].ring), r[0].ring_size) }
    var c: i64 = sys_close(i32(r[0].fd))
}

// une case libre, prise (la plus basse)
fn _uring_take(r: ptr<Ring>) -> u64 {
    var free: u64 = r[0].free
    var below: u64 = (free & (0 - free)) - 1    // les bits sous le plus bas des libres
    var slot: u64 = popcount(below)
    r[0].free = free ^ (u64(1) << slot)
    r[0].ready[slot] = 0
    return slot
}

// une SQE écrite et publiée (la queue avance) ; le noyau la lira au prochain io_uring_enter
fn _uring_push(r: ptr<Ring>, op: u64, fd: i32, addr: u64, len: u64, off: u64, slot: u64) {
    unsafe { var tail_at: ptr<u32> = ptr<u32>(r[0].sq_tail) }
    var tail: u32 = tail_at[0]             // nous seuls l'écrivons
    var idx: u64 = u64(tail) & r[0].sq_mask
    unsafe { var sqe: ptr<u64> = ptr<u64>(r[0].sqes + 64 * idx) }
    for (var w: u64 = 0; w < 8; w += 1) {
        unsafe { sqe[w] = 0 }
    }
    sqe[0] = op | (u64(u32(fd)) << 32)     // opcode, flags, ioprio, puis fd
    unsafe { sqe[1] = off }
    unsafe { sqe[2] = addr }
    unsafe { sqe[3] = len }                           // len (32 bits), rw_flags 0
    unsafe { sqe[4] = slot }                          // user_data : la case
    unsafe { var array: ptr<u32> = ptr<u32>(r[0].sq_array) }
    unsafe { array[idx] = u32(idx) }
    fence(release)                         // la SQE écrite avant la queue publiée
    tail_at[0] = tail + 1
    r[0].pending += 1
    r[0].inflight += 1
    r[0].requests += 1
}

// les fins écrites par le noyau, chacune dans sa case
fn _uring_reap(r: ptr<Ring>) {
    unsafe { var head_at: ptr<u32> = ptr<u32>(r[0].cq_head) }
    unsafe { var tail_at: ptr<u32> = ptr<u32>(r[0].cq_tail) }
    var head: u32 = head_at[0]
    var tail: u32 = tail_at[0]
    fence(acquire)                         // les CQE lues après la queue
    while (head != tail) {
        unsafe { var cqe: ptr<u64> = ptr<u64>(r[0].cqes + 16 * (u64(head) & r[0].cq_mask)) }
        var slot: u64 = cqe[0] & (URING_SLOTS - 1)
        unsafe { var res: ptr<i32> = ptr<i32>(r[0].cqes + 16 * (u64(head) & r[0].cq_mask) + 8) }
        r[0].results[slot] = i64(res[0])
        r[0].ready[slot] = 1
        r[0].inflight -= 1
        head += 1
    }
    fence(release)                         // les CQE lues avant que le noyau les réécrive
    head_at[0] = head
}

/// lit au plus n octets de fd à la position off dans buf : les octets lus, 0 en fin de fichier,
/// -errno ; attend une case libre, puis la fin de la lecture
async fn uring_read(r: ptr<Ring>, fd: i32, buf: ptr<u8>, n: u64, off: u64) -> i64 {
    await until(r[0].free != 0)
    var slot: u64 = _uring_take(r)
    _uring_push(r, IORING_OP_READ, fd, u64(buf), n, off, slot)
    await until(r[0].ready[slot] != 0)
    var res: i64 = r[0].results[slot]
    r[0].free = r[0].free | (u64(1) << slot)
    return res
}

/// une lecture reprise à la main, hors d'une tâche : poll(&t) sur sa frame
fn uring_poll_read(t: mut ptr<uring_read.frame>) -> Option<i64> {
    return poll(t)
}

/// les tâches de ts à leur tour, jusqu'à la fin de toutes ; entre deux tours, un appel au noyau
/// pour les requêtes du tour (et l'attente d'une fin, s'il n'y a rien à lire). Rend les reprises.
/// r sans mut : les frames des tâches le gardent aussi.
fn uring_run(r: ptr<Ring>, ts: mut ptr<Tasks>) -> u64 {
    var n: u64 = ts[0].n
    unsafe { var fs: ptr<fn(u64) -> bool> = ptr<fn(u64) -> bool>(u64(&ts[0].polls[0])) }
    var left: u64 = (u64(1) << n) - 1
    var polls: u64 = 0
    unsafe { var cq_tail: ptr<u32> = ptr<u32>(r[0].cq_tail) }
    unsafe { var cq_head: ptr<u32> = ptr<u32>(r[0].cq_head) }
    while (left != 0) {
        for (var i: u64 = 0; i < n; i += 1) {
            if (((left >> i) & 1) != 0) {
                polls += 1
                unsafe { var f: fn(u64) -> bool = fs[i] }
                var done: bool = f(ts[0].frames[i])
                if (done) {
                    left = left ^ (u64(1) << i)
                }
            }
        }
        var seen: u32 = cq_tail[0]
        var wait: u64 = 0
        if (r[0].inflight > 0 && seen == cq_head[0]) {
            wait = 1
        }
        if (r[0].pending > 0 || wait > 0) {
            var flags: u64 = 0
            if (wait > 0) {
                flags = IORING_ENTER_GETEVENTS
            }
            var got: i64 = _uring_enter(r[0].fd, r[0].pending, wait, flags)
            r[0].enters += 1
            if (got >= 0) {
                r[0].pending = 0
            }
        }
        _uring_reap(r)
    }
    return polls
}

/// les appels à io_uring_enter, et les requêtes posées depuis uring_init
fn uring_enters(r: ptr<Ring>) -> u64 {
    return r[0].enters
}

fn uring_requests(r: ptr<Ring>) -> u64 {
    return r[0].requests
}

// un lecteur : les morceaux id, id + k, id + 2k... de fd, dans sa part de buf ; les octets et
// leur somme dans out[2 id], out[2 id + 1]
async fn _uring_reader(r: ptr<Ring>, fd: i32, buf: ptr<u8>, chunk: u64, k: u64, id: u64, out: ptr<u64>) {
    unsafe { var mine: ptr<u8> = &buf[id * chunk] }
    var off: u64 = id * chunk
    var got: i64 = 1
    while (got > 0) {
        got = await uring_read(r, fd, mine, chunk, off)
        if (got > 0) {
            unsafe { out[2 * id] += u64(got) }
            for (var j: u64 = 0; j < u64(got); j += 1) {
                unsafe { out[2 * id + 1] += u64(mine[j]) }
            }
        }
        off += k * chunk
    }
}

// le même fichier par read : les octets et leur somme
fn _uring_plain(fd: i32, buf: ptr<u8>, chunk: u64, out: ptr<u64>) {
    var got: i64 = sys_read(fd, buf, chunk)
    while (got > 0) {
        out[0] += u64(got)
        for (var j: u64 = 0; j < u64(got); j += 1) {
            unsafe { out[1] += u64(buf[j]) }
        }
        got = sys_read(fd, buf, chunk)
    }
}

test "std.uring : quatre lectures en vol, les mêmes octets que read" {
    var buf: [u8; 16384]
    var out: [u64; 8]
    var ref: [u64; 2]
    for (var i: u64 = 0; i < 8; i += 1) {
        out[i] = 0
    }
    ref[0] = 0
    ref[1] = 0
    var fd: i64 = sys_openat(AT_FDCWD, "/proc/self/exe", O_RDONLY, 0)
    assert(fd >= 0)
    _uring_plain(i32(fd), &buf[0], 4096, &ref[0])
    var r: Ring
    if (uring_init(&r, 64)) {              // qemu-user, ou un seccomp, refuse io_uring : rien à vérifier
        var ts: Tasks
        task_init(&ts)
        var a: _uring_reader.frame = _uring_reader(&r, i32(fd), &buf[0], 4096, 4, 0, &out[0])
        var b: _uring_reader.frame = _uring_reader(&r, i32(fd), &buf[0], 4096, 4, 1, &out[0])
        var c: _uring_reader.frame = _uring_reader(&r, i32(fd), &buf[0], 4096, 4, 2, &out[0])
        var d: _uring_reader.frame = _uring_reader(&r, i32(fd), &buf[0], 4096, 4, 3, &out[0])
        assert(task_add(&ts, &a))
        assert(task_add(&ts, &b))
        assert(task_add(&ts, &c))
        assert(task_add(&ts, &d))
        var polls: u64 = uring_run(&r, &ts)
        assert(out[0] + out[2] + out[4] + out[6] == ref[0])
        assert(out[1] + out[3] + out[5] + out[7] == ref[1])
        assert(uring_requests(&r) == (ref[0] + 4095) / 4096 + 4)
        assert(uring_enters(&r) <= uring_requests(&r))
        assert(polls > 0)
        uring_close(&r)
    }
}
