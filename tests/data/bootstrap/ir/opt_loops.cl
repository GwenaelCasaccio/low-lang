// @opt(if_convert), @opt(fuse), @opt(fission) (optloops.py) : les cas de tests/test_opt_loops.py,
// chaque passe sous try, et un tiers de ses boucles au hasard.

@opt(try(if_convert))
fn fc0(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (a[i] > m) {
m = a[i]
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc1(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (x > m) {
m = a[i]
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc2(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (x > m) {
m = y / x
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc3(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (x > m) {
a[i] = 1
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc4(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (x > m) {
break
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc5(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (x > m && y > m) {
m = x
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc6(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
@cold
if (x > m) {
m = x
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc8(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
m += x
i += 1
}
return m
}

@opt(try(if_convert))
fn fc9(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (a[i] > a[i]) {
m = a[i]
} else {
m += 3
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc10(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (x < 5) {
var q: u64 = x * 2
m = q + y
y = m
} else {
m = min(m, x)
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc11(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (m == 7) {
m ^= i
if (i > 2) {
m += 1
}
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc12(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (i > 12297829382473034410) {
m = 1
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc13(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (x > m) {
m /= x
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc14(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (x != 0) {
m = u64(u32(x))
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc15(n: u64, x: f64) -> f64 {
var m: f64 = 0
var i: u64 = 0
while (i < n) {
if (x > m) {
m = x
}
i += 1
}
return m
}

@overflow(check)
@opt(try(if_convert))
fn fc16(a: ptr<u64>, n: u64, x: u64, y: u64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (x > m) {
m = x + y
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc17(n: u64, x: f64) -> u64 {
var m: u64 = 0
var i: u64 = 0
while (i < n) {
if (x > 0.5) {
m = 1
}
i += 1
}
return m
}

@opt(try(if_convert))
fn fc18(a: u64, b: u64, x: f64, s: i16) -> u64 {
    var c: i16 = s
    if (a > b) {
        var t: u64 = a
        a = b
        b = t + a
    } else {
        if (a == 3) {
            a += 1
            b = a * 2
        }
        b += a
    }
    if (x > 0.5) {
        c += 30000
    } else {
        c -= 1
    }
    if (c < 0) {
        a = 12297829382473034410
    }
    return a * 1000 + b * 10 + select(c == s, 1, 0)
}

fn fc19(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
b[i] = a[i] * 2
}
for (i = 0; i < n; i += 1) {
t += b[i]
}
for (i = 0; i < n; i += 1) {
u ^= a[i]
}
}
return t + u
}

fn fc20(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
b[i] = a[i] * 2
}
for (i = 0; i < n; i += 1) {
t += b[i]
}
for (i = 0; i < n; i += 1) {
u ^= a[i]
}
}
return t + u
}

fn fc21(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += a[i]
}
for (i = 0; i < n; i += 1) {
u += t
}
}
return t + u
}

fn fc22(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += a[i]
}
for (i = 0; i < n; i += 1) {
u += t
}
}
return t + u
}

fn fc23(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
b[i] = a[i]
}
for (i = 0; i < n; i += 1) {
t += b[i + 1]
}
}
return t + u
}

fn fc24(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
b[i] = a[i]
}
for (i = 0; i < n; i += 1) {
t += b[i + 1]
}
}
return t + u
}

fn fc25(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
b[i] = a[i]
}
for (i = 0; i < n; i += 1) {
t += b[k]
}
}
return t + u
}

fn fc26(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
b[i] = a[i]
}
for (i = 0; i < n; i += 1) {
t += b[k]
}
}
return t + u
}

fn fc27(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += a[i]
}
}
return t + u
}

fn fc28(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += a[i]
}
}
return t + u
}

fn fc29(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += a[i]
}
for (i = 0; i < n; i += 1) {
if (a[i] > 3) {
break
}
}
}
return t + u
}

fn fc30(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += a[i]
}
for (i = 0; i < n; i += 1) {
if (a[i] > 3) {
break
}
}
}
return t + u
}

fn fc31(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += a[i]
}
for (i = 0; i < n; i += 1) {
u += k / 3
}
}
return t + u
}

fn fc32(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += a[i]
}
for (i = 0; i < n; i += 1) {
u += k / 3
}
}
return t + u
}

