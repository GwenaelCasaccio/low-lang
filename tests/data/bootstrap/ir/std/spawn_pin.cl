// spawn(pin = pcore(i)) and pin = pcore(*) (threads.spawn): thread_pin(spawnN.t, 1, rank) before
// thread_start, * written 2^64 - 1.

import std.thread

fn work(p: ptr<u64>, n: u64) {
    p[0] = n
}

fn go(p: ptr<u64>) {
    scope {
        spawn(stack = 16384, pin = pcore(1)) work(p, 1)
        spawn(stack = 16384, pin = pcore(*)) work(p, 2)
    }
}
