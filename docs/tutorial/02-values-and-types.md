# 2. Values and types

cpu-lang has the scalar types of C, with fixed sizes and no implicit narrowing. This chapter
covers them, then what each one costs: where a value lives, which instruction reads it,
and when the compiler refuses to guess what you meant.

## Integer types

| type | size | signed |
|---|---|---|
| `u8`, `u16`, `u32`, `u64` | 1, 2, 4, 8 bytes | no |
| `i8`, `i16`, `i32`, `i64` | 1, 2, 4, 8 bytes | yes |
| `bool` | 1 byte | holds 0 or 1 |

```cl
fn widths() -> u64 {
    var a: u8 = 200
    var b: u16 = 60000
    var c: u32 = 4000000000
    var d: u64 = 0xFFFFFFFF
    var e: i8 = -100
    var g: i32 = -2000000000
    var h: i64 = -1
    return u64(a) + u64(b) + u64(c) + d
}

fn neg(x: i64) -> i64 {
    return 0 - x
}

test "integer types" {
    assert(widths() == 8295027495)
    assert(neg(5) == -5)
}
```

Integer literals are decimal (`1000`) or hexadecimal (`0xFF`). There is no `_` separator, and
there is no unary minus on an expression: write `0 - x` (a negative literal like `-1` is
fine).

In a register, a narrow value is always kept **extended to 64 bits**: with zeros for `u8`,
`u16`, `u32` and `bool`, with the sign for `i8`, `i16`, `i32`. The assembly shows each
extension. An addition of two `u8` and one of two `u32`:

```cl
fn add8(a: u8, b: u8) -> u8 {
    return a + b
}

fn add32(a: u32, b: u32) -> u32 {
    return a + b
}

test "narrow additions wrap" {
    assert(add8(200, 100) == 44)
    assert(add32(4000000000, 300000000) == 5032704)
}
```

```text
add8:
    # 1: 'a: u8' : bits hauts indéfinis à l'appel (System V), étendu à 64 bits
    movzx edi, dil                               # 1: movzx a, a
    # 1: 'b: u8' : bits hauts indéfinis à l'appel (System V), étendu à 64 bits
    movzx esi, sil                               # 1: movzx b, b
    # 2: return a + b
    mov eax, edi                                 # 2: mov rax, a
    add eax, esi                                 # 2: add rax, b
    movzx eax, al                                # 2: movzx rax, rax
    ret                                          # 2: ret
add32:
    # 5: 'a: u32' : bits hauts indéfinis à l'appel (System V), étendu à 64 bits
    mov edi, edi                                 # 5: mov a, a
    # 5: 'b: u32' : bits hauts indéfinis à l'appel (System V), étendu à 64 bits
    mov esi, esi                                 # 5: mov b, b
    # 6: return a + b
    mov eax, edi                                 # 6: mov rax, a
    add eax, esi                                 # 6: add rax, b
    ret                                          # 6: ret
```

The comment explains the first two instructions: System V leaves the high bits of a narrow
argument undefined, so the function extends it on entry. After the addition, a `u8` needs a
`movzx` to bring the result back to 8 bits. A `u32` does not: writing `eax` already clears
the high half of `rax`. So 32-bit arithmetic is free, and 8-bit and 16-bit arithmetic costs one
instruction per operation.

## Floats

`f32` and `f64` are IEEE single and double precision. A scalar float lives in lane 0 of an
`xmm` register (`vaddss`, `vmulsd`). Float literals have a point or an exponent: `1.5`,
`1e22`, `1.5e-3`. `1e3` is a float, `1000` is an integer.

```cl
const SCALE: f64 = 0.5

fn half(x: f64) -> f64 {
    return x * SCALE
}

fn mean(x: f32, y: f32) -> f32 {
    return (x + y) * 0.5
}

fn hyp(x: f64, y: f64) -> f64 {
    return sqrt(x * x + y * y)
}

test "floats" {
    assert(half(3.0) == 1.5)
    assert(mean(1.0, 2.0) == 1.5)
    assert(hyp(3.0, 4.0) == 5.0)
}
```

