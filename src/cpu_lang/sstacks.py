"""`sstack { ... }`: a block of the second stack (#370). Its top is marked at the entry and taken
back at each exit, the end, a return, a break that leaves it:

    sstack { body }   ->   { var sstack12.mark: u64 = sstack_mark()
                             defer sstack_release(sstack12.mark)
                             body }

Two `mov` and a `select`, through std.sstack (`import std.sstack`): the top is a tls var, one
per thread. What the body takes from the second stack (sstack_alloc, or a function that returns
what it took) is given back at once. Done in comptime.expand before the defers: no other pass
sees a sstack block.
"""

from __future__ import annotations

import dataclasses

from cpu_lang import syntax as s
from cpu_lang.comptime import map_nodes
from cpu_lang.threads import _block, _first


class SStackError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _rewritten(st: s.SStack) -> s.Stmt:
    mark = f"sstack{st.line}.mark"
    take_back = s.Defer((s.CallStmt(s.FnCall("sstack_release", (s.Name(mark),)), st.end),), st.line)
    body = map_nodes(st.body, s.SStack, _rewritten)
    return _block((s.VarDecl(mark, "u64", st.line, init=s.FnCall("sstack_mark", ())), take_back, *body), st.line)


def rewrite(module: s.Module) -> s.Module:
    """Each sstack block of the functions and tests as a mark and a defer."""
    found = _first((module.functions, module.tests), s.SStack)
    if found is None:
        return module
    if not any(f.name == "sstack_mark" for f in module.functions):
        raise SStackError("sstack { } : écris `import std.sstack`", found.line)
    functions = [dataclasses.replace(f, body=map_nodes(f.body, s.SStack, _rewritten)) for f in module.functions]
    tests = [dataclasses.replace(t, body=map_nodes(t.body, s.SStack, _rewritten)) for t in module.tests]
    return dataclasses.replace(module, functions=functions, tests=tests)
