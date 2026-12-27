// f32x8, f32x4 lus et écrits (vmovups), comme la copie de std.mem : des vues ptr<f32>(src) repliées,
// vzeroupper avant le ret quand un ymm sert ; des return tail seuls dans une fonction à vecteurs,
// ses registres choisis hors de ce que les appelées écrivent (sorted(_pool, key=c in clobbered))

fn small(dst: ptr<u8>, src: ptr<u8>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        dst[i] = src[i]
        i += 1
    }
}

@data(n = 4096)
fn long(dst: ptr<u8>, src: ptr<u8>, n: u64) {
    unsafe { var s: ptr<f32> = ptr<f32>(src) }
    unsafe { var d: ptr<f32> = ptr<f32>(dst) }
    unsafe { var sz: ptr<f32> = ptr<f32>(u64(src) + n - 32) }
    var last: f32x8 = sz[0]
    var words: u64 = ((n - 1) >> 6) << 4
    var i: u64 = 0
    while (i < words) {
        unsafe { var v: f32x8 = s[i] }
        unsafe { var w: f32x8 = s[i + 8] }
        unsafe { d[i] = v }
        unsafe { d[i + 8] = w }
        i += 16
    }
    unsafe { var dz: ptr<f32> = ptr<f32>(u64(dst) + n - 32) }
    dz[0] = last
}

@expect(vs_c <= 1.25)
fn copy(dst: ptr<u8>, src: ptr<u8>, n: u64) {
    if (n >= 32) {
        return tail long(dst, src, n)
    }
    if (n < 16) {
        return tail small(dst, src, n)
    }
    unsafe { var s: ptr<f32> = ptr<f32>(src) }
    unsafe { var d: ptr<f32> = ptr<f32>(dst) }
    unsafe { var shalf: ptr<f32> = ptr<f32>(u64(src) + n - 16) }
    unsafe { var dhalf: ptr<f32> = ptr<f32>(u64(dst) + n - 16) }
    var a: f32x4 = s[0]
    var b: f32x4 = shalf[0]
    d[0] = a
    dhalf[0] = b
}