```text
half:
    # 4: return x * SCALE
    vmulsd xmm0, xmm0, qword ptr [rip + SCALE]   # 4: vmulsd x, x, qword [SCALE]
    ret                                          # 4: ret
mean:
    # 8: return (x + y) * 0.5
    vaddss xmm2, xmm0, xmm1                      # 8: vaddss xmm2, x, y
    vmulss xmm2, xmm2, dword ptr [rip + .LC0]    # 8: vmulss xmm2, xmm2, dword [.LC0]
    vmovaps xmm0, xmm2                           # 8: vmovaps x, xmm2
    ret                                          # 8: ret
```

x86 has no float immediates, so `0.5` is a constant in `.rodata` (`.LC0`), read by the
instruction: one more load, from L1. The literal takes the type of the expression around it.
In `mean`, `0.5` is an `f32` (C would compute in `double`). `x = 0.0` reads nothing: it
becomes `vxorps`. `sqrt`, `floor`, `ceil`, `round`, `trunc` and `fma` are one instruction each.

## Booleans and characters

A comparison gives a `bool`: `var b: bool = x < y` is `cmp` + `setb`. There are no `true` and
`false` keywords: a `bool` is 0 or 1.

A character literal is the byte that encodes it (ASCII): `'0'` is 48. It is an ordinary
integer, accepted anywhere an integer is. Escapes: `\n \r \t \0 \\ \' \"` and `\xHH`.

```cl
fn is_less(x: u64, y: u64) -> bool {
    var b: bool = x < y
    return b
}

fn is_digit(c: u8) -> bool {
    var r: bool = 0
    if (c >= '0' && c <= '9') { r = 1 }
    return r
}

test "bool and chars" {
    assert(is_less(1, 2))
    assert(is_less(2, 1) == 0)
    assert(is_digit('7'))
    assert(is_digit('x') == 0)
}
```

In the assembly, `c >= '0'` is `cmp rdi, 48`. The processor compares a number, and the
assembly says which one.

## Constants, globals, strings

```cl
const N = 8
const MASK = (1 << 20) - 1
const DIGITS: [u8; 4] = ['0', '1', '2', '3']
const MSG = "hello"

global calls: u64 = 0
global table: [u32; N]

fn strlen(s: ptr<u8>) -> u64 {
    var n: u64 = 0
    while (s[n] != 0) { n += 1 }
    return n
}

fn count() -> u64 {
    calls += 1
    return calls
}

test "constants and globals" {
    assert(MASK == 1048575)
    assert(DIGITS[2] == '2')
    assert(strlen(MSG) == 5)
    assert(count() == 1)
    assert(count() == 2)
    table[N - 1] = 7
    assert(table[7] == 7)
}
```

Each kind of data lives somewhere different, and the assembly shows it:

- **`const N = 8`** is replaced by its value everywhere. It takes no memory and can size an
  array (`[u32; N]`). Its value is a constant expression folded at compile time.
- **`const DIGITS: [u8; 4] = [...]`** and **`const MSG = "hello"`** go into `.rodata`. A string
  ends with a 0 byte, as in C, so `MSG` can be passed as a `ptr<u8>`. Writing to a constant is
  an error.
- **`global calls: u64 = 0`** goes into `.data` (or `.bss` when it is zero). It is read and
  written in place: `calls += 1` is `add qword ptr [rip + calls], 1`, a memory access each time.
  A scalar global is `u64`, `i64`, `f32` or `f64`. Globals are exported, so C code can see them.
- **`var buf: [u64; 16]`** inside a function is an array on the stack. [Chapter 5](05-memory.md)
  covers memory in detail.

A string literal can also be passed directly where a `slice<u8>` is expected, as `print("...")`
did in chapter 1.

`cpu-lang layout` shows where the globals of this file end up, to the byte:

```text
│   section   décalage   nom      type       octets   aligné sur   lignes      │
│  ───────────────────────────────────────────────────────────────────────     │
│   .rodata          0   DIGITS   [u8; 4]         4            1        1      │
│   .rodata          4   MSG      [u8; 6]         6            1        1      │
│   .bss             0   calls    u64             8            8        1      │
│   .bss            32   table    [u32; 8]       32           32        1      │
```

The columns are: section, offset, name, type, bytes, alignment, and the number of 64-byte
cache lines touched. `MSG` takes 6 bytes: five letters and the final 0. `table` is
aligned on 32 bytes.

## Conversions

Conversions are written as calls: `u64(x)`, `u8(x)`, `i32(x)`, `f32(i)`, `i64(f)`.

