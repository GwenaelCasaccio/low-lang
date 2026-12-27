// @data(mem.len = n) sur une fonction à slices : slices._data renomme les clés, rien dans l'IR
@data(n = 64, mem.len = 4096, mem.compare = 0)
fn sum(mem: slice<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += mem[i]
    }
    return s
}

@data(n = 8)
fn plain(p: ptr<u64>, n: u64) -> u64 {
    return p[n]
}
