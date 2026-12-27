// un pointeur que views.py ne replie pas : une échelle hors de 1, 2, 4, 8, un indice écrit dans une boucle
// (views._view, _candidates) ; la variable gardée, calculée par lea
fn sync(x: u64) -> u64 {
    return x + 1
}

fn writer(t: ptr<u64>, updates: u64) {
    for (var u: u64 = 1; u <= updates; u += 1) {
        var old: ptr<u64> = &t[((u + 1) & 1) * 64]
        sync(u)
        for (var j: u64 = 0; j < 64; j += 1) {
            old[j] = 5
        }
    }
}

fn writer4(t: ptr<u64>, updates: u64) {
    for (var u: u64 = 1; u <= updates; u += 1) {
        var old: ptr<u64> = &t[u * 64]
        old[3] = 5
    }
}

fn writer5(t: ptr<u64>, u: u64) {
    var old: ptr<u64> = &t[u * 64]
    for (var j: u64 = 0; j < 64; j += 1) {
        old[j] = 5
    }
}
