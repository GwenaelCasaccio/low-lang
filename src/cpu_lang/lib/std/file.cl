// std.file : un fichier entier en mémoire, sans la libc (#287).
//
//   import std.file
//   var (src: ptr<u8>, n: i64) = file_map("prog.txt")     // n < 0 : l'erreur du noyau (-2 : absent)
//   ...                                                     // src[n] == 0
//   file_unmap(src, n)
//   var (all: ptr<u8>, m: i64) = file_read(0)             // l'entrée standard, jusqu'à la fin
//
// file_map : le noyau place les pages du fichier à la lecture, rien n'est copié. Écrire dans ces
// pages est permis et ne change pas le fichier. S'il est raccourci par un autre programme pendant
// ce temps, lire au-delà de sa nouvelle fin arrête le programme (SIGBUS). Ce qui ne se mappe pas
// (un tube, /proc) est lu par file_read, dans un bloc qui double.
// Les deux ajoutent un 0 après le dernier octet. Ligne par ligne : std.io, Reader.
@safety(ptr)
import std.sys

const _FILE_FIRST = 65536

// jusqu'à la fin de fd : (octets, longueur) ; (0, erreur) si la lecture échoue
fn file_read(fd: i32) -> (ptr<u8>, i64) {
    var none: ?ptr<u8> = 0
    var cap: u64 = _FILE_FIRST
    var at: i64 = sys_mmap(none, cap, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (at < 0) {
        return (none, at)
    }
    var n: u64 = 0
    while (1 == 1) {
        if (n + 1 == cap) {                        // toujours la place du 0
            unsafe { var moved: i64 = sys_mremap(ptr<u8>(at), cap, cap * 2, MREMAP_MAYMOVE) }
            if (moved < 0) {
                unsafe { sys_munmap(ptr<u8>(at), cap) }
                return (none, moved)
            }
            at = moved
            cap = cap * 2
        }
        unsafe { var buf: ptr<u8> = ptr<u8>(at) }
        unsafe { var got: i64 = sys_read(fd, &buf[n], cap - n - 1) }
        if (got == 0) {
            break
        }
        if (got > 0) {
            n += u64(got)
        } else {
            if (got != -4) {                       // EINTR : un signal, à refaire
                sys_munmap(buf, cap)
                return (none, got)
            }
        }
    }
    unsafe { sys_mremap(ptr<u8>(at), cap, n + 1, 0) }         // le reste est rendu : file_unmap ne connaît que n
    unsafe { return (ptr<u8>(at), i64(n)) }
}

fn file_map(path: ptr<u8>) -> (ptr<u8>, i64) {
    var none: ?ptr<u8> = 0
    var opened: i64 = sys_openat(AT_FDCWD, path, O_RDONLY, 0)
    if (opened < 0) {
        return (none, opened)
    }
    var fd: i32 = i32(opened)
    var n: i64 = sys_lseek(fd, 0, SEEK_END)
    if (n > 0) {
        // n + 1 octets à zéro, le fichier par-dessus : le 0 final existe même si n remplit sa page
        var size: u64 = u64(n)
        var at: i64 = sys_mmap(none, size + 1, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
        if (at > 0) {
            unsafe { var p: ptr<u8> = ptr<u8>(at) }
            var over: i64 = sys_mmap(p, size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_FIXED, fd, 0)
            if (over == at) {
                sys_close(fd)
                return (p, n)
            }
            sys_munmap(p, size + 1)
        }
    }
    sys_lseek(fd, 0, SEEK_SET)
    var (buf: ptr<u8>, len: i64) = file_read(fd)
    sys_close(fd)
    return (buf, len)
}

// p et n rendus par file_map ou file_read
fn file_unmap(p: ptr<u8>, n: i64) {
    if (n >= 0) {
        sys_munmap(p, u64(n) + 1)
    }
}
