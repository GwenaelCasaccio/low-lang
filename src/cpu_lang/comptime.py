"""Compile-time expansion: `comptime` constants and `comptime for` blocks.

Runs on the syntax tree, before semantic analysis: what follows (checks, allocation,
simulation, report) sees the unrolled code, with the line of each copied statement.
  comptime U = 4                 a constant for the rest of the block
  comptime for k in 0..U { }     the block copied for k = 0 .. U-1
  acc#k                          the name acc0, acc1...
  k, U in an operand             a constant; k*32 in an address: a displacement
  2 * U + 1                      folded to a constant
"""

from __future__ import annotations

import dataclasses

from cpu_lang import syntax as s

MAX_COPIES = 256

_FOLD = {
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "&": lambda a, b: a & b,
    "|": lambda a, b: a | b,
    "^": lambda a, b: a ^ b,
    "<<": lambda a, b: a << b,
    ">>": lambda a, b: a >> b,
}


class ComptimeError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


type Env = dict[str, int]


def parameters(f: s.Function) -> dict[str, int]:
    """The leading `comptime` constants of a function: what a schedule can change."""
    out: dict[str, int] = {}
    for st in f.body:
        if not isinstance(st, s.ComptimeLet):
            break
        out[st.name] = st.value
    return out


def expand(module: s.Module) -> s.Module:
    """Expand every function, then add one function per schedule."""
    functions = [dataclasses.replace(f, body=_block(f.body, {}, None, _params(f))) for f in module.functions]
    by_name = {f.name: f for f in module.functions}
    for sc in module.schedules:
        f = by_name.get(sc.function)
        if f is None:
            raise ComptimeError(f"schedule {sc.name}: fonction inconnue '{sc.function}'", sc.line)
        if sc.name in by_name or any(g.name == sc.name for g in functions):
            raise ComptimeError(f"schedule {sc.name}: ce nom est déjà pris", sc.line)
        params = parameters(f)
        unknown = [k for k, _ in sc.args if k not in params]
        if unknown:
            known = ", ".join(params) or "aucun"
            raise ComptimeError(
                f"schedule {sc.name}: '{unknown[0]}' n'est pas une constante comptime en tête de {f.name} "
                f"(paramètres: {known})",
                sc.line,
            )
        body = _block(f.body, {}, dict(sc.args), _params(f))
        if sc.expects:
            body = _replace_expects(body, sc.expects)
        functions.append(dataclasses.replace(f, name=sc.name, body=body))
    return dataclasses.replace(module, functions=functions, schedules=[])


def _replace_expects(stmts: tuple[s.Stmt, ...], expects: tuple[s.Expect, ...]) -> tuple[s.Stmt, ...]:
    """The contracts of a schedule replace those of the innermost loops."""
    out: list[s.Stmt] = []
    for st in stmts:
        if isinstance(st, s.Loop):
            inner = any(isinstance(x, s.Loop) for x in st.body)
            body = _replace_expects(st.body, expects)
            out.append(dataclasses.replace(st, body=body, expects=st.expects if inner else expects))
        else:
            out.append(st)
    return tuple(out)


def _name(name: str, env: Env, line: int) -> str:
    if "#" not in name:
        return name
    base, var = name.split("#", 1)
    if var not in env:
        raise ComptimeError(f"'{name}': '{var}' n'est pas une constante comptime", line)
    return f"{base}{env[var]}"


def _operand(op: s.Operand, env: Env, line: int) -> s.Operand:
    match op:
        case s.Name(ident) if ident in env:
            return s.Imm(env[ident])
        case s.Name(ident):
            return s.Name(_name(ident, env, line))
        case s.Mem(terms, size):
            out: list[s.MemTerm] = []
            for t in terms:
                if t.name is not None and t.name in env:
                    if env[t.name] * t.scale or len(terms) == 1:  # no `+ 0` in the text
                        out.append(s.MemTerm(None, disp=env[t.name] * t.scale))
                elif t.name is not None:
                    out.append(dataclasses.replace(t, name=_name(t.name, env, line)))
                else:
                    out.append(t)
            return s.Mem(tuple(out), size)
    return op


def _expr(e: s.Expr, env: Env, line: int) -> s.Expr:
    if isinstance(e, s.Index):
        return s.Index(_name(e.base, env, line), _expr(e.index, env, line))
    if isinstance(e, s.Call):
        return s.Call(e.fn, _expr(e.arg, env, line))
    if isinstance(e, s.BinOp):
        lhs, rhs = _expr(e.lhs, env, line), _expr(e.rhs, env, line)
        if isinstance(lhs, s.Imm) and isinstance(rhs, s.Imm):
            return s.Imm(_FOLD[e.op](lhs.value, rhs.value))
        return s.BinOp(e.op, lhs, rhs)
    return _operand(e, env, line)


def _cond(c: s.Cond, env: Env) -> s.Cond:
    return dataclasses.replace(c, lhs=_operand(c.lhs, env, c.line), rhs=_operand(c.rhs, env, c.line))


