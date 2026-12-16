// std.array (#281) contre std::vector (libstdc++) :
//
//   cpu-lang bench bench/array.cl --against --uarch all
//
// push_* : un tableau vide, n éléments poussés un par un, puis rendu : la croissance est comprise.
// Le tas est posé sur mem à chaque appel (heap_init_in), std::vector prend malloc.
// reserved_* : la place réservée d'abord. grow_* : n places prises d'un coup, puis écrites (en C++,
// resize). extend_* : par tranches de 16. pop_* : remplir, vider.
//
// v est une variable locale : ses champs sont dans des registres pendant la boucle (#393), comme
// ceux du std::vector avec gcc -O3.

import std.array

@data(n = 4096, mem.len = 65536, mem.compare = 0)
@expect(golden_cove: vs_c <= 1.4)
@expect(gracemont: vs_c <= 1.4)
@expect(neoverse_n2: vs_c <= 1.9)
fn push_u64(mem: slice<u64>, n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(mem.ptr), mem.len * 8)
    var v: Vec<u64>
    vec_init(u64, &v)
    var i: u64 = 0
    while (i < n) {
        vec_push(u64, &v, &h, i)
        i += 1
    }
    var len: u64 = v.len
    vec_free(u64, &v, &h)
    return len
}

@data(n = 4096, mem.len = 65536, mem.compare = 0)
@expect(golden_cove: vs_c <= 1.4)
@expect(gracemont: vs_c <= 1.4)
@expect(neoverse_n2: vs_c <= 1.9)
fn push_f32(mem: slice<u64>, n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(mem.ptr), mem.len * 8)
    var v: Vec<f32>
    vec_init(f32, &v)
    var i: u64 = 0
    while (i < n) {
        vec_push(f32, &v, &h, 1.5)
        i += 1
    }
    var len: u64 = v.len
    vec_free(f32, &v, &h)
    return len
}

@data(n = 4096, mem.len = 65536, mem.compare = 0)
@expect(vs_c <= 1.7)
fn reserved_u64(mem: slice<u64>, n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(mem.ptr), mem.len * 8)
    var v: Vec<u64>
    vec_init(u64, &v)
    vec_reserve(u64, &v, &h, n)
    var i: u64 = 0
    while (i < n) {
        vec_push_reserved(u64, &v, i)
        i += 1
    }
    var len: u64 = v.len
    vec_free(u64, &v, &h)
    return len
}

@data(n = 4096, mem.len = 65536, mem.compare = 0)
@expect(vs_c <= 1.9)
fn grow_u64(mem: slice<u64>, n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(mem.ptr), mem.len * 8)
    var v: Vec<u64>
    vec_init(u64, &v)
    var total: u64 = 0
    var round: u64 = 0
    while (round < 8) {                   // un seul serait trop court pour l'horloge
        var o: Option<ptr<u64>> = vec_grow(u64, &v, &h, n)
        if (o.tag == Option.Some) {
            var d: ptr<u64> = o.Some
            var i: u64 = 0
            while (i < n) {
                d[i] = i
                i += 1
            }
        }
        total += v.len
        vec_free(u64, &v, &h)
        round += 1
    }
    return total
}

@data(n = 4096, mem.len = 65536, xs = uniform(0, 1000000), mem.compare = 0)
@expect(golden_cove: vs_c <= 2.4)   // 1,43 à 2,01 d'une passe à l'autre, à code égal
@expect(gracemont: vs_c <= 1.9)
@expect(neoverse_n2: vs_c <= 1.9)
fn extend_u64(mem: slice<u64>, xs: ptr<u64>, n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(mem.ptr), mem.len * 8)
    var v: Vec<u64>
    vec_init(u64, &v)
    var i: u64 = 0
    while (i + 16 <= n) {
        vec_extend(u64, &v, &h, slice(&xs[i], 16))
        i += 16
    }
    var len: u64 = v.len
    vec_free(u64, &v, &h)
    return len
}

@data(n = 4096, mem.len = 65536, mem.compare = 0)
@expect(golden_cove: vs_c <= 2.1)
@expect(gracemont: vs_c <= 1.9)
@expect(neoverse_n2: vs_c <= 2.6)
fn pop_u64(mem: slice<u64>, n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(mem.ptr), mem.len * 8)
    var v: Vec<u64>
    vec_init(u64, &v)
    var i: u64 = 0
    while (i < n) {
        vec_push(u64, &v, &h, i)
        i += 1
    }
    var s: u64 = 0
    var o: Option<u64> = vec_pop(u64, &v)
    while (o.tag == Option.Some) {
        s += o.Some
        o = vec_pop(u64, &v)
    }
    vec_free(u64, &v, &h)
    return s
}
