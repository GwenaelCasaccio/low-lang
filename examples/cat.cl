// examples/cat.cl : copier un fichier (ou l'entrée) sur la sortie, sans la libc (#272).
//
//   cpu-lang build examples/cat.cl -o cat     // ✔ cat (exécutable, sans libc : _start ajouté...)
//   ./cat README.md | head
//   ldd ./cat                                  // n'est pas un exécutable dynamique
//
// Rien ici n'est un `extern fn` : build lie le programme seul (-nostdlib -static) et ajoute
// un `@entry fn _start` qui appelle main(argc, argv) puis exit_group. Chaque lecture et chaque
// écriture est un appel système de std.sys ; le tampon de 64 Kio vient de mmap.

import std.sys

const CHUNK = 65536

// tout écrire : write peut écrire moins que demandé (un tube plein, un signal)
fn write_all(fd: i32, p: ptr<u8>, n: u64) -> i64 {
    var done: u64 = 0
    while (done < n) {
        var w: i64 = sys_write(fd, &p[done], n - done)
        if (w < 0) {
            return w
        }
        done += u64(w)
    }
    return 0
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var fd: i64 = 0
    if (argc > 1) {
        fd = sys_openat(AT_FDCWD, argv[1], O_RDONLY, 0)
        if (fd < 0) {
            sys_write(2, "cat : ouverture impossible\n", 27)
            return 1
        }
    }
    var buf: i64 = sys_mmap(ptr<u8>(0), CHUNK, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (buf < 0) {
        return 2
    }
    var p: ptr<u8> = ptr<u8>(buf)
    var n: i64 = sys_read(i32(fd), p, CHUNK)
    while (n > 0) {
        if (write_all(1, p, u64(n)) < 0) {
            return 3
        }
        n = sys_read(i32(fd), p, CHUNK)
    }
    if (n < 0) {
        return 4
    }
    return 0
}
