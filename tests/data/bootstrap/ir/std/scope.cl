// scope { } sans spawn (threads.rewrite) : scopeL.threads = 0 à l'entrée, thread_join_all au bout
// et à chaque sortie (un defer), le bloc lui-même sans test (block=True) ; std.thread importé, ses
// chaînes (.LstrN) gardées même si les fonctions qui les lisent ne sont pas atteintes
import std.thread

fn once(x: u64) -> u64 {
    var a: u64 = x
    scope {
        a += 1
    }
    return a
}

fn early(x: u64, n: u64) -> u64 {
    var s: u64 = 0
    scope {
        if (x > n) {
            return x
        }
        s = x * 3
    }
    return s + n
}

fn looped(n: u64) -> u64 {
    var t: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        scope {
            t += i
        }
    }
    return t
}