- **Widening is free.** `u64(x)` of a `u8` costs nothing: the register already holds the
  extended value.
- **Narrowing must be written.** Assigning a `u64` to a `u32` is an error. `u32(x)` says that
  you mean it.
- **Integer to float:** `f32(i)` is `vxorps` then `vcvtsi2ss`. Without the `vxorps`, the
  conversion would wait for the old value of the register, because it keeps its upper lanes.
  The compiler adds it for you. A `u64` of 2^63 or more converts wrong (the conversion is signed).
- **Float to integer:** `i64(f)` is `vcvttsd2si`, which truncates toward zero, as in C.

```cl-error
fn wide(x: u64) -> u32 {
    var y: u32 = x
    return y
}
```

```text
erreur: 'x' est u64, plus large que u32 : conversion explicite u32(x)
```

("`x` is u64, wider than u32: explicit conversion u32(x)".)

```cl
fn to_f(i: u64) -> f32 {
    return f32(i)
}

fn to_i(f: f64) -> i64 {
    return i64(f)
}

fn low(x: u64) -> u32 {
    return u32(x)
}

test "conversions" {
    assert(to_f(3) == 3.0)
    assert(to_i(-2.7) == -2)
    assert(low(0x100000005) == 5)
}
```

```text
to_f:
    # 2: return f32(i)
    vxorps xmm0, xmm0, xmm0                      # 2: vxorps xmm0, xmm0, xmm0
    vcvtsi2ss xmm0, xmm0, rdi                    # 2: vcvtsi2ss xmm0, xmm0, i
    ret                                          # 2: ret
to_i:
    # 6: return i64(f)
    vcvttsd2si rax, xmm0                         # 6: vcvttsd2si rax, f
    ret                                          # 6: ret
```

## The narrow-integer rule

What is `(x + y) >> 1` when `x` and `y` are `u8` and both equal 200? If the sum is cut to
8 bits first (400 becomes 144), the answer is 72. If it is not, the answer is 200. C answers
200 by promoting to `int`. Other languages answer 72. cpu-lang does not pick: **an
intermediate overflow of a narrow integer that can change the result is a compile error.**

```cl-error
fn avg(x: u8, y: u8) -> u8 {
    return (x + y) >> 1
}
```

```text
erreur: x + y peut déborder d'un u8, et >> lit les bits perdus : écris u8(x + y) pour les
perdre, ou calcule en u64 (u64(x)) pour les garder
```

