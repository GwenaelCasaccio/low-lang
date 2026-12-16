// std.string (#291), ses deux types contre std::string (libstdc++, 32 octets, 15 octets en place) :
//
//   cpu-lang bench bench/string.cl --against --uarch all
//
// string_* : String, toujours sur le tas. small_* : SmallString, 23 octets dans la struct.
// words : n chaînes vivantes ensemble, de 1 à 15 octets, construites puis rendues. names : de 16 à
// 23 octets, trop longues pour std::string, encore en place pour SmallString. lines : de 24 à 87
// octets, sur le tas pour toutes. push : un texte écrit octet par octet. concat : des morceaux de
// 1 à 64 octets ajoutés à un seul texte. read : n chaînes de 1 à 23 octets déjà construites, leur
// longueur et leur dernier octet lus.

import std.string

global _READY: [u64; 1]
global _HEAP: [Heap; 1]
global _TEXT: [u8; 4096]
global _STRINGS: [String; 4096]
global _SMALLS: [SmallString; 4096]

fn _heap() -> ptr<Heap> {
    if (_READY[0] == 0) {
        _READY[0] = 1
        heap_init(&_HEAP[0], 1 << 26)
        for (var i: u64 = 0; i < 4096; i += 1) {
            _TEXT[i] = u8((i * 7 & 63) + 32)
        }
        for (var k: u64 = 0; k < 4096; k += 1) {
            var n: u64 = _len(k, 1, 23)
            string_init(&_STRINGS[k])
            string_append_or_exit(&_STRINGS[k], &_HEAP[0], &_TEXT[k & 1023], n)
            small_init(&_SMALLS[k])
            small_append(&_SMALLS[k], &_HEAP[0], &_TEXT[k & 1023], n)
        }
    }
    return &_HEAP[0]
}

// La longueur de la chaîne i : least à least + span - 1, sans ordre
@inline
fn _len(i: u64, least: u64, span: u64) -> u64 {
    var z: u64 = (i + 1) * 11400714819323198485
    return least + ((z >> 40) * span >> 24)
}

fn _string_build(mem: ptr<u64>, n: u64, least: u64, span: u64) -> u64 {
    var h: ptr<Heap> = _heap()
    var all: ptr<String> = ptr<String>(mem)
    var sum: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        string_init(&all[i])
        string_append(&all[i], h, &_TEXT[i & 1023], _len(i, least, span))
    }
    for (var k: u64 = 0; k < n; k += 1) {
        var t: slice<u8> = string_as_slice(&all[k])
        sum += t.len
        string_free(&all[k], h)
    }
    return sum
}

@data(n = 2048, mem.len = 16384, keep = 1, mem.compare = 0)
@expect(golden_cove: vs_c <= 3.2)
@expect(gracemont: vs_c <= 3)
@expect(neoverse_n2: vs_c <= 3.67)
fn string_words(mem: slice<u64>, n: u64) -> u64 {
    return _string_build(mem.ptr, n, 1, 15)
}

@data(n = 2048, mem.len = 16384, keep = 1, mem.compare = 0)
@expect(golden_cove: vs_c <= 0.85)
@expect(gracemont: vs_c <= 0.65)
@expect(neoverse_n2: vs_c <= 0.64)
fn string_names(mem: slice<u64>, n: u64) -> u64 {
    return _string_build(mem.ptr, n, 16, 8)
}

@data(n = 2048, mem.len = 16384, keep = 1, mem.compare = 0)
@expect(golden_cove: vs_c <= 0.85)
@expect(gracemont: vs_c <= 0.65)
@expect(neoverse_n2: vs_c <= 0.67)
fn string_lines(mem: slice<u64>, n: u64) -> u64 {
    return _string_build(mem.ptr, n, 24, 64)
}

