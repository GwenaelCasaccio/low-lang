// std.mem importé sans rien en appeler : les tags d'Option et de Result restent (modules._merge :
// T.x suit son type T, même nommé par les seuls tests du module)
import std.mem

fn f(n: u64) -> u64 {
    return n
}
