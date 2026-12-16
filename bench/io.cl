// std.io (#287) contre fwrite et printf (glibc) :
//
//   cpu-lang bench bench/io.cl --against --uarch all
//
// n valeurs écrites dans /dev/null par un tampon de 64 Kio, des deux côtés : le coût du noyau est
// celui d'un appel par 64 Kio, pas celui d'un disque. ints : des entiers de 1 à 20 chiffres et une
// fin de ligne. Le C : std::to_chars puis fwrite (_fwrite), ou fprintf("%lu\n") (_printf). floats :
// f64 au plus court contre fprintf("%.17g\n"), qui se relit aussi. lines : 20000 lignes de 0 à 63
// octets lues dans un fichier en mémoire (memfd), contre getline.

import std.io

global _OPEN: [u64; 1]
global _FD: [i32; 1]
global _VALUES: [u64; 2048]
global _FLOATS: [f64; 2048]
global _BUF: [u8; 65536]

fn _null() -> i32 {
    if (_OPEN[0] == 0) {
        _OPEN[0] = 1
        _FD[0] = i32(sys_openat(AT_FDCWD, "/dev/null", O_WRONLY, 0))
        var x: u64 = 1
        for (var i: u64 = 0; i < 2048; i += 1) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x ^ (x >> 29)
            _VALUES[i] = r >> ((x >> 58) & 63)
            _FLOATS[i] = f64(r % 1000000) / 100.0
        }
    }
    return _FD[0]
}

fn _ints(n: u64) -> u64 {
    var fd: i32 = _null()
    var w: Writer
    writer_init(&w, fd, _BUF[..])
    var failed: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (write_u64(&w, _VALUES[i & 2047]) == 0) {
            failed += 1
        }
        if (write_byte(&w, '\n') == 0) {
            failed += 1
        }
    }
    if (writer_flush(&w) == 0) {
        failed += 1
    }
    return failed
}

@data(n = 20000, keep = 1)
@expect(vs_c <= 0.8)
fn ints_fwrite(n: u64) -> u64 {
    return _ints(n)
}

@data(n = 20000, keep = 1)
@expect(vs_c <= 0.35)
fn ints_printf(n: u64) -> u64 {
    return _ints(n)
}

@data(n = 20000, keep = 1)
@expect(vs_c <= 0.25)
fn floats_printf(n: u64) -> u64 {
    var fd: i32 = _null()
    var w: Writer
    writer_init(&w, fd, _BUF[..])
    var failed: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (write_f64(&w, _FLOATS[i & 2047]) == 0) {
            failed += 1
        }
        if (write_byte(&w, '\n') == 0) {
            failed += 1
        }
    }
    if (writer_flush(&w) == 0) {
        failed += 1
    }
    return failed
}

fn _memfd() -> i64 for x86_64 {
    return syscall(319, "lignes", 0)
}

fn _memfd() -> i64 for aarch64 {
    return syscall(279, "lignes", 0)
}

global _LINES: [i32; 1]

// rend la somme des longueurs, fin de ligne comprise
@data(n = 1, keep = 1)
@expect(vs_c <= 0.85)
fn lines_getline(n: u64) -> u64 {
    if (_LINES[0] == 0) {
        _LINES[0] = i32(_memfd())
        var w: Writer
        writer_init(&w, _LINES[0], _BUF[..])
        var x: u64 = 1
        for (var i: u64 = 0; i < 20000; i += 1) {
            x = x * 6364136223846793005 + 1442695040888963407
            var size: u64 = x >> 58
            for (var k: u64 = 0; k < size; k += 1) {
                write_byte(&w, u8(97 + k % 26))
            }
            write_byte(&w, '\n')
        }
        writer_flush(&w)
    }
    var sum: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        sys_lseek(_LINES[0], 0, SEEK_SET)
        var r: Reader
        reader_init(&r, _LINES[0], _BUF[..])
        for (line in reader_lines(&r)) {
            sum += line.len + 1
        }
    }
    return sum
}
