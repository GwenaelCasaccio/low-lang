"""`cpu-lang expand`: what a high-level function becomes, layer by layer (#54).

  source        the function as written
  déplié        after comptime: defer, comptime for, schedules, reductions, for over ranges and
                iterators, slices, matches on enums (parser.expand_module)
  réécrit       after the rewrites every target shares: calls and divisions out of the
                conditions, structs by value, function pointers, @inline, return tail
                (sema.front)
  bas niveau    the instructions, in cpu-lang, with the names of the variables, under the
                statement each comes from
  assembleur    the same instructions, registers allocated

A layer equal to the one before is said so, not printed again. The two middle layers are
printed by `block`, which knows every statement (reprint.py only those advise rewrites): the
text is the program as the next pass sees it, generated names included.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from cpu_lang import codegen, comptime, drops, parser, sema
from cpu_lang import syntax as s
from cpu_lang.ir import IrFunction, IrInstr, IrLabel, IrLoop, IrNode, Program

STEP = "    "


def _expects(expects: tuple[s.Expect, ...], ind: str) -> list[str]:
    return [f"{ind}@expect({e})" for e in expects]


def _profile(p: s.BranchProfile | None, ind: str) -> list[str]:
    if p is None:
        return []
    out = [f"{ind}@branch({p})"] if p.declared else []
    out += [f"{ind}@branch({e})" for e in p.expects]
    return out + ([f"{ind}// vérification de bornes : jamais prise"] if p.bounds else [])


def _if(st: s.If, ind: str) -> list[str]:
    out = [*_expects(st.expects, ind), *_profile(st.profile, ind)]
    out += [f"{ind}@cold"] if st.cold else []
    if st.refusal is not None:
        return [f'{ind}comptime assert({st.cond}, "{st.refusal}")']
    out += [f"{ind}{'comptime ' if st.comptime else ''}if ({st.cond}) {{", *block(st.then, ind + STEP)]
    orelse = st.orelse
    while orelse:
        nested = orelse[0] if len(orelse) == 1 else None
        if isinstance(nested, s.If) and nested.profile is None and not nested.expects and not nested.cold:
            out += [f"{ind}}} else if ({nested.cond}) {{", *block(nested.then, ind + STEP)]
            orelse = nested.orelse
            continue
        out += [f"{ind}}} else {{", *block(orelse, ind + STEP)]
        break
    return [*out, f"{ind}}}"]


def _loop(st: s.Loop, ind: str) -> list[str]:
    role = f"  // boucle {st.role}" if st.role else ""
    out = [*_expects(st.expects, ind)]
    out += [f"{ind}@threaded"] if st.threaded else []
    out += [f"{ind}do {{{role}", *block(st.body, ind + STEP)]
    if st.latch:
        out += [f"{ind}{STEP}// le pas (continue arrive ici) :", *block(st.latch, ind + STEP)]
    return [*out, f"{ind}}} while ({st.cond})"]


def _arm(arm: s.Arm, ind: str) -> list[str]:
    head = ", ".join(str(v) for v in arm.values) or "else"
    return [f"{ind}{head} => {{", *block(arm.body, ind + STEP), f"{ind}}}"]


def render(st: s.Stmt, ind: str = "") -> list[str]:
    """The lines of any statement, at indentation ind."""
    match st:
        case s.If():
            return _if(st, ind)
        case s.Loop():
            return _loop(st, ind)
        case s.While(cond=cond, body=body, expects=expects, vectorize=vectorize, threaded=threaded):
            attrs = ["@vectorize"] * vectorize + ["@threaded"] * threaded
            return [
                *_expects(expects, ind),
                *(f"{ind}{a}" for a in attrs),
                f"{ind}while ({cond}) {{",
                *block(body, ind + STEP),
                f"{ind}}}",
            ]
        case s.For(init=init, cond=cond, step=step, body=body, expects=expects):
            head = f"{ind}for ({_one(init)}; {cond}; {_one(step)}) {{"
            return [*_expects(expects, ind), head, *block(body, ind + STEP), f"{ind}}}"]
        case s.ForEach(body=body, expects=expects, source=source):
            head = f"for {source}" if source is not None else str(st)
            return [*_expects(expects, ind), f"{ind}{head} {{", *block(body, ind + STEP), f"{ind}}}"]
        case s.ComptimeFor(var=var, lo=lo, hi=hi, body=body):
            over = f"{var} in {lo}..{hi}" + (f" step {st.step}" if st.step != s.Imm(1) else "")
            if st.items:
                rows = [str(r[0]) if not st.others else f"({', '.join(map(str, r))})" for r in st.items]
                names = f"({', '.join((var, *st.others))})" if st.others else var
                over = f"{names} in [{', '.join(rows)}]"
            return [f"{ind}comptime for {over} {{", *block(body, ind + STEP), f"{ind}}}"]
        case s.ComptimeLet(name=name, value=value, kind=kind):
            return [f"{ind}comptime {name}{f': {kind}' if kind else ''} = {value}"]
        case s.Reduction(expects=expects):
            return [*_expects(expects, ind), f"{ind}{st}"]
        case s.Match(value=value, arms=arms, enum=enum):
            note = f"  // {enum}" if enum else ""
            return [f"{ind}match ({value}) {{{note}", *(x for a in arms for x in _arm(a, ind + STEP)), f"{ind}}}"]
        case s.Label(name=name):
            return [f"{ind}{name}:"]
        case s.Break():
            return [f"{ind}break"]
        case s.Continue():
            return [f"{ind}continue"]
        case s.Assert(value=value):
            return [f"{ind}assert({value})"]
        case s.Goto(value=value, labels=labels, table=table):
            return [f"{ind}goto ({value}) {table if table else '[' + ', '.join(labels) + ']'}"]
        case s.LabelTable(name=name, labels=labels):
            return [f"{ind}labels {name} = [{', '.join(labels)}]"]
        case s.Vectorized(x86=x86):
            return [f"{ind}// @vectorize (ligne {st.line}), version AVX2 :", *block(x86, ind)]
        case s.OverflowMode(mode=mode) | s.BoundsMode(mode=mode):
            what = "overflow" if isinstance(st, s.OverflowMode) else "bounds"
            return [f"{ind}// fin de {what}(...)" if mode == "end" else f"{ind}// {what}({mode}) : à partir d'ici"]
        case s.OptMode(passes=passes):
            return [f"{ind}// {st} : à partir d'ici" if passes else f"{ind}// fin de opt(...)"]
        case s.Defer(body=body):
            return [f"{ind}defer {{", *block(body, ind + STEP), f"{ind}}}"]
        case s.Instr(profile=profile):
            return [*_profile(profile, ind), f"{ind}{st}"]
        case _:  # VarDecl, Assign, CallStmt, Return
            return [f"{ind}{st}"]


def _one(st: s.Stmt) -> str:
    """The init or the step of a for(;;), on one line."""
    return "; ".join(line.strip() for line in render(st))


def block(body: tuple[s.Stmt, ...], ind: str) -> list[str]:
    return [line for st in body for line in render(st, ind)]


def function(f: s.Function) -> list[str]:
    """A function printed whole: its attributes, its head, its body."""
    out = [f"@same_as({f.same_as})"] if f.same_as else []
    if f.data or f.contents:
        out.append(f"@data({', '.join([*(f'{k} = {v}' for k, v in f.data), *(f'{k} = {v}' for k, v in f.contents)])})")
    out += ["@inline"] * f.inline + _expects(f.expects, "")
    out += [f"@hot({', '.join(f.hot)})"] if f.hot else []
    params = ", ".join(f"{p.name}: {p.kind}" + (f" in {p.pin}" if p.pin else "") for p in f.params)
    ret = f" -> {f.ret}" if f.ret else ""
    return [*out, f"fn {f.name}({params}){ret} {{", *block(f.body, STEP), "}"]


def passes(program: Program) -> list[str]:
    """The report of @opt(...): each pass in the order it ran, then the statements of its scope."""
    out: list[str] = []
    for k, a in enumerate(program.applied, 1):
        effect = a.effect.removeprefix(a.what.removeprefix("require(").removesuffix(")") + " : ")
        if a.what == "opt_budget":
            out += [f"// {k}. @opt_budget, ligne {a.line} : {a.effect}", ""]
            continue
        out.append(f"// {k}. {a.function}, ligne {a.line} : {a.what} : {effect if a.done else 'essayée, ' + effect}")
        if a.proof:
            out.append(f"//    {a.proof}")
        if a.done and a.what.startswith("require("):  # it changes nothing
            out.append("")
        elif a.done:
            out += [*block(a.after, STEP), ""]
        else:
            back = "la portée revient au code écrit" if a.what.startswith("require(") else "le code ne change pas"
            out += [f"//    {back}", ""]
    if out:
        out.append(f"// passes : {1000 * sum(a.seconds for a in program.applied):.0f} ms")
    return out or ["// aucun @opt(...)"]


def _source(lines: list[str], f: s.Function) -> list[str]:
    """Lines of the file from its first attribute to its closing brace (in column 0)."""
    start = f.line - 1
    while start > 0 and lines[start - 1].startswith("@"):
        start -= 1
    end = f.line - 1
    while end < len(lines) and lines[end].rstrip() != "}":
        end += 1
    return lines[start : end + 1]


def _low(nodes: list[IrNode], out: list[tuple[str, str]]) -> None:
    """(cpu-lang instruction, assembler) of each instruction, labels and statements between."""
    origin: tuple[str | None, int] | None = None
    for n in nodes:
        if isinstance(n, IrLoop):
            out.append((f"{n.label}:", f"{n.label}:"))
            _low(n.body, out)
            origin = None
        elif isinstance(n, IrLabel):
            out.append((f"{n.name}:", f"{n.name}:"))
            origin = None
        elif isinstance(n, IrInstr):
            if n.origin is not None and (n.origin, n.line) != origin:
                out.append((f"    // {n.line}: {n.origin}", f"    # {n.line}: {n.origin}"))
            origin = (n.origin, n.line)
            out.append((f"    {n.source}", f"    {codegen.instr_text(n)}"))


@dataclasses.dataclass(frozen=True)
class Layer:
    name: str
    lines: list[str]
    same: bool  # as the layer before: not printed again


class Expansion:
    """A file, parsed, expanded, rewritten and compiled once (x86-64): the layers of each of its
    functions."""

    def __init__(self, path: Path) -> None:
        self.lines = path.read_text().splitlines()
        raw = parser.parse("\n".join(self.lines), expand=False, base=path.parent)
        self.written = {f.name: f for f in raw.functions if f.module is None}
        deduced = drops.derive(raw).impls[len(raw.impls) :]  # impl Drop deduced by drops.py (#660)
        self.deduced = {f"{i.type}__{f.name}": (i.type, f) for i in deduced for f in i.functions}
        expanded = parser.expand_module(raw)
        self.unrolled = {f.name: f for f in expanded.functions}
        rewritten, _ = sema.front(comptime.select_isa(expanded, neon=False))
        self.rewritten = {f.name: f for f in rewritten.functions}
        self.program, self.diagnostics = sema.analyze(expanded, keep=frozenset(self.unrolled))

    def names(self) -> list[str]:
        """The functions of the file (not those it imports), schedules included."""
        return [f.name for f in self.program.functions if f.module is None]

    def layers(self, name: str) -> list[Layer]:
        written = self.written.get(name)
        if name not in self.unrolled:
            raise KeyError(name)
        if written is not None:
            source = _source(self.lines, written)
        elif name in self.deduced:
            kind, f = self.deduced[name]
            source = [f"// impl Drop for {kind} : déduit de la struct (drops.py)", *function(f)]
        else:
            source = [f"// {name} : un schedule, sans texte"]
        steps = [Layer("source", source, False)]
        before = function(written) if written is not None else []  # the source, printed like the others
        for title, lines in (("déplié", function(self.unrolled[name])), ("réécrit", function(self.rewritten[name]))):
            steps.append(Layer(title, lines, lines == before))
            before = lines
        pairs: list[tuple[str, str]] = []
        if isinstance(ir := self.program.function(name), IrFunction):
            _low(ir.body, pairs)
        steps.append(Layer("bas niveau", [low for low, _ in pairs], False))
        steps.append(Layer("assembleur", [asm for _, asm in pairs], False))
        return steps
