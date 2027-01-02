// require(...) sous @opt : la valeur d'un contrat écrite par f"{v:g}" (Expect.__str__), six chiffres
// significatifs arrondis sur le f64 exact (à égalité, le pair), un exposant hors de [-4, 6) ; un
// texte de plus de 19 chiffres lu comme float(texte)

fn f0(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 10000000))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f1(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.00001))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f2(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 1234567))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f3(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.1234565))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f4(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 123456.5))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f5(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 250000000000000000000))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f6(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 999999.5))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f7(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 9999995))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f8(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.0001))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f9(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.00009999995))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f10(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 10000000000000000))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f11(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 100000000000000000000000))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f12(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 123456789012345678))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f13(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.5))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f14(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 2))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f15(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 2.5))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f16(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 100000))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f17(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 1000000))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f18(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 999999.4))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f19(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.000123456789))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f20(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 10000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f21(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 12345.65))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f22(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.30000000000000004))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f23(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 1.0))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f24(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 10.0))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f25(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.00007))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f26(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 4.50))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f27(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.000001234565))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f28(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 12345650))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f29(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.0000000000000000000000000001))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f30(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 100000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f31(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.125))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f32(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 1234565))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn g23(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 947708942457.0056152344))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn g25(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 0.12345650000000000000001))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn g30(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 123456789012345678901234567890))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}
