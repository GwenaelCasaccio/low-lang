// Un itérateur externe par vecteurs : next_chunk rend huit valeurs et les voies qui en tiennent une (#360).
// cpu-lang sim examples/next_chunk.cl : fondu et interne, 2 cycles par tour ; appel, 9.
target x86_64 uarch golden_cove
import std.iter

struct Floats { p: ptr<f32>, i: u64, n: u64 }

impl ChunkIterator<f32x8> for Floats {
    fn next_chunk(it: mut ptr<Floats>) -> Option<Chunk<f32x8>> {
        var i: u64 = it[0].i
        var left: u64 = it[0].n - i
        var c: Chunk<f32x8>
        @cold
        if (left < 8) {
            if (left == 0) {
                return Option.None
            }
            var on: f32x8 = mask(left)
            c.v = masked(it[0].p[i], on)
            c.on = on
            it[0].i = i + left
            return Option.Some(c)
        }
        c.v = it[0].p[i]
        c.on = mask(8)
        it[0].i = i + 8
        return Option.Some(c)
    }
}

@data(n = 4096, p = uniform(0, 100))
fn appel(p: ptr<f32>, n: u64) -> f32 {
    var it: Floats
    it.p = p
    it.i = 0
    it.n = n
    var acc: f32x8 = 0.0
    while (var c = next_chunk(&it)) {
        acc = acc + (c.v & c.on)
    }
    return hsum(acc)
}

@data(n = 4096, p = uniform(0, 100))
@opt(flatten(it))
fn fondu(p: ptr<f32>, n: u64) -> f32 {
    var it: Floats
    it.p = p
    it.i = 0
    it.n = n
    var acc: f32x8 = 0.0
    while (var c = next_chunk(&it)) {
        acc = acc + (c.v & c.on)
    }
    return hsum(acc)
}

@data(n = 4096, p = uniform(0, 100))
fn interne(p: ptr<f32>, n: u64) -> f32 {
    var a: slice<f32> = slice(p, n)
    var acc: f32x8 = 0.0
    for v in chunks<8>(a) { acc = acc + v }
    return hsum(acc)
}

test "les mêmes sommes" {
    var a: [f32; 32]
    var i: u64 = 0
    while (i < 32) {
        a[i] = f32(i) + 1.0
        i += 1
    }
    var n: u64 = 0
    while (n < 32) {
        assert(appel(a, n) == interne(a, n))
        assert(fondu(a, n) == interne(a, n))
        assert(fondu(a, n) == f32(n * (n + 1) / 2))
        n += 1
    }
}
