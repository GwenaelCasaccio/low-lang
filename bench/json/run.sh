#!/usr/bin/env bash
# std.json contre simdjson (#156, #434) : le tableau de docs/json-contre-simdjson.md, d'un seul script.
#
#   bench/json/run.sh [DOSSIER]
#
# Télécharge simdjson 5.4.1 (amalgame de sa version publiée) et son corpus (simdjson-data, commit
# fixé), vérifie leurs sommes SHA-256, compile simdjson (g++ -O3 -march=native) et le banc, puis
# mesure sur un P-core et un E-core (Alder Lake : cpu_core et cpu_atom), ou sur le cœur 0 ailleurs.
# DOSSIER : où garder les téléchargements (défaut : ~/.cache/cpu-lang-json). CPU_LANG : la commande
# du compilateur (défaut : uv run cpu-lang). Rien d'autre ne doit
# tourner : la mesure épingle un cœur, et un frère SMT chargé double les cycles.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
dir=${1:-$HOME/.cache/cpu-lang-json}
mkdir -p "$dir/corpus"
dir=$(cd "$dir" && pwd)
release=https://github.com/simdjson/simdjson/releases/download/v5.4.1
data=https://raw.githubusercontent.com/simdjson/simdjson-data/4197c425e857f0ec38e89822fdd0bd9ea21f4daf/jsonexamples
files="apache_builds canada citm_catalog github_events gsoc-2018 instruments marine_ik mesh mesh.pretty numbers random semanticscholar-corpus tree-pretty twitter twitterescaped update-center"
cd "$dir"
for f in simdjson.h simdjson.cpp; do [ -f "$f" ] || curl -sSfL -o "$f" "$release/$f"; done
for f in $files; do [ -f "corpus/$f.json" ] || curl -sSfL -o "corpus/$f.json" "$data/$f.json"; done
sha256sum -c --quiet "$here/sha256.txt"

cxx=${CXX:-g++}
flags="-O3 -std=c++17 -march=native"
[ -f simdjson.o ] || $cxx $flags -c simdjson.cpp -o simdjson.o
target=x86_64; [ "$(uname -m)" = aarch64 ] && target=aarch64
(cd "$root" && ${CPU_LANG:-uv run cpu-lang} asm bench/json/schema.cl --target $target -o "$dir/schema.s" > /dev/null)
cc -c schema.s -o schema.o
$cxx $flags -I. "$here/harness.cc" schema.o simdjson.o -o harness

corpus=""; for f in $files; do corpus="$corpus corpus/$f.json"; done
if [ -f /sys/devices/cpu_atom/cpus ]; then
    cores="$(cut -d- -f1 /sys/devices/cpu_core/cpus | cut -d, -f1):0 $(cut -d- -f1 /sys/devices/cpu_atom/cpus | cut -d, -f1):1"
else
    cores="0:0"
fi
echo "simdjson 5.4.1 ($($cxx --version | head -1), $flags) ; cpu-lang $(git -C "$root" rev-parse --short HEAD)"
echo "$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2-)"
for c in $cores; do
    cpu=${c%:*}; atom=${c#*:}
    name=P-core; [ "$atom" = 1 ] && name=E-core; [ "$target" = aarch64 ] && name=$(uname -m)
    echo; echo "### $name (cpu $cpu)"
    echo; echo "Étage 1 (positions, UTF-8 vérifié)"; echo; ./harness "$cpu" "$atom" stage1 $corpus
    echo; echo "Document entier : bande de cpu-lang contre DOM de simdjson"; echo; ./harness "$cpu" "$atom" dom $corpus
    echo; echo "Lecture selon un schéma contre On-Demand"; echo; ./harness "$cpu" "$atom" schema corpus/twitter.json corpus/citm_catalog.json
done
# JSON Lines : un thread par cœur physique (le premier processeur de chacun), 1, 2, 4 puis tous
phys=$(lscpu -p=CPU,CORE | grep -v '^#' | awk -F, '!seen[$2]++ {print $1}' | paste -sd,)
count=$(echo "$phys" | tr ',' '\n' | wc -l)
echo; echo "### JSON Lines (cpu-lang : un thread par cœur physique ; simdjson parse_many : un thread)"; echo
head=1
for t in $(printf '1\n2\n4\n%s\n' "$count" | sort -nu); do
    [ "$t" -gt "$count" ] && continue
    list=$(echo "$phys" | cut -d, -f1-"$t")
    if [ $head = 1 ]; then ./harness "$list" 0 lines corpus/twitter.json corpus/canada.json; head=0
    else ./harness "$list" 0 lines corpus/twitter.json corpus/canada.json | tail -n +3; fi
done
