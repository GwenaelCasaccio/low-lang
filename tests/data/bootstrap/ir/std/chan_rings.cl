// std.chan: Chan<T, N, B> (comptime numbers), its @inline send and recv whose returns jump to the
// end of their copy, in a while condition and in a loop body; comptime assert decided.

import std.chan

fn produce(c: ptr<Chan<u64, 64, 4>>, n: u64) {
    for (var i: u64 = 1; i <= n; i += 1) {
        while (chan_send(u64, 64, 4, c, i) == 0) {
            pause()
        }
    }
    chan_flush(u64, 64, 4, c)
}

fn consume(c: ptr<Chan<u64, 64, 4>>, n: u64) -> u64 {
    var sum: u64 = 0
    var got: u64 = 0
    while (got < n) {
        var m: Option<u64> = chan_recv(u64, 64, 4, c)
        if (m.tag == Option.Some) {
            sum += m.Some
            got += 1
        }
    }
    return sum
}

fn start(buf: ptr<u64>) {
    var c: ptr<Chan<u64, 64, 4>> = ptr<Chan<u64, 64, 4>>(buf)
    chan_init(u64, 64, 4, c)
}
