"""`@opt(extract)`: the forms the solver chooses, where the source asks for them (#682).

    @opt(extract)
    while (i < n) { x = x * 3 + 1 ... }

Each integer computation of the scope, an assignment or a declaration whose value is arithmetic
(+ - * & | ^ << >>, names, constants, loads), goes into an e-graph saturated by the equalities
`arith` of advise.rules (egraph.py), and extract.py chooses its cheapest form for the core of
the file (`uarch ...`, or the target's default). An assignment that reads its target inside a
loop carries a chain from one turn to the next: its latency is in the cost. The form replaces
the value only when it is cheaper as written (extract.written); otherwise the value stays.

Never in silence: the solver decides at compile time only here, where the source names the
pass. Each statement says what was chosen and why, the constraint that bounds it, in the
assembly (a comment above the function, both targets) and in `cpu-lang asm --passes`:

    # @opt(extract) ligne 6 : x * 3 + 1 → x + (x + (x + 1)) (la chaîne portée par x sature : ...)

Frozen: the form chosen is written to X.choices beside the source (the module's `choices`, set by
the command line and `cpu-lang test`), and read before the solver is asked: the same assembly
with or without the solver. A form read back is proven by the e-graph (the same saturation, no
solver), and every form, frozen or just chosen, is compiled from its text (`exact`): the same
tree either way.

Basic blocks (#695), with `@opt(extract(block))`: each block of the scope (blockextract.py), its
values chosen together, replaces the forms chosen one statement at a time only when it costs less
as written. The note gives the block before and after, a line an assignment, and why. Frozen
too: an entry a block, its key the block's exact text and the variables read after it, its lines
(none when kept one statement at a time) proven by the block's e-graph when read back.

Refused: under overflow(check) (a form that wraps where the original traps, or the reverse),
no computation to choose in the scope, neither a frozen choice nor a solver (uv sync --extra
solve), a frozen form that does not read or that the equalities do not prove.
"""

from __future__ import annotations

import dataclasses
import json
from functools import partial
from pathlib import Path
from typing import Any, cast

from cpu_lang import blockextract, egraph, extract, parser, rules
from cpu_lang import syntax as s
from cpu_lang.optmotion import Motion, fields_changed
from cpu_lang.optscope import Body, OptError, Scope, inner

WHOLE = frozenset({"u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64"})  # the equalities hold on them
ROUNDS, LIMIT = 6, 600  # the saturation, as advise's
FORMS = 6  # the solver's best forms, recosted as written


