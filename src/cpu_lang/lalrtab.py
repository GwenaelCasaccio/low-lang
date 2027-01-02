"""The LALR tables of lark's parser as bootstrap/lalrtab.cl (#1027): what bootstrap/parser.cl replays
a file with, on a syntax error only, to stop at the lexeme where lark stops.

    python -m cpu_lang.lalrtab --write     # bootstrap/lalrtab.cl again
    python -m cpu_lang.lalrtab --check     # exit code 1 if it is not up to date

lark parses with an LALR(1) automaton and a contextual lexer: in each state, only the terminals
the state accepts are tried (plus the ignored ones), in the order of lark's BasicLexer (priority,
then widest pattern, then longest, then name, the first that matches wins), and a string terminal
that a regex terminal of the same priority matches whole (a keyword and NAME) is read through that
regex, then retyped when its text is the string. When no terminal of the state matches, lark tries
every terminal (its root lexer) to name the lexeme of its UnexpectedToken, else raises
UnexpectedCharacters.

Each state keeps one default reduction (the rule it reduces most often) and, besides, its shifts,
gotos and the 17 reductions (over the whole table) on another rule. Reducing by default on a
lexeme the state rejects never shifts that lexeme (an LALR automaton detects the error before any
shift), so the lexeme the error lands on, its line and column are lark's. parser.parse's message
only uses those: `e.get_context(source)` (the text around the position), e.line, e.column and the
lexeme's text for the reserved-word hint (the text at the position when there is no lexeme); not
lark's `expected` set nor the state where the error is detected. The state a lexeme is lexed in is
the one right after the previous shift, before any reduction, which the default reductions leave
alone.

Once the Python compiler is gone (#263), lark goes with it: lalrtab.cl becomes the source of truth
with grammar.lark, and this generator is removed.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from cpu_lang import parser

ROOT = Path(__file__).resolve().parent.parent.parent
OUT = ROOT / "bootstrap" / "lalrtab.cl"
END = "$END"
CHUNK = 2000  # characters of table text per string literal

HEADER = """\
// bootstrap/lalrtab.cl : les tables LALR de lark, ce que parser.cl rejoue un fichier avec sur une
// erreur de syntaxe, pour s'arrêter au lexème où lark s'arrête (#1027).
//
// FICHIER GÉNÉRÉ par `python -m cpu_lang.lalrtab --write` depuis l'analyseur lark de
// src/cpu_lang/grammar.lark : ne pas le modifier à la main tant qu'il existe
// (tests/test_bootstrap_lalrtab.py vérifie qu'il est à jour). Après le retrait du compilateur
// Python (#263), ce fichier devient la source de vérité avec grammar.lark, et le générateur est
// retiré.
//
// Chaque fonction ajoute son texte à un Vec<u8>, une ligne par entrée, les nombres en décimal :
// - lr_terms : un terminal par ligne, dans l'ordre du lexeur de lark (priorité, motif le plus
//   large, le plus long, nom) : « nom priorité genre ignoré absorbeurs longueur:motif ». Genre s
//   (chaîne, le texte tel quel) ou r (regex de Python) ; ignoré 1 pour les blancs et les
//   commentaires ; absorbeurs : les regex (par rang, séparés par des virgules, - si aucune) de même
//   priorité qui lisent la chaîne en entier (un mot-clé et NAME) : si l'une est acceptée dans
//   l'état, la chaîne n'est pas essayée seule, la regex la lit puis la renomme ;
// - lr_sets : les ensembles de terminaux acceptés (rangs), un par ligne ;
// - lr_rules : une règle par ligne, « symbole longueur » (le symbole du non-terminal réduit) ;
// - lr_states : un état par ligne, « ensemble défaut décalages / réductions » : défaut, la règle
//   réduite par défaut (- si aucune) ; décalages, « symbole:état » (terminal ou non-terminal) ;
//   réductions, « terminal:règle » sur une autre règle que le défaut.
// Les symboles : les terminaux par rang, puis $END (LR_END_SYMBOL), puis les non-terminaux.

