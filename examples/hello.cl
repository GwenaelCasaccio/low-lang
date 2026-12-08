// Un programme autonome : main, la libc par `extern fn`, des chaînes en .rodata.
//
//   cpu-lang build examples/hello.cl -o hello && ./hello
//   gdb ./hello   (break hello.cl:30 : les lignes du .cl sont dans les infos DWARF)
//
// Ce que l'appel à la libc coûte se lit dans l'assembleur :
// - `call puts@PLT` : par la PLT, un saut indirect vers la libc chargée au lancement ;
// - son code est inconnu : tous les registres caller-saved sont perdus. Une variable vivante
//   à travers l'appel va dans un registre callee-saved (push/pop à l'entrée) ou en mémoire
//   (les flottants : aucun registre vectoriel n'est callee-saved en System V) ;
// - printf est variadique : al = nombre de registres vectoriels passés, et un flottant y
//   est un f64 (comme en C) ;
// - le simulateur ne voit pas dans la libc : une boucle qui l'appelle n'est pas simulée.

extern fn puts(s: ptr<u8>) -> i32
extern fn printf(fmt: ptr<u8>, ...) -> i32

const HELLO = "bonjour, processeur"
const FMT = "somme des %lu premiers entiers : %lu, moyenne %.2f\n"

fn sum(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += i
        i += 1
    }
    return s
}

fn main() -> i32 {
    puts(HELLO)
    var n: u64 = 10
    var s: u64 = sum(n)
    var m: f64 = f64(s) / f64(n)
    printf(FMT, n, s, m)
    return 0
}
