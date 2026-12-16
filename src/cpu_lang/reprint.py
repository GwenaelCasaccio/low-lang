"""Statements printed back as source lines, blocks included (advise): to rewrite a whole loop or
an if, a range of lines is replaced by the lines of the rewritten tree.

A range is rewritten only when it is reprintable: printing the tree of the statement as it is
gives back its lines, blank lines apart. A comment inside the range, a statement split over two
lines, two on one line, an annotation the printer does not know (@expect, @branch, @vectorize),
a match: the range is refused (`span` returns None), the source is left alone. What is outside
the range (comments around it included) is never touched.
"""

from __future__ import annotations

from dataclasses import dataclass

from cpu_lang import syntax as s

STEP = "    "


def _code(line: str) -> str:
    return line.split("//", 1)[0].rstrip()


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def render(st: s.Stmt, ind: str = "") -> list[str] | None:
    """The lines of a statement, at indentation ind; None when it is not printed back."""
    match st:
        case s.If(refusal=str()):
            return None
        case s.If(cond=cond, then=then, orelse=orelse, profile=None, expects=(), cold=False, comptime=comptime):
            head = render_block(then, ind + STEP)
            if head is None:
                return None
            out = [f"{ind}{'comptime ' if comptime else ''}if ({cond}) {{", *head]
            while orelse:
                nested = orelse[0] if len(orelse) == 1 else None
                if isinstance(nested, s.If) and nested.profile is None and not nested.expects and not nested.cold:
                    inner = render_block(nested.then, ind + STEP)
                    if inner is None:
                        return None
                    out += [f"{ind}}} else if ({nested.cond}) {{", *inner]
                    orelse = nested.orelse
                    continue
                inner = render_block(orelse, ind + STEP)
                if inner is None:
                    return None
                out += [f"{ind}}} else {{", *inner]
                break
            return [*out, f"{ind}}}"]
        case s.While(cond=cond, body=body, expects=(), vectorize=False, threaded=False):
            inner = render_block(body, ind + STEP)
            return None if inner is None else [f"{ind}while ({cond}) {{", *inner, f"{ind}}}"]
        case s.Loop(body=body, cond=cond, expects=(), role="", latch=(), threaded=False):
            inner = render_block(body, ind + STEP)
            return None if inner is None else [f"{ind}do {{", *inner, f"{ind}}} while ({cond})"]
        case s.For(init=init, cond=cond, step=step, body=body, expects=()):
            inner = render_block(body, ind + STEP)
            first = f"{ind}for ({init}; {cond}; {step}) {{"
            return None if inner is None else [first, *inner, f"{ind}}}"]
        case s.Assign() | s.VarDecl() | s.Return() | s.CallStmt() | s.Break() | s.Continue():
            return [f"{ind}{st}"]
        case _:
            return None


def render_block(body: tuple[s.Stmt, ...], ind: str) -> list[str] | None:
    out: list[str] = []
    for st in body:
        lines = render(st, ind)
        if lines is None:
            return None
        out += lines
    return out


@dataclass(frozen=True)
class Span:
    """Lines start..end (1-based, inclusive) of the source are exactly the statement, printed."""

    start: int
    end: int
    indent: str


def span(lines: list[str], st: s.Stmt) -> Span | None:
    """Where the statement is in the source, if printing it gives back its lines (blank lines
    apart); None otherwise: a comment, another way of writing it, an annotation."""
    start = getattr(st, "line", 0)
    if not 0 < start <= len(lines):
        return None
    ind = _indent(lines[start - 1])
    printed = render(st, ind)
    if printed is None:
        return None
    k, end = 0, start - 1
    while k < len(printed):
        if end >= len(lines):
            return None
        line = lines[end]
        end += 1
        if not line.strip():
            continue  # a blank line: dropped by the rewrite
        if "//" in line or line.rstrip() != printed[k]:
            return None  # a comment, or written another way: not reprintable
        k += 1
    return Span(start, end, ind)


def replace(lines: list[str], at: Span, new: tuple[s.Stmt, ...]) -> tuple[str, list[int], list[int]] | None:
    """The source with the range replaced by the new statements, at the same indentation; and
    the lines inserted / removed (advise.Rewrite: lines after the range shift). None when one of
    the new statements does not print."""
    printed = render_block(new, at.indent)
    if printed is None:
        return None
    out = [*lines[: at.start - 1], *printed, *lines[at.end :]]
    grown = len(printed) - (at.end - at.start + 1)
    inserted = [at.end + 1] * grown if grown > 0 else []
    removed = [at.end + 1] * -grown if grown < 0 else []
    return "\n".join(out) + "\n", inserted, removed
