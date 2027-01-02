// bootstrap/parser.cl : le parser de cpu-lang, écrit en cpu-lang 0 (#250, épique #246), en bibliothèque :
// parse.cl en écrit l'arbre, ir.cl (#251) le compile.
//
//   var p: P
//   if (parse_source(&p, path, src) != 0) { ... }   // p.functions, p.globals... : l'arbre du fichier
//
// Descente récursive ; les opérateurs binaires par la méthode de Pratt (| ^ & << >> + - * / %,
// du plus lâche au plus serré, tous associatifs à gauche). Les lexèmes viennent de lexer.cl :
// atomiques, `>` toujours seul, donc `>` `>` collés font un décalage, et `name[` (collés) une
// indexation. L'arbre : des nœuds de NW mots dans un Vec<u64> (genre, ligne, a, b, c, d, e,
// suivant) ; les listes sont chaînées par le dernier mot ; les textes (noms, types, chaînes) sont
// copiés dans une arène d'octets, et un nœud les désigne par début << 24 | longueur.
//
// Ce qu'il lit : le sous-ensemble cpu-lang 0 (src/cpu_lang/subset.py), celui des sources du
// compilateur auto-hébergé. Le reste est une erreur, avec sa ligne et sa colonne.

import std.alloc
import std.array
import std.file
import std.io
import std.sys
import lexer
import ctjit

const NW = 8
const NIL = 0
const NONE = 0xFFFFFFFFFFFFFFFF   // un texte absent

// les genres de nœuds : les classes de src/cpu_lang/syntax.py
const N_NAME = 1        // a: texte
const N_IMM = 2         // a: valeur (i64)
const N_STR = 3         // a: texte (décodé)
const N_BINOP = 4       // a: opérateur, c: gauche, d: droite
const N_FNCALL = 5      // a: nom, c: arguments
const N_CONVERT = 6     // a: type, c: valeur
const N_REF = 7         // c: lieu
const N_INDEX = 8       // a: base, b: champ ou NONE, c: indice
const N_RANGE = 9       // a: base, c: début ou NIL, d: fin ou NIL
const N_VALUES = 10     // c: éléments
const N_COND = 11       // a: opérateur, b: 1 si la valeur seule (x pour x != 0), c: gauche, d: droite, e: signed
const N_BOOLOP = 12     // a: opérateur, c, d
const N_NOT = 13        // c
const N_VARDECL = 14    // a: nom, b: type, c: valeur ou NIL
const N_ASSIGN = 15     // a: opérateur, c: cible, d: valeur
const N_IF = 16         // c: condition, d: alors, e: sinon
const N_WHILE = 17      // c: condition, d: corps
const N_FOR = 18        // a: init, c: condition, d: pas, e: corps
const N_RETURN = 19     // c: valeur ou NIL
const N_CALLSTMT = 20   // c: appel
const N_BREAK = 21
const N_CONTINUE = 22
const N_PARAM = 23      // a: nom, b: type
const N_FUNCTION = 24   // a: nom, b: type rendu ou NONE, c: paramètres, d: corps
const N_IMPORT = 25     // a: nom, b: alias ou NONE
const N_GLOBAL = 26     // a: nom, b: type, c: nombre ou NONE, d: valeurs, e: const
const N_STRUCT = 27     // a: nom, c: champs (des N_PARAM sans ligne)
const N_CHAINED = 28    // a: champ ou NONE, c: intérieur, d: indice
const N_LOOP = 29       // a: rôle ou 0, c: condition, d: corps (do { } while (c))
const N_DEFER = 30      // c: corps
const N_FOREACH = 31    // a: variable ou NONE, b: Iter ou NIL, c: début, d: fin, e: corps
const N_ITER = 32       // a: genre (each, enumerate...), c: suites (N_NAME), d: liaisons (N_PAIR)
const N_PAIR = 33       // a, b : (nom, &) d'une liaison, (nom, valeur) d'une variante, (début, fin)
const N_MATCH = 34      // c: valeur, d: bras
const N_ARM = 35        // c: valeurs (NIL : else), d: corps
const N_ENUM = 36       // a: nom, b: type, c: variantes (N_PAIR), d: préfixe ou NONE, e: montré ou NONE
const N_TEST = 37       // a: nom, d: corps
const N_ASSERT = 38     // c: valeur
const N_FATTR = 39      // a: @data valeurs (N_PAIR), b: @data lois (N_PAIR nom, N_DIST), c: @hot (N_NAME),
                        // d: drapeaux (F_INLINE...), e: N_FATTR2
const N_FATTR2 = 40     // a: @align_loops ou NONE, b: @same_as ou NONE, c: @trusted ou NONE,
                        // d: scaled (N_PAIR nom, valeurs N_IMM) ou NIL, e: blocs unsafe (N_PAIR)
const N_DIST = 41       // a: loi, b: global ou NONE, c: arguments (N_IMM)
const N_MODE = 42       // a: BoundsMode ou OverflowMode, b: mode
const N_EXPECT = 43     // a: métrique, b: op ou NONE, c: valeur (repr d'un float), d: word ou NONE,
                        // e: N_EXPECT2
const N_EXPECT2 = 44    // a: uarch ou NONE, b: arg ou NONE, c: per ou NONE
const N_SCOPE = 45      // c: corps, d: la ligne de sa fin (celle du lexème après sa fin de ligne)
const N_SPAWN = 46      // c: appel, d: options (N_PAIR nom, valeur)
const N_PARALLEL = 47   // c: options, d: boucle
const N_ATOMIC = 48     // a: opération, b: ordre, c: arguments, d: rôle ou 0
const N_BUILTIN = 49    // a: nom, c: argument (hsum(v), splat(x) : Call)
const N_PROFILE = 50    // @branch : a taken (repr) ou NONE, b pattern ou NONE, c bounds (check)
const N_IFACE = 51      // a: nom, c: méthodes, d: paramètres (des N_NAME)
const N_METHOD = 52     // a: nom, c: paramètres, d: résultat ou NONE
const N_IMPL = 53       // a: interface, b: type, c: fonctions
const N_FLOAT = 54      // a: repr du flottant
const N_CLET = 55       // comptime N = v : a nom, c valeur, d type ou NONE
const N_RED = 56        // s = sum(i in lo..hi) e : a cible, b indice (ou ""), c lo, d hi, e N_RED2
const N_RED2 = 57       // a options (N_PAIR nom, N_IMM ou N_NAME), b corps, c genre, d Iter ou NIL
const N_CFOR = 58       // comptime for r in lo..hi : a variable, c lo, d hi, e corps ; b pas
const N_INSTR = 59      // xor i, i : a mnémonique (en minuscules), c opérandes
const N_LABEL = 60      // top: : a nom
const N_MEM = 61        // [a + i*8 + 16] : a taille ou NONE, c termes
const N_MTERM = 62      // a registre ou NONE, b échelle, c déplacement, d négatif
const N_CLOSURE = 63    // |x, y| [k] e : c paramètres (N_NAME), d corps, e captures (N_NAME)
const N_AWAIT = 64      // c appel ou NIL, d condition ou NIL, a cible ou NONE
const N_GOTO = 65       // c valeur, d étiquettes (N_NAME)
const N_GENFOR = 66     // a variable, c appel, d corps
const N_YIELD = 67      // c valeur
const N_BIND = 69       // while (var x = f(a)) : a nom, c appel
const N_MASKED = 70     // masked(a[i], on) : c lieu, a masque
const N_OPTPASS = 71    // a nom, c arguments (N_NAME ou N_OPTPASS), d limites (N_PAIR a nom, b op, c valeur)
const N_OPTMODE = 72    // c passes
const N_ADDROF = 220     // l'adresse d'un symbole (comptime : AddrOf) : a son nom ; lea [rip + nom], adrp + :lo12:
const N_SSTACK = 73     // sstack { } : c corps, d ligne de sa fin
const N_FILL = 74       // = |i| f(i) : a indice, c corps (une table remplie à la fin du fichier)
const N_TRY = 75        // f(x)? : c appel (la valeur d'un Option, ou None rendu)
const N_SCHED = 68      // schedule n = f(U = 8) : a nom, b fonction, c arguments (N_PAIR), d variantes ; attributs : ses @expect

const F_INLINE = 1
const F_COMPTIME = 2
const F_ENTRY = 4
const F_UNSAFE = 8
const F_EXTERN = 16
const F_VARIADIC = 32
const F_GEN = 64
const F_ASYNC = 128

const G_TLS = 2          // N_GLOBAL e : const (1), tls, le partage (bits 2-3 : 1 shared, 2 frozen), align << 8

struct P {
    path: slice<u8>         // le fichier, tel que donné
    src: slice<u8>
    tk: slice<u64>
    at: u64                 // le lexème courant (son rang)
    nodes: Vec<u64>
    text: Vec<u8>
    heap: Heap
    imports: Vec<u64>
    globals: Vec<u64>
    structs: Vec<u64>
    enums: Vec<u64>
    functions: Vec<u64>
    tests: Vec<u64>
    unsafes: u64            // les blocs unsafe de la fonction : des N_PAIR (début, fin)
    one_line: u64           // ceux sur une ligne, que parser.py lit avant la grammaire : en tête
    in_test: u64            // assert : seulement dans un bloc test
    safety: u64             // @safety(ptr) : chaque fonction du fichier
    generics: u64           // les usages de génériques (Vec, ligne) : des N_PAIR
    target: u64             // target x86_64 : le texte, ou NONE
    expects: u64            // les @expect d'une boucle ou d'une fonction : des N_PAIR (nœud, liste)
    only: u64               // les variantes (fn f() for x86_64) : des N_PAIR (attributs, noms)
    tables: u64             // labels H = [a, b] de la fonction : des N_PAIR (nom, étiquettes)
    fkind: u64              // async fn, gen fn : F_ASYNC, F_GEN
    externs: Vec<u64>
    interfaces: Vec<u64>
    schedules: Vec<u64>
    extra: u64              // une seconde table (nœud, valeur) : options d'un for, longueur d'un paramètre, -> r: { }
    impls: Vec<u64>
    uarch: u64              // uarch golden_cove, ou NONE
    sized: u64              // ir.cl : l'instruction dont les expressions ont un size_of (exprs.fold_constant)
    fn_sized: u64           // ir.cl : des size_of remplacés dans la fonction
    known_ifs: u64          // ir.cl : des if de test connu (exprs._decided)
    mixed: u64              // ir.cl : les fonctions qui lisent deux variantes d'une union dans une instruction (N_PAIR)
    clets: u64              // ir.cl : les comptime N = v visibles (N_PAIR nom, valeur), le plus proche en tête
    // une variable par bloc (scopes.py) : les noms pris dans la fonction, ceux visibles, les renommés
    taken: Vec<u64>
    visible: Vec<u64>       // des noms, et NONE pour chaque bloc ouvert
    renamed: Vec<u64>       // des paires (nom, nouveau), et NONE NONE pour chaque bloc ouvert
    returned: u64           // la valeur d'un return, dans une fonction @comptime qui tourne (evaluate.py)
    steps: u64              // ce qui lui reste d'instructions et d'opérations
    budget: u64             // @opt_budget(...) du fichier : ses limites (N_PAIR nom, op, valeur, relative, chiffres), NIL
    budget_twice: u64       // la ligne d'un second @opt_budget (l'erreur de parser._module, à la fin), 0
}

// --- erreurs -----------------------------------------------------------------------------------

// --- ir.cl : une erreur écrite comme la CLI de Python l'écrit (cli._expanded, #1019) ------------
// parse.cl écrit l'erreur sur stdout, en code 1 (l'oracle de test_bootstrap_parse.py) ; ir.cl met
// ERR_WRAPPED : stderr, coupée comme rich la coupe à 80 colonnes, code 2 (typer.Exit(2)). Dans un
// module importé, modules.resolve l'enveloppe : « MAIN:L:1: erreur: import m : /abs/m.cl:L: msg »,
// une fois par niveau ; ERR_PRE tient ce début, jusqu'au chemin et son « : » (ir.cl le construit)
global ERR_WRAPPED: u64 = 0
global ERR_OUT: [u8; 4096]                // le texte de l'erreur, écrit d'un coup
global ERR_PRE: [u8; 4096]
global ERR_PRE_LEN: u64 = 0
global ERR_USER_IMPORT: u64 = 0           // ir.cl : un module lu ailleurs que dans la bibliothèque
global ERR_LIB: [u8; 4096]                // ir.cl : le dossier de --lib, / au bout
global ERR_LIB_LEN: u64 = 0
global ERR_USER_DONE: u64 = 0             // ir.cl : les modules locaux lus jusqu'au bout (hors bootstrap/) : Python
                                          // les a analysés (sema.analyze, #1025) avant toute erreur qui suit
global ERR_DEFER: u64 = 0                // ir.cl, pendant la lecture d'un module : lark lit tout le fichier avant
                                          // le transformeur, la première erreur de celui-ci attend la fin (ERR_HELD)
global ERR_HELD: [u8; 4096]
global ERR_HELD_LEN: u64 = 0
global GLOBAL_AT: u64 = 0                 // le premier lexème d'une global_decl (meta.column)

fn err_writer(w: ptr<Writer>) {
    if (ERR_WRAPPED == 1) {
        writer_init(w, 2, ERR_OUT[..])
        return
    }
    writer_init(w, 1, ERR_OUT[..])
}

// FICHIER:L:C: erreur: , ou dans un module importé le début de modules.resolve puis « L: »
fn err_head(w: ptr<Writer>, p: ptr<P>, ln: u64, col: u64) {
    if (ERR_PRE_LEN > 0) {
        write_str(w, ERR_PRE[0..ERR_PRE_LEN])
        write_u64(w, ln)
        write_str(w, ": ")
        return
    }
    write_str(w, p[0].path)
    write_byte(w, ':')
    write_u64(w, ln)
    write_byte(w, ':')
    write_u64(w, col)
    write_str(w, ": erreur: ")
}

// la fin de la ligne : écrite, et le code de sortie
fn err_close(w: ptr<Writer>) {
    if (ERR_WRAPPED == 1) {
        if (ERR_USER_DONE > 0) {
            unported("une erreur après un module local lu (Python l'analyse d'abord, sema.analyze, #1025)")
        }
        var n: u64 = w[0].len
        eprint_wrapped(ERR_OUT[0..n])
        sys_exit_group(2)
    }
    write_byte(w, '\n')
    writer_flush(w)
    sys_exit_group(1)
}

// la fin d'une erreur du transformeur : pendant la lecture (ERR_DEFER), gardée si c'est la première,
// écrite quand le fichier a fini d'être lu (err_held_out) : une erreur de syntaxe plus bas passe avant
fn err_end(w: ptr<Writer>) {
    if (ERR_DEFER == 0) {
        err_close(w)
    }
    if (ERR_HELD_LEN == 0) {
        var n: u64 = w[0].len
        for (var j: u64 = 0; j < n; j += 1) {
            ERR_HELD[j] = ERR_OUT[j]
        }
        ERR_HELD_LEN = n
    }
    w[0].len = 0
}

// le module lu sans erreur de syntaxe : la première erreur du transformeur, s'il y en a une
fn err_held_out() {
    ERR_DEFER = 0
    if (ERR_HELD_LEN > 0) {
        eprint_wrapped(ERR_HELD[0..ERR_HELD_LEN])
        sys_exit_group(2)
    }
}

// le fichier existe (Path.is_file, à peu près : ouvert en lecture)
fn err_exists(path: slice<u8>) -> bool {
    var buf: [u8; 4096]
    if (path.len >= 4096) {
        return 1
    }
    for (var j: u64 = 0; j < path.len; j += 1) {
        buf[j] = path[j]
    }
    buf[path.len] = 0
    var fd: i64 = sys_openat(AT_FDCWD, &buf[0], O_RDONLY, 0)
    if (fd < 0) {
        return 0
    }
    sys_close(i32(fd))
    return 1
}

// dir + a/b.cl pour import a.b, dans buf ; sa longueur
fn err_module_path(dir: slice<u8>, name: slice<u8>, buf: slice<u8>) -> u64 {
    if (dir.len + name.len + 3 >= buf.len) {
        return 0
    }
    var n: u64 = 0
    for (var j: u64 = 0; j < dir.len; j += 1) {
        buf[n] = dir[j]
        n += 1
    }
    for (var j: u64 = 0; j < name.len; j += 1) {
        if (name[j] == '.') {
            buf[n] = '/'
        } else {
            buf[n] = name[j]
        }
        n += 1
    }
    buf[n] = '.'
    buf[n + 1] = 'c'
    buf[n + 2] = 'l'
    return n + 3
}

// une erreur des passes (expand_module : @comptime, defer, nulls) : Python voit d'abord celles des
// modules importés (modules.resolve, dans parser.parse) et n'enveloppe la leur qu'à partir du
// deuxième niveau ; écrite seulement quand tous les imports viennent de la bibliothèque (ses
// modules n'en ont pas), sinon un refus
fn err_expand_gate(p: ptr<P>) {
    if (ERR_WRAPPED == 0) {
        return
    }
    if (ERR_PRE_LEN > 0 || ERR_USER_IMPORT == 1) {
        unported("une erreur des passes avec un module importé hors de la bibliothèque")
    }
    var path: slice<u8> = p[0].path
    var dend: u64 = 0
    for (var j: u64 = 0; j < path.len; j += 1) {
        if (path[j] == '/') {
            dend = j + 1
        }
    }
    var buf: [u8; 4096]
    var ims: slice<u64> = vec_slice(u64, &p[0].imports)
    for (var j: u64 = 0; j < ims.len; j += 1) {
        var name: slice<u8> = text_of(p, get(p, ims[j], 2))
        var n: u64 = err_module_path(path[0..dend], name, buf[..])
        if (n == 0 || err_exists(buf[0..n])) {
            unported("une erreur des passes avec un module importé hors de la bibliothèque")
        }
        n = err_module_path(ERR_LIB[0..ERR_LIB_LEN], name, buf[..])
        if (ERR_LIB_LEN == 0 || n == 0 || !err_exists(buf[0..n])) {
            unported("une erreur des passes avec un module importé introuvable")
        }
    }
}

// les cellules d'un texte UTF-8 (un caractère : une cellule)
fn cells(s: slice<u8>) -> u64 {
    var n: u64 = 0
    for (var j: u64 = 0; j < s.len; j += 1) {
        n += char_cells(s[j])
    }
    return n
}

// les cellules du caractère qui commence à l'octet c : 0 pour la suite d'un caractère (rich_check
// n'en laisse passer que d'une cellule)
fn char_cells(c: u8) -> u64 {
    if ((c & 0xC0) == 0x80) {
        return 0
    }
    return 1
}

// un caractère dont rich compte une cellule : ASCII, latin, grec, cyrillique, la ponctuation
// générale, les flèches, les opérateurs mathématiques, les traits et blocs ; les autres (chasse
// nulle ou double : rich.cells) ne sont pas encore comptés ici
fn rich_narrow(cp: u64) -> bool {
    if (cp < 0x80) {
        return cp >= 0x20
    }
    if (cp >= 0xA0 && cp < 0x300) {
        return 1
    }
    if (cp >= 0x370 && cp < 0x483) {
        return 1
    }
    if (cp >= 0x2010 && cp < 0x2028) {
        return 1
    }
    if (cp >= 0x2030 && cp < 0x2060) {
        return 1
    }
    if (cp >= 0x2190 && cp < 0x231A) {
        return 1
    }
    if (cp >= 0x2500 && cp < 0x25FD) {
        return 1
    }
    return 0
}

// chaque caractère du texte tient une cellule pour rich (rich_narrow), sinon un refus : Text.wrap
// compte les cellules, et ceux de chasse nulle ou double ne sont pas encore comptés ici
fn rich_check(s: slice<u8>) {
    var j: u64 = 0
    while (j < s.len) {
        var c: u8 = s[j]
        var len: u64 = 1
        var cp: u64 = u64(c)
        if (c >= 0xF0) {
            len = 4
            cp = u64(c & 0x07)
        } else if (c >= 0xE0) {
            len = 3
            cp = u64(c & 0x0F)
        } else if (c >= 0xC0) {
            len = 2
            cp = u64(c & 0x1F)
        }
        if (j + len > s.len) {
            unported("un diagnostic en UTF-8 invalide")
        }
        for (var k: u64 = 1; k < len; k += 1) {
            cp = (cp << 6) | u64(s[j + k] & 0x3F)
        }
        if (!rich_narrow(cp)) {
            unported("un diagnostic avec un caractère que rich compte autrement (chasse nulle ou double)")
        }
        j += len
    }
}

// une ligne de diagnostic coupée comme rich la coupe à 80 colonnes (Text.wrap, divide_line) : les
// mots qui ne tiennent plus passent à la ligne, un mot plus long que la ligne est replié
fn eprint_wrapped(s: slice<u8>) {
    rich_check(s)
    var width: u64 = 80
    var out: [u8; 4096]
    var n: u64 = 0
    var ls: u64 = 0                            // le début de la ligne en cours dans out
    var offset: u64 = 0
    var j: u64 = 0
    while (j < s.len && n < 3900) {
        var a: u64 = j                         // un mot : ses caractères, puis ses espaces
        while (j < s.len && s[j] != ' ') {
            j += 1
        }
        var b: u64 = j
        while (j < s.len && s[j] == ' ') {
            j += 1
        }
        var wl: u64 = cells(s[a..b])
        if (offset <= width && width - offset >= wl) {
            offset += cells(s[a..j])
            for (var x: u64 = a; x < j; x += 1) {
                out[n] = s[x]
                n += 1
            }
        } else if (wl > width) {
            var q: u64 = a                     // replié : des morceaux de 80 cellules
            while (q < j) {
                var r: u64 = q
                var got: u64 = 0
                while (r < j) {                // rich chop_cells : le caractère qui ne tient plus passe
                    var cw: u64 = char_cells(s[r])
                    if (got + cw > width) {
                        break
                    }
                    got += cw
                    r += 1
                    while (r < j && (s[r] & 0xC0) == 0x80) {
                        r += 1
                    }
                }
                if (q > 0) {
                    n = line_end(out[0..n], ls, width)
                    out[n] = '\n'
                    n += 1
                    ls = n
                }
                for (var x: u64 = q; x < r; x += 1) {
                    out[n] = s[x]
                    n += 1
                }
                offset = cells(s[q..r])
                q = r
            }
        } else {
            n = line_end(out[0..n], ls, width)
            out[n] = '\n'
            n += 1
            ls = n
            offset = cells(s[a..j])
            for (var x: u64 = a; x < j; x += 1) {
                out[n] = s[x]
                n += 1
            }
        }
    }
    n = line_end(out[0..n], ls, width)
    out[n] = '\n'
    n += 1
    eprint(out[0..n])
}

// rich, Text.rstrip_end(width) : les espaces de la fin ôtés seulement au-delà de width cellules
fn line_end(out: slice<u8>, ls: u64, width: u64) -> u64 {
    var n: u64 = out.len
    while (n > ls && out[n - 1] == ' ' && cells(out[ls..n]) > width) {
        n -= 1
    }
    return n
}


// une erreur du transformeur de parser.py, au lexème at : FICHIER:L:C: erreur: 'nom<reste>
fn refuse(p: ptr<P>, at: u64, name: u64, rest: slice<u8>) {
    var tk: slice<u64> = p[0].tk
    var w: Writer
    err_writer(&w)
    err_head(&w, p, tk[at * 5 + 3], tk[at * 5 + 4])
    write_byte(&w, '\'')
    write_str(&w, text_of(p, name))
    write_str(&w, rest)
    err_end(&w)
}

// une erreur du transformeur à la ligne ln, colonne 1 : FICHIER:L:1: erreur: msg
fn refuse_line(p: ptr<P>, ln: u64, msg: slice<u8>) {
    var w: Writer
    err_writer(&w)
    err_head(&w, p, ln, 1)
    write_str(&w, msg)
    err_end(&w)
}

// une erreur d'une passe que Python rend en ParseError (defer.py, nulls.py) : FICHIER:L:1: erreur: msg,
// après celles des modules importés (err_expand_gate)
fn refuse_pass_line(p: ptr<P>, ln: u64, msg: slice<u8>) {
    err_expand_gate(p)
    refuse_line(p, ln, msg)
}

// une erreur du transformeur au lexème at : FICHIER:L:C: erreur: msg (meta.line, meta.column)
fn refuse_at(p: ptr<P>, at: u64, msg: slice<u8>) {
    var tk: slice<u64> = p[0].tk
    var w: Writer
    err_writer(&w)
    err_head(&w, p, tk[at * 5 + 3], tk[at * 5 + 4])
    write_str(&w, msg)
    err_end(&w)
}

// les mots-clés de la grammaire, ceux de parser.reserved_words() (test_bootstrap_parse.py)
fn reserved(s: slice<u8>) -> bool {
    var words: slice<u8> = "align as assert assume async await barrier before bounds break check comptime const continue copy defer distinct do else enum extern fn for frozen gen global goto guarded_by if impl import in in_register inline interface labels layout local lock lock_order lower match mut noalias noinline on overflow parallel per ptr publishes return schedule scope shared signed spawn sstack stack struct target test tls type type_of uarch union unroll unsafe until var while yield"
    var k: u64 = 0
    while (k < words.len) {
        var end: u64 = k
        while (end < words.len && words[end] != ' ') {
            end += 1
        }
        if (end - k == s.len) {
            var j: u64 = 0
            while (j < s.len && words[k + j] == s[j]) {
                j += 1
            }
            if (j == s.len) {
                return 1
            }
        }
        k = end + 1
    }
    return 0
}

fn is_space(c: u8) -> bool {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == 11 || c == 12
}

// repr() de Python : 'texte', ou "texte" s'il contient ' sans "
fn quoted_repr(w: ptr<Writer>, s: slice<u8>) {
    var single: u64 = 0
    var double: u64 = 0
    var k: u64 = 0
    while (k < s.len) {
        if (s[k] == '\'') {
            single = 1
        }
        if (s[k] == '"') {
            double = 1
        }
        k += 1
    }
    var q: u8 = '\''
    if (single == 1 && double == 0) {
        q = '"'
    }
    write_byte(w, q)
    k = 0
    while (k < s.len) {
        var c: u8 = s[k]
        k += 1
        if (c == '\\' || c == q) {
            write_byte(w, '\\')
            write_byte(w, c)
        } else if (c == '\n') {
            write_str(w, "\\n")
        } else if (c == '\r') {
            write_str(w, "\\r")
        } else if (c == '\t') {
            write_str(w, "\\t")
        } else if (c < 32 || c == 127) {
            write_str(w, "\\x")
            var digits: slice<u8> = "0123456789abcdef"
            write_byte(w, digits[u64(c) >> 4])
            write_byte(w, digits[u64(c) & 15])
        } else {
            write_byte(w, c)
        }
    }
    write_byte(w, q)
}

// une forme que Python lit et que parser.cl ne lit pas encore (#971) : un refus (code 3), pas une
// erreur de syntaxe, sinon un programme juste serait rapporté faux
global UNPORTED: u64 = 0                  // ir.cl : une forme lue ici que ses passes ne portent pas encore (#971), son code
global DISTINCTS: u64 = 0                 // type Meters = distinct f32 : des N_PAIR (nom, base), NIL
const MORE_KEY = 4611686018427387904      // 1 << 62 : la clé de p.extra pour le reste d'un nœud (pin, align, copy, assume)

fn put_more(p: ptr<P>, id: u64, v: u64) {
    put_extra(p, id + MORE_KEY, v)
}

fn more_of(p: ptr<P>, id: u64) -> u64 {
    return extra_of(p, id + MORE_KEY)
}

fn unported(what: slice<u8>) {
    eprint("ir : ")
    eprint(what)
    eprint(" (pas encore)\n")
    sys_exit_group(3)
}

// le lexème où la syntaxe s'arrête : une forme pas encore portée ? i: index<0..64> check,
// p: ptr<S> layout(soa), size_of(S) dans une const ; une taille de tableau calculée : dans kind_text
fn refuse_unported(p: ptr<P>) {
    var k: u64 = p[0].at
    if (k == 0 || kind_at(p, k) != T_NAME) {
        return
    }
    var after_kind: u64 = 0                   // après un type : u64, ptr<f32>, [u8; 4]
    if (kind_at(p, k - 1) == T_NAME || is_at(p, k - 1, ">") || is_at(p, k - 1, "]")) {
        after_kind = 1
    }
    if (after_kind == 1 && is(p, "check")) {
        unported("un paramètre check")
    }
    if (after_kind == 1 && is(p, "layout")) {
        unported("un paramètre layout(...)")
    }
    if (is(p, "size_of")) {
        unported("size_of dans une constante")
    }
}

global FAIL_LINE: [u8; 4096]              // one_line_unsafe : la ligne telle que lark la lit
global FAIL_SHIFTED: u64 = 0              // et ce que l'erreur recule : 9 (unsafe { ) ou 11 (après } )

fn is_re_space(c: u8) -> bool {           // \s de re, en ASCII
    return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == 11 || c == 12
}

// parser._unsafe_lines sur la ligne qui commence à ls (_ONE_LINE : ^(\s*)unsafe \{ (.+?) \}(\s*(?://.*)?)$,
// le milieu pas fini par {) : sa longueur récrite dans FAIL_LINE et FAIL_SHIFTED pour l'octet pos de
// l'erreur ; 0 si la ligne reste telle quelle. Une erreur sur unsafe { ou sur } : lark ne les voit pas, un refus
fn one_line_unsafe(src: slice<u8>, ls: u64, pos: u64) -> u64 {
    var le: u64 = ls
    while (le < src.len && src[le] != '\n') {
        le += 1
    }
    var g: u64 = ls
    while (g < le && is_re_space(src[g])) {
        g += 1
    }
    var head: slice<u8> = "unsafe { "
    if (g + head.len > le) {
        return 0
    }
    for (var h: u64 = 0; h < head.len; h += 1) {
        if (src[g + h] != head[h]) {
            return 0
        }
    }
    var g2: u64 = g + head.len
    var e: u64 = g2 + 1                        // (.+?) : le plus court milieu qui laisse le reste valide
    var found: u64 = 0
    while (found == 0 && e + 2 <= le) {
        if (src[e] == ' ' && src[e + 1] == '}') {
            var r: u64 = e + 2
            while (r < le && is_re_space(src[r])) {
                r += 1
            }
            if (r == le || (r + 2 <= le && src[r] == '/' && src[r + 1] == '/')) {
                found = 1
            }
        }
        if (found == 0) {
            e += 1
        }
    }
    if (found == 0 || src[e - 1] == '{') {
        return 0
    }
    if (pos < g2 || (pos >= e && pos < e + 2)) {
        unported("une erreur de syntaxe sur le unsafe { } d'une ligne (lark lit la ligne sans)")
    }
    if (le - ls >= 4096) {
        unported("une ligne de plus de 4096 octets (son erreur)")
    }
    FAIL_SHIFTED = head.len
    if (pos >= e + 2) {
        FAIL_SHIFTED = head.len + 2
    }
    var n: u64 = 0
    for (var j: u64 = ls; j < le; j += 1) {
        if ((j >= g && j < g2) || j == e || j == e + 1) {
            continue
        }
        FAIL_LINE[n] = src[j]
        n += 1
    }
    return n
}

// l'erreur de lark sur le lexème courant : FICHIER:L:C: erreur: syntaxe invalide près de
// 'avant après\n   ^', quarante caractères de chaque côté sur sa ligne (get_context), sans les
// blancs des bords ; T_END prend la place du lexème d'avant, comme le $END de lark
global FAIL_SHIFT: u64 = 0                // fail : l'erreur tant d'octets après le début du lexème (4.5 : au point)

fn fail(p: ptr<P>) {
    refuse_unported(p)
    var tk: slice<u64> = p[0].tk
    var src: slice<u8> = p[0].src
    var i: u64 = p[0].at * 5
    if (tk[i] == T_END && i > 0) {
        i -= 5
    }
    var at_pos: u64 = tk[i + 1] + FAIL_SHIFT
    var shift: u64 = 0                // parser._unsafe_lines : lark lit la ligne sans son unsafe { }
    var full: slice<u8> = src
    var pos: u64 = at_pos
    var ls: u64 = at_pos
    while (ls > 0 && src[ls - 1] != '\n') {
        ls -= 1
    }
    var nl: u64 = one_line_unsafe(src, ls, at_pos)
    if (nl != 0) {
        shift = FAIL_SHIFTED
        src = FAIL_LINE[0..nl]
        pos = at_pos - ls - shift
    }
    var start: u64 = pos              // quarante caractères avant, sur la ligne
    var n: u64 = 0
    while (start > 0 && n < 40 && src[start - 1] != '\n') {
        start -= 1
        if ((src[start] & 0xC0) != 0x80) {
            n += 1
        }
    }
    var end: u64 = pos
    n = 0
    while (end < src.len && src[end] != '\n' && (n < 40 || (src[end] & 0xC0) == 0x80)) {
        if ((src[end] & 0xC0) != 0x80) {
            n += 1
        }
        end += 1
    }
    var col: u64 = 0                  // len(avant.expandtabs())
    var k: u64 = start
    while (k < pos) {
        if (src[k] == '\t') {
            col += 8 - col % 8
        } else if ((src[k] & 0xC0) != 0x80) {
            col += 1
        }
        k += 1
    }
    var msg: Vec<u8>
    vec_init(u8, &msg)
    var h: ptr<Heap> = &p[0].heap
    k = start
    while (k < end) {
        vec_push_or_exit(u8, &msg, h, src[k])
        k += 1
    }
    vec_push_or_exit(u8, &msg, h, '\n')
    k = 0
    while (k < col) {
        vec_push_or_exit(u8, &msg, h, ' ')
        k += 1
    }
    vec_push_or_exit(u8, &msg, h, '^')
    var m: slice<u8> = vec_slice(u8, &msg)
    var a: u64 = 0
    var b: u64 = m.len
    while (a < b && is_space(m[a])) {
        a += 1
    }
    src = full
    pos = at_pos
    var tok: slice<u8> = src[pos..tk[i + 2]]  // le mot du lexème, ou le nom qui commence là
    var t0: u64 = 0
    var t1: u64 = tok.len
    while (t0 < t1 && is_space(tok[t0])) {
        t0 += 1
    }
    while (t1 > t0 && is_space(tok[t1 - 1])) {
        t1 -= 1
    }
    var word: slice<u8> = tok[t0..t1]
    if (word.len == 0) {
        var e: u64 = pos
        if (e < src.len && is_alpha(src[e])) {
            while (e < src.len && (is_alpha(src[e]) || is_digit(src[e]))) {
                e += 1
            }
        }
        word = src[pos..e]
    }
    var w: Writer
    err_writer(&w)
    err_head(&w, p, tk[i + 3], tk[i + 4] + FAIL_SHIFT - shift)
    write_str(&w, "syntaxe invalide près de ")
    quoted_repr(&w, m[a..b])
    var after: u64 = pos + word.len
    if (reserved(word) && (after >= src.len || src[after] != '<')) {             // ptr<u8> est un seul lexème pour lark : pas un mot réservé
        write_str(&w, " : '")
        write_str(&w, word)
        write_str(&w, "' est un mot réservé, choisis un autre nom")
    }
    err_close(&w)
}

