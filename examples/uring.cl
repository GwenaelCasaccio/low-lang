// examples/uring.cl : lire un fichier par io_uring, k lectures en vol, contre une boucle de read
// (#207).
//
//   cpu-lang build examples/uring.cl -o uring
//   ./uring gros.bin 65536                      // le fichier, la taille d'un morceau
//
// Chaque façon lit le fichier entier cinq fois et garde la plus rapide (le fichier est alors dans
// le cache des pages : c'est le coût des appels et des copies qui se mesure, pas le disque).
// read : un appel système par morceau. io_uring : k lecteurs (des async fn), chacun attend sa
// lecture par await uring_read ; uring_run fait un appel système par tour, pour toutes les
// lectures du tour. Une ligne par façon : octets, meilleur temps (ns), Mo/s, ns par morceau,
// appels à io_uring_enter.

import std.sys
import std.io
import std.task
import std.uring

const CHUNK_MAX = 1048576
const READERS = 8

fn now_ns() -> u64 {
    var ts: [i64; 2]
    var got: i64 = sys_clock_gettime(CLOCK_MONOTONIC, &ts[0])
    return u64(ts[0]) * 1000000000 + u64(ts[1])
}

// les morceaux id, id + k, id + 2k... de fd, dans sa part de buf ; les octets dans out[id]
async fn reader(r: ptr<Ring>, fd: i32, buf: ptr<u8>, chunk: u64, k: u64, id: u64, out: ptr<u64>) {
    var mine: ptr<u8> = &buf[id * chunk]
    var off: u64 = id * chunk
    var got: i64 = 1
    while (got > 0) {
        got = await uring_read(r, fd, mine, chunk, off)
        if (got > 0) {
            out[id] += u64(got)
        }
        off += k * chunk
    }
}

// le fichier par read, du début : les octets
fn by_read(fd: i32, buf: ptr<u8>, chunk: u64) -> u64 {
    var at: i64 = sys_lseek(fd, 0, SEEK_SET)
    var total: u64 = 0
    var got: i64 = sys_read(fd, buf, chunk)
    while (got > 0) {
        total += u64(got)
        got = sys_read(fd, buf, chunk)
    }
    return total
}

// le fichier par k lecteurs (1 à READERS) : les octets
fn by_uring(r: ptr<Ring>, fd: i32, buf: ptr<u8>, chunk: u64, k: u64) -> u64 {
    var out: [u64; 8]
    for (var i: u64 = 0; i < READERS; i += 1) {
        out[i] = 0
    }
    var ts: Tasks
    task_init(&ts)
    var f0: reader.frame = reader(r, fd, buf, chunk, k, 0, &out[0])
    var f1: reader.frame = reader(r, fd, buf, chunk, k, 1, &out[0])
    var f2: reader.frame = reader(r, fd, buf, chunk, k, 2, &out[0])
    var f3: reader.frame = reader(r, fd, buf, chunk, k, 3, &out[0])
    var f4: reader.frame = reader(r, fd, buf, chunk, k, 4, &out[0])
    var f5: reader.frame = reader(r, fd, buf, chunk, k, 5, &out[0])
    var f6: reader.frame = reader(r, fd, buf, chunk, k, 6, &out[0])
    var f7: reader.frame = reader(r, fd, buf, chunk, k, 7, &out[0])
    var ok: bool = task_add(&ts, &f0)
    if (k > 1) {
        ok = task_add(&ts, &f1)
    }
    if (k > 2) {
        ok = task_add(&ts, &f2)
        ok = task_add(&ts, &f3)
    }
    if (k > 4) {
        ok = task_add(&ts, &f4)
        ok = task_add(&ts, &f5)
        ok = task_add(&ts, &f6)
        ok = task_add(&ts, &f7)
    }
    var polls: u64 = uring_run(r, &ts)
    var total: u64 = 0
    for (var j: u64 = 0; j < READERS; j += 1) {
        total += out[j]
    }
    return total
}

// une ligne : la façon, les octets, le temps, le débit, le temps par morceau, les appels
fn report(w: ptr<Writer>, name: slice<u8>, bytes: u64, ns: u64, chunk: u64, enters: u64) {
    var ok: bool = write_str(w, name)
    ok = write_str(w, " octets ")
    ok = write_u64(w, bytes)
    ok = write_str(w, " ns ")
    ok = write_u64(w, ns)
    ok = write_str(w, " Mo/s ")
    ok = write_u64(w, bytes * 1000 / (ns + 1))
    ok = write_str(w, " ns/morceau ")
    ok = write_u64(w, ns * chunk / (bytes + 1))
    ok = write_str(w, " enter ")
    ok = write_u64(w, enters)
    ok = write_byte(w, 10)
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc < 3) {
        var said: bool = eprint("uring FICHIER MORCEAU\n")
        return 1
    }
    var fd: i64 = sys_openat(AT_FDCWD, argv[1], O_RDONLY, 0)
    if (fd < 0) {
        var said2: bool = eprint("uring : ouverture impossible\n")
        return 1
    }
    var arg: ptr<u8> = argv[2]
    var chunk: u64 = 0
    var c: u64 = 0
    while (arg[c] != 0) {
        chunk = 10 * chunk + u64(arg[c]) - 48
        c += 1
    }
    if (chunk == 0 || chunk > CHUNK_MAX) {
        var said3: bool = eprint("uring : un morceau de 1 à 1048576 octets\n")
        return 1
    }
    var none: ?ptr<u8> = 0
    var mem: i64 = sys_mmap(none, READERS * chunk, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (mem < 0) {
        return 2
    }
    var buf: ptr<u8> = ptr<u8>(mem)
    var text: [u8; 4096]
    var w: Writer
    writer_init(&w, 1, text[..])
    var best: u64 = 18446744073709551615
    var bytes: u64 = 0
    for (var t: u64 = 0; t < 5; t += 1) {
        var start: u64 = now_ns()
        bytes = by_read(i32(fd), buf, chunk)
        var took: u64 = now_ns() - start
        if (took < best) {
            best = took
        }
    }
    report(&w, "read", bytes, best, chunk, 0)
    var r: Ring
    if (!uring_init(&r, 64)) {
        var said4: bool = eprint("uring : io_uring refusé par le noyau\n")
        var flushed: bool = writer_flush(&w)
        return 3
    }
    for (var k: u64 = 1; k <= READERS; k = 2 * k) {
        best = 18446744073709551615
        var enters: u64 = 0
        for (var t2: u64 = 0; t2 < 5; t2 += 1) {
            var before: u64 = uring_enters(&r)
            var start2: u64 = now_ns()
            bytes = by_uring(&r, i32(fd), buf, chunk, k)
            var took2: u64 = now_ns() - start2
            if (took2 < best) {
                best = took2
                enters = uring_enters(&r) - before
            }
        }
        var ok: bool = write_str(&w, "io_uring k=")
        ok = write_u64(&w, k)
        report(&w, "", bytes, best, chunk, enters)
    }
    uring_close(&r)
    var done: bool = writer_flush(&w)
    return 0
}
