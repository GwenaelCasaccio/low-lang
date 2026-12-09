// std.mem : mémoire dynamique et blocs d'octets, par la libc.
//
//   import std.mem
//   var p: ptr<u8> = malloc(4096)
//
// Ces fonctions sont celles de la libc (liées par `cpu-lang build`) : le simulateur ne voit
// pas leur code, une boucle qui les appelle n'est pas simulée. Pour copier des tableaux de
// f32 dans une boucle analysée : copy_f32 (std.vec).

extern fn malloc(n: u64) -> ptr<u8>
extern fn calloc(count: u64, size: u64) -> ptr<u8>
extern fn aligned_alloc(alignment: u64, n: u64) -> ptr<u8>   // alignment : 64 pour une ligne
extern fn free(p: ptr<u8>)
extern fn memcpy(dst: ptr<u8>, src: ptr<u8>, n: u64) -> ptr<u8>
extern fn memmove(dst: ptr<u8>, src: ptr<u8>, n: u64) -> ptr<u8>
extern fn memset(dst: ptr<u8>, value: i32, n: u64) -> ptr<u8>
extern fn memcmp(a: ptr<u8>, b: ptr<u8>, n: u64) -> i32
