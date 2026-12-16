// std.hash (#284) : hash_bytes sur des clés courtes contre wyhash en C (bench/ref/hash.cc), et
// Map<Str, u64> contre std::unordered_map<std::string_view, uint64_t> :
//
//   cpu-lang bench bench/hash.cl --against --uarch all
//
// hash_8, hash_16, hash_32 : n clés d'une même longueur, prises à des adresses quelconques.
// hash_mixed : de 1 à 24 octets, une longueur imprévisible. str_hit, str_miss : 3 500 clés de 4 à
// 24 octets dans 4 096 cases, présentes ou absentes, dans un ordre mélangé.

import std.map

fn _each(p: ptr<u8>, n: u64, len: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += hash_bytes(&p[i * 7], len)
    }
    return s
}

@data(n = 4096, s.len = 32768, s = uniform(0, 255))
@expect(golden_cove: vs_c <= 1.6)
@expect(gracemont: vs_c <= 1.5)
@expect(neoverse_n2: vs_c <= 1.75)
fn hash_8(s: slice<u8>, n: u64) -> u64 {
    return _each(s.ptr, n, 8)
}

@data(n = 4096, s.len = 32768, s = uniform(0, 255))
@expect(golden_cove: vs_c <= 1.6)
@expect(gracemont: vs_c <= 1.5)
@expect(neoverse_n2: vs_c <= 1.75)
fn hash_16(s: slice<u8>, n: u64) -> u64 {
    return _each(s.ptr, n, 16)
}

@data(n = 4096, s.len = 32768, s = uniform(0, 255))
@expect(golden_cove: vs_c <= 2)
@expect(gracemont: vs_c <= 1.6)
@expect(neoverse_n2: vs_c <= 1.7)
fn hash_32(s: slice<u8>, n: u64) -> u64 {
    return _each(s.ptr, n, 32)
}

@data(n = 4096, s.len = 32768, s = uniform(0, 255))
@expect(golden_cove: vs_c <= 1.9)
@expect(gracemont: vs_c <= 2.1)
@expect(neoverse_n2: vs_c <= 2.2)
fn hash_mixed(s: slice<u8>, n: u64) -> u64 {
    var r: u64 = 0
    var x: u64 = 1
    for (var i: u64 = 0; i < n; i += 1) {
        x = x * 6364136223846793005 + 1442695040888963407
        r += hash_bytes(&s.ptr[i * 7], ((x >> 33) * 24 >> 31) + 1)
    }
    return r
}

global _READY: [u64; 1]
global _HEAP: [Heap; 1]
global _WORDS: [Map<Str, u64>; 1]
global _TEXT: [u8; 262144]

// La clé i : 4 à 24 octets écrits une fois dans _TEXT, les 4 premiers disent i
fn _len(i: u64) -> u64 {
    var z: u64 = (i + 1) * 11400714819323198485
    return 4 + ((z >> 40) * 21 >> 24)
}

fn _words() -> ptr<Map<Str, u64>> {
    if (_READY[0] == 0) {
        _READY[0] = 1
        for (var i: u64 = 0; i < 7596; i += 1) {
            var q: ptr<u64> = ptr<u64>(&_TEXT[i * 32])
            var z: u64 = i + 1
            for (var j: u64 = 0; j < 3; j += 1) {
                z = (z ^ (z >> 30)) * 13787848793156543929
                q[j] = z
            }
            var t: ptr<u32> = ptr<u32>(q)
            t[0] = u32(i)
        }
        heap_init(&_HEAP[0], 1 << 24)
        map_init(Str, u64, &_WORDS[0])
        map_reserve(Str, u64, &_WORDS[0], &_HEAP[0], 3500)
        for (var k: u64 = 0; k < 3500; k += 1) {
            var w: Str
            w.ptr = &_TEXT[k * 32]
            w.len = _len(k)
            map_put_or_exit(Str, u64, &_WORDS[0], &_HEAP[0], w, k)
        }
    }
    return &_WORDS[0]
}

fn _look(m: ptr<Map<Str, u64>>, n: u64, from: u64) -> u64 {
    var s: u64 = 0
    var x: u64 = 1
    for (var i: u64 = 0; i < n; i += 1) {
        x = (x * 5 + 12345) & 2047
        var k: u64 = x + from
        var w: Str
        w.ptr = &_TEXT[k * 32]
        w.len = _len(k)
        var o: Option<u64> = map_get(Str, u64, m, w)
        if (o.tag == Option.Some) {
            s += o.Some
        }
    }
    return s
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 1.3)
@expect(gracemont: vs_c <= 0.9)
@expect(neoverse_n2: vs_c <= 1.2)
fn str_hit(n: u64) -> u64 {
    return _look(_words(), n, 0)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 1)
@expect(gracemont: vs_c <= 0.6)
@expect(neoverse_n2: vs_c <= 0.91)
fn str_miss(n: u64) -> u64 {
    return _look(_words(), n, 4096)
}
