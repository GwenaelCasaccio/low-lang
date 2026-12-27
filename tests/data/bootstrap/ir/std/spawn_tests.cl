// spawn dans un test : threads.rewrite récrit aussi les tests, après les fonctions ; leurs
// __spawn_f viennent au bout, leurs sites après ceux des fonctions (stacks.check)
import std.thread

fn work(p: ptr<u64>, n: u64) {
    p[0] = n
}

fn count(p: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        p[i] = i
    }
}

fn f(p: ptr<u64>) {
    scope {
        spawn(stack = 65536) work(p, 3)
    }
}

test "deux threads" {
    var a: [u64; 8]
    scope {
        spawn(stack = 65536) count(&a[0], 8)
        spawn(stack = 65536) work(&a[0], 2)
    }
    assert(a[1] == 1)
}
