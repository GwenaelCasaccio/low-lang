// std.iter : les itérateurs externes (#358).
//
// Un itérateur est une struct qui garde où il en est ; next rend la valeur suivante, ou None, et
// avance. C'est celui qui lit qui avance : de quoi entrelacer deux suites, regarder devant, ou
// s'arrêter puis reprendre. Pour un parcours d'un bout à l'autre, un `gen fn` suffit, sans struct.
//
//     impl Iterator<u64> for Merge { fn next(it: mut ptr<Merge>) -> Option<u64> { ... } }
//     while (var x = next(&it)) { ... }

import std.option

interface Iterator(comptime T: type) {
    fn next(it: mut ptr<Self>) -> Option<T>
}
