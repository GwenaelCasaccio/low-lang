// overflow(wrap) { } : le mode par défaut, aucune instruction (sema : fn.overflow) ; ses deux
// marques gardent leur position (exprs.live_ranges : pos=), une fonction qui finit par return dans le
// bloc n'a pas de ret implicite (sema._ends) ; sur aarch64, le saut de fin d'une branche dont la
// dernière instruction est la fin du mode montre son repr (OverflowMode(mode='end', line=N)).

fn neg(v: u64) -> u64 {
    overflow(wrap) { v = 0 - v }
    return v
}

fn step(r: ptr<u64>, a: u64, b: u64, n: u64) -> u64 {
    for (var i: u64 = 0; i < n; i += 1) {
        if (a > b) {
            overflow(wrap) {
                r[i] = r[i] + a * b
            }
        } else {
            r[i] = b
        }
    }
    overflow(wrap) {
        return r[0] - a
    }
}
