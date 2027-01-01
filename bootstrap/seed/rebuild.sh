#!/bin/sh
# Rebuild cpu-lang's compiler from its seed, without Python (#262).
#
#   bootstrap/seed/rebuild.sh [DIR]      (DIR: where to build, ./seed-build by default)
#
# For this machine's target (uname -m): `as` assembles the seed's elfas.s once (elfas0), elfas0
# assembles the seed's ir.s (ir0). ir0 compiles bootstrap/ir.cl (ir1): the compiler of the sources,
# but compiled as the seed compiles (an older seed may write some code otherwise). ir1 compiles it
# again (ir2), ir2 once more (ir3): ir2 and ir3, their text and their executable, must be equal (the
# fixed point). Then elfas rebuilds itself: ir2 compiles bootstrap/elfas.cl with the seed's entry.cl
# (elfas1.s), elfas0 assembles it (elfas1), elfas1 assembles it again (elfas2): the same object, the
# same executable.
# Needs a POSIX sh, gzip, as, cc (only to link: -nostdlib -static) and cmp.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
case $(uname -m) in
    x86_64 | amd64) target=x86_64 ;;
    aarch64 | arm64) target=aarch64 ;;
    *) echo "graine : machine $(uname -m) inconnue (x86_64 ou aarch64)" >&2; exit 2 ;;
esac
seed=$here/$target
lib=$root/src/cpu_lang/lib
out=${1:-$PWD/seed-build}
AS=${AS:-as}
CC=${CC:-cc}
mkdir -p "$out"
out=$(cd "$out" && pwd)

say() { echo "graine ($target) : $*"; }
fail() { echo "graine ($target) : $*" >&2; exit 1; }

# link DIR OBJ EXE: as cpu-lang build links a program without the libc, from the folder of its
# object (ld writes the object's name into the symbol table: a fixed one)
link() {
    (cd "$1" && "$CC" -nostdlib -static -o "$3" "$2")
}

# assemble BY SOURCE NAME OBJ: SOURCE assembled by BY into NAME.o.d/OBJ.o, linked into NAME
assemble() {
    mkdir -p "$out/$3.o.d"
    (cd "$root" && "$1" "$2" -o "$out/$3.o.d/$4.o" --target "$target")
    link "$out/$3.o.d" "$4.o" "$out/$3"
}

compile() { # COMPILER SOURCE TEXT [ENTRY]
    if [ $# -gt 3 ]; then
        (cd "$root" && "$1" "$2" --lib "$lib" --target "$target" --asm --entry "$4") > "$3"
    else
        (cd "$root" && "$1" "$2" --lib "$lib" --target "$target" --asm) > "$3"
    fi
}

gzip -dc "$seed/elfas.s.gz" > "$out/elfas.s"
gzip -dc "$seed/ir.s.gz" > "$out/ir.s"

mkdir -p "$out/elfas0.o.d"
"$AS" "$out/elfas.s" -o "$out/elfas0.o.d/elfas.o"    # the one time as assembles
link "$out/elfas0.o.d" elfas.o "$out/elfas0"
say "elfas0 : elfas.s de la graine assemblé par as"

assemble "$out/elfas0" "$out/ir.s" ir0 ir
say "ir0 : ir.s de la graine assemblé par elfas0"

compile "$out/ir0" "$root/bootstrap/ir.cl" "$out/ir1.s"
assemble "$out/elfas0" "$out/ir1.s" ir1 ir
compile "$out/ir1" "$root/bootstrap/ir.cl" "$out/ir2.s"
assemble "$out/elfas0" "$out/ir2.s" ir2 ir
compile "$out/ir2" "$root/bootstrap/ir.cl" "$out/ir3.s"
assemble "$out/elfas0" "$out/ir3.s" ir3 ir
cmp -s "$out/ir2.s" "$out/ir3.s" || fail "ir2.s et ir3.s diffèrent ($out)"
cmp -s "$out/ir2" "$out/ir3" || fail "ir2 et ir3 diffèrent, pas leur texte ($out)"
say "point fixe : ir2 = ir3"
if cmp -s "$out/ir.s" "$out/ir2.s"; then
    say "ir2.s = ir.s de la graine (la graine est celle des sources)"
else
    say "ir2.s diffère de ir.s : les sources ont changé depuis la graine (bootstrap/seed/SOURCES)"
fi

compile "$out/ir2" "$root/bootstrap/elfas.cl" "$out/elfas1.s" "$seed/entry.cl"
assemble "$out/elfas0" "$out/elfas1.s" elfas1 elfas
assemble "$out/elfas1" "$out/elfas1.s" elfas2 elfas
cmp -s "$out/elfas1.o.d/elfas.o" "$out/elfas2.o.d/elfas.o" || fail "elfas0 et elfas1 n'assemblent pas le même objet ($out)"
cmp -s "$out/elfas1" "$out/elfas2" || fail "elfas1 et elfas2 diffèrent, pas leur objet ($out)"
say "elfas assemblé par lui-même : elfas1 = elfas2"
if cmp -s "$out/elfas.s" "$out/elfas1.s"; then
    say "elfas1.s = elfas.s de la graine"
else
    say "elfas1.s diffère de elfas.s : les sources ont changé depuis la graine"
fi
say "compilateur : $out/ir2, assembleur : $out/elfas1"