// --- lexèmes -----------------------------------------------------------------------------------

fn kind_at(p: ptr<P>, k: u64) -> u64 {
    var tk: slice<u64> = p[0].tk
    return tk[k * 5]
}

fn kind(p: ptr<P>) -> u64 {
    return kind_at(p, p[0].at)
}

fn line(p: ptr<P>) -> u64 {
    var tk: slice<u64> = p[0].tk
    return tk[p[0].at * 5 + 3]
}

fn get_line(p: ptr<P>, k: u64) -> u64 {
    var tk: slice<u64> = p[0].tk
    return tk[k * 5 + 3]
}

fn start_of(p: ptr<P>, k: u64) -> u64 {
    var tk: slice<u64> = p[0].tk
    return tk[k * 5 + 1]
}

fn end_of(p: ptr<P>, k: u64) -> u64 {
    var tk: slice<u64> = p[0].tk
    return tk[k * 5 + 2]
}

// le lexème k s'écrit-il word ?
fn is_at(p: ptr<P>, k: u64, word: slice<u8>) -> bool {
    var tk: slice<u64> = p[0].tk
    var kd: u64 = tk[k * 5]
    if (kd != T_NAME && kd != T_OP) {
        return 0
    }
    var a: u64 = tk[k * 5 + 1]
    var b: u64 = tk[k * 5 + 2]
    if (b - a != word.len) {
        return 0
    }
    var s: slice<u8> = p[0].src
    for (var j: u64 = 0; j < word.len; j += 1) {
        if (s[a + j] != word[j]) {
            return 0
        }
    }
    return 1
}

fn is(p: ptr<P>, word: slice<u8>) -> bool {
    return is_at(p, p[0].at, word)
}

// le lexème k touche-t-il le suivant (sans blanc) ?
fn glued(p: ptr<P>, k: u64) -> bool {
    return end_of(p, k) == start_of(p, k + 1)
}

fn next(p: ptr<P>) {
    if (kind(p) != T_END) {
        p[0].at += 1
    }
}

fn expect(p: ptr<P>, word: slice<u8>) {
    if (!is(p, word)) {
        fail(p)
    }
    next(p)
}

fn accept(p: ptr<P>, word: slice<u8>) -> bool {
    if (is(p, word)) {
        next(p)
        return 1
    }
    return 0
}

fn end_line(p: ptr<P>) {
    if (kind(p) != T_NL && kind(p) != T_END) {
        fail(p)
    }
    next(p)
}

// --- textes ------------------------------------------------------------------------------------

fn text_ref(start: u64, len: u64) -> u64 {
    return (start << 24) | len
}

fn text_of(p: ptr<P>, r: u64) -> slice<u8> {
    var t: slice<u8> = vec_slice(u8, &p[0].text)
    var start: u64 = r >> 24
    var len: u64 = r & 0xFFFFFF
    return t[start..start + len]
}

fn put_byte(p: ptr<P>, c: u8) {
    vec_push_or_exit(u8, &p[0].text, &p[0].heap, c)
}

fn put_str(p: ptr<P>, s: slice<u8>) {
    for (var j: u64 = 0; j < s.len; j += 1) {
        put_byte(p, s[j])
    }
}

// un texte de l'arène recopié au bout : relu à chaque octet, l'arène peut grandir (et bouger)
fn put_ref(p: ptr<P>, r: u64) {
    var start: u64 = r >> 24
    var len: u64 = r & 0xFFFFFF
    for (var j: u64 = 0; j < len; j += 1) {
        var t: slice<u8> = vec_slice(u8, &p[0].text)
        put_byte(p, t[start + j])
    }
}

fn mark(p: ptr<P>) -> u64 {
    return p[0].text.len
}

fn since(p: ptr<P>, m: u64) -> u64 {
    return text_ref(m, p[0].text.len - m)
}

// le texte des lexèmes from..to (to exclu), tel qu'écrit
fn source_ref(p: ptr<P>, from: u64, to: u64) -> u64 {
    var m: u64 = mark(p)
    var s: slice<u8> = p[0].src
    var a: u64 = start_of(p, from)
    var b: u64 = end_of(p, to - 1)
    put_str(p, s[a..b])
    return since(p, m)
}

fn same_text(p: ptr<P>, a: u64, b: u64) -> bool {
    if ((a & 0xFFFFFF) != (b & 0xFFFFFF)) {    // les longueurs d'abord, sans lire les textes (#946)
        return 0
    }
    var x: slice<u8> = text_of(p, a)
    var y: slice<u8> = text_of(p, b)
    if (x.len != y.len) {
        return 0
    }
    for (var j: u64 = 0; j < x.len; j += 1) {
        if (x[j] != y[j]) {
            return 0
        }
    }
    return 1
}

fn word_ref(p: ptr<P>, s: slice<u8>) -> u64 {
    var m: u64 = mark(p)
    put_str(p, s)
    return since(p, m)
}

// --- nœuds -------------------------------------------------------------------------------------

fn node(p: ptr<P>, kd: u64, ln: u64, a: u64, b: u64, c: u64, d: u64, e: u64) -> u64 {
    var id: u64 = p[0].nodes.len / NW
    vec_push_or_exit(u64, &p[0].nodes, &p[0].heap, kd)
    vec_push_or_exit(u64, &p[0].nodes, &p[0].heap, ln)
    vec_push_or_exit(u64, &p[0].nodes, &p[0].heap, a)
    vec_push_or_exit(u64, &p[0].nodes, &p[0].heap, b)
    vec_push_or_exit(u64, &p[0].nodes, &p[0].heap, c)
    vec_push_or_exit(u64, &p[0].nodes, &p[0].heap, d)
    vec_push_or_exit(u64, &p[0].nodes, &p[0].heap, e)
    vec_push_or_exit(u64, &p[0].nodes, &p[0].heap, NIL)
    return id
}

fn get(p: ptr<P>, id: u64, field: u64) -> u64 {
    var n: slice<u64> = vec_slice(u64, &p[0].nodes)
    return n[id * NW + field]
}

fn set(p: ptr<P>, id: u64, field: u64, v: u64) {
    var n: slice<u64> = vec_slice(u64, &p[0].nodes)
    n[id * NW + field] = v
}

// le dernier nœud de la liste qui commence à head (NIL : vide)
fn last_of(p: ptr<P>, head: u64) -> u64 {
    var k: u64 = head
    while (k != NIL && get(p, k, 7) != NIL) {
        k = get(p, k, 7)
    }
    return k
}

// head suivi de x (x peut être une liste) : la nouvelle tête
fn append(p: ptr<P>, head: u64, x: u64) -> u64 {
    if (head == NIL) {
        return x
    }
    set(p, last_of(p, head), 7, x)
    return head
}

// --- une variable par bloc ---------------------------------------------------------------------

fn open_block(p: ptr<P>) {
    vec_push_or_exit(u64, &p[0].visible, &p[0].heap, NONE)
    vec_push_or_exit(u64, &p[0].renamed, &p[0].heap, NONE)
    vec_push_or_exit(u64, &p[0].renamed, &p[0].heap, NONE)
}

fn close_block(p: ptr<P>) {
    var v: slice<u64> = vec_slice(u64, &p[0].visible)
    var k: u64 = v.len
    while (k > 0 && v[k - 1] != NONE) {
        k -= 1
    }
    vec_truncate(u64, &p[0].visible, k - 1)
    var r: slice<u64> = vec_slice(u64, &p[0].renamed)
    var j: u64 = r.len
    while (j > 0 && r[j - 1] != NONE) {
        j -= 2
    }
    vec_truncate(u64, &p[0].renamed, j - 2)
}

fn in_list(p: ptr<P>, xs: slice<u64>, name: u64) -> bool {
    for (var j: u64 = 0; j < xs.len; j += 1) {
        if (xs[j] != NONE && same_text(p, xs[j], name)) {
            return 1
        }
    }
    return 0
}

// le nom sous lequel name est connu ici
fn renamed(p: ptr<P>, name: u64) -> u64 {
    var r: slice<u64> = vec_slice(u64, &p[0].renamed)
    var j: u64 = r.len
    while (j >= 2) {
        j -= 2
        if (r[j] != NONE && same_text(p, r[j], name)) {
            return r[j + 1]
        }
    }
    return name
}

// une déclaration de name dans le bloc courant : le nom qu'elle prend (k, ou k__2 si k est pris
// ailleurs dans la fonction et n'est plus visible)
fn declare(p: ptr<P>, name: u64) -> u64 {
    var taken: slice<u64> = vec_slice(u64, &p[0].taken)
    var visible: slice<u64> = vec_slice(u64, &p[0].visible)
    var seen: bool = in_list(p, visible, name)
    var made: u64 = name
    if (in_list(p, taken, name) && !seen) {
        var k: u64 = 2
        var found: bool = 1
        while (found) {
            var m: u64 = mark(p)
            put_ref(p, name)
            put_str(p, "__")
            put_number(p, k)
            made = since(p, m)
            found = in_list(p, taken, made)
            k += 1
        }
        vec_push_or_exit(u64, &p[0].renamed, &p[0].heap, name)
        vec_push_or_exit(u64, &p[0].renamed, &p[0].heap, made)
    } else {
        if (seen) {
            made = renamed(p, name)
        }
    }
    vec_push_or_exit(u64, &p[0].taken, &p[0].heap, made)
    vec_push_or_exit(u64, &p[0].visible, &p[0].heap, name)
    return made
}

fn put_number(p: ptr<P>, x: u64) {
    var digits: [u8; 20]
    var n: u64 = 0
    while (n == 0 || x != 0) {
        digits[n] = u8(x % 10) + '0'
        x = x / 10
        n += 1
    }
    while (n > 0) {
        n -= 1
        put_byte(p, digits[n])
    }
}

// --- types -------------------------------------------------------------------------------------

// un nom pointé, tel qu'écrit : std.io, s.len, Op.Add (les lexèmes collés)
fn dotted(p: ptr<P>) -> u64 {
    if (kind(p) != T_NAME) {
        fail(p)
    }
    var from: u64 = p[0].at
    next(p)
    while ((is(p, ".") || is(p, "#")) && glued(p, p[0].at - 1) && glued(p, p[0].at) && (kind_at(p, p[0].at + 1) == T_NAME || kind_at(p, p[0].at + 1) == T_INT)) {
        next(p)                                // a.b, acc#r#0 (les noms d'un comptime for)
        next(p)
    }
    return source_ref(p, from, p[0].at)
}

// un type : u64, ptr<ptr<u8>>, slice<u8>, Vec<u64>, [u8; 64], (u64, u64) après -> ; son texte
// comme le parser Python l'écrit
// Chan<u64, 1024, 1> : un type ou un entier
fn kind_arg(p: ptr<P>) {
    if (kind(p) == T_INT) {
        put_number(p, int_value(p))
        next(p)
        return
    }
    kind_text(p)
    if (is(p, "in") && kind_at(p, p[0].at + 1) == T_NAME) {  // ptr<T in sstack> : la région
        next(p)
        put_str(p, " in ")
        dotted(p)
    }
}

fn kind_text(p: ptr<P>) {
    if (accept(p, "fn")) {                     // fn(u64) -> u64 : écrit fn(u64)->u64
        expect(p, "(")
        put_str(p, "fn(")
        if (!is(p, ")")) {
            kind_text(p)
            while (accept(p, ",")) {
                put_byte(p, ',')
                kind_text(p)
            }
        }
        expect(p, ")")
        put_byte(p, ')')
        if (accept(p, "->")) {
            put_str(p, "->")
            kind_text(p)
        }
        return
    }
    if (accept(p, "[")) {
        kind_text(p)
        expect(p, ";")
        put_str(p, "; ")
        if (kind(p) == T_INT) {
            put_number(p, int_value(p))
            next(p)
        } else {
            dotted(p)                          // écrit à la suite
        }
        if (is(p, "*") || is(p, "+") || is(p, "-") || is(p, "/") || is(p, "<<") || is(p, ">>")) {
            unported("une taille de tableau calculée")   // [u64; M_N * 2] : str(expr) de Python, pas encore
        }
        expect(p, "]")
        put_str(p, "]")
        return
    }
    if (accept(p, "?")) {                      // ?ptr<Node> : peut valoir 0
        put_byte(p, '?')
    }
    var ln: u64 = line(p)
    var m: u64 = mark(p)
    dotted(p)                                  // écrit à la suite
    var base: u64 = since(p, m)
    if (accept(p, "<")) {
        put_byte(p, '<')
        kind_arg(p)
        while (accept(p, ",")) {
            put_str(p, ", ")
            kind_arg(p)
        }
        expect(p, ">")
        put_byte(p, '>')
        var b: slice<u8> = text_of(p, base)    // Vec<u64> : un usage de générique, après ceux qu'il contient
        if (!word_is(b, "ptr") && !word_is(b, "slice") && !word_is(b, "own") && !word_is(b, "ref") && !word_is(b, "rc")) {
            p[0].generics = append(p, p[0].generics, node(p, N_PAIR, 0, base, ln, 0, 0, 0))
        }
    }
}

fn parse_kind(p: ptr<P>) -> u64 {
    var m: u64 = mark(p)
    if (is(p, "[")) {
        put_byte(p, '[')
    }
    kind_text(p)
    return since(p, m)
}

// --- littéraux ---------------------------------------------------------------------------------

fn hex_digit(c: u8) -> u64 {
    if (c >= '0' && c <= '9') {
        return u64(c) - 48
    }
    if (c >= 'a' && c <= 'f') {
        return u64(c) - 87
    }
    return u64(c) - 55
}

fn escaped(c: u8) -> u64 {
    if (c == 'n') {
        return 10
    }
    if (c == 't') {
        return 9
    }
    if (c == 'r') {
        return 13
    }
    if (c == '0') {
        return 0
    }
    return u64(c)
}

// la valeur du lexème INT courant : 0x1F, 42, 'a', '\n', '\x41'
fn int_value(p: ptr<P>) -> u64 {
    var s: slice<u8> = p[0].src
    var a: u64 = start_of(p, p[0].at)
    var b: u64 = end_of(p, p[0].at)
    var v: u64 = 0
    if (s[a] == '\'') {
        if (s[a + 1] != '\\') {
            return u64(s[a + 1])
        }
        if (s[a + 2] == 'x') {
            return hex_digit(s[a + 3]) * 16 + hex_digit(s[a + 4])
        }
        return escaped(s[a + 2])
    }
    if (b - a > 2 && s[a + 1] == 'x') {
        for (var j: u64 = a + 2; j < b; j += 1) {
            v = v * 16 + hex_digit(s[j])
        }
        return v
    }
    for (var j: u64 = a; j < b; j += 1) {
        v = v * 10 + u64(s[j]) - 48
    }
    return v
}

// le texte d'une chaîne, ses échappements remplacés (\xHH au-delà de 127 : le caractère U+00HH)
fn string_ref(p: ptr<P>) -> u64 {
    var s: slice<u8> = p[0].src
    var a: u64 = start_of(p, p[0].at) + 1
    var b: u64 = end_of(p, p[0].at) - 1
    var m: u64 = mark(p)
    var j: u64 = a
    while (j < b) {
        var c: u8 = s[j]
        if (c != '\\') {
            put_byte(p, c)
            j += 1
            continue
        }
        var e: u8 = s[j + 1]
        if (e == 'x') {
            var v: u64 = hex_digit(s[j + 2]) * 16 + hex_digit(s[j + 3])
            if (v < 128) {
                put_byte(p, u8(v))
            } else {
                put_byte(p, u8(192 | (v >> 6)))
                put_byte(p, u8(128 | (v & 63)))
            }
            j += 4
        } else {
            put_byte(p, u8(escaped(e)))
            j += 2
        }
    }
    return since(p, m)
}

// --- expressions -------------------------------------------------------------------------------

fn is_conversion(p: ptr<P>, name: u64) -> bool {
    var t: slice<u8> = text_of(p, name)
    var words: [u64; 1]
    return word_is(t, "u8") || word_is(t, "u16") || word_is(t, "u32") || word_is(t, "u64") || word_is(t, "i8") || word_is(t, "i16") || word_is(t, "i32") || word_is(t, "i64") || word_is(t, "bool") || word_is(t, "f32") || word_is(t, "f64")
}

fn word_is(t: slice<u8>, w: slice<u8>) -> bool {
    if (t.len != w.len) {
        return 0
    }
    for (var j: u64 = 0; j < t.len; j += 1) {
        if (t[j] != w[j]) {
            return 0
        }
    }
    return 1
}

// f(a, b) : les arguments, le lexème courant après "("
fn arguments(p: ptr<P>) -> u64 {
    var head: u64 = NIL
    if (accept(p, ")")) {
        return NIL
    }
    head = append(p, head, argument(p))
    while (accept(p, ",")) {
        head = append(p, head, argument(p))
    }
    expect(p, ")")
    return head
}

// un argument : une expression, ou une comparaison (select(x < lim, x, lim))
fn argument(p: ptr<P>) -> u64 {
    if (is(p, "|")) {                          // |x, y| x < y : une closure, seulement en argument
        var cln: u64 = line(p)
        next(p)
        var names: u64 = NIL
        while (1 == 1) {
            names = append(p, names, node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0))
            if (!accept(p, ",")) {
                break
            }
        }
        expect(p, "|")
        var caps: u64 = NIL
        if (is(p, "[") && kind_at(p, p[0].at + 1) == T_NAME && (is_at(p, p[0].at + 2, "]") || is_at(p, p[0].at + 2, ","))) {
            next(p)                            // [k, m] : copiées
            while (1 == 1) {
                caps = append(p, caps, node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0))
                if (!accept(p, ",")) {
                    break
                }
            }
            expect(p, "]")
        }
        var cbody: u64 = argument(p)
        return node(p, N_CLOSURE, cln, 0, 0, names, cbody, caps)
    }
    var gt: u64 = generic_type(p)
    if (gt != NIL) {
        return gt
    }
    var e: u64 = expr(p)
    if (cmp_op(p)) {
        var op: u64 = source_ref(p, p[0].at, p[0].at + 1)
        next(p)
        return node(p, N_BINOP, 0, op, 0, e, expr(p), 0)
    }
    return e
}

// a < b && c <= d : ses comparaisons, une liste (refine.conjuncts)
fn conjuncts(p: ptr<P>, c: u64) -> u64 {
    if (get(p, c, 0) == N_BOOLOP) {
        var op: slice<u8> = text_of(p, get(p, c, 2))
        if (!word_is(op, "&&")) {
            fail(p)
        }
        return append(p, conjuncts(p, get(p, c, 4)), conjuncts(p, get(p, c, 5)))
    }
    if (get(p, c, 0) != N_COND) {
        fail(p)
    }
    set(p, c, 7, NIL)
    return c
}

fn name_char(c: u8) -> bool {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_'
}

fn type_char(c: u8) -> bool {
    return name_char(c) || c == '<' || c == '>'
}

// Vec<u64>, MapSlot<K, V> seul en argument, devant , ou ) (GENERIC_TYPE) : un Name, ses génériques notés
fn generic_type(p: ptr<P>) -> u64 {
    if (kind(p) != T_NAME || !is_at(p, p[0].at + 1, "<") || !glued(p, p[0].at)) {
        return NIL
    }
    var s: slice<u8> = p[0].src
    var j: u64 = start_of(p, p[0].at + 1) + 1
    var end: u64 = 0                           // après le dernier > suivi de , ou )
    while (j < s.len) {
        var c: u8 = s[j]
        var ok: bool = type_char(c)
        if (!ok && c == ',' && j + 2 < s.len && s[j + 1] == ' ') {
            j += 2
            continue
        }
        if (!ok) {
            break
        }
        if (c == '>' && j + 1 < s.len && (s[j + 1] == ',' || s[j + 1] == ')')) {
            end = j + 1
        }
        j += 1
    }
    if (end == 0) {
        return NIL
    }
    var from: u64 = p[0].at
    while (end_of(p, p[0].at) <= end && kind(p) != T_END) {
        next(p)
    }
    var r: u64 = source_ref(p, from, p[0].at)
    var t: slice<u8> = text_of(p, r)
    var k: u64 = 0                             // les noms suivis de < : des usages de générique (_uses_in)
    while (k < t.len) {
        var b: u64 = k
        while (k < t.len && name_char(t[k])) {
            k += 1
        }
        if (k > b && k < t.len && t[k] == '<') {
            var base: slice<u8> = t[b..k]
            if (!word_is(base, "ptr") && !word_is(base, "slice") && !word_is(base, "own") && !word_is(base, "ref")) {
                p[0].generics = append(p, p[0].generics, node(p, N_PAIR, 0, text_ref((r >> 24) + b, k - b), line(p), 0, 0, 0))
            }
        }
        if (k == b) {
            k += 1
        }
    }
    return node(p, N_NAME, 0, r, 0, 0, 0, 0)
}

fn is_comparison_text(t: slice<u8>) -> bool {
    return word_is(t, "==") || word_is(t, "!=") || word_is(t, "<") || word_is(t, "<=") || word_is(t, ">") || word_is(t, ">=")
}

fn count(p: ptr<P>, head: u64) -> u64 {
    var n: u64 = 0
    var k: u64 = head
    while (k != NIL) {
        n += 1
        k = get(p, k, 7)
    }
    return n
}

fn call(p: ptr<P>, name: u64) -> u64 {
    var at: u64 = p[0].at - 2                  // le nom, un seul lexème pour une conversion
    var args: u64 = arguments(p)
    if (is_conversion(p, name)) {
        if (count(p, args) != 1) {             // l'erreur du transformeur (parser.py, call)
            refuse(p, at, name, "(x)' prend un argument (conversion)")
        }
        return node(p, N_CONVERT, 0, name, 0, args, 0, 0)
    }
    var t: slice<u8> = text_of(p, name)
    var n: u64 = count(p, args)
    if (n == 3 && word_is(t, "select")) {      // select(c, x, y) : BinOp(select, c, BinOp(pick, x, y))
        var test: u64 = args
        var x: u64 = get(p, args, 7)
        set(p, test, 7, NIL)
        var y: u64 = get(p, x, 7)
        set(p, x, 7, NIL)
        var tt: slice<u8> = ""
        if (get(p, test, 0) == N_BINOP) {
            tt = text_of(p, get(p, test, 2))
        }
        if (!is_comparison_text(tt)) {
            test = node(p, N_BINOP, 0, word_ref(p, "!="), 0, test, imm(p, 0), 0)
        }
        var pick: u64 = node(p, N_BINOP, 0, word_ref(p, "pick"), 0, x, y, 0)
        return node(p, N_BINOP, 0, name, 0, test, pick, 0)
    }
    if (n == 2 && word_is(t, "masked") && (get(p, args, 0) == N_INDEX || get(p, args, 0) == N_CHAINED)) {
        var mk: u64 = get(p, args, 7)          // masked(a[i], on) : on, une variable
        if (get(p, mk, 0) != N_NAME) {
            fail(p)
        }
        set(p, args, 7, NIL)
        return node(p, N_MASKED, 0, get(p, mk, 2), 0, args, 0, 0)
    }
    if (n == 3 && word_is(t, "fma")) {         // fma(a, b, c) : a * b + c, un arrondi (#631)
        var fb: u64 = get(p, args, 7)
        var fc: u64 = get(p, fb, 7)
        set(p, args, 7, NIL)
        set(p, fb, 7, NIL)
        var prod: u64 = node(p, N_BINOP, 0, word_ref(p, "*"), 0, args, fb, 0)
        return node(p, N_BINOP, 0, name, 0, prod, fc, 0)
    }
    if (is_builtin(t)) {                       // hsum(v), splat(x), popcount(x) : Call
        if (n != 1) {
            refuse(p, at, name, "' prend un argument")
        }
        return node(p, N_BUILTIN, 0, name, 0, args, 0, 0)
    }
    var arity: u64 = atomic_arity(t)
    if (arity != NONE) {                       // atomic_add(c[i], 1), atomic_load(c[0], acquire)
        var order: u64 = word_ref(p, "seq_cst")
        if (word_is(t, "rc_inc") || word_is(t, "rc_dec")) {
            order = word_ref(p, "local")
        }
        if (n == arity + 1) {
            var last: u64 = last_of(p, args)
            var lt: slice<u8> = ""
            if (get(p, last, 0) == N_NAME) {
                lt = text_of(p, get(p, last, 2))
            }
            if (is_order(lt)) {
                order = get(p, last, 2)
                if (n == 1) {
                    args = NIL
                } else {
                    var k: u64 = args
                    while (get(p, k, 7) != last) {
                        k = get(p, k, 7)
                    }
                    set(p, k, 7, NIL)
                }
                n -= 1
            }
        }
        if (n != arity) {
            fail(p)
        }
        return node(p, N_ATOMIC, 0, name, order, args, 0, 0)
    }
    if (n == 2 && (word_is(t, "max") || word_is(t, "min") || word_is(t, "mulhi") || word_is(t, "add_overflow") || word_is(t, "sub_overflow") || word_is(t, "mul_overflow"))) {
        var rhs: u64 = get(p, args, 7)
        set(p, args, 7, NIL)
        return node(p, N_BINOP, 0, name, 0, args, rhs, 0)
    }
    return node(p, N_FNCALL, 0, name, 0, args, 0, 0)
}

fn is_builtin(t: slice<u8>) -> bool {
    return word_is(t, "hsum") || word_is(t, "hmax") || word_is(t, "hmin") || word_is(t, "splat") || word_is(t, "popcount") || word_is(t, "mask") || word_is(t, "bitcast") || word_is(t, "ceil") || word_is(t, "floor") || word_is(t, "round") || word_is(t, "sqrt") || word_is(t, "trunc")
}

fn is_order(t: slice<u8>) -> bool {
    return word_is(t, "relaxed") || word_is(t, "acquire") || word_is(t, "release") || word_is(t, "seq_cst") || word_is(t, "consume") || word_is(t, "local") || word_is(t, "shared")
}

// le nombre d'arguments d'une opération atomique (s.ATOMICS), NONE pour un autre nom
fn atomic_arity(t: slice<u8>) -> u64 {
    if (word_is(t, "fence") || word_is(t, "pause")) {
        return 0
    }
    if (word_is(t, "atomic_load") || word_is(t, "rc_inc") || word_is(t, "rc_dec")) {
        return 1
    }
    if (word_is(t, "atomic_add") || word_is(t, "atomic_store") || word_is(t, "atomic_swap")) {
        return 2
    }
    if (word_is(t, "cas")) {
        return 3
    }
    return NONE
}

// un nom, et ce qui le suit collé : name[i], name[i].f, name[a..b], name(...)
fn is_mode(p: ptr<P>) -> bool {
    return is(p, "inline") || is(p, "noinline")
}

// inline f(a), noinline f(a) (CALL_MODE NAME "(" ...) : l'appel, son mode au champ 3 ; lark lit le
// mode dès qu'il le voit, puis veut un nom, puis ( (mode_call)
fn mode_call(p: ptr<P>) -> u64 {
    var at: u64 = p[0].at
    var mode: u64 = source_ref(p, at, at + 1)
    next(p)
    if (kind(p) != T_NAME) {
        fail(p)
    }
    var name: u64 = dotted(p)
    if (!is(p, "(")) {
        fail(p)
    }
    next(p)
    var c: u64 = call(p, name)
    if (get(p, c, 0) != N_FNCALL) {
        var m: u64 = mark(p)
        put_str(p, text_of(p, mode))
        put_byte(p, ' ')
        put_str(p, text_of(p, name))
        put_str(p, "(...) : pas une fonction du programme")
        var msg: slice<u8> = text_of(p, since(p, m))
        refuse_at(p, at, msg)
    }
    set(p, c, 3, mode)
    return c
}

// le mnémonique d'une instruction : le lexème courant, en minuscules
fn mnemonic_here(p: ptr<P>) -> u64 {
    var s: slice<u8> = text_of(p, source_ref(p, p[0].at, p[0].at + 1))
    var m: u64 = mark(p)
    for (var j: u64 = 0; j < s.len; j += 1) {
        var c: u8 = s[j]
        if (c >= 'A' && c <= 'Z') {
            c = c + 32
        }
        put_byte(p, c)
    }
    next(p)
    return since(p, m)
}

fn instr_operands(p: ptr<P>) -> u64 {
    var ops: u64 = NIL
    if (kind(p) != T_NL && !is(p, "}")) {
        while (1 == 1) {
            ops = append(p, ops, asm_operand(p))
            if (!accept(p, ",")) {
                break
            }
        }
    }
    return ops
}

// une instruction qui commence par inline / noinline : un appel (mode_call_stmt) si le nom est suivi
// de (, sinon une instruction (mode_instr), call seulement
fn mode_stmt(p: ptr<P>, ln: u64) -> u64 {
    var at: u64 = p[0].at
    if (kind_at(p, at + 1) == T_NAME && call_ahead_at(p, at + 1)) {
        var c: u64 = mode_call(p)
        if (is(p, "?") || (kind(p) == T_OP && !is(p, "}"))) {
            fail(p)
        }
        return node(p, N_CALLSTMT, ln, 0, 0, c, 0, 0)
    }
    var mode: u64 = source_ref(p, at, at + 1)
    next(p)
    if (kind(p) != T_NAME) {
        fail(p)
    }
    var written: u64 = source_ref(p, p[0].at, p[0].at + 1)
    var mnemonic: u64 = mnemonic_here(p)
    var ops: u64 = instr_operands(p)
    var mt: slice<u8> = text_of(p, mnemonic)
    if (!word_is(mt, "call")) {
        var m: u64 = mark(p)
        put_str(p, text_of(p, mode))
        put_byte(p, ' ')
        put_str(p, text_of(p, written))
        put_str(p, " : seulement devant un call (")
        put_str(p, text_of(p, mode))
        put_str(p, " call f)")
        var msg: slice<u8> = text_of(p, since(p, m))
        refuse_at(p, at, msg)
    }
    return node(p, N_INSTR, ln, mnemonic, mode, ops, 0, 0)
}

fn named(p: ptr<P>) -> u64 {
    if (is_mode(p)) {
        return mode_call(p)
    }
    var first: u64 = p[0].at
    var name: u64 = dotted(p)
    if (is(p, "[") && glued(p, p[0].at - 1)) {
        next(p)
        var base: u64 = renamed(p, name)
        var lo: u64 = NIL
        if (!is(p, "..")) {
            lo = expr(p)
        }
        if (accept(p, "..")) {
            var hi: u64 = NIL
            if (!is(p, "]")) {
                hi = expr(p)
            }
            expect(p, "]")
            return node(p, N_RANGE, 0, base, 0, lo, hi, 0)
        }
        expect(p, "]")
        var field: u64 = NONE
        if (is(p, ".") && glued(p, p[0].at - 1)) {
            next(p)
            field = dotted(p)
        }
        var e: u64 = node(p, N_INDEX, 0, base, field, lo, 0, 0)
        while (is(p, "[") && glued(p, p[0].at - 1)) {
            next(p)
            var j: u64 = expr(p)
            expect(p, "]")
            var f: u64 = NONE
            if (is(p, ".") && glued(p, p[0].at - 1)) {
                next(p)
                f = dotted(p)
            }
            e = node(p, N_CHAINED, 0, f, 0, e, j, 0)
        }
        return e
    }
    if (accept(p, "(")) {
        var tln: u64 = line(p)
        var c: u64 = call(p, name)
        if (accept(p, "?")) {                  // parse(s)? : la valeur, ou l'échec rendu (regunions.py)
            if (get(p, c, 0) != N_FNCALL) {
                fail(p)
            }
            return node(p, N_TRY, tln, 0, 0, c, 0, 0)
        }
        return c
    }
    if (p[0].at == first + 1) {
        return node(p, N_NAME, 0, renamed(p, name), 0, 0, 0, 0)
    }
    return node(p, N_NAME, 0, name, 0, 0, 0, 0)
}

