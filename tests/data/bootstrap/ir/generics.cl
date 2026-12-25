// struct Pair(comptime T: type), union Maybe(comptime T: type) : chaque Pair<u32> écrit dans un type
// devient l'instance Pair__u32 (generics._union_instances), faite une fois, ses champs substitués

union Maybe(comptime T: type) {
    some: T
    none
}

struct Node(comptime K: type, comptime V: type) {
    key: K
    val: V
    next: ptr<Node<K, V>>
}

struct Box(comptime T: type) {
    inner: T
    count: u16
}

fn look(m: ptr<Maybe<u32>>, n: ptr<Node<u16, i64>>, b: ptr<Box<ptr<Node<u16, i64>>>>) -> i64 {
    match (m[0].tag) {
        Maybe.some => { return i64(m[0].some) }
        Maybe.none => { return 0 }
    }

    return n[0].val + i64(n[0].key) + i64(size_of(Maybe<u64>)) + i64(align_of(Node<u8, u8>)) + i64(b[0].count)
}

fn sum(p: ptr<Box<u32>>, q: ptr<Box<u64>>) -> u64 {
    return p[0].inner + p[0].count + q[1].inner + size_of(Box<u32>)
}
