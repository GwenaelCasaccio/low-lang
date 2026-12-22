// Sondage de pile (#375) : un tableau `on stack @max(N)` qui pourrait sauter la garde est sondé.
//
// Rien n'est placé sous une pile sur stack_guard octets (1 Mio sur Linux : stack_guard_gap sous
// la pile du thread principal, std.thread en réserve autant sous les siennes). La règle est
// fixe, et le rapport la dit pour chaque tableau :
// - les tableaux d'une fonction prennent moins que la garde (N éléments chacun, 63 octets pour
//   l'alignement) : pas de sondage. Au-delà de la fin de la pile, le sub rsp tombe dans la garde,
//   et l'accès suivant s'arrête (SIGSEGV), sans rien écraser (light) ;
// - sinon, chaque tableau est sondé avant d'être pris : une écriture par page de 4096 octets,
//   du haut vers le bas, sous le pointeur de pile ; la première page hors de la pile est dans la
//   garde (heavy).
//
//   cpu-lang test examples/stack_probe.cl
//   cpu-lang bench examples/stack_probe.cl -f heavy --method tsc --uarch all : le surcoût
//
// Le surcoût, par page sondée (heavy, 2 Mio pris, 511 pages, la pile déjà en mémoire) :
//                 Golden Cove    Gracemont
//   simulé        9,6 c          6,0 c
//   mesuré        11,7 c         12,1 c       (≈ 6 000 cycles pour 2 Mio, 1,3 µs)
// Une écriture par ligne de 64 octets neuve, une page TLB neuve à chaque fois.

// moins que la garde : pas de sondage
@data(n = 8192)
fn light(n: u64) -> u64 {
    var buf: [u64; n] on stack @max(65536)
    buf[0] = n
    buf[n - 1] = 1
    return buf[0] + buf[n - 1]
}

// plus que la garde (2 Mio au plus) : sondé ; 2 Mio pris, 511 pages sondées
@data(n = 262144)
fn heavy(n: u64) -> u64 {
    var buf: [u64; n] on stack @max(262144)
    buf[0] = n
    buf[n - 1] = 1
    return buf[0] + buf[n - 1]
}

test "sous la garde et au-delà : les deux tournent" {
    assert(light(8192) == 8193)
    assert(heavy(8192) == 8193)
    assert(heavy(200000) == 200001)
}
