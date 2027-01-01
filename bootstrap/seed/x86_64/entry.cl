
// ajouté par cpu-lang build : le programme n'appelle pas la libc (nolibc.py)
@entry
fn _start(argc: u64, argv: ptr<ptr<u8>>, envp: ptr<ptr<u8>>) {
    var code: i32 = main(i32(argc), argv)
    syscall(231, code)
}
