// bootstrap/lex.cl : le lexeur de cpu-lang, écrit en cpu-lang (#247, épique #246).
//
//   cpu-lang build bootstrap/lex.cl -o lex
//   ./lex examples/cat.cl          // une ligne par lexème : ligne:colonne GENRE texte
//
// Le flux est celui de src/cpu_lang/lexemes.py, octet pour octet (tests/test_bootstrap_lex.py) :
// NAME, INT (0x.., décimal, 'a'), FLOAT, STRING, OP (le plus long ; `>` toujours seul), NL (une
// suite de fins de ligne, commentaires et indentation compris, écrite \n). Les blancs et les
// commentaires séparent les lexèmes. La colonne compte les caractères (UTF-8), depuis 1.

import std.file
import std.io

fn is_digit(c: u8) -> bool {
    return c >= '0' && c <= '9'
}

fn is_alpha(c: u8) -> bool {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_'
}

fn is_hex(c: u8) -> bool {
    return is_digit(c) || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')
}

// l'octet k, ou 0 au-delà de la fin (aucun lexème ne contient d'octet nul)
fn at(s: slice<u8>, k: u64) -> u8 {
    if (k >= s.len) {
        return 0
    }
    return s[k]
}

// les chiffres à partir de k : où ils s'arrêtent
fn digits(s: slice<u8>, k: u64) -> u64 {
    while (k < s.len && is_digit(s[k])) {
        k += 1
    }
    return k
}

// une fin de ligne (et ce qui la suit : commentaires, lignes vides, indentation) : sa fin, ou from
fn line_ends(s: slice<u8>, from: u64) -> u64 {
    var end: u64 = from
    var k: u64 = from
    while (k < s.len) {
        if (s[k] == '/' && at(s, k + 1) == '/') {
            while (k < s.len && s[k] != '\n') {
                k += 1
            }
        }
        if (at(s, k) == '\r') {
            k += 1
        }
        if (at(s, k) != '\n') {
            return end
        }
        k += 1
        while (k < s.len && (s[k] == ' ' || s[k] == '\t')) {
            k += 1
        }
        end = k
    }
    return end
}

// un exposant e10, E-3 à partir de from : sa fin, ou from
fn exponent(s: slice<u8>, from: u64) -> u64 {
    if (at(s, from) != 'e' && at(s, from) != 'E') {
        return from
    }
    var k: u64 = from + 1
    if (at(s, k) == '+' || at(s, k) == '-') {
        k += 1
    }
    if (!is_digit(at(s, k))) {
        return from
    }
    return digits(s, k)
}

// un nombre : (sa fin, 1 s'il est flottant)
fn number(s: slice<u8>, from: u64) -> (u64, u64) {
    if (s[from] == '0' && at(s, from + 1) == 'x' && is_hex(at(s, from + 2))) {
        var k: u64 = from + 2
        while (k < s.len && is_hex(s[k])) {
            k += 1
        }
        return (k, 0)
    }
    var k: u64 = digits(s, from)
    if (at(s, k) == '.' && is_digit(at(s, k + 1))) {
        return (exponent(s, digits(s, k + 1)), 1)
    }
    var e: u64 = exponent(s, k)
    if (e != k) {
        return (e, 1)
    }
    return (k, 0)
}

// un caractère 'a', '\n', '\x41' : sa fin, ou from s'il est mal formé
fn character(s: slice<u8>, from: u64) -> u64 {
    var k: u64 = from + 1
    var c: u8 = at(s, k)
    if (c == '\\') {
        var e: u8 = at(s, k + 1)
        if (e == 'n' || e == 'r' || e == 't' || e == '0' || e == '\\' || e == '\'' || e == '"') {
            k += 2
        } else {
            if (e != 'x' || !is_hex(at(s, k + 2)) || !is_hex(at(s, k + 3))) {
                return from
            }
            k += 4
        }
    } else {
        if (c < ' ' || c > '~' || c == '\'') {
            return from
        }
        k += 1
    }
    if (at(s, k) != '\'') {
        return from
    }
    return k + 1
}

// une chaîne "..." : sa fin, ou from si elle ne se ferme pas sur la ligne
fn string(s: slice<u8>, from: u64) -> u64 {
    var k: u64 = from + 1
    while (k < s.len) {
        var c: u8 = s[k]
        if (c == '"') {
            return k + 1
        }
        if (c == '\n' || (c == '\\' && at(s, k + 1) == '\n')) {
            return from
        }
        if (c == '\\') {
            k += 1
        }
        k += 1
    }
    return from
}

// l'opérateur le plus long à from : sa longueur, 0 s'il n'y en a pas
fn operator(s: slice<u8>, from: u64) -> u64 {
    var a: u8 = s[from]
    var b: u8 = at(s, from + 1)
    var c: u8 = at(s, from + 2)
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
    var k: u64 = 0
    var line: u64 = 1
    var bol: u64 = 0       // le début de la ligne
    while (k < s.len) {
        var column: u64 = chars(s, bol, k) + 1
        var c: u8 = s[k]
        var nl: u64 = line_ends(s, k)
        if (nl != k) {
            emit(w, line, column, "NL", "\\n")
            while (k < nl) {
                if (s[k] == '\n') {
                    line += 1
                    bol = k + 1
                }
                k += 1
            }
            continue
        }
        if (c == ' ' || c == '\t' || c == 12) {
            k += 1
            continue
        }
        if (c == '/' && at(s, k + 1) == '/') {       // un commentaire sans fin de ligne : la fin du texte
            k = s.len
            continue
        }
        var end: u64 = k
        if (is_alpha(c)) {
            end = k + 1
            while (end < s.len && (is_alpha(s[end]) || is_digit(s[end]))) {
                end += 1
            }
            emit(w, line, column, "NAME", s[k..end])
        } else {
            if (is_digit(c)) {
                var (e: u64, float: u64) = number(s, k)
                end = e
                if (float == 1) {
                    emit(w, line, column, "FLOAT", s[k..end])
                } else {
                    emit(w, line, column, "INT", s[k..end])
                }
            } else {
                if (c == '\'') {
                    end = character(s, k)
                    if (end == k) {
                        return line
                    }
                    emit(w, line, column, "INT", s[k..end])
                } else {
                    if (c == '"') {
                        end = string(s, k)
                        if (end == k) {
                            return line
                        }
                        emit(w, line, column, "STRING", s[k..end])
                    } else {
                        end = k + operator(s, k)
                        if (end == k) {
                            return line
                        }
                        emit(w, line, column, "OP", s[k..end])
                    }
                }
            }
        }
        k = end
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
