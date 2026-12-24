struct Vec(comptime T: type) {
    data: ptr<T>
    len: u64
}

struct Pair(comptime A: type, comptime B: type) { a: A, b: B }

union Opt(comptime T: type) { None, Some: T }

extern fn puts(s: ptr<u8>) -> i32
extern fn printf(fmt: ptr<u8>, ...) -> i32
@trusted("libc")
extern fn free(p: ptr<u8>)

tls var hits: u64
tls var big: [u64; 8] align 64
global a: [f32; 16] align 64
shared global b: [u64; 1]
local global c: u64 = 3

fn first(comptime T: type, v: ptr<Vec<T>>) -> T {
    return v[0].data[0]
}

fn ones(x: u64) -> u64 for x86_64 {
    return x
}

fn ones(x: u64) -> u64 for aarch64, golden_cove {
    return x + 1
}

fn g(p: ptr<u64>, n: u64) -> u64 {
    @branch(check)
    if (n > 3) {
        return 1
    }
    @branch(taken = 30%, mispredict_rate <= 0.02)
    if (n > 2) {
        return 2
    }
    @cold
    if (n > 1) {
        return 3
    }
    return first(u64, ptr<Vec<u64>>(p))
}

fn h(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @expect(ipc >= 1)
    while (s < n) {
        @branch(pattern = "TTN", true_rate < 0.5)
        if (a[s] > 3 && a[s] < 9) {
            s += 2
        } else {
            @branch(taken = 0.99)
            if (a[s] == 0) {
                s += 1
            }
        }
        s += 1
    }
    for (var i: u64 = 0; i < n; i += 1) {
        @branch(mispredict_rate <= 0.1)
        if (a[i] == 0) {
            s += 1
        }
    }
    return s
}
