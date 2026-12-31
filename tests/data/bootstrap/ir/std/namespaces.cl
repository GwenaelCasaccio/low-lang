// import m as a (#722) : les fonctions et les globales de m (celles de ses imports comprises) sous
// a., les siennes appelées par leur nom court ; un nom du fichier peut reprendre un nom de m
import ns.lx as l
import ns.base
import std.mem as m

fn number(x: u64) -> u64 {
    return l.number(x) + l.COUNT + bump(x) + l.bump(x) + SEEN
}

fn twice(y: u64) -> u64 {
    var p: Pt
    p.x = y
    p.y = 2
    return number(y) + l.twice(y) + l.sum(&p)
}

fn copy(d: ptr<u8>, s: ptr<u8>, n: u64) {
    m.copy_u8(d, s, n)
}
