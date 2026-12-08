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
    functions = [dataclasses.replace(f, body=_block(f.body, {})) for f in module.functions]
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
        body = _block(f.body, {}, dict(sc.args))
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


def _block(stmts: tuple[s.Stmt, ...], outer: Env, overrides: Env | None = None) -> tuple[s.Stmt, ...]:
    """`overrides`: values given by a schedule to the leading comptime constants."""
    env = dict(outer)
    out: list[s.Stmt] = []
    for st in stmts:
        match st:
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
                    out.extend(_block(body, env | {var: value}))
            case s.VarDecl(name=name, line=line, init=init):
                new_init = _expr(init, env, line) if init is not None else None
                out.append(dataclasses.replace(st, name=_name(name, env, line), init=new_init))
            case s.Instr(operands=ops, line=line):
                out.append(dataclasses.replace(st, operands=tuple(_operand(o, env, line) for o in ops)))
            case s.Assign(target, op, value, line):
                new_target = _operand(target, env, line)
                if isinstance(new_target, s.Imm):
                    raise ComptimeError(f"on ne peut pas affecter la constante comptime '{target}'", line)
                out.append(s.Assign(new_target, op, _expr(value, env, line), line))
            case s.Label(name, line):
                out.append(s.Label(_name(name, env, line), line))
            case s.Loop():
                out.append(dataclasses.replace(st, body=_block(st.body, env), cond=_cond(st.cond, env)))
            case s.If():
                out.append(
                    dataclasses.replace(
                        st, cond=_cond(st.cond, env), then=_block(st.then, env), orelse=_block(st.orelse, env)
                    )
                )
    return tuple(out)
