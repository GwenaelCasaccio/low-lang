// Lecture selon un schéma (#433) : deux formes de documents du corpus de simdjson, lues comme le fait
// son interface On-Demand dans ses bancs (partial_tweets ; et les représentations de citm_catalog).
// bench/json/harness.cc compare le débit et ce qui est lu. Chaque fonction rend le nombre d'éléments
// lus, ou 2^63 plus l'erreur ; *_sum résume ce qui est lu, comme le banc le fait du côté de simdjson.

import std.alloc
import std.json
import std.option
import std.thread

struct TweetUser {
    id: u64
    screen_name: JsonStr
}

struct Tweet {
    created_at: JsonStr
    id: u64
    text: JsonStr
    in_reply_to_status_id: Option<u64>
    user: TweetUser
    retweet_count: u64
    favorite_count: u64
}

struct Performance {
    eventId: u64
    id: u64
    start: u64
    venueCode: JsonStr
}

global _HEAP: [Heap; 1]
global _DOC: [JsonDoc; 1]

/// le tas et le document des lectures ; faux si le tas refuse
fn schema_setup(limit: u64) -> bool {
    var ok: bool = heap_init(&_HEAP[0], limit)
    json_init(&_DOC[0])
    return ok
}

// Le tableau name de l'objet racine de s, le curseur sur lui
fn _schema_open(c: ptr<JsonCursor>, s: slice<u8>, name: slice<u8>) -> u64 {
    var r: Result<u64, JsonError> = json_open(c, &_DOC[0], &_HEAP[0], s)
    if (r.tag != Result.Ok) {
        return 9223372036854775808 + u64(r.Err)
    }
    var entered: bool = json_enter(c)
    var found: bool = json_find(c, name)
    if (!found) {
        var failed: bool = _json_fail(c, JsonError.Schema)
    }
    var array: bool = json_array(c)
    return 0
}

fn _schema_end(c: ptr<JsonCursor>, n: u64) -> u64 {
    var r: Result<u64, JsonError> = json_error(c)
    if (r.tag != Result.Ok) {
        return 9223372036854775808 + u64(r.Err)
    }
    return n
}

/// les tweets de "statuses" (cap au plus)
fn tweets(s: slice<u8>, out: ptr<Tweet>, cap: u64) -> u64 {
    var c: JsonCursor
    var bad: u64 = _schema_open(&c, s, "statuses")
    if (bad != 0) {
        return bad
    }
    var n: u64 = 0
    while (json_next(&c)) {
        if (n == cap) {
            var full: bool = _json_fail(&c, JsonError.NoMemory)
            break
        }
        var read: bool = json_object(Tweet, &c, &out[n])
        n += 1
    }
    return _schema_end(&c, n)
}

/// les représentations de "performances" (cap au plus)
fn performances(s: slice<u8>, out: ptr<Performance>, cap: u64) -> u64 {
    var c: JsonCursor
    var bad: u64 = _schema_open(&c, s, "performances")
    if (bad != 0) {
        return bad
    }
    var n: u64 = 0
    while (json_next(&c)) {
        if (n == cap) {
            var full: bool = _json_fail(&c, JsonError.NoMemory)
            break
        }
        var read: bool = json_object(Performance, &c, &out[n])
        n += 1
    }
    return _schema_end(&c, n)
}

@inline
fn _fold(h: u64, w: u64) -> u64 {
    return (h ^ w) * 1099511628211
}

fn _fold_text(h: u64, t: JsonStr) -> u64 {
    h = _fold(h, t.len)
    var i: u64 = 0
    while (i < t.len) {
        h = _fold(h, u64(t.at[i]))
        i += 1
    }
    return h
}

/// un résumé de n tweets : chaque nombre, chaque chaîne (sa longueur, ses octets) ; null compte 0
fn tweets_sum(t: ptr<Tweet>, n: u64) -> u64 {
    var h: u64 = 14695981039346656037
    var k: u64 = 0
    while (k < n) {
        h = _fold_text(h, t[k].created_at)
        h = _fold(h, t[k].id)
        h = _fold_text(h, t[k].text)
        var reply: u64 = 0
        if (t[k].in_reply_to_status_id.tag == Option.Some) {
            reply = t[k].in_reply_to_status_id.Some
        }
        h = _fold(h, reply)
        h = _fold(h, t[k].user.id)
        h = _fold_text(h, t[k].user.screen_name)
        h = _fold(h, t[k].retweet_count)
        h = _fold(h, t[k].favorite_count)
        k += 1
    }
    return h
}