import std.alloc
import std.array
"""


def _terminals(lark: Any) -> list[Any]:
    """lark's terminals in the order of its BasicLexer (lark/lexer.py)."""
    terms = list(lark.terminals)
    terms.sort(key=lambda t: (-t.priority, -t.pattern.max_width, -len(t.pattern.value), t.name))
    return terms


def _escape(text: str) -> str:
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif ord(ch) < 32 or ord(ch) >= 127:
            assert ord(ch) < 128, f"non-ASCII in a terminal: {text!r}"
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(ch)
    return "".join(out)


def _chunks(text: str) -> list[str]:
    """Pieces of at most CHUNK characters, cut between lines when one fits (an escape is never cut)."""
    pieces: list[str] = []
    piece = ""
    for line in text.splitlines(keepends=True):
        if piece and len(piece) + len(line) > CHUNK:
            pieces.append(piece)
            piece = ""
        piece += line
    if piece:
        pieces.append(piece)
    return pieces


def _function(name: str, doc: str, text: str) -> list[str]:
    lines = [f"// {doc}", f"fn {name}(t: ptr<Vec<u8>>, h: ptr<Heap>) {{"]
    lines += [f'    vec_extend(u8, t, h, "{_escape(piece)}")' for piece in _chunks(text)]
    return [*lines, "}", ""]


@dataclass(frozen=True)
class Tables:
    """The text of each lr_* function of lalrtab.cl (what its string literals hold) and its constants."""

    terms: str
    sets: str
    rules: str
    states: str
    consts: tuple[tuple[str, int, str], ...]


@cache
def tables() -> Tables:
    lark = parser._parser()
    terms = _terminals(lark)
    rank = {t.name: i for i, t in enumerate(terms)}
    parse_table = lark.parser.parser.parser.parse_table
    states: dict[int, dict[str, Any]] = parse_table.states
    assert sorted(states) == list(range(len(states)))
    nonterminals = sorted({k for row in states.values() for k in row if k not in rank and k != END})
    symbol = dict(rank)
    symbol[END] = len(terms)
    for i, n in enumerate(nonterminals):
        symbol[n] = len(terms) + 1 + i
    rules = sorted(
        {arg for row in states.values() for _, (action, arg) in row.items() if action.name != "Shift"},
        key=lambda r: (r.origin.name, r.order, tuple(x.name for x in r.expansion)),
    )
    rule_no = {r: i for i, r in enumerate(rules)}
    assert len({(r.origin.name, r.order, tuple(x.name for x in r.expansion)) for r in rules}) == len(rules)
    # lark numbers its states in an order that changes from one run to the next: renumbered breadth
    # first from the start state, symbols in rank order
    start = parse_table.start_states["start"]
    number = {start: 0}
    queue = [start]
    for s in queue:
        for _, target in sorted((symbol[k], arg) for k, (action, arg) in states[s].items() if action.name == "Shift"):
            if target not in number:
                number[target] = len(number)
                queue.append(target)
    assert len(number) == len(states)
    old = {n: s for s, n in number.items()}

    term_lines = []
    ignored = set(lark.lexer_conf.ignore)
    flags = lark.lexer_conf.g_regex_flags
    for t in terms:
        assert not t.pattern.flags, f"{t.name}: flags {t.pattern.flags}"
        kind = "r" if t.pattern.type == "re" else "s"
        absorbers = []
        if kind == "s":
            for r in terms:
                if r.pattern.type != "re" or r.priority != t.priority:
                    continue
                m = re.match(r.pattern.to_regexp(), t.pattern.value, flags)
                if m and m.group(0) == t.pattern.value:
                    absorbers.append(str(rank[r.name]))
        text = t.pattern.to_regexp() if kind == "r" else t.pattern.value
        absorbed = ",".join(absorbers) or "-"
        term_lines.append(f"{t.name} {t.priority} {kind} {int(t.name in ignored)} {absorbed} {len(text)}:{text}\n")

    sets: dict[tuple[int, ...], int] = {}
    state_lines = []
    non_default = 0
    for new in range(len(states)):
        row = states[old[new]]
        accepted = tuple(sorted(rank[k] for k in row if k in rank))
        set_no = sets.setdefault(accepted, len(sets))
        reduced = Counter(rule_no[arg] for _, (action, arg) in row.items() if action.name != "Shift")
        default = min(reduced, key=lambda r: (-reduced[r], r)) if reduced else None
        shifts = sorted((symbol[k], number[arg]) for k, (action, arg) in row.items() if action.name == "Shift")
        others = sorted(
            (symbol[k], rule_no[arg])
            for k, (action, arg) in row.items()
            if action.name != "Shift" and rule_no[arg] != default
        )
        non_default += len(others)
        line = f"{set_no} {'-' if default is None else default}"
        line += "".join(f" {k}:{v}" for k, v in shifts)
        if others:
            line += " /" + "".join(f" {k}:{v}" for k, v in others)
        state_lines.append(line + "\n")
    consts = (
        ("LR_TERMS", len(terms), "les terminaux"),
        ("LR_END_SYMBOL", symbol[END], "$END, après les terminaux"),
        ("LR_SYMBOLS", len(symbol), "terminaux, $END et non-terminaux"),
        ("LR_SETS", len(sets), "les ensembles de terminaux acceptés"),
        ("LR_RULES", len(rules), "les règles"),
        ("LR_STATES", len(states), "les états"),
        ("LR_START", number[start], "l'état de départ"),
        ("LR_ACCEPT", number[parse_table.end_states["start"]], "l'état où $END accepte le fichier"),
        ("LR_NON_DEFAULT", non_default, "réductions hors défaut, sur toute la table"),
    )
    return Tables(
        terms="".join(term_lines),
        sets="".join(" ".join(map(str, accepted)) + "\n" for accepted in sets),
        rules="".join(f"{symbol[r.origin.name]} {len(r.expansion)}\n" for r in rules),
        states="".join(state_lines),
        consts=consts,
    )


