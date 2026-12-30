// A spawn in a program with tls var: cl_clone3 lays the thread's block at the bottom of its stack
// (codegen._tls_spawn, CLONE_SETTLS) before the clone; cl_tls_init and cl_tls_thread follow it, the
// main thread's block in .bss; the tls var in .tbss; the note of __spawn_work counts the block's
// bytes (stacks.check: 64 for the arguments, the room of the tls var).
import std.thread

tls var seen: u64
tls var marks: [u32; 10]

fn work(p: ptr<u64>, n: u64) {
    seen += n
    marks[n & 7] = u32(n)
    p[0] = seen
}

fn f(p: ptr<u64>) {
    scope {
        spawn(stack = 65536) work(p, 3)
    }
}
