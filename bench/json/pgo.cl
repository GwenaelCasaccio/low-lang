// Le programme qui fait le profil de std.json (#550) : chaque fichier donné lu en document entier
// (json_parse : étage 1 puis la bande), comme le banc DOM. Les comptes vont dans
// src/cpu_lang/lib/std/json.profile :
//
//   cpu-lang pgo bench/json/pgo.cl -m std.json CORPUS/*.json        (et --target aarch64, sous qemu)

import std.alloc
import std.file
import std.json

global _HEAP: [Heap; 1]
global _DOC: [JsonDoc; 1]

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (!heap_init(&_HEAP[0], 1 << 32)) {
        return 2
    }
    json_init(&_DOC[0])
    var bad: i32 = 0
    for (var k: i32 = 1; k < argc; k += 1) {
        var (p: ptr<u8>, n: i64) = file_map(argv[k])
        if (n <= 0) {
            bad = 1
        } else {
            var r: Result<u64, JsonError> = json_parse(&_DOC[0], &_HEAP[0], slice(p, u64(n)))
            if (r.tag != Result.Ok) {
                bad = 1
            }
            file_unmap(p, n)
        }
    }
    return bad
}
