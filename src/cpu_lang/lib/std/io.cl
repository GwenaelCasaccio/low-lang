// std.io : écrire et lire par blocs, sans la libc (#287).
//
//   import std.io
//   print("salut\n")                              // un appel système, tout de suite ; eprint : la sortie d'erreur
//   print_u64(n)                                  // "4096\n" ; print_i64, print_f64, print_f32
//
//   var buf: [u8; 65536]                          // le tampon est à l'appelant
//   var w: Writer
//   writer_init(&w, 1, buf[..])                   // 1 : la sortie standard, ou un fichier ouvert par std.sys
//   if (write_u64(&w, n) == 0) { ... }            // 0 : le noyau a refusé, w.error dit pourquoi (-28 : disque plein)
//   write_str(&w, " lignes\n")
//   if (writer_flush(&w) == 0) { ... }            // à la fin : sans lui, ce qui reste dans le tampon est perdu
//
//   var r: Reader
//   reader_init(&r, 0, buf[..])
//   for (line in reader_lines(&r)) { ... }        // line: slice<u8>, sans son \n, valable jusqu'à la suivante
//   if (r.error != 0) { ... }                     // la lecture s'est arrêtée avant la fin
//
// Writer : rien ne part tant que le tampon n'est pas plein. Un write_* qui rend 0 n'a rien ajouté
// (sauf un texte plus long que le tampon, écrit directement, dont le début a pu partir) ; ce qui
// attendait y reste, et plus rien ne part avant w.error = 0 : jamais de trou. Toute taille de
// tampon est permise. Écrire dans un tube que personne ne lit plus arrête le programme (SIGPIPE).
// Reader : une ligne qui ne tient pas dans le tampon avec son \n arrête la lecture, r.error vaut
// READER_TOO_LONG.
// Jamais de ligne coupée en silence. Un fichier entier, sans limite de longueur : std.file.
@safety(ptr)
import std.float
import std.iter
import std.mem
import std.num
import std.str
import std.sys

const READER_TOO_LONG = 1
const _IO_AGAIN = -4                 // EINTR : un signal est arrivé, l'appel est à refaire

// tout écrire, en plusieurs appels s'il le faut : (octets écrits, 0 ou l'erreur)
fn _io_write(fd: i32, p: ptr<u8>, n: u64) -> (u64, i64) {
    var done: u64 = 0
    while (done < n) {
        unsafe { var got: i64 = sys_write(fd, &p[done], n - done) }
        if (got > 0) {
            done += u64(got)
        } else {
            if (got == 0) {
                return (done, -5)                  // EIO : le noyau n'avance plus
            }
            if (got != _IO_AGAIN) {
                return (done, got)
            }
        }
    }
    return (done, 0)
}

// --- tout de suite --------------------------------------------------------------------------

fn print(s: slice<u8>) -> bool {
    var (done: u64, error: i64) = _io_write(1, s.ptr, s.len)
    if (error != 0) {
        return 0
    }
    return 1
}

fn eprint(s: slice<u8>) -> bool {
    var (done: u64, error: i64) = _io_write(2, s.ptr, s.len)
    if (error != 0) {
        return 0
    }
    return 1
}

// un nombre et une fin de ligne, en un seul appel
fn print_u64(x: u64) -> bool {
    var text: [u8; 40]
    var n: u64 = num_write_u64(&text[0], x)
    text[n] = '\n'
    var ok: bool = print(text[..n + 1])
    return ok
}

fn print_i64(x: i64) -> bool {
    var text: [u8; 40]
    var n: u64 = num_write_i64(&text[0], x)
    text[n] = '\n'
    var ok: bool = print(text[..n + 1])
    return ok
}

// au plus court, se relit exactement : "0.1", "523776.0"
fn print_f64(x: f64) -> bool {
    var text: [u8; 40]
    var n: u64 = float_write(&text[0], x)
    text[n] = '\n'
    var ok: bool = print(text[..n + 1])
    return ok
}

fn print_f32(x: f32) -> bool {
    var text: [u8; 40]
    var n: u64 = float_write_f32(&text[0], x)
    text[n] = '\n'
    var ok: bool = print(text[..n + 1])
    return ok
}

