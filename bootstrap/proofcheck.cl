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
    vd_module(fns, gls)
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
