// std.chan : Chan<T, N, B>, un anneau à un producteur et un consommateur (SPSC, #199).
//
//   var c: Chan<u64, 1024, 16>                 // N cases (une puissance de 2), position publiée
//   chan_init(u64, 1024, 16, &c)               // tous les B messages (B divise N)
//   producteur : if (chan_send(u64, 1024, 16, &c, x) == 0) { ... }   // 0 : plein, rien d'écrit
//                chan_flush(u64, 1024, 16, &c)                         // publie ce qui reste
//   consommateur : var m: Option<u64> = chan_recv(u64, 1024, 16, &c)   // None : rien de publié
//
// Quatre lignes de 64 octets, puis les cases : ce que le producteur écrit seul (head, sa copie de
// la queue), la tête publiée, ce que le consommateur écrit seul (tail, sa copie de la tête), la
// queue publiée. Chaque cœur n'écrit que ses lignes à lui ; l'autre ne lit que la position
// publiée, une fois tous les B messages (atomic_store release, atomic_load acquire) : la ligne
// passe d'un cœur à l'autre environ 2 / B fois par message, plus les lignes des cases.
// L'anneau doit commencer à une adresse multiple de 64 (sinon deux champs partagent une ligne).
//
// Le producteur publie sa tête tous les B messages : celui qui s'arrête d'envoyer appelle
// chan_flush, sinon les derniers messages restent invisibles. Le consommateur publie sa queue
// tous les B messages ; un anneau plein en a N à lire (N >= B) : il en publiera.
@safety(ptr)
import std.option

struct Chan(comptime T: type, comptime N: u64, comptime B: u64) {
    head: u64                    // ligne 1, le producteur : la prochaine case écrite
    seen_tail: u64               // la queue qu'il a lue la dernière fois
    _p: [u64; 6]
    pub_head: u64                // ligne 2 : la tête publiée (release)
    _q: [u64; 7]
    tail: u64                    // ligne 3, le consommateur : la prochaine case lue
    seen_head: u64               // la tête qu'il a lue la dernière fois
    _r: [u64; 6]
    pub_tail: u64                // ligne 4 : la queue publiée (release)
    _s: [u64; 7]
    slots: [T; N]
}

fn chan_init(comptime T: type, comptime N: u64, comptime B: u64, c: ptr<Chan<T, N, B>>) {
    comptime assert(N > 0 && (N & (N - 1)) == 0, "Chan<T, N, B> : N est une puissance de 2")
    comptime assert(B > 0 && B <= N && (N % B) == 0, "Chan<T, N, B> : B divise N")
    c[0].head = 0
    c[0].seen_tail = 0
    c[0].pub_head = 0
    c[0].tail = 0
    c[0].seen_head = 0
    c[0].pub_tail = 0
}

/// le producteur : x dans la case suivante ; 0 si l'anneau est plein (rien n'est écrit)
@inline
fn chan_send(comptime T: type, comptime N: u64, comptime B: u64, c: ptr<Chan<T, N, B>>, x: T) -> bool {
    var h: u64 = c[0].head
    if (h - c[0].seen_tail == N) {
        var t: u64 = atomic_load(c[0].pub_tail, acquire)
        c[0].seen_tail = t
        if (h - t == N) {
            return 0
        }
    }
    c[0].slots[h & (N - 1)] = x
    h += 1
    c[0].head = h
    if ((h & (B - 1)) == 0) {
        atomic_store(c[0].pub_head, h, release)
    }
    return 1
}

/// le producteur : publie les messages écrits depuis la dernière publication
@inline
fn chan_flush(comptime T: type, comptime N: u64, comptime B: u64, c: ptr<Chan<T, N, B>>) {
    var h: u64 = c[0].head
    atomic_store(c[0].pub_head, h, release)
}

/// le consommateur : le message suivant, ou None si rien n'est publié
@inline
fn chan_recv(comptime T: type, comptime N: u64, comptime B: u64, c: ptr<Chan<T, N, B>>) -> Option<T> {
    var t: u64 = c[0].tail
    if (t == c[0].seen_head) {
        var h: u64 = atomic_load(c[0].pub_head, acquire)
        c[0].seen_head = h
        if (t == h) {
            return Option.None
        }
    }
    var x: T = c[0].slots[t & (N - 1)]
    t += 1
    c[0].tail = t
    if ((t & (B - 1)) == 0) {
        atomic_store(c[0].pub_tail, t, release)
    }
    return Option.Some(x)
}

test "chan : dans l'ordre, plein puis vide" {
    var c: Chan<u64, 8, 2>
    chan_init(u64, 8, 2, &c)
    for (var i: u64 = 0; i < 8; i += 1) {
        assert(chan_send(u64, 8, 2, &c, i + 10))
    }
    assert(chan_send(u64, 8, 2, &c, 99) == 0)
    for (var j: u64 = 0; j < 8; j += 1) {
        var got: Option<u64> = chan_recv(u64, 8, 2, &c)
        assert(got.tag == Option.Some)
        assert(got.Some == j + 10)
    }
    var none: Option<u64> = chan_recv(u64, 8, 2, &c)
    assert(none.tag == Option.None)
}
