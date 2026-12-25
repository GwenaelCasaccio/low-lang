// union U { a: u64, none } : le tag (u8) en 0, chaque variante au premier déplacement aligné pour
// toutes (exprs._register_union) ; match sur p[i].tag (union U : n/n variantes) ; size_of, align_of

enum Color: u8 { Red, Green, Blue }

union Shape {
    circle: u32
    square: u64
    dot
}

union Paint {
    col: Color
    raw: u16
    unset
}

fn area(s: ptr<Shape>, i: u64) -> u64 {
    match (s[i].tag) {
        Shape.circle => { return s[i].circle * 3 }
        Shape.square => { return s[i].square }
        Shape.dot => { return 0 }
    }
    return 1
}

fn paint(p: ptr<Paint>) -> u64 {
    if (p[0].tag == Paint.col && p[0].col == Color.Blue) {
        p[0].raw = 7
        p[0].tag = Paint.raw
    }
    return p[0].raw + size_of(Paint) + align_of(Shape)
}

fn first(v: ptr<Shape>) -> u64 {
    if (v[0].tag == Shape.square) {
        return v[0].square
    }
    v[0].circle = 3
    return size_of(Shape)
}
