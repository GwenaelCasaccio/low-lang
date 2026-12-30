// spawn in a program with tls var: each thread's block taken at the bottom of its stack
// (codegen.tls_block: its room counted by stacks.check, noted at the top of __spawn_f with the
// function's own stack; cl_clone3 lays out the block and sets CLONE_SETTLS)
import std.thread

tls var mine: u64
tls var marks: [u32; 6]

fn work(p: ptr<u64>, n: u64) {
    marks[0] = u32(mine)
    marks[n % 6] = u32(n)
    p[0] = mine + u64(marks[1])
}

fn f(p: ptr<u64>) {
    scope {
        spawn(stack = 65536) work(p, 3)
    }
}