def table() -> str:
    t = tables()
    lines = [HEADER, *(f"const {name} = {value}    // {doc}" for name, value, doc in t.consts), ""]
    lines += _function("lr_terms", "les terminaux, dans l'ordre du lexeur de lark", t.terms)
    lines += _function("lr_sets", "les terminaux acceptés dans un état (lexeur contextuel)", t.sets)
    lines += _function("lr_rules", "les règles : le non-terminal réduit, la longueur", t.rules)
    lines += _function("lr_states", "les états : ensemble, réduction par défaut, décalages / réductions", t.states)
    return "\n".join(lines).rstrip("\n") + "\n"


# --- replay: what parser.cl does with the tables, in Python (the reference the tests hold lark to) ---


@dataclass(frozen=True)
class Stop:
    """Where lark stops on a syntax error: the position (characters), line and column from 1, and the
    text of the lexeme when lark names one (UnexpectedToken; None for UnexpectedCharacters)."""

    pos: int
    line: int
    column: int
    token: str | None


@dataclass(frozen=True)
class _Term:
    name: str
    kind: str
    ignored: bool
    absorbers: frozenset[int]
    regex: re.Pattern[str]
    text: str


def _pair(word: str) -> tuple[int, int]:
    a, _, b = word.partition(":")
    return int(a), int(b)


