// bootstrap/elfas.cl : le programme elfas, l'assembleur de cpu-lang écrit en cpu-lang (#257).
//
//   cpu-lang build bootstrap/elfas.cl -o elfas
//   ./elfas prog.s -o prog.o [--target aarch64] [-L] [--producer TEXTE]
//                                                // l'objet ELF que donnerait `as prog.s -o prog.o`
//
// L'assembleur lui-même est la bibliothèque bootstrap/elf.cl (elfas_begin, elfas_run) ; ce
// fichier lit le texte, écrit l'objet.

import std.io
import std.sys
import elf

fn arg_is(a: ptr<u8>, s: slice<u8>) -> u64 {
    for (var j: u64 = 0; j < s.len; j += 1) {
        if (a[j] != s[j]) {
            return 0
        }
    }
    if (a[s.len] != 0) {
        return 0
    }
    return 1
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var na: u64 = u64(argc)
    var input: u64 = 0
    var output: u64 = 0
    var a64: u64 = 0
    for (var k: u64 = 1; k < na; k += 1) {
        if (arg_is(argv[k], "-o") == 1 && k + 1 < na) {
            output = k + 1
            k += 1
        } else if (arg_is(argv[k], "-L") == 1) {
            EL_KEEPL = 1
        } else if (arg_is(argv[k], "--producer") == 1 && k + 1 < na) {
            var pa: ptr<u8> = argv[k + 1]
            PROD_N = 0
            while (pa[PROD_N] != 0 && PROD_N < NPROD - 1) {
                PROD[PROD_N] = pa[PROD_N]
                PROD_N += 1
            }
            k += 1
        } else if (arg_is(argv[k], "--target") == 1 && k + 1 < na) {
            if (arg_is(argv[k + 1], "aarch64") == 1) {
                a64 = 1
            } else if (arg_is(argv[k + 1], "x86_64") == 0) {
                eprint("elfas : cible inconnue (x86_64, aarch64)\n")
                return 3
            }
            k += 1
        } else {
            input = k
        }
    }
    if (input == 0 || output == 0) {
        eprint("elfas : FICHIER.s -o FICHIER.o\n")
        return 2
    }
    var in_fd: i64 = sys_openat(-100, argv[input], 0, 0)
    if (in_fd < 0) {
        eprint("elfas : lecture impossible\n")
        return 2
    }
    elfas_begin(a64)
    while (1) {
        var got: i64 = sys_read(i32(in_fd), &SRC[SRC_N], 268435456 - SRC_N)
        if (got < 0) {
            eprint("elfas : lecture impossible\n")
            return 2
        }
        if (got == 0) {
            break
        }
        SRC_N += u64(got)
        if (SRC_N >= 268435456) {
            eprint("elfas : fichier trop grand\n")
            return 3
        }
    }
    sys_close(i32(in_fd))
    elfas_run()
    if (A64T == 1) {
        a_maps()
        write_elf(183)
    } else {
        write_elf(62)
    }
    var fd: i64 = sys_openat(-100, argv[output], 1 | 64 | 512, 420)
    if (fd < 0) {
        eprint("elfas : écriture impossible\n")
        return 2
    }
    var done: u64 = 0
    while (done < OB_N) {
        var w: i64 = sys_write(i32(fd), &OB[done], OB_N - done)
        if (w <= 0) {
            eprint("elfas : écriture impossible\n")
            return 2
        }
        done += u64(w)
    }
    sys_close(i32(fd))
    return 0
}