fn atom(p: ptr<P>) -> u64 {
    var gt: u64 = generic_type(p)              // type_of(f) == Option<u64>) : un Name (GENERIC_TYPE)
    if (gt != NIL) {
        return gt
    }
    if (is(p, "-") && kind_at(p, p[0].at + 1) == T_FLOAT) {  // -746.0 : FloatLit négatif
        next(p)
        return node(p, N_FLOAT, 0, negative_float(p), 0, 0, 0, 0)
    }
    if (is(p, "[") || is_size(p)) {            // r = [a + i*8]
        return mem(p)
    }
    if (kind(p) == T_FLOAT) {                  // 0.5 : FloatLit, le repr de Python
        var ft: slice<u8> = text_of(p, source_ref(p, p[0].at, p[0].at + 1))
        next(p)
        return node(p, N_FLOAT, 0, float_repr(p, ft), 0, 0, 0, 0)
    }
    if (kind(p) == T_INT) {
        var v: u64 = int_value(p)
        next(p)
        return node(p, N_IMM, 0, v, 0, 0, 0, 0)
    }
    if (kind(p) == T_STRING) {
        var r: u64 = string_ref(p)
        next(p)
        return node(p, N_STR, 0, r, 0, 0, 0, 0)
    }
    if (is(p, "-") && kind_at(p, p[0].at + 1) == T_INT) {
        next(p)
        var v: u64 = int_value(p)
        next(p)
        return node(p, N_IMM, 0, 0 - v, 1, 0, 0, 0)
    }
    if (is(p, "-")) {                          // -x est hors de cpu-lang 0 : l'erreur sur x, comme lark
        next(p)
        fail(p)
    }
    if (accept(p, "(")) {
        var e: u64 = expr(p)
        expect(p, ")")
        return e
    }
    if (is(p, "unsafe") && is_at(p, p[0].at + 1, "{")) {  // while (unsafe { s[n] } != 0) : sa ligne
        var uln: u64 = line(p)
        var at: u64 = p[0].at + 1              // une condition relue après un retour en arrière : notée une fois
        next(p)
        next(p)
        var u: u64 = expr(p)
        expect(p, "}")
        var k: u64 = p[0].unsafes
        while (k != NIL && get(p, k, 4) != at) {
            k = get(p, k, 7)
        }
        if (k == NIL) {
            p[0].unsafes = append(p, p[0].unsafes, node(p, N_PAIR, 0, uln, uln, at, 0, 0))
        }
        return u
    }
    if (accept(p, "&")) {
        return node(p, N_REF, 0, 0, 0, atom(p), 0, 0)
    }
    if (is(p, "ptr") && glued(p, p[0].at) && is_at(p, p[0].at + 1, "<")) {   // ptr<u8>(x)
        var m: u64 = mark(p)
        kind_text(p)
        var r: u64 = since(p, m)
        if (!is(p, "(") || !glued(p, p[0].at - 1)) {
            return node(p, N_NAME, 0, r, 0, 0, 0, 0)
        }
        next(p)
        var arg: u64 = expr(p)
        expect(p, ")")
        return node(p, N_CONVERT, 0, r, 0, arg, 0, 0)
    }
    if (kind(p) == T_NAME) {
        return named(p)
    }
    fail(p)
    return NIL
}

// l'opérateur binaire courant : sa force (0 : aucun) ; `>` `>` collés sont un décalage
fn binding(p: ptr<P>) -> u64 {
    if (kind(p) != T_OP) {
        return 0
    }
    if (is(p, "|")) {
        return 1
    }
    if (is(p, "^")) {
        return 2
    }
    if (is(p, "&")) {
        return 3
    }
    if (is(p, "<<") || (is(p, ">") && glued(p, p[0].at) && is_at(p, p[0].at + 1, ">"))) {
        return 4
    }
    if (is(p, "+") || is(p, "-")) {
        return 5
    }
    if (is(p, "*") || is(p, "/") || is(p, "%")) {
        return 6
    }
    return 0
}

// la suite d'une expression dont lhs est lu : les opérateurs plus forts que least
fn climb(p: ptr<P>, lhs: u64, least: u64) -> u64 {
    var force: u64 = binding(p)
    while (force > least) {
        var op: u64 = NONE
        if (is(p, ">")) {
            op = word_ref(p, ">>")
            next(p)
        } else {
            op = source_ref(p, p[0].at, p[0].at + 1)
        }
        next(p)
        var rhs: u64 = climb(p, atom(p), force)
        lhs = node(p, N_BINOP, 0, op, 0, lhs, rhs, 0)
        force = binding(p)
    }
    return lhs
}

fn expr(p: ptr<P>) -> u64 {
    return climb(p, atom(p), 0)
}

// --- conditions --------------------------------------------------------------------------------

fn cmp_op(p: ptr<P>) -> bool {
    if (is(p, ">") && glued(p, p[0].at) && is_at(p, p[0].at + 1, ">")) {
        return 0
    }
    return is(p, "<") || is(p, ">") || is(p, "<=") || is(p, ">=") || is(p, "==") || is(p, "!=")
}

// une comparaison dont la gauche est lue (ln : sa ligne), ou la valeur seule (!= 0)
fn compared(p: ptr<P>, lhs: u64, ln: u64, signed: u64) -> u64 {
    if (cmp_op(p)) {
        var op: u64 = source_ref(p, p[0].at, p[0].at + 1)
        next(p)
        var rhs: u64 = expr(p)
        return node(p, N_COND, ln, op, 0, lhs, rhs, signed)
    }
    var zero: u64 = node(p, N_IMM, 0, 0, 0, 0, 0, 0)
    return node(p, N_COND, ln, word_ref(p, "!="), 1, lhs, zero, 0)
}

fn c_not(p: ptr<P>) -> u64 {
    var ln: u64 = line(p)
    if (accept(p, "!")) {
        return node(p, N_NOT, 0, 0, 0, c_not(p), 0, 0)
    }
    if (accept(p, "signed")) {
        return compared(p, expr(p), ln, 1)
    }
    if (is(p, "(")) {        // ( condition ), ou une expression qui commence par (
        var back: u64 = p[0].at
        next(p)
        var inner: u64 = bcond(p)
        expect(p, ")")
        if (binding(p) == 0 && !cmp_op(p)) {
            return inner
        }
        p[0].at = back
    }
    return compared(p, expr(p), ln, 0)
}

fn c_and(p: ptr<P>) -> u64 {
    var lhs: u64 = c_not(p)
    while (accept(p, "&&")) {
        var rhs: u64 = c_not(p)
        lhs = node(p, N_BOOLOP, 0, word_ref(p, "&&"), 0, lhs, rhs, 0)
    }
    return lhs
}

fn bcond(p: ptr<P>) -> u64 {
    var lhs: u64 = c_and(p)
    while (accept(p, "||")) {
        var rhs: u64 = c_and(p)
        lhs = node(p, N_BOOLOP, 0, word_ref(p, "||"), 0, lhs, rhs, 0)
    }
    return lhs
}

// une condition qui n'est qu'une valeur : x, lu comme x != 0 (pas x != 0 écrit)
fn bare(p: ptr<P>, c: u64) -> bool {
    return get(p, c, 0) == N_COND && get(p, c, 3) == 1
}

// à droite de = : une expression, ou une comparaison (BinOp)
fn value(p: ptr<P>) -> u64 {
    var lhs: u64 = expr(p)
    if (cmp_op(p)) {
        var op: u64 = source_ref(p, p[0].at, p[0].at + 1)
        next(p)
        var rhs: u64 = expr(p)
        return node(p, N_BINOP, 0, op, 0, lhs, rhs, 0)
    }
    return lhs
}

// --- instructions ------------------------------------------------------------------------------

fn block(p: ptr<P>) -> u64 {
    return scoped_block(p, 1)
}

// scoped à 0 : les bras d'un comptime if, qui n'ouvrent pas de bloc (scopes.py, un seul reste)
fn scoped_block(p: ptr<P>, scoped: u64) -> u64 {
    expect(p, "{")
    if (scoped == 1) {
        open_block(p)
    }
    var head: u64 = NIL
    if (kind(p) != T_NL) {                     // { break }, { x = 1 } : sur une ligne
        head = simple_stmt(p)
        expect(p, "}")
    } else {
        next(p)
        while (!is(p, "}")) {
            if (kind(p) == T_END) {
                fail(p)
            }
            head = append(p, head, statement(p))
        }
        next(p)
    }
    if (scoped == 1) {
        close_block(p)
    }
    return head
}

// x = v, x += v, break, continue, return [v] (une ligne de bloc, sans fin de ligne)
fn simple_stmt(p: ptr<P>) -> u64 {
    var ln: u64 = line(p)
    if (accept(p, "break")) {
        return node(p, N_BREAK, ln, 0, 0, 0, 0, 0)
    }
    if (accept(p, "continue")) {
        return node(p, N_CONTINUE, ln, 0, 0, 0, 0, 0)
    }
    if (accept(p, "return")) {
        if (is(p, "}")) {
            return node(p, N_RETURN, ln, 0, 0, NIL, 0, 0)
        }
        return node(p, N_RETURN, ln, 0, 0, expr(p), 0, 0)
    }
    if (kind(p) == T_NAME && is_at(p, p[0].at + 1, ":") && kind_at(p, p[0].at + 2) == T_NL) {  // top:
        var label: u64 = dotted(p)
        next(p)
        return node(p, N_LABEL, ln, label, 0, 0, 0, 0)
    }
    if (is_instr(p)) {                         // xor i, i : une instruction
        var mnemonic: u64 = mnemonic_here(p)
        var ops: u64 = instr_operands(p)
        return node(p, N_INSTR, ln, mnemonic, 0, ops, 0, 0)
    }
    return assignment(p, ln)
}

// qword ptr [...], dword [...] : une taille de mémoire (SIZE : avant ` ptr` ou ` [` seulement)
fn is_size(p: ptr<P>) -> bool {
    if (!(is(p, "byte") || is(p, "word") || is(p, "dword") || is(p, "qword") || is(p, "xmmword") || is(p, "ymmword") || is(p, "zmmword"))) {
        return 0
    }
    var k: u64 = p[0].at
    return !glued(p, k) && (is_at(p, k + 1, "ptr") || is_at(p, k + 1, "["))
}

// un nom suivi d'une fin de ligne, d'un opérande (nom, entier, -n, [ détaché) : une instruction
fn is_instr(p: ptr<P>) -> bool {
    if (kind(p) != T_NAME || is_size(p)) {
        return 0
    }
    var k: u64 = p[0].at + 1
    var nk: u64 = kind_at(p, k)
    if (nk == T_NL || is_at(p, k, "}")) {
        return 1
    }
    if (nk == T_NAME || nk == T_INT) {         // vmovq in, x : in, une variable
        return !is_at(p, k, "in") || is_at(p, k + 1, ",") || kind_at(p, k + 1) == T_NL
    }
    if (is_at(p, k, "-")) {
        return kind_at(p, k + 1) == T_INT && glued(p, k)
    }
    return is_at(p, k, "[") && !glued(p, k - 1)
}

fn asm_operand(p: ptr<P>) -> u64 {
    if (is(p, "[") || is_size(p)) {
        return mem(p)
    }
    if (kind(p) == T_NAME) {
        return node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0)
    }
    var neg: u64 = 0
    if (is(p, "-=") || is(p, "->") || is(p, "--")) {
        p[0].tk[p[0].at * 5 + 1] += 1          // lark lit « - » seul (l'opérande -INT), puis échoue après
        p[0].tk[p[0].at * 5 + 4] += 1
        fail(p)
    }
    if (accept(p, "-")) {
        neg = 1
    }
    if (kind(p) != T_INT) {
        fail(p)
    }
    var v: u64 = int_value(p)
    next(p)
    if (neg == 1) {
        return node(p, N_IMM, 0, 0 - v, 1, 0, 0, 0)
    }
    return imm(p, v)
}

// [a + i*8 + 16], qword ptr [a - 8] : des termes (registre, registre*échelle, déplacement)
fn mem(p: ptr<P>) -> u64 {
    var size: u64 = NONE
    if (is_size(p)) {
        size = dotted(p)
        accept(p, "ptr")
    }
    expect(p, "[")
    var terms: u64 = NIL
    var minus: u64 = 0
    while (1 == 1) {
        var t: u64 = NIL
        if (kind(p) == T_NAME) {
            if (minus == 1) {                  // un registre ne peut pas être soustrait
                fail(p)
            }
            var r: u64 = dotted(p)
            var scale: u64 = 1
            if (accept(p, "*")) {
                if (kind(p) != T_INT) {
                    fail(p)
                }
                scale = int_value(p)
                next(p)
            }
            t = node(p, N_MTERM, 0, r, scale, 0, 0, 0)
        } else {
            if (kind(p) != T_INT) {
                fail(p)
            }
            var d: u64 = int_value(p)
            next(p)
            if (minus == 1) {
                t = node(p, N_MTERM, 0, NONE, 1, 0 - d, 1, 0)
            } else {
                t = node(p, N_MTERM, 0, NONE, 1, d, 0, 0)
            }
        }
        terms = append(p, terms, t)
        if (accept(p, "+")) {
            minus = 0
        } else if (accept(p, "-")) {
            minus = 1
        } else {
            break
        }
    }
    expect(p, "]")
    return node(p, N_MEM, 0, size, 0, terms, 0, 0)
}

// une cible, puis = valeur ou op= valeur
fn assignment(p: ptr<P>, ln: u64) -> u64 {
    var target: u64 = NIL
    if (is(p, "[") || is_size(p)) {            // [a + 8] = r
        target = mem(p)
    } else {
        target = named(p)
    }
    return assigned(p, ln, target)
}

fn assigned(p: ptr<P>, ln: u64, target: u64) -> u64 {
    if (accept(p, "=")) {
        return node(p, N_ASSIGN, ln, word_ref(p, ""), 0, target, value(p), 0)
    }
    var op: u64 = NONE
    if (is(p, ">") && glued(p, p[0].at) && is_at(p, p[0].at + 1, ">=")) {
        op = word_ref(p, ">>")
        next(p)
        next(p)
    } else {
        if (is(p, "+=") || is(p, "-=") || is(p, "*=") || is(p, "/=") || is(p, "%=") || is(p, "&=") || is(p, "|=") || is(p, "^=") || is(p, "<<=")) {
            var s: slice<u8> = p[0].src
            var a: u64 = start_of(p, p[0].at)
            var b: u64 = end_of(p, p[0].at)
            op = word_ref(p, s[a..b - 1])
            next(p)
        } else {
            fail(p)
        }
    }
    return node(p, N_ASSIGN, ln, op, 0, target, expr(p), 0)
}

fn var_decl(p: ptr<P>, ln: u64) -> u64 {
    if (accept(p, "(")) {                      // var (a: T, b: U) = f(x)
        var decls: u64 = NIL
        var names: u64 = NIL
        while (1 == 1) {
            var name: u64 = declare(p, dotted(p))
            expect(p, ":")
            var k: u64 = parse_kind(p)
            decls = append(p, decls, node(p, N_VARDECL, ln, name, k, NIL, 0, 0))
            names = append(p, names, node(p, N_NAME, 0, name, 0, 0, 0, 0))
            if (!accept(p, ",")) {
                break
            }
        }
        expect(p, ")")
        expect(p, "=")
        var tuple: u64 = node(p, N_VALUES, 0, 0, 0, names, 0, 0)
        var v: u64 = value(p)
        return append(p, decls, node(p, N_ASSIGN, ln, word_ref(p, ""), 0, tuple, v, 0))
    }
    var name: u64 = dotted(p)
    expect(p, ":")
    if (is(p, "{") || (kind(p) == T_NAME && is_at(p, p[0].at + 1, "{"))) {  // var k: { k <= n } = 0 (refine.py)
        var rk: u64 = word_ref(p, "u64")
        if (!is(p, "{")) {
            rk = parse_kind(p)
        }
        expect(p, "{")
        var where: u64 = conjuncts(p, bcond(p))
        expect(p, "}")
        var rinit: u64 = NIL
        if (accept(p, "=")) {
            rinit = value(p)
        }
        var rv: u64 = node(p, N_VARDECL, ln, declare(p, name), rk, rinit, 0, 0)
        put_extra(p, rv, where)
        return rv
    }
    if (is(p, "[") && on_stack(p)) {           // var buf: [u8; n] on stack @max(64)
        next(p)
        var em: u64 = mark(p)
        put_str(p, "ptr<")
        kind_text(p)
        put_byte(p, '>')
        var pk: u64 = since(p, em)
        expect(p, ";")
        var n: u64 = expr(p)
        expect(p, "]")
        expect(p, "on")
        expect(p, "stack")
        expect(p, "@")
        expect(p, "max")
        expect(p, "(")
        var most: u64 = expr(p)
        expect(p, ")")
        var sname: u64 = declare(p, name)
        var out: u64 = node(p, N_VARDECL, ln, sname, pk, NIL, 0, 0)
        var nk: u64 = get(p, n, 0)
        if (nk != N_IMM && nk != N_NAME) {     // une variable pour le nombre : stack_alloc prend des noms
            var m: u64 = mark(p)
            put_str(p, "_stack_")
            put_ref(p, sname)
            var counted: u64 = since(p, m)
            out = append(p, out, node(p, N_VARDECL, ln, counted, word_ref(p, "u64"), n, 0, 0))
            n = node(p, N_NAME, 0, counted, 0, 0, 0, 0)
        }
        var alloc: u64 = atomic(p, "stack_alloc", append(p, n, most), "seq_cst", "")
        return append(p, out, assign(p, node(p, N_NAME, 0, sname, 0, 0, 0, 0), "", alloc, ln))
    }
    var k: u64 = parse_kind(p)
    var vpin: u64 = NONE
    if (accept(p, "in")) {                     // var s: f32x8 in ymm3 : son registre
        vpin = dotted(p)
        UNPORTED = 4
    }
    var init: u64 = NIL
    if (accept(p, "=")) {
        if (accept(p, "await")) {              // var v: u64 = await g(x) : déclarée, puis reçue
            var aname: u64 = declare(p, name)
            var adecl: u64 = node(p, N_VARDECL, ln, aname, k, NIL, 0, 0)
            return append(p, adecl, node(p, N_AWAIT, ln, aname, 0, await_call(p), NIL, 0))
        }
        init = value(p)
    }
    var declared: u64 = declare(p, name)
    if (init != NIL && get(p, init, 0) == N_ATOMIC) {  // var old: u64 = atomic_add(c[i], 1) : déclarée, puis reçue
        var decl: u64 = node(p, N_VARDECL, ln, declared, k, NIL, 0, 0)
        var target: u64 = node(p, N_NAME, 0, declared, 0, 0, 0, 0)
        if (vpin != NONE) {
            put_more(p, decl, vpin)
        }
        return append(p, decl, node(p, N_ASSIGN, ln, word_ref(p, ""), 0, target, init, 0))
    }
    var vd: u64 = node(p, N_VARDECL, ln, declared, k, init, 0, 0)
    if (vpin != NONE) {
        put_more(p, vd, vpin)
    }
    return vd
}

// [T; n] suivi de on stack
fn on_stack(p: ptr<P>) -> bool {
    var k: u64 = p[0].at
    var depth: u64 = 0
    while (kind_at(p, k) != T_NL && kind_at(p, k) != T_END) {
        if (is_at(p, k, "[")) {
            depth += 1
        }
        if (is_at(p, k, "]")) {
            depth -= 1
            if (depth == 0) {
                return is_at(p, k + 1, "on")
            }
        }
        k += 1
    }
    return 0
}

// g(x) après await
fn await_call(p: ptr<P>) -> u64 {
    var name: u64 = dotted(p)
    expect(p, "(")
    return node(p, N_FNCALL, 0, name, 0, arguments(p), 0, 0)
}

// une condition, ou var x = f(a) : la valeur d'un Option, quand il y en a une (bindings.py)
fn test(p: ptr<P>, ln: u64) -> u64 {
    if (accept(p, "var")) {
        var bname: u64 = declare(p, dotted(p))
        expect(p, "=")
        var bcall: u64 = expr(p)
        if (get(p, bcall, 0) != N_FNCALL) {
            fail(p)
        }
        return node(p, N_BIND, ln, bname, 0, bcall, 0, 0)
    }
    return bcond(p)
}

fn if_stmt(p: ptr<P>, ln: u64) -> u64 {
    expect(p, "(")
    var c: u64 = test(p, ln)
    expect(p, ")")
    var then: u64 = block(p)
    var orelse: u64 = NIL
    if (is(p, "else")) {
        var eln: u64 = line(p)
        next(p)
        if (accept(p, "if")) {
            orelse = if_stmt(p, eln)
            return node(p, N_IF, ln, 0, 0, c, then, orelse)
        }
        orelse = block(p)
    }
    return node(p, N_IF, ln, 0, 0, c, then, orelse)
}

fn comptime_if(p: ptr<P>, ln: u64) -> u64 {
    expect(p, "(")
    var c: u64 = bcond(p)
    expect(p, ")")
    var then: u64 = scoped_block(p, 0)
    var orelse: u64 = NIL
    if (is(p, "else")) {
        var eln: u64 = line(p)
        next(p)
        if (accept(p, "if")) {
            orelse = comptime_if(p, eln)
        } else {
            orelse = scoped_block(p, 0)
        }
    }
    return node(p, N_IF, ln, NIL, 2, c, then, orelse)
}

// --- lock(m[i]) { } : déplié comme parser.py (_lock, _ticket_lock, _mcs_lock, ...) -------------

// une copie d'une expression : chaque nœud est chaîné dans une seule liste
fn clone(p: ptr<P>, e: u64) -> u64 {
    if (e == NIL) {
        return NIL
    }
    var kd: u64 = get(p, e, 0)
    var c: u64 = get(p, e, 4)
    var d: u64 = get(p, e, 5)
    if (kd == N_INDEX || kd == N_CONVERT || kd == N_REF || kd == N_NOT || kd == N_BUILTIN) {
        c = clone(p, c)
    }
    if (kd == N_BINOP || kd == N_CHAINED || kd == N_COND || kd == N_BOOLOP) {
        c = clone(p, c)
        d = clone(p, d)
    }
    if (kd == N_FNCALL || kd == N_ATOMIC || kd == N_VALUES) {
        var out: u64 = NIL
        var k: u64 = c
        while (k != NIL) {
            out = append(p, out, clone(p, k))
            k = get(p, k, 7)
        }
        c = out
    }
    return node(p, kd, get(p, e, 1), get(p, e, 2), get(p, e, 3), c, d, get(p, e, 6))
}

// lock12.ok : le nom d'une variable du verrou
fn lname(p: ptr<P>, ln: u64, x: slice<u8>) -> u64 {
    var m: u64 = mark(p)
    put_str(p, "lock")
    put_number(p, ln)
    put_byte(p, '.')
    put_str(p, x)
    return node(p, N_NAME, 0, since(p, m), 0, 0, 0, 0)
}

fn imm(p: ptr<P>, v: u64) -> u64 {
    return node(p, N_IMM, 0, v, 0, 0, 0, 0)
}

fn cond(p: ptr<P>, l: u64, op: slice<u8>, r: u64, ln: u64) -> u64 {
    return node(p, N_COND, ln, word_ref(p, op), 0, l, r, 0)
}

fn assign(p: ptr<P>, target: u64, op: slice<u8>, v: u64, ln: u64) -> u64 {
    return node(p, N_ASSIGN, ln, word_ref(p, op), 0, target, v, 0)
}

fn atomic(p: ptr<P>, op: slice<u8>, args: u64, order: slice<u8>, role: slice<u8>) -> u64 {
    var r: u64 = 0
    if (role.len > 0) {
        r = word_ref(p, role)
    }
    return node(p, N_ATOMIC, 0, word_ref(p, op), word_ref(p, order), args, r, 0)
}

// une opération atomique sans résultat : Assign((), "", op)
fn effect(p: ptr<P>, op: u64, ln: u64) -> u64 {
    return assign(p, node(p, N_VALUES, 0, 0, 0, NIL, 0, 0), "", op, ln)
}

fn pause_at(p: ptr<P>, ln: u64) -> u64 {
    return effect(p, atomic(p, "pause", NIL, "seq_cst", ""), ln)
}

fn store(p: ptr<P>, cell: u64, v: u64, order: slice<u8>, ln: u64, role: slice<u8>) -> u64 {
    return effect(p, atomic(p, "atomic_store", append(p, clone(p, cell), v), order, role), ln)
}

fn load(p: ptr<P>, cell: u64, order: slice<u8>) -> u64 {
    return atomic(p, "atomic_load", clone(p, cell), order, "")
}

fn loop_node(p: ptr<P>, body: u64, c: u64, ln: u64, role: slice<u8>) -> u64 {
    return node(p, N_LOOP, ln, word_ref(p, role), 0, c, body, 0)
}

fn if_node(p: ptr<P>, c: u64, then: u64, ln: u64) -> u64 {
    return node(p, N_IF, ln, NIL, 0, c, then, NIL)
}

fn decl(p: ptr<P>, ln: u64, x: slice<u8>, k: slice<u8>) -> u64 {
    return node(p, N_VARDECL, ln, get(p, lname(p, ln, x), 2), word_ref(p, k), NIL, 0, 0)
}

fn list3(p: ptr<P>, a: u64, b: u64, c: u64) -> u64 {
    return append(p, append(p, a, b), c)
}

// while (v op w) { pause() ; v = load(acquire) } : s.Loop est un do-while, derrière son propre test
// (name, op, role : des textes de l'arène ; une tranche prendrait deux registres)
fn spin_until(p: ptr<P>, ln: u64, name: u64, cell: u64, op: u64, w: u64, role: u64) -> u64 {
    var v: u64 = node(p, N_NAME, 0, name, 0, 0, 0, 0)
    var body: u64 = append(p, pause_at(p, ln), assign(p, v, "", load(p, cell, "acquire"), ln))
    var c1: u64 = node(p, N_COND, ln, op, 0, node(p, N_NAME, 0, name, 0, 0, 0, 0), w, 0)
    var inner: u64 = node(p, N_LOOP, ln, role, 0, c1, body, 0)
    var c2: u64 = node(p, N_COND, ln, op, 0, node(p, N_NAME, 0, name, 0, 0, 0, 0), clone(p, w), 0)
    return if_node(p, c2, inner, ln)
}

fn lock_stmt(p: ptr<P>, ln: u64) -> u64 {
    expect(p, "(")
    var cell: u64 = named(p)
    expect(p, ")")
    if (get(p, cell, 0) != N_INDEX) {
        fail(p)
    }
    var how: u64 = 0                           // 0 simple, 1 spin, 2 ticket, 3 mcs, 4 seq(write), 5 seq(read), 6 read, 7 write
    var arg: u64 = NIL
    if (is(p, "@")) {
        next(p)
        if (accept(p, "spin")) {
            expect(p, "(")
            arg = expr(p)
            expect(p, ")")
            how = 1
        } else if (accept(p, "ticket")) {
            how = 2
        } else if (accept(p, "mcs")) {
            expect(p, "(")
            arg = expr(p)
            expect(p, ")")
            how = 3
        } else if (accept(p, "seq")) {
            expect(p, "(")
            if (accept(p, "write")) {
                how = 4
            } else {
                expect(p, "read")
                how = 5
            }
            expect(p, ")")
        } else if (accept(p, "read")) {
            how = 6
        } else {
            expect(p, "write")
            how = 7
        }
    }
    if (!is(p, "{") || kind_at(p, p[0].at + 1) != T_NL) {
        fail(p)
    }
    var body: u64 = block(p)
    var end: u64 = get_line(p, p[0].at - 1)    // la ligne de } : la libération
    if (how == 1) {
        return futex_lock(p, cell, arg, body, ln, end)
    }
    if (how == 2) {
        return ticket_lock(p, cell, body, ln, end)
    }
    if (how == 3) {
        return mcs_lock(p, cell, arg, body, ln, end)
    }
    if (how == 4) {
        return seq_write(p, cell, body, ln, end)
    }
    if (how == 5) {
        return seq_read(p, cell, body, ln)
    }
    if (how == 6 || how == 7) {
        var writer: bool = how == 7
        return rw_lock(p, cell, body, ln, end, writer)
    }
    var cas: u64 = atomic(p, "cas", list3(p, clone(p, cell), imm(p, 0), imm(p, 1)), "acquire", "acquire")
    var take: u64 = assign(p, lname(p, ln, "ok"), "", cas, ln)
    var spin_body: u64 = append(p, pause_at(p, ln), assign(p, lname(p, ln, "v"), "", load(p, cell, "relaxed"), ln))
    var spin: u64 = loop_node(p, spin_body, cond(p, lname(p, ln, "v"), "!=", imm(p, 0), ln), ln, "attente du verrou")
    var wait: u64 = if_node(p, cond(p, lname(p, ln, "ok"), "==", imm(p, 0), ln), spin, ln)
    var acquire: u64 = loop_node(p, append(p, take, wait), cond(p, lname(p, ln, "ok"), "==", imm(p, 0), ln), ln, "prise du verrou")
    var release: u64 = store(p, cell, imm(p, 0), "release", end, "release")
    var out: u64 = list3(p, decl(p, ln, "ok", "bool"), decl(p, ln, "v", "u64"), acquire)
    return append(p, append(p, out, body), release)
}

fn ticket_lock(p: ptr<P>, cell: u64, body: u64, ln: u64, end: u64) -> u64 {
    var served: u64 = clone(p, cell)           // m[i + 1] : le ticket servi
    set(p, served, 4, node(p, N_BINOP, 0, word_ref(p, "+"), 0, get(p, served, 4), imm(p, 1), 0))
    var take: u64 = assign(p, lname(p, ln, "my"), "", atomic(p, "atomic_add", append(p, clone(p, cell), imm(p, 1)), "relaxed", "acquire"), ln)
    var first: u64 = assign(p, lname(p, ln, "cur"), "", load(p, served, "acquire"), ln)
    var wait: u64 = spin_until(p, ln, get(p, lname(p, ln, "cur"), 2), served, word_ref(p, "!="), lname(p, ln, "my"), word_ref(p, "attente de son ticket"))
    var nxt: u64 = assign(p, lname(p, ln, "next"), "", node(p, N_BINOP, 0, word_ref(p, "+"), 0, lname(p, ln, "my"), imm(p, 1), 0), end)
    var give: u64 = append(p, nxt, store(p, served, lname(p, ln, "next"), "release", end, "release"))
    var out: u64 = list3(p, decl(p, ln, "my", "u64"), decl(p, ln, "cur", "u64"), decl(p, ln, "next", "u64"))
    out = list3(p, out, take, first)
    out = append(p, out, wait)
    return append(p, append(p, out, body), give)
}

fn futex_lock(p: ptr<P>, cell: u64, spins: u64, body: u64, ln: u64, end: u64) -> u64 {
    var retry: u64 = if_node(p, cond(p, lname(p, ln, "v"), "==", imm(p, 0), ln), assign(p, lname(p, ln, "ok"), "", atomic(p, "cas", list3(p, clone(p, cell), imm(p, 0), imm(p, 1)), "acquire", ""), ln), ln)
    var sbody: u64 = list3(p, pause_at(p, ln), assign(p, lname(p, ln, "v"), "", load(p, cell, "relaxed"), ln), retry)
    sbody = append(p, sbody, assign(p, lname(p, ln, "k"), "+", imm(p, 1), ln))
    var sc: u64 = node(p, N_BOOLOP, 0, word_ref(p, "&&"), 0, cond(p, lname(p, ln, "ok"), "==", imm(p, 0), ln), cond(p, lname(p, ln, "k"), "<", clone(p, spins), ln), 0)
    var spin: u64 = loop_node(p, sbody, sc, ln, "attente du verrou")
    var slow_c: u64 = node(p, N_BOOLOP, 0, word_ref(p, "&&"), 0, cond(p, lname(p, ln, "ok"), "==", imm(p, 0), ln), cond(p, imm(p, 0), "<", clone(p, spins), ln), 0)
    var slow: u64 = if_node(p, slow_c, append(p, assign(p, lname(p, ln, "k"), "", imm(p, 0), ln), spin), ln)
    var sleeping: u64 = if_node(p, cond(p, lname(p, ln, "c"), "!=", imm(p, 0), ln), futex_sleep(p, cell, ln), ln)
    var asleep: u64 = if_node(p, cond(p, lname(p, ln, "ok"), "==", imm(p, 0), ln), append(p, futex_exchange(p, cell, ln), sleeping), ln)
    var take: u64 = append(p, assign(p, lname(p, ln, "ok"), "", imm(p, 0), ln), assign(p, lname(p, ln, "ok"), "", atomic(p, "cas", list3(p, clone(p, cell), imm(p, 0), imm(p, 1)), "acquire", "acquire"), ln))
    var give: u64 = assign(p, lname(p, ln, "old"), "", atomic(p, "atomic_add", append(p, clone(p, cell), imm(p, 18446744073709551615)), "release", "release"), end)
    var ref1: u64 = node(p, N_REF, 0, 0, 0, clone(p, cell), 0, 0)
    var woken: u64 = assign(p, lname(p, ln, "w"), "", node(p, N_FNCALL, 0, word_ref(p, "wake"), 0, append(p, ref1, imm(p, 1)), 0, 0), end)
    var wake: u64 = if_node(p, cond(p, lname(p, ln, "old"), "!=", imm(p, 1), end), append(p, store(p, cell, imm(p, 0), "release", end, ""), woken), end)
    var out: u64 = list3(p, decl(p, ln, "ok", "bool"), decl(p, ln, "v", "u64"), decl(p, ln, "k", "u64"))
    out = list3(p, out, decl(p, ln, "c", "u64"), decl(p, ln, "s", "bool"))
    out = list3(p, out, decl(p, ln, "old", "u64"), decl(p, ln, "w", "u64"))
    out = list3(p, out, take, slow)
    out = append(p, out, asleep)
    return append(p, append(p, append(p, out, body), give), wake)
}

// s = 0 ; do { c = load ; s = cas(c, 2) } while (s == 0) : la cellule marquée disputée
fn futex_exchange(p: ptr<P>, cell: u64, ln: u64) -> u64 {
    var cas: u64 = atomic(p, "cas", list3(p, clone(p, cell), lname(p, ln, "c"), imm(p, 2)), "acquire", "")
    var body: u64 = append(p, assign(p, lname(p, ln, "c"), "", load(p, cell, "relaxed"), ln), assign(p, lname(p, ln, "s"), "", cas, ln))
    var lp: u64 = loop_node(p, body, cond(p, lname(p, ln, "s"), "==", imm(p, 0), ln), ln, "le verrou marqué disputé")
    return append(p, assign(p, lname(p, ln, "s"), "", imm(p, 0), ln), lp)
}

fn futex_sleep(p: ptr<P>, cell: u64, ln: u64) -> u64 {
    var ref1: u64 = node(p, N_REF, 0, 0, 0, clone(p, cell), 0, 0)
    var w: u64 = node(p, N_CALLSTMT, ln, 0, 0, node(p, N_FNCALL, 0, word_ref(p, "wait"), 0, append(p, ref1, imm(p, 2)), 0, 0), 0, 0)
    return loop_node(p, append(p, w, futex_exchange(p, cell, ln)), cond(p, lname(p, ln, "c"), "!=", imm(p, 0), ln), ln, "dort sur le verrou")
}

