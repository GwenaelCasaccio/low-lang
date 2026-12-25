// fn f() for x86_64 / for aarch64 (variants.select) : la définition de la cible, à sa ligne ;
// une fonction générique et une variante : la variante pour sa cible, la générique pour l'autre

fn width(n: u64) -> u64 for x86_64 {
    return n + 8
}

fn width(n: u64) -> u64 for aarch64 {
    return n + 16
}

fn shift(n: u64) -> u64 {
    return n << 1
}

fn shift(n: u64) -> u64 for aarch64 {
    return n << 2
}

fn both(n: u64) -> u64 for x86_64, aarch64 {
    return n ^ 3
}

fn f(n: u64) -> u64 {
    return width(n) + shift(n) + both(n)
}
