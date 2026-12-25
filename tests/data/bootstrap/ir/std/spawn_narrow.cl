// un argument i16 : spawnL.a1 du type que f prend, puis vu comme un mot ; __spawn_f le convertit
import std.thread

fn add(p: ptr<u32>, v: i16) {
    p[0] = u32(i32(v))
}

fn f(p: ptr<u32>, v: i16) -> u64 {
    scope {
        spawn(stack = 4096) add(p, v)
    }
    return 1
}