// --- Writer ---------------------------------------------------------------------------------

struct Writer {
    buf: ptr<u8>
    cap: u64
    len: u64       // octets qui attendent dans buf
    fd: i32
    error: i32     // le dernier refus du noyau, 0 s'il n'y en a pas eu
}

fn writer_init(w: ptr<Writer>, fd: i32, buf: slice<u8>) {
    w[0].buf = buf.ptr
    w[0].cap = buf.len
    w[0].len = 0
    w[0].fd = fd
    w[0].error = 0
}

// ce qui attend part maintenant ; 0 : refusé, ce qui n'est pas parti reste, w.error aussi (#893)
fn writer_flush(w: ptr<Writer>) -> bool {
    if (w[0].error != 0) {
        return 0
    }
    var buf: ptr<u8> = w[0].buf
    var len: u64 = w[0].len
    var (done: u64, error: i64) = _io_write(w[0].fd, buf, len)
    if (error != 0) {
        unsafe { move_u8(buf, &buf[done], len - done) }
        w[0].len = len - done
        w[0].error = i32(error)
        return 0
    }
    w[0].len = 0
    return 1
}

fn write_str(w: ptr<Writer>, s: slice<u8>) -> bool {
    var len: u64 = w[0].len
    if (s.len > w[0].cap - len) {
        return tail _write_more(w, s)
    }
    var buf: ptr<u8> = w[0].buf
    w[0].len = len + s.len
    unsafe { copy_u8(&buf[len], s.ptr, s.len) }
    return 1
}

// pas la place : vider, puis le tampon s'il suffit, sinon directement
fn _write_more(w: ptr<Writer>, s: slice<u8>) -> bool {
    if (writer_flush(w) == 0) {
        return 0
    }
    if (s.len <= w[0].cap) {
        copy_u8(w[0].buf, s.ptr, s.len)
        w[0].len = s.len
        return 1
    }
    var (done: u64, error: i64) = _io_write(w[0].fd, s.ptr, s.len)
    if (error != 0) {
        w[0].error = i32(error)
        return 0
    }
    return 1
}

fn write_byte(w: ptr<Writer>, c: u8) -> bool {
    var len: u64 = w[0].len
    if (len >= w[0].cap) {
        var one: [u8; 1]
        one[0] = c
        var ok: bool = _write_more(w, one[..])
        return ok
    }
    var buf: ptr<u8> = w[0].buf
    unsafe { buf[len] = c }
    w[0].len = len + 1
    return 1
}

// Les nombres s'écrivent sur place quand NUM_BYTES ou FLOAT_BYTES octets sont libres ; près de
// la fin du tampon, à côté puis par write_str, qui sait vider.

fn write_u64(w: ptr<Writer>, x: u64) -> bool {
    var len: u64 = w[0].len
    if (w[0].cap - len < NUM_BYTES) {
        return tail _write_u64_end(w, x)
    }
    var buf: ptr<u8> = w[0].buf
    unsafe { w[0].len = len + num_write_u64(&buf[len], x) }
    return 1
}

fn _write_u64_end(w: ptr<Writer>, x: u64) -> bool {
    var text: [u8; 24]
    var n: u64 = num_write_u64(&text[0], x)
    var ok: bool = write_str(w, text[..n])
    return ok
}

fn write_i64(w: ptr<Writer>, x: i64) -> bool {
    var len: u64 = w[0].len
    if (w[0].cap - len < NUM_BYTES) {
        return tail _write_i64_end(w, x)
    }
    var buf: ptr<u8> = w[0].buf
    unsafe { w[0].len = len + num_write_i64(&buf[len], x) }
    return 1
}

fn _write_i64_end(w: ptr<Writer>, x: i64) -> bool {
    var text: [u8; 24]
    var n: u64 = num_write_i64(&text[0], x)
    var ok: bool = write_str(w, text[..n])
    return ok
}