fn mcs_lock(p: ptr<P>, cell: u64, nd: u64, body: u64, ln: u64, end: u64) -> u64 {
    if (get(p, nd, 0) != N_NAME) {
        fail(p)
    }
    var nn: u64 = get(p, nd, 2)
    var link: u64 = node(p, N_INDEX, 0, nn, NONE, imm(p, 0), 0, 0)
    var flag: u64 = node(p, N_INDEX, 0, nn, NONE, imm(p, 1), 0, 0)
    var wait: u64 = spin_until(p, ln, get(p, lname(p, ln, "w"), 2), flag, word_ref(p, "!="), imm(p, 0), word_ref(p, "attente sur son maillon"))
    var pp: u64 = assign(p, lname(p, ln, "pp"), "", node(p, N_CONVERT, 0, word_ref(p, "ptr<u64>"), 0, lname(p, ln, "prev"), 0, 0), ln)
    var pidx: u64 = node(p, N_INDEX, 0, get(p, lname(p, ln, "pp"), 2), NONE, imm(p, 0), 0, 0)
    var qbody: u64 = list3(p, pp, store(p, pidx, lname(p, ln, "me"), "release", ln, ""), assign(p, lname(p, ln, "w"), "", load(p, flag, "acquire"), ln))
    var queued: u64 = if_node(p, cond(p, lname(p, ln, "prev"), "!=", imm(p, 0), ln), append(p, qbody, wait), ln)
    var me: u64 = assign(p, lname(p, ln, "me"), "", node(p, N_CONVERT, 0, word_ref(p, "u64"), 0, clone(p, nd), 0, 0), ln)
    var swap: u64 = assign(p, lname(p, ln, "prev"), "", atomic(p, "atomic_swap", append(p, clone(p, cell), lname(p, ln, "me")), "seq_cst", "acquire"), ln)
    var take: u64 = list3(p, store(p, link, imm(p, 0), "relaxed", ln, ""), store(p, flag, imm(p, 1), "relaxed", ln, ""), me)
    take = append(p, append(p, take, swap), queued)
    var linking: u64 = spin_until(p, end, get(p, lname(p, ln, "next"), 2), link, word_ref(p, "=="), imm(p, 0), word_ref(p, "attente du suivant"))
    var cas: u64 = atomic(p, "cas", list3(p, clone(p, cell), lname(p, ln, "me"), imm(p, 0)), "release", "release")
    var abody: u64 = list3(p, assign(p, lname(p, ln, "ok"), "", imm(p, 0), end), assign(p, lname(p, ln, "ok"), "", cas, end), if_node(p, cond(p, lname(p, ln, "ok"), "==", imm(p, 0), end), linking, end))
    var alone: u64 = if_node(p, cond(p, lname(p, ln, "next"), "==", imm(p, 0), end), abody, end)
    var np: u64 = assign(p, lname(p, ln, "np"), "", node(p, N_CONVERT, 0, word_ref(p, "ptr<u64>"), 0, lname(p, ln, "next"), 0, 0), end)
    var nidx: u64 = node(p, N_INDEX, 0, get(p, lname(p, ln, "np"), 2), NONE, imm(p, 1), 0, 0)
    var hand: u64 = if_node(p, cond(p, lname(p, ln, "next"), "!=", imm(p, 0), end), append(p, np, store(p, nidx, imm(p, 0), "release", end, "release")), end)
    var give: u64 = list3(p, assign(p, lname(p, ln, "next"), "", load(p, link, "acquire"), end), alone, hand)
    var out: u64 = list3(p, decl(p, ln, "me", "u64"), decl(p, ln, "prev", "u64"), decl(p, ln, "w", "u64"))
    out = list3(p, out, decl(p, ln, "next", "u64"), decl(p, ln, "ok", "bool"))
    out = list3(p, out, decl(p, ln, "pp", "ptr<u64>"), decl(p, ln, "np", "ptr<u64>"))
    return append(p, append(p, append(p, out, take), body), give)
}

fn seq_write(p: ptr<P>, cell: u64, body: u64, ln: u64, end: u64) -> u64 {
    var wbody: u64 = list3(p, pause_at(p, ln), assign(p, lname(p, ln, "v"), "", load(p, cell, "relaxed"), ln), assign(p, lname(p, ln, "odd"), "", node(p, N_BINOP, 0, word_ref(p, "&"), 0, lname(p, ln, "v"), imm(p, 1), 0), ln))
    var inner: u64 = loop_node(p, wbody, cond(p, lname(p, ln, "odd"), "!=", imm(p, 0), ln), ln, "attente d'un écrivain")
    var wait: u64 = if_node(p, cond(p, lname(p, ln, "odd"), "!=", imm(p, 0), ln), inner, ln)
    var tbody: u64 = list3(p, assign(p, lname(p, ln, "v"), "", load(p, cell, "relaxed"), ln), assign(p, lname(p, ln, "odd"), "", node(p, N_BINOP, 0, word_ref(p, "&"), 0, lname(p, ln, "v"), imm(p, 1), 0), ln), wait)
    tbody = list3(p, tbody, assign(p, lname(p, ln, "nv"), "", node(p, N_BINOP, 0, word_ref(p, "+"), 0, lname(p, ln, "v"), imm(p, 1), 0), ln), assign(p, lname(p, ln, "ok"), "", imm(p, 0), ln))
    tbody = append(p, tbody, assign(p, lname(p, ln, "ok"), "", atomic(p, "cas", list3(p, clone(p, cell), lname(p, ln, "v"), lname(p, ln, "nv")), "acquire", "acquire"), ln))
    var take: u64 = loop_node(p, tbody, cond(p, lname(p, ln, "ok"), "==", imm(p, 0), ln), ln, "prise du seqlock")
    var fence: u64 = effect(p, atomic(p, "fence", NIL, "release", ""), ln)
    var nv: u64 = assign(p, lname(p, ln, "nv"), "", node(p, N_BINOP, 0, word_ref(p, "+"), 0, lname(p, ln, "v"), imm(p, 2), 0), end)
    var give: u64 = append(p, nv, store(p, cell, lname(p, ln, "nv"), "release", end, "release"))
    var out: u64 = list3(p, decl(p, ln, "v", "u64"), decl(p, ln, "odd", "u64"), decl(p, ln, "nv", "u64"))
    out = list3(p, out, decl(p, ln, "ok", "bool"), take)
    out = append(p, out, fence)
    return append(p, append(p, out, body), give)
}

fn seq_read(p: ptr<P>, cell: u64, body: u64, ln: u64) -> u64 {
    var odd: u64 = if_node(p, cond(p, lname(p, ln, "odd"), "!=", imm(p, 0), ln), pause_at(p, ln), ln)
    var ebody: u64 = list3(p, assign(p, lname(p, ln, "v1"), "", load(p, cell, "acquire"), ln), assign(p, lname(p, ln, "odd"), "", node(p, N_BINOP, 0, word_ref(p, "&"), 0, lname(p, ln, "v1"), imm(p, 1), 0), ln), odd)
    var even: u64 = loop_node(p, ebody, cond(p, lname(p, ln, "odd"), "!=", imm(p, 0), ln), ln, "attente d'un écrivain")
    var check: u64 = append(p, effect(p, atomic(p, "fence", NIL, "acquire", ""), ln), assign(p, lname(p, ln, "v2"), "", load(p, cell, "relaxed"), ln))
    var retry: u64 = loop_node(p, append(p, append(p, even, body), check), cond(p, lname(p, ln, "v2"), "!=", lname(p, ln, "v1"), ln), ln, "lecture du seqlock")
    return append(p, list3(p, decl(p, ln, "v1", "u64"), decl(p, ln, "v2", "u64"), decl(p, ln, "odd", "u64")), retry)
}

// @read : 4 × lecteurs + 2 quand un écrivain attend ou tient ; @write : le bit 1, puis les lecteurs partis
fn rw_lock(p: ptr<P>, cell: u64, body: u64, ln: u64, end: u64, writer: bool) -> u64 {
    var role: slice<u8> = "attente de l'écrivain"
    var step: u64 = 4
    if (writer) {
        role = "attente d'un autre écrivain"
        step = 2
    }
    var wbody: u64 = list3(p, pause_at(p, ln), assign(p, lname(p, ln, "v"), "", load(p, cell, "relaxed"), ln), assign(p, lname(p, ln, "w"), "", node(p, N_BINOP, 0, word_ref(p, "&"), 0, lname(p, ln, "v"), imm(p, 2), 0), ln))
    var inner: u64 = loop_node(p, wbody, cond(p, lname(p, ln, "w"), "!=", imm(p, 0), ln), ln, role)
    var wait: u64 = if_node(p, cond(p, lname(p, ln, "w"), "!=", imm(p, 0), ln), inner, ln)
    var tbody: u64 = list3(p, assign(p, lname(p, ln, "v"), "", load(p, cell, "relaxed"), ln), assign(p, lname(p, ln, "w"), "", node(p, N_BINOP, 0, word_ref(p, "&"), 0, lname(p, ln, "v"), imm(p, 2), 0), ln), wait)
    tbody = list3(p, tbody, assign(p, lname(p, ln, "nv"), "", node(p, N_BINOP, 0, word_ref(p, "+"), 0, lname(p, ln, "v"), imm(p, step), 0), ln), assign(p, lname(p, ln, "ok"), "", imm(p, 0), ln))
    var out: u64 = list3(p, decl(p, ln, "v", "u64"), decl(p, ln, "w", "u64"), decl(p, ln, "nv", "u64"))
    out = append(p, out, decl(p, ln, "ok", "bool"))
    if (!writer) {
        tbody = append(p, tbody, assign(p, lname(p, ln, "ok"), "", atomic(p, "cas", list3(p, clone(p, cell), lname(p, ln, "v"), lname(p, ln, "nv")), "acquire", "acquire"), ln))
        var take: u64 = loop_node(p, tbody, cond(p, lname(p, ln, "ok"), "==", imm(p, 0), ln), ln, "prise en lecture")
        var give: u64 = effect(p, atomic(p, "atomic_add", append(p, clone(p, cell), imm(p, 18446744073709551612)), "release", "release"), end)
        return append(p, append(p, append(p, out, take), body), give)
    }
    tbody = append(p, tbody, assign(p, lname(p, ln, "ok"), "", atomic(p, "cas", list3(p, clone(p, cell), lname(p, ln, "v"), lname(p, ln, "nv")), "relaxed", ""), ln))
    var claim: u64 = loop_node(p, tbody, cond(p, lname(p, ln, "ok"), "==", imm(p, 0), ln), ln, "l'écrivain s'annonce")
    var drained: u64 = assign(p, lname(p, ln, "v"), "", atomic(p, "atomic_load", clone(p, cell), "acquire", "acquire"), ln)
    var rbody: u64 = append(p, pause_at(p, ln), assign(p, lname(p, ln, "v"), "", load(p, cell, "acquire"), ln))
    var rl: u64 = loop_node(p, rbody, cond(p, lname(p, ln, "v"), "!=", imm(p, 2), ln), ln, "attente des lecteurs")
    var readers: u64 = if_node(p, cond(p, lname(p, ln, "v"), "!=", imm(p, 2), ln), rl, ln)
    var give2: u64 = store(p, cell, imm(p, 0), "release", end, "release")
    out = list3(p, out, claim, drained)
    out = append(p, out, readers)
    return append(p, append(p, out, body), give2)
}

// comptime assert : le message de refus, dans la table des contrats (un N_STR seul)
fn attach_refusal(p: ptr<P>, id: u64, msg: u64) {
    attach(p, id, node(p, N_STR, 0, msg, 0, 0, 0, 0))
}

fn bname(p: ptr<P>, ln: u64, x: slice<u8>) -> u64 {
    return node(p, N_NAME, 0, text_of_name(p, ln, "barrier", x), 0, 0, 0, 0)
}

fn barrier(p: ptr<P>, cell: u64, n: u64, ln: u64) -> u64 {
    var gen: u64 = clone(p, cell)              // b[i + 1] : la génération
    set(p, gen, 4, node(p, N_BINOP, 0, word_ref(p, "+"), 0, get(p, gen, 4), imm(p, 1), 0))
    var lp: u64 = append(p, pause_at(p, ln), assign(p, bname(p, ln, "cur"), "", load(p, gen, "acquire"), ln))
    var spin: u64 = loop_node(p, lp, cond(p, bname(p, ln, "cur"), "==", bname(p, ln, "g"), ln), ln, "attente de la barrière")
    var wait: u64 = if_node(p, cond(p, bname(p, ln, "cur"), "==", bname(p, ln, "g"), ln), spin, ln)
    var flip: u64 = list3(p, store(p, cell, imm(p, 0), "relaxed", ln, ""), assign(p, bname(p, ln, "cur"), "", node(p, N_BINOP, 0, word_ref(p, "+"), 0, bname(p, ln, "g"), imm(p, 1), 0), ln), store(p, gen, bname(p, ln, "cur"), "release", ln, ""))
    var other: u64 = append(p, assign(p, bname(p, ln, "cur"), "", load(p, gen, "acquire"), ln), wait)
    var arrive: u64 = node(p, N_IF, ln, NIL, 0, cond(p, bname(p, ln, "k"), "==", bname(p, ln, "last"), ln), flip, other)
    var out: u64 = NIL
    out = append(p, out, node(p, N_VARDECL, ln, text_of_name(p, ln, "barrier", "g"), word_ref(p, "u64"), NIL, 0, 0))
    out = append(p, out, node(p, N_VARDECL, ln, text_of_name(p, ln, "barrier", "k"), word_ref(p, "u64"), NIL, 0, 0))
    out = append(p, out, node(p, N_VARDECL, ln, text_of_name(p, ln, "barrier", "last"), word_ref(p, "u64"), NIL, 0, 0))
    out = append(p, out, node(p, N_VARDECL, ln, text_of_name(p, ln, "barrier", "cur"), word_ref(p, "u64"), NIL, 0, 0))
    out = append(p, out, assign(p, bname(p, ln, "g"), "", load(p, gen, "acquire"), ln))
    out = append(p, out, assign(p, bname(p, ln, "last"), "", node(p, N_BINOP, 0, word_ref(p, "-"), 0, n, imm(p, 1), 0), ln))
    out = append(p, out, assign(p, bname(p, ln, "k"), "", atomic(p, "atomic_add", append(p, clone(p, cell), imm(p, 1)), "seq_cst", "barrier"), ln))
    return append(p, out, arrive)
}

// stack12.sp
fn text_of_name(p: ptr<P>, ln: u64, head: slice<u8>, x: slice<u8>) -> u64 {
    var m: u64 = mark(p)
    put_str(p, head)
    put_number(p, ln)
    put_byte(p, '.')
    put_str(p, x)
    return since(p, m)
}

// un tableau on stack dans ce corps (parser.py, _has_stack_array)
fn takes_stack(p: ptr<P>, body: u64) -> bool {
    var st: u64 = body
    while (st != NIL) {
        var kd: u64 = get(p, st, 0)
        if (kd == N_ASSIGN) {
            var v: u64 = get(p, st, 5)
            if (get(p, v, 0) == N_ATOMIC) {
                var vt: slice<u8> = text_of(p, get(p, v, 2))
                if (word_is(vt, "stack_alloc")) {
                    return 1
                }
            }
        }
        if (kd == N_IF && (takes_stack(p, get(p, st, 5)) || takes_stack(p, get(p, st, 6)))) {
            return 1
        }
        if ((kd == N_WHILE || kd == N_LOOP || kd == N_DEFER) && takes_stack(p, get(p, st, 5))) {
            return 1
        }
        if ((kd == N_FOR || kd == N_FOREACH) && takes_stack(p, get(p, st, 6))) {
            return 1
        }
        if (kd == N_MATCH) {
            var arm: u64 = get(p, st, 5)
            while (arm != NIL) {
                if (takes_stack(p, get(p, arm, 5))) {
                    return 1
                }
                arm = get(p, arm, 7)
            }
        }
        st = get(p, st, 7)
    }
    return 0
}

fn statement(p: ptr<P>) -> u64 {
    var st: u64 = statement_core(p)
    end_line(p)
    return st
}

// une instruction, sans sa fin de ligne
fn statement_core(p: ptr<P>) -> u64 {
    var ln: u64 = line(p)
    var st: u64 = NIL
    if (is(p, "@") && is_at(p, p[0].at + 1, "opt")) {   // @opt(licm) avant une boucle (parser.py, opt_stmt)
        var oat: u64 = p[0].at
        next(p)
        next(p)
        var opass: u64 = opt_passes(p)
        end_line(p)
        var loops: bool = 0
        if (is(p, "while") || is(p, "for") || is(p, "do") || is_reduction(p) || is_expect(p)) {
            loops = 1
        }
        if (is(p, "@") && (is_at(p, p[0].at + 1, "opt") || is_at(p, p[0].at + 1, "vectorize") || is_at(p, p[0].at + 1, "threaded"))) {
            loops = 1
        }
        if (!loops) {
            refuse_at(p, oat, "@opt(...) : avant une fonction ou une boucle ; pour un bloc, opt(...) { ... }")
        }
        var held: u64 = statement_core(p)
        var omark: u64 = node(p, N_OPTMODE, ln, 0, 0, opass, 0, 0)
        return append(p, append(p, omark, held), node(p, N_OPTMODE, ln, 0, 0, NIL, 0, 0))
    }
    if (is_opt_block(p)) {                     // opt(licm) { ... } : ses instructions entre deux marques
        next(p)
        var bpass: u64 = opt_passes(p)
        var inner: u64 = block(p)
        var bmark: u64 = node(p, N_OPTMODE, ln, 0, 0, bpass, 0, 0)
        return append(p, append(p, bmark, inner), node(p, N_OPTMODE, ln, 0, 0, NIL, 0, 0))
    }
    if (is_expect(p)) {                        // @expect(...) avant une boucle : les siens, sa ligne la première
        var list: u64 = NIL
        while (is_expect(p)) {
            var eln: u64 = line(p)
            next(p)
            list = append(p, list, expectation(p, eln))
            end_line(p)
        }
        var reduced: bool = is_reduction(p)
        if (!(is(p, "while") || is(p, "for") || is(p, "do") || is(p, "scope") || reduced)) {
            fail(p)
        }
        var scoped: bool = is(p, "scope")
        var loop: u64 = statement_core(p)
        var tail: u64 = last_of(p, loop)
        if (!reduced && get(p, tail, 0) == N_IF) {  // for (; c; pas) : if (c) { do ... }, les siens sur la boucle
            set(p, tail, 1, ln)
            set(p, get(p, tail, 5), 1, ln)
            attach(p, get(p, tail, 5), list)
            return loop
        }
        if (scoped || get(p, loop, 0) == N_FOREACH) {  // scope, for x in : la ligne après le dernier @expect (parser.py)
            set(p, loop, 1, get(p, last_of(p, list), 1) + 1)
        } else if (reduced) {                  // une réduction garde sa ligne
        } else {
            set(p, loop, 1, ln)
        }
        attach(p, loop, list)
        return loop
    }
    if (is_branch_attr(p)) {                   // @branch(...), @cold avant un if
        var profile: u64 = NIL
        var cold: u64 = 0
        var bx: u64 = NIL
        while (is_branch_attr(p)) {
            var aln: u64 = line(p)
            next(p)
            if (accept(p, "cold")) {
                cold = 1
            } else {
                next(p)                        // branch
                profile = branch_profile(p, aln, &bx)
            }
            end_line(p)
        }
        expect(p, "if")
        var ifs: u64 = if_stmt(p, ln)
        set(p, ifs, 2, profile)
        set(p, ifs, 3, cold)
        if (bx != NIL) {                       // les contrats : sur la branche, la ligne de sa comparaison
            var at: u64 = first_line(p, get(p, ifs, 4))
            var k: u64 = bx
            while (k != NIL) {
                set(p, get(p, k, 6), 5, at)
                k = get(p, k, 7)
            }
            attach(p, ifs, bx)
        }
        return ifs
    }
    if (other_stmt(p, ln, &st)) {
        return st
    }
    if (accept(p, "var")) {
        st = var_decl(p, ln)
    } else {
        if (accept(p, "if")) {
            st = if_stmt(p, ln)
        } else {
            if (accept(p, "while")) {
                expect(p, "(")
                var c: u64 = test(p, ln)
                expect(p, ")")
                st = node(p, N_WHILE, ln, 0, 0, c, block(p), 0)
            } else {
                if (accept(p, "for")) {
                    if (is(p, "(") && kind_at(p, p[0].at + 1) == T_NAME && is_at(p, p[0].at + 2, "in")) {
                        next(p)                // for (x in g(a)) { } : le corps du générateur copié
                        var gvar: u64 = dotted(p)
                        expect(p, "in")
                        var gcall: u64 = await_call(p)
                        expect(p, ")")
                        st = node(p, N_GENFOR, ln, gvar, 0, gcall, block(p), 0)
                    } else if (kind(p) == T_NAME || is(p, "&") || (is(p, "(") && ((kind_at(p, p[0].at + 1) == T_NAME && is_at(p, p[0].at + 2, ",")) || is_at(p, p[0].at + 1, "&")))) {
                        st = for_each(p, ln)
                    } else {
                        st = for_stmt(p, ln)
                    }
                } else {
                    if (accept(p, "return")) {
                        st = return_stmt(p, ln)
                    } else {
                        if (is_mode(p)) {       // inline f(x), noinline call f
                            st = mode_stmt(p, ln)
                        } else if (call_ahead(p) && !is(p, "break") && !is(p, "continue")) {
                            var name: u64 = dotted(p)
                            next(p)
                            var e: u64 = call(p, name)
                            if (accept(p, "?")) {      // check(x)? seul : la valeur jetée dans _
                                if (get(p, e, 0) != N_FNCALL) {
                                    fail(p)
                                }
                                var under: u64 = node(p, N_NAME, 0, word_ref(p, "_"), 0, 0, 0, 0)
                                st = node(p, N_ASSIGN, ln, word_ref(p, ""), 0, under, node(p, N_TRY, ln, 0, 0, e, 0, 0), 0)
                            } else if (kind(p) == T_OP && !is(p, "}")) {
                                var ft: slice<u8> = text_of(p, get(p, e, 2))  // field(p, f) = x : un champ de struct (fieldloops.py)
                                if (get(p, e, 0) != N_FNCALL || !word_is(ft, "field") || count(p, get(p, e, 4)) != 2) {
                                    fail(p)
                                }
                                st = assigned(p, ln, e)
                            } else {
                                st = call_statement(p, ln, e)
                            }
                        } else {
                            if (kind(p) == T_NAME && is_at(p, p[0].at + 1, ",")) {
                                st = multi_assign(p, ln)
                            } else {
                                st = simple_stmt(p)
                            }
                        }
                    }
                }
            }
        }
    }
    return st
}

// f(x) seul : CallStmt ; une opération atomique, Assign((), "", op)
fn call_statement(p: ptr<P>, ln: u64, e: u64) -> u64 {
    if (get(p, e, 0) == N_ATOMIC) {
        var nothing: u64 = node(p, N_VALUES, 0, 0, 0, NIL, 0, 0)
        return node(p, N_ASSIGN, ln, word_ref(p, ""), 0, nothing, e, 0)
    }
    return node(p, N_CALLSTMT, ln, 0, 0, e, 0, 0)
}

// do, defer, unsafe, match, assert : 1 et l'instruction dans out, 0 sinon
fn other_stmt(p: ptr<P>, ln: u64, out: ptr<u64>) -> bool {
    if (is(p, "comptime") && is_at(p, p[0].at + 1, "if")) {  // comptime if (c) { } : choisi à la compilation
        next(p)
        next(p)
        out[0] = comptime_if(p, ln)
        return 1
    }
    if (is(p, "comptime") && is_at(p, p[0].at + 1, "for")) {  // comptime for r in 0..MR { }
        next(p)
        next(p)
        var cv: u64 = dotted(p)
        expect(p, "in")
        if (is(p, "fields") && is_at(p, p[0].at + 1, "(")) {  // comptime for f in fields(T) : of
            next(p)
            next(p)
            var of: u64 = dotted(p)
            expect(p, ")")
            var cf: u64 = node(p, N_CFOR, ln, cv, NIL, imm(p, 0), imm(p, 0), block(p))
            put_extra(p, cf, of)
            out[0] = cf
            return 1
        }
        var clo: u64 = gexpr(p, 0)
        expect(p, "..")
        var chi: u64 = gexpr(p, 0)
        var cstep: u64 = NIL
        if (is(p, "step")) {
            next(p)
            cstep = gexpr(p, 0)
        }
        out[0] = node(p, N_CFOR, ln, cv, cstep, clo, chi, block(p))
        return 1
    }
    if ((is(p, "overflow") || is(p, "bounds")) && is_at(p, p[0].at + 1, "(")) {  // overflow(wrap) { }
        var what: u64 = word_ref(p, "OverflowMode")
        if (is(p, "bounds")) {
            what = word_ref(p, "BoundsMode")
        }
        next(p)
        next(p)
        var mode: u64 = dotted(p)
        expect(p, ")")
        var mbody: u64 = block(p)
        var first: u64 = node(p, N_MODE, ln, what, mode, 0, 0, 0)
        var last: u64 = node(p, N_MODE, ln, what, word_ref(p, "end"), 0, 0, 0)
        out[0] = append(p, append(p, first, mbody), last)
        return 1
    }
    if (is_reduction(p)) {
        out[0] = reduction(p, ln)
        return 1
    }
    if (accept(p, "await")) {                  // await until(c), await g(x)
        if (is(p, "until") && is_at(p, p[0].at + 1, "(")) {
            next(p)
            next(p)
            var ac: u64 = bcond(p)
            expect(p, ")")
            out[0] = node(p, N_AWAIT, ln, NONE, 0, NIL, ac, 0)
        } else {
            out[0] = node(p, N_AWAIT, ln, NONE, 0, await_call(p), NIL, 0)
        }
        return 1
    }
    if (kind(p) == T_NAME && is_at(p, p[0].at + 1, "=") && is_at(p, p[0].at + 2, "await")) {  // y = await g(x)
        var into: u64 = renamed(p, dotted(p))
        next(p)
        next(p)
        out[0] = node(p, N_AWAIT, ln, into, 0, await_call(p), NIL, 0)
        return 1
    }
    if (accept(p, "yield")) {                  // yield v : dans un gen fn
        out[0] = node(p, N_YIELD, ln, 0, 0, expr(p), 0, 0)
        return 1
    }
    if (is(p, "comptime") && is_at(p, p[0].at + 1, "assert")) {  // comptime assert(c, "message")
        next(p)
        next(p)
        expect(p, "(")
        var tc: u64 = bcond(p)
        expect(p, ",")
        if (kind(p) != T_STRING) {
            fail(p)
        }
        var msg: u64 = string_ref(p)
        next(p)
        expect(p, ")")
        var refused: u64 = node(p, N_IF, ln, NIL, 2, tc, NIL, NIL)
        attach_refusal(p, refused, msg)
        out[0] = refused
        return 1
    }
    if (accept(p, "labels")) {                 // labels H = [a, b] : la liste, écrite une fois (retirée)
        var tname: u64 = dotted(p)
        expect(p, "=")
        expect(p, "[")
        var lbls: u64 = NIL
        while (1 == 1) {
            lbls = append(p, lbls, node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0))
            if (!accept(p, ",")) {
                break
            }
        }
        expect(p, "]")
        var tp: u64 = node(p, N_PAIR, 0, tname, lbls, 0, 0, 0)
        set(p, tp, 7, p[0].tables)
        p[0].tables = tp
        out[0] = NIL
        return 1
    }
    if (accept(p, "goto")) {                   // goto (op) [a, b], goto (op) H
        expect(p, "(")
        var gv: u64 = expr(p)
        expect(p, ")")
        var targets: u64 = NIL
        if (accept(p, "[")) {
            while (1 == 1) {
                targets = append(p, targets, node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0))
                if (!accept(p, ",")) {
                    break
                }
            }
            expect(p, "]")
        } else {
            var table: u64 = dotted(p)
            var tk: u64 = p[0].tables
            while (tk != NIL && !same_text(p, get(p, tk, 2), table)) {
                tk = get(p, tk, 7)
            }
            if (tk == NIL) {
                fail(p)
            }
            var l: u64 = get(p, tk, 3)
            while (l != NIL) {
                targets = append(p, targets, node(p, N_NAME, 0, get(p, l, 2), 0, 0, 0, 0))
                l = get(p, l, 7)
            }
        }
        out[0] = node(p, N_GOTO, ln, 0, 0, gv, targets, 0)
        return 1
    }
    if (is(p, "@") && is_at(p, p[0].at + 1, "copy")) {  // @copy puis p[i] = q[j] : copié exprès
        next(p)
        next(p)
        end_line(p)
        if (is(p, "@")) {                      // "@copy" _NL assign : pas un second @copy (lark s'arrête là)
            fail(p)
        }
        var cp: u64 = statement_core(p)        // unsafe { p[i] = q[j] } sur une ligne : l'affectation
        if (get(p, cp, 0) != N_ASSIGN) {
            fail(p)
        }
        set(p, cp, 2, word_ref(p, "copy"))
        out[0] = cp
        return 1
    }
    if (is(p, "@") && is_at(p, p[0].at + 1, "threaded")) {  // @threaded while : chaque bras recopie le dispatch
        next(p)
        next(p)
        end_line(p)
        var tln: u64 = line(p)
        var tx: u64 = NIL
        while (is_expect(p)) {
            var xln: u64 = line(p)
            next(p)
            tx = append(p, tx, expectation(p, xln))
            end_line(p)
        }
        expect(p, "while")
        expect(p, "(")
        var tc: u64 = bcond(p)
        expect(p, ")")
        var tw: u64 = node(p, N_WHILE, tln, 2, 1, tc, block(p), 0)
        attach(p, tw, tx)
        out[0] = tw
        return 1
    }
    if (is(p, "sstack") && is_at(p, p[0].at + 1, "{")) {  // sstack { } : SStack, sa fin
        next(p)
        var ssb: u64 = block(p)
        var ssend: u64 = line(p)
        if (kind(p) == T_NL) {
            ssend = get_line(p, p[0].at + 1)
        }
        out[0] = node(p, N_SSTACK, ln, 0, 0, ssb, ssend, 0)
        return 1
    }
    if (is(p, "stack") && is_at(p, p[0].at + 1, "{")) {  // stack { } : un bloc ; la pile rendue s'il en prend
        next(p)
        var sbody: u64 = block(p)
        var send: u64 = line(p)
        if (kind(p) == T_NL) {
            send = get_line(p, p[0].at + 1)
        }
        var always: u64 = cond(p, imm(p, 1), "==", imm(p, 1), ln)
        if (takes_stack(p, sbody)) {
            var spname: u64 = text_of_name(p, ln, "stack", "sp")
            var restore: u64 = effect(p, atomic(p, "stack_restore", node(p, N_NAME, 0, spname, 0, 0, 0, 0), "seq_cst", ""), send)
            var head: u64 = node(p, N_VARDECL, ln, spname, word_ref(p, "u64"), NIL, 0, 0)
            head = append(p, head, assign(p, node(p, N_NAME, 0, spname, 0, 0, 0, 0), "", atomic(p, "stack_save", NIL, "seq_cst", ""), ln))
            head = append(p, head, node(p, N_DEFER, ln, 0, 0, restore, 0, 0))
            sbody = append(p, head, sbody)
        }
        out[0] = node(p, N_IF, ln, NIL, 4, always, sbody, NIL)
        return 1
    }
    if (is(p, "barrier") && is_at(p, p[0].at + 1, "(")) {  // barrier(b[i], n) @tree(k, id) : barrier_tree(&b[i], n, k, id)
        next(p)
        next(p)
        var bcell: u64 = named(p)
        expect(p, ",")
        var bn: u64 = expr(p)
        expect(p, ")")
        if (!is(p, "@")) {                     // barrier(b[i], n) : sense-reversing (parser.py, _barrier)
            out[0] = barrier(p, bcell, bn, ln)
            return 1
        }
        expect(p, "@")
        expect(p, "tree")
        expect(p, "(")
        var bk: u64 = expr(p)
        expect(p, ",")
        var bid: u64 = expr(p)
        expect(p, ")")
        var bargs: u64 = list3(p, node(p, N_REF, 0, 0, 0, bcell, 0, 0), bn, bk)
        bargs = append(p, bargs, bid)
        out[0] = node(p, N_CALLSTMT, ln, 0, 0, node(p, N_FNCALL, 0, word_ref(p, "barrier_tree"), 0, bargs, 0, 0), 0, 0)
        return 1
    }
    if (is(p, "@") && is_at(p, p[0].at + 1, "vectorize")) {  // @vectorize [(unroll = k)] avant un while
        next(p)
        next(p)
        var unroll: u64 = 1
        if (accept(p, "(")) {
            expect(p, "unroll")
            expect(p, "=")
            if (kind(p) != T_INT) {
                fail(p)
            }
            unroll = int_value(p)
            next(p)
            expect(p, ")")
        }
        end_line(p)
        var wln: u64 = line(p)
        var wx: u64 = NIL
        while (is_expect(p)) {                 // les @expect de la boucle : sa ligne, celle du premier
            var xln: u64 = line(p)
            next(p)
            wx = append(p, wx, expectation(p, xln))
            end_line(p)
        }
        expect(p, "while")
        expect(p, "(")
        var wc: u64 = bcond(p)
        expect(p, ")")
        var vw: u64 = node(p, N_WHILE, wln, 1, unroll, wc, block(p), 0)
        attach(p, vw, wx)
        out[0] = vw
        return 1
    }
    if (accept(p, "comptime")) {               // comptime MR = 6
        var cname: u64 = dotted(p)
        var ck: u64 = NONE
        if (accept(p, ":")) {
            ck = parse_kind(p)
        }
        expect(p, "=")
        out[0] = node(p, N_CLET, ln, cname, 0, value(p), ck, 0)
        return 1
    }
    if (is(p, "lock") && is_at(p, p[0].at + 1, "(")) {  // lock(m[0]) { ... } : une section critique
        next(p)
        out[0] = lock_stmt(p, ln)
        return 1
    }
    if (accept(p, "do")) {                     // do { ... } while (c)
        var body: u64 = block(p)
        expect(p, "while")
        expect(p, "(")
        var c: u64 = bcond(p)
        expect(p, ")")
        out[0] = node(p, N_LOOP, ln, 0, 0, c, body, 0)
        return 1
    }
    if (accept(p, "defer")) {                  // defer { ... }, defer f(x)
        if (is(p, "{")) {
            out[0] = node(p, N_DEFER, ln, 0, 0, block(p), 0, 0)
            return 1
        }
        var cln: u64 = line(p)
        if (is_mode(p)) {                      // defer inline f(x) (mode_call_stmt)
            var mc: u64 = mode_call(p)
            if (is(p, "?")) {
                fail(p)
            }
            out[0] = node(p, N_DEFER, ln, 0, 0, node(p, N_CALLSTMT, cln, 0, 0, mc, 0, 0), 0, 0)
            return 1
        }
        if (kind(p) != T_NAME) {
            fail(p)
        }
        var name: u64 = dotted(p)              // lark : le nom (a.b) lu, l'erreur au lexème qui suit
        if (!is(p, "(")) {
            fail(p)
        }
        next(p)
        var e: u64 = call(p, name)
        var dst: u64 = NIL
        if (accept(p, "?")) {                  // defer check(x)? : la valeur jetée dans _ (try_stmt)
            if (get(p, e, 0) != N_FNCALL) {
                fail(p)
            }
            var under: u64 = node(p, N_NAME, 0, word_ref(p, "_"), 0, 0, 0, 0)
            dst = node(p, N_ASSIGN, cln, word_ref(p, ""), 0, under, node(p, N_TRY, cln, 0, 0, e, 0, 0), 0)
        } else {
            dst = call_statement(p, cln, e)
        }
        out[0] = node(p, N_DEFER, ln, 0, 0, dst, 0, 0)
        return 1
    }
    if (is(p, "unsafe") && is_at(p, p[0].at + 1, "{") && kind_at(p, p[0].at + 2) != T_NL) {  // unsafe { stmt }
        next(p)
        next(p)
        var one: u64 = statement_core(p)
        expect(p, "}")
        p[0].one_line = append(p, p[0].one_line, node(p, N_PAIR, 0, ln, ln, 0, 0, 0))
        out[0] = one
        return 1
    }
    if (is(p, "unsafe") && is_at(p, p[0].at + 1, "{")) {  // ses instructions sur place, ses lignes dans la fonction
        next(p)
        next(p)
        end_line(p)
        var head: u64 = NIL
        while (!is(p, "}")) {
            if (kind(p) == T_END) {
                fail(p)
            }
            head = append(p, head, statement(p))
        }
        p[0].unsafes = append(p, p[0].unsafes, node(p, N_PAIR, 0, ln, line(p), 0, 0, 0))
        next(p)
        out[0] = head
        return 1
    }
    if (accept(p, "scope")) {                  // scope { spawn(...) f(x) }
        var body: u64 = block(p)
        var end: u64 = line(p)
        if (kind(p) == T_NL) {
            end = get_line(p, p[0].at + 1)
        }
        out[0] = node(p, N_SCOPE, ln, 0, 0, body, end, 0)
        return 1
    }
    if (accept(p, "spawn")) {                  // spawn(stack = 65536) f(a, &x)
        var opts: u64 = options(p)
        if (kind(p) != T_NAME || !is_at(p, p[0].at + 1, "(")) {
            fail(p)
        }
        var name: u64 = dotted(p)
        next(p)
        out[0] = node(p, N_SPAWN, ln, 0, 0, call(p, name), opts, 0)
        return 1
    }
    if (accept(p, "parallel")) {               // parallel(threads = 8) for ...
        var pat: u64 = p[0].at - 1
        var popts: u64 = options(p)
        var fln: u64 = line(p)
        expect(p, "for")
        var loop: u64 = NIL
        if (kind(p) == T_NAME || is(p, "&") || (is(p, "(") && ((kind_at(p, p[0].at + 1) == T_NAME && is_at(p, p[0].at + 2, ",")) || is_at(p, p[0].at + 1, "&")))) {
            loop = for_each(p, fln)
        } else {
            loop = for_stmt(p, fln)
            if (get(p, loop, 0) != N_FOR) {    // for (; c; pas) : un if (#722)
                refuse_at(p, pat, "parallel for : son init et son pas, for (i = a; i < b; i += 1)")
            }
        }
        out[0] = node(p, N_PARALLEL, ln, 0, 0, popts, loop, 0)
        return 1
    }
    if (accept(p, "match")) {
        var assume: u64 = 0
        if (accept(p, "assume")) {             // match assume (op) : une hypothèse écrite, aucune borne testée
            assume = 1
            UNPORTED = 5
        }
        expect(p, "(")
        var v: u64 = expr(p)
        expect(p, ")")
        expect(p, "{")
        end_line(p)
        var arms: u64 = NIL
        while (!is(p, "}")) {
            var aln: u64 = line(p)
            var values: u64 = NIL
            if (!accept(p, "else")) {
                values = expr(p)
                while (accept(p, ",")) {
                    values = append(p, values, expr(p))
                }
            }
            expect(p, "=>")
            var body: u64 = block(p)
            end_line(p)
            arms = append(p, arms, node(p, N_ARM, aln, 0, 0, values, body, 0))
        }
        next(p)
        out[0] = node(p, N_MATCH, ln, 0, 0, v, arms, 0)
        if (assume == 1) {
            put_more(p, out[0], 1)
        }
        return 1
    }
    if (is(p, "assert") && is_at(p, p[0].at + 1, "(")) {
        next(p)
        next(p)
        var v: u64 = value(p)
        expect(p, ")")
        if (p[0].in_test == 0) {                // l'erreur du transformeur (parser.py, assert_stmt)
            refuse_line(p, ln, "assert : seulement dans un bloc test (test \"nom\" { ... })")
        }
        out[0] = node(p, N_ASSERT, ln, 0, 0, v, 0, 0)
        return 1
    }
    return 0
}

