// des symboles C, déclarés aussi par externs.cl : une seule fois dans la liste
extern fn labs(x: i64) -> i64
extern fn memset(dst: ptr<u8>, value: i32, n: u64) -> ptr<u8>
extern fn abort() -> noreturn

fn cleared(p: ptr<u8>, n: u64) -> u64 {
    var q: ptr<u8> = memset(p, 0, n)
    return u64(q[0])
}