def _bound(b: int | str, env: Env, line: int) -> int:
    if isinstance(b, int):
        return b
    if b not in env:
        raise ComptimeError(f"'{b}' n'est pas une constante comptime", line)
    return env[b]


def _block(
    stmts: tuple[s.Stmt, ...], outer: Env, overrides: Env | None = None, decls: dict[str, str] | None = None
) -> tuple[s.Stmt, ...]:
    """`overrides`: values given by a schedule to the leading comptime constants.
    `decls`: variables declared so far (name -> type or register), shared by nested blocks."""
    env = dict(outer)
    decls = {} if decls is None else decls
    out: list[s.Stmt] = []

    def block(body: tuple[s.Stmt, ...], scope: Env) -> tuple[s.Stmt, ...]:
        return _block(body, scope, None, decls)

    for st in stmts:
        match st:
            case s.Reduction():
                out.extend(block(reduction(st, env, decls), env))
            case s.ComptimeLet(name, value, line):
                if name in env:
                    raise ComptimeError(f"constante comptime '{name}' déjà définie", line)
                env[name] = overrides.get(name, value) if overrides else value
            case s.ComptimeFor(var, lo, hi, body, line):
                start, stop = _bound(lo, env, line), _bound(hi, env, line)
                if var in env:
                    raise ComptimeError(f"'{var}' masque une constante comptime", line)
                if stop - start > MAX_COPIES:
                    raise ComptimeError(f"comptime for: {stop - start} copies (au plus {MAX_COPIES})", line)
                for value in range(start, stop):
                    out.extend(block(body, env | {var: value}))
            case s.VarDecl(name=name, line=line, init=init):
                new_init = _expr(init, env, line) if init is not None else None
                out.append(dataclasses.replace(st, name=_name(name, env, line), init=new_init))
                decls[_name(name, env, line)] = st.kind
            case s.Instr(operands=ops, line=line):
                out.append(dataclasses.replace(st, operands=tuple(_operand(o, env, line) for o in ops)))
            case s.Assign(target, op, value, line):
                new_target = _expr(target, env, line)
                if isinstance(new_target, s.Imm):
                    raise ComptimeError(f"on ne peut pas affecter la constante comptime '{target}'", line)
                assert isinstance(new_target, (s.Name, s.Mem, s.Index))
                out.append(s.Assign(new_target, op, _expr(value, env, line), line))
            case s.Label(name, line):
                out.append(s.Label(_name(name, env, line), line))
            case s.Loop():
                out.append(dataclasses.replace(st, body=block(st.body, env), cond=_cond(st.cond, env)))
            case s.If():
                out.append(
                    dataclasses.replace(
                        st, cond=_cond(st.cond, env), then=block(st.then, env), orelse=block(st.orelse, env)
                    )
                )
    return tuple(out)


def _params(f: s.Function) -> dict[str, str]:
    return {p.name: p.kind for p in f.params}


# --- declarative reductions --------------------------------------------------------------

REDUCTION_OPTIONS = {"unroll", "tail"}
TAILS = ("scalar", "none")


def _shift(e: s.Expr, var: str, offset: int) -> s.Expr:
    """e with `var` replaced by `var + offset` (in an address: a displacement)."""
    if not offset:
        return e
    match e:
        case s.Name(ident) if ident == var:
            return s.BinOp("+", e, s.Imm(offset))
        case s.Mem(terms, size):
            extra = [s.MemTerm(None, disp=offset * t.scale) for t in terms if t.name == var]
            return s.Mem((*terms, *extra), size)
        case s.BinOp(op, lhs, rhs):
            return s.BinOp(op, _shift(lhs, var, offset), _shift(rhs, var, offset))
        case s.Index(base, index):
            return s.Index(base, _shift(index, var, offset))
    return e


def _unroll(r: s.Reduction, env: Env) -> int:
    unroll = dict(r.options).get("unroll", 1)
    if isinstance(unroll, str):
        if unroll not in env:
            raise ComptimeError(f"{r.kind}: '{unroll}' n'est pas une constante comptime", r.line)
        unroll = env[unroll]
    if not 1 <= unroll <= 32:
        raise ComptimeError(f"{r.kind}: unroll = {unroll} (entre 1 et 32)", r.line)
    return unroll


