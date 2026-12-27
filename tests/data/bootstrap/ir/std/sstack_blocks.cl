// sstack { } blocks (sstacks.rewrite): a mark, a defer that releases it, nested blocks; a
// ptr<T in sstack> result (regions erased), a bool from select, a comptime number argument
// (sstack_bytes(n, comptime align)) in a generic instance.

import std.sstack

fn upper(s: ptr<u8>, n: u64) -> u64 {
    var sum: u64 = 0
    sstack {
        var p: ptr<u8> = sstack_alloc_or_exit(u8, n)
        for (var i: u64 = 0; i < n; i += 1) {
            p[i] = s[i] & 0xDF
            sum += u64(p[i])
        }
        sstack {
            var q: ptr<u64> = sstack_alloc_or_exit(u64, 4)
            q[0] = sum
            sum = q[0] + 1
        }
    }
    return sum
}

fn small(n: u64) -> bool {
    var b: bool = select(n < 8, 1, 0)
    return b
}

fn early(n: u64) -> u64 {
    sstack {
        var p: ptr<u32> = sstack_alloc_or_exit(u32, n)
        p[0] = 3
        if (n > 10) {
            return u64(p[0])
        }
    }
    return 0
}
