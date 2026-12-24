// bootstrap/lex.cl : le lexeur de cpu-lang, écrit en cpu-lang (#247, épique #246).
//
//   cpu-lang build bootstrap/lex.cl -o lex
//   ./lex examples/cat.cl          // une ligne par lexème : ligne:colonne GENRE texte
//
// Le flux est celui de src/cpu_lang/lexemes.py, octet pour octet (tests/test_bootstrap_lex.py) :
// NAME, INT (0x.., décimal, 'a'), FLOAT, STRING, OP (le plus long ; `>` toujours seul), NL (une
// suite de fins de ligne, commentaires et indentation compris, écrite \n). Les blancs et les
// commentaires séparent les lexèmes. La colonne compte les caractères (UTF-8), depuis 1.
//
// Une condition ne calcule ni appel ni indice après && / || : chaque octet est lu avant, par
// peek, qui rend 0 au-delà de la fin (aucun lexème ne contient d'octet nul).

import std.file
import std.io

fn peek(s: slice<u8>, k: u64) -> u8 {
    if (k >= s.len) {
        return 0
    }
    return s[k]
}

fn is_alpha(c: u8) -> bool {
    if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_') {
        return 1
    }
    return 0
}

fn is_digit(c: u8) -> bool {
    if (c >= '0' && c <= '9') {
        return 1
    }
    return 0
}

fn is_hex(c: u8) -> bool {
    if ((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')) {
        return 1
    }
    return 0
}

fn is_word(c: u8) -> bool {
    if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_' || (c >= '0' && c <= '9')) {
        return 1
    }
    return 0
}

// les chiffres à partir de at : où ils s'arrêtent
fn digits(s: slice<u8>, at: u64) -> u64 {
    var k: u64 = at
    while (is_digit(peek(s, k))) {
        k += 1
    }
    return k
}

// une fin de ligne (et ce qui la suit : commentaires, lignes vides, indentation) : sa fin, ou at
fn line_ends(s: slice<u8>, at: u64) -> u64 {
    var end: u64 = at
    var k: u64 = at
    while (k < s.len) {
        var c: u8 = s[k]
        var d: u8 = peek(s, k + 1)
        if (c == '/' && d == '/') {
            while (k < s.len) {
                if (s[k] == '\n') {
                    break
                }
                k += 1
            }
        }
        if (peek(s, k) == '\r') {
            k += 1
        }
        if (peek(s, k) != '\n') {
            return end
        }
        k += 1
        while (1 == 1) {
            var b: u8 = peek(s, k)
            if (b != ' ' && b != '\t') {
                break
            }
            k += 1
        }
        end = k
    }
    return end
}

// un exposant e10, E-3 à partir de at : sa fin, ou at
fn exponent(s: slice<u8>, at: u64) -> u64 {
    var e: u8 = peek(s, at)
    if (e != 'e' && e != 'E') {
        return at
    }
    var k: u64 = at + 1
    var sign: u8 = peek(s, k)
    if (sign == '+' || sign == '-') {
        k += 1
    }
    if (!is_digit(peek(s, k))) {
        return at
    }
    return digits(s, k)
}

// un nombre : (sa fin, 1 s'il est flottant)
fn number(s: slice<u8>, at: u64) -> (u64, u64) {
    var x: u8 = peek(s, at + 1)
    var h: u8 = peek(s, at + 2)
    var hex: bool = is_hex(h)
    if (s[at] == '0' && x == 'x' && hex) {
        var h_end: u64 = at + 2
        while (is_hex(peek(s, h_end))) {
            h_end += 1
        }
        return (h_end, 0)
    }
    var k: u64 = digits(s, at)
    var dot: u8 = peek(s, k)
    var after: bool = is_digit(peek(s, k + 1))
    if (dot == '.' && after) {
        var frac: u64 = digits(s, k + 1)
        return (exponent(s, frac), 1)
    }
    var e: u64 = exponent(s, k)
    if (e != k) {
        return (e, 1)
    }
    return (k, 0)
}

// un caractère 'a', '\n', '\x41' : sa fin, ou at s'il est mal formé
fn character(s: slice<u8>, at: u64) -> u64 {
    var k: u64 = at + 1
    var c: u8 = peek(s, k)
    if (c == '\\') {
        var e: u8 = peek(s, k + 1)
        var h1: bool = is_hex(peek(s, k + 2))
        var h2: bool = is_hex(peek(s, k + 3))
        if (e == 'n' || e == 'r' || e == 't' || e == '0' || e == '\\' || e == '\'' || e == '"') {
            k += 2
        } else {
            if (e == 'x' && h1 && h2) {
                k += 4
            } else {
                return at
            }
        }
    } else {
        if (c < ' ' || c > '~' || c == '\'') {
            return at
        }
        k += 1
    }
    if (peek(s, k) != '\'') {
        return at
    }
    return k + 1
}