// (nom = valeur, ...) : des N_PAIR ; pin = ecore(*) : l'appel sans argument
fn options(p: ptr<P>) -> u64 {
    expect(p, "(")
    var opts: u64 = NIL
    while (1 == 1) {
        var name: u64 = dotted(p)
        expect(p, "=")
        var v: u64 = NIL
        if (kind(p) == T_NAME && is_at(p, p[0].at + 1, "(") && is_at(p, p[0].at + 2, "*")) {
            var f: u64 = dotted(p)
            next(p)
            next(p)
            expect(p, ")")
            v = node(p, N_FNCALL, 0, f, 0, NIL, 0, 0)
        } else {
            v = expr(p)
        }
        opts = append(p, opts, node(p, N_PAIR, 0, name, v, 0, 0, 0))
        if (!accept(p, ",")) {
            break
        }
    }
    expect(p, ")")
    return opts
}

// for x in s, for &x in s, for (i, x) in enumerate(s), for i in lo..hi
fn for_each(p: ptr<P>, ln: u64) -> u64 {
    var h: [u64; 4]
    iteration(p, &h[0])
    var opts: u64 = NIL
    while (accept(p, ",")) {                   // for i in 0..n, unroll = 4 { }
        var oname: u64 = dotted(p)
        expect(p, "=")
        var ov: u64 = NIL
        if (kind(p) == T_INT) {
            ov = imm(p, int_value(p))
            next(p)
        } else {
            ov = node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0)
        }
        opts = append(p, opts, node(p, N_PAIR, 0, oname, ov, 0, 0, 0))
    }
    var body: u64 = block(p)
    var fe: u64 = NIL
    if (h[1] != NIL) {
        fe = node(p, N_FOREACH, ln, NONE, h[1], h[2], h[3], body)
    } else {
        fe = node(p, N_FOREACH, ln, h[0], NIL, h[2], h[3], body)
    }
    if (opts != NIL) {
        put_extra(p, fe, opts)
    }
    return fe
}

// x in a, (i, x) in enumerate(a), i in lo..hi : h[0] l'indice, h[1] l'Iter ou NIL, h[2] lo, h[3] hi
fn iteration(p: ptr<P>, h: ptr<u64>) {
    var binds: u64 = NIL
    var tuple: bool = accept(p, "(")
    while (1 == 1) {
        var by_ref: u64 = 0
        if (accept(p, "&")) {
            by_ref = 1
        }
        if (kind(p) != T_NAME) {
            fail(p)
        }
        var name: u64 = dotted(p)
        binds = append(p, binds, node(p, N_PAIR, 0, name, by_ref, 0, 0, 0))
        if (!tuple || !accept(p, ",")) {
            break
        }
    }
    if (tuple) {
        expect(p, ")")
    }
    expect(p, "in")
    if (kind(p) == T_NAME && !is_at(p, p[0].at + 1, "..") && !is_at(p, p[0].at + 1, ".")) {
        var src: u64 = NIL
        var seqs: u64 = NIL
        var first: u64 = dotted(p)
        var by: u64 = 0
        if (is(p, "<") && kind_at(p, p[0].at + 1) == T_INT && is_at(p, p[0].at + 2, ">")) {
            next(p)                            // chunks<8>(a) : k
            by = int_value(p)
            next(p)
            next(p)
        }
        if (accept(p, "(")) {                  // enumerate(a), zip(a, b)
            src = first
            while (1 == 1) {
                seqs = append(p, seqs, node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0))
                if (!accept(p, ",")) {
                    break
                }
            }
            expect(p, ")")
        } else {
            src = word_ref(p, "each")
            seqs = node(p, N_NAME, 0, first, 0, 0, 0, 0)
        }
        h[0] = word_ref(p, "")
        var when: u64 = NIL
        if (accept(p, "if")) {                 // for x in a if x > 0 : les éléments qui passent (un masque)
            when = argument(p)
        }
        h[1] = node(p, N_ITER, 0, src, when, seqs, binds, by)
        h[2] = imm(p, 0)
        h[3] = imm(p, 0)
        return
    }
    h[2] = atom(p)                             // lo..hi
    expect(p, "..")
    h[3] = atom(p)
    h[0] = get(p, binds, 2)
    h[1] = NIL
}

// s = sum(i in 0..n, unroll = 4) a[i] * b[i] : une réduction déclarative
fn is_reduction(p: ptr<P>) -> bool {
    var k: u64 = p[0].at
    if (kind_at(p, k) != T_NAME || !is_at(p, k + 1, "=") || kind_at(p, k + 2) != T_NAME || !is_at(p, k + 3, "(")) {
        return 0
    }
    if (kind_at(p, k + 4) == T_NAME && is_at(p, k + 5, "in")) {
        return 1
    }
    return is_at(p, k + 4, "(") && kind_at(p, k + 5) == T_NAME && is_at(p, k + 6, ",")
}

fn reduction(p: ptr<P>, ln: u64) -> u64 {
    var target: u64 = renamed(p, dotted(p))
    expect(p, "=")
    var rkind: u64 = dotted(p)
    expect(p, "(")
    var h: [u64; 4]
    iteration(p, &h[0])
    var opts: u64 = NIL
    while (accept(p, ",")) {                   // unroll = 4, tail = none
        var oname: u64 = dotted(p)
        expect(p, "=")
        var ov: u64 = NIL
        if (kind(p) == T_INT) {
            ov = imm(p, int_value(p))
            next(p)
        } else {
            ov = node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0)
        }
        opts = append(p, opts, node(p, N_PAIR, 0, oname, ov, 0, 0, 0))
    }
    expect(p, ")")
    var body: u64 = argument(p)                // count(i in 0..n) a[i] > b[i] : une comparaison
    var more: u64 = node(p, N_RED2, 0, opts, body, rkind, h[1], 0)
    return node(p, N_RED, ln, target, h[0], h[2], h[3], more)
}

// q, r = f(x)
fn multi_assign(p: ptr<P>, ln: u64) -> u64 {
    var names: u64 = NIL
    while (1 == 1) {
        var name: u64 = renamed(p, dotted(p))
        names = append(p, names, node(p, N_NAME, 0, name, 0, 0, 0, 0))
        if (!accept(p, ",")) {
            break
        }
    }
    expect(p, "=")
    var tuple: u64 = node(p, N_VALUES, 0, 0, 0, names, 0, 0)
    return node(p, N_ASSIGN, ln, word_ref(p, ""), 0, tuple, value(p), 0)
}

// for (...) a-t-il un pas ? le lexème avant sa « ) » n'est pas « ; »
fn for_stepped(p: ptr<P>) -> bool {
    var k: u64 = p[0].at + 1
    var depth: u64 = 1
    while (kind_at(p, k) != T_END) {
        if (is_at(p, k, "(")) {
            depth += 1
        } else if (is_at(p, k, ")")) {
            depth -= 1
            if (depth == 0) {
                return !is_at(p, k - 1, ";")
            }
        }
        k += 1
    }
    return 1
}

// for (init; c; pas) ; for (; c; pas) et for (init; c; ) (#722) : `if (c) { do ... }`, le pas au
// latch de la boucle (parser.cfor_stmt), précédé de init s'il y en a un
fn for_stmt(p: ptr<P>, ln: u64) -> u64 {
    var stepped: bool = for_stepped(p)
    expect(p, "(")
    if (stepped) {                             // sans pas, son var est déclaré dans le bloc qui l'entoure (scopes.py)
        open_block(p)
    }
    var init: u64 = NIL
    var iln: u64 = line(p)
    if (accept(p, "var")) {
        var name: u64 = dotted(p)
        expect(p, ":")
        var k: u64 = parse_kind(p)
        expect(p, "=")
        var v: u64 = expr(p)
        init = node(p, N_VARDECL, iln, declare(p, name), k, v, 0, 0)
    } else if (!is(p, ";")) {
        init = assignment(p, iln)
    }
    expect(p, ";")
    var c: u64 = bcond(p)
    expect(p, ";")
    var step: u64 = NIL
    if (!is(p, ")")) {
        step = assignment(p, line(p))
    }
    expect(p, ")")
    var body: u64 = block(p)
    if (stepped) {
        close_block(p)
    }
    if (init == NIL || step == NIL) {
        var loop: u64 = node(p, N_LOOP, ln, 0, 0, c, body, step)
        return append(p, init, if_node(p, clone(p, c), loop, ln))
    }
    return node(p, N_FOR, ln, init, 0, c, step, body)
}

fn return_stmt(p: ptr<P>, ln: u64) -> u64 {
    if (kind(p) == T_NL) {
        return node(p, N_RETURN, ln, 0, 0, NIL, 0, 0)
    }
    if (is(p, "tail") && kind_at(p, p[0].at + 1) == T_NAME) {  // return tail f(x) : un saut
        next(p)
        var tc: u64 = await_call(p)
        set(p, tc, 3, word_ref(p, "tail"))
        return node(p, N_RETURN, ln, 0, 0, tc, 0, 0)
    }
    if (is(p, "(")) {                          // return (a, b), ou une expression entre ()
        var back: u64 = p[0].at
        next(p)
        var first: u64 = expr(p)
        if (accept(p, ",")) {
            var items: u64 = first
            items = append(p, items, expr(p))
            while (accept(p, ",")) {
                items = append(p, items, expr(p))
            }
            expect(p, ")")
            return node(p, N_RETURN, ln, 0, 0, node(p, N_VALUES, 0, 0, 0, items, 0, 0), 0, 0)
        }
        p[0].at = back
    }
    var c: u64 = bcond(p)
    if (bare(p, c)) {
        return node(p, N_RETURN, ln, 0, 0, get(p, c, 4), 0, 0)
    }
    var one: u64 = node(p, N_RETURN, ln, 0, 0, node(p, N_IMM, 0, 1, 0, 0, 0, 0), 0, 0)
    var zero: u64 = node(p, N_RETURN, ln, 0, 0, node(p, N_IMM, 0, 0, 0, 0, 0, 0), 0, 0)
    return append(p, node(p, N_IF, ln, 0, 0, c, one, NIL), zero)
}

// --- éléments du fichier -----------------------------------------------------------------------

// float(texte) puis repr() de Python : 1 -> 1.0, 0.020 -> 0.02, 1e-5 -> 1e-05, 2e16 -> 2e+16
fn float_repr(p: ptr<P>, s: slice<u8>) -> u64 {
    var digits: [u8; 64]
    var n: u64 = 0
    var exp: i64 = 0                           // la valeur : 0.d1d2... × 10^exp
    var k: u64 = 0
    var seen: u64 = 0                          // un chiffre non nul vu
    var point: u64 = 0
    while (k < s.len && s[k] != 'e' && s[k] != 'E') {
        var c: u8 = s[k]
        if (c == '.') {
            point = 1
        } else if (c != '_') {
            if (c != '0' || seen == 1) {
                if (n < 64) {
                    digits[n] = c
                    n += 1
                }
                seen = 1
                if (point == 0) {
                    exp += 1
                }
            } else if (point == 1) {
                exp -= 1                       // 0.00d : un zéro après la virgule, avant le premier chiffre
            }
        }
        k += 1
    }
    if (k < s.len) {                           // e-5, E+3
        k += 1
        var neg: u64 = 0
        if (k < s.len && (s[k] == '-' || s[k] == '+')) {
            if (s[k] == '-') {
                neg = 1
            }
            k += 1
        }
        var e: i64 = 0
        while (k < s.len) {
            e = e * 10 + i64(s[k]) - 48
            k += 1
        }
        if (neg == 1) {
            e = 0 - e
        }
        exp += e
    }
    while (n > 0 && digits[n - 1] == '0') {
        n -= 1
    }
    var m: u64 = mark(p)
    if (n == 0) {
        put_str(p, "0.0")
        return since(p, m)
    }
    var lead: i64 = exp - 1                    // l'exposant du premier chiffre
    if (lead >= 16 || lead < -4) {             // 1.5e-05, 2e+16
        put_byte(p, digits[0])
        if (n > 1) {
            put_byte(p, '.')
            for (var j: u64 = 1; j < n; j += 1) {
                put_byte(p, digits[j])
            }
        }
        put_byte(p, 'e')
        var a: i64 = lead
        if (a < 0) {
            put_byte(p, '-')
            a = 0 - a
        } else {
            put_byte(p, '+')
        }
        if (a < 10) {
            put_byte(p, '0')
        }
        put_number(p, u64(a))
        return since(p, m)
    }
    if (lead < 0) {                            // 0.002
        put_str(p, "0.")
        var z: i64 = lead
        while (z < -1) {
            put_byte(p, '0')
            z += 1
        }
        for (var j: u64 = 0; j < n; j += 1) {
            put_byte(p, digits[j])
        }
        return since(p, m)
    }
    var whole: u64 = u64(lead) + 1             // 17.0, 1.5, 120.25
    for (var j: u64 = 0; j < whole; j += 1) {
        if (j < n) {
            put_byte(p, digits[j])
        } else {
            put_byte(p, '0')
        }
    }
    put_byte(p, '.')
    if (n <= whole) {
        put_byte(p, '0')
    } else {
        for (var j: u64 = whole; j < n; j += 1) {
            put_byte(p, digits[j])
        }
    }
    return since(p, m)
}

// a,b : les noms d'une liste entre parenthèses, séparés par des virgules (le ( déjà lu)
fn joined(p: ptr<P>, sep: slice<u8>) -> u64 {
    var m: u64 = mark(p)
    var first: u64 = 1
    while (1 == 1) {
        if (first == 0) {
            put_str(p, sep)
        }
        first = 0
        dotted(p)                              // écrit à la suite
        if (!accept(p, ",")) {
            break
        }
    }
    expect(p, ")")
    return since(p, m)
}

// @expect(...) ou @carries(...), le @ déjà lu, sans la fin de ligne
fn expectation(p: ptr<P>, ln: u64) -> u64 {
    var zero: u64 = word_ref(p, "0.0")
    if (accept(p, "carries")) {                // @carries(i, acc) : métrique carries, les noms dans word
        expect(p, "(")
        var w: u64 = joined(p, ",")
        var x: u64 = node(p, N_EXPECT2, 0, NONE, NONE, NONE, 0, 0)
        return node(p, N_EXPECT, ln, word_ref(p, "carries"), word_ref(p, "=="), zero, w, x)
    }
    expect(p, "expect")
    expect(p, "(")
    var uarch: u64 = NONE
    if (kind(p) == T_NAME && is_at(p, p[0].at + 1, ":")) {
        uarch = dotted(p)
        next(p)
    }
    var metric: u64 = dotted(p)
    var mt: slice<u8> = text_of(p, metric)
    if (uarch == NONE && word_is(mt, "publishes") && is(p, "(")) {  // publishes(data before flag)
        next(p)
        var m: u64 = mark(p)
        dotted(p)                              // écrit à la suite
        expect(p, "before")
        put_byte(p, ',')
        dotted(p)                              // écrit à la suite
        var w: u64 = since(p, m)
        expect(p, ")")
        expect(p, ")")
        return node(p, N_EXPECT, ln, metric, NONE, zero, w, node(p, N_EXPECT2, 0, NONE, NONE, NONE, 0, 0))
    }
    if (uarch == NONE && word_is(mt, "in_register") && is(p, "(")) {  // in_register(pc, base)
        next(p)
        var w: u64 = joined(p, ",")
        expect(p, ")")
        return node(p, N_EXPECT, ln, metric, NONE, zero, w, node(p, N_EXPECT2, 0, NONE, NONE, NONE, 0, 0))
    }
    var arg: u64 = NONE
    if (accept(p, "(")) {                      // carried(t), scaling(4)
        if (kind(p) == T_INT) {
            arg = source_ref(p, p[0].at, p[0].at + 1)
            next(p)
        } else {
            arg = dotted(p)
        }
        expect(p, ")")
    }
    if (uarch == NONE && arg == NONE && is(p, ")")) {  // @expect(own_lines) : sans comparaison
        next(p)
        return node(p, N_EXPECT, ln, metric, NONE, zero, NONE, node(p, N_EXPECT2, 0, NONE, NONE, NONE, 0, 0))
    }
    if (!(is(p, "==") || is(p, "<=") || is(p, ">=") || is(p, "<") || is(p, ">") || is(p, "!="))) {
        fail(p)
    }
    var op: u64 = source_ref(p, p[0].at, p[0].at + 1)
    next(p)
    var value: u64 = zero
    var w: u64 = NONE
    if (kind(p) == T_NAME) {                   // bottleneck == ports : le mot
        w = dotted(p)
    } else {
        if (kind(p) != T_INT && kind(p) != T_FLOAT) {
            fail(p)
        }
        var s: slice<u8> = p[0].src
        var vt: slice<u8> = s[start_of(p, p[0].at)..end_of(p, p[0].at)]
        value = float_repr(p, vt)
        next(p)
    }
    var per: u64 = NONE
    if (accept(p, ",")) {                      // , per = n
        expect(p, "per")
        expect(p, "=")
        if (kind(p) == T_INT) {
            per = source_ref(p, p[0].at, p[0].at + 1)
            next(p)
        } else {
            per = dotted(p)
        }
    }
    expect(p, ")")
    return node(p, N_EXPECT, ln, metric, op, value, w, node(p, N_EXPECT2, 0, uarch, arg, per, 0, 0))
}

// un nom pointé suivi de ( : un appel (T.drop(x), f(x))
fn call_ahead(p: ptr<P>) -> bool {
    return call_ahead_at(p, p[0].at)
}

fn call_ahead_at(p: ptr<P>, from: u64) -> bool {
    var k: u64 = from
    while (kind_at(p, k) == T_NAME && is_at(p, k + 1, ".") && kind_at(p, k + 2) == T_NAME) {
        k += 2
    }
    return kind_at(p, k) == T_NAME && is_at(p, k + 1, "(")
}

fn is_branch_attr(p: ptr<P>) -> bool {
    return is(p, "@") && (is_at(p, p[0].at + 1, "branch") || is_at(p, p[0].at + 1, "cold"))
}

// la ligne de la première comparaison d'une condition (parser.py, _first_line)
fn first_line(p: ptr<P>, c: u64) -> u64 {
    var kd: u64 = get(p, c, 0)
    if (kd == N_COND) {
        return get(p, c, 1)
    }
    if (kd == N_NOT) {
        return first_line(p, get(p, c, 4))
    }
    if (kd == N_BOOLOP) {
        return first_line(p, get(p, c, 4))
    }
    return 0
}

// (taken = 30%, pattern = "TTN", check, mispredict_rate <= 0.02) : le profil, NIL s'il n'y a que des contrats
fn branch_profile(p: ptr<P>, ln: u64, contracts: ptr<u64>) -> u64 {
    expect(p, "(")
    var taken: u64 = NONE
    var pattern: u64 = NONE
    var checked: u64 = 0
    while (1 == 1) {
        if (accept(p, "check")) {
            checked = 1
            taken = word_ref(p, "0.0")
        } else {
            var name: u64 = dotted(p)
            var nt: slice<u8> = text_of(p, name)
            if (accept(p, "=")) {
                if (word_is(nt, "pattern") && kind(p) == T_STRING) {
                    pattern = string_ref(p)
                    next(p)
                } else if (word_is(nt, "taken")) {
                    taken = percent(p)
                } else {
                    fail(p)
                }
            } else {
                p[0].at -= 1                   // la métrique : relue par expectation
                contracts[0] = append(p, contracts[0], branch_contract(p, ln))
            }
        }
        if (!accept(p, ",")) {
            break
        }
    }
    expect(p, ")")
    if (taken == NONE && pattern == NONE) {
        return NIL
    }
    return node(p, N_PROFILE, 0, taken, pattern, checked, 0, 0)
}

// mispredict_rate <= 0.02 : un Expect
fn branch_contract(p: ptr<P>, ln: u64) -> u64 {
    var metric: u64 = dotted(p)
    if (!(is(p, "==") || is(p, "<=") || is(p, ">=") || is(p, "<") || is(p, ">") || is(p, "!="))) {
        fail(p)
    }
    var op: u64 = source_ref(p, p[0].at, p[0].at + 1)
    next(p)
    if (kind(p) != T_INT && kind(p) != T_FLOAT) {
        fail(p)
    }
    var vt: slice<u8> = text_of(p, source_ref(p, p[0].at, p[0].at + 1))
    next(p)
    var value: u64 = float_repr(p, vt)
    return node(p, N_EXPECT, ln, metric, op, value, NONE, node(p, N_EXPECT2, 0, NONE, NONE, NONE, 0, 0))
}

// taken = 0.99, taken = 50% : une fraction (divisée par 100 avec % ou au-delà de 1), son repr
fn percent(p: ptr<P>) -> u64 {
    if (kind(p) != T_INT && kind(p) != T_FLOAT) {
        fail(p)
    }
    var vt: slice<u8> = text_of(p, source_ref(p, p[0].at, p[0].at + 1))
    next(p)
    var whole: u64 = 0                         // la partie entière, et un chiffre non nul après le point
    var frac: u64 = 0
    var point: u64 = 0
    for (var k: u64 = 0; k < vt.len; k += 1) {
        if (vt[k] == '.') {
            point = 1
        } else if (point == 0) {
            whole = whole * 10 + u64(vt[k]) - 48
        } else if (vt[k] != '0') {
            frac = 1
        }
    }
    var scaled: bool = accept(p, "%")
    if (scaled || whole > 1 || (whole == 1 && frac == 1)) {
        var m: u64 = mark(p)
        put_str(p, vt)
        put_str(p, "e-2")
        var shifted: slice<u8> = text_of(p, since(p, m))
        return float_repr(p, shifted)
    }
    return float_repr(p, vt)
}

fn is_expect(p: ptr<P>) -> bool {
    return is(p, "@") && (is_at(p, p[0].at + 1, "expect") || is_at(p, p[0].at + 1, "carries"))
}

// les @expect d'un nœud (une boucle, les attributs d'une fonction), NIL sans
fn expects_of(p: ptr<P>, id: u64) -> u64 {
    var k: u64 = p[0].expects
    while (k != NIL) {
        if (get(p, k, 2) == id) {
            return get(p, k, 3)
        }
        k = get(p, k, 7)
    }
    return NIL
}

fn only_of(p: ptr<P>, attrs: u64) -> u64 {
    var k: u64 = p[0].only
    while (k != NIL) {
        if (get(p, k, 2) == attrs) {
            return get(p, k, 3)
        }
        k = get(p, k, 7)
    }
    return NIL
}

fn put_extra(p: ptr<P>, id: u64, v: u64) {
    var pair: u64 = node(p, N_PAIR, 0, id, v, 0, 0, 0)
    set(p, pair, 7, p[0].extra)
    p[0].extra = pair
}

fn extra_of(p: ptr<P>, id: u64) -> u64 {
    var k: u64 = p[0].extra
    while (k != NIL) {
        if (get(p, k, 2) == id) {
            return get(p, k, 3)
        }
        k = get(p, k, 7)
    }
    return NIL
}

fn attach(p: ptr<P>, id: u64, list: u64) {
    if (list != NIL) {
        var pair: u64 = node(p, N_PAIR, 0, id, list, 0, 0, 0)
        set(p, pair, 7, p[0].expects)
        p[0].expects = pair
    }
}

// les attributs d'une fonction, dans l'ordre écrit : @data, @inline, @hot... ; NIL sans attribut
fn attributes(p: ptr<P>) -> u64 {
    var values: u64 = NIL
    var laws: u64 = NIL
    var hot: u64 = NIL
    var flags: u64 = 0
    var align: u64 = NONE
    var same: u64 = NONE
    var trusted: u64 = NONE
    var scaled: u64 = NIL
    var marks: u64 = NIL                       // @bounds, @overflow : chacun en tête du corps, dans l'ordre
    var expects: u64 = NIL
    var passes: u64 = NIL
    var any: u64 = 0
    while (is(p, "@")) {
        any = 1
        var aln: u64 = line(p)
        next(p)
        if (is(p, "expect") || is(p, "carries")) {
            expects = append(p, expects, expectation(p, aln))
        } else if (accept(p, "inline")) {
            flags = flags | F_INLINE
        } else if (accept(p, "comptime")) {
            flags = flags | F_COMPTIME
        } else if (accept(p, "entry")) {
            flags = flags | F_ENTRY
        } else if (accept(p, "unsafe")) {
            flags = flags | F_UNSAFE
        } else if (accept(p, "trusted")) {
            expect(p, "(")
            if (kind(p) != T_STRING) {
                fail(p)
            }
            trusted = string_ref(p)
            next(p)
            expect(p, ")")
        } else if (accept(p, "opt")) {         // @opt(flatten(it)) : OptMode en tête du corps
            passes = opt_passes(p)
        } else if (accept(p, "same_as")) {
            expect(p, "(")
            same = dotted(p)
            expect(p, ")")
        } else if (accept(p, "align_loops")) {
            expect(p, "(")
            if (kind(p) != T_INT) {
                fail(p)
            }
            align = int_value(p)
            next(p)
            expect(p, ")")
        } else if (accept(p, "hot")) {
            expect(p, "(")
            while (1 == 1) {
                var h: u64 = dotted(p)
                if (!listed(p, hot, h)) {
                    hot = append(p, hot, node(p, N_NAME, 0, h, 0, 0, 0, 0))
                }
                if (!accept(p, ",")) {
                    break
                }
            }
            expect(p, ")")
        } else if (is(p, "bounds") || is(p, "overflow")) {
            var what: u64 = word_ref(p, "BoundsMode")
            if (is(p, "overflow")) {
                what = word_ref(p, "OverflowMode")
            }
            next(p)
            expect(p, "(")
            var mode: u64 = dotted(p)
            expect(p, ")")
            marks = append(p, marks, node(p, N_MODE, 0, what, mode, 0, 0, 0))
        } else if (accept(p, "data")) {
            values = NIL                       // parser.py : le dernier @data remplace les précédents
            laws = NIL
            scaled = NIL
            expect(p, "(")
            while (1 == 1) {
                var name: u64 = dotted(p)
                expect(p, "=")
                if (kind(p) == T_INT) {
                    values = append(p, values, node(p, N_PAIR, 0, name, int_value(p), 0, 0, 0))
                    next(p)
                } else {
                    var law: u64 = dotted(p)
                    if (accept(p, "(")) {
                        var args: u64 = NIL
                        if (!is(p, ")")) {
                            while (1 == 1) {
                                var neg: u64 = 0
                                if (accept(p, "-")) {
                                    neg = 1
                                }
                                if (kind(p) != T_INT) {
                                    fail(p)
                                }
                                var v: u64 = int_value(p)
                                if (neg == 1) {
                                    v = 0 - v
                                }
                                next(p)
                                args = append(p, args, node(p, N_IMM, 0, v, neg, 0, 0, 0))
                                if (!accept(p, ",")) {
                                    break
                                }
                            }
                        }
                        expect(p, ")")
                        var lt: slice<u8> = text_of(p, law)
                        if (word_is(lt, "scaling")) {  // @data(t = scaling(1, 2, 4)) : t vaut le dernier
                            scaled = node(p, N_PAIR, 0, name, args, 0, 0, 0)
                            values = append(p, values, node(p, N_PAIR, 0, name, get(p, last_of(p, args), 2), 0, 0, 0))
                        } else {
                            laws = append(p, laws, node(p, N_PAIR, 0, name, node(p, N_DIST, 0, law, NONE, args, 0, 0), 0, 0, 0))
                        }
                    } else {                   // b = a : la globale
                        var g: u64 = node(p, N_DIST, 0, word_ref(p, "global"), law, NIL, 0, 0)
                        laws = append(p, laws, node(p, N_PAIR, 0, name, g, 0, 0, 0))
                    }
                }
                if (!accept(p, ",")) {
                    break
                }
            }
            expect(p, ")")
        } else {
            fail(p)
        }
        end_line(p)
    }
    if (any == 0) {
        return NIL
    }
    var more: u64 = node(p, N_FATTR2, 0, align, same, trusted, scaled, marks)
    var attrs: u64 = node(p, N_FATTR, 0, values, laws, hot, flags, more)
    attach(p, attrs, expects)
    if (passes != NIL) {
        put_extra(p, attrs, passes)
    }
    return attrs
}

// (flatten(it), licm) : des OptPass ; un argument sans argument, une variable (sauf pour try, inline)
// opt(...) { sur la même ligne : un bloc opt, pas un appel d'une fonction nommée opt (grammar.lark, _OPT)
fn is_opt_block(p: ptr<P>) -> bool {
    var k: u64 = p[0].at
    if (!is_at(p, k, "opt") || !is_at(p, k + 1, "(")) {
        return 0
    }
    var ln: u64 = get_line(p, k)
    var depth: u64 = 0
    k += 1
    while (kind_at(p, k) != T_END && get_line(p, k) == ln) {
        if (is_at(p, k, "(")) {
            depth += 1
        } else if (is_at(p, k, ")")) {
            depth -= 1
            if (depth == 0) {
                return is_at(p, k + 1, "{") && get_line(p, k + 1) == ln
            }
        }
        k += 1
    }
    return 0
}

