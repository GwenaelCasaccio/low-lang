// std.iter : les itérateurs externes (#358).
//
// Un itérateur est une struct qui garde où il en est ; next rend la valeur suivante, ou None, et
// avance. C'est celui qui lit qui avance : de quoi entrelacer deux suites, regarder devant, ou
// s'arrêter puis reprendre. Pour un parcours d'un bout à l'autre, un `gen fn` suffit, sans struct.
//
//     impl Iterator<u64> for Merge { fn next(it: mut ptr<Merge>) -> Option<u64> { ... } }
//     while (var x = next(&it)) { ... }
@safety(ptr)
import std.option

interface Iterator(comptime T: type) {
    fn next(it: mut ptr<Self>) -> Option<T>
}

// Par vecteurs : next_chunk rend les valeurs suivantes dans un vecteur, et lesquelles de ses voies en
// tiennent une : toutes, sauf à la fin. Ce que tient une voie vide ne compte pas ; c.v & c.on y met 0.
//
//     while (var c = next_chunk(&it)) { acc = acc + (c.v & c.on) }
//
// La fin dans un bloc @cold : le tour ordinaire n'a alors qu'un saut pris, comme chunks<8>.
struct Chunk(comptime V: type) {
    v: V
    on: V
}

interface ChunkIterator(comptime V: type) {
    fn next_chunk(it: mut ptr<Self>) -> Option<Chunk<V>>
}