/// un résumé de n représentations
fn performances_sum(p: ptr<Performance>, n: u64) -> u64 {
    var h: u64 = 14695981039346656037
    var k: u64 = 0
    while (k < n) {
        h = _fold(h, p[k].eventId)
        h = _fold(h, p[k].id)
        h = _fold(h, p[k].start)
        h = _fold_text(h, p[k].venueCode)
        k += 1
    }
    return h
}

test "un petit document de chaque forme" {
    var made: bool = schema_setup(1 << 24)
    var t: [Tweet; 4]
    var n: u64 = tweets("{\"statuses\": [{\"created_at\": \"x\", \"id\": 3, \"text\": \"hi\", \"in_reply_to_status_id\": null, \"user\": {\"id\": 4, \"screen_name\": \"me\"}, \"retweet_count\": 1, \"favorite_count\": 2}]}", &t[0], 4)
    assert(n == 1)
    assert(t[0].user.id == 4)
    var p: [Performance; 4]
    n = performances("{\"events\": {}, \"performances\": [{\"eventId\": 1, \"id\": 2, \"logo\": null, \"start\": 3, \"venueCode\": \"V\"}, {\"eventId\": 5, \"id\": 6, \"start\": 7, \"venueCode\": \"\"}]}", &p[0], 4)
    assert(n == 2)
    assert(p[1].start == 7)
    n = performances("{\"performances\": [{\"eventId\": 1}]}", &p[0], 4)
    assert(n == 9223372036854775808 + 11)
}

/// la taille d'un Tweet et d'une Performance, pour le banc en C++
fn tweet_size() -> u64 {
    return size_of(Tweet)
}

fn performance_size() -> u64 {
    return size_of(Performance)
}

/// json_build, pour que le banc compare aussi le document entier (DOM) : rien ici ne l'appelle sinon
fn bench_build(d: ptr<JsonDoc>, s: slice<u8>, n: u64) -> Result<u64, JsonError> {
    return tail json_build(d, s, n)
}

// --- JSON Lines lu par plusieurs threads ----------------------------------------------------------

global _LINE_HEAPS: [Heap; 16]
global _LINE_DOCS: [JsonDoc; 16]

/// les tas et les documents des lectures de JSON Lines, un par thread ; faux si un tas refuse
fn lines_setup(limit: u64) -> bool {
    var ok: bool = limit != 0
    for (var t: u64 = 0; t < 16; t += 1) {
        var made: bool = heap_init(&_LINE_HEAPS[t], limit)
        if (!made) {
            ok = made
        }
        json_init(&_LINE_DOCS[t])
    }
    return ok
}

// La part [from, to) de p : out[0] le nombre de documents (2^63 plus la ligne d'une erreur), out[1]
// la somme des longueurs de leurs bandes
fn _lines_part(p: ptr<u8>, from: u64, to: u64, d: ptr<JsonDoc>, h: ptr<Heap>, out: ptr<u64>) {
    var it: JsonLines
    json_lines_init(&it, slice(&p[from], to - from))
    var count: u64 = 0
    var words: u64 = 0
    var r: Result<u64, JsonError> = json_next_line(&it, d, h)
    while (r.tag == Result.Ok && r.Ok != 0) {
        count += 1
        words += d[0].len
        r = json_next_line(&it, d, h)
    }
    if (r.tag != Result.Ok) {
        count = 9223372036854775808 + it.line
    }
    out[0] = count
    out[1] = words
}

/// les documents de s, un par ligne, lus par threads threads (de 1 à 16) : leur nombre, ou 2^63 plus
/// la ligne (dans sa part) d'une erreur ; words reçoit la somme des longueurs de leurs bandes
fn lines(s: slice<u8>, threads: u64, words: ptr<u64>) -> u64 {
    var cuts: [u64; 17]
    var out: [u64; 32]
    var k: u64 = json_split_lines(s, min(max(threads, 1), 16), &cuts[0])
    scope {
        for (var t: u64 = 0; t < k; t += 1) {
            spawn(stack = 65536) _lines_part(s.ptr, cuts[t], cuts[t + 1], &_LINE_DOCS[t], &_LINE_HEAPS[t], &out[2 * t])
        }
    }
    var count: u64 = 0
    var sum: u64 = 0
    for (var u: u64 = 0; u < k; u += 1) {
        if (out[2 * u] >= 9223372036854775808) {
            return out[2 * u]
        }
        count += out[2 * u]
        sum += out[2 * u + 1]
    }
    words[0] = sum
    return count
}