fn opt_passes(p: ptr<P>) -> u64 {
    expect(p, "(")
    var out: u64 = NIL
    while (1 == 1) {
        out = append(p, out, opt_pass(p))
        if (!accept(p, ",")) {
            break
        }
    }
    expect(p, ")")
    return out
}

fn opt_pass(p: ptr<P>) -> u64 {
    var name: u64 = dotted(p)
    var nt: slice<u8> = text_of(p, name)
    if (word_is(nt, "require") && accept(p, "(")) {   // require(cycles_per_iter <= 2.5) : des Expect au champ 3
        var contracts: u64 = NIL
        while (1 == 1) {
            contracts = append(p, contracts, opt_contract(p))
            if (!accept(p, ",")) {
                break
            }
        }
        expect(p, ")")
        return node(p, N_OPTPASS, 0, name, contracts, NIL, NIL, 0)
    }
    var variable: bool = 1
    if (word_is(nt, "try") || word_is(nt, "inline")) {
        variable = 0
    }
    var args: u64 = NIL
    var limits: u64 = NIL
    if (accept(p, "(")) {
        while (1 == 1) {
            if (kind(p) == T_NAME && cmp_op_at(p, p[0].at + 1)) {   // inline(f, depth <= 3) : une limite
                var lname: u64 = source_ref(p, p[0].at, p[0].at + 1)
                next(p)
                var lop: u64 = source_ref(p, p[0].at, p[0].at + 1)
                next(p)
                if (kind(p) != T_INT) {
                    fail(p)
                }
                var lim: u64 = node(p, N_PAIR, 0, lname, lop, int_value(p), 0, 0)
                next(p)
                limits = append(p, limits, lim)
                if (!accept(p, ",")) {
                    break
                }
                continue
            }
            var inner: u64 = opt_pass(p)
            if (variable && get(p, inner, 4) == NIL && get(p, inner, 5) == NIL) {   // sroa(v) : v sous son nom dans le bloc (k__2)
                inner = node(p, N_NAME, 0, renamed(p, get(p, inner, 2)), 0, 0, 0, 0)
            }
            args = append(p, args, inner)
            if (!accept(p, ",")) {
                break
            }
        }
        expect(p, ")")
    }
    return node(p, N_OPTPASS, 0, name, 0, args, limits, 0)
}

// [cœur:] métrique [(nom)] [op (nombre | mot)] : un contrat de require (parser.contract), un N_EXPECT ;
// sans comparaison, op "" et la valeur 0.0
fn opt_contract(p: ptr<P>) -> u64 {
    var ln: u64 = line(p)
    var uarch: u64 = NONE
    if (kind(p) != T_NAME) {
        fail(p)
    }
    if (is_at(p, p[0].at + 1, ":")) {
        uarch = source_ref(p, p[0].at, p[0].at + 1)
        next(p)
        next(p)
        if (kind(p) != T_NAME) {
            fail(p)
        }
    }
    var metric: u64 = source_ref(p, p[0].at, p[0].at + 1)
    next(p)
    var arg: u64 = NONE
    if (accept(p, "(")) {
        if (kind(p) != T_NAME) {
            fail(p)
        }
        arg = source_ref(p, p[0].at, p[0].at + 1)
        next(p)
        expect(p, ")")
    }
    var op: u64 = NONE
    var value: u64 = word_ref(p, "0.0")
    var w: u64 = NONE
    if (cmp_op_at(p, p[0].at)) {
        op = source_ref(p, p[0].at, p[0].at + 1)
        next(p)
        if (kind(p) == T_NAME) {
            w = source_ref(p, p[0].at, p[0].at + 1)
        } else {
            if (kind(p) != T_INT && kind(p) != T_FLOAT) {    // NUMBER : [0-9]+(.[0-9]+)?
                fail(p)
            }
            var s: slice<u8> = p[0].src
            var vt: slice<u8> = s[start_of(p, p[0].at)..end_of(p, p[0].at)]
            for (var j: u64 = 0; j < vt.len; j += 1) {
                if ((vt[j] < '0' || vt[j] > '9') && vt[j] != '.') {
                    fail(p)
                }
            }
            if (vt[0] == '.' || vt[vt.len - 1] == '.') {
                fail(p)
            }
            value = float_repr(p, vt)
        }
        next(p)
    }
    return node(p, N_EXPECT, ln, metric, op, value, w, node(p, N_EXPECT2, 0, uarch, arg, NONE, 0, 0))
}

fn cmp_op_at(p: ptr<P>, k: u64) -> bool {
    return is_at(p, k, "<=") || is_at(p, k, ">=") || is_at(p, k, "==") || is_at(p, k, "!=") || is_at(p, k, "<") || is_at(p, k, ">")
}

fn listed(p: ptr<P>, head: u64, name: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        if (same_text(p, get(p, k, 2), name)) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

fn function(p: ptr<P>, ln: u64, attrs: u64, extern_fn: u64) -> u64 {
    var name: u64 = dotted(p)
    var variadic: u64 = 0
    vec_truncate(u64, &p[0].taken, 0)
    vec_truncate(u64, &p[0].visible, 0)
    vec_truncate(u64, &p[0].renamed, 0)
    p[0].unsafes = NIL
    p[0].one_line = NIL
    p[0].tables = NIL
    var fkind: u64 = p[0].fkind
    p[0].fkind = 0
    open_block(p)
    expect(p, "(")
    var params: u64 = NIL
    if (!is(p, ")")) {
        while (1 == 1) {
            var pln: u64 = line(p)
            var generic: u64 = 0
            if (accept(p, "comptime")) {       // comptime T: type : un paramètre de générique
                generic = 1
            }
            if (is(p, "...") && extern_fn == 1) {  // extern fn printf(fmt: ptr<u8>, ...)
                next(p)
                variadic = 1
                break
            }
            var pname: u64 = dotted(p)
            expect(p, ":")
            var mutable: u64 = 0
            if (generic == 0 && accept(p, "mut")) {  // it: mut ptr<Self>
                mutable = 1
            }
            var k: u64 = word_ref(p, "u64")    // i: { i < n } : un u64
            var length: u64 = NONE
            if (!is(p, "{")) {
                k = parse_kind(p)
                var kt: slice<u8> = text_of(p, k)
                var comma: u64 = 0
                for (var j: u64 = 0; j < kt.len; j += 1) {
                    if (kt[j] == ',' && comma == 0) {
                        comma = j
                    }
                }
                if (comma > 0 && kt.len > 6 && kt[0] == 's' && kt[5] == '<') {  // slice<f32, n> : length
                    length = text_ref((k >> 24) + comma + 2, kt.len - comma - 3)
                    var sm: u64 = mark(p)
                    put_str(p, kt[0..comma])
                    put_byte(p, '>')
                    k = since(p, sm)
                }
            }
            vec_push_or_exit(u64, &p[0].taken, &p[0].heap, pname)
            vec_push_or_exit(u64, &p[0].visible, &p[0].heap, pname)
            var refined: u64 = NIL
            if (generic == 0 && accept(p, "{")) {  // a: ptr<u64> { a.len >= n } : ses comparaisons (refine.py)
                refined = conjuncts(p, bcond(p))
                expect(p, "}")
            }
            var pin: u64 = NONE
            var palign: u64 = NONE
            if (generic == 0 && accept(p, "in")) {   // n: i64 in rsi : son registre
                pin = dotted(p)
                UNPORTED = 3
            }
            if (generic == 0 && accept(p, "align")) {  // a: ptr<f32> align 32 : une hypothèse sur l'adresse
                if (kind(p) != T_INT) {
                    fail(p)
                }
                palign = int_value(p)
                next(p)
                UNPORTED = 2
            }
            if (generic == 0 && accept(p, "noalias")) {  // b: ptr<u64> noalias
                generic = 2
            }
            var pcopy: u64 = 0
            if (generic == 0 && accept(p, "copy")) {   // v: Big copy : recopiée à l'entrée, exprès
                pcopy = 1
                UNPORTED = 1
            }
            var param: u64 = node(p, N_PARAM, pln, pname, k, generic, mutable, refined)
            if (length != NONE) {
                put_extra(p, param, length)
            }
            if (pin != NONE || palign != NONE || pcopy != 0) {
                put_more(p, param, node(p, N_PAIR, 0, pin, palign, pcopy, 0, 0))
            }
            params = append(p, params, param)
            if (!accept(p, ",")) {
                break
            }
        }
    }
    expect(p, ")")
    var ret: u64 = NONE
    var rname: u64 = NONE
    var rwhere: u64 = NIL
    if (accept(p, "->")) {
        if (accept(p, "(")) {                  // -> (u64, u64)
            var m: u64 = mark(p)
            put_byte(p, '(')
            kind_text(p)
            while (accept(p, ",")) {
                put_str(p, ", ")
                kind_text(p)
            }
            expect(p, ")")
            put_byte(p, ')')
            ret = since(p, m)
        } else if (kind(p) == T_NAME && is_at(p, p[0].at + 1, ":")) {  // -> r: { r < a.len } (refine.py)
            rname = dotted(p)
            next(p)
            ret = word_ref(p, "u64")
            if (!is(p, "{")) {
                ret = parse_kind(p)
            }
            expect(p, "{")
            rwhere = conjuncts(p, bcond(p))
            expect(p, "}")
        } else {
            ret = parse_kind(p)
        }
    }
    var only: u64 = NIL
    if (accept(p, "for")) {                    // fn f() for x86_64, golden_cove : une variante
        while (1 == 1) {
            only = append(p, only, node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0))
            if (!accept(p, ",")) {
                break
            }
        }
    }
    var body: u64 = NIL
    if (extern_fn == 0) {
        body = block(p)
    }
    end_line(p)
    if (attrs == NIL) {
        attrs = node(p, N_FATTR, 0, NIL, NIL, NIL, 0, node(p, N_FATTR2, 0, NONE, NONE, NONE, NIL, NIL))
    }
    if (extern_fn == 1) {
        set(p, attrs, 5, get(p, attrs, 5) | F_EXTERN | (variadic * F_VARIADIC))
    }
    set(p, attrs, 5, get(p, attrs, 5) | fkind)
    if (rwhere != NIL) {
        put_extra(p, get(p, attrs, 6), node(p, N_PAIR, 0, rname, rwhere, 0, 0, 0))
    }
    if (only != NIL) {
        var pair: u64 = node(p, N_PAIR, 0, attrs, only, 0, 0, 0)
        set(p, pair, 7, p[0].only)
        p[0].only = pair
    }
    var more: u64 = get(p, attrs, 6)
    var k: u64 = get(p, more, 6)               // @bounds(check), @overflow(check) : en tête, le dernier écrit d'abord
    while (k != NIL) {
        var after: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        body = append(p, node(p, N_MODE, ln, get(p, k, 2), get(p, k, 3), 0, 0, 0), body)
        k = after
    }
    var opass: u64 = extra_of(p, attrs)
    if (opass != NIL) {                        // @opt(...) : en tête, avant les modes
        body = append(p, node(p, N_OPTMODE, ln, 0, 0, opass, 0, 0), body)
    }
    set(p, more, 6, append(p, p[0].one_line, p[0].unsafes))
    return node(p, N_FUNCTION, ln, name, ret, params, body, attrs)
}

fn global(p: ptr<P>, ln: u64, is_const: u64) -> u64 {
    var name: u64 = dotted(p)
    var k: u64 = NONE
    if (is_const == G_TLS && !is(p, ":")) {   // tls_decl : "tls" "var" NAME ":" kind
        fail(p)
    }
    if (accept(p, ":")) {
        k = parse_kind(p)
    }
    if (accept(p, "align")) {                  // global a: [f32; 16] align 64
        if (kind(p) != T_INT) {
            fail(p)
        }
        is_const = is_const | (int_value(p) << 8)
        next(p)
    }
    var values: u64 = NIL
    var listed: u64 = 0                        // = [...]
    if (is_const == G_TLS && is(p, "=")) {
        fail(p)
    }
    if (accept(p, "=")) {
        if (accept(p, "[")) {                  // [1, 2,\n 3] : une valeur par ligne permise
            listed = 1
            skip_nl(p)
            while (1 == 1) {
                values = append(p, values, gexpr(p, 0))
                skip_nl(p)
                if (!accept(p, ",")) {
                    break
                }
                skip_nl(p)
                if (is(p, "]")) {
                    break
                }
            }
            expect(p, "]")
        } else if (kind(p) == T_STRING) {      // une chaîne : ses octets, puis un 0
            var text: u64 = string_ref(p)
            next(p)
            var bytes: slice<u8> = text_of(p, text)
            for (var j: u64 = 0; j < bytes.len; j += 1) {
                values = append(p, values, node(p, N_IMM, 0, u64(bytes[j]), 0, 0, 0, 0))
            }
            values = append(p, values, node(p, N_IMM, 0, 0, 0, text + 1, 0, 0))
            end_line(p)
            return node(p, N_GLOBAL, ln, name, word_ref(p, "u8"), bytes.len + 1, values, is_const)
        } else if (is(p, "|") && kind_at(p, p[0].at + 1) == T_NAME && is_at(p, p[0].at + 2, "|")) {
            next(p)                            // = |i| f(i) : la table, remplie quand le fichier est lu
            var fline: u64 = line(p)           // la ligne de |i| (meta.line de _ConstFill)
            var index: u64 = dotted(p)
            expect(p, "|")
            values = node(p, N_FILL, fline, index, 0, value(p), 0, 0)
        } else {
            values = gexpr(p, 0)
            if (k == NONE) {
                k = word_ref(p, "u64")
                if (get(p, values, 0) == N_FLOAT) {
                    k = word_ref(p, "f64")
                }
            }
        }
    }
    end_line(p)
    if (k == NONE && (values == NIL || listed == 1)) {   // l'erreur du transformeur (parser.py, global_decl)
        var m: u64 = mark(p)
        put_byte(p, '\'')
        put_ref(p, name)
        put_str(p, "': précise le type (`")
        if ((is_const & 1) != 0) {
            put_str(p, "const ")
        } else {
            put_str(p, "global ")
        }
        put_ref(p, name)
        put_str(p, ": [u32; 4] = [...]`)")
        refuse_at(p, GLOBAL_AT, text_of(p, since(p, m)))
        k = word_ref(p, "u64")
    }
    var t: slice<u8> = text_of(p, k)
    if (t.len > 0 && t[0] == '[') {            // [u64; 1024] : l'élément et le nombre
        var j: u64 = 1
        while (t[j] != ';') {
            j += 1
        }
        var elem: u64 = text_ref((k >> 24) + 1, j - 1)
        var n: u64 = 0
        if (t[j + 2] < '0' || t[j + 2] > '9') {  // [Tab; TABLES] : comptime en donne le nombre (size)
            var g: u64 = node(p, N_GLOBAL, ln, name, elem, count(p, values), values, is_const)
            attach(p, g, node(p, N_NAME, 0, text_ref((k >> 24) + j + 2, t.len - j - 3), 0, 0, 0, 0))
            return g
        }
        for (var d: u64 = j + 2; d < t.len - 1; d += 1) {
            n = n * 10 + u64(t[d]) - 48
        }
        return node(p, N_GLOBAL, ln, name, elem, n, values, is_const)
    }
    return node(p, N_GLOBAL, ln, name, k, NONE, values, is_const)
}

fn skip_nl(p: ptr<P>) {
    if (kind(p) == T_NL) {
        next(p)
    }
}

// la précédence d'une opération de valeur constante (grammar.lark, gval), 0 sinon
fn gprec(p: ptr<P>) -> u64 {
    if (is(p, "|")) {
        return 1
    }
    if (is(p, "^")) {
        return 2
    }
    if (is(p, "&")) {
        return 3
    }
    if (is(p, "<<") || is(p, ">>")) {
        return 4
    }
    if (is(p, "+") || is(p, "-")) {
        return 5
    }
    if (is(p, "*") || is(p, "/") || is(p, "%")) {
        return 6
    }
    return 0
}

// une valeur constante : 1 | 2 << 8, Op.Push, N * 4 - 1 (repliée à la fin du fichier)
fn gexpr(p: ptr<P>, min: u64) -> u64 {
    var lhs: u64 = NIL
    if (accept(p, "(")) {
        lhs = gexpr(p, 0)
        expect(p, ")")
    } else if (kind(p) == T_NAME && !is_at(p, p[0].at + 1, "(")) {
        lhs = node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0)
        if (is(p, "(")) {                      // m.k(10)
            unported("un appel dans la valeur d'une constante")
        }
    } else if (kind(p) == T_NAME) {            // const C = k(10) : l'appel d'une fonction @comptime (#1020)
        unported("un appel dans la valeur d'une constante")
    } else if (kind(p) == T_FLOAT || (is(p, "-") && kind_at(p, p[0].at + 1) == T_FLOAT)) {  // 1.0, -2.5
        lhs = atom(p)
    } else {
        var neg: u64 = 0
        if (is(p, "-")) {
            neg = 1
        }
        lhs = node(p, N_IMM, 0, gval(p), neg, 0, 0, 0)
    }
    while (gprec(p) > min) {
        var prec: u64 = gprec(p)
        var op: u64 = source_ref(p, p[0].at, p[0].at + 1)
        next(p)
        var rhs: u64 = gexpr(p, prec)
        lhs = node(p, N_BINOP, 0, op, 0, lhs, rhs, 0)
    }
    return lhs
}

// la valeur d'une constante entière du fichier (une énumération : Op.A), NIL si elle n'est pas connue
fn known(p: ptr<P>, name: u64) -> u64 {
    var gs: slice<u64> = vec_slice(u64, &p[0].globals)
    for (var j: u64 = 0; j < gs.len; j += 1) {
        var v: u64 = get(p, gs[j], 5)
        if (same_text(p, get(p, gs[j], 2), name) && v != NIL && get(p, v, 7) == NIL && get(p, v, 0) == N_IMM) {
            return v
        }
    }
    return NIL
}

// replie e en place en un N_IMM ; 0 tant qu'un nom n'est pas connu (comptime._expr, _wrap64)
fn fold(p: ptr<P>, e: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM || kd == N_FLOAT) {
        return 1
    }
    if (kd == N_NAME) {
        var v: u64 = known(p, get(p, e, 2))
        if (v == NIL) {
            return 0
        }
        set(p, e, 0, N_IMM)
        set(p, e, 2, get(p, v, 2))
        set(p, e, 3, get(p, v, 3))
        return 1
    }
    if (kd != N_BINOP) {
        return 0
    }
    var l: u64 = get(p, e, 4)
    var r: u64 = get(p, e, 5)
    if (fold(p, l) == 0 || fold(p, r) == 0) {
        return 0
    }
    var a: u64 = get(p, l, 2)
    var b: u64 = get(p, r, 2)
    var negs: u64 = get(p, l, 3) | get(p, r, 3)
    var o: slice<u8> = text_of(p, get(p, e, 2))
    var v: u64 = 0
    var neg: u64 = 0
    if (o[0] == '+') {
        v = a + b
    } else if (o[0] == '-') {
        v = a - b
        if (negs == 0 && a < b && b - a <= 9223372036854775808) {
            neg = 1
        }
    } else if (o[0] == '*') {
        v = a * b
    } else if (o[0] == '&') {
        v = a & b
    } else if (o[0] == '|') {
        v = a | b
    } else if (o[0] == '^') {
        v = a ^ b
    } else if (o[0] == '<') {
        v = a << (b & 63)
    } else {
        if (negs != 0 || (o[0] != '>' && b == 0)) {  // laissés à la machine (le signe dépend du type)
            fail(p)
        }
        if (o[0] == '>') {
            v = a >> (b & 63)
        } else if (o[0] == '/') {
            v = a / b
        } else {
            v = a % b
        }
    }
    if (negs != 0 && (v >> 63) == 1) {         // une petite valeur négative reste négative
        neg = 1
    }
    set(p, e, 0, N_IMM)
    set(p, e, 2, v)
    set(p, e, 3, neg)
    set(p, e, 4, 0)
    return 1
}

// les valeurs des globales, repliées à la fin du fichier (les noms d'après connus)
fn fold_globals(p: ptr<P>) {
    var pending: u64 = 1
    while (pending == 1) {
        pending = 0
        var progress: u64 = 0
        var gs: slice<u64> = vec_slice(u64, &p[0].globals)
        for (var j: u64 = 0; j < gs.len; j += 1) {
            var v: u64 = get(p, gs[j], 5)
            if (v != NIL && get(p, v, 0) == N_FILL) {
                if (fill_table(p, gs[j]) == 1) {
                    progress = 1
                } else {
                    pending = 1
                }
                continue
            }
            while (v != NIL) {
                if (get(p, v, 0) != N_IMM && get(p, v, 0) != N_FLOAT) {
                    if (fold(p, v) == 1) {
                        progress = 1
                    } else {
                        pending = 1
                    }
                }
                v = get(p, v, 7)
            }
        }
        if (pending == 1 && progress == 0) {
            fail(p)
        }
    }
}

// --- les fonctions @comptime, sur l'arbre (evaluate.py) : des u64 seulement --------------------------

const MAX_STEPS = 2000000
const STEPS_PER_ELEMENT = 1000

// = |i| e : les valeurs de la table, e pour i de 0 au nombre ; 0 tant qu'une constante manque
fn fill_table(p: ptr<P>, g: u64) -> u64 {
    var count: u64 = get(p, g, 4)
    var f: u64 = get(p, g, 5)
    if (count == NONE || count == 0) {
        fail(p)
    }
    var ek: u64 = kd_of(p, get(p, g, 3))      // l'élément : un entier ou un bool
    if (ek == KD_BAD) {
        fail(p)
    }
    p[0].steps = MAX_STEPS + STEPS_PER_ELEMENT * count
    EV_LIMIT = p[0].steps
    EV_G = g
    EV_FN = get(p, g, 2)                       // le cadre de |i| : la table, sa ligne (evaluate.fill)
    EV_LINE = get(p, f, 1)
    EV_MD = 0
    EV_BASE = 0
    EV_CHK = 0
    EV_DEPTH = 0
    var jit: u64 = 0                           // 1 : le JIT calcule les éléments (#258)
    if (jc_compile_fill(p, f, ek) == 0) {
        jit = 1
    } else if (JC_CHECK == 1) {
        jc_note(p, g, "refusée", NONE)
    }
    var out: u64 = NIL
    var tail: u64 = NIL
    for (var k: u64 = 0; k < count; k += 1) {
        var v: u64 = 0
        var neg: u64 = 0
        var done: u64 = 0
        var budget: u64 = p[0].steps
        if (jit == 1) {
            var jv: u64 = jt_run(JC_AT, k, budget)
            if (JT_ST[1] != 0) {               // une garde : l'interpréteur rejoue l'élément, son erreur exacte
                if (JC_CHECK == 1) {
                    jc_note(p, g, "garde à l'élément", k)
                }
            } else if (JC_CHECK == 0) {
                v = jv
                neg = jc_negative(jv)
                p[0].steps = JT_ST[0]
                done = 1
            } else {                           // --jit-check : l'interpréteur aussi, le même budget
                var env0: u64 = node(p, N_PAIR, 0, get(p, f, 2), k, 0, 0, 0)
                v = ev(p, get(p, f, 4), ek, &env0)
                neg = EV_NEG
                done = 1
                if (jv != v || jc_negative(jv) != neg || JT_ST[0] != p[0].steps) {
                    jc_note(p, g, "différence à l'élément", k)
                    JC_DIFF = 1
                    jit = 0
                }
            }
        }
        if (done == 0) {
            var env: u64 = node(p, N_PAIR, 0, get(p, f, 2), k, 0, 0, 0)
            v = ev(p, get(p, f, 4), ek, &env)
            neg = EV_NEG
            if (jit == 1 && JC_CHECK == 1) {   // la garde, l'interpréteur sans erreur : une différence
                jc_note(p, g, "différence à l'élément", k)
                JC_DIFF = 1
                jit = 0
            }
        }
        if (kd_fits(ek, v, neg) == 0) {        // wrap(elem, v) != v : ne tient pas (-1 dans un u8), une erreur
            ev_elem_fail(p, k, v, neg, ek)
        }
        var cell: u64 = node(p, N_IMM, 0, v, neg, 0, 0, 0)
        if (out == NIL) {                      // la queue gardée : append la chercherait à chaque élément
            out = cell
        } else {
            set(p, tail, 7, cell)
        }
        tail = cell
    }
    if (jit == 1 && JC_CHECK == 1) {
        jc_note(p, g, "identique, éléments :", count)
    }
    jt_free()
    set(p, g, 5, out)
    return 1
}

// Evaluator.kind d'evaluate.py, pour comparer comme lui (#891) : le type où une expression se
// calcule. KD_NONE pour un littéral ou une constante (le type de ce qui la reçoit), KD_BOOL, sinon
// les bits, + KD_SIGNED pour un iN. Un nom de variable : u64 (les seules que l'interpréteur prend).
const KD_NONE = 0
const KD_BOOL = 1
const KD_SIGNED = 256
const KD_UNTYPED = 1024                  // des littéraux seuls : comparés sans être ramenés au type
const KD_BAD = 999

fn kd_of(p: ptr<P>, t: u64) -> u64 {
    if (t == NONE) {
        return KD_BAD
    }
    var ts: slice<u8> = text_of(p, t)
    if (word_is(ts, "u64")) {
        return 64
    }
    if (word_is(ts, "i64")) {
        return 64 + KD_SIGNED
    }
    if (word_is(ts, "u32")) {
        return 32
    }
    if (word_is(ts, "i32")) {
        return 32 + KD_SIGNED
    }
    if (word_is(ts, "u16")) {
        return 16
    }
    if (word_is(ts, "i16")) {
        return 16 + KD_SIGNED
    }
    if (word_is(ts, "u8")) {
        return 8
    }
    if (word_is(ts, "i8")) {
        return 8 + KD_SIGNED
    }
    if (word_is(ts, "bool")) {
        return KD_BOOL
    }
    return KD_BAD
}

// _wider : le plus large ; à largeur égale, le premier
fn kd_wider(a: u64, b: u64) -> u64 {
    var wa: u64 = a & 255
    var wb: u64 = b & 255
    if (wb > wa) {
        return b
    }
    return a
}

fn kd_is_cmp(o: slice<u8>) -> u64 {
    if (word_is(o, "==") || word_is(o, "!=") || word_is(o, "<") || word_is(o, "<=") || word_is(o, ">") || word_is(o, ">=")) {
        return 1
    }
    return 0
}

// le type de e ; jit : 1 pour les variables du JIT (jc_slot), 0 pour l'environnement env
fn kd_expr(p: ptr<P>, e: u64, env: ptr<u64>, jit: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        if (jit == 1 && jc_slot(p, get(p, e, 2)) != NONE) {
            return 64
        }
        if (jit == 0 && slot(p, env[0], get(p, e, 2)) != NIL) {
            return 64
        }
        return KD_NONE
    }
    if (kd == N_CONVERT) {
        return kd_of(p, get(p, e, 2))
    }
    if (kd == N_FNCALL) {
        var f: u64 = comptime_fn(p, get(p, e, 2))
        if (f == NIL) {
            return KD_NONE
        }
        return kd_of(p, get(p, f, 3))
    }
    if (kd == N_BINOP) {
        var o: slice<u8> = text_of(p, get(p, e, 2))
        if (kd_is_cmp(o) == 1) {
            return KD_BOOL
        }
        var a: u64 = kd_expr(p, get(p, e, 4), env, jit)
        if (word_is(o, "<<") || word_is(o, ">>")) {
            return a
        }
        var b: u64 = kd_expr(p, get(p, e, 5), env, jit)
        if (a == KD_NONE) {
            return b
        }
        if (b == KD_NONE) {
            return a
        }
        return kd_wider(a, b)
    }
    return KD_NONE
}

// Evaluator.compare : le type où c se compare, les deux côtés ramenés à lui ; des littéraux seuls,
// i64 dès que l'un est négatif (+ KD_UNTYPED). Le mot signed n'y change rien.
fn kd_compare(p: ptr<P>, c: u64, env: ptr<u64>, jit: u64) -> u64 {
    var kl: u64 = kd_expr(p, get(p, c, 4), env, jit)
    var kr: u64 = kd_expr(p, get(p, c, 5), env, jit)
    if (kl != KD_NONE && kr != KD_NONE) {
        return kd_wider(kl, kr)
    }
    if (kl != KD_NONE) {
        return kl
    }
    if (kr != KD_NONE) {
        return kr
    }
    var l: u64 = get(p, c, 4)
    var r: u64 = get(p, c, 5)
    if (get(p, l, 0) == N_IMM && get(p, l, 3) != 0) {
        return 64 + KD_SIGNED + KD_UNTYPED
    }
    if (get(p, r, 0) == N_IMM && get(p, r, 3) != 0) {
        return 64 + KD_SIGNED + KD_UNTYPED
    }
    return 64 + KD_UNTYPED
}

// wrap(kind, v) : v ramené au type k, le signe étendu pour un iN ; EV_NEG, son signe
fn kd_wrap(k: u64, v: u64) -> u64 {
    EV_NEG = 0
    if (k == KD_BOOL) {
        if (v != 0) {
            return 1
        }
        return 0
    }
    var w: u64 = k & 255
    if ((k & KD_UNTYPED) != 0) {
        return v
    }
    var mask: u64 = 0xFFFFFFFFFFFFFFFF
    if (w < 64) {
        mask = (1 << w) - 1
    }
    var low: u64 = v & mask
    if ((k & KD_SIGNED) != 0 && ((low >> (w - 1)) & 1) == 1) {
        EV_NEG = 1
        return low | (mask ^ 0xFFFFFFFFFFFFFFFF)
    }
    return low
}

// wrap(k, v) == v pour v un entier de Python (ses bits, son signe) : 1 s'il tient dans k
fn kd_fits(k: u64, v: u64, neg: u64) -> u64 {
    if (k == KD_BOOL) {
        if (neg == 0 && v <= 1) {
            return 1
        }
        return 0
    }
    var w: u64 = kd_wrap(k, v)
    if (w == v && EV_NEG == neg) {
        return 1
    }
    return 0
}

// le wrap du JIT pour k : NONE s'il n'y a rien à faire
fn kd_jt(k: u64) -> u64 {
    var w: u64 = k & 255
    if (k == KD_BOOL || w == 64 || (k & KD_UNTYPED) != 0) {
        return NONE
    }
    var s: u64 = k & KD_SIGNED
    if (w == 32) {
        if (s != 0) {
            return JT_I32
        }
        return JT_U32
    }
    if (w == 16) {
        if (s != 0) {
            return JT_I16
        }
        return JT_U16
    }
    if (s != 0) {
        return JT_I8
    }
    return JT_U8
}

fn tick(p: ptr<P>) {
    if (p[0].steps == 0) {
        ev_steps_fail(p)
    }
    p[0].steps -= 1
}

// --- les erreurs de l'évaluation, celles de evaluate.py ----------------------------------------
//
// FICHIER:L:1: erreur: 'T': pourquoi (la ParseError du parseur, L la ligne de la table T) ; une
// erreur d'Evaluator.stop nomme la fonction qui tourne et la ligne de son instruction en cours,
// une erreur d'Evaluator.call l'appel (f(3) : se termine sans return).

global EV_G: u64 = 0                     // la table qui se remplit
global EV_FN: u64 = 0                    // la fonction qui tourne : son nom (la table pour |i| …)
global EV_LINE: u64 = 0                  // la ligne de son instruction en cours (frame.line)
global EV_LIMIT: u64 = 0                 // le budget de la table, en pas
global EV_DEPTH: u64 = 0                 // les appels imbriqués (Evaluator.depth)
const MAX_DEPTH = 150

fn ev_open(p: ptr<P>, w: ptr<Writer>) {
    err_expand_gate(p)
    write_str(w, p[0].path)
    write_byte(w, ':')
    write_u64(w, get(p, EV_G, 1))
    write_str(w, ":1: erreur: '")
    write_str(w, text_of(p, get(p, EV_G, 2)))
    write_str(w, "': ")
}

// Evaluator.stop : « f, à la compilation : »
fn ev_stop_open(p: ptr<P>, w: ptr<Writer>) {
    ev_open(p, w)
    write_str(w, text_of(p, EV_FN))
    write_str(w, ", à la compilation : ")
}

// « (ligne n) » après le pourquoi d'Evaluator.stop
fn ev_stop_close(w: ptr<Writer>) {
    write_str(w, " (ligne ")
    write_u64(w, EV_LINE)
    write_byte(w, ')')
    ev_close(w)
}

fn ev_close(w: ptr<Writer>) {
    err_close(w)
}

// un entier de Python : ses bits, son signe
fn ev_int(w: ptr<Writer>, v: u64, neg: u64) {
    if (neg == 1) {
        write_byte(w, '-')
        write_u64(w, 0 - v)
        return
    }
    write_u64(w, v)
}

// le nom d'un type : bool, u8 … i64
fn ev_kind(w: ptr<Writer>, k: u64) {
    if (k == KD_BOOL) {
        write_str(w, "bool")
        return
    }
    if ((k & KD_SIGNED) != 0) {
        write_byte(w, 'i')
    } else {
        write_byte(w, 'u')
    }
    write_u64(w, k & 255)
}

fn ev_steps_fail(p: ptr<P>) {
    var w: Writer
    err_writer(&w)
    ev_stop_open(p, &w)
    write_str(&w, "plus de ")
    write_u64(&w, EV_LIMIT)
    write_str(&w, " pas")
    ev_stop_close(&w)
}