@data(n = 16384, keep = 1)
@expect(golden_cove: vs_c <= 1.3)
@expect(gracemont: vs_c <= 1.3)
@expect(neoverse_n2: vs_c <= 1.2)
fn string_pushes(n: u64) -> u64 {
    var h: ptr<Heap> = _heap()
    var s: String
    string_init(&s)
    for (var i: u64 = 0; i < n; i += 1) {
        string_push(&s, h, u8(i))
    }
    var t: slice<u8> = string_as_slice(&s)
    var len: u64 = t.len
    string_free(&s, h)
    return len
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 2)
@expect(gracemont: vs_c <= 1.8)
@expect(neoverse_n2: vs_c <= 2.1)
fn string_concat(n: u64) -> u64 {
    var h: ptr<Heap> = _heap()
    var s: String
    string_init(&s)
    for (var i: u64 = 0; i < n; i += 1) {
        string_append(&s, h, &_TEXT[i & 1023], _len(i, 1, 64))
    }
    var t: slice<u8> = string_as_slice(&s)
    var len: u64 = t.len
    string_free(&s, h)
    return len
}

@data(n = 4096, keep = 1)
@expect(golden_cove: vs_c <= 1.7)
@expect(gracemont: vs_c <= 1.6)
@expect(neoverse_n2: vs_c <= 1.7)
fn string_read(n: u64) -> u64 {
    _heap()
    var sum: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var t: slice<u8> = string_as_slice(&_STRINGS[i])
        sum += t.len + t.ptr[t.len - 1]
    }
    return sum
}

fn _small_build(mem: ptr<u64>, n: u64, least: u64, span: u64) -> u64 {
    var h: ptr<Heap> = _heap()
    var all: ptr<SmallString> = ptr<SmallString>(mem)
    var sum: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        small_init(&all[i])
        small_append(&all[i], h, &_TEXT[i & 1023], _len(i, least, span))
    }
    for (var k: u64 = 0; k < n; k += 1) {
        var t: slice<u8> = small_as_slice(&all[k])
        sum += t.len
        small_free(&all[k], h)
    }
    return sum
}

@data(n = 2048, mem.len = 16384, keep = 1, mem.compare = 0)
@expect(golden_cove: vs_c <= 1.1)
@expect(gracemont: vs_c <= 1.6)
@expect(neoverse_n2: vs_c <= 2.1)
fn small_words(mem: slice<u64>, n: u64) -> u64 {
    return _small_build(mem.ptr, n, 1, 15)
}

@data(n = 2048, mem.len = 16384, keep = 1, mem.compare = 0)
@expect(golden_cove: vs_c <= 0.25)
@expect(gracemont: vs_c <= 0.4)
@expect(neoverse_n2: vs_c <= 0.38)
fn small_names(mem: slice<u64>, n: u64) -> u64 {
    return _small_build(mem.ptr, n, 16, 8)
}

@data(n = 2048, mem.len = 16384, keep = 1, mem.compare = 0)
@expect(golden_cove: vs_c <= 0.95)
@expect(gracemont: vs_c <= 0.75)
@expect(neoverse_n2: vs_c <= 0.72)
fn small_lines(mem: slice<u64>, n: u64) -> u64 {
    return _small_build(mem.ptr, n, 24, 64)
}

@data(n = 16384, keep = 1)
@expect(golden_cove: vs_c <= 2.2)
@expect(gracemont: vs_c <= 2.8)
@expect(neoverse_n2: vs_c <= 1.2)
fn small_pushes(n: u64) -> u64 {
    var h: ptr<Heap> = _heap()
    var s: SmallString
    small_init(&s)
    for (var i: u64 = 0; i < n; i += 1) {
        small_push(&s, h, u8(i))
    }
    var t: slice<u8> = small_as_slice(&s)
    var len: u64 = t.len
    small_free(&s, h)
    return len
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 2)
@expect(gracemont: vs_c <= 1.8)
@expect(neoverse_n2: vs_c <= 2)
fn small_concat(n: u64) -> u64 {
    var h: ptr<Heap> = _heap()
    var s: SmallString
    small_init(&s)
    for (var i: u64 = 0; i < n; i += 1) {
        small_append(&s, h, &_TEXT[i & 1023], _len(i, 1, 64))
    }
    var t: slice<u8> = small_as_slice(&s)
    var len: u64 = t.len
    small_free(&s, h)
    return len
}

@data(n = 4096, keep = 1)
@expect(golden_cove: vs_c <= 1.6)
@expect(gracemont: vs_c <= 1.6)
@expect(neoverse_n2: vs_c <= 1.6)
fn small_read(n: u64) -> u64 {
    _heap()
    var sum: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var t: slice<u8> = small_as_slice(&_SMALLS[i])
        sum += t.len + t.ptr[t.len - 1]
    }
    return sum
}
