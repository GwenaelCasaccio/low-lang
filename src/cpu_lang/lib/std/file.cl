// std.file : lire un fichier entier, ou une entrée ligne par ligne (POSIX, par la libc).
//
//   import std.file
//   var (src: ptr<u8>, n: u64) = read_file("prog.txt")   // src == 0 : le fichier ne s'ouvre pas
//   ...
//   free(src)
//
//   var r: Reader
//   reader_init(&r, 0)                                    // 0 : l'entrée standard
//   var (line: ptr<u8>, len: u64) = reader_line(&r)       // line == 0 : fin de l'entrée
//
// read_file / read_all lisent par blocs de 64 Kio dans un bloc qui double (realloc), et
// ajoutent un 0 final (la libc, un parseur qui s'arrête au 0). Reader garde un tampon : une
// ligne est cherchée par str_find (vectorisée : 32 octets par test), un appel système read
// seulement quand le tampon est épuisé. La ligne rendue (sans son \n) est dans le tampon :
// valable jusqu'à l'appel suivant (la copier dans une arène pour la garder, str_copy).

import std.libc
import std.str

extern fn open(path: ptr<u8>, flags: i32, ...) -> i32
extern fn read(fd: i32, buf: ptr<u8>, n: u64) -> i64
extern fn close(fd: i32) -> i32

const CHUNK = 65536

// tout ce que fd contient jusqu'à la fin : (octets, longueur), un 0 après ; (0, 0) si read échoue
fn read_all(fd: i32) -> (ptr<u8>, u64) {
    var cap: u64 = CHUNK
    var buf: ptr<u8> = malloc(cap)
    if (buf == 0) {
        write(2, "std.file: plus de mémoire\n", 27)
        abort()
    }
    var n: u64 = 0
    var going: u64 = 1
    var failed: u64 = 0
    while (going != 0) {
        if (cap - n < 4096) {                      // toujours de la place pour un bloc et le 0
            cap = cap * 2
            var p: ptr<u8> = realloc(buf, cap)
            if (p == 0) {
                write(2, "std.file: plus de mémoire\n", 27)
                abort()
            }
            buf = p
        }
        var at: ptr<u8> = buf
        at += n
        var got: i64 = read(fd, at, cap - n - 1)
        if (got > 0) {
            n += u64(got)
        } else {
            going = 0
            if (got < 0) {
                failed = 1
            }
        }
    }
    buf[n] = 0
    if (failed != 0) {
        free(buf)
        var none: ptr<u8> = 0
        return (none, 0)
    }
    return (buf, n)
}

// le fichier entier ; (0, 0) s'il ne s'ouvre pas (perror dit pourquoi : chemin, droits)
fn read_file(path: ptr<u8>) -> (ptr<u8>, u64) {
    var fd: i32 = open(path, 0)                    // O_RDONLY
    if (fd < 0) {
        perror(path)
        var none: ptr<u8> = 0
        return (none, 0)
    }
    var (buf: ptr<u8>, n: u64) = read_all(fd)
    close(fd)
    return (buf, n)
}

struct Reader {
    buf: ptr<u8>
    cap: u64
    len: u64      // octets lus dans buf
    pos: u64      // début de la ligne suivante
    eof: u64
    fd: i32
}

fn reader_init(r: ptr<Reader>, fd: i32) {
    var p: ptr<u8> = malloc(CHUNK)
    if (p == 0) {
        write(2, "std.file: plus de mémoire\n", 27)
        abort()
    }
    r[0].buf = p
    r[0].cap = CHUNK
    r[0].len = 0
    r[0].pos = 0
    r[0].eof = 0
    r[0].fd = fd
}

fn reader_free(r: ptr<Reader>) {
    free(r[0].buf)
    r[0].buf = 0
}

// la ligne suivante (sans son \n) : (adresse, longueur) ; (0, 0) à la fin de l'entrée
fn reader_line(r: ptr<Reader>) -> (ptr<u8>, u64) {
    var none: ptr<u8> = 0
    while (1 == 1) {
        var avail: u64 = r[0].len - r[0].pos
        var start: ptr<u8> = r[0].buf
        var pos: u64 = r[0].pos
        start += pos
        var k: u64 = str_find(start, avail, '\n')
        if (k < avail) {                           // une ligne entière dans le tampon
            r[0].pos = pos + k + 1
            return (start, k)
        }
        if (r[0].eof != 0) {
            if (avail == 0) {
                return (none, 0)
            }
            r[0].pos = r[0].len                    // la dernière ligne, sans \n
            return (start, avail)
        }
        if (pos != 0) {                            // le début de ligne en tête du tampon
            memmove(r[0].buf, start, avail)
            r[0].len = avail
            r[0].pos = 0
        }
        if (r[0].len == r[0].cap) {                // une ligne plus longue que le tampon
            var cap: u64 = r[0].cap * 2
            var p: ptr<u8> = realloc(r[0].buf, cap)
            if (p == 0) {
                write(2, "std.file: plus de mémoire\n", 27)
                abort()
            }
            r[0].buf = p
            r[0].cap = cap
        }
        var at: ptr<u8> = r[0].buf
        var len: u64 = r[0].len
        at += len
        var got: i64 = read(r[0].fd, at, r[0].cap - len)
        if (got > 0) {
            r[0].len = len + u64(got)
        } else {
            r[0].eof = 1
        }
    }
    return (none, 0)
}
