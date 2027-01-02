// bootstrap/sim_dump.cl : les résultats du simulateur en texte canonique, comme
// `python -m cpu_lang.simdump` (#947, étape 3), octet pour octet.
//
// Un outil (préfixe sim_) : hors du sous-ensemble gelé, compilé par ir.cl.
//   sim_dump --uops FICHIER.ir --lib LIB    l'abaissement de chaque boucle en uops, par cœur (P1)
// Ce que l'outil ne sait pas encore faire est refusé (code 3), jamais écrit autrement.

import std.alloc
import std.json
import std.args
import std.array
import std.file
import std.io
import std.sys
import irarena
import irschema
import irread
import irwrite
import isa
import isatab
import uacost
import uarch
import uarchjson
import uarchtab
import sim_lower

struct SdLoop {
    hs: Vec<u64>        // les instructions de la boucle (IrLoop.instrs), des handles de l'arène
    targets: Vec<u64>   // targets[i] = 1 : un label (IrLoop.labels) désigne l'instruction i, i > 0
    pending: u64        // un label vient d'être vu : il désigne la prochaine instruction
    c_label: u64
}

fn sd_quoted(w: ptr<Writer>, s: slice<u8>) {
    write_byte(w, '"')
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (s[i] < 32 || s[i] == 127) {
            sl_refuse("un caractère de contrôle dans un texte")
        }
        if (s[i] == '\\' || s[i] == '"') {
            write_byte(w, '\\')
        }
        write_byte(w, s[i])
    }
    write_byte(w, '"')
}

fn sd_bool(w: ptr<Writer>, b: u64) {
    if (b != 0) {
        write_str(w, "True")
    } else {
        write_str(w, "False")
    }
}

fn sd_ports(w: ptr<Writer>, mask: u64) {
    write_byte(w, '{')
    var first: bool = 1
    for (var b: u64 = 0; b < 64; b += 1) {
        if ((mask >> b) & 1 != 0) {
            if (!first) {
                write_byte(w, ' ')
            }
            write_u64(w, b)
            first = 0
        }
    }
    write_byte(w, '}')
}

// Une liste de textes internés : ["a" "b"]
fn sd_names(w: ptr<Writer>, s: ptr<SlCtx>, xs: ptr<u64>, n: u64) {
    write_byte(w, '[')
    for (var i: u64 = 0; i < n; i += 1) {
        if (i > 0) {
            write_byte(w, ' ')
        }
        unsafe { var k: u64 = xs[i] }
        var t: slice<u8> = sl_name(s, k)
        sd_quoted(w, t)
    }
    write_byte(w, ']')
}

fn sd_kind(w: ptr<Writer>, k: u64) {
    if (k == SL_LOAD) {
        write_str(w, "load")
    } else if (k == SL_EXEC) {
        write_str(w, "exec")
    } else if (k == SL_STA) {
        write_str(w, "sta")
    } else if (k == SL_STD) {
        write_str(w, "std")
    } else {
        write_str(w, "elim")
    }
}

// simdump.uop_text
fn sd_uop(w: ptr<Writer>, s: ptr<SlCtx>, u: ptr<SlUop>) {
    write_str(w, "U ")
    sd_kind(w, u[0].kind)
    write_str(w, " ports=")
    sd_ports(w, u[0].ports)
    write_str(w, " latency=")
    write_u64(w, u[0].latency)
    write_str(w, " srcs=")
    sd_names(w, s, &u[0].srcs[0], u[0].nsrcs)
    write_str(w, " uops=[")
    for (var i: u64 = 0; i < u[0].nusrcs; i += 1) {
        if (i > 0) {
            write_byte(w, ' ')
        }
        write_u64(w, u[0].usrcs[i])
    }
    write_str(w, "] writes=")
    sd_names(w, s, &u[0].writes[0], u[0].nwrites)
    write_str(w, " secondary=")
    sd_bool(w, u[0].secondary)
    write_str(w, " busy=")
    write_u64(w, u[0].busy)
    write_str(w, " serial=")
    write_u64(w, u[0].serial)
    write_str(w, " late={")
    if (u[0].late_reg != SL_NONE) {
        var t: slice<u8> = sl_name(s, u[0].late_reg)
        sd_quoted(w, t)
        write_str(w, ": ")
        write_u64(w, u[0].late_n)
    }
    write_str(w, "} after=")
    if (u[0].after == SL_RENAMED) {
        sd_quoted(w, "renamed store")
    } else {
        var a: slice<u8> = sl_name(s, u[0].after)
        sd_quoted(w, a)
    }
    write_str(w, " folded=")
    sd_bool(w, u[0].folded)
    write_byte(w, '\n')
}