// une chaîne "..." : sa fin, ou at si elle ne se ferme pas sur la ligne
fn string(s: slice<u8>, at: u64) -> u64 {
    var k: u64 = at + 1
    while (k < s.len) {
        var c: u8 = s[k]
        if (c == '"') {
            return k + 1
        }
        if (c == '\n') {
            return at
        }
        if (c == '\\') {
            var d: u8 = peek(s, k + 1)
            if (k + 1 >= s.len || d == '\n') {
                return at
            }
            k += 1
        }
        k += 1
    }
    return at
}

// l'opérateur le plus long à at : sa longueur, 0 s'il n'y en a pas
fn operator(s: slice<u8>, at: u64) -> u64 {
    var a: u8 = s[at]
    var b: u8 = peek(s, at + 1)
    var c: u8 = peek(s, at + 2)
    if ((a == '.' && b == '.' && c == '.') || (a == '<' && b == '<' && c == '=')) {
        return 3
    }
    if (b == '=' && (a == '=' || a == '!' || a == '<' || a == '>' || a == '+' || a == '-')) {
        return 2
    }
    if (b == '=' && (a == '*' || a == '/' || a == '%' || a == '&' || a == '|' || a == '^')) {
        return 2
    }
    if ((a == '&' && b == '&') || (a == '|' && b == '|') || (a == '<' && b == '<') || (a == '.' && b == '.')) {
        return 2
    }
    if ((a == '-' || a == '=') && b == '>') {
        return 2
    }
    if (a == '+' || a == '-' || a == '*' || a == '/' || a == '%' || a == '&' || a == '|' || a == '^') {
        return 1
    }
    if (a == '!' || a == '<' || a == '>' || a == '=' || a == '.' || a == ',' || a == ';' || a == ':') {
        return 1
    }
    if (a == '?' || a == '(' || a == ')' || a == '[' || a == ']' || a == '{' || a == '}' || a == '@') {
        return 1
    }
    if (a == '#' || a == '~' || a == '$') {
        return 1
    }
    return 0
}

// les caractères de s[from..to] (UTF-8 : un octet de suite 10xxxxxx ne compte pas)
fn chars(s: slice<u8>, from: u64, to: u64) -> u64 {
    var n: u64 = 0
    for (var k: u64 = from; k < to; k += 1) {
        if ((s[k] & 192) != 128) {
            n += 1
        }
    }
    return n
}

fn emit(w: ptr<Writer>, line: u64, column: u64, kind: slice<u8>, text: slice<u8>) {
    write_u64(w, line)
    write_byte(w, ':')
    write_u64(w, column)
    write_byte(w, ' ')
    write_str(w, kind)
    write_byte(w, ' ')
    write_str(w, text)
    write_byte(w, '\n')
}

// les lexèmes de s, sur w ; 0, ou la ligne d'une erreur
fn lex(w: ptr<Writer>, s: slice<u8>) -> u64 {
    var at: u64 = 0
    var line: u64 = 1
    var bol: u64 = 0       // le début de la ligne
    while (at < s.len) {
        var column: u64 = chars(s, bol, at) + 1
        var c: u8 = s[at]
        var nl: u64 = line_ends(s, at)
        if (nl != at) {
            emit(w, line, column, "NL", "\\n")
            for (var k: u64 = at; k < nl; k += 1) {
                if (s[k] == '\n') {
                    line += 1
                    bol = k + 1
                }
            }
            at = nl
            continue
        }
        if (c == ' ' || c == '\t' || c == 12) {
            at += 1
            continue
        }
        var d: u8 = peek(s, at + 1)
        if (c == '/' && d == '/') {       // un commentaire sans fin de ligne : la fin du texte
            at = s.len
            continue
        }
        var end: u64 = at
        if (is_alpha(c)) {
            end = at + 1
            while (is_word(peek(s, end))) {
                end += 1
            }
            emit(w, line, column, "NAME", s[at..end])
        } else {
            if (is_digit(c)) {
                var (e: u64, float: u64) = number(s, at)
                end = e
                if (float == 1) {
                    emit(w, line, column, "FLOAT", s[at..end])
                } else {
                    emit(w, line, column, "INT", s[at..end])
                }
            } else {
                if (c == '\'') {
                    end = character(s, at)
                    if (end == at) {
                        return line
                    }
                    emit(w, line, column, "INT", s[at..end])
                } else {
                    if (c == '"') {
                        end = string(s, at)
                        if (end == at) {
                            return line
                        }
                        emit(w, line, column, "STRING", s[at..end])
                    } else {
                        var n: u64 = operator(s, at)
                        if (n == 0) {
                            return line
                        }
                        end = at + n
                        emit(w, line, column, "OP", s[at..end])
                    }
                }
            }
        }
        at = end
    }
    return 0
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
    var out: [u8; 65536]
    var w: Writer
    writer_init(&w, 1, out[..])
    var bad: u64 = lex(&w, slice(src, u64(n)))
    writer_flush(&w)
    if (bad != 0) {
        eprint("lex : lexème invalide\n")
        return 1
    }
    return 0
}
