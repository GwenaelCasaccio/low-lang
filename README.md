# cpu-lang

Un langage bas niveau pour x86-64 qui **rend la microarchitecture visible**.
L'objectif n'est pas de contrôler le CPU (sur x86, l'out-of-order, le renommage
et le prédicteur ne sont pas programmables), mais d'**avoir conscience** de ce
qu'il fait du code, et de le **simuler**.

> le code dit ce qu'il fait, le langage montre ce que le CPU en fait

```
fn sum(p: rdi, n: rsi) {
    var i: rax          // allocation explicite : une variable = un registre
    var acc: ymm0

    xor i, i
    vxorps acc, acc, acc

    @expect(cycles_per_iter <= 1.0)     // contrat de performance
    do {
        vaddps acc, acc, [p + i*4]
        add i, 8
    } while (i < n)

    vzeroupper
    ret
}
```

`cpu-lang sim` répond : **2.00 cycles/itération, `@expect` violé** ; goulot :
la chaîne `acc → acc` (latence de `vaddps` = 2 cycles sur Golden Cove) ;
conseil : multiplier par ≈4 le nombre d'accumulateurs. Le rapport affiche aussi
la pression par port, les fusions (micro/macro), les zero idioms et une
timeline cycle par cycle.

## Installation

Outils épinglés avec [mise](https://mise.jdx.dev) (Python 3.14 + uv) :

```sh
mise install      # Python + uv
mise run sync     # dépendances (uv sync)
```

## Utilisation

```sh
uv run cpu-lang check examples/dot.cl          # vérifications (registres, ABI, lectures avant écriture)
uv run cpu-lang asm   examples/dot.cl          # assembleur x86-64 (syntaxe Intel, GNU as)
uv run cpu-lang build examples/dot.cl -o dot.o # assemble avec GNU as
uv run cpu-lang sim   examples/dot.cl          # simulation + vérification des @expect
uv run cpu-lang sim   examples/dot.cl -t 3 -f dot_4acc   # timeline sur 3 itérations, une seule fonction
```

`sim` sort avec le code 1 si un `@expect` échoue (`--no-strict` pour l'éviter) :
les contrats de performance peuvent donc tourner en CI.

## Le langage (v0)

| Élément | Syntaxe |
|---|---|
| cible | `target x86_64 uarch golden_cove` |
| fonction | `fn nom(a: rdi, n: rsi) { ... }` : paramètres liés aux registres (ABI System V) |
| variable | `var acc: ymm0` : un nom = un registre physique, vérifié sans alias |
| instruction | mnémonique x86 Intel, opérandes = variables, registres, immédiats, `[base + index*k + disp]` |
| boucle | `do { ... } while (i < n)` → `cmp` + `jcc` (comparaison non signée) |
| contrat | `@expect(cycles_per_iter <= 1.5)`, `@expect(uops_per_iter <= 8)` |
| commentaire | `// ...` |

Vérifications : registres inconnus ou partagés, AVX-512 absent de la cible,
lecture avant écriture, registres callee-saved modifiés, `vzeroupper` manquant,
arité des instructions.

## Le simulateur

1. **Lowering en uops** (`sim/lower.py`) : micro-fusion load+op, macro-fusion
   `cmp+jcc`, zero idioms, move elimination, uops de load/store.
2. **Bornes analytiques** (`sim/analysis.py`) :
   - ports : borne exacte, max sur les ensembles de ports S de `uops(S) / |S|`
   - front-end : uops fusionnés / largeur de renommage
   - dépendances : chaîne portée par la boucle (flot de données, ressources infinies)
3. **Pipeline cycle par cycle** (`sim/pipeline.py`) : renommage in-order, ROB,
   dispatch out-of-order (le plus ancien prêt d'abord), retrait in-order.

Hypothèses actuelles : loads toujours en L1, branchements toujours prédits,
pas d'aliasing store→load. **Les coûts du modèle Golden Cove sont des
approximations** (`uarch/golden_cove.py`) à valider sur la machine.

## Développement

```sh
mise run check      # lint + mypy strict + tests
mise run fmt        # formatage ruff
mise run demo       # simule les exemples
```

Structure :

```
src/cpu_lang/
  grammar.lark   parser.py   syntax.py     # source → arbre syntaxique
  sema.py        ir.py       registers.py  # résolution des noms, vérifications → IR
  isa.py                                   # sémantique des instructions (lu/écrit, flags)
  codegen.py                               # IR → assembleur GNU (Intel)
  uarch/         model.py  golden_cove.py  # modèles de microarchitecture
  sim/           lower.py  analysis.py  pipeline.py
  report.py      cli.py                    # rendu terminal (Rich), CLI (Typer)
```

## Feuille de route

- [ ] Charger les coûts depuis uops.info (`instructions.xml`) au lieu de la table manuelle
- [ ] Validation PMU : harnais de bench + `perf stat` (épinglé sur un P-core avec `taskset`),
      comparaison simulé / mesuré
- [ ] Simulateur de caches (L1/L2/L3, LRU) et profils d'accès déclarés
- [ ] Prédicteur de branchement (bimodal → gshare → TAGE) et profils de données (`@branch(...)`)
- [ ] Front-end : uop cache, LSD, limites de branchements pris, alignement
- [ ] Modèle Gracemont (E-cores de l'Alder Lake)
- [ ] Comparaisons signées dans `while`, labels et sauts libres, appels
- [ ] Vue interactive (Textual)
