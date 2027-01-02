// bootstrap/proofcheck.cl : le prouveur de bootstrap/optproof.cl sur deux fonctions d'un fichier
// (#931, P4).
//
//   cpu-lang build bootstrap/proofcheck.cl -o proofcheck
//   ./proofcheck prog.cl f g [TOURS]
//
// f avec son corps contre f avec le corps de g (les mêmes paramètres) : comme si une passe avait
// changé l'un en l'autre. Écrit la trace de la preuve (celle de CPU_LANG_PROOF_TRACE), jusqu'au
// verdict. tests/test_bootstrap_proof.py compare cette trace à celle d'optproof.py, octet pour
// octet. Une forme qu'optproof.cl ne suit pas encore : code 3.

import std.alloc
import std.array
import std.file
import std.io
import std.sys
import parser
import optproof

fn arg_text(a: ptr<u8>) -> slice<u8> {
    var len: u64 = 0
    while (a[len] != 0) {
        len += 1
    }
    return slice(a, len)
}

// --- les structs du fichier : une copie pour les tests d'exprs.register_structs -------------------
// (STRUCTS, SUBSTRUCTS, ELEM_SIZE ; des entiers, des pointeurs, des structs tenues, des tableaux ;
// pas les unions). ir.cl donne ses propres dispositions à vd_module, jamais celles-ci.

global LAY: [u64; 20480]                  // 5 mots par ligne (vd_lay)
global LAYN: u64 = 0
global LSIZE: [u64; 1024]                 // par struct de p.structs : sa taille, son alignement (0 : pas encore)
global LALIGN: [u64; 1024]

fn lay_row(tag: u64, st: u64, field: u64, kind: u64, off: u64) {
    if (LAYN + 5 > 20480) {
        eprint("proofcheck : trop de champs\n")
        sys_exit_group(2)
    }
    LAY[LAYN] = tag
    LAY[LAYN + 1] = st
    LAY[LAYN + 2] = field
    LAY[LAYN + 3] = kind
    LAY[LAYN + 4] = off
    LAYN += 5
}

fn lay_struct(p: ptr<P>, name: u64) -> u64 {
    var ss: slice<u64> = vec_slice(u64, &p[0].structs)
    for (var k: u64 = 0; k < ss.len && k < 1024; k += 1) {
        if (same_text(p, get(p, ss[k], 2), name)) {
            return k
        }
    }
    return NONE
}

fn lay_scalar(s: slice<u8>) -> u64 {
    if (vd_same(s, "u8") || vd_same(s, "i8") || vd_same(s, "bool")) {
        return 1
    }
    if (vd_same(s, "u16") || vd_same(s, "i16")) {
        return 2
    }
    if (vd_same(s, "u32") || vd_same(s, "i32") || vd_same(s, "f32")) {
        return 4
    }
    return 8
}

fn lay_up(x: u64, a: u64) -> u64 {
    return (x + a - 1) / a * a
}

// la struct k disposée comme en C : ses lignes dans LAY
fn lay_out(p: ptr<P>, k: u64) {
    if (LSIZE[k] != 0) {
        return
    }
    var ss: slice<u64> = vec_slice(u64, &p[0].structs)
    var st: u64 = ss[k]
    var sn: u64 = get(p, st, 2)
    var off: u64 = 0
    var align: u64 = 1
    for (var fd: u64 = get(p, st, 4); fd != NIL; fd = get(p, fd, 7)) {
        var fname: u64 = get(p, fd, 2)
        var kind: u64 = get(p, fd, 3)
        var ks: slice<u8> = text_of(p, kind)
        var inner: u64 = lay_struct(p, kind)
        var size: u64 = 0
        var fa: u64 = 0
        if (inner != NONE) {                   // par valeur : ses champs aplatis
            lay_out(p, inner)
            size = LSIZE[inner]
            fa = LALIGN[inner]
            off = lay_up(off, fa)
            lay_row(2, sn, fname, kind, off)
            var n: u64 = LAYN
            for (var r: u64 = 0; r < n; r += 5) {
                if ((LAY[r] == 0 || LAY[r] == 2) && same_text(p, LAY[r + 1], kind)) {
                    var m: u64 = mark(p)
                    put_ref(p, fname)
                    put_byte(p, '.')
                    put_ref(p, LAY[r + 2])
                    lay_row(LAY[r], sn, since(p, m), LAY[r + 3], off + LAY[r + 4])
                }
            }
        } else if (ks.len > 0 && ks[0] == '[') {
            var cut: u64 = 0
            for (var j: u64 = 1; j + 1 < ks.len; j += 1) {
                if (ks[j] == ';') {
                    cut = j
                }
            }
            var count: u64 = 0
            for (var j: u64 = cut + 2; j + 1 < ks.len; j += 1) {
                count = count * 10 + u64(ks[j]) - 48
            }
            var es: slice<u8> = ks[1..cut]
            var el: u64 = lay_struct(p, word_ref(p, es))
            var each: u64 = lay_scalar(es)
            fa = each
            if (el != NONE) {
                lay_out(p, el)
                each = LSIZE[el]
                fa = LALIGN[el]
            }
            size = each * count
            lay_row(1, kind, NONE, size, 0)
            off = lay_up(off, fa)
            lay_row(0, sn, fname, kind, off)
        } else {
            size = lay_scalar(ks)
            fa = size
            off = lay_up(off, fa)
            lay_row(0, sn, fname, kind, off)
        }
        off += size
        if (fa > align) {
            align = fa
        }
    }
    LSIZE[k] = lay_up(off, align)
    LALIGN[k] = align
    lay_row(1, sn, NONE, LSIZE[k], 0)
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc < 4) {
        eprint("proofcheck : un fichier, deux fonctions\n")
        return 2
    }
    var (src: ptr<u8>, n: i64) = file_map(argv[1])
    if (n < 0) {
        eprint("proofcheck : lecture impossible\n")
        return 2
    }
    var p: P
    var path: slice<u8> = arg_text(argv[1])
    if (parse_source(&p, path, slice(src, u64(n))) != 0) {
        return 2
    }
    if (argc > 4) {
        var t: slice<u8> = arg_text(argv[4])
        var v: u64 = 0
        for (var k: u64 = 0; k < t.len; k += 1) {
            v = v * 10 + u64(t[k]) - 48
        }
        VD_TURNSV = v
    }
    var fns: slice<u64> = vec_slice(u64, &p.functions)
    var gls: slice<u64> = vec_slice(u64, &p.globals)
    var sts: slice<u64> = vec_slice(u64, &p.structs)
    for (var k: u64 = 0; k < sts.len && k < 1024; k += 1) {
        if (get(&p, sts[k], 3) != 1) {         // une union : pas ici
            lay_out(&p, k)
        }
    }
    var lay: slice<u64> = LAY[0..LAYN]
    vd_module(fns, gls, lay)
    var fname: slice<u8> = arg_text(argv[2])
    var gname: slice<u8> = arg_text(argv[3])
    var f: u64 = vd_function(&p, sm_name(fname))
    var g: u64 = vd_function(&p, sm_name(gname))
    if (f == NIL || g == NIL) {
        eprint("proofcheck : fonction introuvable\n")
        return 2
    }
    vd_check(&p, f, get(&p, f, 5), get(&p, g, 5), get(&p, f, 1))
    var out: [u8; 65536]
    var w: Writer
    writer_init(&w, 1, out[..])
    for (var k: u64 = 0; k < VD_TRN; k += 1) {
        write_byte(&w, vd_tr(k))
    }
    if (writer_flush(&w) == 0) {
        return 4
    }
    return 0
}