("x + y can overflow a u8, and >> reads the lost bits: write u8(x + y) to lose them, or compute
in u64 (u64(x)) to keep them.") You say which one you want:

```cl
fn avg_wrap(x: u8, y: u8) -> u8 {
    return u8(x + y) >> 1
}

fn avg_wide(x: u8, y: u8) -> u8 {
    return u8((u64(x) + u64(y)) >> 1)
}

fn sum_wide(x: u8, y: u8) -> u64 {
    var s: u64 = x + y
    return s
}

fn digit_value(c: u8) -> u64 {
    return u64(c) - '0'
}

test "the narrow-integer rule" {
    assert(avg_wrap(200, 200) == 72)
    assert(avg_wide(200, 200) == 200)
    assert(sum_wide(200, 200) == 400)
    assert(digit_value('7') == 7)
}
```

The rule covers `+`, `-`, `*` and `<<` on a type narrower than 64 bits, when the result is then
read by `>>`, `/`, `%`, `min`, `max`, a comparison, or a conversion to a wider type. It does
*not* apply when:

- the expression is stored in a wider type: `var s: u64 = x + y` computes in 64 bits;
- the compiler can prove that the value fits: `((x & 15) + 1) >> 1` is accepted.

`digit_value` shows a common case. `u64(c - '0')` is refused, because `c - '0'` could wrap
below zero in 8 bits and the conversion to `u64` would read the wrapped bits. `u64(c) - '0'`
subtracts in 64 bits.

The rule is the same on both targets: a program that compiles on one means the same on
the other.

## Integer division

`a / b` and `a % b` follow C (signed division truncates toward zero). A division is **written
alone in an assignment**: `q = a / b`, `var r: u64 = a % b`. On x86, `div` reads `rdx:rax` and
writes the quotient to `rax` and the remainder to `rdx`. Keeping the division on its own
line lets the allocator keep these two registers free there.

```cl-error
fn tenth(x: u64) -> u64 {
    return x / 10
}
```

```text
erreur: 'x / 10': une division entière s'écrit seule, q = a / b (div lit rdx:rax et écrit rax, rdx)
```

```cl
fn tenth(x: u64) -> u64 {
    var q: u64 = x / 10
    return q
}

fn mod8(x: u64) -> u64 {
    var r: u64 = x % 8
    return r
}

fn sdiv(x: i64, y: i64) -> i64 {
    var q: i64 = x / y
    return q
}

test "division" {
    assert(tenth(12345) == 1234)
    assert(mod8(13) == 5)
    assert(sdiv(-7, 2) == -3)
}
```

Each one compiles differently:

```text
tenth:
    # 2: q = x / 10
    mov rax, 14757395258967641293                # 2: mov rax, 14757395258967641293
    mul rdi                                      # 2: mul x
    shr rdx, 3                                   # 2: shr rdx, 3
mod8:
    # 7: r = x % 8
    mov rcx, rdi                                 # 7: mov r, x
    and rcx, 7                                   # 7: and r, 7
sdiv:
    # 12: q = x / y
    mov rax, rdi                                 # 12: mov rax, x
    cqo                                          # 12: cqo
    idiv rsi                                     # 12: idiv y
```

- By a constant, there is never a `div`. A power of two is a `shr` or an `and`. Another constant
  is a multiplication by a "magic" inverse, as gcc does (`0xCCCCCCCCCCCCCCCD` is the inverse
  of 10).
- By a variable, it is `div` / `idiv`. The divider is not pipelined: on Golden Cove a
  `div r64` takes 15 cycles of latency, and a new one can start every 10 cycles. A loop that
  divides by a parameter pays that on every iteration. If the divisor does not change,
  multiply by its inverse instead.
- On aarch64: `umulh` + `lsr` by a constant, `udiv` / `sdiv` by a variable, and the remainder
  with `msub`.

## Overflow

`+`, `-` and `*` **wrap** modulo 2^n, like the machine. No check is added unless you ask for
one. There are two ways to ask.

**Ask for the flag.** `add_overflow`, `sub_overflow` and `mul_overflow` return the wrapped
result and a `bool`, read from the flags that the instruction sets anyway. Whether it is a
signed or unsigned check depends on the type of the result.

```cl
fn saturate_add(a: u64, b: u64) -> u64 {
    var (r: u64, o: bool) = add_overflow(a, b)
    if (o) { return 0xFFFFFFFFFFFFFFFF }
    return r
}

fn mul_overflows(a: i64, b: i64) -> bool {
    var (r: i64, o: bool) = mul_overflow(a, b)
    return o
}

fn borrow8(a: u8, b: u8) -> bool {
    var (r: u8, o: bool) = sub_overflow(a, b)
    return o
}

test "overflow flags" {
    assert(saturate_add(5, 6) == 11)
    assert(saturate_add(0xFFFFFFFFFFFFFFFF, 2) == 0xFFFFFFFFFFFFFFFF)
    assert(mul_overflows(3, 4) == 0)
    assert(mul_overflows(0x4000000000000000, 4))
    assert(borrow8(1, 2))
}
```

When the `bool` is tested right away, it never goes through a register. The jump reads the
carry flag directly:

```text
saturate_add:
    # 2: r, o = add_overflow(a, b)
    mov rax, rdi                                 # 2: mov r, a
    add rax, rsi                                 # 2: add r, b
    jae .Lsaturate_add_endif0                    # 3: jae <si non (o != 0)>
```

On 8 and 16 bits, the machine flags say nothing at that width. The operation is done on 64
bits, cut to the type, and compared. On aarch64, a plain `add` does not set the flags (`adds`
does), and no multiplication does: the overflow of a product is computed from its high half.

**Check everything.** `@overflow(check)` before a function (or an `overflow(check) { ... }`
block) follows each integer `+`, `-` and `*` with a jump to a trap, `ud2`:

```cl
@overflow(check)
fn total(a: u64, b: u64) -> u64 {
    return a + b
}

test "checked addition" {
    assert(total(2, 3) == 5)
}
```

```text
total:
    # 3: return a + b
    mov rax, rdi                                 # 3: mov rax, a
    add rax, rsi                                 # 3: add rax, b
    jc .Ltotal_overflow                          # 3: jc <débordement>
    ret                                          # 3: ret
.Ltotal_overflow:
    # 1: débordement : arrêt du programme (SIGILL)
    ud2                                          # 1: ud2
```

The trap stops the program with SIGILL. Add a test that calls
`total(0xFFFFFFFFFFFFFFFF, 1)` to this file (`checked.cl`), and `cpu-lang test` names the
cause:

```text
✔ checked addition  (checked.cl:6)
✘ total stops on overflow  (checked.cl:10)  signal 4 (débordement, overflow(check) : ud2)
1/2 tests réussis
```

The jump is never taken and always predicted, but it is one more uop, and the simulator
counts it. `cpu-lang sim --overflow-check` (also `test`, `build`, `asm`) compiles the whole
file as if every function had `@overflow(check)`, so you can compare both costs.
`overflow(wrap) { ... }` brings back wrapping inside a checked function.

## Bit operations

The operators are those of C: `& | ^ << >>`. `>>` is a logical shift on unsigned types and an
arithmetic shift (`sar`) on signed ones. There is no `~`: write `x ^ 0xFFFFFFFFFFFFFFFF`.

```cl
fn rot7(x: u64) -> u64 {
    return (x << 7) | (x >> 57)
}

fn lowest_bit(x: u64) -> u64 {
    return x & (0 - x)
}

fn second_byte(x: u64) -> u64 {
    return (x >> 8) & 255
}

fn halve(x: i64) -> i64 {
    return x >> 1
}

fn bits(x: u64) -> u64 {
    return popcount(x)
}

fn high(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    return h
}

test "bits" {
    assert(rot7(1) == 128)
    assert(lowest_bit(12) == 4)
    assert(second_byte(0x1234) == 0x12)
    assert(halve(-8) == -4)
    assert(bits(0xFF) == 8)
    assert(high(0x8000000000000000, 4) == 2)
}
```

The compiler recognizes some patterns and uses one instruction for them:

```text
rot7:
    rorx rax, rdi, 57                            # 2: rorx rax, x, 57
second_byte:
    rorx rax, rdi, 8                             # 10: rorx rax, x, 8
    movzx eax, al                                # 10: movzx rax, rax
bits:
    popcnt rax, rdi                              # 18: popcnt rax, x
high:
    mov rax, rdi                                 # 22: mov rax, a
    mul rsi                                      # 22: mul b
    mov rcx, rdx                                 # 22: mov h, rdx
```

- A hand-written rotation `(x << k) | (x >> (64 - k))` on a `u32` or `u64` becomes `rorx`, a
  rotation into another register that does not touch the flags.
- A bit field `(x >> k) & m`, with `m = 2^n - 1`, becomes `rorx` + `movzx` (on aarch64, one
  `ubfx`).
- **`popcount(x)`** counts the bits set in a 32 or 64-bit integer: `popcnt` on x86. The
  Neoverse N2 has no scalar popcount, so it goes through a vector register (`fmov`, `cnt`,
  `addv`, `fmov`). For a `u8`, write `popcount(u64(x))`.
- **`mulhi(a, b)`** is the high 64 bits of the 128-bit product of two `u64`. Like a division,
  it uses `rax` and `rdx`, so it is written alone in an assignment. Fast hashes use it.

The module `std.int` adds the rest, generic over the integer type: `clz`, `ctz`, `rotl`,
`rotr`, `bswap`, `bit_reverse`, and the checked, saturating and wrapping operations.

```cl
import std.int

fn leading(x: u64) -> u64 {
    return clz(u64, x)
}

fn trailing(x: u32) -> u64 {
    return ctz(u32, x)
}

fn swap(x: u32) -> u32 {
    return bswap(u32, x)
}

test "std.int" {
    assert(leading(1) == 63)
    assert(trailing(8) == 3)
    assert(swap(0x11223344) == 0x44332211)
}
```

`clz` and `ctz` return a `u64` whatever `T` is. They compile to `lzcnt` and `tzcnt` (`clz`,
and `rbit` + `clz` on aarch64). Generics like `clz(u64, x)` are covered in
[chapter 9](09-compile-time.md).

Next: [3. Control flow](03-control-flow.md)
