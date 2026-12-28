// comptime for over written instructions: the positions of the set bits, unrolled (std.json's way).

fn bits_at(bits0: u64, base: u64, out: ptr<u32>) -> u64 {
    var bits: u64 = bits0
    var z: u64
    var y: u64
    comptime for j in 0..4 {
        tzcnt z, bits
        lea y, [bits - 1]
        and bits, y
        z = z + base
        unsafe { out[j] = u32(z) }
    }
    return bits
}
