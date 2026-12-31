// The in-memory assembler (bootstrap/elf.cl as a library, #258), used as a JIT would use it.
//
//   mem list < prog.s    the sections (bytes in hex) and relocations of prog.s, one per line
//   mem run              a function assembled in memory, placed with std.jit, patched, called
//
// The test puts this file next to bootstrap/elf.cl (import elf).
import std.io
import std.sys
import std.jit
import elf

global TEXT: [u8; 67108864]

fn a64() -> u64 for x86_64 {
    return 0
}

fn a64() -> u64 for aarch64 {
    return 1
}

fn is_run(a: ptr<u8>) -> u64 {
    if (a[0] == 'r' && a[1] == 'u' && a[2] == 'n' && a[3] == 0) {
        return 1
    }
    return 0
}

fn hex(b: u8) {
    var digits: slice<u8> = "0123456789abcdef"
    var out: [u8; 2]
    out[0] = digits[u64(b >> 4)]
    out[1] = digits[u64(b & 15)]
    print(out[0..2])
}

// x in decimal, without a newline (print_u64 adds one)
fn num(x: u64) {
    var buf: [u8; 24]
    var n: u64 = 0
    var v: u64 = x
    while (n == 0 || v > 0) {
        buf[23 - n] = u8('0' + v % 10)
        v = v / 10
        n += 1
    }
    print(buf[24 - n..24])
}

fn snum(x: u64) {
    if (x >= 0x8000000000000000) {
        print("-")
        num(0 - x)
    } else {
        num(x)
    }
}

fn list() -> i32 {
    var n: u64 = 0
    while (1) {
        var got: i64 = sys_read(0, &TEXT[n], 67108864 - n)
        if (got <= 0) {
            break
        }
        n += u64(got)
    }
    if (elfas_assemble(TEXT[0..n], a64()) != 0) {
        return 2
    }
    for (var s: u64 = 1; s <= elfas_sections(); s += 1) {
        print("S ")
        print(elfas_section_name(s))
        print(" ")
        num(elfas_nobits(s))
        print(" ")
        num(elfas_flags(s))
        print(" ")
        num(elfas_size(s))
        print(" ")
        if (elfas_nobits(s) == 0) {
            var b: ptr<u8> = elfas_bytes(s)
            for (var j: u64 = 0; j < elfas_size(s); j += 1) {
                hex(b[j])
            }
        }
        print("\n")
    }
    for (var r: u64 = 0; r < elfas_relocs(); r += 1) {
        print("R ")
        print(elfas_section_name(elfas_rel_section(r)))
        print(" ")
        num(elfas_rel_offset(r))
        print(" ")
        num(elfas_rel_type(r))
        print(" ")
        var k: u64 = elfas_rel_symbol(r)
        if (k == EL_NONE) {
            print("[")
            print(elfas_section_name(elfas_rel_target(r)))
            print("]")
        } else {
            print(elfas_symbol_name(k))
        }
        print(" ")
        snum(elfas_rel_addend(r))
        print("\n")
    }
    return 0
}

fn source() -> slice<u8> for x86_64 {
    return "    .intel_syntax noprefix\n    .text\n    .globl f\nf:\n    call g\n    add rax, rdi\n    ret\n    .globl g\ng:\n    lea rax, [rip + k]\n    mov rax, qword ptr [rax]\n    ret\n    .data\nk:\n    .quad 40\n"
}

fn source() -> slice<u8> for aarch64 {
    return "    .text\n    .globl f\nf:\n    mov x10, x30\n    mov x9, x0\n    bl g\n    add x0, x0, x9\n    mov x30, x10\n    ret\n    .globl g\ng:\n    adrp x1, k\n    ldr x0, [x1, :lo12:k]\n    ret\n    .data\n    .p2align 3\nk:\n    .quad 40\n"
}

// .text then .data in one zone; every relocation resolved against the two, then f(2) called.
// Another text assembled first: each call starts again from nothing.
fn run() -> i32 {
    var other: slice<u8> = "    .text\n    .globl f\nf:\n    ret\nzz:\n    .quad zz\n"
    if (elfas_assemble(other, a64()) != 0 || elfas_symbol("zz") == EL_NONE) {
        return 6
    }
    var text: slice<u8> = source()
    if (elfas_assemble(text, a64()) != 0) {
        return 2
    }
    var t: u64 = elfas_section(".text")
    var d: u64 = elfas_section(".data")
    var data_at: u64 = (elfas_size(t) + 4095) & (0 - 4096)
    var size: u64 = data_at + elfas_size(d)
    var zone: ?ptr<u8> = jit_alloc(size)
    if (zone == 0) {
        return 3
    }
    unsafe { var code: ptr<u8> = zone }
    var tb: ptr<u8> = elfas_bytes(t)
    for (var j: u64 = 0; j < elfas_size(t); j += 1) {
        code[j] = tb[j]
    }
    var db: ptr<u8> = elfas_bytes(d)
    for (var j2: u64 = 0; j2 < elfas_size(d); j2 += 1) {
        code[data_at + j2] = db[j2]
    }
    var base: u64 = u64(code)
    for (var r: u64 = 0; r < elfas_relocs(); r += 1) {
        var place: u64 = base + elfas_rel_offset(r)
        if (elfas_rel_section(r) == d) {
            place += data_at
        }
        var k: u64 = elfas_rel_symbol(r)
        var tsec: u64 = elfas_rel_target(r)
        var v: u64 = base + elfas_rel_addend(r)
        if (k != EL_NONE) {
            v += elfas_symbol_value(k)
        }
        if (tsec == d) {
            v += data_at
        }
        unsafe { var at: ptr<u8> = ptr<u8>(place) }
        if (elfas_patch(at, elfas_rel_type(r), place, v) != 0) {
            return 4
        }
    }
    var f: u64 = elfas_symbol("f")
    if (f == EL_NONE || elfas_symbol("zz") != EL_NONE) {
        return 7
    }
    if (jit_seal(code, size) != 0) {
        return 5
    }
    unsafe { var entry: ptr<u8> = ptr<u8>(base + elfas_symbol_value(f)) }
    num(jit_call1(entry, 2))
    print("\n")
    jit_free(code, size)
    return 0
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc > 1 && is_run(argv[1]) == 1) {
        return run()
    }
    return list()
}
