#!/usr/bin/env bash
# Refait src/cpu_lang/lib/std/json.profile (cpu-lang pgo, #550) : std.json compte ses blocs en
# lisant le corpus du banc, sur les deux cibles (aarch64 sous qemu ailleurs que sur arm64). À
# relancer après toute modification de std.json : un profil qui ne correspond plus au source est
# une erreur de compilation.
#
#   bench/json/pgo.sh [DOSSIER]
#
# DOSSIER : où garder le corpus (défaut : ~/.cache/cpu-lang-json, le même que run.sh). CPU_LANG :
# la commande du compilateur (défaut : uv run cpu-lang).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
dir=${1:-$HOME/.cache/cpu-lang-json}
mkdir -p "$dir/corpus"
dir=$(cd "$dir" && pwd)
data=https://raw.githubusercontent.com/simdjson/simdjson-data/4197c425e857f0ec38e89822fdd0bd9ea21f4daf/jsonexamples
files="apache_builds canada citm_catalog github_events gsoc-2018 instruments marine_ik mesh mesh.pretty numbers random semanticscholar-corpus tree-pretty twitter twitterescaped update-center"
cd "$dir"
for f in $files; do [ -f "corpus/$f.json" ] || curl -sSfL -o "corpus/$f.json" "$data/$f.json"; done
grep ' corpus/' "$here/sha256.txt" | sha256sum -c --quiet
corpus=""; for f in $files; do corpus="$corpus $dir/corpus/$f.json"; done
cd "$root"
for target in x86_64 aarch64; do
    # shellcheck disable=SC2086
    ${CPU_LANG:-uv run cpu-lang} pgo bench/json/pgo.cl -m std.json --target $target $corpus
done
