// std.thread appelé à la main (sans spawn) : thread_make, thread_start, thread_join_all, et tout
// ce qu'ils atteignent (_pin_mask, _cpu_list et son tableau local, cl_clone3, std.sys)
import std.thread

fn w6(a0: u64, a1: u64, a2: u64, a3: u64, a4: u64, a5: u64) {
    var p: ptr<u64> = ptr<u64>(a0)
    p[0] = a1
}

fn f(p: ptr<u64>) {
    var hd: ?ptr<u64> = 0
    var t: ptr<u64> = thread_make(hd, 65536, &w6)
    t[0] = u64(p)
    hd = thread_start(t)
    thread_join_all(hd)
}