fn fc33(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += a[i]
}
for (i = 0; i < n; i += 1) {
n -= 1
}
}
return t + u
}

fn fc34(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += a[i]
}
for (i = 0; i < n; i += 1) {
n -= 1
}
}
return t + u
}

fn fc35(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
b[i] = 1
}
for (i = 0; i < n; i += 1) {
t += a[i]
}
}
return t + u
}

fn fc36(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
b[i] = 1
}
for (i = 0; i < n; i += 1) {
t += a[i]
}
}
return t + u
}

fn fc37(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fission)) {
for (i = 0; i < n; i += 1) {
t += a[i]
b[i] = k
var v: u64 = a[i]
t ^= v
u += k
}
}
return t + u
}

fn fc38(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fission)) {
for (i = 0; i < n; i += 1) {
t += a[i]
b[i] = k
var v: u64 = a[i]
t ^= v
u += k
}
}
return t + u
}

fn fc39(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fission)) {
for (i = 0; i < n; i += 1) {
t += a[i]
u += t
}
}
return t + u
}

fn fc40(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fission)) {
for (i = 0; i < n; i += 1) {
t += a[i]
u += t
}
}
return t + u
}

fn fc41(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fission)) {
for (i = 0; i < n; i += 1) {
b[i] = k
t += b[i]
}
}
return t + u
}

fn fc42(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fission)) {
for (i = 0; i < n; i += 1) {
b[i] = k
t += b[i]
}
}
return t + u
}

fn fc43(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fission)) {
for (i = 0; i < n; i += 1) {
t += 1
}
for (i = 0; i < n; i += 1) {
u += 1
}
}
return t + u
}

fn fc44(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fission)) {
for (i = 0; i < n; i += 1) {
t += 1
}
for (i = 0; i < n; i += 1) {
u += 1
}
}
return t + u
}

fn fc45(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
var v: u64 = a[i]
t += v
}
for (i = 0; i < n; i += 1) {
var v: u64 = b[i]
u += v
}
}
return t + u
}

fn fc46(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
var v: u64 = a[i]
t += v
}
for (i = 0; i < n; i += 1) {
var v: u64 = b[i]
u += v
}
}
return t + u
}

fn f2(x: u64) -> u64 {
    return x
}
fn fc47(a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += f2(i)
}
for (i = 0; i < n; i += 1) {
u += 1
}
}
return t + u
}

fn fc48(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 0
var u: u64 = 0
var i: u64 = 0
opt(try(fuse)) {
for (i = 0; i < n; i += 1) {
t += f2(i)
}
for (i = 0; i < n; i += 1) {
u += 1
}
}
return t + u
}

fn fc49(a: ptr<u64>, n: u64) -> u64 {
    var t: u64 = 0
    opt(try(fuse)) {
        var i: u64 = 0
        while (i < n) {
            t += a[i]
            i += 1
        }
        var j: u64 = 0
        var u: u64 = 0
        while (j < n) {
            u ^= a[j]
            j += 1
        }
    }
    return t + j
}