// simdump.lowered_lines : le corps abaissé dans s.out
fn sd_body(w: ptr<Writer>, s: ptr<SlCtx>) {
    var d: ptr<SlInstr> = s[0].out.data
    var ud: ptr<SlUop> = s[0].uops.data
    for (var i: u64 = 0; i < s[0].out.len; i += 1) {
        unsafe { var li: ptr<SlInstr> = &d[i] }
        write_str(w, "L [")
        for (var k: u64 = 0; k < li[0].count; k += 1) {
            if (k > 0) {
                write_byte(w, ' ')
            }
            write_u64(w, li[0].first + k)
        }
        write_str(w, "] fused=")
        write_u64(w, li[0].fused)
        write_str(w, " modeled=")
        sd_bool(w, li[0].modeled)
        write_str(w, " measured=")
        sd_bool(w, li[0].measured)
        write_str(w, " renamed=")
        sd_bool(w, li[0].renamed)
        write_byte(w, '\n')
        for (var k: u64 = 0; k < li[0].nnotes; k += 1) {
            write_str(w, "N ")
            var t: slice<u8> = sl_name(s, li[0].notes[k])
            sd_quoted(w, t)
            write_byte(w, '\n')
        }
        for (var k: u64 = 0; k < li[0].nuops; k += 1) {
            unsafe { var u: ptr<SlUop> = &ud[li[0].uop0 + k] }
            sd_uop(w, s, u)
        }
    }
}

// IrLoop.instrs et IrLoop.labels : les instructions de la liste de nœuds l, aplaties
fn sd_flatten(c: ptr<UcCtx>, n: ptr<IrNodes>, h: ptr<Heap>, lp: ptr<SdLoop>, l: u64) {
    for (var k: u64 = 0; k < xn_aux(n, l); k += 1) {
        var x: u64 = xn_word(n, l, 1 + k)
        if (xn_kind(n, x) != VK_OBJ) {
            sl_refuse("un nœud de boucle inconnu")
        }
        var cls: u64 = xn_aux(n, x)
        if (cls == c[0].c_instr) {
            vec_push_or_exit(u64, &lp[0].hs, h, x)
            vec_push_or_exit(u64, &lp[0].targets, h, lp[0].pending)
            lp[0].pending = 0
        } else if (cls == c[0].c_loop || cls == lp[0].c_label) {
            sd_target(lp, h)
            if (cls == c[0].c_loop) {
                sd_flatten(c, n, h, lp, xw_get(n, x, "body"))
            }
        } else {
            sl_refuse("un nœud de boucle inconnu")
        }
    }
}

// Un label désigne l'instruction qui suit (la prochaine poussée), sauf la première
fn sd_target(lp: ptr<SdLoop>, h: ptr<Heap>) {
    if (lp[0].hs.len > 0) {
        lp[0].pending = 1
    }
}

// Les boucles de la liste de nœuds l, dans l'ordre d'IrFunction.loops (une boucle, puis celles
// de son corps) ; k : le rang de la prochaine
fn sd_loops(w: ptr<Writer>, s: ptr<SlCtx>, cores: ptr<Vec<u64>>, lp: ptr<SdLoop>, l: u64, k: u64) -> u64 {
    var c: ptr<UcCtx> = s[0].c
    var n: ptr<IrNodes> = s[0].n
    var m: ptr<UaModel> = c[0].m
    var at: u64 = k
    for (var j: u64 = 0; j < xn_aux(n, l); j += 1) {
        var x: u64 = xn_word(n, l, 1 + j)
        if (xn_kind(n, x) == VK_OBJ && xn_aux(n, x) == c[0].c_loop) {
            lp[0].hs.len = 0
            lp[0].targets.len = 0
            lp[0].pending = 0
            var body: u64 = xw_get(n, x, "body")
            sd_flatten(c, n, s[0].h, lp, body)
            var label: slice<u8> = xn_text(n, xw_get(n, x, "label"))
            var d: ptr<ptr<Uarch>> = m[0].uarchs.data
            for (var i: u64 = 0; i < cores[0].len; i += 1) {
                var cd: ptr<u64> = cores[0].data
                unsafe { var u: ptr<Uarch> = d[cd[i]] }
                write_str(w, "(IrLoop ")
                write_u64(w, at)
                write_byte(w, ' ')
                sd_quoted(w, label)
                write_byte(w, ' ')
                write_str(w, ua_bytes(m, u[0].key))
                write_str(w, ")\n")
                sl_body(s, u, lp[0].hs.data, lp[0].targets.data, lp[0].hs.len)
                sd_body(w, s)
            }
            at = sd_loops(w, s, cores, lp, body, at + 1)
        }
    }
    return at
}

