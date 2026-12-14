// defer : le code de sortie écrit une fois, à un endroit visible, recopié devant chaque sortie
// de son bloc (cpu-lang expand le montre). Ni destructeur ni liste d'actions à l'exécution :
// find coûte ce que coûte find_by_hand, où la même ligne est écrite deux fois.
//
//   cpu-lang sim examples/defer.cl --uarch all
//   cpu-lang bench examples/defer.cl --method tsc --uarch all

target x86_64 uarch golden_cove

// cherche x dans a ; stats[0] compte les recherches, stats[1] les éléments lus
@data(n = 100000, a = uniform(0, 1000000), x = 2000000)
@same_as(find_by_hand)
fn find(a: ptr<u64>, n: u64, x: u64, stats: ptr<u64>) -> u64 {
    var i: u64 = 0
    defer {
        stats[0] += 1
        stats[1] += i
    }
    while (i < n) {
        if (a[i] == x) {
            return i
        }
        i += 1
    }
    return n
}

fn find_by_hand(a: ptr<u64>, n: u64, x: u64, stats: ptr<u64>) -> u64 {
    var i: u64 = 0
    while (i < n) {
        if (a[i] == x) {
            stats[0] += 1
            stats[1] += i
            return i
        }
        i += 1
    }
    stats[0] += 1
    stats[1] += i
    return n
}

global A: [u64; 8] = [5, 3, 9, 7, 1, 8, 2, 6]
global S: [u64; 2]

test "defer : chaque sortie compte" {
    assert(find(A, 8, 7, S) == 3)
    assert(S[0] == 1)
    assert(S[1] == 3)
    assert(find(A, 8, 4, S) == 8)
    assert(S[0] == 2)
    assert(S[1] == 11)
}