fn fill(m: ptr<u64>) {
    var i: u64 = 0
    while (i < 32) {
        m[i] = i * 11 + 5
        i += 1
    }
}
fn total(m: ptr<u64>) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i < 32) {
        t = t * 33 + m[i]
        i += 1
    }
    return t
}
fn f_1(a: ptr<u64>, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
v = i * 3 + u
t = i * 3 + k
b[i] += u * 3 + c[k]
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_1(a: ptr<u64>, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
v = i * 3 + u
t = i * 3 + k
b[i] += u * 3 + c[k]
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_4(a: ptr<u64> noalias, b: ptr<u64> noalias, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
v = c[i] * 3 + v
u ^= v * 3 + c[i]
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_4(a: ptr<u64> noalias, b: ptr<u64> noalias, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
v = c[i] * 3 + v
u ^= v * 3 + c[i]
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_7(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
if (k > k) {
a[i] ^= a[i] * 3 + k
}
if (c[i] > i) {
a[i] ^= b[i + 1] * 3 + t
}
u = v * 3 + u
v = b[i] * 3 + v
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_7(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
if (k > k) {
a[i] ^= a[i] * 3 + k
}
if (c[i] > i) {
a[i] ^= b[i + 1] * 3 + t
}
u = v * 3 + u
v = b[i] * 3 + v
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_10(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fuse)) {
i = 1
while (i < n) {
b[k] ^= v * 3 + i
c[i] ^= b[i] * 3 + b[i + 1]
i += 1
}
j = 1
while (j < n) {
b[j + 1] += c[j + 1] * 3 + b[2]
j += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_10(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
b[k] ^= v * 3 + i
c[i] ^= b[i] * 3 + b[i + 1]
i += 1
}
j = 1
while (j < n) {
b[j + 1] += c[j + 1] * 3 + b[2]
j += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_13(a: ptr<u64>, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
c[i] = k * 3 + b[i]
c[i] = b[k] * 3 + k
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_13(a: ptr<u64>, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
c[i] = k * 3 + b[i]
c[i] = b[k] * 3 + k
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_16(a: ptr<u64> noalias, b: ptr<u64> noalias, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
c[k] ^= b[i] * 3 + k
a[2] += c[k] * 3 + t
t ^= k * 3 + u
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_16(a: ptr<u64> noalias, b: ptr<u64> noalias, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
c[k] ^= b[i] * 3 + k
a[2] += c[k] * 3 + t
t ^= k * 3 + u
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_19(a: ptr<u64>, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fuse)) {
i = 1
while (i < n) {
b[i + 1] ^= u * 3 + k
t += c[i] * 3 + i
i += 1
}
i = 1
while (i < n) {
t = i * 3 + a[i]
u ^= i * 3 + b[i]
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_19(a: ptr<u64>, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
b[i + 1] ^= u * 3 + k
t += c[i] * 3 + i
i += 1
}
i = 1
while (i < n) {
t = i * 3 + a[i]
u ^= i * 3 + b[i]
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_22(a: ptr<u64> noalias, b: ptr<u64> noalias, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fuse)) {
i = 1
while (i < n) {
v = a[i] * 3 + c[k]
i += 1
}
i = 1
while (i < n) {
if (t > b[k]) {
u = k * 3 + u
}
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_22(a: ptr<u64> noalias, b: ptr<u64> noalias, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
v = a[i] * 3 + c[k]
i += 1
}
i = 1
while (i < n) {
if (t > b[k]) {
u = k * 3 + u
}
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_25(a: ptr<u64>, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
t = b[i + 1] * 3 + k
t ^= b[i + 1] * 3 + b[i]
c[i] += c[i] * 3 + a[2]
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_25(a: ptr<u64>, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
t = b[i + 1] * 3 + k
t ^= b[i + 1] * 3 + b[i]
c[i] += c[i] * 3 + a[2]
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_28(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
if (k > k) {
c[i] = k * 3 + a[i]
}
a[k] = v * 3 + a[i + 1]
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_28(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
if (k > k) {
c[i] = k * 3 + a[i]
}
a[k] = v * 3 + a[i + 1]
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_31(a: ptr<u64> noalias, b: ptr<u64> noalias, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
a[i + 1] = c[i] * 3 + b[i + 1]
t += k * 3 + k
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_31(a: ptr<u64> noalias, b: ptr<u64> noalias, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
a[i + 1] = c[i] * 3 + b[i + 1]
t += k * 3 + k
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_34(a: ptr<u64>, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fuse)) {
i = 1
while (i < n) {
if (a[i] > v) {
u += a[i + 1] * 3 + k
}
b[i] = k * 3 + c[i]
i += 1
}
j = 1
while (j < n) {
c[k] += a[j + 1] * 3 + k
j += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_34(a: ptr<u64>, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
if (a[i] > v) {
u += a[i + 1] * 3 + k
}
b[i] = k * 3 + c[i]
i += 1
}
j = 1
while (j < n) {
c[k] += a[j + 1] * 3 + k
j += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_37(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fuse)) {
i = 1
while (i < n) {
c[i] ^= i * 3 + b[i]
i += 1
}
j = 1
while (j < n) {
u ^= k * 3 + a[j + 1]
b[j] = b[j] * 3 + c[j]
j += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_37(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
c[i] ^= i * 3 + b[i]
i += 1
}
j = 1
while (j < n) {
u ^= k * 3 + a[j + 1]
b[j] = b[j] * 3 + c[j]
j += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_40(a: ptr<u64>, b: ptr<u64> noalias, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
t += a[i + 1] * 3 + i
v = k * 3 + u
t ^= i * 3 + a[i]
t ^= i * 3 + k
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_40(a: ptr<u64>, b: ptr<u64> noalias, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
t += a[i + 1] * 3 + i
v = k * 3 + u
t ^= i * 3 + a[i]
t ^= i * 3 + k
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_43(a: ptr<u64>, b: ptr<u64> noalias, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
if (a[2] > k) {
t ^= k * 3 + i
}
if (c[k] > u) {
c[i] += a[i] * 3 + k
}
if (u > k) {
v = a[2] * 3 + k
}
if (a[2] > u) {
a[i] ^= c[i] * 3 + c[i + 1]
}
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_43(a: ptr<u64>, b: ptr<u64> noalias, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
if (a[2] > k) {
t ^= k * 3 + i
}
if (c[k] > u) {
c[i] += a[i] * 3 + k
}
if (u > k) {
v = a[2] * 3 + k
}
if (a[2] > u) {
a[i] ^= c[i] * 3 + c[i + 1]
}
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_46(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fuse)) {
i = 1
while (i < n) {
c[i + 1] = a[2] * 3 + a[i + 1]
i += 1
}
j = 1
while (j < n) {
if (i > b[j]) {
u = b[k] * 3 + u
}
t = a[j] * 3 + k
j += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_46(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
c[i + 1] = a[2] * 3 + a[i + 1]
i += 1
}
j = 1
while (j < n) {
if (i > b[j]) {
u = b[k] * 3 + u
}
t = a[j] * 3 + k
j += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_49(a: ptr<u64> noalias, b: ptr<u64> noalias, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
t = k * 3 + v
a[k] += u * 3 + i
c[i] ^= c[i + 1] * 3 + i
if (i > i) {
v += k * 3 + a[i]
}
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_49(a: ptr<u64> noalias, b: ptr<u64> noalias, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
t = k * 3 + v
a[k] += u * 3 + i
c[i] ^= c[i + 1] * 3 + i
if (i > i) {
v += k * 3 + a[i]
}
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_52(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fuse)) {
i = 1
while (i < n) {
if (i > b[i]) {
b[i] += a[i] * 3 + c[i]
}
v ^= k * 3 + b[i]
i += 1
}
j = 1
while (j < n) {
v ^= k * 3 + b[j]
a[j] += k * 3 + c[2]
j += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_52(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64> noalias, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
if (i > b[i]) {
b[i] += a[i] * 3 + c[i]
}
v ^= k * 3 + b[i]
i += 1
}
j = 1
while (j < n) {
v ^= k * 3 + b[j]
a[j] += k * 3 + c[2]
j += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_55(a: ptr<u64>, b: ptr<u64> noalias, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fission)) {
i = 1
while (i < n) {
c[i] += i * 3 + i
v = i * 3 + k
i += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_55(a: ptr<u64>, b: ptr<u64> noalias, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
c[i] += i * 3 + i
v = i * 3 + k
i += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}

fn f_58(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
opt(try(fuse)) {
i = 1
while (i < n) {
u += k * 3 + a[i]
i += 1
}
j = 1
while (j < n) {
if (a[j] > a[j]) {
c[j] ^= u * 3 + a[j + 1]
}
v ^= t * 3 + b[j]
j += 1
}
}
return t * 7 + u * 5 + v * 3 + i + j
}
fn g_58(a: ptr<u64> noalias, b: ptr<u64>, c: ptr<u64>, n: u64, k: u64) -> u64 {
var t: u64 = 1
var u: u64 = 2
var v: u64 = 3
var i: u64 = 0
var j: u64 = 0
i = 1
while (i < n) {
u += k * 3 + a[i]
i += 1
}
j = 1
while (j < n) {
if (a[j] > a[j]) {
c[j] ^= u * 3 + a[j + 1]
}
v ^= t * 3 + b[j]
j += 1
}
return t * 7 + u * 5 + v * 3 + i + j
}
