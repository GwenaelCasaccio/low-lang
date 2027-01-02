// bootstrap/parse.cl : le parser de cpu-lang, écrit en cpu-lang 0 (#250, épique #246).
//
//   cpu-lang build bootstrap/parse.cl -o parse
//   ./parse examples/cat.cl        // l'arbre, une ligne par élément : le texte de `cpu-lang ast`
//
// Le parser est la bibliothèque parser.cl, l'écriture de l'arbre la bibliothèque astdump.cl ;
// ce programme écrit l'arbre comme src/cpu_lang/astdump.py, octet pour octet
// (tests/test_bootstrap_parse.py).

import std.alloc
import std.array
import std.file
import std.io
import parser
import astdump

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc < 2) {
        eprint("parse : un fichier\n")
        return 2
    }
    var (src: ptr<u8>, n: i64) = file_map(argv[1])
    if (n < 0) {
        eprint("parse : lecture impossible\n")
        return 2
    }
    var name: ptr<u8> = argv[1]
    var len: u64 = 0
    while (name[len] != 0) {
        len += 1
    }
    var p: P
    jc_args(argc, argv)                        // --jit-check : le JIT comparé à l'interpréteur (#258)
    if (parse_source(&p, slice(name, len), slice(src, u64(n))) != 0) {
        return 2
    }
    if (JC_DIFF == 1) {
        return 4
    }
    var out: [u8; 65536]
    var w: Writer
    writer_init(&w, 1, out[..])
    items(&p, &w, &p.imports)
    items(&p, &w, &p.globals)
    items(&p, &w, &p.structs)
    items(&p, &w, &p.enums)
    items(&p, &w, &p.functions)
    items(&p, &w, &p.tests)
    tail_items(&p, &w, &p.schedules, "schedules=[")
    if (p.target != NONE) {                    // les autres champs du module : nom=valeur
        write_str(&w, "target=")
        text(&p, &w, p.target)
        write_byte(&w, '\n')
    }
    if (p.uarch != NONE) {
        write_str(&w, "uarch=")
        text(&p, &w, p.uarch)
        write_byte(&w, '\n')
    }
    var ext: slice<u64> = vec_slice(u64, &p.externs)
    if (ext.len > 0) {
        write_str(&w, "externs=[")
        for (var j: u64 = 0; j < ext.len; j += 1) {
            if (j > 0) {
                write_byte(&w, ' ')
            }
            dump(&p, &w, ext[j])
        }
        write_str(&w, "]\n")
    }
    if (DISTINCTS != NIL) {                    // type Meters = distinct f32 (#971)
        write_str(&w, "distincts=[")
        for (var dk: u64 = DISTINCTS; dk != NIL; dk = get(&p, dk, 7)) {
            if (dk != DISTINCTS) {
                write_byte(&w, ' ')
            }
            write_str(&w, "(Distinct ")
            text(&p, &w, get(&p, dk, 2))
            write_byte(&w, ' ')
            text(&p, &w, get(&p, dk, 3))
            write_byte(&w, ' ')
            write_u64(&w, get(&p, dk, 1))
            write_byte(&w, ')')
        }
        write_str(&w, "]\n")
    }
    tail_items(&p, &w, &p.interfaces, "interfaces=[")
    tail_items(&p, &w, &p.impls, "impls=[")
    if (p.generics != NIL) {
        write_str(&w, "generic_uses=")
        pairs(&p, &w, p.generics, 1)
        write_byte(&w, '\n')
    }
    budget_items(&p, &w, p.budget)
    if (writer_flush(&w) == 0) {                 // disque plein : pas de sortie tronquée en silence (#893)
        eprint("parse : écriture impossible\n")
        return 4
    }
    return 0
}