fn write_f64(w: ptr<Writer>, x: f64) -> bool {
    var len: u64 = w[0].len
    if (w[0].cap - len < FLOAT_BYTES) {
        var text: [u8; 32]
        var n: u64 = float_write(&text[0], x)
        var ok: bool = write_str(w, text[..n])
        return ok
    }
    var buf: ptr<u8> = w[0].buf
    unsafe { w[0].len = len + float_write(&buf[len], x) }
    return 1
}

fn write_f32(w: ptr<Writer>, x: f32) -> bool {
    var len: u64 = w[0].len
    if (w[0].cap - len < FLOAT_BYTES) {
        var text: [u8; 32]
        var n: u64 = float_write_f32(&text[0], x)
        var ok: bool = write_str(w, text[..n])
        return ok
    }
    var buf: ptr<u8> = w[0].buf
    unsafe { w[0].len = len + float_write_f32(&buf[len], x) }
    return 1
}

// --- Reader ---------------------------------------------------------------------------------

struct Reader {
    buf: ptr<u8>
    cap: u64
    pos: u64       // début de la ligne suivante
    len: u64       // octets lus dans buf
    fd: i32
    error: i32     // 0, READER_TOO_LONG, ou l'erreur du noyau (un négatif)
    ended: u64
}

fn reader_init(r: ptr<Reader>, fd: i32, buf: slice<u8>) {
    r[0].buf = buf.ptr
    r[0].cap = buf.len
    r[0].pos = 0
    r[0].len = 0
    r[0].fd = fd
    r[0].error = 0
    r[0].ended = 0
}

// la ligne suivante, sans son \n ; line.ptr == 0 : il n'y en a plus, ou r.error
fn reader_line(r: mut ptr<Reader>) -> slice<u8> {
    var pos: u64 = r[0].pos
    var buf: ptr<u8> = r[0].buf
    var left: u64 = r[0].len - pos
    unsafe { var k: u64 = str_find(slice(&buf[pos], left), '\n') }
    if (k < left) {
        r[0].pos = pos + k + 1
        unsafe { return slice(&buf[pos], k) }
    }
    var line: slice<u8> = _reader_more(r)
    return line
}

// pas de \n dans ce qui est lu : le début de ligne passe en tête du tampon, et on lit la suite
fn _reader_more(r: mut ptr<Reader>) -> slice<u8> {
    var none: ?ptr<u8> = 0
    var buf: ptr<u8> = r[0].buf
    var pos: u64 = r[0].pos
    var len: u64 = r[0].len - pos
    if (pos != 0) {
        unsafe { move_u8(buf, &buf[pos], len) }
        r[0].pos = 0
        r[0].len = len
    }
    while (r[0].ended == 0) {
        if (len == r[0].cap) {
            r[0].error = READER_TOO_LONG
            r[0].ended = 1
            unsafe { return slice(none, 0) }
        }
        unsafe { var got: i64 = sys_read(r[0].fd, &buf[len], r[0].cap - len) }
        if (got > 0) {
            var more: u64 = u64(got)
            unsafe { var k: u64 = str_find(slice(&buf[len], more), '\n') }      // seulement ce qui vient d'arriver
            var start: u64 = len
            len += more
            r[0].len = len
            if (k < more) {
                r[0].pos = start + k + 1
                unsafe { return slice(buf, start + k) }
            }
        } else {
            if (got != _IO_AGAIN) {
                r[0].ended = 1
                r[0].error = i32(got)
            }
        }
    }
    if (len == 0 || r[0].error != 0) {
        unsafe { return slice(none, 0) }
    }
    r[0].pos = len                                 // la dernière ligne, sans \n
    unsafe { return slice(buf, len) }
}

gen fn reader_lines(r: ptr<Reader>) -> slice<u8> {
    var line: slice<u8> = reader_line(r)
    while (u64(line.ptr) != 0) {
        yield line
        line = reader_line(r)
    }
}

// while (var line = next(&r)) : la même lecture, avancée par l'appelant
impl Iterator<slice<u8>> for Reader {
    fn next(r: mut ptr<Reader>) -> Option<slice<u8>> {
        var line: slice<u8> = reader_line(r)
        if (u64(line.ptr) == 0) {
            return Option.None
        }
        return Option.Some(line)
    }
}
