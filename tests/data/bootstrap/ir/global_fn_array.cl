// A global array of function pointers is not a global of numbers: views.globals_at leaves its
// pointer, so &FNS[0] and FNS[0] go through the register of FNS = &FNS (#871).
global FNS: [fn() -> u64; 1]
global NUMS: [u64; 2]

fn put(code: ptr<u8>) -> u64 {
    unsafe {
        var slot: ptr<ptr<u8>> = ptr<ptr<u8>>(&FNS[0])
        slot[0] = code
    }
    var f: fn() -> u64 = FNS[0]
    return f()
}

fn get() -> u64 {
    return NUMS[0] + NUMS[1]
}
