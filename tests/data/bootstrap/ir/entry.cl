// @entry: the kernel jumps to _start with rsp (sp) on argc; argc, argv and envp are loaded
// into the registers of the first parameters, a null return address is pushed (x30 zeroed on
// aarch64), and every ret becomes a trap (ud2, brk #1): an exit syscall must come first.

fn count(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += i
    }
    return s
}

@entry
fn _start(argc: u64, argv: ptr<ptr<u8>>, envp: ptr<ptr<u8>>) {
    var k: u64 = 0
    while (envp[k] != 0) {
        k += 1
        if (k > 1000) {
            break
        }
    }
    var code: u64 = count(argc) + u64(argv[0][0]) + k
    syscall(231, code & 255)
}
