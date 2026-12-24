struct Chan(comptime T: type, comptime N: u64, comptime B: u64) { a: T }

fn dot(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    comptime U = 4
    return 0.0
}

schedule dot8 = dot(U = 8)
@expect(ipc >= 1)
schedule dot2 = dot(U = 2) for x86_64

fn apart(a: ptr<u64>, b: ptr<u64> noalias, n: u64, c: ptr<Chan<u64, 1024, 1>>) {
    a[0] = b[0]
}

fn get(a: slice<f32>, i: { i < a.len }) -> f32 {
    return a[i]
}

fn sum_to(n: u64, acc: u64) -> u64 {
    if (n == 0) {
        return acc
    }
    return tail sum_to(n - 1, acc + n)
}

fn zipped(c: slice<u64>, a: slice<u64>, b: slice<u64>) {
    for (&o, x, y) in zip(c, a, b) {
        o = x + y
    }
}