def extract_pass(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    whole = [a.ident for a in p.args if isinstance(a, s.Name)] == ["block"]
    if (p.args and not whole) or p.limits:
        raise OptError("sans argument, ou extract(block) : les blocs de base choisis ensemble")
    m = Motion(scope, body)
    if m.checked:
        raise OptError("sous overflow(check), une autre forme peut déborder où l'originale ne déborde pas")
    chooser = _Chooser(scope, m, body, blocks=whole)
    after = chooser.block(body, in_loop=False)
    if not chooser.notes:
        raise OptError("aucun calcul entier à choisir dans la portée")
    return after, "\n".join(chooser.notes)


def uarch_of(scope: Scope) -> Any:
    """The core of the file, if it is one of the target's; else the target's default."""
    from cpu_lang.uarch import DEFAULTS, UARCHS  # noqa: PLC0415  (the models import ir)

    written = scope.module.uarch
    key = written if written in UARCHS and UARCHS[written].isa == scope.target.name else DEFAULTS[scope.target.name]
    return UARCHS[key]


class _Frozen:
    """X.choices beside the source: the forms chosen, by target and core, then by computation
    (its text and the variable it carries). Read first; written when the solver chose. Sorted,
    one entry a line: a diff shows what changed."""

    def __init__(self, where: str | None, section: str) -> None:
        self.where = Path(where) if where else None
        self.section = section
        self.data: dict[str, Any] = {}
        if self.where is not None and self.where.exists():
            try:
                data = json.loads(self.where.read_text())
            except (OSError, ValueError) as e:
                raise OptError(f"{self.where.name} illisible : {e}") from None
            if not isinstance(data, dict):
                raise OptError(f"{self.where.name} : un objet JSON attendu")
            self.data = data

    def get(self, key: str) -> dict[str, str] | None:
        section = self.data.get(self.section)
        entry = section.get(key) if isinstance(section, dict) else None
        if isinstance(entry, dict) and isinstance(entry.get("form"), str) and isinstance(entry.get("why"), str):
            return entry
        return None

    def get_lines(self, key: str) -> tuple[list[str], str] | None:
        """A block's entry (#695): its lines chosen together, none when kept one at a time."""
        section = self.data.get(self.section)
        entry = section.get(key) if isinstance(section, dict) else None
        if not isinstance(entry, dict) or not isinstance(entry.get("why"), str):
            return None
        lines = entry.get("lines")
        if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
            return None
        return lines, entry["why"]

    def put_lines(self, key: str, lines: list[str], why: str) -> bool:
        return self._write(key, {"lines": lines, "why": why})

    def put(self, key: str, form: str, why: str) -> bool:
        return self._write(key, {"form": form, "why": why})

    def _write(self, key: str, entry: dict[str, Any]) -> bool:
        """Written, if the file can be."""
        if self.where is None:
            return False
        section = self.data.setdefault(self.section, {})
        section[key] = entry
        try:
            self.where.write_text(json.dumps(self.data, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
        except OSError:
            return False
        return True


class _Chooser:
    def __init__(self, scope: Scope, m: Motion, body: Body, *, blocks: bool = False) -> None:
        self.scope, self.m, self.ua = scope, m, uarch_of(scope)
        self.notes: list[str] = []
        self.chosen: dict[str, tuple[object, str]] = {}  # text and carried -> the form, why
        f = scope.f
        where = str(Path(f.source).with_suffix(".choices")) if f.module and f.source else scope.module.choices
        self.frozen = _Frozen(where, f"{scope.target.name} {self.ua.key}")
        whole = dataclasses.replace(f, body=scope.placed(body))  # the blocks see the whole function
        mine = {id(n) for n in _statements(body)}
        self.blocks = {
            id(b.statements[0]): b
            for b in (blockextract.blocks(whole, scope.module) if blocks else [])
            if all(id(st) in mine for st in b.statements)
        }

    def block(self, stmts: Body, *, in_loop: bool) -> Body:
        out: list[s.Stmt] = []
        k = 0
        while k < len(stmts):
            st = stmts[k]
            run = self.blocks.get(id(st))
            if run is not None and tuple(stmts[k : k + len(run.statements)]) == run.statements:
                out += self.basic_block(run, in_loop=in_loop)
                k += len(run.statements)
                continue
            if isinstance(st, (s.Assign, s.VarDecl)) and (new := self.statement(st, in_loop=in_loop)) is not None:
                out.append(new)
            else:
                inside = partial(self.block, in_loop=in_loop or isinstance(st, s.Loop))
                out.append(fields_changed(st, inside))
            k += 1
        return tuple(out)

    def basic_block(self, run: blockextract.Block, *, in_loop: bool) -> list[s.Stmt]:
        """A basic block (#695): each statement's form first, as without blocks; the block's
        forms chosen together instead only when they cost less as written (a value two lines
        read computed once, the registers counted). Said either way."""
        notes, self.notes = self.notes, []
        alone = [
            (self.statement(st, in_loop=in_loop) if isinstance(st, (s.Assign, s.VarDecl)) else None) or st
            for st in run.statements
        ]
        each, self.notes = self.notes, notes
        text, why = self.block_choice(run, alone)
        if not text:
            self.notes += each
            return alone
        module, ua = self.scope.module, self.ua
        first, last = run.lines
        before = blockextract.cost(run, module, ua, [blockextract.text_of(st) for st in run.statements])
        together = blockextract.cost(run, module, ua, text)
        self.notes.append(
            f"lignes {first} à {last} : le bloc choisi ensemble, {extract.cycles_text(before.cycles)} → "
            f"{extract.cycles_text(together.cycles)} par tour, {before.uops} → {together.uops} uops ({why})"
        )
        self.notes += [f"  - {blockextract.text_of(st)}" for st in run.statements]
        self.notes += [f"  + {line}" for line in text]
        new = blockextract.parse(text)
        self.scope.names |= {st.name for st in new if isinstance(st, s.VarDecl)}
        return [dataclasses.replace(st, line=min(first + k, last)) for k, st in enumerate(new)]

    def block_choice(self, run: blockextract.Block, alone: list[s.Stmt]) -> tuple[list[str], str]:
        """The lines of the block chosen together and why, or no line when the forms one at a
        time cost as much or less: frozen in X.choices if it is there (proven by the e-graph, no
        solver), else the solver's (then frozen). The key: the block's exact text and the
        variables still read after it."""
        module, ua = self.scope.module, self.ua
        written = [blockextract.text_of(st) for st in run.statements]
        key = f"{' ; '.join(written)} | {', '.join(blockextract.live_after(run))}"
        name = self.frozen.where.name if self.frozen.where else ""
        entry = self.frozen.get_lines(key)
        if entry is not None:
            kept, said = entry
            if kept and not blockextract.proves(run, module, kept):
                raise OptError(
                    f"{name} : {' ; '.join(kept)} ne calcule pas ce que calcule le bloc {' ; '.join(written)} "
                    f"(les égalités arith ne le prouvent pas) ; retire l'entrée « {key} » pour que le solveur "
                    "choisisse à nouveau"
                )
            return kept, f"{said} ; figé dans {name}"
        try:
            found = blockextract.rewrite(run, module, ua)
        except extract.SolverMissingError as e:
            raise OptError(f"{e}, ou un choix figé dans {name}" if name else str(e)) from None
        lines: list[str] = []
        why = "les formes une à une coûtent autant ou moins"
        if found:
            best = found[0]
            mine = blockextract.cost(run, module, ua, [blockextract.text_of(st) for st in alone])
            together = blockextract.cost(run, module, ua, best.text)
            if (together.cycles < mine.cycles - 1e-9) or (
                abs(together.cycles - mine.cycles) < 1e-9 and together.uops < mine.uops
            ):
                proven = "" if best.choice.proven else ", limite de temps : la meilleure trouvée"
                lines, why = best.text, f"{best.choice.explanation or best.after.explanation}{proven}"
        if self.frozen.put_lines(key, lines, why):
            why += f" ; figé dans {name}"
        return lines, why

    def statement(self, st: s.Assign | s.VarDecl, *, in_loop: bool) -> s.Stmt | None:
        value = st.value if isinstance(st, s.Assign) else st.init
        if not isinstance(value, s.BinOp) or not _arithmetic(value):
            return None
        if isinstance(st, s.Assign):
            if st.op or not isinstance(st.target, s.Name):
                return None
            target: str | None = st.target.ident
            kind = self.m.kinds.vars.get(st.target.ident)
        else:
            target, kind = None, st.kind
        if kind not in WHOLE or self.m.type_of(value) != kind:
            return None
        reads = any(isinstance(n, s.Name) and n.ident == target for n in _nodes(value))
        carried = target if in_loop and reads else None
        form, why = self.choose(value, carried)
        said = (
            f"ligne {st.line} : {exact(value)} → {exact(form)}"
            if form is not value
            else f"ligne {st.line} : {exact(value)} gardée"
        )
        self.notes.append(f"{said} ({why})")
        if form is value:
            return st
        new = cast("s.Expr", form)  # to_expr gives cpu-lang expressions
        return (
            s.Assign(st.target, "", new, st.line)
            if isinstance(st, s.Assign)
            else s.VarDecl(st.name, st.kind, st.line, st.pin, new)
        )

    def choose(self, value: s.BinOp, carried: str | None) -> tuple[object, str]:
        """The form of value: frozen in X.choices if it is there, else the solver's (then
        frozen). Either way read back from its text: the same tree, the same assembly."""
        key = f"{exact(value)} | {carried or ''}"
        if key not in self.chosen:
            entry = self.frozen.get(key)
            name = self.frozen.where.name if self.frozen.where else ""
            if entry is not None:
                form, why = _parsed(entry["form"], name), entry["why"]
                if not equal(value, form):
                    raise OptError(
                        f"{name} : {entry['form']} n'est pas une forme de {exact(value)} que les égalités arith "
                        f"prouvent ; retire l'entrée « {key} » pour que le solveur choisisse à nouveau"
                    )
                why += f" ; figé dans {name}"
            else:
                try:
                    chosen, why = solve(value, self.ua, carried)
                except OptError as e:
                    raise OptError(f"{e}, ou un choix figé dans {name}" if name else str(e)) from None
                form = _parsed(exact(chosen), name)
                if self.frozen.put(key, exact(chosen), why):
                    why += f" ; figé dans {name}"
            self.chosen[key] = (form, why)
        form, why = self.chosen[key]
        return (form if exact(form) != exact(value) else value), why


def solve(value: object, ua: Any, carried: str | None) -> tuple[object, str]:
    """The cheapest form of value as written, and the constraints that bound it."""
    before = extract.written(value, ua, carried)
    g = egraph.EGraph()
    root = g.add_expr(value)
    g.saturate(rules.equality_file("advise.rules")["arith"], rounds=ROUNDS, limit=LIMIT)
    try:
        found = extract.extract(g, root, ua, FORMS, carried=carried)
    except extract.SolverMissingError as e:
        raise OptError(str(e)) from None
    best = before
    for c in found.choices:
        after = extract.written(c.expr, ua, carried)
        if (after.cycles, after.uops) < (best.cycles, best.uops):
            best = after
    proven = "" if all(c.proven for c in found.choices) else ", limite de temps : la meilleure trouvée"
    return best.expr, f"{best.explanation}{proven}"


exact = extract.exact  # the text read back as the same tree


def equal(value: object, form: object) -> bool:
    """Is form one of value's forms, by the equalities `arith` (no solver: the same saturation)?"""
    g = egraph.EGraph()
    root = g.add_expr(value)
    g.saturate(rules.equality_file("advise.rules")["arith"], rounds=ROUNDS, limit=LIMIT)
    return g.find(g.add_expr(form)) == g.find(root)


def _parsed(text: str, where: str) -> object:
    try:
        (ret,) = parser.parse(f"fn _choice() -> u64 {{\n    return {text}\n}}\n", expand=False).functions[0].body
    except parser.ParseError as e:
        raise OptError(f"{where} : {text} ne se lit pas ({e})") from None
    assert isinstance(ret, s.Return)
    return ret.value


def _arithmetic(e: object) -> bool:
    """Only what the e-graph knows: no call, no leaf it would keep whole."""
    return all(egraph.operation(n)[0][0] != "leaf" for n in _nodes(e))


def _nodes(e: object) -> list[object]:
    out = [e]
    _, kids = egraph.operation(e)
    for kid in kids:
        out += _nodes(kid)
    return out


def _statements(body: Body) -> list[s.Stmt]:
    """The statements of body, those of the bodies inside it too."""
    out: list[s.Stmt] = []
    for st in body:
        out.append(st)
        for b in inner(st):
            out += _statements(b)
    return out
