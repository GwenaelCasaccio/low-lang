// Option<ptr<u64>> : une niche (enums._with_niche), sans étiquette : o.i seul, Option.None le pointeur
// nul, o.tag == U.X une comparaison du porteur à 0 (regunions.tag_cond), o.tag = Option.None une
// écriture de 0 ; rendue dans un registre, donnée en un paramètre

import std.option

fn first(p: ptr<u64>, n: u64) -> Option<ptr<u64>> {
    if (n == 0) {
        return Option.None
    }
    return Option.Some(p)
}

fn take(o: Option<ptr<u64>>, d: u64) -> u64 {
    if (o.tag == Option.None) {
        return d
    }
    var q: ptr<u64> = o.Some
    return q[0]
}

fn use(p: ptr<u64>, n: u64) -> u64 {
    var o: Option<ptr<u64>> = first(p, n)
    var acc: u64 = take(o, 3)
    if (Option.Some != o.tag) {
        acc += 1
    }
    o.tag = Option.None
    acc = acc + take(o, 5)
    o = Option.Some(p)
    return acc
}
