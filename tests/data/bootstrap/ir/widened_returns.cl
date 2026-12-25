// return x - u64(i64(r)) : exprs repasse indexed sur la valeur rendue (_load), u64(i64(r)) n'est
// plus que r, lu tel quel
fn take(p: ptr<i16>) -> i16 {
    return p[1]
}

fn f(p: ptr<i16>, m: u64) -> u64 {
    var r: i16 = take(p)
    var x: u64 = m + 1
    return x - u64(i64(r))
}
