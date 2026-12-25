// des chaînes dans des fonctions qu'aucune fonction atteinte n'appelle : leurs .LstrN restent
extern fn puts(s: ptr<u8>) -> i32

fn plus_two(n: u64) -> u64 {
    return n + 2
}

fn noisy(n: u64) -> u64 {
    var r: i32 = puts("été\t\\ fini \"q\"\n")
    var q: i32 = puts("bis")
    match (n) {
        1 => {
            var z: i32 = puts("dans un bras")
        }
        else => {
            var y: i32 = puts("bis")
        }
    }
    for (var i: u64 = 0; i < n; i += 1) {
        var w: i32 = puts("boucle")
    }
    return n
}