fn sd_uops(w: ptr<Writer>, m: ptr<UaModel>, lib: slice<u8>, file: ptr<u8>) {
    var (src: ptr<u8>, len: i64) = file_map(file)
    if (len < 0) {
        eprint("simdump : lecture impossible\n")
        sys_exit_group(2)
    }
    var n: ptr<IrNodes> = alloc_or_exit(IrNodes, m[0].h, 1)
    xn_init(n)
    xr_schema(n)
    var (prog: u64, version: u64) = xr_program(n, slice(src, u64(len)))
    var t: IsaTab
    is_init(&t, m[0].h)
    isa_tables(&t)
    var c: UcCtx
    uc_init(&c, m, &t, n, lib)
    var s: ptr<SlCtx> = alloc_or_exit(SlCtx, m[0].h, 1)
    sl_init(s, &c, n)
    var lp: SdLoop
    vec_init(u64, &lp.hs)
    vec_init(u64, &lp.targets)
    lp.c_label = xr_class(n, "IrLabel")
    var target: slice<u8> = xn_text(n, xw_get(n, prog, "target"))
    var cores: Vec<u64>
    vec_init(u64, &cores)
    var d: ptr<ptr<Uarch>> = m[0].uarchs.data
    for (var i: u64 = 0; i < m[0].uarchs.len; i += 1) {
        unsafe { var u: ptr<Uarch> = d[i] }
        var arch: slice<u8> = ua_bytes(m, u[0].isa)
        if (uc_same(arch, target)) {
            vec_push_or_exit(u64, &cores, m[0].h, i)
        }
    }
    write_str(w, "cpu-lang-sim-uops 1\n")
    var fns: u64 = xw_get(n, prog, "functions")
    for (var i: u64 = 0; i < xn_aux(n, fns); i += 1) {
        var f: u64 = xn_word(n, fns, 1 + i)
        write_str(w, "(IrFunction ")
        var name: slice<u8> = xn_text(n, xw_get(n, f, "name"))
        sd_quoted(w, name)
        write_str(w, ")\n")
        sd_loops(w, s, &cores, &lp, xw_get(n, f, "body"), 0)
    }
}

fn sd_usage() -> i32 {
    eprint("simdump : --uops FICHIER.ir --lib LIB\n")
    return 2
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var a: Args
    args_init(&a, u64(argc), argv)
    var file: slice<u8> = ""
    var has_file: bool = 0
    var has_lib: bool = 0
    var lib: slice<u8> = ""
    var k: u64 = args_next(&a)
    while (k != ARG_END) {
        if (k == ARG_POS) {
            return sd_usage()
        } else if (args_is(&a, "uops")) {
            if (!args_value(&a)) {
                return sd_usage()
            }
            file = a.value
            has_file = 1
        } else if (args_is(&a, "lib")) {
            if (!args_value(&a)) {
                return sd_usage()
            }
            lib = a.value
            has_lib = 1
        } else {
            return sd_usage()
        }
        k = args_next(&a)
    }
    if (!has_file || !has_lib) {
        return sd_usage()
    }
    var h: Heap
    if (heap_init(&h, 1 << 30) == 0) {
        ua_no_memory()
    }
    var m: UaModel
    ua_init(&m, &h)
    uarch_tables(&m)
    var out: [u8; 65536]
    var w: Writer
    writer_init(&w, 1, out[..])
    sd_uops(&w, &m, lib, file.ptr)
    if (writer_flush(&w) == 0) {
        eprint("simdump : écriture impossible\n")
        return 4
    }
    return 0
}
