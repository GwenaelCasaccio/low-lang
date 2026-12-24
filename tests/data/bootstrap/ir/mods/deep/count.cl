// compté par deux modules : lu une fois (modules.resolve), fusionné une fois
global HITS: u64 = 0
const STEP = 3
const ONLY_IN_TESTS = 77

fn hit(n: u64) -> u64 {
    HITS += n * STEP
    return HITS
}

fn never_called(n: u64) -> u64 {
    return n - 1
}

test "count" {
    assert(ONLY_IN_TESTS == 77)
}
