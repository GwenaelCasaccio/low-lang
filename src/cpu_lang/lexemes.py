"""The lexemes of a cpu-lang source: the reference the self-hosted lexer (bootstrap/lex.cl) must
give byte for byte (#247, epic #246).

lark's contextual LALR lexer (grammar.lark) makes composite tokens for its parser: `name[`
(INDEX_OPEN), `ptr<u64>(` (PTR_CAST), `-1.5` (FLOAT), `@cold`; and the same text is a keyword or
a name depending on the parser's state. A recursive-descent parser (#250) needs none of that: it
reads atomic lexemes, and decides itself. So the stream is defined here, atomic and without
context:

- NAME: [A-Za-z_][A-Za-z0-9_]*, keywords included (the parser tells them apart);
- INT: 0x hex, decimal, or a character literal 'a' '\\n' '\\x41';
- FLOAT: digits, a dot and digits, an exponent (1.5, 2e10, 1.5e-3); its sign is the operator before;
- STRING: "..." with its escapes, as written;
- OP: the longest operator of OPERATORS at that place; `>` always alone (`ptr<ptr<u8>>` closes two
  types: the parser reads `>` `>` side by side as a shift, `>` `>=` as `>>=`);
- NL: a run of line ends (comments, blank lines and indentation between them included), one lexeme.

Spaces, tabs and comments separate lexemes and are not ones. `lexemes(source)` is checked against
lark (tests/test_lexemes.py): each token the parser gets is exactly a run of these lexemes, so the
two cut the text at the same places.

One lexeme per line of `cpu-lang lex`: `line:column KIND text`, the text as written (a STRING with
its quotes, an NL as \\n).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

OPERATORS = sorted(
    {
        *"+-*/%&|^!<>=.,;:?()[]{}@#~$",
        *("&&", "||", "==", "!=", "<=", ">=", "<<", "->", "=>", "..", "..."),
        *("+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<="),
    },
    key=len,
    reverse=True,
)
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_FLOAT = re.compile(r"[0-9]+(\.[0-9]+([eE][-+]?[0-9]+)?|[eE][-+]?[0-9]+)")
_INT = re.compile(r"0x[0-9a-fA-F]+|[0-9]+")
_CHAR = re.compile(r"'([ -&(-\[\]-~]|\\[nrt0\\'\"]|\\x[0-9a-fA-F]{2})'")
_STRING = re.compile(r'"([^"\\\n]|\\.)*"')
_NL = re.compile(r"((//[^\n]*)?\r?\n[\t ]*)+")
_BLANK = re.compile(r"[\t \f]+|//[^\n]*")


@dataclass(frozen=True)
class Lexeme:
    kind: str  # NAME INT FLOAT STRING OP NL
    text: str
    start: int  # offset in the source
    line: int
    column: int  # from 1

    @property
    def end(self) -> int:
        return self.start + len(self.text)

    def __str__(self) -> str:
        shown = "\\n" if self.kind == "NL" else self.text
        return f"{self.line}:{self.column} {self.kind} {shown}"


class LexError(Exception):
    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(f"{line}:{column}: {message}")
        self.line = line
        self.column = column


def lexemes(source: str) -> list[Lexeme]:
    """The lexemes of source, in order."""
    out: list[Lexeme] = []
    at, line, start_of_line = 0, 1, 0
    while at < len(source):
        column = at - start_of_line + 1
        if m := _NL.match(source, at):  # a comment that ends the line belongs to the NL
            out.append(Lexeme("NL", m.group(), at, line, column))
            line += m.group().count("\n")
            start_of_line = m.start() + m.group().rindex("\n") + 1
            at = m.end()
            continue
        if m := _BLANK.match(source, at):
            at = m.end()
            continue
        c = source[at]
        if c.isascii() and (c.isalpha() or c == "_"):
            kind, m = "NAME", _NAME.match(source, at)
        elif c.isdigit():
            m = _FLOAT.match(source, at)
            kind = "FLOAT"
            if m is None:
                kind, m = "INT", _INT.match(source, at)
        elif c == "'":
            kind, m = "INT", _CHAR.match(source, at)
        elif c == '"':
            kind, m = "STRING", _STRING.match(source, at)
        else:
            op = next((o for o in OPERATORS if source.startswith(o, at)), None)
            if op is None:
                raise LexError(f"caractère inattendu {c!r}", line, column)
            out.append(Lexeme("OP", op, at, line, column))
            at += len(op)
            continue
        if m is None:
            raise LexError(f"lexème invalide à partir de {c!r}", line, column)
        out.append(Lexeme(kind, m.group(), at, line, column))
        at = m.end()
    return out