// l'erreur de kd_apply (KD_ERR) : a o b, dans le type k
fn ev_apply_fail(p: ptr<P>, o: slice<u8>, k: u64, a: u64, na: u64, b: u64, nb: u64) {
    var w: Writer
    err_writer(&w)
    ev_stop_open(p, &w)
    if (KD_ERR == 1) {
        write_str(&w, "division par zéro")
        ev_stop_close(&w)
    }
    ev_int(&w, a, na)
    write_byte(&w, ' ')
    write_str(&w, o)
    write_byte(&w, ' ')
    ev_int(&w, b, nb)
    if (KD_ERR == 2) {
        write_str(&w, " ne tient pas dans ")
        ev_kind(&w, k)
        ev_stop_close(&w)
    }
    write_str(&w, " déborde d'un ")
    ev_kind(&w, k)
    write_str(&w, ", sous overflow(check)")
    ev_stop_close(&w)
}

// wrap(elem, v) != v pour l'élément k de la table (evaluate.fill)
fn ev_elem_fail(p: ptr<P>, k: u64, v: u64, neg: u64, ek: u64) {
    var w: Writer
    err_writer(&w)
    ev_open(p, &w)
    write_str(&w, "élément ")
    write_u64(&w, k)
    write_str(&w, " : ")
    ev_int(&w, v, neg)
    write_str(&w, " ne tient pas dans ")
    ev_kind(&w, ek)
    write_str(&w, " (")
    ev_kind(&w, ek)
    write_str(&w, "(...) le tronque)")
    ev_close(&w)
}

// une erreur d'Evaluator.call : « f(1, 2) : pourquoi », les arguments tels que reçus (args, la
// liste des paramètres que run a faite : leur valeur d'origine en 5, son signe en 4)
fn ev_call_fail(p: ptr<P>, f: u64, args: u64, why: slice<u8>) {
    var w: Writer
    err_writer(&w)
    ev_open(p, &w)
    write_str(&w, text_of(p, get(p, f, 2)))
    write_byte(&w, '(')
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        var c: u64 = slot(p, args, get(p, prm, 2))
        ev_int(&w, get(p, c, 5), get(p, c, 4))
        prm = get(p, prm, 7)
        if (prm != NIL) {
            write_str(&w, ", ")
        }
    }
    write_str(&w, ") : ")
    write_str(&w, why)
    ev_close(&w)
}

// la case d'une variable dans l'environnement (une liste de N_PAIR nom, valeur), NIL sinon
fn slot(p: ptr<P>, env: u64, name: u64) -> u64 {
    var k: u64 = env
    while (k != NIL) {
        if (same_text(p, get(p, k, 2), name)) {
            return k
        }
        k = get(p, k, 7)
    }
    return NIL
}

// Evaluator.expr : la valeur de e, calculée dans le type want de ce qui la reçoit (ou le sien, s'il
// est plus large). Un entier de Python : ses 64 bits, et EV_NEG = 1 s'il est négatif (il vaut alors
// les bits - 2^64) ; les valeurs vont de -2^63 à 2^64 - 1.
fn ev(p: ptr<P>, e: u64, want: u64, env: ptr<u64>) -> u64 {
    tick(p)
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM) {
        EV_NEG = get(p, e, 3)
        return get(p, e, 2)
    }
    if (kd == N_NAME) {
        var s: u64 = slot(p, env[0], get(p, e, 2))
        if (s != NIL) {
            EV_NEG = 0
            return get(p, s, 3)
        }
        var g: u64 = known(p, get(p, e, 2))   // une constante du fichier
        if (g == NIL) {
            fail(p)
        }
        EV_NEG = get(p, g, 3)
        return get(p, g, 2)
    }
    if (kd == N_CONVERT) {
        var ck: u64 = kd_of(p, get(p, e, 2))
        if (ck == KD_BAD) {
            fail(p)
        }
        var ik: u64 = kd_expr(p, get(p, e, 4), env, 0)
        if (ik == KD_NONE) {
            ik = ck
        }
        var cv: u64 = ev(p, get(p, e, 4), ik, env)
        return kd_wrap(ck, cv)
    }
    if (kd == N_NOT) {
        var nt: u64 = ev(p, get(p, e, 4), KD_BOOL, env)
        EV_NEG = 0
        if (nt == 0) {
            return 1
        }
        return 0
    }
    if (kd == N_BOOLOP) {                      // && et || : paresseux
        var bo: slice<u8> = text_of(p, get(p, e, 2))
        var l: u64 = ev(p, get(p, e, 4), KD_BOOL, env)
        EV_NEG = 0
        if (bo[0] == '&' && l == 0) {
            return 0
        }
        if (bo[0] == '|' && l != 0) {
            return 1
        }
        var r: u64 = ev(p, get(p, e, 5), KD_BOOL, env)
        EV_NEG = 0
        if (r != 0) {
            return 1
        }
        return 0
    }
    if (kd == N_COND || kd == N_BINOP) {
        var ot: slice<u8> = text_of(p, get(p, e, 2))
        if (kd == N_COND || kd_is_cmp(ot) == 1) {  // Evaluator.compare
            var mk: u64 = kd_compare(p, e, env, 0)
            var ca: u64 = ev(p, get(p, e, 4), mk & 511, env)
            var na: u64 = EV_NEG
            var cb: u64 = ev(p, get(p, e, 5), mk & 511, env)
            var nb: u64 = EV_NEG
            if (mk != KD_BOOL && (mk & KD_UNTYPED) == 0) {   // x == -1, x un u64 : les bits de x
                ca = kd_wrap(mk, ca)
                na = EV_NEG
                cb = kd_wrap(mk, cb)
                nb = EV_NEG
            }
            EV_NEG = 0
            return kd_test(ot, ca, na, cb, nb)
        }
        var k: u64 = kd_expr(p, e, env, 0)     // le type de l'opération : le sien, ou want s'il est plus large
        if (k == KD_NONE) {
            k = want
        }
        k = kd_wider(k, want)
        var a: u64 = ev(p, get(p, e, 4), k, env)
        var oa: u64 = EV_NEG
        var bk: u64 = k
        if (word_is(ot, "<<") || word_is(ot, ">>")) {   // le compte d'un décalage, dans son propre type
            bk = kd_expr(p, get(p, e, 5), env, 0)
            if (bk == KD_NONE) {
                bk = k
            }
        }
        var b: u64 = ev(p, get(p, e, 5), bk, env)
        var nb: u64 = EV_NEG
        var v: u64 = kd_apply(p, ot, k, a, oa, b, nb)
        if (v == NONE && KD_ERR != 0) {
            ev_apply_fail(p, ot, k, a, oa, b, nb)
        }
        return v
    }
    if (kd == N_FNCALL) {
        return run(p, e, env)
    }
    fail(p)
    return 0
}

global KD_ERR: u64 = 0                   // kd_apply, une erreur (rend NONE) : 1 division par zéro,
                                         // 2 un quotient hors de i32 / i64, 3 un débordement (overflow(check))

// a < b et les autres, a et b des entiers de Python (leurs bits et leur signe) : 1 si vraie
fn kd_test(o: slice<u8>, a: u64, na: u64, b: u64, nb: u64) -> u64 {
    var same: u64 = 0
    if (a == b && na == nb) {
        same = 1
    }
    var lt: u64 = 0                            // a < b
    if (na != nb) {
        lt = na
    } else if (a < b) {
        lt = 1
    }
    var le: u64 = lt | same
    if (word_is(o, "==")) {
        return same
    }
    if (word_is(o, "!=")) {
        return 1 - same
    }
    if (word_is(o, "<")) {
        return lt
    }
    if (word_is(o, "<=")) {
        return le
    }
    if (word_is(o, ">")) {
        return 1 - le
    }
    return 1 - lt
}

// 1 si a o b (+, -, *), le résultat exact d'entiers de Python, tient dans k : calculé sur 128 bits
// (hi, lo) en complément à deux, puis ramené à un entier de 64 bits et son signe s'il y tient
fn kd_exact(o: u64, k: u64, a: u64, na: u64, b: u64, nb: u64) -> u64 {
    var ha: u64 = 0
    if (na == 1) {
        ha = 0xFFFFFFFFFFFFFFFF
    }
    var hb: u64 = 0
    if (nb == 1) {
        hb = 0xFFFFFFFFFFFFFFFF
    }
    var lo: u64 = 0
    var hi: u64 = 0
    if (o == '+') {
        lo = a + b
        hi = ha + hb
        if (lo < a) {
            hi += 1
        }
    } else if (o == '-') {
        lo = a - b
        hi = ha - hb
        if (a < b) {
            hi -= 1
        }
    } else {                                   // |a| * |b|, puis le signe
        var ma: u64 = a
        if (na == 1) {
            ma = 0 - a
        }
        var mb: u64 = b
        if (nb == 1) {
            mb = 0 - b
        }
        if (ma != 0 && mb > 0xFFFFFFFFFFFFFFFF / ma) {
            return 0
        }
        lo = ma * mb
        if (na != nb && lo != 0) {
            hi = 0xFFFFFFFFFFFFFFFF
            lo = 0 - lo
        }
    }
    var neg: u64 = 0
    if (hi == 0xFFFFFFFFFFFFFFFF) {
        if ((lo >> 63) == 0) {
            return 0
        }
        neg = 1
    } else if (hi != 0) {
        return 0
    }
    return kd_fits(k, lo, neg)
}

// Evaluator.apply : a o b dans le type k (a, b : des entiers de Python, leurs bits et leur signe) ;
// le résultat ramené à k, EV_NEG son signe. Une erreur : KD_ERR (son genre) et NONE.
fn kd_apply(p: ptr<P>, o: slice<u8>, k: u64, a: u64, na: u64, b: u64, nb: u64) -> u64 {
    KD_ERR = 0
    if (word_is(o, "<<")) {
        return kd_wrap(k, a << (b & 63))
    }
    if (word_is(o, ">>")) {                    // wrap(kind, a) >> b : arithmétique pour un iN négatif
        var wa: u64 = kd_wrap(k, a)
        if (EV_NEG == 1) {
            return kd_wrap(k, ((wa ^ 0xFFFFFFFFFFFFFFFF) >> (b & 63)) ^ 0xFFFFFFFFFFFFFFFF)
        }
        return kd_wrap(k, wa >> (b & 63))
    }
    if (word_is(o, "min") || word_is(o, "max")) {
        var ma: u64 = kd_wrap(k, a)
        var sa: u64 = EV_NEG
        var mb: u64 = kd_wrap(k, b)
        var sb: u64 = EV_NEG
        var take: u64 = kd_test("<", ma, sa, mb, sb)   // min : a si a < b
        if (o[1] == 'a') {                     // max : a si b < a
            take = kd_test("<", mb, sb, ma, sa)
        }
        if (take == 1) {
            return kd_wrap(k, ma)
        }
        return kd_wrap(k, mb)
    }
    if (o.len != 1) {
        fail(p)
    }
    if (EV_CHK == 1 && (o[0] == '+' || o[0] == '-' || o[0] == '*')) {
        if (kd_exact(u64(o[0]), k, a, na, b, nb) == 0) {   // sous overflow(check) : out != exact
            KD_ERR = 3
            return NONE
        }
    }
    if (o[0] == '+') {
        return kd_wrap(k, a + b)
    }
    if (o[0] == '-') {
        return kd_wrap(k, a - b)
    }
    if (o[0] == '*') {
        return kd_wrap(k, a * b)
    }
    if (o[0] == '&') {
        return kd_wrap(k, a & b)
    }
    if (o[0] == '|') {
        return kd_wrap(k, a | b)
    }
    if (o[0] == '^') {
        return kd_wrap(k, a ^ b)
    }
    if (o[0] != '/' && o[0] != '%') {
        fail(p)
    }
    if (b == 0) {                              // division par zéro
        KD_ERR = 1
        return NONE
    }
    var aa: u64 = a                            // |a| // |b|, puis le signe : vers zéro, comme evaluate.py
    if (na == 1) {
        aa = 0 - a
    }
    var ab: u64 = b
    if (nb == 1) {
        ab = 0 - b
    }
    var q: u64 = aa / ab
    if (o[0] == '/' && (k == 64 + KD_SIGNED || k == 32 + KD_SIGNED)) {   // le quotient tient dans i32, i64
        var top: u64 = 1 << ((k & 255) - 1)
        if (q > top || (q == top && na == nb)) {
            KD_ERR = 2
            return NONE
        }
    }
    if (na != nb) {
        q = 0 - q
    }
    if (o[0] == '/') {
        return kd_wrap(k, q)
    }
    return kd_wrap(k, a - q * b)
}

// f(args) : une fonction @comptime du fichier, ses paramètres u64 (Evaluator.call)
fn run(p: ptr<P>, call: u64, env: ptr<u64>) -> u64 {
    var f: u64 = comptime_fn(p, get(p, call, 2))
    if (f == NIL) {
        fail(p)
    }
    var inner: u64 = NIL
    var prm: u64 = get(p, f, 4)
    var arg: u64 = get(p, call, 4)
    while (prm != NIL && arg != NIL) {
        var pk: slice<u8> = text_of(p, get(p, prm, 3))
        if (!word_is(pk, "u64")) {
            fail(p)
        }
        var av: u64 = ev(p, arg, 64, env)      // son signe en 4, la valeur reçue en 5 (ev_call_fail)
        var cell: u64 = node(p, N_PAIR, 0, get(p, prm, 2), av, EV_NEG, av, 0)
        set(p, cell, 7, inner)
        inner = cell
        prm = get(p, prm, 7)
        arg = get(p, arg, 7)
    }
    if (prm != NIL || arg != NIL) {
        fail(p)
    }
    var rk: u64 = kd_of(p, get(p, f, 3))
    if (rk == KD_BAD) {
        fail(p)
    }
    var outer: u64 = EV_RET
    var ofn: u64 = EV_FN                       // le cadre de l'appelant, rendu au retour
    var oline: u64 = EV_LINE
    var args: u64 = inner
    EV_DEPTH += 1                              // 150 appels imbriqués au plus (MAX_DEPTH)
    if (EV_DEPTH > MAX_DEPTH) {
        ev_call_fail(p, f, args, "plus de 150 appels imbriqués à la compilation")
    }
    var obase: u64 = EV_BASE                   // un cadre neuf : wrap
    var ochk: u64 = EV_CHK
    EV_BASE = EV_MD
    EV_CHK = 0
    EV_RET = rk
    EV_FN = get(p, f, 2)
    EV_LINE = get(p, f, 1)
    var r: u64 = exec(p, get(p, f, 5), &inner)
    if (r == 0) {                              // sans return : une erreur
        ev_call_fail(p, f, args, "se termine sans return")
    }
    if (r == 2) {
        ev_call_fail(p, f, args, "break hors d'une boucle")
    }
    if (r == 3) {
        ev_call_fail(p, f, args, "continue hors d'une boucle")
    }
    EV_RET = outer
    EV_FN = ofn
    EV_LINE = oline
    EV_MD = EV_BASE
    EV_BASE = obase
    EV_CHK = ochk
    EV_DEPTH -= 1
    return kd_wrap(rk, p[0].returned)          // EV_NEG : son signe
}

global EV_NEG: u64 = 0                   // ev : 1 si la valeur rendue est négative
global EV_RET: u64 = 64                  // le type rendu par la fonction @comptime qui tourne

fn comptime_fn(p: ptr<P>, name: u64) -> u64 {
    var fs: slice<u64> = vec_slice(u64, &p[0].functions)
    for (var j: u64 = 0; j < fs.len; j += 1) {
        if (same_text(p, get(p, fs[j], 2), name) && (get(p, get(p, fs[j], 6), 5) & F_COMPTIME) != 0) {
            return fs[j]
        }
    }
    return NIL
}

// les instructions : 0 à la suite, 1 return (sa valeur dans returned), 2 break, 3 continue
// (Evaluator.block : ses modes, une copie de ceux du bloc qui l'entoure ; à sa fin, le mode de
// celui-ci revient, pas après un return, un break ou un continue)
fn exec(p: ptr<P>, body: u64, env: ptr<u64>) -> u64 {
    var depth: u64 = EV_MD
    var s: u64 = body
    while (s != NIL) {
        var r: u64 = step(p, s, env)
        if (r != 0) {
            EV_MD = depth
            return r
        }
        s = get(p, s, 7)
    }
    EV_MD = depth
    EV_CHK = ev_mode()
    return 0
}

// overflow(check) { } : les modes ouverts, du cadre qui tourne (depuis EV_BASE) et de ceux qui
// l'ont appelé ; EV_CHK, 1 si le dernier est check (frame.kinds["overflow(check)"])
const EV_NMODES = 4096
global EV_MODES: [u64; EV_NMODES]
global EV_MD: u64 = 0
global EV_BASE: u64 = 0
global EV_CHK: u64 = 0

fn ev_mode() -> u64 {
    if (EV_MD > EV_BASE) {
        return EV_MODES[EV_MD - 1]
    }
    return 0
}

// 1 si s ouvre overflow(check)
fn ev_checks(p: ptr<P>, s: u64) -> u64 {
    var what: slice<u8> = text_of(p, get(p, s, 2))
    var mode: slice<u8> = text_of(p, get(p, s, 3))
    if (word_is(what, "OverflowMode") && word_is(mode, "check")) {
        return 1
    }
    return 0
}

// OverflowMode : un mode de plus, ou (end) le dernier retiré
fn ev_mode_act(p: ptr<P>, s: u64) {
    var what: slice<u8> = text_of(p, get(p, s, 2))
    if (!word_is(what, "OverflowMode")) {
        return
    }
    var mode: slice<u8> = text_of(p, get(p, s, 3))
    if (word_is(mode, "end")) {
        if (EV_MD == EV_BASE) {
            fail(p)
        }
        EV_MD -= 1
    } else {
        if (EV_MD == EV_NMODES) {
            fail(p)
        }
        EV_MODES[EV_MD] = ev_checks(p, s)
        EV_MD += 1
    }
    EV_CHK = ev_mode()
}

// une instruction d'un bloc : un pas, puis elle (Evaluator.block)
fn step(p: ptr<P>, s: u64, env: ptr<u64>) -> u64 {
    if (get(p, s, 1) != 0) {                   // frame.line = st.line or frame.line
        EV_LINE = get(p, s, 1)
    }
    tick(p)
    return ev_act(p, s, env)
}

// une instruction sans le pas du bloc : l'init et le pas d'un for aussi (Evaluator.statement)
fn ev_act(p: ptr<P>, s: u64, env: ptr<u64>) -> u64 {
    var kd: u64 = get(p, s, 0)
    if (kd == N_MODE) {
        ev_mode_act(p, s)
        return 0
    }
    if (kd == N_OPTMODE) {
        return 0
    }
    if (kd == N_VARDECL) {
        var vk: slice<u8> = text_of(p, get(p, s, 3))
        if (!word_is(vk, "u64") || get(p, s, 4) == NIL) {  // u64 seulement, écrite tout de suite
            fail(p)
        }
        var vv: u64 = kd_wrap(64, ev(p, get(p, s, 4), 64, env))
        var cell: u64 = node(p, N_PAIR, 0, get(p, s, 2), vv, 0, 0, 0)
        set(p, cell, 7, env[0])
        env[0] = cell
        return 0
    }
    if (kd == N_ASSIGN) {
        var target: u64 = get(p, s, 4)
        if (get(p, target, 0) != N_NAME) {
            fail(p)
        }
        var cell2: u64 = slot(p, env[0], get(p, target, 2))
        if (cell2 == NIL) {
            fail(p)
        }
        var op: slice<u8> = text_of(p, get(p, s, 2))
        if (op.len == 0) {
            set(p, cell2, 3, kd_wrap(64, ev(p, get(p, s, 5), 64, env)))
            return 0
        }
        tick(p)                                // x op= e : x op e, en u64 (un BinOp et un Name de plus)
        tick(p)
        var bk: u64 = 64
        if (word_is(op, "<<") || word_is(op, ">>")) {
            bk = kd_expr(p, get(p, s, 5), env, 0)
            if (bk == KD_NONE) {
                bk = 64
            }
        }
        var nv: u64 = ev(p, get(p, s, 5), bk, env)
        var nn: u64 = EV_NEG
        var r: u64 = kd_apply(p, op, 64, get(p, cell2, 3), 0, nv, nn)
        if (r == NONE && KD_ERR != 0) {
            ev_apply_fail(p, op, 64, get(p, cell2, 3), 0, nv, nn)
        }
        set(p, cell2, 3, r)
        return 0
    }
    if (kd == N_RETURN) {
        if (get(p, s, 4) == NIL) {
            fail(p)
        }
        p[0].returned = ev(p, get(p, s, 4), EV_RET, env)
        return 1
    }
    if (kd == N_BREAK) {
        return 2
    }
    if (kd == N_CONTINUE) {
        return 3
    }
    if (kd == N_IF) {
        if (ev(p, get(p, s, 4), KD_BOOL, env) != 0) {
            return exec(p, get(p, s, 5), env)
        }
        return exec(p, get(p, s, 6), env)
    }
    if (kd == N_WHILE) {
        var wline: u64 = EV_LINE               // Evaluator.loop : la ligne remise après chaque tour
        while (ev(p, get(p, s, 4), KD_BOOL, env) != 0) {
            var wr: u64 = exec(p, get(p, s, 5), env)
            if (wr == 1) {
                return 1
            }
            if (wr == 2) {
                return 0
            }
            EV_CHK = ev_mode()                 // après un continue aussi
            EV_LINE = wline
        }
        return 0
    }
    if (kd == N_FOR) {                         // for (init; c; pas) { }
        if (get(p, s, 2) != NIL && ev_act(p, get(p, s, 2), env) != 0) {
            fail(p)
        }
        var fline: u64 = EV_LINE
        while (ev(p, get(p, s, 4), KD_BOOL, env) != 0) {
            var fr: u64 = exec(p, get(p, s, 6), env)
            if (fr == 1) {
                return 1
            }
            if (fr == 2) {
                return 0
            }
            EV_CHK = ev_mode()
            if (get(p, s, 5) != NIL) {         // le pas, à la ligne de la dernière instruction
                ev_act(p, get(p, s, 5), env)
            }
            EV_LINE = fline
        }
        return 0
    }
    fail(p)
    return 0
}

// --- les fonctions @comptime compilées pour l'hôte (#258, bootstrap/ctjit.cl) ----------------------
//
// Le même sous-ensemble que l'interpréteur (ev, step, run) et le même compte de pas : chaque
// expression et chaque instruction en coûtent un. Une forme qu'il refuserait, ou qu'il ne sait
// faire qu'à moitié (un nom déclaré plus loin, peut-être lu avant), et le JIT n'est pas fait
// (JC_BAD) : l'interpréteur seul s'en charge. Les variables : une case par nom (l'environnement
// de l'interpréteur ne retire jamais une variable : la dernière déclarée est la bonne).
// --jit-check : chaque table = |i| f(i) calculée aussi par le JIT, la valeur de chaque élément
// et le budget qui reste comparés à ceux de l'interpréteur, sur stderr.

const JC_NVARS = 512
const JC_NFNS = 256
const JC_NLOOPS = 64

global JC_CHECK: u64 = 0                 // --jit-check
global JC_DIFF: u64 = 0                  // une différence trouvée
global JC_BAD: u64 = 0
global JC_FN: [u64; JC_NFNS]             // les fonctions à faire : 0 la table, puis les @comptime
global JC_NF: u64 = 0
global JC_NAME: [u64; JC_NVARS]          // les variables de la fonction en cours
global JC_NV: u64 = 0
global JC_DEF: [u64; JC_NVARS]           // 1 : déclarée sur tous les chemins jusqu'ici
global JC_DST: [u64; JC_NVARS]           // les déclarations faites, à défaire en sortant d'un bloc
global JC_DN: u64 = 0
global JC_BRK: [u64; JC_NLOOPS]          // les boucles ouvertes : leur fin, leur suite
global JC_CNT: [u64; JC_NLOOPS]
global JC_NL: u64 = 0
global JC_RET: u64 = 64                  // le type rendu par la fonction en cours (kd_of)
global JC_AT: u64 = 0                    // l'adresse de la table compilée

// l'opération d'un texte d'arith : 0 si arith la refuse
fn jc_opcode(o: slice<u8>) -> u64 {
    if (o.len == 2 && o[1] == '=') {
        if (o[0] == '=') {
            return JT_EQ
        }
        if (o[0] == '!') {
            return JT_NE
        }
        if (o[0] == '<') {
            return JT_LE
        }
        return JT_GE
    }
    if (word_is(o, "<")) {
        return JT_LT
    }
    if (word_is(o, ">")) {
        return JT_GT
    }
    if (word_is(o, "<<")) {
        return JT_SHL
    }
    if (word_is(o, ">>")) {
        return JT_SHR
    }
    if (word_is(o, "min")) {
        return JT_MIN
    }
    if (word_is(o, "max")) {
        return JT_MAX
    }
    if (o.len != 1) {
        return 0
    }
    if (o[0] == '+') {
        return JT_ADD
    }
    if (o[0] == '-') {
        return JT_SUB
    }
    if (o[0] == '*') {
        return JT_MUL
    }
    if (o[0] == '&') {
        return JT_AND
    }
    if (o[0] == '|') {
        return JT_OR
    }
    if (o[0] == '^') {
        return JT_XOR
    }
    if (o[0] == '/') {
        return JT_DIV
    }
    if (o[0] == '%') {
        return JT_MOD
    }
    return 0
}

fn jc_slot(p: ptr<P>, name: u64) -> u64 {
    for (var k: u64 = 0; k < JC_NV; k += 1) {
        if (same_text(p, JC_NAME[k], name)) {
            return k
        }
    }
    return NONE
}

fn jc_add(p: ptr<P>, name: u64) {
    if (jc_slot(p, name) != NONE) {
        return
    }
    if (JC_NV == JC_NVARS) {
        JC_BAD = 1
        return
    }
    JC_NAME[JC_NV] = name
    JC_DEF[JC_NV] = 0
    JC_NV += 1
}

// les noms déclarés dans s et ses blocs
fn jc_collect(p: ptr<P>, s: u64) {
    var at: u64 = s
    while (at != NIL) {
        var kd: u64 = get(p, at, 0)
        if (kd == N_VARDECL) {
            jc_add(p, get(p, at, 2))
        } else if (kd == N_IF) {
            jc_collect(p, get(p, at, 5))
            jc_collect(p, get(p, at, 6))
        } else if (kd == N_WHILE) {
            jc_collect(p, get(p, at, 5))
        } else if (kd == N_FOR) {
            jc_collect(p, get(p, at, 2))
            jc_collect(p, get(p, at, 5))
            jc_collect(p, get(p, at, 6))
        }
        at = get(p, at, 7)
    }
}

fn jc_define(k: u64) {
    if (JC_DEF[k] == 0) {
        JC_DEF[k] = 1
        JC_DST[JC_DN] = k
        JC_DN += 1
    }
}

// la sortie d'un bloc : ses déclarations ne sont plus sûres
fn jc_unscope(m: u64) {
    while (JC_DN > m) {
        JC_DN -= 1
        JC_DEF[JC_DST[JC_DN]] = 0
    }
}

fn jc_fn_id(f: u64) -> u64 {
    for (var k: u64 = 1; k < JC_NF; k += 1) {
        if (JC_FN[k] == f) {
            return k
        }
    }
    if (JC_NF == JC_NFNS) {
        JC_BAD = 1
        return 0
    }
    JC_FN[JC_NF] = f
    JC_NF += 1
    return JC_NF - 1
}

// le signe de la valeur courante, comme ev le donne (EV_NEG) : JC_CLS = 1 si elle est négative dès
// que son bit 63 l'est (un iN, un littéral négatif), 0 si elle ne l'est jamais, 2 l'un ou l'autre
// (un littéral positif sous 2^63 : son bit 63 est nul)
global JC_CLS: u64 = 0
global JC_TOP: u64 = 0                   // JC_CLS de la table compilée

fn jc_negative(v: u64) -> u64 {
    if (JC_TOP == 1) {
        return v >> 63
    }
    return 0
}

fn jc_literal(v: u64, neg: u64) -> u64 {
    if (neg == 1) {
        return 1
    }
    if ((v >> 63) == 0) {
        return 2
    }
    return 0
}

fn jc_sign(k: u64) -> u64 {
    if ((k & KD_SIGNED) != 0) {
        return 1
    }
    return 0
}

// la valeur courante ramenée au type k (kd_wrap)
fn jc_wrap(k: u64) {
    if (k == KD_BOOL) {
        jt_truth()
        return
    }
    var t: u64 = kd_jt(k)
    if (t != NONE) {
        jt_wrap(t)
    }
}

// l'expression e, calculée dans le type want (ev) ; JC_CLS, le signe de sa valeur
fn jc_ev(p: ptr<P>, e: u64, want: u64) {
    if (JC_BAD == 1) {
        return
    }
    jt_tick(1)
    JC_CLS = 0
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM) {
        jt_imm(get(p, e, 2))
        JC_CLS = jc_literal(get(p, e, 2), get(p, e, 3))
        return
    }
    if (kd == N_NAME) {
        var k: u64 = jc_slot(p, get(p, e, 2))
        if (k != NONE) {
            if (JC_DEF[k] == 0) {
                JC_BAD = 1
                return
            }
            jt_load(k)
            return
        }
        var g: u64 = known(p, get(p, e, 2))
        if (g == NIL) {
            JC_BAD = 1
            return
        }
        jt_imm(get(p, g, 2))
        JC_CLS = jc_literal(get(p, g, 2), get(p, g, 3))
        return
    }
    var no_env: u64 = NIL
    if (kd == N_CONVERT) {
        var ck: u64 = kd_of(p, get(p, e, 2))
        if (ck == KD_BAD) {
            JC_BAD = 1
            return
        }
        var ik: u64 = kd_expr(p, get(p, e, 4), &no_env, 1)
        if (ik == KD_NONE) {
            ik = ck
        }
        jc_ev(p, get(p, e, 4), ik)
        jc_wrap(ck)
        JC_CLS = jc_sign(ck)
        return
    }
    if (kd == N_NOT) {
        jc_ev(p, get(p, e, 4), KD_BOOL)
        jt_not()
        JC_CLS = 0
        return
    }
    if (kd == N_BOOLOP) {                      // && et || : paresseux
        var bo: slice<u8> = text_of(p, get(p, e, 2))
        jc_ev(p, get(p, e, 4), KD_BOOL)
        if (bo[0] != '&' && bo[0] != '|') {
            jc_ev(p, get(p, e, 5), KD_BOOL)
            jt_truth()
            JC_CLS = 0
            return
        }
        var cut: u64 = jt_label_new()
        var done: u64 = jt_label_new()
        if (bo[0] == '&') {
            jt_jump_if(cut, 0)
        } else {
            jt_jump_if(cut, 1)
        }
        jc_ev(p, get(p, e, 5), KD_BOOL)
        jt_truth()
        jt_jump(done)
        jt_label(cut)
        if (bo[0] == '&') {
            jt_imm(0)
        } else {
            jt_imm(1)
        }
        jt_label(done)
        JC_CLS = 0
        return
    }
    if (kd == N_COND || kd == N_BINOP) {
        var ot: slice<u8> = text_of(p, get(p, e, 2))
        var op: u64 = jc_opcode(ot)
        if (op == 0) {
            JC_BAD = 1
            return
        }
        if (kd == N_COND || kd_is_cmp(ot) == 1) {  // comparés dans leur type, comme ev (#891)
            jc_compare(p, e, op)
            JC_CLS = 0
            return
        }
        jc_arith(p, e, op, ot, want)
        return
    }
    if (kd == N_FNCALL) {
        var f: u64 = comptime_fn(p, get(p, e, 2))
        if (f == NIL) {
            JC_BAD = 1
            return
        }
        var rk: u64 = kd_of(p, get(p, f, 3))
        if (rk == KD_BAD) {
            JC_BAD = 1
            return
        }
        var prm: u64 = get(p, f, 4)
        var arg: u64 = get(p, e, 4)
        var n: u64 = 0
        while (prm != NIL && arg != NIL) {
            var pk: slice<u8> = text_of(p, get(p, prm, 3))
            if (!word_is(pk, "u64")) {
                JC_BAD = 1
                return
            }
            jc_ev(p, arg, 64)
            jt_push()
            n += 1
            prm = get(p, prm, 7)
            arg = get(p, arg, 7)
        }
        if (prm != NIL || arg != NIL) {
            JC_BAD = 1
            return
        }
        jt_call(jc_fn_id(f), n)
        JC_CLS = jc_sign(rk)
        return
    }
    JC_BAD = 1
}

// Evaluator.compare : les deux côtés ramenés au type de la comparaison, comparés signés s'il l'est ;
// des littéraux seuls de signes différents : l'interpréteur seul
fn jc_compare(p: ptr<P>, e: u64, op: u64) {
    var no_env: u64 = NIL
    var mk: u64 = kd_compare(p, e, &no_env, 1)
    var typed: u64 = 1
    if (mk == KD_BOOL || (mk & KD_UNTYPED) != 0) {
        typed = 0
    }
    jc_ev(p, get(p, e, 4), mk & 511)
    var la: u64 = JC_CLS
    if (typed == 1) {
        jc_wrap(mk)
        la = jc_sign(mk)
    }
    jt_push()
    jc_ev(p, get(p, e, 5), mk & 511)
    var lb: u64 = JC_CLS
    if (typed == 1) {
        jc_wrap(mk)
        lb = jc_sign(mk)
    }
    if (la == 2) {                             // un littéral positif : le signe de l'autre côté
        la = lb
    }
    if (lb == 2) {
        lb = la
    }
    if (la != lb) {                            // des littéraux de signes différents : l'interpréteur
        JC_BAD = 1
        return
    }
    if (la == 1) {                             // signée : le bit de signe retourné, des deux côtés
        jt_flip_pushed()
        jt_flip()
    }
    jt_op(op)
}

// Evaluator.expr d'une opération : dans son type, ou want s'il est plus large (Evaluator.apply)
fn jc_arith(p: ptr<P>, e: u64, op: u64, ot: slice<u8>, want: u64) {
    var no_env: u64 = NIL
    var k: u64 = kd_expr(p, e, &no_env, 1)
    if (k == KD_NONE) {
        k = want
    }
    k = kd_wider(k, want)
    var shift: u64 = 0
    if (op == JT_SHL || op == JT_SHR) {
        shift = 1
    }
    jc_ev(p, get(p, e, 4), k)
    var ca: u64 = JC_CLS
    if (op == JT_SHR || op == JT_MIN || op == JT_MAX) {   // wrap(kind, a) d'abord
        jc_wrap(k)
        ca = jc_sign(k)
    }
    if ((op == JT_MIN || op == JT_MAX) && ca == 1) {
        jt_flip()
    }
    jt_push()
    var bk: u64 = k
    if (shift == 1) {                          // le compte d'un décalage, dans son propre type
        bk = kd_expr(p, get(p, e, 5), &no_env, 1)
        if (bk == KD_NONE) {
            bk = k
        }
    }
    jc_ev(p, get(p, e, 5), bk)
    var cb: u64 = JC_CLS
    jc_apply(op, k, ca, cb)
}

