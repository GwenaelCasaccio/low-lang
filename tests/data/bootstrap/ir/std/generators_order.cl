// One _Fuser for the whole module: each copy of a generator is numbered (text_split.1,
// text_split.2...) in the order of module.functions, the file's functions first, then those of
// its imports (std.text has its own text_split loops: they come after).

import std.text

fn words(s: slice<u8>) -> u64 {
    var n: u64 = 0
    for (w in text_split(s, 32)) {
        n += 1
    }
    return n
}

fn longest(s: slice<u8>) -> u64 {
    var best: u64 = 0
    for (w in text_split(s, 32)) {
        if (w.len > best) {
            best = w.len
        }
    }
    return best
}

fn lines(s: slice<u8>) -> u64 {
    var n: u64 = 0
    for (l in text_lines(s)) {
        n += l.len
    }
    return n
}

test "generator copies numbered in module order" {
    assert(words("a bb ccc") == 3)
    assert(longest("a bb ccc") == 3)
    assert(lines("ab\ncd") == 4)
}
