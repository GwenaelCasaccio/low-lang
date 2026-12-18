// JSON Lines lu par plusieurs threads (std.json) : le texte coupé en parts aux fins de ligne, chaque
// thread lit les documents de la sienne dans son JsonDoc et son Heap, et rend sa somme.
import std.alloc
import std.json
import std.thread

const LINES = 3000
const FIRST = 100000                       // des identifiants de 6 chiffres

// La ligne k : {"id":FIRST+k,"v":[FIRST+k,1]} et un '\n' : 29 octets
fn write_line(out: ptr<u8>, k: u64) {
    var head: slice<u8> = "{\"id\":"
    var i: u64 = 0
    while (i < 6) {
        out[i] = head[i]
        i += 1
    }
    var id: u64 = FIRST + k
    var j: u64 = 0
    while (j < 6) {
        var digit: u8 = u8(48 + id % 10)
        id = id / 10
        out[11 - j] = digit
        out[23 - j] = digit
        j += 1
    }
    var mid: slice<u8> = ",\"v\":["
    i = 0
    while (i < 6) {
        out[12 + i] = mid[i]
        i += 1
    }
    out[24] = ','
    out[25] = '1'
    out[26] = ']'
    out[27] = '}'
    out[28] = 10
}

// La part [from, to) de p : la somme des identifiants (le mot 4 de la bande : la valeur de "id") et
// le nombre de documents, dans out[0] et out[1] ; out[1] = 2^63 plus la ligne d'une erreur
fn work(p: ptr<u8>, from: u64, to: u64, d: ptr<JsonDoc>, h: ptr<Heap>, out: ptr<u64>) {
    var it: JsonLines
    json_lines_init(&it, slice(&p[from], to - from))
    var sum: u64 = 0
    var count: u64 = 0
    var r: Result<u64, JsonError> = json_next_line(&it, d, h)
    while (r.tag == Result.Ok && r.Ok != 0) {
        sum += d[0].tape[4]
        count += 1
        r = json_next_line(&it, d, h)
    }
    if (r.tag != Result.Ok) {
        count = 9223372036854775808 + it.line
    }
    out[0] = sum
    out[1] = count
}

// Le texte en threads parts : la somme des identifiants et le nombre de documents de toutes les parts
fn read_all(s: slice<u8>, threads: u64, heaps: ptr<Heap>, docs: ptr<JsonDoc>) -> (u64, u64) {
    var cuts: [u64; 9]
    var out: [u64; 16]
    var k: u64 = json_split_lines(s, threads, &cuts[0])
    scope {
        for (var t: u64 = 0; t < k; t += 1) {
            spawn(stack = 65536) work(s.ptr, cuts[t], cuts[t + 1], &docs[t], &heaps[t], &out[2 * t])
        }
    }
    var sum: u64 = 0
    var count: u64 = 0
    for (var u: u64 = 0; u < k; u += 1) {
        sum += out[2 * u]
        count += out[2 * u + 1]
    }
    return (sum, count)
}

test "quatre threads lisent les mêmes documents qu'un seul" {
    var h: Heap
    var made: bool = heap_init(&h, 1 << 20)
    var text: ptr<u8> = alloc_or_exit(u8, &h, LINES * 29)
    for (var k: u64 = 0; k < LINES; k += 1) {
        write_line(&text[k * 29], k)
    }
    var s: slice<u8> = slice(text, LINES * 29)
    var heaps: [Heap; 8]
    var docs: [JsonDoc; 8]
    for (var t: u64 = 0; t < 8; t += 1) {
        var ok: bool = heap_init(&heaps[t], 1 << 20)
        json_init(&docs[t])
    }
    var (one: u64, n1: u64) = read_all(s, 1, &heaps[0], &docs[0])
    var (four: u64, n4: u64) = read_all(s, 4, &heaps[0], &docs[0])
    assert(n1 == LINES)
    assert(n4 == LINES)
    assert(one == LINES * FIRST + LINES * (LINES - 1) / 2)
    assert(four == one)
}
