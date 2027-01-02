// std.args : les arguments de la ligne de commande, lus un par un (#947).
//
//   import std.args
//   fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
//       var a: Args
//       args_init(&a, u64(argc), argv)            // argv[0], le programme, est sauté
//       var k: u64 = args_next(&a)
//       while (k != ARG_END) {
//           if (k == ARG_POS) {
//               ... a.value ...                   // un positionnel
//           } else if (args_is(&a, "uarch")) {    // --uarch X, --uarch=X
//               if (!args_value(&a)) { ... }      // pas de valeur : l'erreur à l'appelant
//               ... a.value ...
//           } else if (args_is(&a, "v")) {        // -v, ou dans un groupe -vq
//           } else { ... a.name ... }             // inconnu : l'erreur à l'appelant
//           k = args_next(&a)
//       }
//   }
//
// Les formes, comme click (Python, les outils de cpu-lang) : « --nom », « --nom=valeur »,
// « -x », un groupe « -xyz » (trois options courtes), « -ovaleur » quand o prend une valeur,
// « -- » (tout ce qui suit est positionnel), « - » seul (un positionnel). La valeur d'une option
// est l'argument suivant, même s'il commence par « - » (args_value le prend). Aucune table
// d'options, aucun message : l'appelant décide ce qu'une option veut dire, et ce qu'il écrit.
@safety(ptr)
import std.num

const ARG_END = 0          // plus rien
const ARG_POS = 1          // un positionnel : value
const ARG_LONG = 2         // --name (value après '=' : has_value)
const ARG_SHORT = 3        // -n : une lettre, name

struct Args {
    argv: ptr<ptr<u8>>
    argc: u64
    next: u64              // le prochain argument à lire
    group: slice<u8>       // le reste d'un groupe d'options courtes (-xyz), vide sinon
    rest: u64              // 1 après « -- » : tout est positionnel
    kind: u64              // ce que args_next vient de rendre
    name: slice<u8>        // le nom de l'option, sans tirets
    value: slice<u8>       // la valeur (positionnel, --nom=valeur, args_value)
    has_value: u64         // 1 : value vient de l'argument lui-même (--nom=valeur, -ovaleur)
}

fn args_init(a: ptr<Args>, argc: u64, argv: ptr<ptr<u8>>) {
    a[0].argv = argv
    a[0].argc = argc
    a[0].next = 1
    a[0].group = ""
    a[0].rest = 0
    a[0].kind = ARG_END
    a[0].name = a[0].group
    a[0].value = a[0].group
    a[0].has_value = 0
}

// l'argument k (une chaîne C) en tranche, sans son 0
fn argv_text(argv: ptr<ptr<u8>>, k: u64) -> slice<u8> {
    unsafe { var s: ptr<u8> = argv[k] }
    var n: u64 = 0
    unsafe {
        while (s[n] != 0) {
            n += 1
        }
    }
    unsafe { var t: slice<u8> = slice(s, n) }
    return t
}

// le suivant : ARG_END, ARG_POS, ARG_LONG ou ARG_SHORT (name, value, has_value remplis)
fn args_next(a: ptr<Args>) -> u64 {
    a[0].has_value = 0
    a[0].value = ""
    if (a[0].group.len > 0) {                                    // -xyz : y, puis z
        return _args_short(a, a[0].group)
    }
    if (a[0].next >= a[0].argc) {
        a[0].kind = ARG_END
        return ARG_END
    }
    var t: slice<u8> = argv_text(a[0].argv, a[0].next)
    a[0].next += 1
    if (a[0].rest == 0 && t.len == 2 && t[0] == '-' && t[1] == '-') {
        a[0].rest = 1
        return args_next(a)
    }
    if (a[0].rest != 0 || t.len < 2 || t[0] != '-') {
        a[0].kind = ARG_POS
        a[0].value = t
        return ARG_POS
    }
    if (t[1] == '-') {
        var body: slice<u8> = t[2..t.len]
        a[0].kind = ARG_LONG
        a[0].name = body
        for (var j: u64 = 0; j < body.len; j += 1) {
            if (body[j] == '=') {
                a[0].name = body[0..j]
                a[0].value = body[j + 1..body.len]
                a[0].has_value = 1
                return ARG_LONG
            }
        }
        return ARG_LONG
    }
    return _args_short(a, t[1..t.len])
}

// la première lettre de g, le reste gardé pour la suite (ou pour args_value : -ovaleur)
fn _args_short(a: ptr<Args>, g: slice<u8>) -> u64 {
    a[0].kind = ARG_SHORT
    a[0].name = g[0..1]
    a[0].group = g[1..g.len]
    return ARG_SHORT
}

// l'option lue s'appelle name (long ou court)
fn args_is(a: ptr<Args>, name: slice<u8>) -> bool {
    if ((a[0].kind != ARG_LONG && a[0].kind != ARG_SHORT) || a[0].name.len != name.len) {
        return 0
    }
    for (var j: u64 = 0; j < name.len; j += 1) {
        if (a[0].name[j] != name[j]) {
            return 0
        }
    }
    return 1
}

// la valeur de l'option lue dans value : --nom=valeur, -ovaleur, ou l'argument suivant ;
// 0 s'il n'y en a pas
fn args_value(a: ptr<Args>) -> bool {
    if (a[0].has_value != 0) {
        return 1
    }
    if (a[0].kind == ARG_SHORT && a[0].group.len > 0) {
        a[0].value = a[0].group
        a[0].group = ""
        a[0].has_value = 1
        return 1
    }
    if (a[0].next >= a[0].argc) {
        return 0
    }
    a[0].value = argv_text(a[0].argv, a[0].next)
    a[0].next += 1
    return 1
}

// la valeur en entier (args_value puis num_parse_u64 sur tout le texte) : (valeur, 1), ou (0, 0)
fn args_u64(a: ptr<Args>) -> (u64, u64) {
    if (!args_value(a)) {
        return (0, 0)
    }
    var (v: u64, used: u64) = num_parse_u64(a[0].value)
    if (used == 0 || used != a[0].value.len) {
        return (0, 0)
    }
    return (v, 1)
}
