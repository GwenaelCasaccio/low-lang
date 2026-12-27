// tls var (comptime._with_tls) : un pointeur du même nom vers la copie du thread, en tête du
// corps (x86 : mov qword fs:[0], lea [r + x@tpoff] ; aarch64 : mrs tpidr_el0, :tprel_hi12:,
// :tprel_lo12_nc:) ; x devient x[0], &x devient &x[0] ; un paramètre du même nom la cache
tls var me: u64
tls var hits: [u64; 4]

fn set(x: u64) {
    me = x
}

fn get() -> u64 {
    return me
}

fn count(k: u64) -> u64 {
    hits[k & 3] += 1
    return hits[k & 3] + me
}

fn where_() -> ptr<u64> {
    return &me
}

fn hidden(me: u64) -> u64 {
    return me + 1
}
