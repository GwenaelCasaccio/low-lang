// bootstrap/irload.cl : relire l'IR et l'écrire à nouveau, comme irdump.dump(irload.load(texte)) (#947).
//
//   cpu-lang build bootstrap/irload.cl -o irload
//   ./irload prog.ir          // le texte relu, réécrit en version 9 : octet pour octet celui de Python
//
// Le texte est lu dans l'arène (irread.cl, les classes d'irschema.cl) puis écrit par l'écrivain de
// l'IR (irwrite.cl). Pour un texte écrit par `cpu-lang ir`, la sortie est le texte lui-même
// (l'oracle : python -m cpu_lang.bootstrap_oracle irload --set irload). Codes : 2 un texte que
// Python refuse, 3 ce qu'irload.cl ne relit pas encore, 4 la sortie refusée par le noyau.

import std.alloc
import std.array
import std.file
import std.io
import std.sys
import irarena
import irschema
import irread
import irwrite

// une source absolue : irdump l'écrirait relative au dossier courant (pas encore)
fn xl_sources(n: ptr<IrNodes>, prog: u64) {
    var fns: u64 = xw_get(n, prog, "functions")
    for (var i: u64 = 0; i < xn_aux(n, fns); i += 1) {
        var src: u64 = xw_get(n, xn_word(n, fns, 1 + i), "source")
        if (xn_kind(n, src) == VK_STR && xn_aux(n, src) > 0) {
            var s: slice<u8> = xn_text(n, src)
            if (s[0] == '/') {
                xr_refuse("une source absolue")
            }
        }
    }
    var applied: u64 = xw_get(n, prog, "applied")
    if (xn_kind(n, applied) != VK_TUPLE) {
        xr_refuse("applied= qui n'est pas une liste")
    }
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc != 2) {
        eprint("irload : un fichier\n")
        return 2
    }
    var (src: ptr<u8>, len: i64) = file_map(argv[1])
    if (len < 0) {
        eprint("irload : lecture impossible\n")
        return 2
    }
    var n: IrNodes
    xn_init(&n)
    xr_schema(&n)
    var (prog: u64, version: u64) = xr_program(&n, slice(src, u64(len)))
    xl_sources(&n, prog)
    var out: [u8; 65536]
    var w: Writer
    writer_init(&w, 1, out[..])
    xw_program(&n, &w, prog)
    if (writer_flush(&w) == 0) {
        eprint("irload : écriture impossible\n")
        return 4
    }
    return 0
}
