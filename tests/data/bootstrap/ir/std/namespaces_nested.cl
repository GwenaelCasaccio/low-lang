// import m as a (#722) : un module sous deux alias, deux fois sous le même (une seule copie), et un
// module qui importe lui-même sous un alias (m.b.helper : les noms se préfixent)
import ns.lib as a
import ns.lib as c
import ns.mid as m
import ns.lib as a

fn main(x: u64) -> u64 {
    return a.helper(x) + c.helper(x) + m.mid(x) + m.b.helper(x) + a.K
}
