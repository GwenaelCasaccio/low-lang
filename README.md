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
uv run cpu-lang sim   examples/dot.cl --compare  # second avis : llvm-mca (-mcpu=alderlake)
uv run cpu-lang bench examples/dot.cl          # mesure sur le CPU réel (compteurs PMU)
uv run cpu-lang uarch info vfmadd231ps         # coûts mesurés d'une instruction, toutes formes
uv run cpu-lang uarch import-uops              # régénère les données depuis uops.info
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
pas d'aliasing store→load.

### D'où viennent les coûts

Les uops, ports, latences et slots de renommage viennent des **mesures
d'[uops.info](https://uops.info)** (A. Abel et J. Reineke, licence
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)), extraites pour
Alder Lake P dans `src/cpu_lang/uarch/data/adl-p.json` (seulement les instructions
connues du langage). La forme exacte est choisie selon les opérandes : largeur
des registres et de la mémoire, taille de l'immédiat, mode d'adressage du `lea`.
La table manuelle (`uarch/golden_cove.py`) ne sert que de repli, et le rapport
indique combien d'instructions sont mesurées.

Ce que les mesures ont révélé (et que le modèle montre maintenant) :
- `add r64, imm` est **éliminé au renommage** sur Golden Cove (0 uop, latence 0) ;
- un load-op avec **adressage indexé** (`[b + i*4]`) est dé-laminé : 2 slots au renommage au lieu d'1 ;
- la chaîne accumulateur d'un `vfmadd231ps ymm, ymm, m256` coûte 4 cycles (llvm-mca en compte 6) ;
- `vaddps` : latence 2 (llvm-mca : 3).

## Valider le modèle

Le simulateur est l'outil de tous les jours ; ces deux commandes servent à
**calibrer** sa table de coûts.

**`sim --compare`** : un second modèle, sans permissions. Le même corps de boucle passe dans
`llvm-mca` (modèle `alderlake` de LLVM). On compare les cycles par itération, puis
la latence et le nombre d'uops instruction par instruction. Un désaccord désigne
une entrée suspecte dans l'un des deux modèles.

**`bench`** : la mesure réelle. Un harnais C appelle la fonction en lisant les compteurs PMU
(`perf_event_open`, espace utilisateur), épinglé sur un P-core, pour deux tailles.
La différence entre les deux annule le coût de l'appel, et le nombre exact
d'itérations se déduit des instructions retirées. Le banc vérifie aussi les
hypothèses du simulateur (miss L1D, mauvaises prédictions).

Ubuntu interdit par défaut les compteurs aux utilisateurs (`perf_event_paranoid = 4`).
Réglage permanent, à faire une fois :

```sh
echo 'kernel.perf_event_paranoid = 2' | sudo tee /etc/sysctl.d/60-perf.conf
sudo sysctl --system
```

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
                 uops_info.py costs.py      # import uops.info, choix de la forme mesurée
                 data/adl-p.json           # mesures uops.info (CC BY 3.0)
  sim/           lower.py  analysis.py  pipeline.py
  mca.py                                   # comparaison avec llvm-mca
  bench.py       harness.c                 # mesure PMU sur le CPU réel
  report.py      cli.py                    # rendu terminal (Rich), CLI (Typer)
```

## Feuille de route

- [x] Charger les coûts depuis uops.info au lieu de la table manuelle
- [x] Validation PMU : harnais de bench épinglé sur un P-core, comparaison simulé / mesuré
- [x] Second avis llvm-mca
- [ ] Compteurs par port (UOPS_DISPATCHED.*) pour valider la pression par port
- [ ] Simulateur de caches (L1/L2/L3, LRU) et profils d'accès déclarés
- [ ] Prédicteur de branchement (bimodal → gshare → TAGE) et profils de données (`@branch(...)`)
- [ ] Front-end : uop cache, LSD, limites de branchements pris, alignement
- [ ] Modèle Gracemont (E-cores de l'Alder Lake)
- [ ] Comparaisons signées dans `while`, labels et sauts libres, appels
- [ ] Vue interactive (Textual)