// la valeur courante = (dépilée, signe ca) op (valeur courante, signe cb), dans le type k ; ramenée à k
fn jc_apply(op: u64, k: u64, ca: u64, cb: u64) {
    var sk: u64 = jc_sign(k)
    if (op == JT_MIN || op == JT_MAX) {
        jc_wrap(k)
        if (sk == 1) {                         // signés : comparés les bits de signe retournés
            jt_flip()
            jt_op(op)
            jt_flip()
        } else {
            jt_op(op)
        }
    } else if (op == JT_SHR && sk == 1) {
        jt_op(JT_SAR)
    } else if (op == JT_DIV || op == JT_MOD) {
        var chk: u64 = 0
        if (op == JT_DIV && (k == 64 + KD_SIGNED || k == 32 + KD_SIGNED)) {
            chk = k & 255
        }
        var rem: u64 = 0
        if (op == JT_MOD) {
            rem = 1
        }
        jt_divide(rem, ca, cb, chk)
    } else {
        jt_op(op)
    }
    jc_wrap(k)
    JC_CLS = sk
}

fn jc_stmts(p: ptr<P>, s: u64) {
    var at: u64 = s
    while (at != NIL && JC_BAD == 0) {
        jc_step(p, at)
        at = get(p, at, 7)
    }
}

// l'instruction d'une boucle for (init, pas) : une déclaration ou une affectation seulement
fn jc_simple(p: ptr<P>, s: u64) -> u64 {
    var kd: u64 = get(p, s, 0)
    if (kd == N_VARDECL || kd == N_ASSIGN || kd == N_MODE || kd == N_OPTMODE) {
        return 1
    }
    return 0
}

fn jc_loop(brk: u64, cnt: u64) {
    if (JC_NL == JC_NLOOPS) {
        JC_BAD = 1
        return
    }
    JC_BRK[JC_NL] = brk
    JC_CNT[JC_NL] = cnt
    JC_NL += 1
}

// une instruction d'un bloc (step) : un pas, puis elle
fn jc_step(p: ptr<P>, s: u64) {
    if (JC_BAD == 1) {
        return
    }
    jt_tick(1)
    jc_act(p, s)
}

// une instruction sans le pas du bloc (ev_act) : l'init et le pas d'un for aussi
fn jc_act(p: ptr<P>, s: u64) {
    if (JC_BAD == 1) {
        return
    }
    var kd: u64 = get(p, s, 0)
    if (kd == N_MODE && ev_checks(p, s) == 1) {   // overflow(check) : l'interpréteur seul (#905)
        JC_BAD = 1
        return
    }
    if (kd == N_MODE || kd == N_OPTMODE) {
        return
    }
    if (kd == N_VARDECL) {
        var vk: slice<u8> = text_of(p, get(p, s, 3))
        if (!word_is(vk, "u64") || get(p, s, 4) == NIL) {
            JC_BAD = 1
            return
        }
        jc_ev(p, get(p, s, 4), 64)
        var k: u64 = jc_slot(p, get(p, s, 2))
        if (k == NONE) {
            JC_BAD = 1
            return
        }
        jt_store(k)
        jc_define(k)
        return
    }
    if (kd == N_ASSIGN) {
        var target: u64 = get(p, s, 4)
        if (get(p, target, 0) != N_NAME) {
            JC_BAD = 1
            return
        }
        var ka: u64 = jc_slot(p, get(p, target, 2))
        if (ka == NONE) {
            JC_BAD = 1
            return
        }
        if (JC_DEF[ka] == 0) {
            JC_BAD = 1
            return
        }
        var ot: slice<u8> = text_of(p, get(p, s, 2))
        if (ot.len > 0) {                      // x op= e : x op e, en u64 (un BinOp et un Name de plus)
            var op: u64 = jc_opcode(ot)
            if (op == 0 || kd_is_cmp(ot) == 1) {
                JC_BAD = 1
                return
            }
            jt_tick(2)
            jt_load(ka)
            jt_push()
            var bk: u64 = 64
            var no_env: u64 = NIL
            if (op == JT_SHL || op == JT_SHR) {
                bk = kd_expr(p, get(p, s, 5), &no_env, 1)
                if (bk == KD_NONE) {
                    bk = 64
                }
            }
            jc_ev(p, get(p, s, 5), bk)
            jc_apply(op, 64, 0, JC_CLS)
        } else {
            jc_ev(p, get(p, s, 5), 64)
        }
        jt_store(ka)
        return
    }
    if (kd == N_RETURN) {
        if (get(p, s, 4) == NIL) {
            JC_BAD = 1
            return
        }
        jc_ev(p, get(p, s, 4), JC_RET)
        jc_wrap(JC_RET)
        jt_return()
        return
    }
    if (kd == N_BREAK || kd == N_CONTINUE) {
        if (JC_NL == 0) {                      // hors d'une boucle : run échoue
            jt_fail()
        } else if (kd == N_BREAK) {
            jt_jump(JC_BRK[JC_NL - 1])
        } else {
            jt_jump(JC_CNT[JC_NL - 1])
        }
        return
    }
    if (kd == N_IF) {
        var other: u64 = jt_label_new()
        var after: u64 = jt_label_new()
        jc_ev(p, get(p, s, 4), KD_BOOL)
        jt_jump_if(other, 0)
        var m: u64 = JC_DN
        jc_stmts(p, get(p, s, 5))
        jc_unscope(m)
        jt_jump(after)
        jt_label(other)
        jc_stmts(p, get(p, s, 6))
        jc_unscope(m)
        jt_label(after)
        return
    }
    if (kd == N_WHILE) {
        var head: u64 = jt_label_new()
        var out: u64 = jt_label_new()
        if (get(p, s, 4) == NIL) {
            JC_BAD = 1
            return
        }
        jt_label(head)
        jc_ev(p, get(p, s, 4), KD_BOOL)
        jt_jump_if(out, 0)
        jc_loop(out, head)
        var mw: u64 = JC_DN
        jc_stmts(p, get(p, s, 5))
        jc_unscope(mw)
        JC_NL -= 1
        jt_jump(head)
        jt_label(out)
        return
    }
    if (kd == N_FOR) {                         // for (init; c; pas) { }
        var init: u64 = get(p, s, 2)
        var next_s: u64 = get(p, s, 5)
        if (get(p, s, 4) == NIL) {
            JC_BAD = 1
            return
        }
        if (init != NIL) {
            if (jc_simple(p, init) == 0) {
                JC_BAD = 1
                return
            }
            jc_act(p, init)
        }
        var top: u64 = jt_label_new()
        var cont: u64 = jt_label_new()
        var leave: u64 = jt_label_new()
        jt_label(top)
        jc_ev(p, get(p, s, 4), KD_BOOL)
        jt_jump_if(leave, 0)
        jc_loop(leave, cont)
        var mf: u64 = JC_DN
        jc_stmts(p, get(p, s, 6))
        jc_unscope(mf)
        JC_NL -= 1
        jt_label(cont)
        if (next_s != NIL) {
            if (jc_simple(p, next_s) == 0) {
                JC_BAD = 1
                return
            }
            jc_act(p, next_s)
            jc_unscope(mf)
        }
        jt_jump(top)
        jt_label(leave)
        return
    }
    JC_BAD = 1
}

// la fonction @comptime JC_FN[id] (run)
fn jc_function(p: ptr<P>, id: u64) {
    var f: u64 = JC_FN[id]
    jc_unscope(0)
    JC_NV = 0
    JC_NL = 0
    var n: u64 = 0
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        if (jc_slot(p, get(p, prm, 2)) != NONE) {   // deux paramètres du même nom
            JC_BAD = 1
            return
        }
        jc_add(p, get(p, prm, 2))
        n += 1
        prm = get(p, prm, 7)
    }
    jc_collect(p, get(p, f, 5))
    JC_RET = kd_of(p, get(p, f, 3))
    if (JC_RET == KD_BAD || JC_BAD == 1) {
        JC_BAD = 1
        return
    }
    jt_function(id, n, JC_NV)
    for (var k: u64 = 0; k < n; k += 1) {
        jc_define(k)
    }
    jc_stmts(p, get(p, f, 5))
    jt_fail()                                  // la fin sans return : run échoue
}

/// jc_compile_fill(p, f, ek) : le corps de la table f (= |i| e) et les @comptime qu'il appelle,
/// compilés pour l'hôte et placés ; 0, ou 1 si le JIT ne sait pas (l'interpréteur seul alors)
fn jc_compile_fill(p: ptr<P>, f: u64, ek: u64) -> u64 {
    JC_BAD = 0
    JC_NF = 1
    JC_FN[0] = f
    jt_begin(jit_arch())
    jc_unscope(0)
    JC_NV = 0
    JC_NL = 0
    jc_add(p, get(p, f, 2))
    jt_function(0, 1, 1)
    jc_define(0)
    jc_ev(p, get(p, f, 4), ek)                 // Evaluator.expr(body, elem)
    JC_TOP = JC_CLS
    jt_return()
    for (var id: u64 = 1; id < JC_NF; id += 1) {
        if (JC_BAD == 0) {
            jc_function(p, id)
        }
    }
    if (JC_BAD == 1) {
        return 1
    }
    if (jt_place() != 0) {
        return 1
    }
    JC_AT = jt_address(0)
    if (JC_AT == 0) {
        return 1
    }
    return 0
}

/// jc_args(argc, argv) : --jit-check parmi les arguments, JC_CHECK = 1
fn jc_args(argc: i32, argv: ptr<ptr<u8>>) {
    var want: slice<u8> = "--jit-check"
    for (var k: u64 = 1; k < u64(argc); k += 1) {
        var a: ptr<u8> = argv[k]
        var same: u64 = 1
        for (var j: u64 = 0; j < want.len; j += 1) {
            if (a[j] != want[j]) {
                same = 0
                break
            }
        }
        if (same == 1 && a[want.len] == 0) {
            JC_CHECK = 1
        }
    }
}

// une ligne de --jit-check : « comptime jit : NOM : quoi [k] »
fn jc_note(p: ptr<P>, g: u64, what: slice<u8>, k: u64) {
    eprint("comptime jit : ")
    var gname: slice<u8> = text_of(p, get(p, g, 2))
    eprint(gname)
    eprint(" : ")
    eprint(what)
    if (k != NONE) {
        var d: [u8; 24]
        var n: u64 = 24
        var x: u64 = k
        n -= 1
        d[n] = u8('0' + x % 10)
        x = x / 10
        while (x > 0) {
            n -= 1
            d[n] = u8('0' + x % 10)
            x = x / 10
        }
        eprint(" ")
        eprint(d[n..24])
    }
    eprint("\n")
}

// -2.5 : le repr de Python, avec son signe (le lexème du flottant, puis son repr précédé de -)
fn negative_float(p: ptr<P>) -> u64 {
    var ft: slice<u8> = text_of(p, source_ref(p, p[0].at, p[0].at + 1))
    next(p)
    var rr: u64 = float_repr(p, ft)
    var m: u64 = mark(p)
    put_byte(p, '-')
    put_ref(p, rr)
    return since(p, m)
}

fn gval(p: ptr<P>) -> u64 {
    var neg: bool = accept(p, "-")
    if (kind(p) != T_INT) {
        fail(p)
    }
    var v: u64 = int_value(p)
    next(p)
    if (neg) {
        return 0 - v
    }
    return v
}

fn schedule(p: ptr<P>, ln: u64, attrs: u64) -> u64 {
    var name: u64 = dotted(p)
    expect(p, "=")
    var f: u64 = dotted(p)
    expect(p, "(")
    var args: u64 = NIL
    if (!is(p, ")")) {
        while (1 == 1) {
            var an: u64 = dotted(p)
            expect(p, "=")
            var av: u64 = NIL
            if (kind(p) == T_INT) {
                av = imm(p, int_value(p))
                next(p)
            } else {
                av = node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0)
            }
            args = append(p, args, node(p, N_PAIR, 0, an, av, 0, 0, 0))
            if (!accept(p, ",")) {
                break
            }
        }
    }
    expect(p, ")")
    var only: u64 = NIL
    if (accept(p, "for")) {
        while (1 == 1) {
            only = append(p, only, node(p, N_NAME, 0, dotted(p), 0, 0, 0, 0))
            if (!accept(p, ",")) {
                break
            }
        }
    }
    end_line(p)
    var sx: u64 = NIL
    if (attrs != NIL) {
        sx = expects_of(p, attrs)
    }
    var sc: u64 = node(p, N_SCHED, ln, name, f, args, only, 0)
    attach(p, sc, sx)
    return sc
}

// interface Hash { fn hash(k: Self) -> u64 } : des méthodes, sans corps
fn interface_decl(p: ptr<P>, ln: u64) -> u64 {
    var name: u64 = dotted(p)
    var params: u64 = type_params(p)
    expect(p, "{")
    end_line(p)
    var methods: u64 = NIL
    while (!is(p, "}")) {
        var mln: u64 = line(p)
        expect(p, "fn")
        var mname: u64 = dotted(p)
        expect(p, "(")
        var mps: u64 = NIL
        if (!is(p, ")")) {
            while (1 == 1) {
                var pln: u64 = line(p)
                var pname: u64 = dotted(p)
                expect(p, ":")
                var mutable: u64 = 0
                if (accept(p, "mut")) {
                    mutable = 1
                }
                mps = append(p, mps, node(p, N_PARAM, pln, pname, parse_kind(p), 0, mutable, 0))
                if (!accept(p, ",")) {
                    break
                }
            }
        }
        expect(p, ")")
        var ret: u64 = NONE
        if (accept(p, "->")) {
            ret = parse_kind(p)
        }
        end_line(p)
        methods = append(p, methods, node(p, N_METHOD, mln, mname, 0, mps, ret, 0))
    }
    expect(p, "}")
    end_line(p)
    return node(p, N_IFACE, ln, name, 0, methods, params, 0)
}

// impl Hash for u64 { fn hash(k: u64) -> u64 { ... } }
fn impl_decl(p: ptr<P>, ln: u64) -> u64 {
    var iface: u64 = parse_kind(p)
    expect(p, "for")
    var ty: u64 = parse_kind(p)
    expect(p, "{")
    end_line(p)
    var fns: u64 = NIL
    while (!is(p, "}")) {
        var fln: u64 = line(p)
        var attrs: u64 = NIL
        if (is(p, "@")) {
            attrs = attributes(p)
        }
        expect(p, "fn")
        fns = append(p, fns, function(p, fln, attrs, 0))
    }
    expect(p, "}")
    end_line(p)
    return node(p, N_IMPL, ln, iface, ty, fns, 0, 0)
}

// (comptime T: type, comptime U: type) : les noms, des N_NAME ; NIL sans
fn type_params(p: ptr<P>) -> u64 {
    var names: u64 = NIL
    if (accept(p, "(")) {
        while (1 == 1) {
            expect(p, "comptime")
            var tn: u64 = dotted(p)
            expect(p, ":")
            var tk: u64 = parse_kind(p)        // comptime N: u64 : un nombre (numbers)
            var tt: slice<u8> = text_of(p, tk)
            if (word_is(tt, "type")) {
                tk = NONE
            }
            names = append(p, names, node(p, N_NAME, 0, tn, tk, 0, 0, 0))
            if (!accept(p, ",")) {
                break
            }
        }
        expect(p, ")")
    }
    return names
}

fn struct_decl(p: ptr<P>, ln: u64) -> u64 {
    var name: u64 = dotted(p)
    var params: u64 = type_params(p)
    expect(p, "{")
    var fields: u64 = NIL
    var lines: bool = 0
    if (kind(p) == T_NL) {
        lines = 1
        next(p)
    }
    while (!is(p, "}")) {
        var fname: u64 = dotted(p)
        expect(p, ":")
        var k: u64 = parse_kind(p)
        fields = append(p, fields, node(p, N_PARAM, 0, fname, k, 0, 0, 0))
        if (lines) {
            end_line(p)
        } else {
            if (!accept(p, ",")) {
                break
            }
        }
    }
    expect(p, "}")
    end_line(p)
    return node(p, N_STRUCT, ln, name, 0, fields, params, 0)
}

// Nom.Variante, la constante d'une variante
fn variant_global(p: ptr<P>, ln: u64, name: u64, v: u64, base: u64, value: u64) {
    var m: u64 = mark(p)
    put_ref(p, name)
    put_byte(p, '.')
    put_ref(p, v)
    var full: u64 = since(p, m)
    var imm: u64 = node(p, N_IMM, 0, value, 0, 0, 0, 0)
    vec_push_or_exit(u64, &p[0].globals, &p[0].heap, node(p, N_GLOBAL, ln, full, base, NONE, imm, 1))
}

// enum Op { Add, Sub = 7 }, enum Op: u8 { ... } (une variante par ligne aussi)
fn enum_decl(p: ptr<P>, ln: u64) {
    var name: u64 = dotted(p)
    var base: u64 = word_ref(p, "u64")
    if (accept(p, ":")) {
        base = dotted(p)
    }
    expect(p, "{")
    var lines: bool = 0
    if (kind(p) == T_NL) {
        lines = 1
        next(p)
    }
    var variants: u64 = NIL
    var value: u64 = 0
    while (1 == 1) {
        var v: u64 = dotted(p)
        if (accept(p, "=")) {
            if (kind(p) != T_INT) {
                fail(p)
            }
            value = int_value(p)
            next(p)
        }
        variants = append(p, variants, node(p, N_PAIR, 0, v, value, 0, 0, 0))
        variant_global(p, ln, name, v, base, value)
        value += 1
        if (lines) {
            end_line(p)
            if (is(p, "}")) {
                break
            }
        } else {
            if (!accept(p, ",")) {
                break
            }
        }
    }
    expect(p, "}")
    end_line(p)
    vec_push_or_exit(u64, &p[0].enums, &p[0].heap, node(p, N_ENUM, ln, name, base, variants, NONE, NONE))
}

// union U { a: u64, none } : une structure (tag, champs typés), une enum U#tag des variantes
fn union_decl(p: ptr<P>, ln: u64) {
    var name: u64 = dotted(p)
    var params: u64 = type_params(p)
    var m: u64 = mark(p)
    put_ref(p, name)
    put_str(p, "#tag")
    var tag: u64 = since(p, m)
    var base: u64 = word_ref(p, "u8")
    expect(p, "{")
    var lines: bool = 0
    if (kind(p) == T_NL) {
        lines = 1
        next(p)
    }
    var fields: u64 = node(p, N_PARAM, 0, word_ref(p, "tag"), tag, 0, 0, 0)
    var variants: u64 = NIL
    var value: u64 = 0
    while (1 == 1) {
        var v: u64 = dotted(p)
        if (accept(p, ":")) {
            fields = append(p, fields, node(p, N_PARAM, 0, v, parse_kind(p), 0, 0, 0))
        }
        variants = append(p, variants, node(p, N_PAIR, 0, v, value, 0, 0, 0))
        variant_global(p, ln, name, v, base, value)
        value += 1
        if (lines) {
            end_line(p)
            if (is(p, "}")) {
                break
            }
        } else {
            if (!accept(p, ",")) {
                break
            }
        }
    }
    expect(p, "}")
    end_line(p)
    vec_push_or_exit(u64, &p[0].structs, &p[0].heap, node(p, N_STRUCT, ln, name, 1, fields, params, 0))
    var sm: u64 = mark(p)
    put_str(p, "union ")
    put_ref(p, name)
    var shown: u64 = since(p, sm)
    vec_push_or_exit(u64, &p[0].enums, &p[0].heap, node(p, N_ENUM, ln, tag, base, variants, name, shown))
}

// test "nom" { ... }
fn test_decl(p: ptr<P>, ln: u64) {
    if (kind(p) != T_STRING) {
        fail(p)
    }
    var name: u64 = string_ref(p)
    next(p)
    vec_truncate(u64, &p[0].taken, 0)
    vec_truncate(u64, &p[0].visible, 0)
    vec_truncate(u64, &p[0].renamed, 0)
    p[0].in_test = 1
    var body: u64 = block(p)
    p[0].in_test = 0
    end_line(p)
    vec_push_or_exit(u64, &p[0].tests, &p[0].heap, node(p, N_TEST, ln, name, 0, 0, body, 0))
}

// @expect(...) sur chaque ligne, puis struct : les contrats de disposition d'une struct (exprs._check_layout)
fn expects_then_struct(p: ptr<P>) -> bool {
    var k: u64 = p[0].at
    var seen: u64 = 0
    while (is_at(p, k, "@") && is_at(p, k + 1, "expect")) {
        while (kind_at(p, k) != T_NL && kind_at(p, k) != T_END) {
            k += 1
        }
        if (kind_at(p, k) == T_END) {
            return 0
        }
        k += 1
        seen = 1
    }
    return seen == 1 && is_at(p, k, "struct")
}

fn module(p: ptr<P>) {
    p[0].budget_twice = 0
    if (kind(p) == T_NL) {
        next(p)
    }
    while (kind(p) != T_END) {
        var ln: u64 = line(p)
        if (is(p, "@") && is_at(p, p[0].at + 1, "opt_budget")) {  // @opt_budget(statements <= 400)
            next(p)
            next(p)
            expect(p, "(")
            var lims: u64 = NIL
            while (1 == 1) {
                lims = append(p, lims, opt_most(p))
                if (!accept(p, ",")) {
                    break
                }
            }
            expect(p, ")")
            end_line(p)
            if (p[0].budget == NIL) {
                p[0].budget = lims
            } else if (p[0].budget_twice == 0) {
                p[0].budget_twice = ln
            }
            continue
        }
        if (is(p, "@") && is_at(p, p[0].at + 1, "safety")) {  // @safety(ptr)
            next(p)
            next(p)
            expect(p, "(")
            if (!is(p, "ptr")) {
                fail(p)
            }
            next(p)
            expect(p, ")")
            end_line(p)
            p[0].safety = 1
            continue
        }
        if (accept(p, "import")) {
            var name: u64 = dotted(p)
            var alias: u64 = NONE
            if (accept(p, "as")) {
                alias = dotted(p)
            }
            end_line(p)
            vec_push_or_exit(u64, &p[0].imports, &p[0].heap, node(p, N_IMPORT, ln, name, alias, 0, 0, 0))
        } else if (expects_then_struct(p)) {   // @expect(padding == 0) puis struct Item { ... }
            var sexp: u64 = NIL
            while (is(p, "@")) {
                var sln: u64 = line(p)
                next(p)
                sexp = append(p, sexp, expectation(p, sln))
                end_line(p)
            }
            expect(p, "struct")
            var st: u64 = struct_decl(p, ln)   // la ligne du premier @expect, comme Python
            attach(p, st, sexp)
            vec_push_or_exit(u64, &p[0].structs, &p[0].heap, st)
            UNPORTED = 6
        } else if (is(p, "type") && kind_at(p, p[0].at + 1) == T_NAME && is_at(p, p[0].at + 2, "=")) {
            next(p)                            // type Meters = distinct f32
            var dname: u64 = dotted(p)
            expect(p, "=")
            expect(p, "distinct")
            if (kind(p) != T_NAME) {
                fail(p)
            }
            var dbase: u64 = dotted(p)
            end_line(p)
            DISTINCTS = append(p, DISTINCTS, node(p, N_PAIR, ln, dname, dbase, 0, 0, 0))
            UNPORTED = 7
        } else {
            var attrs: u64 = NIL
            if (is(p, "@")) {
                attrs = attributes(p)
            }
            if (is(p, "async") || is(p, "gen")) {  // async fn, gen fn
                p[0].fkind = F_GEN
                if (is(p, "async")) {
                    p[0].fkind = F_ASYNC
                }
                next(p)
                expect(p, "fn")
                vec_push_or_exit(u64, &p[0].functions, &p[0].heap, function(p, ln, attrs, 0))
            } else if (accept(p, "fn")) {
                vec_push_or_exit(u64, &p[0].functions, &p[0].heap, function(p, ln, attrs, 0))
            } else if (accept(p, "schedule")) {  // schedule dot8 = dot(U = 8) [for x86_64]
                vec_push_or_exit(u64, &p[0].schedules, &p[0].heap, schedule(p, ln, attrs))
            } else if (attrs == NIL && accept(p, "interface")) {
                vec_push_or_exit(u64, &p[0].interfaces, &p[0].heap, interface_decl(p, ln))
            } else if (attrs == NIL && accept(p, "impl")) {
                vec_push_or_exit(u64, &p[0].impls, &p[0].heap, impl_decl(p, ln))
            } else if (accept(p, "extern")) {     // extern fn puts(s: ptr<u8>) -> i32
                expect(p, "fn")
                vec_push_or_exit(u64, &p[0].externs, &p[0].heap, function(p, ln, attrs, 1))
            } else if (attrs != NIL) {
                if (is(p, "union")) {
                    unported("un @expect devant une union")
                }
                fail(p)
            } else if (is(p, "target") || is(p, "uarch")) {  // target x86_64 [uarch golden_cove], uarch golden_cove
                if (accept(p, "target")) {
                    p[0].target = dotted(p)
                }
                if (accept(p, "uarch")) {
                    p[0].uarch = dotted(p)
                }
                end_line(p)
            } else {
                var sharing: u64 = 0
                GLOBAL_AT = p[0].at
                if (is(p, "local") || is(p, "shared") || is(p, "frozen")) {  // shared global hits: ...
                    if (is(p, "shared")) {
                        sharing = 4
                    }
                    if (is(p, "frozen")) {
                        sharing = 8
                    }
                    next(p)
                    if (!is(p, "const") && !is(p, "global")) {
                        fail(p)
                    }
                }
                if (accept(p, "tls")) {        // tls var hits: u64 [align 64]
                    expect(p, "var")
                    vec_push_or_exit(u64, &p[0].globals, &p[0].heap, global(p, ln, G_TLS))
                } else if (accept(p, "const")) {
                    vec_push_or_exit(u64, &p[0].globals, &p[0].heap, global(p, ln, 1 | sharing))
                } else {
                    if (accept(p, "global")) {
                        vec_push_or_exit(u64, &p[0].globals, &p[0].heap, global(p, ln, sharing))
                    } else {
                        if (accept(p, "struct")) {
                            vec_push_or_exit(u64, &p[0].structs, &p[0].heap, struct_decl(p, ln))
                        } else {
                            if (accept(p, "enum")) {
                                enum_decl(p, ln)
                            } else {
                                if (accept(p, "union")) {
                                    union_decl(p, ln)
                                } else {
                                    if (accept(p, "test")) {
                                        test_decl(p, ln)
                                    } else {
                                        if (is(p, "type") && kind_at(p, p[0].at + 1) == T_NAME && is_at(p, p[0].at + 2, "=")) {
                                            unported("un alias de type")
                                        }
                                        fail(p)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    if (p[0].budget_twice != 0) {              // parser._module, une fois tout le fichier lu
        refuse_line(p, p[0].budget_twice, "@opt_budget : un seul par fichier")
    }
}

// code_bytes <= +10%, statements <= 400 : une limite de @opt_budget (parser.opt_most), un N_PAIR
// (nom, op, valeur, relative, chiffres sans les zéros de tête) à la ligne de son nom
fn opt_most(p: ptr<P>) -> u64 {
    var at: u64 = p[0].at
    var ln: u64 = line(p)
    if (kind(p) != T_NAME) {
        fail(p)
    }
    var name: u64 = source_ref(p, at, at + 1)
    next(p)
    if (!cmp_op_at(p, p[0].at)) {
        fail(p)
    }
    var op: u64 = source_ref(p, p[0].at, p[0].at + 1)
    next(p)
    var from: u64 = p[0].at                    // OPT_SIZE : +[0-9]+% ou [0-9]+, d'un seul tenant
    var relative: u64 = 0
    if (is(p, "+")) {
        if (!glued(p, from)) {
            fail(p)
        }
        relative = 1
        next(p)
    }
    if (kind(p) != T_INT && kind(p) != T_FLOAT) {
        p[0].at = from
        fail(p)
    }
    var s: slice<u8> = p[0].src
    var a: u64 = start_of(p, p[0].at)
    var b: u64 = end_of(p, p[0].at)
    if (kind(p) == T_FLOAT && s[a] >= '0' && s[a] <= '9') {
        var dot: u64 = a
        while (dot < b && s[dot] >= '0' && s[dot] <= '9') {
            dot += 1
        }
        if (relative == 0) {
            FAIL_SHIFT = dot - a
        } else {
            p[0].at = from
        }
        fail(p)
    }
    if (kind(p) == T_FLOAT || s[a] < '0' || s[a] > '9') {   // 4.5 : OPT_SIZE prend 4, lark bute sur .5
        p[0].at = from
        fail(p)
    }
    for (var j: u64 = a; j < b; j += 1) {
        if (s[j] < '0' || s[j] > '9') {
            if (relative == 1) {
                p[0].at = from
            } else {
                FAIL_SHIFT = j - a             // 0x10 : OPT_SIZE prend 0, lark bute sur x10
            }
            fail(p)
        }
    }
    var value: u64 = int_value(p)
    if (relative == 1) {
        if (!glued(p, p[0].at) || !is_at(p, p[0].at + 1, "%")) {
            p[0].at = from
            fail(p)
        }
        next(p)
    }
    var size: u64 = source_ref(p, from, p[0].at + 1)
    next(p)
    while (a + 1 < b && s[a] == '0') {
        a += 1
    }
    var dm: u64 = mark(p)
    put_str(p, s[a..b])
    var digits: u64 = since(p, dm)
    var nt: slice<u8> = text_of(p, name)
    var ot: slice<u8> = text_of(p, op)
    if ((!word_is(nt, "code_bytes") && !word_is(nt, "statements")) || (!word_is(ot, "<") && !word_is(ot, "<="))) {
        var m: u64 = mark(p)
        put_str(p, "@opt_budget(")
        put_str(p, nt)
        put_byte(p, ' ')
        put_str(p, ot)
        put_byte(p, ' ')
        put_str(p, text_of(p, size))
        put_str(p, ") : code_bytes ou statements, avec <= ou <")
        refuse_at(p, at, text_of(p, since(p, m)))
    }
    return node(p, N_PAIR, ln, name, op, value, relative, digits)
}

// le fichier lu, son arbre dans p ; une erreur de syntaxe s'écrit et arrête le programme ;
// 2 si la mémoire manque
fn parse_source(p: ptr<P>, path: slice<u8>, src: slice<u8>) -> u64 {
    heap_init(&p[0].heap, 1 << 34)
    p[0].path = path
    p[0].src = src
    var t: Vec<u64>
    vec_init(u64, &t)
    tokenize(&t, &p[0].heap, p[0].src)       // une erreur : un lexème T_BAD, que la syntaxe refuse à sa place
    p[0].tk = vec_slice(u64, &t)
    p[0].at = 0
    vec_init(u64, &p[0].nodes)
    vec_init(u8, &p[0].text)
    if (vec_reserve(u8, &p[0].text, &p[0].heap, 1 << 30) == 0) {  // l'arène ne bouge plus : une tranche lue reste juste
        eprint("parse : mémoire refusée\n")
        return 2
    }
    vec_init(u64, &p[0].imports)
    vec_init(u64, &p[0].globals)
    vec_init(u64, &p[0].structs)
    vec_init(u64, &p[0].enums)
    vec_init(u64, &p[0].tests)
    p[0].in_test = 0
    p[0].safety = 0
    p[0].generics = NIL
    p[0].target = NONE
    p[0].expects = NIL
    p[0].only = NIL
    p[0].tables = NIL
    p[0].fkind = 0
    vec_init(u64, &p[0].externs)
    vec_init(u64, &p[0].interfaces)
    vec_init(u64, &p[0].schedules)
    p[0].extra = NIL
    vec_init(u64, &p[0].impls)
    p[0].uarch = NONE
    UNPORTED = 0
    DISTINCTS = NIL
    p[0].budget = NIL
    vec_init(u64, &p[0].functions)
    vec_init(u64, &p[0].taken)
    vec_init(u64, &p[0].visible)
    vec_init(u64, &p[0].renamed)
    node(p, 0, 0, 0, 0, 0, 0, 0)              // le nœud 0 : NIL
    ERR_DEFER = ERR_WRAPPED
    module(p)
    err_held_out()
    fold_globals(p)
    return 0
}

// un module importé (modules.resolve) : son arbre dans la même arène, ses déclarations dans des
// listes neuves ; l'appelant garde celles d'avant, et remet path, src et tk
fn parse_more(p: ptr<P>, path: slice<u8>, src: slice<u8>) {
    p[0].path = path
    p[0].src = src
    var t: Vec<u64>
    vec_init(u64, &t)
    tokenize(&t, &p[0].heap, p[0].src)
    p[0].tk = vec_slice(u64, &t)
    p[0].at = 0
    vec_init(u64, &p[0].imports)
    vec_init(u64, &p[0].globals)
    vec_init(u64, &p[0].structs)
    vec_init(u64, &p[0].enums)
    vec_init(u64, &p[0].tests)
    vec_init(u64, &p[0].externs)
    vec_init(u64, &p[0].interfaces)
    vec_init(u64, &p[0].schedules)
    vec_init(u64, &p[0].impls)
    vec_init(u64, &p[0].functions)
    vec_init(u64, &p[0].taken)
    vec_init(u64, &p[0].visible)
    vec_init(u64, &p[0].renamed)
    p[0].in_test = 0
    p[0].safety = 0
    p[0].fkind = 0
    var budget: u64 = p[0].budget              // celui du fichier compilé : un module importé garde le sien pour lui
    p[0].budget = NIL
    ERR_DEFER = ERR_WRAPPED
    module(p)
    err_held_out()
    p[0].budget = budget
    fold_globals(p)
}
