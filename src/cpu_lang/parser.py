"""Source text -> syntax tree."""

from __future__ import annotations

from functools import cache
from importlib.resources import files
from typing import Any

from lark import Lark, Token, Transformer, v_args
from lark.exceptions import UnexpectedInput
from lark.tree import Meta

from cpu_lang import syntax as s


class ParseError(Exception):
    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(f"{line}:{column}: {message}")
        self.line = line
        self.column = column


@cache
def _parser() -> Lark:
    grammar = files("cpu_lang").joinpath("grammar.lark").read_text()
    return Lark(grammar, parser="lalr", propagate_positions=True, maybe_placeholders=True)


def _int(tok: Token) -> int:
    return int(str(tok), 0)


@v_args(meta=True)
class _ToSyntax(Transformer[Token, s.Module]):
    def start(self, meta: Meta, items: list[Any]) -> s.Module:
        module = s.Module()
        for item in items:
            if isinstance(item, s.Function):
                module.functions.append(item)
            else:
                module.target, module.uarch = item
        return module

    def target_decl(self, meta: Meta, ch: list[Token | None]) -> tuple[str, str | None]:
        target, uarch = ch
        return str(target), str(uarch) if uarch is not None else None

    def function(self, meta: Meta, ch: list[Any]) -> s.Function:
        data: tuple[tuple[str, int], ...] = ()
        if ch and isinstance(ch[0], tuple):
            data, ch = ch[0], ch[1:]
        name, *params, body = ch
        return s.Function(str(name), tuple(p for p in params if p is not None), body, meta.line, data)

    def data_attr(self, meta: Meta, ch: list[tuple[str, int]]) -> tuple[tuple[str, int], ...]:
        return tuple(ch)

    def data_item(self, meta: Meta, ch: list[Token]) -> tuple[str, int]:
        return str(ch[0]), _int(ch[1])

    def param(self, meta: Meta, ch: list[Token]) -> s.Param:
        return s.Param(str(ch[0]), str(ch[1]), meta.line)

    def block(self, meta: Meta, ch: list[s.Stmt]) -> tuple[s.Stmt, ...]:
        return tuple(ch)

    def var_decl(self, meta: Meta, ch: list[Token]) -> s.VarDecl:
        return s.VarDecl(str(ch[0]), str(ch[1]), meta.line)

    def instr(self, meta: Meta, ch: list[Any]) -> s.Instr:
        mnemonic, *ops = ch
        return s.Instr(str(mnemonic).lower(), tuple(o for o in ops if o is not None), meta.line)

    def loop(self, meta: Meta, ch: list[Any]) -> s.Loop:
        *expects, body, cond = ch
        return s.Loop(body, cond, tuple(expects), meta.line)

    def expect(self, meta: Meta, ch: list[Token]) -> s.Expect:
        return s.Expect(str(ch[0]), str(ch[1]), float(ch[2]), meta.line)

    def cond(self, meta: Meta, ch: list[Any]) -> s.Cond:
        return s.Cond(ch[0], str(ch[1]), ch[2], meta.line)

    def name(self, meta: Meta, ch: list[Token]) -> s.Name:
        return s.Name(str(ch[0]))

    def imm(self, meta: Meta, ch: list[Token]) -> s.Imm:
        return s.Imm(_int(ch[0]))

    def neg_imm(self, meta: Meta, ch: list[Token]) -> s.Imm:
        return s.Imm(-_int(ch[0]))

    def scaled(self, meta: Meta, ch: list[Token]) -> s.MemTerm:
        return s.MemTerm(str(ch[0]), scale=_int(ch[1]))

    def mname(self, meta: Meta, ch: list[Token]) -> s.MemTerm:
        return s.MemTerm(str(ch[0]))

    def mint(self, meta: Meta, ch: list[Token]) -> s.MemTerm:
        return s.MemTerm(None, disp=_int(ch[0]))

    def mem(self, meta: Meta, ch: list[Any]) -> s.Mem:
        size, rest = ch[0], ch[1:]
        terms: list[s.MemTerm] = [rest[0]]
        for op, term in zip(rest[1::2], rest[2::2], strict=True):
            if str(op) == "-":
                if term.name is not None:
                    raise ParseError("un registre ne peut pas être soustrait", meta.line, meta.column)
                terms.append(s.MemTerm(None, disp=-term.disp))
            else:
                terms.append(term)
        return s.Mem(tuple(terms), str(size) if size is not None else None)


def parse(source: str) -> s.Module:
    try:
        tree = _parser().parse(source + "\n")
    except UnexpectedInput as e:
        raise ParseError(f"syntaxe invalide près de {e.get_context(source).strip()!r}", e.line, e.column) from e
    return _ToSyntax().transform(tree)
