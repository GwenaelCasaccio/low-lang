// import m as a (#722) : une fonction comptime et ses closures sous a. (c.apply__closure1), une
// globale du module lue par sa closure
import ns.clos as c

fn main(x: u64) -> u64 {
    var j: u64 = 3
    return c.add_base(x) + c.apply(|y| [j] y * j, x) + c.BASE
}
