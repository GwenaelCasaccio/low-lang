// @opt(strength_reduce) and @opt(lftr) (optinduct.py): the cases of tests/test_opt_induction.py,
// each pass under try; lftr with a bound that intervals.Ranges bounds (f35, f42-f45: a test before
// the loop, a mask, a shift, a loop before), its n * k computed before the loop (ik_fin).

struct S {
    a: u64
    b: u64
}

@opt(try(strength_reduce))
fn f0(n: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
t ^= i * 24
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f1(n: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
t ^= i * 24
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f2(n: u64, k: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
t ^= k * i
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f3(n: u32, k: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
t ^= k * i
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f4(n: u64, k: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
t ^= i * (k + 1)
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f5(n: u32, k: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
t ^= i * (k + 1)
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f6(a: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
t += a[i * k + 1] + a[i * k + 2]
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f8(n: u64, k: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
t ^= i * k
t += i * 24
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f9(n: u32, k: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
t ^= i * k
t += i * 24
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f10(n: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
if (i > 4) {
t ^= i * 24
}
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f11(n: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
if (i > 4) {
t ^= i * 24
}
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f12(n: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
if (t > 9) {
i += 3
}
t ^= i * 24
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f13(n: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
if (t > 9) {
i += 3
}
t ^= i * 24
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f14(n: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
t ^= i * 8
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f15(n: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
t ^= i * 8
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f16(n: u64, k: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
k += 1
t ^= i * k
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f17(n: u32, k: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
k += 1
t ^= i * k
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f18(n: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
if (t > 9) {
i = 2
}
t ^= i * 24
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f19(n: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
if (t > 9) {
i = 2
}
t ^= i * 24
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f20(n: u64, k: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
t ^= i * (100 / k)
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f21(n: u32, k: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
t ^= i * (100 / k)
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f22(a: ptr<u64>, n: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
t ^= i * a[0]
a[i] = t
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f24(n: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
if (t > 9) {
i += 2
}
t ^= i * 7
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f25(n: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
if (t > 9) {
i += 2
}
t ^= i * 7
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f26(n: u64, k: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
t ^= i * k
if (t > 9) {
i += k
}
i += 1
}
return t
}

@opt(try(strength_reduce))
fn f27(n: u32, k: u32) -> u32 {
var t: u32 = 0
var i: u32 = 0
while (i < n) {
t ^= i * k
if (t > 9) {
i += k
}
i += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f28(a: ptr<u8>) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < 1000) {
t += u64(a[i * 24])
i += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f29(a: ptr<u8>) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < 1000) {
t += u64(a[i * 3])
i += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f30(a: ptr<u8>) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < 1000) {
t += u64(a[i * 24])
i += 1
}
t += i
return t
}

@opt(try(strength_reduce), try(lftr))
fn f31(a: ptr<u8>) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < 1000) {
t += u64(a[i * 24])
t ^= i
i += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f32(a: ptr<u8>) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < 1 << 62) {
t += u64(a[i * 24])
i += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f33(a: ptr<u8>) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < 768614336404564650) {
t += u64(a[i * 24])
i += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f34(a: ptr<u8>) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < 768614336404564649) {
t += u64(a[i * 24])
i += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f35(a: ptr<u8>, n: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < n) {
t += u64(a[i * 24])
i += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f36(a: ptr<u8>, m: u32) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < u64(m)) {
t += u64(a[i * 24])
i += 1
}
t += i
return t
}

@opt(try(strength_reduce), try(lftr))
fn f37(a: ptr<u8>, m: u32) -> u64 {
var t: u64 = 0
var i: u64 = 0
while (i < u64(m)) {
t += u64(a[i * 24])
t ^= i
i += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f38(n: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
var j: u64 = 0
while (j < n) {
if (t == 0) {
i = 0
}
while (i < 10) {
t += i * 24
i += 1
}
j += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f39(n: u64) -> u64 {
var t: u64 = 0
var i: u64 = 0
var j: u64 = 0
while (j < n) {
i = 0
while (i < 10) {
t += i * 24
i += 1
}
j += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn f42(a: ptr<u8>, n: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    if (n > 768614336404564648 || n == 3) {
        return 0
    }
    while (i < n) {
        t += u64(a[i * 24])
        i += 1
    }
    return t
}

@opt(try(strength_reduce), try(lftr))
fn f43(a: ptr<u8>, n: u64, m: u32) -> u64 {
    var t: u64 = 0
    var b: u64 = (n & 4095) + u64(m >> 4)
    var i: u64 = 0
    while (i < b) {
        t += u64(a[i * 1000])
        i += 1
    }
    return t
}

@opt(try(strength_reduce), try(lftr))
fn f44(a: ptr<u8>, n: u64) -> u64 {
    var t: u64 = 0
    var c: u64 = 0
    while (c < (n >> 40)) {
        c += 1
    }
    var i: u64 = 0
    while (i < c) {
        t += u64(a[i * 24])
        i += 1
    }
    return t
}

@opt(try(strength_reduce), try(lftr))
fn f45(a: ptr<u8>, n: u32) -> u64 {
    var t: u64 = 0
    var nn: u64 = u64(n)
    var b: u64 = nn / 1000
    var i: u64 = 0
    if (!(b < 7 && n != 0)) {
        return 0
    }
    while (i < b) {
        t += u64(a[i * 65537])
        i += 1
    }
    return t
}

fn f40(a: ptr<u8>, n: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    @opt(try(strength_reduce), try(lftr))
    while (i < 100) {
        t += u64(a[i * 24])
        i += 1
    }
    return t
}

fn f41(a: ptr<u8>, n: u64) -> u64 {
    var t: u64 = 0
    @opt(try(strength_reduce), try(lftr))
    for (var i: u64 = 0; i < 100; i += 2) {
        t += u64(a[i * 24])
    }
    return t
}

@opt(try(licm), try(strength_reduce), try(lftr))
fn opt_0(n: u32, k: u32) -> u32 {
var t: u32 = 1
var i: u32 = 1
var j: u32 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
i = 0
while (i <= 11) {
if ((t & 3) == 2) {
i += 1
}
if ((t & 3) == 1) {
t ^= i * 24
}
t ^= j * 4294967291
i += 3
}
j += 1
}
return t
}
fn ref_0(n: u32, k: u32) -> u32 {
var t: u32 = 1
var i: u32 = 1
var j: u32 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
i = 0
while (i <= 11) {
if ((t & 3) == 2) {
i += 1
}
if ((t & 3) == 1) {
t ^= i * 24
}
t ^= j * 4294967291
i += 3
}
j += 1
}
return t
}

@opt(try(licm), try(strength_reduce), try(lftr))
fn opt_2(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 3
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
for (var h: u64 = 2; h < n; h += 1) {
if ((t & 3) == 2) {
h += 1
}
if ((t & 7) == 5) {
continue
}
t ^= j * 24
}
t += i
j += 1
}
return t
}
fn ref_2(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 3
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
for (var h: u64 = 2; h < n; h += 1) {
if ((t & 3) == 2) {
h += 1
}
if ((t & 7) == 5) {
continue
}
t ^= j * 24
}
t += i
j += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn opt_6(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 0
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
while (i <= n) {
t = (t ^ (18446744073709551557 * i)) + 1
if ((t & 3) == 1) {
t ^= j * 18446744073709551557
}
i += 1
}
t += i
j += 1
}
return t
}
fn ref_6(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 0
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
while (i <= n) {
t = (t ^ (18446744073709551557 * i)) + 1
if ((t & 3) == 1) {
t ^= j * 18446744073709551557
}
i += 1
}
t += i
j += 1
}
return t
}

@opt(try(licm), try(strength_reduce), try(lftr))
fn opt_8(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 1
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
for (var h: u64 = 3; h < n; h += 3) {
if ((t & 3) == 2) {
h += 1
}
if ((t & 7) == 5) {
continue
}
t = (t ^ (h * 100)) + 1
}
t += i
j += 1
}
return t
}
fn ref_8(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 1
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
for (var h: u64 = 3; h < n; h += 3) {
if ((t & 3) == 2) {
h += 1
}
if ((t & 7) == 5) {
continue
}
t = (t ^ (h * 100)) + 1
}
t += i
j += 1
}
return t
}

@opt(try(licm), try(strength_reduce), try(lftr))
fn opt_10(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 3
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
i = 0
while (i < n) {
if ((t & 3) == 2) {
i += 1
}
if ((t & 3) == 1) {
t ^= 24 * i
}
t ^= j * 24
if ((t & 63) == 5) {
break
}
t ^= 24 * i
i += 3
}
j += 1
}
return t
}
fn ref_10(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 3
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
i = 0
while (i < n) {
if ((t & 3) == 2) {
i += 1
}
if ((t & 3) == 1) {
t ^= 24 * i
}
t ^= j * 24
if ((t & 63) == 5) {
break
}
t ^= 24 * i
i += 3
}
j += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn opt_12(n: u32, k: u32) -> u32 {
var t: u32 = 1
var i: u32 = 2
var j: u32 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
i = 0
while (i < n) {
if ((t & 3) == 2) {
i += 1
}
if ((t & 3) == 1) {
t ^= j * 100
}
t ^= i * 24
i += 2
}
j += 1
}
return t
}
fn ref_12(n: u32, k: u32) -> u32 {
var t: u32 = 1
var i: u32 = 2
var j: u32 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
i = 0
while (i < n) {
if ((t & 3) == 2) {
i += 1
}
if ((t & 3) == 1) {
t ^= j * 100
}
t ^= i * 24
i += 2
}
j += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn opt_14(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 1
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
if ((t & 1) == 0) {
i = 0
}
while (i < n) {
t ^= j * k
if ((t & 63) == 5) {
break
}
if ((t & 3) == 1) {
t ^= i * 6
}
if ((t & 3) == 1) {
t ^= i * 24
}
i += 1
}
j += 1
}
return t
}
fn ref_14(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 1
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
if ((t & 1) == 0) {
i = 0
}
while (i < n) {
t ^= j * k
if ((t & 63) == 5) {
break
}
if ((t & 3) == 1) {
t ^= i * 6
}
if ((t & 3) == 1) {
t ^= i * 24
}
i += 1
}
j += 1
}
return t
}

@opt(try(licm), try(strength_reduce), try(lftr))
fn opt_18(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 0
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
if ((t & 1) == 0) {
i = 0
}
while (i < 11) {
t ^= i * 6
i += 3
}
t += i
j += 1
}
return t
}
fn ref_18(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 0
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
if ((t & 1) == 0) {
i = 0
}
while (i < 11) {
t ^= i * 6
i += 3
}
t += i
j += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn opt_20(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 3
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
for (var h: u64 = 2; h < 11; h += 1) {
t ^= j * (k + 5)
if ((t & 3) == 1) {
t ^= (k + 5) * h
}
t = (t ^ ((k + 5) * h)) + 1
if ((t & 7) == 5) {
continue
}
}
j += 1
}
return t
}
fn ref_20(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 3
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
for (var h: u64 = 2; h < 11; h += 1) {
t ^= j * (k + 5)
if ((t & 3) == 1) {
t ^= (k + 5) * h
}
t = (t ^ ((k + 5) * h)) + 1
if ((t & 7) == 5) {
continue
}
}
j += 1
}
return t
}

@opt(try(licm), try(strength_reduce), try(lftr))
fn opt_22(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 2
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
for (var h: u64 = 0; h < n; h += 1) {
if ((t & 7) == 5) {
continue
}
t = (t ^ (j * 7)) + 1
}
t += i
j += 1
}
return t
}
fn ref_22(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 2
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
for (var h: u64 = 0; h < n; h += 1) {
if ((t & 7) == 5) {
continue
}
t = (t ^ (j * 7)) + 1
}
t += i
j += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn opt_24(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 3
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
if ((t & 1) == 0) {
i = 0
}
while (i < n) {
t ^= i * k
i += 1
}
j += 1
}
return t
}
fn ref_24(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 3
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
if ((t & 1) == 0) {
i = 0
}
while (i < n) {
t ^= i * k
i += 1
}
j += 1
}
return t
}

@opt(try(licm), try(strength_reduce), try(lftr))
fn opt_32(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 0
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
i = 0
while (i < n) {
t = (t ^ (i * 6)) + 1
if ((t & 3) == 1) {
t ^= 7 * i
}
t ^= 7 * i
i += 1
}
t += i
j += 1
}
return t
}
fn ref_32(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 0
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
i = 0
while (i < n) {
t = (t ^ (i * 6)) + 1
if ((t & 3) == 1) {
t ^= 7 * i
}
t ^= 7 * i
i += 1
}
t += i
j += 1
}
return t
}

@opt(try(strength_reduce), try(lftr))
fn opt_34(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 0
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
i = 0
while (i < 11) {
if ((t & 3) == 2) {
i += 1
}
t = (t ^ (j * 100)) + 1
i += 1
}
j += 1
}
return t
}
fn ref_34(n: u64, k: u64) -> u64 {
var t: u64 = 1
var i: u64 = 0
var j: u64 = 0
if (n > 1000) {
return 0
}
while (j < 3) {
i = 0
while (i < 11) {
if ((t & 3) == 2) {
i += 1
}
t = (t ^ (j * 100)) + 1
i += 1
}
j += 1
}
return t
}
