// Données : constantes, globales, chaînes, tableaux locaux.
//
// - const N = 16 : une constante, remplacée par sa valeur (aucune mémoire).
// - const T: [u8; 16] = [...], const MSG = "..." : en .rodata. Une fonction qui s'en sert
//   reçoit à l'entrée un pointeur du même nom, `lea T, [rip + T]` : x86 n'a pas de forme
//   [rip + index], il faut un registre de base (un registre de plus, visible dans l'allocation).
// - global hits: u64 = 0 : en .data / .bss, lu et écrit en place (`add qword [rip + hits], 1`,
//   une lecture-écriture mémoire par accès, comme une variable évincée en pile).
// - var buf: [u64; 16] : sur la pile, adressé depuis rsp ([rsp + i*8 - 128]) ; dans la zone
//   rouge sans appel ni cadre au-delà de 128 octets, sinon dans le cadre (sub rsp).
//
//   cpu-lang sim examples/data.cl -t 0

const N = 16
const POP: [u8; 16] = [0, 1, 1, 2, 1, 2, 2, 3, 1, 2, 2, 3, 2, 3, 3, 4]  // bits à 1 d'un quartet
const MSG = "bonjour, processeur"
global calls: u64 = 0

// bits à 1 d'un tableau d'octets, par table : deux lectures de POP par octet
@data(n = 4096, a = uniform(0, 255))
fn popcount_table(a: ptr<u8>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    var x: u64
    var lo: u64
    do {
        x = a[i]
        lo = x & 15
        x = x >> 4
        s += POP[lo]
        s += POP[x]
        i += 1
    } while (i < n)
    calls += 1
    return s
}

// longueur d'une chaîne terminée par 0 : une comparaison mémoire par octet (cmp byte [m], 0)
fn msg_len() -> u64 {
    var n: u64 = 0
    while (MSG[n] != 0) {
        n += 1
    }
    return n
}

// histogramme dans un tableau local : `add qword [rsp + x*8 - 128], 1`, une lecture-écriture
// mémoire par octet. Quand deux octets voisins tombent dans la même case, le second
// incrément attend le premier à travers la mémoire (transfert store → load, ~7 cycles) :
// avec 16 cases aléatoires les chaînes se recouvrent ; avec des octets tous égaux, 7 c/itér.
@data(n = 4096, a = uniform(0, 15))
fn histogram_max(a: ptr<u8>, n: u64) -> u64 {
    var h: [u64; N]
    var i: u64 = 0
    do {
        h[i] = 0
        i += 1
    } while (i < N)
    var x: u64
    i = 0
    @expect(store_forwards_per_iter >= 0.5)   // presque chaque incrément relit un store en vol
    @expect(cycles_per_iter <= 2)
    do {
        x = a[i]
        h[x] += 1
        i += 1
    } while (i < n)
    var best: u64 = 0
    i = 0
    do {
        if (h[i] > best) {
            best = h[i]
        }
        i += 1
    } while (i < N)
    return best
}
