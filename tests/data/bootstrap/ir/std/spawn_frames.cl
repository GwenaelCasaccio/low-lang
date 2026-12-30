// spawn of functions with large frames (two local arrays past 4 KiB: sub sp in two), one reached
// only by a tail call (stacks._callees counts the b of a return tail: no "neither loop nor call"
// warning, its frame in the stack noted at the top of __spawn_f, once per wrapper)
import std.thread

fn deep(p: ptr<u64>, n: u64) -> u64 {
    var a: [u64; 1024]
    var b: [u64; 1024]
    for (var i: u64 = 0; i < n; i += 1) {
        a[i & 1023] = p[i]
        b[i & 1023] = a[i & 1023] + 1
    }
    return b[n & 1023]
}

fn work(p: ptr<u64>, n: u64) {
    p[0] = deep(p, n)
}

fn store(p: ptr<u64>, n: u64) {
    var a: [u64; 600]
    for (var i: u64 = 0; i < n; i += 1) {
        a[i] = p[i] * 3
    }
    p[1] = a[n - 1]
}

fn relay(p: ptr<u64>, n: u64) {
    return tail store(p, n + 1)
}

fn f(p: ptr<u64>) {
    scope {
        spawn(stack = 65536) work(p, 3)
        spawn(stack = 65536) work(p, 4)
        spawn(stack = 65536) relay(p, 5)
    }
}
