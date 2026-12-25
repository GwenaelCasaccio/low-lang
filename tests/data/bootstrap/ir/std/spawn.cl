// scope { spawn(stack = N) f(...) } : thread_make, ses six mots, thread_start, la fonction
// __spawn_f au bout ; f sans boucle ni appel : l'avertissement de stacks.check
import std.thread

fn work(p: ptr<u64>, n: u64) {
    p[0] = n
}

fn f(p: ptr<u64>) {
    scope {
        spawn(stack = 65536) work(p, 3)
    }
}
