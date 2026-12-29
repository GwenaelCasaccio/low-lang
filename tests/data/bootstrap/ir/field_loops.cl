// comptime for f in fields(T) (fieldloops): the body copied once per field, in order. field(k, f) is
// k[0].x through a pointer, k.x by value, w[n].pos.x through a path; type_of(f) decides a comptime
// if (two types compared by name); acc#f becomes acc0, acc1; offset_of(f) the field's offset. In a
// generic function, at the instance.

struct Pt {
    x: u64
    y: u32
    z: u8
}

struct W {
    pos: Pt
    tag: u64
}

fn mix(comptime T: type, k: ptr<T>) -> u64 {
    var h: u64 = 0
    comptime for f in fields(T) {
        comptime if (type_of(f) == u64) {
            h = h * 31 + field(k, f)
        } else {
            h = (h ^ u64(field(k, f))) * 3
        }
    }
    return h
}

@inline
fn held(comptime T: type, k: T) -> u64 {
    var h: u64 = 0
    comptime for f in fields(T) {
        var acc#f: u64 = u64(field(k, f))
        h = h + acc#f * 5
    }
    return h
}

fn deep(w: ptr<W>, n: u64) -> u64 {
    var h: u64 = 0
    comptime for f in fields(Pt) {
        h = h ^ u64(field(w[n].pos, f))
        h = h + offset_of(f)
    }
    return h
}

fn all(p: ptr<Pt>, w: ptr<W>) -> u64 {
    return mix(Pt, p) + held(Pt, p[0]) + deep(w, 1)
}
