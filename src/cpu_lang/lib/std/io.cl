// std.io : sortie texte, par la libc.
//
//   import std.io
//   print_u64(n)                       // "4096\n" ; print_f32, print_f64 : assez de chiffres pour relire la valeur exacte
//   printf("%lu éléments\n", n)

extern fn printf(fmt: ptr<u8>, ...) -> i32
extern fn puts(s: ptr<u8>) -> i32
extern fn putchar(c: i32) -> i32

fn print_u64(x: u64) {
    printf("%lu\n", x)
}

fn print_i64(x: i64) {
    printf("%ld\n", x)
}

fn print_f64(x: f64) {
    printf("%.17g\n", x)
}

fn print_f32(x: f32) {
    var y: f64 = f64(x)
    printf("%.9g\n", y)
}