class _Machine:
    def __init__(self, t: Tables) -> None:
        consts = {name: value for name, value, _ in t.consts}
        self.end_symbol = consts["LR_END_SYMBOL"]
        self.start = consts["LR_START"]
        self.accept = consts["LR_ACCEPT"]
        self.terms: list[_Term] = []
        self._reparse_terms(t.terms)
        self.sets = [[int(x) for x in line.split()] for line in t.sets.split("\n")[:-1]]
        self.rules = [tuple(int(x) for x in line.split()) for line in t.rules.split("\n")[:-1]]
        self.states: list[tuple[int, int | None, dict[int, int], dict[int, int]]] = []
        for line in t.states.split("\n")[:-1]:
            main, _, extra = line.partition(" / ")
            words = main.split()
            shifts = dict(_pair(w) for w in words[2:])
            others = dict(_pair(w) for w in extra.split())
            self.states.append((int(words[0]), None if words[1] == "-" else int(words[1]), shifts, others))
        self._lexers: dict[int, tuple[list[int], dict[tuple[int, str], int]]] = {}
        self.root = self._lexer(list(range(len(self.terms))))

    def _reparse_terms(self, text: str) -> None:
        """The terminal lines, read with their length prefix (a pattern may hold a newline)."""
        terms = []
        at = 0
        while at < len(text):
            fields = []
            for _ in range(5):
                space = text.index(" ", at)
                fields.append(text[at:space])
                at = space + 1
            colon = text.index(":", at)
            size = int(text[at:colon])
            body = text[colon + 1 : colon + 1 + size]
            at = colon + 1 + size + 1  # the "\n" after it
            name, _, kind, ignored, absorbed = fields
            absorbers = frozenset() if absorbed == "-" else frozenset(int(x) for x in absorbed.split(","))
            regex = re.compile(body if kind == "r" else re.escape(body))
            terms.append(_Term(name, kind, ignored == "1", absorbers, regex, body))
        self.terms = terms

    def _lexer(self, accepted: list[int]) -> tuple[list[int], dict[tuple[int, str], int]]:
        """A state's lexer: the terminals it tries, in order (the accepted ones and the ignored ones,
        minus the strings a regex of the set reads), and the strings those regexes retype to."""
        present = set(accepted) | {i for i, t in enumerate(self.terms) if t.ignored}
        order = [i for i in sorted(present) if not (self.terms[i].absorbers & present)]
        retype = {(r, self.terms[j].text): j for j in sorted(present, reverse=True) for r in self.terms[j].absorbers}
        return order, retype

    def lexer(self, state: int) -> tuple[list[int], dict[tuple[int, str], int]]:
        set_no = self.states[state][0]
        if set_no not in self._lexers:
            self._lexers[set_no] = self._lexer(self.sets[set_no])
        return self._lexers[set_no]

    def match(
        self, lexer: tuple[list[int], dict[tuple[int, str], int]], source: str, pos: int
    ) -> tuple[int, str] | None:
        order, retype = lexer
        for i in order:
            m = self.terms[i].regex.match(source, pos)
            if m:
                text = m.group(0)
                return retype.get((i, text), i), text  # lark's UnlessCallback: a keyword read by NAME
        return None


def replay(source: str) -> Stop | None:
    """lark's parse of `source` through the tables: None if it is accepted, else where lark stops."""
    m = _machine()
    stack = [m.start]
    pos, line, column = 0, 1, 1
    last: tuple[int, int, int] | None = None  # pos, line, column of the last lexeme

    def feed(symbol: int, where: tuple[int, int, int], text: str) -> Stop | None:
        while True:
            _, default, shifts, others = m.states[stack[-1]]
            if symbol in shifts:
                stack.append(shifts[symbol])
                return None
            rule = others.get(symbol, default)
            if rule is None:
                return Stop(where[0], where[1], where[2], text)
            lhs, size = m.rules[rule]
            if size:
                del stack[-size:]
            stack.append(m.states[stack[-1]][2][lhs])
            if symbol == m.end_symbol and stack[-1] == m.accept:
                return None

    while pos < len(source):
        found = m.match(m.lexer(stack[-1]), source, pos)
        if found is None:
            root = m.match(m.root, source, pos)
            return Stop(pos, line, column, None if root is None else root[1])
        term, text = found
        where = (pos, line, column)
        newlines = text.count("\n")
        if newlines:
            line += newlines
            column = len(text) - text.rindex("\n")
        else:
            column += len(text)
        pos += len(text)
        if m.terms[term].ignored:
            continue
        stop = feed(term, where, text)
        if stop is not None:
            return stop
        last = where
    return feed(m.end_symbol, last or (0, 1, 1), "")


@cache
def _machine() -> _Machine:
    return _Machine(tables())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.lalrtab", description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="réécrit bootstrap/lalrtab.cl")
    mode.add_argument("--check", action="store_true", help="code 1 s'il n'est pas à jour")
    a = ap.parse_args(argv)
    text = table()
    if a.write:
        OUT.write_text(text)
        return 0
    if not OUT.is_file() or OUT.read_text() != text:
        print(f"{OUT.relative_to(ROOT)} n'est pas à jour : python -m cpu_lang.lalrtab --write", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
