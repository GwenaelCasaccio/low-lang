"""Programs without the libc (#272): when nothing in a program or its imports is an `extern fn`,
`build` links it alone (-nostdlib -static), and the kernel starts it at an `@entry` function.

A program that writes no `@entry` gets one, written in cpu-lang and adapted to its `main`:
argc and argv passed as main takes them, main's result handed to exit_group. It is ordinary
source: `cpu-lang build` says it added it, and `entry_source` is what it compiles."""

from __future__ import annotations

from cpu_lang import syntax as s

EXIT_GROUP = {"x86_64": 231, "aarch64": 94}
ARGC_KINDS = ("i32", "u32", "i64", "u64")


class EntryError(Exception):
    pass


def libc_users(module: s.Module) -> list[str]:
    """The `extern fn` of the program and its imports: what only the libc defines."""
    return [f.name for f in module.externs]


def needs_entry(module: s.Module) -> bool:
    """A `main`, no `extern fn`, no `@entry` of its own: the kernel needs a place to start."""
    names = {f.name for f in module.functions}
    return "main" in names and not libc_users(module) and not any(f.entry for f in module.functions)


def entry_source(main: s.Function, target: str) -> str:
    """`@entry fn _start(...)` calling main as it is written: `main()` or `main(argc, argv)`
    (argc an i32, u32, i64 or u64), its result (an integer, or none: 0) as the exit code."""
    kinds = [p.kind for p in main.params]
    if kinds == []:
        args = ""
    elif len(kinds) in (2, 3) and kinds[0] in ARGC_KINDS and all(k == "ptr<ptr<u8>>" for k in kinds[1:]):
        argc = "argc" if kinds[0] == "u64" else f"{kinds[0]}(argc)"
        args = ", ".join([argc, "argv", "envp"][: len(kinds)])
    else:
        shown = ", ".join(f"{p.name}: {p.kind}" for p in main.params)
        raise EntryError(
            f"main({shown}) : sans libc, main prend () ou (argc: i32, argv: ptr<ptr<u8>>[, envp: "
            "ptr<ptr<u8>>]) ; sinon écris ton propre @entry fn _start"
        )
    if main.ret is None:
        body = f"    main({args})\n    syscall({EXIT_GROUP[target]}, 0)\n"
    elif main.ret in ARGC_KINDS or main.ret in ("u8", "i8", "u16", "i16"):
        body = f"    var code: {main.ret} = main({args})\n    syscall({EXIT_GROUP[target]}, code)\n"
    else:
        raise EntryError(f"main -> {main.ret} : le code de sortie est un entier (ou rien)")
    return (
        "\n// ajouté par cpu-lang build : le programme n'appelle pas la libc (nolibc.py)\n"
        "@entry\nfn _start(argc: u64, argv: ptr<ptr<u8>>, envp: ptr<ptr<u8>>) {\n" + body + "}\n"
    )
