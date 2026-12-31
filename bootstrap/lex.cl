// bootstrap/lex.cl : le lexeur de cpu-lang, écrit en cpu-lang (#247, épique #246).
//
//   cpu-lang build bootstrap/lex.cl -o lex
//   ./lex examples/cat.cl          // une ligne par lexème : ligne:colonne GENRE texte
//
// Le flux est celui de src/cpu_lang/lexemes.py, octet pour octet (tests/test_bootstrap_lex.py) :
// NAME, INT (0x.., décimal, 'a'), FLOAT, STRING, OP (le plus long ; `>` toujours seul), NL (une
// suite de fins de ligne, commentaires et indentation compris, écrite \n). Les blancs et les
// commentaires séparent les lexèmes. La colonne compte les caractères (UTF-8), depuis 1.

import std.alloc
import std.array
import std.file
import std.io
import lexer

fn kind_name(kind: u64) -> slice<u8> {
    if (kind == T_NAME) {
        return "NAME"
    }
    if (kind == T_INT) {
        return "INT"
    }
    if (kind == T_FLOAT) {
        return "FLOAT"
    }
    if (kind == T_STRING) {
        return "STRING"
    }
    if (kind == T_OP) {
        return "OP"
    }
    return "NL"
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc < 2) {
        eprint("lex : un fichier\n")
        return 2
    }
    var (src: ptr<u8>, n: i64) = file_map(argv[1])
    if (n < 0) {
        eprint("lex : lecture impossible\n")
        return 2
    }
    var s: slice<u8> = slice(src, u64(n))
    var h: Heap
    heap_init(&h, 1 << 32)
    var t: Vec<u64>
    vec_init(u64, &t)
    var bad: u64 = tokenize(&t, &h, s)
    var out: [u8; 65536]
    var w: Writer
    writer_init(&w, 1, out[..])
    var tk: slice<u64> = vec_slice(u64, &t)
    for (var i: u64 = 0; i + 5 <= tk.len; i += 5) {
        var kind: u64 = tk[i]
        if (kind == T_END || kind == T_BAD) {
            break
        }
        write_u64(&w, tk[i + 3])
        write_byte(&w, ':')
        write_u64(&w, tk[i + 4])
        write_byte(&w, ' ')
        write_str(&w, kind_name(kind))
        write_byte(&w, ' ')
        if (kind == T_NL) {
            write_str(&w, "\\n")
        } else {
            var text: slice<u8> = s[tk[i + 1]..tk[i + 2]]
            write_str(&w, text)
        }
        write_byte(&w, '\n')
    }
    if (writer_flush(&w) == 0) {                 // disque plein : pas de sortie tronquée en silence (#893)
        eprint("lex : écriture impossible\n")
        return 4
    }
    if (bad != 0) {
        eprint("lex : lexème invalide\n")
        return 1
    }
    return 0
}