def reduction(r: s.Reduction, env: Env, decls: dict[str, str]) -> tuple[s.Stmt, ...]:
    """The statements of a reduction: index, accumulators, loops, combination.

    `i` counts elements. The result's type decides the shape:
      f32 / f64 (scalar): vector accumulators s.0 .. s.(U-1) (f32x8 / f64x4: 256 bits), combined
                          as a tree, then reduced across lanes (hsum, hmax, hmin) into s;
      f32x8 ...  (vector): s holds one partial result per lane (no horizontal step, no tail);
      u64 / i64          : accumulators s, s.1 .. s.(U-1) (sum only).
    `unroll` is the number of independent accumulators (separate dependency chains). With
    `tail = scalar` (default when the result is not a vector) the main loop is guarded and runs
    while a whole step remains; the remaining elements go through a scalar loop, one by one.

    sum starts from 0. max and min have no neutral element that is a plain constant (-inf would
    need a load): they start from the first element, copied into every lane (splat), which counts
    it twice, harmlessly. Hypothesis: at least one element (at least one step without a tail)."""
    from cpu_lang.exprs import TYPE_NAMES, type_of  # noqa: PLC0415  (exprs imports sema-level modules)

    line, what = r.line, r.kind
    for key, _ in r.options:
        if key not in REDUCTION_OPTIONS:
            raise ComptimeError(f"{what}: option inconnue '{key}' ({', '.join(sorted(REDUCTION_OPTIONS))})", line)
    unroll = _unroll(r, env)
    kind = decls.get(r.target)
    t = type_of(kind or "")
    if t is None or t.pointee is not None or t.name == "ptr":
        raise ComptimeError(f"{what}: '{r.target}' doit être déclarée avant, avec un type ({TYPE_NAMES})", line)
    if r.var in decls:
        raise ComptimeError(f"{what}: l'indice '{r.var}' est déjà une variable", line)
    vector = t.elem is not None and not t.scalar
    if what != "sum" and t.elem not in ("f32", "f64"):
        floats = "f32, f64, f32x8..."
        raise ComptimeError(f"{what}: résultat flottant seulement ({floats}), '{r.target}' est {t.name}", line)
    tail = str(dict(r.options).get("tail", "none" if vector else "scalar"))
    if tail not in TAILS:
        raise ComptimeError(f"{what}: tail = {tail} ({' ou '.join(TAILS)})", line)
    if vector and tail == "scalar":
        raise ComptimeError(
            f"{what}: pas de reste scalaire quand le résultat est un vecteur ({t.name}) : "
            f"déclare '{r.target}' en {t.elem} (résultat complet) ou garde tail = none",
            line,
        )
    lo, hi = _operand(r.lo, env, line), _operand(r.hi, env, line)
    if t.scalar:
        acc_type = "f32x8" if t.elem == "f32" else "f64x4"
        lanes = 8 if t.elem == "f32" else 4
        accs = [f"{r.target}.{k}" for k in range(unroll)]
    else:
        acc_type = t.name
        lanes = t.bits // (64 if t.elem == "f64" else 32) if vector else 1
        accs = [r.target] + [f"{r.target}.{k}" for k in range(1, unroll)]
    op = "+" if what == "sum" else what
    step = lanes * unroll
    i = s.Name(r.var)
    target = s.Name(r.target)

    out: list[s.Stmt] = [s.VarDecl(r.var, "u64", line, init=lo)]
    extra = accs if t.scalar else accs[1:]  # a scalar result is written by the horizontal step
    if what == "sum":
        if not t.scalar:
            out.append(s.Assign(target, "", s.Imm(0), line))
        out.extend(s.VarDecl(a, acc_type, line, init=s.Imm(0)) for a in extra)
    else:  # first element, in every lane
        out.append(s.Assign(target, "", r.body, line))
        first: s.Expr = s.Call("splat", target) if t.scalar else target
        for k, a in enumerate(extra):  # the next ones are register copies (move elimination: no uop)
            out.append(s.VarDecl(a, acc_type, line, init=first if k == 0 else s.Name(extra[0])))
    body: list[s.Stmt] = [s.Assign(s.Name(a), op, _shift(r.body, r.var, k * lanes), line) for k, a in enumerate(accs)]
    body.append(s.Assign(i, "+", s.Imm(step), line))
    if tail == "none":  # hypothesis: hi - lo is a non-zero multiple of the step
        out.append(s.Loop(tuple(body), s.Cond(i, "<", hi, line), r.expects, line, what, step))
    else:
        if not isinstance(lo, s.Imm) or isinstance(hi, s.Imm):
            raise ComptimeError(f"{what}: avec un reste, le début doit être une constante et la fin une variable", line)
        last = f"{r.var}.last"
        out.append(s.VarDecl(last, "u64", line, init=s.BinOp("-", hi, s.Imm(step))))  # used only if hi >= step
        main = s.Loop(tuple(body), s.Cond(i, "<=", s.Name(last), line), r.expects, line, f"{what}, principale", step)
        out.append(s.If(s.Cond(hi, ">=", s.Imm(lo.value + step), line), (main,), (), None, line))
    width = 1  # combine the accumulators as a tree: log2(unroll) dependent operations
    while width < unroll:
        out.extend(
            s.Assign(s.Name(accs[k]), op, s.Name(accs[k + width]), line)
            for k in range(0, unroll, 2 * width)
            if k + width < unroll
        )
        width *= 2
    if t.scalar:
        out.append(s.Assign(target, "", s.Call(f"h{what}", s.Name(accs[0])), line))
    if tail == "scalar" and step > 1:
        rest = (s.Assign(target, op, r.body, line), s.Assign(i, "+", s.Imm(1), line))
        out.append(
            s.If(
                s.Cond(i, "<", hi, line),
                (s.Loop(rest, s.Cond(i, "<", hi, line), (), line, f"{what}, reste", 1),),
                (),
                None,
                line,
            )
        )
    return tuple(out)
