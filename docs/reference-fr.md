# cpu-lang : référence (en français)

> Ceci est la référence complète, en français. Pour commencer : le [README](../README.md) (anglais) et le [tutoriel](tutorial/README.md).

[![CI](https://github.com/GwenaelCasaccio/low-lang/actions/workflows/ci.yml/badge.svg)](https://github.com/GwenaelCasaccio/low-lang/actions/workflows/ci.yml)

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
uv run cpu-lang expand examples/expr.cl -f dot # le dépliage, couche par couche, jusqu'à l'assembleur
uv run cpu-lang build examples/dot.cl -o dot.o # fichier objet (GNU as), à lier avec du C
uv run cpu-lang build examples/hello.cl -o hello && ./hello  # avec un main : exécutable (cc, libc)
uv run cpu-lang build examples/cat.cl -o cat && ./cat README.md  # aucun extern fn : sans libc, statique
uv run cpu-lang layout examples/structs.cl     # disposition mémoire : structs, globales, piles
uv run cpu-lang sim   examples/dot.cl          # simulation + vérification des @expect
uv run cpu-lang sim   examples/dot.cl -t 3 -f dot_4acc   # timeline sur 3 itérations, une seule fonction
uv run cpu-lang sim   examples/dot.cl --compare  # second avis : llvm-mca (-mcpu=alderlake)
uv run cpu-lang sim   examples/stream.cl --data n=1000000   # simulation des caches pour cette taille
uv run cpu-lang sim   examples/stream.cl --no-prefetch --cold  # sans prefetcher, cache froid
uv run cpu-lang tui   examples/branch.cl       # vue interactive (Textual)
uv run cpu-lang explore examples/expr.cl -f dot --set U=1,2,4,8 --per "8*U"  # compare des planifications
uv run cpu-lang bench examples/dot.cl          # mesure sur le CPU réel (compteurs PMU, ou TSC sans droits)
uv run cpu-lang profile examples/luavm.cl fib.lbc   # le programme réel sous perf, ses cycles par boucle
uv run cpu-lang pgo prog.cl ARGS...           # compte les passages de chaque bloc : prog.profile, lu ensuite
uv run cpu-lang advise examples/advise.cl      # réécritures proposées, gain simulé, vérifiées ; --apply N
uv run cpu-lang uarch info vfmadd231ps         # coûts mesurés d'une instruction, toutes formes
uv run cpu-lang uarch import-uops              # régénère les données depuis uops.info
```

`tui` liste les boucles du fichier à gauche ; les onglets montrent le résumé, les ports,
la timeline, les branchements, la mémoire et le code exécuté (adresses, tailles, appelés).
Touches : `u` change de microarchitecture, `p` de prédicteur, `f` de source front-end,
`+`/`-` allongent ou raccourcissent la timeline, `r` recharge le fichier après une modification,
`q` quitte. La simulation tourne dans un thread : la vue reste réactive.

`sim` sort avec le code 1 si un `@expect` échoue (`--no-strict` pour l'éviter) :
les contrats de performance peuvent donc tourner en CI. Un contrat peut aussi porter sur la
raison du coût, pas seulement sur sa valeur :

```
@expect(bottleneck == frontend)       // ports, frontend, dependances, memoire, branchements
@expect(cycles_per_element <= 0.11)   // boucles générées (sum, max, min, for) : élém./itér. connu
@expect(spills_per_iter == 0)         // aucun accès à une variable évincée en pile
@expect(footprint_kib <= 48)          // données touchées par un appel (avec @data) : tient en L1d
```

Le même contrat peut tenir sur un cœur et non sur l'autre : `mul` déroulé 2 fois est limité
par le front-end sur Golden Cove, par les ports sur Gracemont. Un contrat peut donc viser un
type de cœur ; sans préfixe, il vaut pour tous :

```
@expect(golden_cove: bottleneck == frontend)
@expect(gracemont: bottleneck == ports)
@expect(cycles_per_element <= 0.25)        // sur les deux
```

`cpu-lang sim --uarch all` simule chaque boucle sur chaque modèle et vérifie chaque contrat
sur son cœur ; sur un seul modèle, le rapport signale les contrats d'un autre cœur non vérifiés.

**Ce que la boucle porte d'un tour à l'autre.** Le cœur exécute dans le désordre tout ce qui
ne dépend pas du tour précédent ; seules les variables portées (lues avant d'être écrites dans
le tour) le freinent. On les déclare, et le simulateur vérifie :

```
@carries(i, acc)              // ce que le tour passe au suivant, rien d'autre
@expect(carried(acc) <= 2)    // la valeur de acc arrive au plus 2 cycles plus tard à chaque tour
```

`@carries` échoue en nommant ce qui est vraiment porté (`obtenu i, s, t`) : une variable
oubliée dans une réécriture (`t = t * s`) fait une chaîne de plus. `carried(x)` est la
latence de la chaîne qui passe par x, sur le cœur simulé : `carried(acc)` vaut 4 pour une
chaîne de `vfmadd231ps` sur Golden Cove, 2 pour une chaîne de `fmla` sur le Neoverse N2
(l'accumulateur y arrive en avance), et `carried(i)` 0 sur Golden Cove, qui fait `add rax, 4`
au renommage.

**Deux pointeurs, une même mémoire.** `@data(b = a, b.offset = 8)` place `b` dans le tampon
de `a`, un élément plus loin : `b[i] = a[i] + 1` relit alors à chaque tour ce que le tour
précédent vient d'écrire. Le simulateur suit les adresses : le transfert store → load entre
dans la borne de dépendances (6 cycles par tour au lieu de 1 sur Golden Cove), `@carries`
nomme `memoire`, et `cpu-lang bench` passe au programme deux pointeurs dans le même tampon.
À l'inverse, `dst: ptr<f32> noalias` déclare qu'aucun autre paramètre n'atteint la mémoire
de `dst` : un `@data` qui fait se chevaucher les deux zones est une erreur (comme
`align N` contre `a.offset`).

**Ce que fait le renommage.** Un même registre physique porte plusieurs noms (`al`, `ax`,
`eax`, `rax` ; `s0`, `d0`, `q0`, `v0`) : une écriture partielle garde le reste, donc le lit.
Trois métriques le montrent :

```
@expect(merges_per_iter == 0)       // mov cl, [..] fusionne avec rcx (movzx ecx : non)
@expect(false_deps_per_iter == 0)   // vcvtsi2ss xmm1, xmm1, rcx attend l'ancien xmm1 (sauf vxorps avant)
@expect(eliminated_per_iter >= 1)   // uops faits au renommage : idiomes zéro, mov, add rax, 1
```

Une conversion sans `vxorps` devant fait une chaîne d'un tour au suivant : 9 cycles par tour
au lieu de 2 dans le test de `tests/test_annotations.py`, et le rapport le dit. Sur aarch64,
écrire `w9` ou `s16` efface le reste du registre : ni fusion ni fausse dépendance.

**La fenêtre d'exécution.** Ce que le cœur garde en vol, mesuré sur la simulation :

```
@expect(in_flight >= 10)        // tours entre leur renommage et leur retrait (loi de Little)
@expect(rob_full_per_iter == 0) // cycles où le renommage attend une place dans le ROB
@expect(mlp >= 4)               // défauts du L1 en vol ensemble (1 : un à la fois)
@expect(fused_per_iter >= 1)    // paires cmp + jcc fusionnées (Golden Cove ; aucune sur le N2)
```

Sur 8 Mio lus au hasard, `j = a[j]` (chaque adresse vient du load précédent) n'a jamais
qu'un défaut en vol (`mlp` 1) ; `s += a[a[i]]` connaît ses adresses d'avance : Golden Cove
garde environ 47 tours en vol (512 uops dans le ROB) et 15 défauts ensemble, le N2 17 tours
(160 uops) et 10 défauts.

## Le langage (v0)

| Élément | Syntaxe |
|---|---|
| cible | `target x86_64 uarch golden_cove` |
| fonction | `fn nom(a: rdi, n: rsi) { ... }` : paramètres liés aux registres (ABI System V) |
| variable | `var acc: ymm0` : un nom = un registre physique, vérifié sans alias |
| variable typée | `var acc: f32x8 = 0` (registre choisi par l'allocateur), `var i: i64 in rcx` (type + registre) ; paramètres `fn f(p: ptr, n: i64)` |
| planification | `schedule dot8 = dot(U = 8)` : la fonction avec d'autres valeurs de ses constantes comptime de tête |
| équivalence | `@same_as(dot_4acc)` avant fn : le coût de la version écrite à la main, simulé boucle par boucle et mesuré par appel |
| répétition | `comptime U = 4`, `comptime for k in 0..U { var acc#k: f32x8 = 0 }` : copié à la compilation ; `acc#r#q` → `acc1_0`, `acc#r#0` → `acc1_0` (un nombre vaut pour lui-même) |
| alignement des boucles | `@align_loops(32)` avant `fn` : chaque boucle de la fonction commence sur une frontière de 32 octets (16 par défaut ; 16, 32 ou 64), dans l'assembleur et dans la disposition simulée ; x86-64 |
| pointeur typé | `a: ptr<f32>`, `a[i + 8]` → `[a + i*4 + 32]` ; `a: ptr<f32> align 32` (hypothèse vérifiée) ; `dst: ptr<f32> noalias` (aucun autre paramètre n'atteint sa mémoire) |
| réduction | `s = sum(i in 0..n, unroll = U) a[i] * b[i]` (ou `max`, `min`), `k = count(i in 0..n) a[i] > b[i]` : boucle principale, `hsum`, reste générés |
| élément par élément | `for i in 0..n, unroll = U { c[i] = a[i] * b[i] }` : boucle vectorielle + reste générés |
| expression | `acc += x * [b + i*4]`, `h = (h ^ k) * 31 + (k >> 7)`, `[p + 8] += 1` ; voir « Couche haut niveau » |
| instruction | mnémonique x86 Intel, opérandes = variables, registres, immédiats, `[base + index*k + disp]` |
| boucle | `do { ... } while (i < n)` → `cmp` + `jcc` (non signé : `jb`) ; `while (signed i < n)` → `jl` |
| contrat | `@expect(cycles_per_iter <= 1.5)`, `cycles_per_element`, `uops_per_iter`, `l1_misses_per_iter`, `mispredicts_per_iter`, `spills_per_iter`, `footprint_kib`, `useful_bytes_ratio`, `dtlb_misses_per_iter`, `page_walks_per_iter`, `store_forwards_per_iter`, `false_sharing_per_iter`, `races_per_iter`, `atomics_per_iter`, `rc_ops_per_iter`, `own_lines`, `publishes(data before flag)`, `in_register(pc, op)`, `dispatch_instrs`, `held`, `lock_shared_lines`, `scaling`, `bottleneck == ports` ; code : `code_lines`, `code_uops`, `branch_sites`, `l1i_misses_per_iter`, `frontend == lsd` ; ce qui est porté : `carried(acc) <= 2`, `@carries(i, acc)` |
| saut libre | `fin:` puis `jne fin`, `jmp fin` ; `@branch(taken = 5%)` devant un saut conditionnel ; un saut vers un label hors de la boucle la termine |
| fonction typée | `fn sq(x: f32) -> f32 { return x * x }`, `y = sq(a[i])`, `f(a, n)` : arguments et résultat System V ; `ret` (et `vzeroupper` si des ymm servent) implicites en fin de fonction |
| appel à la main | `call f` (fonction du même fichier), `push`/`pop`, `ret` |
| condition | `if (x >= 128) { ... } else { ... }` → `cmp` + saut inverse ; `else if`, `&&`, `\|\|`, `!` ; `@branch(taken = 30%)` ou `@branch(pattern = "TTN")` ; `@branch(check)` : une vérification écrite, jamais prise, comptée par `checks_per_iter` |
| types | `u8 u16 u32 u64 i8 i16 i32 i64 bool f32 f64`, vecteurs `f32x8`..., `ptr<T>` ; conversions `u8(x)`, `f32(i)`, `i64(f)` ; `b = x < y` (setcc) ; `if (b)` |
| données | `const N = 64`, `const T: [u8; 4] = [1, 2, 3, 4]`, `const MSG = "salut"` (.rodata), `global hits: u64 = 0` (.data/.bss), `var buf: [f32; 64]` (pile) |
| littéraux | `x * 0.5` (constante en .rodata : `dword`/`qword`, ou le vecteur entier, plié dans l'instruction), `x = 0.0` (vxorps), `puts("texte")` (tableau anonyme, son adresse) |
| programme | `extern fn puts(s: ptr<u8>) -> i32`, `extern fn printf(f: ptr<u8>, ...) -> i32` (libc) ; `fn main() -> i32` ; `cpu-lang build` → exécutable, lignes du `.cl` pour gdb |
| struct | `struct P { x: f32, y: f32 }` (disposition C) ; `p: ptr<P>`, `p[i].x`, `p += 1` (avance de `sizeof(P)`) ; `var ps: [P; 8]` |
| division | `q = a / b`, `r = a % b`, `x /= n` : `div`/`idiv` (rdx:rax) ; par une constante, signée ou non, jamais : par 2^k `shr`/`and` (signé : `sar` corrigé), sinon une multiplication par l'inverse ; flottants : `vdivss`/`vdivps` |
| contrôle | `while (c) { ... }`, `for (i = 0; i < n; i += 1) { ... }`, `break`, `continue` ; blocs d'une ligne : `if (x > K) { x = K }` |
| données | `@data(n = 1000000, a = uniform(0, 255))` avant `fn` : valeurs des paramètres et contenu des tableaux (`uniform`, `sorted`, `const`, `ramp`) ; `@data(code = PROG)` : le paramètre pointe sur un tableau global initialisé |
| commentaire | `// ...` |

Vérifications : registres inconnus ou partagés, AVX-512 absent de la cible,
lecture avant écriture, registres callee-saved modifiés, arité des instructions.
`vzeroupper` est ajouté avant chaque `ret` quand la fonction utilise des ymm (sauf si elle
renvoie un vecteur 256 bits : avertissement).

### Couche haut niveau : types, allocation, expressions

Le langage bas niveau reste le socle : chaque expression se traduit en instructions par
des **règles fixes** (pas d'optimiseur), et le résultat est montré à côté de la source.
`examples/expr.cl` réécrit `sum`, `dot_4acc` et `dot_8acc` ainsi, et obtient les mêmes cycles
(vérifié par `@same_as(dot_4acc)`, voir [le critère d'admission](#critère-dadmission-du-haut-niveau--same_as)).

```
fn dot(a: ptr, b: ptr, n: u64) {        // a → rdi, b → rsi, n → rdx (ABI System V)
    var i: u64 = 0                      // i → rax : xor eax, eax
    var acc0: f32x8 = 0                 // acc0 → ymm0 : vxorps
    var x: f32x8
    do {
        x = [a + i*4]                   // vmovups x, [a + i*4]
        acc0 += x * [b + i*4]           // vfmadd231ps acc0, x, [b + i*4]
        ...
```

- **Types** : `u64`, `i64`, `ptr` (entiers 64 bits) ; `f32x4`, `f32x8`, `f64x2`, `f64x4`
  (vecteurs) ; `f32`, `f64` (scalaires : voie 0 d'un xmm, formes `vaddss`, `vfmadd231sd`,
  `vmovss`). Une comparaison avec un `i64` est signée (`jl`) ; `>>` sur un `i64` est `sar`.
- **Pointeurs typés** : `a: ptr<f32>` (éléments `u8` … `u64`, `i8` … `i64`, `f32`, `f64`) ;
  `a[i + 8]` est l'élément i + 8 et se traduit en `[a + i*4 + 32]`. L'indice est affine (`i`,
  `i + k`, `2*i + c`, constantes comptime comprises) avec une seule variable ; l'échelle doit
  être 1, 2, 4 ou 8 octets. Vérifié : charger `a[i]` (f32) dans un `f64x4` est une erreur, un
  entier 64 bits ne se lit que depuis des `u64`/`i64` (pas de `movzx` caché). `a[i]` sans
  espace ; `[a]` reste un accès mémoire brut.
- **`hsum(v)`** : somme des voies d'un vecteur, en séquence fixe sans modifier `v` :
  f32x8 → `vextractf128`, `vaddps`, `vmovhlps`, `vaddps`, `vmovshdup`, `vaddss` (3 niveaux) ;
  f64x4 → `vextractf128`, `vaddpd`, `vunpckhpd`, `vaddsd`. Le résultat est un `f32`/`f64`.
  `hmax(v)` et `hmin(v)` suivent la même séquence avec `vmaxps` / `vminps`.
- **`max(a, b)`, `min(a, b)`** : sur des flottants, voie par voie (`vmaxps`, `vminss`…) ;
  sur un entier, sans branchement : `mov`, `cmp`, `cmov` (`cmova` / `cmovb` en non signé,
  `cmovg` / `cmovl` en signé ; `cmp` + `csel` sur aarch64). Pas de mauvaise prédiction, mais
  le `cmov` est sur la chaîne de dépendances : le simulateur le montre. `cmov` ne prend pas
  d'immédiat, une constante (`min(x, 100)`) passe par un registre. Les vecteurs d'entiers
  n'ont pas encore `min` / `max` (`vpminud`…).
- **`sqrt(x)`, `floor(x)`, `ceil(x)`, `round(x)`, `trunc(x)`, `fma(a, b, c)`** (#631) : sur un
  `f32`, un `f64` ou un vecteur de flottants, une instruction chacune. `vsqrtsd` / `vsqrtps`,
  `vroundsd` / `vroundps` (mode 9, 10, 8, 11), `vfmadd231` ; `fsqrt`, `frintm`, `frintp`, `frintn`,
  `frintz`, `fmadd` / `fmla` sur aarch64. `round` va au plus proche, à égalité vers le pair (2,5 → 2,
  comme `roundeven` en C, pas `round`). `fma(a, b, c)` vaut `a * b + c` en un seul arrondi sur les
  deux cibles ; écrit `a * b + c`, x86-64 fusionne aussi mais pas aarch64 (#632).

- **Décalages en voies** (#628) : `v << k` et `v >> k` sur `i64x4`, `i32x8` (`i64x2`, `i32x4` sur
  aarch64), `k` une constante : `vpsllq` / `vpsrlq` (`vpslld` / `vpsrld`), `shl` / `ushr` sur NEON.
  `>>` fait entrer des zéros dans chaque voie, comme sur un `u64`, même pour un type `i` : AVX2 n'a
  pas de `vpsraq`. Une rotation s'écrit `(v << 7) | (v >> 57)`, un produit par 5 `v + (v << 2)`.
- **`select(c, x, y)`** : `x` si la comparaison `c` tient, sinon `y`, entre entiers ou pointeurs :
  `at = select(y < x, mid, at)`. Toujours `cmp` et `cmov` (`csel` sur aarch64), jamais un saut :
  **les deux valeurs sont calculées**. `c` est une comparaison ou un `bool` ; entre flottants, elle
  passe par un `bool` (`setcc`). Une comparaison ne s'écrit en argument que là. À préférer à un `if`
  quand le hasard décide (recherche binaire) ; un saut bien prédit coûte moins qu'un `cmov` sur la
  chaîne de dépendances. Entre flottants ou vecteurs (#381), `x` et `y` des `f32`, des `f64` ou des
  vecteurs de flottants ou d'entiers de 32 / 64 bits, `c` une comparaison de flottants aux voies de
  même largeur : `vcmp` puis `vblendv` (`fcmp` + `fcsel`, `fcmgt` + `bit` sur aarch64), voie par voie
  sur un vecteur. Avec un NaN, la comparaison est fausse (`y`), sauf `!=`.
- **`bitcast(x)`** (#381) : les bits de `x` lus dans le type de l'expression, autant de bits, un
  flottant et un entier : `var b: u64 = bitcast(x)` (`x: f64`), `var k: i64x4 = bitcast(v)`
  (`v: f64x4`) et retour. `vmovq` / `vmovd` (`fmov` sur aarch64) entre un flottant et un registre
  général ; aucune instruction entre vecteurs (le même registre, lu en d'autres voies). Une
  constante entière dans des voies d'entiers, `k + 1000` sur un `i64x4`, est lue en mémoire comme
  une constante flottante (la même valeur dans chaque voie).
- **Rotation** : `rotl(T, x, k)`, `rotr(T, x, k)` (`std.int`), ou écrite
  `(x << (k & 63)) | (x >> ((64 - k) & 63))` (31 et 32 sur un `u32`), est une instruction. Compte
  constant : `rorx`, `ror`. Compte variable : `rol r, cl` sur x86, `ror` par un registre (`rorv`) sur
  aarch64, après l'opposé du compte vers la gauche. `cl` est le seul registre possible : l'allocateur
  en écarte les autres variables vivantes à cet endroit ; s'il est pris quand même, deux décalages.
  Mesuré sur un i7-1260P, en chaîne : 1,07 cycle par rotation sur le P-core (2 micro-opérations) et
  1,06 sur l'E-core, contre 3,5 et 2,1 pour les deux décalages et leurs masques. Sous
  `overflow(check)`, l'expression écrite à la main reste telle quelle (`64 - k` y est vérifié).
- **`splat(x)`** : un scalaire `f32`/`f64` copié dans toutes les voies (`vbroadcastss ymm, xmm`,
  ou depuis la mémoire si `x` est en pile : le port de load diffuse).
- **Allocation** : les paramètres typés prennent les registres System V dans l'ordre ; les
  variables typées prennent, dans l'ordre de déclaration, le premier registre caller-saved
  (rax, rcx, rdx, rsi, rdi, r8-r11, puis xmm/ymm 0-15) que la fonction ne nomme nulle part.
  `check` et le rapport affichent l'allocation (`acc0 → ymm0`). Les fonctions appelées sont analysées d'abord : l'allocateur
  évite les registres qu'elles écrivent (transitivement, sauf ceux sauvegardés par push/pop).
- **Durées de vie** : chaque variable est vivante de sa première à sa dernière occurrence
  (une déclaration sans valeur ne compte pas). Si cet intervalle touche une boucle, il la
  couvre en entier (la valeur repasse par le retour de boucle), sauf quand la variable n'est
  pas utilisée avant la boucle et y est d'abord écrite par une instruction exécutée à chaque
  itération (pas sous un `if`) : chaque itération repart de zéro. Deux variables jamais
  vivantes ensemble peuvent partager un registre ; le partage n'a lieu que sous pression (les
  allocations sans pression ne changent pas), et un paramètre rend son registre après sa
  dernière lecture. `gemm_blocked` : `pb` reprend rsi quand `b` ne sert plus ;
  `gemm_general` : 8 variables en pile au lieu de 11. Une fonction avec des labels ou des
  sauts à la main garde l'ancienne règle (tout est vivant partout).
- **Registres callee-saved** : quand les registres entiers caller-saved manquent, les variables
  utilisées dans une boucle prennent rbx, rbp, r12-r15 (les plus utilisées d'abord), avec un
  `push` à l'entrée et un `pop` avant chaque `ret`, visibles dans l'assembleur : deux
  instructions par appel au lieu d'accès mémoire à chaque itération. Une variable utilisée
  seulement hors des boucles va en mémoire. Il n'y a pas de registre vecteur callee-saved en
  System V.
- **Spill visible** : quand une classe de registres déborde, les variables **les moins
  utilisées** vont en mémoire (chaque occurrence compte 8^profondeur de boucle ; à égalité, la
  dernière déclarée), et un registre de la classe reste libre pour les calculs. Dans une
  fonction feuille, elles vont dans la zone rouge System V (`f7 → [rsp - 24] (pile)`, 128 octets
  sous `rsp`, sans ajuster `rsp`) ; si la fonction fait des `call` ou si la zone rouge ne
  suffit pas, dans un cadre de pile : `sub rsp, N` à l'entrée, `add rsp, N` avant chaque `ret`,
  N choisi pour que `rsp` reste aligné sur 16 aux appels (`s → [rsp + 16] (pile)`).
  Les expressions les lisent et les écrivent en place (`add qword ptr [rsp - 24], i`) ou via ce
  registre. Le simulateur relie chaque relecture au store précédent du même emplacement
  (transfert store→load) : une somme dont l'accumulateur part en mémoire passe de 1 à 7 c/itér.
  (≈ 5-6 sur le vrai cœur : approximation, latence du store + latence du load). Un pointeur ou
  un indice en mémoire sert quand même d'adresse : il est d'abord chargé dans un registre
  temporaire (`mov r11, qword ptr [rsp - 40]` puis `mov [r11 + rax*8], rcx`), une adresse
  x86 ne lisant que des registres ; un load de plus par accès, visible dans l'assembleur.
  **Rematérialisation** : le pointeur d'un tableau global (`G`, l'adresse de la globale) ne
  change jamais ; en mémoire, il est recalculé au lieu d'être relu (`lea r9, [rip + G]`, sans
  accès mémoire), à condition de ne jamais être réaffecté. Une instruction
  écrite à la main ne peut pas utiliser une variable en mémoire (certaines formes x86 refusent
  la mémoire) ; pas de spill dans une fonction qui fait des `push`/`pop` (ils déplacent `rsp`).
  `explore` en tient compte : `dot` avec U = 16 garde 15 accumulateurs en registre, 2 en pile,
  et coûte plus par élément que U = 8.
- **`@expect(in_register(pc, w, op))`** : un contrat sur l'allocation, devant `fn` (après
  `@data` s'il y en a) ou devant une boucle. Il est vérifié à la compilation et ne change pas
  le code produit. Chaque variable nommée doit tenir dans un registre pendant toute la
  fonction : elle ne doit pas être en mémoire, ni sauvée autour d'un appel. Sinon, l'erreur
  donne l'emplacement et la raison :

  ```
  @expect(in_register(v0, cold)) : 'cold' évincée en pile ([rsp - 40]) : utilisée hors des
    boucles seulement : les registres vont d'abord aux variables des boucles (v0 (rax), ...)
  @expect(in_register(x)) : 'x' évincée en pile ([rsp + 0]) : vivante à travers l'appel à
    gc_step : aucun registre vecteur ne survit à un appel (System V)
  ```

  Les autres raisons possibles : plus de registre libre (les variables qui passent avant sont
  nommées, avec leur registre), les registres préservés pris par d'autres variables vivantes à
  travers un appel, ou une adresse prise (`&x`). Sur aarch64, les variables entières et les
  flottants scalaires prennent x19 à x28 et d8 à d15 pour traverser un appel, sinon d'abord les registres
  d'arguments et v16 à v31. Quand ils ne suffisent pas, ces registres
  vont aux variables les plus utilisées, comme sur x86, et les autres vont en pile. Un vecteur y
  est sauvé en pile autour des appels qu'il traverse. Le contrat a d'abord trouvé ce défaut dans la
  fonction `run` de `examples/regvm.cl` : sur aarch64, `w` et `op`, les plus chauds de
  l'interpréteur, étaient en pile, parce que les registres allaient aux dix premières variables
  déclarées.
- **`@hot(hits, i, a)`** devant `fn` : ces variables ne sont jamais évincées. Sur x86, elles
  passent d'abord pour les registres, préservés compris, mais seulement si l'allocation
  normale en laissait une en pile : sans ce besoin, ou sans `@hot`, rien ne change. Sur
  aarch64, elles prennent x19 à x28 (ou d8 à d15) avant les autres. C'est vérifié comme
  `in_register`, et `@hot` est refusé s'il nomme plus de variables qu'il n'y a de registres
  pour les garder. Le cas typique, `examples/hot.cl` : un chemin rare (un `if` jamais vrai,
  avec un appel externe) nomme huit variables trois fois chacune, alors que le chemin de chaque
  tour n'en nomme que quatre. Le classement par occurrences donne les six registres préservés
  au chemin rare. Cycles par tour sur un i7-1260P :

  | `examples/hot.cl` | P-core simulé / mesuré | E-core simulé / mesuré |
  |---|---|---|
  | `quiet` : `hits`, `i`, `a` en pile | 8 / 4,05 | 8 / 5,01 |
  | `quiet_hot` : `@hot(hits, i, a, n)` | 2 / 1,22 | 2 / 2,12 |

  La version en pile est surestimée, parce que le simulateur compte trop cher le transfert
  store→load (voir « Spill visible »). Sur le N2, la simulation donne 6 puis 2. Dans
  `examples/regvm.cl`, `@hot(pc, w, op, a, b, c, s, code)` dit l'intention et la fait vérifier.
  Il ne change rien sur x86, où tout tenait déjà. Sur aarch64, le dispatch ne passe plus par la
  pile : 8,03 cycles simulés par instruction interprétée avant, 6,06 après. Le choix des
  registres par usage obtient le même résultat sans `@hot`.
- **`@cold`** devant un `if` : le bloc `then` est rare. Le compilateur en tire trois choses :
  - le bloc est placé après le code de la fonction, et le chemin de chaque tour continue tout
    droit (`je .L…_cold0`, non pris) ;
  - ses occurrences pèsent 64 fois moins dans le classement des variables ;
  - ses appels ne réservent plus de registre préservé. Une variable qui vit à travers l'appel
    reste dans son registre, même s'il est caller-saved, et le bloc la sauve dans le cadre
    autour de l'appel, lui seul (`mov qword ptr [rsp + 24], rax` … `call` …
    `mov rax, qword ptr [rsp + 24]`).

  Dans `examples/hot.cl`, `quiet_cold` obtient le gain de `quiet_hot` sans nommer de
  variable : 1,25 cycle par tour sur le P-core, 2,11 sur l'E-core. Le simulateur suit un bloc
  froid quand la boucle y saute, puis revient avec elle. Il prête au chemin qui ne saute plus
  par-dessus le bloc un avantage que la machine ne montre pas : 1 et 1,2 cycles simulés. Sur
  aarch64, seule la disposition change, parce que les variables y sont toujours dans des
  registres préservés.
- **`@expect(dispatch_instrs <= N)`** sur une boucle d'interpréteur : les instructions
  exécutées entre la fin d'un gestionnaire et le saut vers le suivant. C'est le chiffre clé
  de l'interpréteur de LuaJIT, 3 ou 4 instructions. Pour chaque saut indirect de la boucle,
  le chemin est relu dans le code produit :
  - `goto (op) TABLE` : l'opcode, sa borne, la table, le saut ;
  - un `match` `@threaded` : la copie après chaque bras (latch, test de boucle recopié,
    instructions avant le `match`, dispatch) ;
  - une boucle `match` : le saut à la fin du `match`, le latch, le test de boucle, puis, au
    tour suivant, ce qui précède le `match` et son dispatch.

  Le plus long chemin compte, et le résultat nomme ses instructions. Les trois formes de
  `examples/vm.cl` donnent :

  | forme | x86 | aarch64 |
  |---|---|---|
  | `match` | 10 | 10 |
  | `@threaded` | 9 | 9 |
  | `goto` | 7 | 8 |

  Sur x86, `goto` coûte `movzx, cmp, ja, lea, movsxd, add, jmp`. La borne (`cmp, ja`) et la
  table relative (`lea, movsxd, add`, 32 bits par entrée, comme gcc en code indépendant de la
  position) en font cinq ; LuaJIT n'a ni l'une ni l'autre. Sur aarch64, `adrp` et `add`
  recalculent l'adresse de la table. `examples/regvm.cl` décode l'opcode avant le `goto`
  (`op = w & 255`), ce qui donne 6 sur x86 et 7 sur aarch64. `goto (ins & 255) H` masque
  l'opcode dans le `goto` lui-même : une table de 256 entrées, plus de borne, 5 sur x86
  (`movzx, lea, movsxd, add, jmp`) et 6 sur aarch64 (`examples/luavm.cl`).
- **Un sous-ensemble de Lua** (`examples/lua/`, `examples/luavm.cl`) :
  - **ce qu'il couvre :** des nombres (doubles), nil, true, false, des tables utilisées comme
    tableaux, des variables locales, des fonctions déclarées au premier niveau (récursion
    comprise), `if`, `while`, `for` numérique, `print` ;
  - **le compilateur :** `luac.py`, en Python, produit un bytecode proche de celui de LuaJIT
    (mots de 32 bits, `op | A << 8 | C << 16 | B << 24`, comparaison suivie de sa cible). Il
    refuse avec la ligne ce qui sort du sous-ensemble ;
  - **la VM :** un interpréteur threadé par `goto` qui suit les choix de LuaJIT :
    - NaN-boxing ;
    - une case lue en entier pour tester son étiquette, puis en double pour calculer ;
    - le lien de cadre de LuaJIT : la case 0 garde le pc de retour et le recul du cadre ;
    - les erreurs de type, les clés hors de la table et la pile pleine sous `@cold`, sortant
      par un `return`, sans appel ;
    - `realloc` est le seul appel, quand une table grandit.

  `@hot` garde le dispatch, les opérandes et le cadre en registre ; le contrat
  `in_register` le vérifie sur les deux cibles. Le dispatch est `goto (ins & 255) H` :
  `dispatch_instrs` vaut 5 sur x86 (6 sur aarch64). Sur le P-core de l'i7-1260P,
  `cpu-lang bench` mesure 4,57 cycles par bytecode (`fib`), pour 5,15 simulés. Les trois
  programmes de `examples/lua/` : `fib.lua` (fib(32), 39 millions de bytecodes), `loop.lua`
  (10⁸ tours sur des doubles), `sieve.lua` (20 cribles de 10⁶).

  `python examples/lua/bench.py` refait ces mesures, et les compare à `luajit -joff` quand
  `luajit` est dans le PATH (ou `$LUAJIT`). Contre LuaJIT 2.1 (branche stable `v2.1`, commit
  b82d612, compilé depuis les sources), le meilleur de 9 passes, sorties identiques. Le
  rapport au fil des étapes, plus bas : la première mesure, le décodage et le dispatch,
  `FORL`, les constantes et les tables, puis les appels :

  | programme | P-core : luavm / luajit -joff | E-core : luavm / luajit -joff | P-core : 1re, 2e, 3e |
  |---|---|---|---|
  | `fib.lua` | 0,034 s / 0,076 s (0,44×) | 0,050 s / 0,099 s (0,51×) | 0,72×, 0,66×, 0,66× |
  | `loop.lua` | 0,456 s / 0,588 s (0,78×) | 0,726 s / 0,887 s (0,82×) | 1,17×, 0,98×, 0,85× |
  | `sieve.lua` | 0,410 s / 0,514 s (0,80×) | 0,568 s / 1,363 s (0,42×) | 1,00×, 0,84×, 0,79× |

  Ce que les rapports veulent dire :
  - **`loop`, le seul face-à-face exact.** Les deux exécutent la même séquence, 6 dispatches
    par tour (`MULVV`, `ADDVV`, `ADDVN`, `KSET`/`KSHORT`, `ISGE`, `FORL` ; `ISGE` consomme
    lui-même sa cible, le `JMP` de LuaJIT). luavm était 17 % plus lent sur le P-core (5,3
    cycles par dispatch contre 4,5) ; il est maintenant à égalité (4,4).
  - **`fib` gagne par le bytecode, puis par les appels.** Un appel récursif coûte 7
    dispatches à luavm (appel statique, comparaison à une constante) et 11 à LuaJIT (`UGET`
    deux fois pour relire `fib`, `KSHORT`, puis l'en-tête `FUNCF` de la fonction appelée).
    Le détail des appels est plus bas.
  - **`sieve` sur l'E-core** : LuaJIT y est 2,6 fois plus lent que sur son P-core, luavm 1,4
    fois. L'écart n'est pas expliqué ici (la croissance des tables, le ramasse-miettes ?).

  D'où venaient les cycles de `loop` : `MULVV` faisait 25 instructions dans luavm.
  - **9 pour décoder** A, B et C : `mov`, `shr`, `and` pour chacun, là où LuaJIT prend un
    `movzx` par opérande ;
  - **9 pour le dispatch** : `and` de l'opcode, la borne `cmp`/`ja`, la table relative
    `lea`/`movsxd`/`add`, puis le saut. LuaJIT fait `jmp [DISPATCH + op*8]`, avec la base
    de la table gardée dans un registre ;
  - **7 pour le travail** : deux tests d'étiquette, `vmovsd`, `vmulsd`, `vmovsd`.

  Les deux premiers postes venaient du compilateur. Les champs de bits (`movzx ecx, ah`,
  `rorx` + `movzx` ; `ubfx` sur aarch64) et le `goto` sur une valeur masquée les ramènent à
  6 et 5 : `MULVV` fait 19 instructions sur x86 (31 → 21 sur aarch64, où `tags` gagne le
  registre libéré par `op`). Simulé, le bytecode passe de 6,18 à 4,74 cycles sur Golden Cove
  et de 6,60 à 4,92 sur Gracemont. Il reste `mov` + `shr` pour B (`ins >> 24`) et la table
  relative.

  La table d'adresses (`labels H = [...] else h_bad`, plus haut) ramène le dispatch à 2
  instructions sur x86 (`movzx`, `jmp [H + op*8]`) et à 3 sur aarch64, sans rien gagner de
  mesurable : `loop` et `fib` restent au même temps, et `sieve` perd 6 % sur l'E-core
  (0,61 s → 0,65 s), parce que `H` prend le registre de `TABS`. Le dispatch n'est plus le
  goulot : 3 instructions de moins par bytecode ne se voient pas. Donner à `H` une place
  dans `@hot` à la place d'une autre variable ne rattrape pas la perte, et le
  `jmp [mémoire]` n'y est pour rien : `mov r11, [H + op*8] ; jmp r11` fait les mêmes temps
  sur les deux cœurs. Il n'explique donc pas non plus le `sieve` de LuaJIT sur l'E-core.
  `examples/luavm.cl` garde la table relative.

  **Instruction par instruction (callgrind).** `perf` étant fermé ici, valgrind compte les
  instructions exécutées par chaque gestionnaire des deux VM : fib(27), 10⁷ tours de `loop`,
  2 cribles. Avant la troisième étape :

  | programme | bytecodes : luavm / LuaJIT | instructions par bytecode | instructions, luavm / LuaJIT |
  |---|---|---|---|
  | `fib` | 3,50 M / 4,77 M | 18,0 / 16,2 | 0,81× |
  | `loop` | 60,0 M / 60,0 M | 19,2 / 17,2 | 1,12× |
  | `sieve` | 33,7 M / 37,9 M (les `ILOOP` de LuaJIT) | 23,2 / 17,9 | 1,15× |

  luavm exécutait donc plus d'instructions que LuaJIT sur `loop` et `sieve`, et allait
  pourtant plus vite : il en exécute davantage par seconde (21 milliards contre 18 sur `loop`,
  P-core ; 12 contre 5 sur `sieve`, E-core). Les décodages se valent : LuaJIT décode A et D
  du gestionnaire suivant à la fin du précédent, 6 instructions avec le saut. Ses tests de type
  coûtent 4 instructions par opérande (`mov, sar, cmp, jae`), ceux de luavm 2 (`cmp [case],
  r12 ; jae`), `tags` étant en registre. Les écarts étaient dans trois gestionnaires :
  - **`FORL`, 28 instructions contre 18** : un booléen calculé puis testé, l'index relu juste
    après son écriture, `0.0` lu en mémoire. Réécrit : l'index reste dans une variable `f64`,
    le signe du pas est lu sur ses bits (`i64(b[a + 2]) > 0`, le même résultat que `> 0.0`,
    NaN et ±0 compris), la boucle repart de la branche qui continue : 19 ;
  - **`KSET` et les `…VN`** : `k`, l'adresse des constantes, était en pile. `k` et `fk`
    étaient deux noms de la même adresse ; `fk` seul, dans `@hot` : `KSET` 13 → 12,
    `ADDVN` 18 → 17 ;
  - **`TSETV`, `TGETV`, 44 et 42 contre 36 et 33** : la clé passait par la pile (`ki`), et
    `TABS[x]` était recalculé à chaque champ. La clé va dans `bb`, libre à ce point ;
    l'en-tête de la table est lu une fois par `p = ptr<u64>(&TABS[x])` (`p[0]` données,
    `p[1]` longueur, `p[2]` place). L'adresse de `TABS`, une globale, était relue en pile :
    le compilateur la recalcule désormais (`lea t, [rip + TABS]`, voir *Rematérialisation*).
    39 et 38.

  Après : 61,7 M instructions pour `fib` (LuaJIT 77,2 M), 1040 M pour `loop` (1030 M),
  700 M pour `sieve` (678 M). Sur les vrais programmes, `loop` gagne 10 % et `sieve` 7 % sur
  le P-core, 15 % sur l'E-core ; `fib` ne bouge pas.

  **Les appels (`fib`).** Un appel récursif exécutait 8 bytecodes, un cas de base 3 ; `CALL`
  et `RET1` coûtaient 19 et 21 instructions. Quatre changements, mesurés un par un sur
  `fib(35)` (P-core, puis E-core) :
  - **le retour** relisait le `CALL` dans le code pour retrouver A (`code[pc - 1]`, puis
    décodage, puis `imul`) : deux chargements à la suite avant de connaître le cadre de
    l'appelant, la chaîne critique que le simulateur montrait. `CALL` range maintenant dans le
    lien le pc de retour et le recul du cadre (`(pc + 1) | A << 35`), et `RET1` n'a plus
    qu'un chargement et un décalage. `CALL` y perd 3 instructions, `RET1` en gagne 2, et le
    temps baisse quand même : 0,193 → 0,182 s, 0,273 → 0,250 s. C'est la latence qui comptait,
    pas le nombre ;
  - **la comparaison à une constante** : `if n < 2` donnait `KSET` puis `ISGE`. Six opcodes
    (`ISLTN`, `ISGEN`, `ISLEN`, `ISGTN`, `ISEQN`, `ISNEN`) comparent une case à `fk[D]`, avec
    la même règle que les autres (saut quand la comparaison échoue, NaN compris) ; une
    constante qui n'est pas un nombre garde l'ancien chemin. Un bytecode de moins par appel,
    et par tour de `loop` (`if x > 1000`) : 0,182 → 0,154 s, 0,250 → 0,222 s ;
  - **`CALL`** : les appels étant statiques, D porte le pc d'entrée de l'appelée (`luac.py`
    le reloge), plus de lecture dans `entry` (en pile) ; et `u64(b) > lim` compare `b` en place,
    sans copie (le compilateur) ;
  - **`x * 2^k`** donne un décalage (`shl`, `lsl`) au lieu d'une multiplication, hors des
    régions `@overflow(check)` et pour k plus petit que la largeur du type ; cela change aussi
    `regvm`, `atomics` et la bibliothèque. Ces deux derniers points : 0,154 → 0,138 s,
    0,222 → 0,207 s.

  En tout, `fib(35)` passe de 0,193 à 0,138 s (−28 %) sur le P-core, de 0,273 à 0,207 s sur
  l'E-core ; fib(27) exécute 51,6 M instructions au lieu de 61,7 M (LuaJIT : 77,2 M). Un
  retour reste une prédiction difficile pour les deux VM : après `RET1`, le saut indirect
  alterne entre `SUBVN` et `ADDVV` selon la profondeur, là où un `ret` natif serait prédit par
  la pile de retours du processeur.

  **Les tables et le décodage, contre l'interpréteur de LuaJIT.** Après les appels, callgrind
  montrait deux écarts par gestionnaire : `TSETV`/`TGETV` (39 et 38 instructions, LuaJIT 36
  et 33) et le décodage des opérandes. Deux changements, dont un seul gagne du temps :
  - **la table dans la valeur** : une valeur table porte l'adresse de son en-tête
    (`TABLE | &TABS[k]`, 48 bits), comme le pointeur d'objet de LuaJIT, au lieu de son numéro.
    `TSETV`/`TGETV`/`LEN` n'ont plus à relire `TABS` en pile ni à multiplier par 24 : une
    instruction de moins, et un chargement de moins avant les données. Temps : neutre sur le
    P-core, `sieve` un peu meilleur sur l'E-core (0,566 → 0,559 s) ;
  - **le décodage en place** : LuaJIT décale l'instruction elle-même (`shr eax, 16`) puis lit
    C et B dans `al` et `ah`, là où luavm copiait avant de décaler. Fait partout, c'est 1
    instruction de moins par bytecode (17,4 par bytecode sur `fib`)... et `sieve` 17 % plus lent
    sur l'E-core (0,56 → 0,66 s). La cause, isolée par variantes : lire `ah` juste après
    `shr rax, 16` ; extraire B sans `ah` rend le temps. Aucune variante ne bat l'ancien
    décodage : on garde D décodé en place (`ins = ins >> 16`, puis `fk[ins]`), qui retire
    une instruction sans rien coûter, et C, B comme avant.

  Le nombre d'instructions n'est donc plus ce qui limite : fib(27) passe à 51,0 M
  instructions, loop à 890 M, sieve à 681 M (LuaJIT : 77,2 M, 1031 M, 697 M) sans changer
  le temps. Les rapports restent ceux du tableau (fib 0,44–0,48×, loop 0,75–0,78×, sieve
  0,80×, selon la passe) ; le simulateur, lui, voit le dispatch de `fib` passer de 5,13 à
  4,79 cycles par bytecode, mais pas la latence de `ah` sur Gracemont qu'il ne modélise pas.

  **Les compteurs matériels** (`perf stat`, `perf record`, `perf_event_paranoid` à 1 ;
  programmes complets, le meilleur de 3) expliquent ce que callgrind ne voyait pas :

  | programme | cœur | IPC luavm / LuaJIT | sauts mal prédits (‰ des sauts) | back-end luavm / LuaJIT |
  |---|---|---|---|---|
  | `fib` | P | 3,82 / 2,65 | 2,0 / 2,1 | 28 % / 49 % |
  | `fib` | E | 3,35 / 2,59 | 11,9 / 6,9 | 2 % / 38 % |
  | `loop` | P | 4,46 / 4,10 | 0,04 / 0,04 | 23 % / 23 % |
  | `loop` | E | 3,60 / 3,43 | 0,05 / 0,05 | 26 % / 31 % |
  | `sieve` | P | 3,97 / 3,28 | 1,4 / 1,4 | 25 % / 31 % |
  | `sieve` | E | 3,73 / 1,47 | 1,5 / 1,5 | 11 % / 67 % |

  - **Les deux VM prédisent aussi bien** leurs sauts indirects : ce n'est pas le dispatch qui
    les sépare, mais le back-end de LuaJIT, plus souvent plein.
  - **Le `sieve` de LuaJIT sur l'E-core** : 30 % de ses cycles attendent un chargement
    (`mem_bound_stalls.load`, dont 788 M servis par le L2 ; luavm : 15 M en tout), et 97,7 %
    de ces chargements sont une seule instruction de `lj_BC_TSETV` : `cmpq $-1, (%rax)`.
    Avant d'écrire `t[k]`, LuaJIT lit l'ancienne valeur, pour savoir si la case était nil
    (un `__newindex` de métatable doit alors être appelé). Dans le crible, `p[j] = false`
    avance par pas de `i` dans 8 Mo : chaque lecture manque le L1. luavm, sans métatables,
    ne fait qu'écrire, et une écriture qui manque le cache part dans le tampon d'écriture
    sans bloquer. Golden Cove, plus large, recouvre ces attentes ; Gracemont sature son
    planificateur mémoire (`topdown_be_bound.mem_scheduler`). Une partie de l'avance de luavm
    sur `sieve` vient donc d'une sémantique qu'il n'a pas.
  - **Le `fib` de LuaJIT sur le P-core** (49 % back-end, 11,8 % liés à la mémoire) : son
    `CALL` enchaîne trois chargements, la fonction dans sa case (que `UGET` vient d'écrire),
    `func->pc`, la première instruction, avant le saut ; `perf annotate` y place la moitié des
    cycles. luavm n'en fait qu'un : le pc est dans `CALL`.
  - **luavm sur l'E-core** : ses sauts mal prédits viennent tous (99,8 %, mesure précise)
    du dispatch de `RET1`, le retour qui alterne entre `SUBVN` et `ADDVV` ; son front-end
    est limité par le décodage (14 % des places : Gracemont n'a pas de cache de micro-opérations).
  - **Le décodage al/ah écarté plus haut** : les compteurs corrigent la cause. Ce n'est pas
    une latence : relire `ah` juste après que `shr rax, 16` l'a réécrit fait monter le
    décodage limité de 1 175 à 1 807 M places et la sérialisation de 237 à 397 M. Le
    `movzx ecx, ah` du début de chaque gestionnaire, juste après le chargement, ne coûte
    rien : le remplacer par `rorx` + `movzx` rend luavm plus lent partout sauf `loop` sur
    l'E-core (jusqu'à +14 % sur le P-core), sans changer le décodage. Isolé, un
    `movzx esi, dh` après `shr rdx, 16` ne coûte rien sur Gracemont, ni en débit ni en
    latence (voir « Gracemont aux compteurs ») : c'est dans le flot de luavm que le décodeur
    s'en ressent.
  - **L'instruction de retour dans le lien, écartée** : chaque mauvaise prédiction du retour
    se paie jusqu'à la résolution du saut, qui attend trois chargements (le lien, `code[pc]`,
    la table). `CALL` rangeant aussi l'instruction de retour dans le lien
    (`code[pc + 1] | (pc + 1) << 32 | 8A << 48`), `RET1` n'en attend plus que deux : la
    spéculation perdue de `fib` sur l'E-core baisse (14,3 % → 10,9 % des places), mais `CALL`
    fait une lecture et deux opérations de plus (+5 % d'instructions) et `fib` ralentit
    (P-core 148 → 157 M cycles, E-core 166 → 171), `sieve` inchangé.

  La VM a trouvé trois défauts, corrigés :
  - **l'allocateur, sans plages de vie** (une fonction à étiquettes ou `goto`), traitait un
    appel `@cold` comme un appel du chemin de chaque tour. Désormais, quand tous les appels
    sont froids, les variables gardent leurs registres caller-saved, et le bloc froid sauve
    autour de son appel toutes celles que l'appel écrit ;
  - **dans une telle fonction, un paramètre** gardait son registre d'argument jusqu'au bout.
    Si une variable `@hot` resterait en pile, les paramètres sont copiés à l'entrée et placés
    comme des variables ;
  - **le simulateur x86** gardait à part les entiers et les flottants écrits en mémoire. Une
    case écrite par `mov` puis lue par `vmovsd` donnait une conversion numérique au lieu des
    mêmes bits, et `fib` s'arrêtait après 19 bytecodes. Les deux vues sont maintenant
    cohérentes, et une table de `u64` lue par un `ptr<f64>` donne ses bits.

  L'essai de la table d'adresses en a trouvé un quatrième, dans la génération de code x86 :
  `n < TABS[x].len` avec `n` en pile rangeait l'index `x*3` dans `r9`, le relâchait avant
  le `cmp`, puis rechargeait `n` dans ce même `r9` : le `cmp` lisait la mauvaise case, sans
  aucune erreur. L'index reste maintenant réservé jusqu'au `cmp`. Quand aucun autre registre
  n'est libre, l'élément est chargé dans son propre registre d'index, puis comparé à `n` en
  mémoire (`cmp qword [rsp + k], r11`). `tests/test_cond_spill.py` reproduit le cas.
- **Valeur écrasée par un appel** : erreur si un registre écrit par la fonction appelée
  contient une valeur définie avant le `call` et relue après (analyse de vivacité et
  définitions atteignantes, boucles comprises). Lire `rax` après un appel sans l'avoir écrit
  avant, c'est lire la valeur de retour : pas d'erreur.
- **Entiers** : `x = a op b` donne `mov x, a ; op x, b` (forme x86 à deux opérandes) ;
  `x = 0` donne `xor` (idiome de mise à zéro) ; une sous-expression qui n'est ni variable, ni
  constante 32 bits, ni accès mémoire passe par un registre temporaire ; si `x` est lu à droite
  d'une opération non commutative, le calcul se fait à part puis est copié.
  `[m] += 1` reste une instruction lecture-modification-écriture. `x * 8` donne `shl x, 3`
  (1 cycle au lieu de 3 pour `imul` ; `lsl` sur aarch64), sauf sous `@overflow(check)`, où la
  multiplication garde son test de dépassement.
- **Décalages** : `x << 3` donne `shl x, 3` ; `x << n`, `n` variable, donne `shlx x, x, n`
  (BMI2 : le nombre de bits dans n'importe quel registre, pas seulement `cl`, et pas
  d'écriture des drapeaux), `shrx` ou `sarx` pour `>>` selon le signe. Comme sur le
  processeur, le nombre de bits est pris modulo 64 (modulo 32 sur un type 32 bits) :
  `1 << 64` vaut 1, et le repli des constantes à la compilation fait de même.
- **Vecteurs** : formes AVX à trois opérandes, l'accès mémoire en dernier opérande ;
  `c + a * b` devient **un FMA** (`vfmadd231`, un seul arrondi au lieu de deux) ; seule la
  constante `0` existe (pas de diffusion implicite).
- **Visibilité** : `cpu-lang asm` écrit l'expression en commentaire au-dessus de ses
  instructions ; la table des ports du rapport l'affiche en vert au-dessus d'elles.

### Critère d'admission du haut niveau : `@same_as`

Le haut niveau rend le code plus court, jamais moins visible : toute décision reste écrite,
nommée par un paramètre, ou garantie par un contrat. Une construction n'entre dans le langage
que si elle remplit quatre conditions :

1. **Dépliage fixe et affichable.** Elle se traduit par des règles fixes en cpu-lang bas niveau,
   puis en assembleur ; le dépliage se montre, ligne par ligne.
2. **Aucun coût caché.** Pas d'allocation, d'appel, de copie ou de vérification que le texte ne
   dit pas.
3. **Propriété garantie par un contrat.** Ce qu'elle promet (aucune vérification dans la boucle,
   aucun appel indirect...) s'écrit en `@expect` et se vérifie.
4. **Sortie toujours possible.** On peut écrire la même chose à la main, en bas niveau, à côté.

Et un test d'équivalence : la version haut niveau et la version écrite à la main donnent les
mêmes cycles, simulés et mesurés. `@same_as(ref)` avant `fn` l'écrit dans le source :

```
import dot                                 // dot_4acc(a: rdi, b: rsi, n: rdx), écrit à la main

@same_as(dot_4acc)
fn dot(a: ptr, b: ptr, n: u64) { ... }     // comptime for : U accumulateurs
```

- **Les mêmes @data.** La référence est une autre fonction du programme (importée ou non), avec
  autant de paramètres, des mêmes types dans l'ordre. Un paramètre écrit en registre (`a: rdi`,
  la version à la main) doit être celui où l'ABI passe le paramètre d'en face. Le résultat : le
  même type, ou aucun déclaré du côté écrit en registres. La référence tourne sur les `@data`
  de la fonction, données à ses paramètres dans l'ordre (sauf si elle a les siennes).
- **`cpu-lang sim`** simule la k-ième boucle de la fonction contre la k-ième de sa référence, sur
  chaque cœur (`--uarch all`). Tolérance 1 % (au moins 0,05 cycle) : le simulateur est
  déterministe, un écart est une différence de code. Une boucle qui n'existe que d'un côté échoue.
- **`cpu-lang bench --method tsc`** chronomètre la référence sur le même CPU que la fonction, avec
  les mêmes `@data`, et compare les appels entiers (prologue et autres boucles compris), à 5 %
  près, le bruit de la mesure. Les deux sont mesurées tour à tour, trois fois, et chacune garde
  sa meilleure mesure : une dérive de la machine (horloge, l'autre hyperthread) tombe sur les
  deux, pas sur celle mesurée en second (deux fonctions au code identique : jusqu'à 20 %
  d'écart d'une mesure isolée à l'autre sur Golden Cove).
- Un écart fait sortir `sim` et `bench` avec le code 1, comme un `@expect` qui échoue. Un
  `schedule` n'hérite pas de la référence : d'autres constantes, d'autres coûts.

```
$ cpu-lang sim examples/expr.cl -f dot --uarch all
  fonction   référence   cœur          coût                  cycles   réf.   écart
  dot        dot_4acc    Golden Cove   boucle 1 (ligne 38)     4.00   4.00   +0.0%   ✔
  dot        dot_4acc    Gracemont     boucle 1 (ligne 38)     8.00   8.00   +0.0%   ✔
```

Mesuré (i7-1260P, `@data(n = 65536)`), l'appel coûte +0,7 % sur Golden Cove et +4,5 % sur
Gracemont. La différence est réelle et se répète d'une mesure à l'autre. Le code généré
réutilise un seul registre `x` et alterne chargement et FMA ; la version à la main fait ses
quatre chargements d'abord. Le simulateur ne voit pas d'écart sur Gracemont.

### La std contre C : `bench --against` et `@expect(vs_c <= r)`

Chaque module de la std peut avoir son équivalent C à côté de lui : `lib/std/ref/reduce.c`
pour `reduce.cl`, une fonction C de même nom et de même signature par fonction (une tranche
`slice<u8>` y est deux paramètres, adresse et longueur). `cpu-lang bench reduce.cl --against`
mesure les deux par le même harnais, sur les mêmes `@data`, sur le même CPU, tour à tour, et
garde le meilleur de 3 de chaque côté (#274) :

```
$ cpu-lang bench src/cpu_lang/lib/std/reduce.cl --against -d n=65536 --uarch all
  fonction   cœur          cpu-lang    C -O2   C -O3 -ffast-math   rapport   contrat
  sum_f32    Golden Cove      9 334  130 334              23 063      0.40   vs_c <= 0.75 ✔
```

Deux C, parce qu'ils ne disent pas la même chose. `gcc -O2 -march=native` est ce qu'un
programmeur C obtient sans rien demander : gcc n'y a pas le droit de réordonner une somme de
flottants ni un max (un NaN changerait le résultat), et reste scalaire. `gcc -O3 -ffast-math`
lui en donne le droit, comme cpu-lang l'écrit dans son source (plusieurs accumulateurs). Le
rapport est contre **le meilleur des deux**, la comparaison la plus dure.

- `@expect(vs_c <= 1.05)` avant `fn`, ou `@expect(gracemont: vs_c <= 0.9)`, borne ce rapport :
  `bench --against` sort avec le code 1 s'il est dépassé. Un rapport passe mieux d'une machine à
  l'autre qu'un nombre de cycles : la CI native (Neoverse N2) le vérifie
  pour `reduce`, `vec`, `mem`, `str` et `alloc`. Les seuils de la std
  gardent une marge : d'une passe à l'autre, un même rapport bouge
  souvent de 10 à 25 % sur Golden Cove, et `sum_f32` y a donné 0,40 comme 0,59.
- Une version fausse peut être rapide : avant de chronométrer, deux appels de chaque côté, et la valeur
  rendue comme les tampons doivent être les mêmes (#395). Sinon la fonction n'est pas mesurée, l'erreur
  dit ce qui diffère, et le code de sortie est 1. Entiers : égaux. Flottants : à 0,1 % près en `f32`,
  à un milliardième en `f64`, car une somme faite dans un autre ordre diffère un peu. Ce qui ne se compare pas s'écrit
  dans `@data` : `compare = 0` pour la valeur rendue (une adresse), `tmp.compare = 0` pour un tampon
  (de la mémoire de travail). Les structs, et les fonctions à plusieurs résultats, ne sont pas comparées.
- `bench/mem_glibc.cl` compare `std.mem` à `memcpy`, `memset`, `memcmp` et `memchr` de la glibc,
  pour 16 o, 256 o, 4 Kio et 1 Mio. Rien n'est simulé par `--against` : deux exécutions réelles.
- `bench/vec_closures.cl` compare `map`, `zip` et `scan` à la même boucle en C.
- `bench/search.cl` compare `std.search` à `std::lower_bound`, `std::partition`, `std::unique`,
  `std::reverse` et `std::rotate`.
- `bench/array.cl` compare `Vec<T>` à `std::vector` : pousser, réserver, ajouter une tranche, vider.
- `bench/float.cl` compare `std.float` à `std::from_chars` et à `strtod` pour lire, à `std::to_chars` et
  à `snprintf("%.17g")` (suffixe `_printf`) pour écrire.
- `bench/num.cl` compare `std.num` à `std::to_chars` et `std::from_chars`.
- `bench/string.cl` compare `String` et `SmallString` à `std::string` : construire, concaténer, lire.
- `bench/map.cl` compare `Map<u64, u64>` à `std::unordered_map`. `@data(keep = 1)` : les globales
  gardent leur valeur d'un appel mesuré à l'autre, ici la table remplie par le premier.
- `bench/sort.cl` compare `std.sort` à `std::sort`, `std::stable_sort` et `qsort`. Sa référence est
  en C++ : `ref/<module>.cc` est prise quand il n'y a pas de `ref/<module>.c`, avec des fonctions
  `extern "C"`.
- Sur aarch64, le cœur est lu dans `/proc/cpuinfo` (`CPU part`). Un autre cœur que le Neoverse N2
  (les runners de GitHub ont parfois un V3) : les mesures portent son nom, et les contrats `vs_c`
  ne sont pas vérifiés ; un avertissement le dit (#391).
- `--markdown docs/std-contre-c.md` écrit le tableau du module, section par section (un module
  sur un cœur) ; `mise run std-contre-c` régénère le tout : [docs/std-contre-c.md](std-contre-c.md).
- `-d n=65536` change les `@data` pour la mesure seulement : un appel sur 4096 éléments dure
  moins de 2000 ticks, trop peu pour le TSC.

### Le dépliage, couche par couche : `cpu-lang expand`

`cpu-lang expand fichier.cl -f f` montre ce que devient une fonction, d'une couche à la
suivante (sans `-f` : chaque fonction du fichier, schedules compris) :

| couche | ce qui a été fait |
|---|---|
| source | la fonction telle qu'écrite |
| déplié | `defer`, `comptime`, schedules, réductions, `for`, itérateurs, tranches, `match` sur une énumération |
| réécrit | appels et divisions sortis des conditions, structs par valeur, pointeurs de fonction, `@inline`, `return tail`, champs d'une struct locale en variables |
| bas niveau | les instructions cpu-lang, avec les noms des variables, sous l'instruction source d'où elles viennent |
| assembleur | les mêmes instructions, ligne pour ligne, registres alloués |

Une couche égale à la précédente est signalée, pas réimprimée. Les couches du milieu sont du
cpu-lang, imprimé tel que la passe suivante le voit, noms générés compris. Pour un appel dans
une condition et un `@inline`, par exemple :

```
── source                                 ── réécrit
if (big(a[i]) > 10) {                     var __c14_0: u64 = big(a[i])
    s += sq(a[i])                         if (__c14_0 > 10) {
}                                             var __c15_0: u64
                                              var sq.1.x: u64 = a[i]
                                              __c15_0 = sq.1.x * sq.1.x
                                              s += __c15_0
                                          }
```

Un `return tail gcd(b, a % b)` devient une boucle `do { ... } while (1 == 1)`. Une somme
`sum(i in 0..n, unroll = 2)` devient ses deux boucles, `sum, principale` et `sum, reste`. Un
`for x in a` sur une tranche devient sa boucle sur `a_ptr` et `a_len`.

### Répétition à la compilation : `comptime`

Dérouler une boucle, c'est recopier son corps avec d'autres registres et d'autres
déplacements. `comptime` le génère, au lieu de l'écrire à la main ; le code produit est du
langage ordinaire, et le rapport le montre déroulé.

```
fn dot(a: ptr, b: ptr, n: u64) {
    comptime U = 4                      // une constante
    var i: u64 = 0
    var x: f32x8
    comptime for k in 0..U {            // recopié pour k = 0, 1, 2, 3
        var acc#k: f32x8 = 0            // acc0, acc1, acc2, acc3
    }
    do {
        comptime for k in 0..U {
            x = [a + i*4 + k*32]        // k*32 dans une adresse : un déplacement
            acc#k += x * [b + i*4 + k*32]
        }
        i += 8 * U                      // replié : i += 32
    } while (i < n)
```

`dot` (U = 4) et `dot8` (U = 8) dans `examples/expr.cl` ne diffèrent que par la constante
et retrouvent les cycles de `dot_4acc` et `dot_8acc` écrits à la main (4,00 et 5,33).
Une constante `comptime` est remplacée partout où un nom est attendu ; `acc#k` fabrique un nom ;
les opérations entre constantes sont calculées ; au plus 256 copies par `comptime for`.

Une constante, une borne et une taille de tableau prennent une **expression constante** : des
entiers, les `const` entières, les constantes `comptime` déjà données, `size_of`, `align_of`, et
`+ - * / % << >> & | ^`.

```
comptime W = 8 * size_of(T)             // T d'une fonction générique : connu dans chaque instance
comptime for k in 0..W / 16 { ... }
var bloc: [u64; U * 2]
global TAMPON: [u8; N * size_of(P)]
```

Le calcul est exact : une division par zéro, un décalage de 64 ou un résultat qui ne tient pas
dans 64 bits est une erreur, à sa ligne. `comptime U = N * 2` en tête de fonction, avec
`const N`, reste un paramètre de planification qui vaut 8 ; `comptime V = U + 1` suit `U`.

**Flottants et booléens.** Le type d'une constante flottante est toujours écrit ; il est permis
aussi pour un entier (`comptime K: u8 = 3`, vérifié) et un booléen :

```
comptime K: f32 = 2.5
comptime J: f32 = K * 0.1 + f32(PI) / f32(N)
comptime B: bool = U > 2
schedule g = f(K = -0.1)
```

Chaque opération est arrondie dans ce type, comme la machine, et `x * K` donne l'assembleur de
`x * 2.5`. Une constante `f32` dans un calcul `f64` est une erreur : écris `f64(K)`. Les
opérations sont `+ - * /` et les conversions ; un `comptime if` ne compare que des entiers.

**Un pas, une liste.** `comptime for` avance aussi d'un pas constant, ou parcourt une liste de
constantes ou de couples. Un réseau de tri s'écrit par ses comparateurs, pour le même assembleur
que la version dépliée à la main :

```
comptime for k in 0..8 step 2 { ... }                  // 0, 2, 4, 6
comptime for k in [1, N + 1, 9] { ... }
comptime for (i, j) in [(0, 2), (1, 3), (0, 1), (2, 3), (1, 2)] {
    lo = min(v#i, v#j)
    v#j = max(v#i, v#j)
    v#i = lo
}
```

`step` n'est pas un mot réservé, et le pas vaut au moins 1.

**Choisir une branche : `comptime if`.** La condition est une expression constante, la branche
prise est seule gardée, sans comparaison ni saut.

```
fn doubler(comptime T: type, x: T) -> T {
    comptime if (size_of(T) == 1) {
        return T(u64(x) * 2)
    } else {                        // else if (...) continue le comptime if
        return x + x
    }
}
```

La branche écartée n'est ni compilée ni vérifiée, et les fonctions génériques qu'elle appelle ne
sont pas instanciées : elle peut contenir du code qui n'a de sens que pour un autre type. Elle
doit seulement être bien écrite. Deux cas sont décidés plus tard : une condition qui dépend d'un
paramètre de planification ou d'un `comptime for`, ou de la taille d'une struct. Les deux
branches passent alors les premières vérifications (conversions, emprunts). Un `if` ordinaire sur une constante reste tel
qu'il est écrit, sauf s'il compare un `size_of`.

**Parcourir les champs d'une struct.** Le corps est copié une fois par champ, dans l'ordre de la
struct :

```
fn same(comptime T: type, a: ptr<T>, b: ptr<T>) -> bool {
    comptime for f in fields(T) {
        if (field(a, f) != field(b, f)) {       // a[0].x != b[0].x, puis a[0].y...
            return 0
        }
    }
    return 1
}
```

- `field(p, f)` : le champ, lu ou écrit (`field(p, f) = 0`, `&field(p, f)`) ; `p` est un `ptr<T>` ou
  une struct tenue par valeur ;
- `type_of(f)` : son type, pour `var x#f: type_of(f)`, `comptime if (type_of(f) == f32)` ou un
  argument (`hash_of(type_of(f), field(k, f))`) ;
- `offset_of(f)` : son décalage ; `name_of(f)` : son nom, une chaîne.

Les octets de remplissage ne sont dans aucun champ : ils ne sont pas lus. Un champ qui est une struct
est donné entier (`&field(p, f)`, ou un parcours de `fields(type_of(f))`), un champ tableau est un
pointeur vers son premier élément. Un `type_of(f)` de tableau n'est pas un type à passer. Une union n'a
pas de `fields`. `std.hash` s'en sert pour faire d'une struct une clé de `Map` : `fields_hash`,
`fields_eq`.

**Refuser une valeur : `comptime assert`.** Rien n'est émis ; si la condition est fausse, c'est une
erreur de compilation avec le message, qui est obligatoire. Elle nomme la planification ou
l'instance en cause, et `explore` signale la combinaison puis passe à la suivante :

```
fn f(a: ptr<u64>, n: u64) -> u64 {
    comptime U = 4
    comptime assert(U & (U - 1) == 0, "U : une puissance de deux")
    ...
}
schedule f3 = f(U = 3)      // erreur : schedule f3 = f(...) : U : une puissance de deux (..., avec U = 3)
```

Place-la après les constantes `comptime` de tête : un `schedule` ne change que celles-là. Une
fonction générique n'est vérifiée que pour les types avec lesquels elle est appelée.

**Interroger un type.** Dans un `comptime if`, `T == f32` et `T != Op` comparent deux types.
Partout, comme `size_of(T)` : `min_of(T)` et `max_of(T)`, les bornes d'un type entier ;
`is_signed(T)` et `is_float(T)`, 1 ou 0, pour un type de nombre (un flottant est signé). Une
énumération et un type distinct répondent comme leur type de base, mais `T == Op` n'est vrai que
pour `Op`. Une question sans réponse (`max_of(f32)`, `is_signed` d'une struct) est une erreur.
`std.int` s'en sert pour saturer, sans une fonction par type.

### Planifications : `schedule` et `explore`

Les constantes `comptime` en tête d'une fonction sont ses **paramètres de planification** :
le calcul est écrit une fois, la façon de l'exécuter (nombre d'accumulateurs, déroulage)
se choisit à part.

```
@expect(cycles_per_iter <= 5.5)       // contrat propre à cette variante
schedule dot8 = dot(U = 8)            // dot avec U = 8 : une fonction de plus
```

`cpu-lang explore` simule toutes les combinaisons et compare leur coût par élément. Pour une
boucle générée (`sum`, `max`…) le nombre d'éléments par itération est connu ; sinon `--per`
le donne (formule des constantes) pour comparer des déroulages différents :

```
$ cpu-lang explore examples/expr.cl -f dot --set U=1,2,4,6,8,12,16 --per "8*U"
   U   c/itér.   élém./itér.   c/élément   goulot               registres
   1      4.00             8       0.500   dépendances (4.00)   2 gpr · 2 vec
   4      4.00            32       0.125   dépendances (4.00)   2 gpr · 5 vec
   6      4.00            48       0.083   ports (4.00)         2 gpr · 7 vec    ◀ meilleur
   8      5.33            64       0.083   ports (5.33)         2 gpr · 9 vec
  16         —             —           —   plus de registre vecteur libre pour 'acc15' (pas de spill)
```

Sur Golden Cove, 6 accumulateurs suffisent : au-delà, les 3 ports de load limitent. Sur
Gracemont (`--uarch gracemont`), 4 suffisent. À coût égal, la variante qui utilise le moins
de registres est retenue.

**Choix nommés.** Une constante `comptime` peut valoir un nom : c'est un choix de
planification, là où le compilateur déciderait seul. `match lower(D)` choisit l'aiguillage
d'un `match` : `table` (une table de sauts, même pour des valeurs dispersées : les trous vont à
`else`), `tree` (une recherche dichotomique, `cmp` / `je` sur la valeur du milieu puis `ja`
vers la moitié haute, `jg` si la valeur est signée ; trois valeurs ou moins, une à une) ou
`chain` (une comparaison par valeur). Sans `lower`, les valeurs décident comme avant : table si
elles sont denses, comparaisons sinon. `match lower(tree) (op)` écrit le choix sur place.

```
fn run(ops: ptr<u64>, n: u64) -> u64 {
    comptime D = table
    ...
        match lower(D) (op) { 0 => { ... } 1 => { ... } ... else => { ... } }
}
schedule run_tree = run(D = tree)
```

```
$ cpu-lang explore plan.cl -f run --set D=table,tree,chain
      D   c/itér.   goulot                    uops/itér.   registres
  table     29.60   branchements (18.82)            7.88   6 gpr · 0 vec
   tree     26.91   branchements (15.88)            9.66   5 gpr · 0 vec
  chain     22.24   branchements (11.54)            11.2   5 gpr · 0 vec   ◀ meilleur
```

Sur 16 valeurs tirées au hasard, le saut indirect de la table se trompe presque à chaque tour ;
la chaîne trouve les valeurs basses en premier, et ses sauts conditionnels se prédisent mieux.
L'annotation le dit : `[lower(tree) : arbre de comparaisons, 9 valeur(s), 4 comparaison(s) au
plus]`. Un choix donné à une constante entière, ou un entier à un choix, est une erreur.

`p: ptr<Sample> layout(L)` choisit la disposition d'un tableau de structs : `aos` (les structs
côte à côte, comme écrit) ou `soa` (un tableau par champ). En `soa`, le paramètre devient un
pointeur par champ, dans l'ordre de la struct, `p_value: ptr<f64>, p_weight: ptr<f64>, ...`,
et `p[i].value` se lit `p_value[i]` : la signature dit ce que l'appelant passe, rien n'est
caché. Seuls les accès champ par champ le permettent : `p` lu en entier (`p[0] = p[i]`, passé à
une fonction) est une erreur à sa ligne, comme un champ qui est lui-même une struct ou un
`@data(p.offset = ...)` (lequel des tableaux ?). Un contenu `@data(p = uniform(...))` vaut pour
chaque champ.

```
$ cpu-lang explore soa.cl -f weighted --set L=aos,soa      // p[i].scale = p[i].value * p[i].weight
    L   c/itér.   goulot           uops/itér.   registres
  aos      4.57   mémoire (4.57)            7   3 gpr · 1 vec
  soa      3.43   mémoire (3.43)            6   2 gpr · 1 vec   ◀ meilleur
```

Sur 4 Mi éléments, la boucle est limitée par la mémoire : en `aos`, chaque élément fait venir
ses 32 octets, `tag` compris ; en `soa`, seulement les 24 des trois champs lus ou écrits.

**Le comptage d'un `rc<T>` (#100)** : la clé `rc.T` compare les comptages d'un type (`local`
pour `rc<T>`, `shared`, `biased`). Chaque `rc<T, ...>` du module prend le mode du point (un
immortel `rc<T, frozen>` reste tel quel) ; `--apply` écrit le meilleur dans les types du
fichier. Un fichier qui donne un `rc<T>` à un thread refuse `local` : la ligne le dit. La
boucle simulée est celle d'un seul thread, celle du propriétaire.

```
$ cpu-lang explore examples/rc_biased.cl -f owner_loop --set rc.Cell=local,shared,biased
  rc.Cell   c/itér.   goulot                uops/itér.   registres
    local     13.00   dépendances (13.00)           18   9 gpr · 0 vec    ◀ meilleur
   shared     42.00   atomiques (48.00)             19   9 gpr · 0 vec
   biased     13.00   dépendances (13.00)           30   12 gpr · 0 vec
```

`--target aarch64` (ou `-u neoverse_n2`) compile pour aarch64 ; `--opt` suit la ligne `target`
du fichier.

### Génériques par `comptime`

Un paramètre `comptime T: type` rend une fonction générique. Elle n'est jamais compilée telle
quelle : chaque appel nomme ses types, et reçoit l'**instance** où `T` est écrit à leur place,
partout (déclarations, conversions `T(x)`, `size_of(T)`, résultat). Une instance par jeu de
types, partagée par tous les appels qui le nomment ; aucune table de méthodes, rien ne se
décide à l'exécution.

```
fn sum(comptime T: type, a: ptr<T>, n: u64) -> T {
    var s: T = T(0)
    ...
}

var x: u64 = sum(u64, a, n)       // call sum__u64
var y: f64 = sum(f64, b, n)       // call sum__f64

@expect(cycles_per_iter <= 5)
schedule sum_f32 = sum(T = f32)   // une instance nommée, avec ses contrats
```

Une tranche prend la place d'une paire `a: ptr<T>, n: u64` : avec `xs: slice<f32>`,
`sum(f32, xs)`, `sum(f32, xs[1..4])` ou `sum(f32, slice(p, n))` sont `sum(f32, xs.ptr, xs.len)`,
le même code. Les éléments doivent être du type demandé (`xs est slice<u32>, a est ptr<f32>`).
Un `@expect(vs_c <= r)` devant un `schedule` borne l'appel entier, comme devant `fn` ; un module
importé apporte aussi ses schedules.

L'instance est une fonction comme une autre, visible comme un `schedule` : l'assembleur dit ce
qu'elle est (`sum__f64:` puis `# instance de sum(T = f64)`), le rapport la simule à part.
Elle se compile exactement comme la version écrite à la main (même assembleur, vérifié par les
tests). Un générique peut en appeler un autre (`total(T, a, n)` dans `mean`) ; une struct est
un type comme un autre (`bytes(P, n)`, `size_of(T)`). Une valeur à la place d'un type, un
nombre d'arguments faux, l'adresse d'un générique (`u64(sum)` : une instance en a une,
`sum__u64`), un schedule sans type : des erreurs.

### Interfaces statiques

Une interface nomme des méthodes ; un `impl` les écrit pour un type. Un générique contraint par
l'interface les appelle par `T.area(p, i)`, résolu à la compilation : dans l'instance pour
`Circle`, `call Circle__area`, un appel direct. Aucune table de méthodes n'est générée.

```
interface Shape {
    fn area(p: ptr<Self>, i: u64) -> f64
}

impl Shape for Circle {
    fn area(p: ptr<Circle>, i: u64) -> f64 { ... }     // la fonction Circle__area
}

fn total(comptime T: Shape, p: ptr<T>, n: u64) -> f64 {
    ...
    @expect(indirect_calls_per_iter == 0)
    while (i < n) {
        var a: f64 = T.area(p, i)                       // call Circle__area dans total__Circle
        ...
}

var x: f64 = total(Circle, c, n)
var z: f64 = Circle.area(c, 0)                         // la méthode, directement
```

Chaque `impl` est vérifié contre son interface, `Self` remplacé par le type : une méthode
manquante, en trop ou d'une autre signature (`area(ptr<Square>, u32) -> f64, l'interface veut
area(ptr<Square>, u64) -> f64`) est une erreur. Une instance pour un type sans `impl` est
refusée (`Square n'implémente pas Shape ; écris impl Shape for Square { ... }`), comme
`T.area` quand `T` n'a pas d'interface (`comptime T: type`). La répartition dynamique ne
passe que par un pointeur de fonction écrit comme tel (`h: fn(ptr<Circle>, u64) -> f64`) : là,
`indirect_calls_per_iter` compte l'appel.

### Itérateurs externes : `while (var x = next(&it))`

Un `gen fn` parcourt une suite d'un bout à l'autre. Quand c'est le lecteur qui décide d'avancer
(fusion de deux suites triées, lexeur, `peek`), une struct garde la position et `next` rend un
`Option<T>`. `std.iter` n'a que l'interface :

```
import std.iter      // interface Iterator(comptime T: type) { fn next(it: mut ptr<Self>) -> Option<T> }

impl Iterator<u64> for Merge {
    fn next(it: mut ptr<Merge>) -> Option<u64> { ... }
}

while (var x = next(&it)) {          // call Merge__next
    t += x
}
```

- **`while (var x = f(...))` et `if (var x = f(...))`** marchent pour toute fonction qui rend un
  `Option<T>` (`next(&g)` d'un générateur, `map_get`...). Le bloc tourne quand il y a une valeur ;
  `x` n'existe que dans le bloc.
- **C'est la boucle écrite à la main**, instruction pour instruction :
  `for (o = next(&it); o.tag == Option.Some; o = next(&it))`. L'appel y est donc écrit deux fois,
  avant la boucle et à sa fin, où va `continue`. Si le bloc ne fait que lire `x`, `x` est le
  registre rendu par l'appel ; une struct n'est pas copiée non plus.
- **Dans un générique** : `fn count(comptime T: type, comptime I: Iterator<T>, it: mut ptr<I>)`
  appelle `I.next(it)` ou `next(it)`, un appel direct dans chaque instance.
- **Refusé** : une fonction qui ne rend pas un `Option` (une erreur de `Result` se lit avec
  `match`, ou se renvoie avec `?`).

**Pour une struct générique**, un seul `impl` vaut pour toutes ses instances. Ses paramètres
viennent du type (`I`), ou de l'interface d'un type déjà trouvé (`I: Iterator<T>` donne `T`) ;
un paramètre qui ne se déduit pas est refusé :

```
struct Take(comptime I: type) { inner: I, left: u64 }

impl(comptime T: type, comptime I: Iterator<T>) Iterator<T> for Take<I> {
    fn next(it: mut ptr<Take<I>>) -> Option<T> {
        if (it[0].left == 0) {
            return Option.None
        }
        it[0].left -= 1
        return next(&it[0].inner)
    }
}

var it: Take<Merge>
while (var x = next(&it)) { ... }       // call Take__next__u64_Merge
```

Seules les méthodes appelées sont compilées, une fois par type. `impl Size for Box<u64>`, pour une
seule instance, s'écrit aussi.

`examples/iterators.cl` a la fusion et un lexeur avec `peek` ; le `Reader` de `std.io` est un
`Iterator<slice<u8>>`.

#### Par vecteurs : `next_chunk`

Un itérateur peut rendre plusieurs valeurs à la fois. `next_chunk` (`interface ChunkIterator<V>` de
`std.iter`) rend un vecteur `v` et un masque `on` : les voies qui tiennent une valeur. Toutes, sauf à
la fin ; un seul corps de boucle suffit donc :

```
impl ChunkIterator<f32x8> for Floats {
    fn next_chunk(it: mut ptr<Floats>) -> Option<Chunk<f32x8>> { ... }
}

@opt(flatten(it))
while (var c = next_chunk(&it)) { acc = acc + (c.v & c.on) }
```

Ce que tient une voie vide ne compte pas, `c.v & c.on` y met 0. Pour écrire l'itérateur :

- `mask(n)` allume les voies 0 à n - 1 (`n` une variable entière), `mask(8)` toutes les voies ; des voies
  de 32 ou 64 bits, flottantes ou entières ;
- `masked(a[i], on)` lit les seules voies de `on` (`vmaskmovps`) : rien après la fin du tableau. Le
  masque est une variable. NEON n'a pas cette lecture : sur aarch64 c'est une erreur, les derniers
  éléments passent par un tableau local de 4 `f32`, lu entier ;
- une struct peut avoir des champs vecteurs, lus et écrits entiers ;
- la fin du tableau dans un bloc `@cold` : le tour ordinaire continue tout droit.

`examples/next_chunk.cl`, cycles par tour de 8 `f32` (Golden Cove, tableau de 12000 valeurs) :

| | simulé | mesuré |
|---|---|---|
| un appel par tour | 9,3 | |
| `@opt(flatten(it))`, sans `@cold` | 2,0 | 2,4 |
| `@opt(flatten(it))`, la fin en `@cold` | 2,0 | 2,4 |
| `chunks<8>`, interne | 2,0 | 2,4 |

Le processeur rejoue ces boucles depuis son tampon (LSD, 95 à 98 % des uops) : les deux sauts pris par
tour sans `@cold` ne coûtent rien. Aux compteurs, 2,05 cycles ; 2,4 est le temps de l'appel entier.

### Valeurs en paramètre : `comptime k: u64`

Un paramètre `comptime` d'un type entier, ou `bool` (0 ou 1), est un nombre connu à la compilation.
Chaque valeur a son instance, `decale(3, x)` appelle `decale__3` ; `k` est une constante dans le
corps : dans une instruction (`shl rax, 3`), une borne, une taille, un `comptime if`.

```
fn puissance(comptime n: u64, x: u64) -> u64 {
    comptime if (n == 0) {
        return 1
    } else {
        return x * puissance(n - 1, x)     // puissance__5, puissance__4... : la récursion s'arrête
    }
}
schedule decale5 = decale(k = 5)
```

L'argument est une expression constante : des entiers, des `const`, `size_of` d'un type simple,
un paramètre `comptime` de la fonction qui appelle. Une constante de planification (`comptime U = 4`)
et le `k` d'un `comptime for` n'ont pas encore leur valeur quand les instances sont créées : ils
sont refusés, avec ce motif. Une variable aussi.

### Fonctions à la compilation : `@comptime fn`

Une fonction marquée `@comptime` est exécutée par le compilateur là où une constante est attendue :
une `const`, les valeurs d'une table, une constante `comptime`, une borne, une taille, un
`comptime if`, la valeur d'un paramètre `comptime k: u64`.

```
@comptime
fn pgcd(a: u64, b: u64) -> u64 {
    while (b != 0) {
        var r: u64 = a
        r %= b
        a = b
        b = r
    }
    return a
}
const G: u64 = pgcd(48, 36)                    // 12
const T: [u32; 2] = [crc(1), crc(2)]
global TAMPON: [u8; pgcd(N, 64) * 2]
```

Ailleurs, elle est appelée à l'exécution comme une autre. Les résultats sont ceux de la machine :
chaque opération boucle dans son type, `/` et `%` arrondissent vers zéro.

La marque est une promesse, vérifiée là où la fonction est écrite : des entiers et des `bool`,
des tableaux locaux d'entiers, les tables `const` (passées par un `ptr`), et des appels à d'autres
fonctions `@comptime`. Pas de flottants (le code compilé peut fusionner `a * b + c` et arrondir
autrement), de struct, d'appel système, d'assembleur, ni de paramètre de type.

Ce qui n'a pas de résultat est une erreur, avec la ligne : une division par zéro, un élément hors
du tableau ou jamais écrit, un débordement sous `overflow(check)`, plus de 2 millions de pas ou de
150 appels imbriqués.

### Tables calculées

Un tableau global se remplit par une closure de l'indice, évaluée à la compilation avec les mêmes
règles. Les valeurs sont dans `.rodata` (`.data` pour un `global`), sans code au démarrage.

```
const CARRES: [u16; 8] = |i| i * i
const CRC: [u32; 256] = |i| crc(i)             // crc : une @comptime fn
const SUITE: [u64; N * 2] = |i| CARRES[i] + N  // une autre table, une const
```

L'indice est un `u64`. Une valeur qui ne tient pas dans le type est une erreur, avec l'élément :
écris `u8(...)` pour la tronquer. Des entiers et des `bool`, au plus un million d'éléments. Compte
environ 2 s de compilation pour 65 536 éléments simples, 15 s pour un CRC bit à bit sur autant.

### Closures passées en `comptime`

Un paramètre `comptime f: fn(T) -> T` prend une fonction à la compilation : une closure, ou le
nom d'une fonction. La closure n'est jamais appelée : chaque `f(e)` de l'instance devient une
copie de son corps (`inline`), et sa fonction n'est pas émise.

```
fn map(comptime T: type, a: ptr<T>, n: u64, comptime f: fn(T) -> T) {
    ...
        var y: T = f(a[i])
    ...
}

map(u64, a, n, |x| [k] x * k + 1)   // instance map__u64_closure1 : imul, aucun call
map(u64, a, n, double)              // instance map__u64_double, partagée : call double
```

**Dans une réduction, la closure devient sa comparaison.** `k = count(i in 0..n) p(a[i])` avec
`p = |x| [lim] x > lim` est `count(i in 0..n) a[i] > lim`, en vecteurs, instruction pour
instruction ; de même `find`, `any` et `all`. Le corps de la closure doit y être une comparaison.
Sur 8 et 16 bits, `count` va un élément à la fois, sans branchement (`setcc`, puis une addition).
Une affectation fait de même : `acc = f(acc, a[i])` avec `f = |acc, x| acc + x` est
`acc = acc + a[i]`, un seul `add rax, [rdi + rcx*8]`, sauf si la closure lit deux fois l'élément.

**Une closure se transmet.** Un générique passe la sienne à un autre, ou à lui-même (récursion), par
son nom : `_insertion(T, a, n, less)` dans `sort_by`. Elle reste recopiée sur place, captures
comprises. `if (less(x, y))` avec `less = |x, y| x < y` est `if (x < y)` : un `cmp` et un saut.

**Les captures sont écrites.** `[k]` dit ce que la closure copie de l'appelant ; une variable lue
sans être listée (`lit k sans le capturer ; écris |x| [k] ...`), listée sans être lue, ou qui
n'est pas une variable de l'appelant : des erreurs. Une variable globale ou une constante se lit
sans capture. Une capture passe par valeur, paramètre de plus de l'instance (`f__k`) : des
registres seulement, un tableau ou une struct est refusé (`plus que des registres`).

**Une capture ne change jamais.** C'est une copie, et le corps d'une closure est une
expression : aucune affectation ne s'y écrit (`|x| [k] k = x` ne se lit pas). Pour toucher
l'état de l'appelant, capture un pointeur : l'écriture se voit alors, dans une fonction appelée.

**Une closure ne s'échappe pas.** Dans l'instance, `f` s'appelle et rien d'autre : rangée dans une
variable, passée ou rendue, c'est une erreur ; une closure passée ailleurs qu'à un
`comptime f: fn(...)` aussi. Le nombre d'arguments et la signature d'une fonction nommée sont
vérifiés contre `fn(...)`.

### Structs génériques

Une struct prend des types comme une union (#271) :

```
struct Vec(comptime T: type) { data: ptr<T>, len: u64, cap: u64 }
struct Pair(comptime A: type, comptime B: type) { a: A, b: B }

fn push(comptime T: type, v: mut ptr<Vec<T>>, x: T) { ... }    // push(u64, &v, 3)
```

Elle n'est jamais disposée : chaque type écrit (`Vec<u64>`, `Pair<u8, f64>`, `Vec<Option<u64>>`)
crée son instance, une struct comme une autre, montrée par `cpu-lang layout` sous son nom écrit
(`struct Pair<u8, f64> · 16 o · bourrage 7 o`). Une fonction sur `ptr<Vec<u64>>` donne
exactement le code de la même fonction sur une struct écrite à la main. Un type écrit dans une
expression est un seul mot, juste avant `)` : `size_of(Vec<u64>)`, `ptr<Vec<f32>>(p)` ;
`(a<b) && (b>c)` reste une comparaison. `Vec` seul est refusé (`Vec est générique, écris Vec<T>
avec des types`), comme une instance qui se contient par valeur (`Vec<u64> -> Vec<u64> ; un
ptr<Vec<u64>> brise le cycle`).

**Une taille en paramètre** (#465). `comptime N: u64`, ou un autre type entier, est une valeur :

```
struct Ring(comptime T: type, comptime N: u64) { head: u64, tail: u64, data: [T; N] }

fn ring_push(comptime T: type, comptime N: u64, r: ptr<Ring<T, N>>, x: T) -> bool {
    ...
    r[0].data[r[0].tail & (N - 1)] = x      // N = 8 : and rcx, 7
}
var r: Ring<u64, 8>
ring_push(u64, 8, &r, x)
```

Elle s'écrit `Ring<u64, 8>` ou `Ring<u64, SLOTS>`, `SLOTS` une `const` ; pas une expression. Deux
écritures de la même valeur sont le même type. La taille d'un champ peut être calculée depuis elle
(`[u8; N * 2 + 1]`), et une struct passer `N` à une autre (`struct Out(comptime N: u64) { x: In<N> }`).
Une valeur hors de son type et un tableau de 0 élément sont des erreurs ; les autres règles (une
puissance de deux) s'écrivent avec `comptime assert` dans les fonctions. Un `ptr<Ring<u64, 4>>`
passé pour un `ptr<Ring<u64, 8>>` est refusé.

### Option, Result et `?`

`import std.option` déclare deux unions génériques, écrites en cpu-lang :

```
union Option(comptime T: type) { None, Some: T }        // None : une étiquette, rien d'autre
union Result(comptime T: type, comptime E: type) { Ok: T, Err: E }
```

Une union générique n'est jamais disposée : chaque type écrit (`Option<u64>`, `Result<u64,
Fail>`) crée son instance, une union comme une autre, que `cpu-lang layout` montre
(`union Option<u64> · 16 o`). Les étiquettes (`Option.None`, `Result.Err`) sont celles du
générique : `match (r.tag)` reste exhaustif, et un bras qui lit une autre variante que la
sienne reste une erreur.

**En registres.** Une variable, un paramètre ou un résultat de ce type n'est pas une struct
dans le cadre : c'est l'étiquette `r.tag` et un porteur par classe de registre (entiers,
flottants). `fn digit(c: u64) -> Result<u64, Fail>` rend `(étiquette, valeur)` dans rax:rdx,
comme `-> (u8, u64)`, et se compile exactement comme cette version écrite à la main.
`Result.Ok(c)`, `Result.Err(Fail.Range)` et `Option.None` construisent une valeur ; une
variante se lit `r.Ok`, convertie quand deux variantes partagent un porteur (`r.Err` :
`u8(r.i)`). Un élément en mémoire (`p[i]`, `q[i].val`) se lit et s'écrit en entier.

**`?`** : `var x: u64 = digit(a)?` est un branchement écrit :

```
    call digit
    cmp rax, 1                      # 13: cmp try1.tag, 1  (Result.Err)
    jne .Ltwo_endif0
    ...                             # 13: return (try1.tag, try1.i) : l'erreur, telle quelle
    ret
.Ltwo_endif0:
    mov r9, rdx                     # 13: x = try1.i
```

Il porte `@branch(taken = 0.01)` : l'échec est rare, le simulateur prédit le succès. On le
change en écrivant `@branch(taken = 0.25)` sur la ligne d'avant. La fonction rend sa propre
union : un `Option` rend None, un `Result` repasse une erreur du même type. Dans une
expression (`f(a)? + 1`), dans une fonction qui ne rend pas le même genre d'union, ou avec une
erreur d'un autre type, c'est refusé ; `check(x)?` seul ignore la valeur.

**Niches.** Une union de deux variantes, l'une vide et l'autre une valeur qui laisse un motif
libre, n'a pas d'étiquette : la variante vide est ce motif, comme en Rust.

| type | niche | taille |
|---|---|---|
| `Option<ptr<Node>>` | None = 0 | 8 o (un pointeur) |
| `Option<Fail>` (2 variantes, u8) | None = 2 | 1 o |
| `Option<bool>` | None = 2 | 1 o |
| `Option<u64>` | aucune : toutes les valeurs servent | 16 o (étiquette, trou, valeur) |

`struct Node { val: u64, next: Option<ptr<Node>> }` fait 16 octets ; `layout` le dit
(`niche : None = 0, pas d'étiquette`). Une liste se parcourt par `while (cur.tag ==
Option.Some)`, qui devient `cmp rdi, 0` : l'assembleur de la boucle écrite à la main avec un
pointeur nul. L'étiquette d'une niche se compare (`==`, `!=`, `match`) ; la lire comme un
nombre est une erreur. `Option.Some(x)` avec `x` égal à la niche est None : c'est ce que
coûte la place gagnée.

**D'une struct** (#392), `Option<Token>` reste en mémoire : l'étiquette, puis la struct. Une
union qui mêle un pointeur et un entier (`Result<ptr<T>, Fail>`) aussi. Elle suit les règles des
structs : passée par adresse, rendue là où l'appelant la veut, et jamais copiée sans le dire.

```
fn find(p: ptr<Token>, n: u64, k: u64) -> Option<Token> {
    ...
    return Option.Some(p[i])            // une copie, de p[i] à sa place finale chez l'appelant
}
var t: Token = find(p, n, k)?           // t est la valeur reçue : pas de copie
r.Some.len                              // un champ, sur place
@copy
r = Option.Some(p[i])                   // 24 octets copiés : écrit, comme pour toute struct
r = Option.None                         // l'étiquette seule
```

**D'une tranche** (#296), `Option<slice<u8>>` tient dans deux registres, l'adresse et la longueur,
sans étiquette : `None` est l'adresse 0. `o.Some` est une tranche : `o.Some.len`, `o.Some[i]`,
`o.Some[1..]`. `Result<slice<u8>, Fail>` est en mémoire.

`vec_at(Token, &v, i)`, `vec_pop` et `map_get` rendent donc aussi des structs ; `vec_ptr` évite la
copie quand l'adresse suffit.

### Emprunts légers : `mut`, et `noalias` déduit

`mut` sur un paramètre pointeur est un emprunt exclusif pour la durée de l'appel : pendant
l'appel, `dst` est le seul chemin vers sa mémoire. La fonction reçoit `noalias` sur ce
paramètre, déduit plutôt que supposé, et l'assembleur le dit :

```
fn scale(dst: mut ptr<f32>, src: ptr<f32>, k: ptr<f32>, n: u64) { ... }

scale:
    # dst : noalias, déduit de mut (emprunt exclusif, vérifié à chaque appel)
```

Ensuite, il sert comme un `noalias` écrit : l'analyse d'alias, `advise` et le contrôle des
`@data` l'utilisent (`@data(dst = src)` le contredit, c'est une erreur). L'appel ne change
pas : `scale(a, b, w, n)`.

**À chaque appel**, l'argument d'un paramètre `mut` doit avoir une origine connue : un tableau
local, une globale, un paramètre de l'appelant, ou un pointeur qui en dérive (`&a[8]`,
`a + 64`, `ptr<u8>(a)`). Aucun autre argument pointeur ne doit la partager.

| appel | |
|---|---|
| `scale(a, b, w, n)`, trois tableaux locaux | accepté |
| `scale(a, a, w, n)`, ou `a` et `&a[8]` | double emprunt : `le tableau a est passé à dst (mut) et à src` |
| `scale(x, y, w, n)`, `x` et `y` des paramètres sans `mut` | non prouvé : `rien ne sépare le paramètre x du paramètre y ; écris mut sur un des paramètres` |
| la même chose avec `x: mut ptr<f32>` dans l'appelant | accepté : la preuve remonte |
| `scale(x, TABLE, ...)`, un paramètre et une globale | non prouvé, sauf si `x` est `mut` |
| `scale(t[0], ...)`, un pointeur lu en mémoire | non prouvé : pas d'origine connue |
| `fill(TABLE)`, quand `fill` nomme `TABLE` directement | refusé : deux chemins |

**Dans la fonction**, un paramètre `mut` ne s'échappe pas. On peut l'indexer (`dst[i]`, en
lecture comme en écriture), le comparer (`dst != 0`), ou le passer à un autre paramètre `mut`,
ce qui est un ré-emprunt vérifié de la même façon. Tout le reste est une erreur : le rendre, le
ranger, le copier dans une variable, le passer à un paramètre sans `mut`, le déplacer
(`dst = dst + 8`) ou en prendre une tranche. Sinon, un autre chemin survivrait à l'appel ou le
partagerait.

`mut` porte seulement sur un pointeur ; une fonction `extern` n'en a pas, puisque rien ne
vérifierait son corps. Sans `mut`, rien ne change ; un `noalias` écrit à la main reste une
hypothèse.
### Propriété linéaire : `own<T>` (#77)

`own<T>` est un pointeur qui possède sa mémoire. Le compilateur vérifie, sur chaque chemin,
qu'il est consommé **exactement une fois** ; à l'exécution c'est un `ptr<T>`, sans un octet de
code en plus (`tests/test_own.py` compare l'assembleur des deux versions, sur les deux cibles).

```
import std.alloc

fn make(h: ptr<Heap>, k: u64) -> own<Node> {
    var n: own<Node> = alloc_own_or_exit(Node, h, 1)
    n[0].key = k                       // utilisé comme pointeur : pas consommé
    return n                           // rendu : consommé (le résultat est own<Node>)
}

fn f(h: ptr<Heap>) -> u64 {
    var n: own<Node> = make(h, 7)
    defer dealloc_own(Node, h, n, 1)   // consommé à chaque sortie
    return total(n)                    // total(p: ptr<Node>) : un prêt, pas une consommation
}
```

**Ce qui consomme** : le passer à un paramètre `own<T>` (`dealloc_own`), le rendre d'une
fonction qui rend `own<T>`, le ranger dans un champ `own<T>`, le déplacer dans une autre
variable `own<T>`, `raw(x)` (le pointeur, qui ne possède plus rien), `leak(x)` (gardé exprès
jusqu'à la fin du processus), ou un `defer` qui fait l'une de ces choses. `own(p)` fait un
`own<T>` d'un pointeur : le texte dit où commence la propriété. L'indexer, lire un champ, le
comparer ou le passer à un paramètre `ptr<T>` ne le consomme pas.

**Refusé**, à la compilation :

| | |
|---|---|
| pas consommé avant un `return`, la fin, un `break` | `a (déclaré ligne 3) n'est pas consommé avant ce return : fuite` |
| consommé deux fois | `a est utilisé après avoir été consommé (ligne 4) : utilisation après libération` |
| `defer dealloc_own(…, a, …)` puis `dealloc_own(…, a, …)` | `double libération` |
| utilisé après | `utilisation après libération` |
| consommé dans une branche seulement | `a est consommé dans une branche seulement` |
| déclaré hors d'une boucle, consommé dedans sans y recevoir une autre valeur | `serait consommé à chaque tour` |
| rangé dans une mémoire qui ne le possède pas (`q[0] = a`, une globale) | `il aurait deux propriétaires ; écris raw(a)` |
| rendu comme `ptr<T>` | `déclare le résultat own<T>, ou écris raw(a)` |

Un `assert` qui échoue dans un `test` termine son processus : il n'est pas une fuite. Le `?`
n'est pas suivi : un `own<T>` vivant au moment d'un `?` qui rend n'est pas signalé.
`std.alloc` donne la paire possédée : `alloc_own_or_exit(T, h, n)` et `dealloc_own(T, h, p, n)`
(le même code que `alloc_or_exit` et `dealloc`). Vérifié sur les fonctions telles qu'écrites
(`owns.py`), puis `own<` devient `ptr<`.

### Libérer ce qu'un `own<T>` possède : `Drop` et `?own<T>` (#660)

`own<T>` prouve que chaque valeur possédée est libérée, pas que la libération est complète.
`std.alloc` donne l'interface et l'appel :

```
interface Drop {
    fn drop(x: own<Self>, h: ptr<Heap>)
}
drop(Node, n, &h)                    // Node.drop(n, &h) : consomme n
defer drop(Node, n, &h)              // à chaque sortie
vec_drop(Leaf, &v, &h)               // std.array : un Vec<own<Leaf>>, chaque élément puis le tableau
deque_drop(Leaf, &d, &h)             // std.deque : une Deque<own<Leaf>>
map_drop(u64, Leaf, &m, &h)          // std.map : une Map<u64, own<Leaf>>, chaque valeur
```

Une file de priorité (`std.queue`) est un `Vec` : `vec_drop` la libère. Remplacer une valeur
d'une `Map<K, own<V>>` par `map_put` perd l'ancienne : `map_get`, puis `drop`, d'abord.

Un champ `?own<T>` possède ce qu'il pointe, ou vaut 0 (la fin d'une liste). Y ranger un
`own<T>` le consomme, comme un champ `own<T>`. Il se lit comme un `?ptr<T>`, testé avant
usage (#82). Une variable, un paramètre ou un résultat n'est jamais un `?own<T>`.

`impl Drop for Node { fn drop(x: own<Node>, h: ptr<Heap>) { ... } }` écrit la libération. Sans
impl, un type donné à un paramètre `comptime T: Drop` (`drop`, `vec_drop`) en reçoit une,
déduite de sa struct (`drops.py`) et vérifiée par `owns.py` comme le reste :

- chaque champ `own<U>` par `U.drop(own(x[0].f), h)`, chaque `?own<U>` non nul de même, chaque
  `Vec<own<U>>` ou `Deque<own<U>>` par `vec_drop` ou `deque_drop`, puis `dealloc_own(T, h, x, 1)`. U reçoit la sienne s'il n'en a
  pas ;
- un seul champ `?own<T>` dans T (une liste) : une boucle qui le suit, jamais un appel par
  nœud ;
- un type qui n'est pas une struct (`u64`) : `dealloc_own(T, h, x, 1)`.

Jamais insérée à la fin d'un bloc : l'appel est dans le texte. `cpu-lang expand` montre l'impl
déduit, et l'assembleur est celui de l'impl écrit à la main.

**Refusé**, à la compilation :

| | |
|---|---|
| deux champs qui mènent à T (un arbre) | `l, r mènent tous à un T : la libération serait une récursion aussi profonde que la structure ; écris impl Drop for T` |
| un champ `own<T>` dans T | `le champ n est un own<N>, jamais nul : la liste n'aurait pas de fin ; déclare-le ?own<N>` |
| des types qui se possèdent en cycle | `les types se possèdent en cycle (A -> B -> A)` |
| un `own` que la déduction ne suit pas (`[own<L>; 2]`, `Option<own<L>>`) | `le champ a ([own<L>; 2]) possède ce que la libération déduite ne sait pas suivre` |
| un impl Drop qui ne nomme pas un champ possédant | `P.drop (impl Drop) : le champ b (own<L>) n'est jamais nommé : ce qu'il possède fuirait` |
| un `?own<T>` hors d'un champ | `x : ?own<T> est un champ (un lien possédé qui peut manquer)` |

Un `Vec<own<T>>` se remplit par `vec_push(own<T>, &v, h, x)` : un type donné pour T rend `x: T`
possédant, et l'appel le consomme. Un `Vec` de pointeurs reçoit `vec_push` (le `@copy` de
l'élément est une simple écriture quand T est un pointeur).

### Plusieurs propriétaires : `rc<T>` (#99)

`std.rc` compte les propriétaires d'un objet, et le dernier qui le lâche le libère. Chaque
opération sur le compteur est écrite :
- `rc_new(T, &h)` : un T neuf, compte 1, pris sur le tas `h` (ses octets ne sont pas mis à 0) ;
- `rc_clone(a)` : un propriétaire de plus (`rc_inc`), sans consommer `a` ;
- `rc_drop(a)` : un de moins (`rc_dec`) ; à 0, le bloc est rendu au tas ;
- `rc_count(a)` : le compte.

Un `rc<T>` s'indexe comme un `ptr<T>`. Il suit les règles de `own<T>` : consommé une fois sur
chaque chemin, par `rc_drop`, par un paramètre `rc<T>`, par un `return` ou par un déplacement.
Une fuite ou une utilisation après le dernier `rc_drop` est refusée. Le bloc porte 16 octets
devant la valeur : le compte, puis le tas.

- **Le compteur, écrit dans le type** :
  - `rc<T>` compte avec des instructions simples : `add qword [c], 1` ; `ldr` + `add` + `str` ;
  - `rc<T, shared>` compte avec des atomiques : `lock add`, et `lock xadd` pour lâcher ; `ldadd`
    et `ldaddl` (release, puis `fence(acquire)` avant la libération) ;
  - un `rc<T>` donné à un thread est refusé, et les deux formes ne se mélangent pas.
- **Ce que le compilateur retire** (Perceus, Lean 4 ; `rcs.py`). Chaque retrait figure dans le
  rapport, sur la ligne « vérifications » :
  - un paramètre `rc<T>` que la fonction ne fait que lire, puis lâche, est emprunté : son
    `rc_drop` disparaît, et à l'appel `f(rc_clone(a))` devient `f(a)`. Si l'appel consommait
    `a`, il est suivi de `rc_drop(a)`. Une fonction dont on prend l'adresse, ou qui est lancée
    dans un thread, garde ses paramètres ;
  - `var b = rc_clone(a)` … `rc_drop(b)` dans le même bloc, `b` seulement lu et `a` pas
    consommé entre les deux : `b` emprunte `a`, et rien n'est compté ;
  - `rc_clone(a)` … `rc_drop(a)` dans le même bloc, `a` pas nommé entre les deux : `a` est
    déplacé, et rien n'est compté.

  Le programme tel qu'il est écrit est vérifié avant ces retraits : une fuite qu'ils
  cacheraient est quand même signalée. Un `rc_count` entre les deux arrête la fusion.
- **La métrique** : `rc_ops_per_iter` compte les `rc_inc` et `rc_dec` exécutés par tour.
  `@expect(rc_ops_per_iter == 0)` dit qu'une boucle qui ne fait que lire ne compte rien.
- **Les builtins** `rc_inc(c[i])` et `n = rc_dec(c[i])` (n : le compte après), avec `shared`
  en dernier argument pour la forme atomique, sont ceux qu'emploie `std.rc`.
- **L'exemple** : `examples/rc.cl`.
  - `reads` tient `@expect(rc_ops_per_iter == 0)` ; `reads_kept`, dont l'appelé garde ce
    qu'il reçoit, compte 2 opérations par tour ;
  - quatre threads prennent et lâchent une `rc<Table, shared>` 10 000 fois chacun, et le compte
    revient à 1 ;
  - `edit` (seul : ni test ni copie), `cow` (partagé : copie), `replace` (le bloc réutilisé,
    `@expect(rc_ops_per_iter == 0)`), `scale` (un immortel lu par quatre threads) et `chain`
    (une liste de 100 000 `?rc<Link>` libérée par une boucle).
- **L'objet seul** :
  - `rc_unique(a)` : `a` est-il seul à tenir l'objet (compte 1 ; `shared` : lu avec acquire) ;
  - `b = rc_make_mut(a)` : copie à l'écriture. Seul, l'objet revient tel quel, après une lecture
    et un test ; sinon une copie neuve, compte 1, sur le tas qui avait donné l'ancien, et un
    `rc_dec` de l'ancien. Refusé sur un T qui tient des `rc<U>` ou des `own<U>` : la copie les
    tiendrait une fois de plus ;
  - le compilateur sait qu'une variable est seule quand elle vient de `rc_new`, de
    `rc_make_mut` ou d'une réutilisation, sans avoir été clonée, donnée ni rangée depuis. Lire à
    travers (`a[0].x`), la prêter à un paramètre emprunté ou demander `rc_unique` ne change
    rien. À travers une boucle ou une branche : seule à l'entrée et à la fin de chacun de ses
    blocs, elle reste seule (un point fixe) ; un `break` ou un `continue` arrête cela. Alors
    `rc_make_mut(a)` est `a`, sans test ni copie, et `rc_drop(a)` rend le bloc sans `rc_dec`.
- **La réutilisation sur place** : `rc_drop(a)` puis `var b: rc<T> = rc_new(T, h)` (ou
  `b = rc_new(...)`) dans le même bloc, `a` pas nommé entre les deux : `b` prend le bloc de `a`
  s'il était seul (compte 1), sinon `rc_dec` et un bloc neuf. Sans test quand `a` est connu
  seul ; `cur = cur` ne laisse rien. Un paramètre lâché puis remplacé ainsi reste possédé (pas
  emprunté), comme dans Lean. Le contenu n'est pas remis à zéro (`rc_new` ne le fait pas non
  plus).
- **Les immortels, `rc<T, frozen>`** : `f = rc_freeze(a)` consomme `a`. Le compte reçoit 2^62 :
  les propriétaires qui restaient lâchent sans jamais atteindre 0. Ensuite rien n'est compté :
  `rc_clone(f)` est une copie, `rc_drop(f)` rien, `rc_count(f)` refusé. En lecture seule :
  écrire par `f`, l'atomique qui y écrirait, le copier dans un `ptr<T>`, le ranger dans un
  champ `ptr<T>`, le donner à un paramètre qui n'est pas `rc<T, frozen>` ou le rendre comme
  autre chose sont refusés. Il se donne à un thread. Effacé en `ptr<T>`, hors de `owns.py`.
- **Les champs propriétaires** : un champ `rc<U>` ou `?rc<U>` (nul possible ; seulement un
  champ, comme `?own<U>`) tient un propriétaire. Y ranger un `rc<U>` le consomme ;
  `rc_clone(x[0].f)` et `rc_drop(x[0].f)` s'écrivent. Le dernier `rc_drop` d'un `rc<S>` lâche
  ses champs (une fonction faite par le compilateur, `_rc_drop__S`). Un seul champ `?rc<S>`
  dans S (une liste) est suivi par une boucle, jamais un appel par maillon. Refusés, seulement
  si un `rc<S>` est lâché : deux champs qui mènent à S (un arbre), un champ `rc<S>` jamais nul
  (une liste sans fin), des types qui se tiennent en cycle.
- **aarch64** : la constante −1 de `rc_dec(c, shared)` est un seul `movn` (au lieu de `movz`
  et trois `movk`), comme toute constante qui a plus de morceaux de 16 bits à 1 qu'à 0 non nuls.
- **Le comptage biaisé, `rc<T, biased>` (#100)** : Choi, Shull et Torrellas (PACT 2018). Le
  thread qui crée le bloc (`rc_new`) en est le propriétaire ; l'en-tête, 32 octets, tient son
  adresse (celle de sa variable tls `_rc_me` : `mov fs:[0]` puis `lea` ; `mrs tpidr_el0`), le
  compte biaisé (le sien : `add`, `sub` simples) et le compte partagé (les autres threads :
  `lock add`, `lock xadd` ; `ldadd`, `ldaddl`). Chaque prise et chaque lâcher comparent le
  thread courant au propriétaire. Une référence donnée à un thread passe au compte partagé :
  `rc_clone(t)` en argument d'un `spawn` y prend une part (« au compte partagé »), une variable
  donnée y passe depuis le compte biaisé (« du compte biaisé au partagé »). Quand le compte
  biaisé tombe à 0, le propriétaire le fusionne (`atomic_add` de 2^61 au compte partagé) ; le
  dernier lâcher, d'où qu'il vienne, rend le bloc (au tas de `rc_new` : le tas doit accepter
  qu'un autre thread rende un bloc, comme pour `rc<T, shared>`). Ranger un `rc<T, biased>`
  en mémoire est refusé, comme un champ de ce type : un autre thread le lâcherait sans que le
  propriétaire le sache. `rc_unique`, `rc_make_mut`, la réutilisation et `rc_freeze` marchent
  comme pour `shared`. Les threads de mesure (`@data(threads = N)`, `cpu-lang bench`)
  partagent le bloc tls du thread principal : `biased` n'y est pas valide.

  `examples/rc_biased.cl` : la boucle du propriétaire coûte ce que coûte un `rc<T>` (13 cycles
  par tour sur Golden Cove, 12 sur Gracemont et N2), `shared` 42, 39 et 26 (ses atomiques).
  Mesuré sur un i5-12600K (P-core), une prise et un lâcher du propriétaire : 2 ns en `biased`
  contre 10 à 13 en `shared` seul, et 9 à 16 contre 127 à 140 avec trois autres threads qui
  prennent et lâchent le même objet. `cpu-lang explore -f owner_loop --set
  rc.Cell=local,shared,biased` compare les trois (plus bas).

### Références de second ordre : `ref<T>` (#79)

`ref<T>` est un prêt : un paramètre ou une variable locale qui s'indexe, se compare ou se passe
à un autre paramètre `ref<T>`, mais qui ne se garde jamais. Sans annotation de durée de vie :
la référence ne sort pas de là où elle est née. À l'exécution, un `ptr<T>`, le même assembleur.

```
fn scale(dst: mut ref<f32>, src: ref<f32>, n: u64) { ... }   // # dst : noalias, déduit de mut

fn first(p: ref<u64>) -> u64 {
    return p[0]
}

fn lend(h: ptr<Heap>) -> u64 {
    var x: own<u64> = alloc_own_or_exit(u64, h, 1)
    var r: ref<u64> = x                  // r prête ce que possède x
    var k: u64 = first(r) + first(x)     // x prêté à un paramètre ref<u64> : pas consommé
    dealloc_own(u64, h, x, 1)            // r ne sert plus : x peut partir
    return k
}
```

**Refusé**, à la compilation :

| | |
|---|---|
| rangée en mémoire ou dans une globale (`q[0] = r`) | `r est une référence (ref<T>) : rangée dans q[0], elle survivrait au prêt` |
| rendue, ou un résultat `-> ref<T>` | `rendue` ; `une référence (ref<T>) ne se rend pas` |
| copiée dans une variable d'un autre type | `copiée dans 'p'` |
| passée à un paramètre qui n'est pas `ref<T>` | `passée à keep (ptr<u64>), qui pourrait la garder` |
| un champ de struct ou une globale `ref<T>` | `ne se range pas dans une struct` |
| utilisée après la consommation de l'`own<T>` qu'elle prête | `un objet ne se libère pas tant qu'une référence vers lui sert encore` |
| un `own<T>` prêté et consommé par le même appel | `libéré pendant un prêt` |

`mut ref<T>` est exclusive : effacée en `mut ptr<T>`, elle passe par les emprunts légers
(ci-dessus) : chaque appel prouve qu'aucun autre argument ne partage sa mémoire, et la fonction
reçoit `noalias`, déduit et annoncé dans l'assembleur. Vérifié par `owns.py`, avec `own<T>`.

### Générateurs : `gen fn`, `yield`, `for (x in g(...))`

Un générateur rend ses valeurs une à une par `yield`. Il n'y a ni async ni ordonnanceur : il
tourne seulement dans la boucle qui le parcourt (conception complète :
`docs/conception-coroutines.md`).

```
gen fn range(a: u64, b: u64) -> u64 {
    var i: u64 = a
    while (i < b) {
        yield i
        i += 1
    }
}

fn total(n: u64) -> u64 {
    var s: u64 = 0
    for (x in range(0, n)) {
        s += x
    }
    return s
}
```

**La boucle est fusionnée.** Le corps du générateur est copié à la place de la boucle. Ses
paramètres deviennent des variables (`range.1.a`), et chaque `yield e` devient le corps de la
boucle, avec `x = e`. Quand `yield` rend une variable du générateur et que la boucle ne
modifie pas `x`, `x` est cette variable : aucune copie. `total` donne alors exactement
l'assembleur d'une boucle `while` écrite à la main. Il n'y a ni frame, ni état, ni appel, et
le générateur lui-même n'est pas émis. L'assembleur le dit :

```
total:
    # for (x in range(0, n)) : fusionné, aucune frame
```

- `break` sort du générateur entier ; `continue` reprend juste après le `yield` ; `return`
  sort de la fonction qui contient la boucle.
- Dans le générateur, un `return` seul le termine. Il rend ses valeurs par `yield`, donc
  `return v` est refusé.
- **Le coût se voit.** Le corps de la boucle est copié une fois par `yield` : `corps copié 2
  fois (un par yield de pairs)`.
- Un générateur peut en parcourir un autre (`for (x in range(0, n))` dans un `gen fn`), mais
  pas lui-même. Les paramètres `comptime` marchent comme ailleurs : `iota(u32, n)` fusionne
  l'instance `iota__u32`.
- **Refusé :**
  - un `yield` hors d'un `gen fn` ;
  - un type rendu qui ne tient pas en registre (rends un pointeur) ; une tranche est acceptée,
    sauf par `next(&g)` ;
  - un générateur appelé comme une fonction (`var s: u64 = range(0, n)`) ;
  - `for (x in f(...))` quand `f` n'est pas un générateur.

Un paramètre jamais modifié, appelé avec une constante (`above(a, n, 500)`), devient cette
constante : `cmp v, 500`. `examples/generators.cl` le vérifie avec `@same_as` : la boucle
fusionnée coûte ce que coûte la boucle écrite à la main, sur Golden Cove et sur Gracemont.

**Une pile dans le générateur** (#362). Un tableau de taille fixe traverse un `yield` : avec `next`, c'est
un champ de la frame, lu et écrit sur place. Un parcours infixe d'arbre garde ainsi sa pile :

```
gen fn infix(root: ptr<Node>) -> u64 {
    var stack: [ptr<Node>; 64]      // la hauteur de l'arbre, au plus : à garantir par l'appelant
    ...
    yield n[0].key
```

`@opt(flatten(g))` sur `while (var x = next(&g))` donne le même assembleur que le `for`, si la frame est
créée dans le même bloc, avant la boucle, et ne sert qu'à elle. Sinon c'est une erreur, qui dit pourquoi.

Cycles par nœud, arbre binaire aléatoire, mesurés sur Golden Cove avec les compteurs du processeur :

| nœuds | `for (x in infix(root))` | `next(&g)` | à la main |
|---|---|---|---|
| 255 | 5,6 à 5,7 | 10,1 | 5,7 à 5,8 |
| 4095 | 5,5 à 5,6 | 10,7 à 11,0 | 5,5 |
| 262144 | 48 | 55 | 48 à 49 |

**Reprendre plus tard : `next(&g)`.** Pour entrelacer deux générateurs, ou en garder un entre
deux appels, l'appelant garde sa frame, une struct dans sa pile :

```
import std.option

var g: range.frame = range(0, n)   // ne lance rien : g.state = 0, les paramètres lus au début
var x: Option<u64> = next(&g)
while (x.tag == Option.Some) {
    s += x.Some
    x = next(&g)
}
```

`next(&g)` appelle `range__next`, une machine à états émise comme une fonction ordinaire :

1. un `goto` sur `g.state`, par la table de sauts du `goto`, vers le début ou vers la reprise
   après le k-ième `yield`, même au milieu d'une boucle ;
2. à chaque `yield`, les variables vivantes après lui rangées dans la frame, l'état écrit, et
   `Option.Some(e)` rendu en deux registres (#62) ;
3. à la reprise, ces variables rechargées ;
4. à la fin, l'état « fini », puis `Option.None` à chaque appel.

L'assembleur l'annonce (`# générateur range : machine à états, 1 point(s) de reprise ;
range.frame.state : 0 début · 1 après le yield l.6 · 2 fini`), et la frame est empruntée avec
`mut` (#63).

`layout` montre la frame avec la raison de chaque champ. La frame ne garde que ce qui traverse
un `yield`, plus les paramètres lus au début du corps :

```
struct range.frame · 32 o · frame du générateur range (ligne 3)
   0   a       u64   paramètre, lu au début
   8   b       u64   paramètre, lu au début ; vivante au yield l.6
  16   i       u64   vivante au yield l.6
  24   state   u8    0 début · 1 après le yield l.6 · 2 fini
```

Une variable morte à chaque `yield` n'y est pas, et le titre le dit (`hors de la frame : t`).

- **Créer et recréer.** `g = range(0, m)` recrée la frame : le générateur repart du début.
- **Passer la frame.** Une fonction qui la reçoit la déclare `g: mut ptr<range.frame>` et
  appelle `next(g)`.
- **Refusé :**
  - copier une frame (`var h: range.frame = g`) ;
  - `next` sur autre chose qu'une frame ;
  - `&x` sur une variable qui traverse un `yield` ;
  - `next` sans `import std.option`.

### `cpu-lang advise` : des réécritures proposées, jamais imposées

Les passes d'un compilateur optimisant, en propositions : chaque réécriture est un diff du
source, avec son gain simulé et ce qui l'a vérifiée. Rien ne change sans `--apply N`.

Les réécritures sont évaluées en parallèle, une par processus (`CPU_LANG_JOBS=N` pour en
limiter le nombre ; par défaut, les CPU disponibles). Une fonction dont le code ne change pas,
ni celui des fonctions qu'elle appelle, garde les cycles simulés de l'original et n'est pas
réexécutée pour la vérification : le même code sur les mêmes `@data` donne le même résultat
(`26 fonction(s) sur leurs @data (25 au même code)`).

```
$ cpu-lang advise examples/advise.cl
  n°   réécriture                                              boucle            c/itér.   gain   vérifiée                                     niveau
   1   la boucle ligne 248 est un count : count(x in ...  above:248      14.78 → 0.12   +99%   ✔ 1 test(s), 18 fonction(s) sur leurs @data  sûre
   2   match ligne 152 : une table de 6 constantes, ...        costs:149      26.40 → 2.00   +92%   ✔ ...                                        sûre
   3   x = min(x, lim) sans branchement (ligne 113) : ...      clipped:111    13.20 → 1.49   +89%   ✔ ...                                        sûre
   4   la recherche ligne 332 en @vectorize whil...  first_over:332  1.50 → 0.19   +88%   ✔ ...                                        hypothèse
   5   la boucle ligne 261 en for i in 0..n : vector...  axpy:261        1.01 → 0.13   +87%   ✔ ...                                        hypothèse
   6   d ne change jamais : comptime d = 10 (ligne 86)         tens:87        10.00 → 1.67   +83%   ✔ ...                                        sûre
   7   bucket_10 : bucket avec width = 10 à la compil...  histo:219      20.00 → 3.75   +81%   ✔ ...                                        sûre
   8   échanger les boucles lignes 287 et 289 : la ...  col_sum:289     3.37 → 1.00   +70%   ✔ ...                                        sûre
   9   h(...) appelle toujours twice : un appel direct  doubled:236     3.00 → 1.50   +50%   ✔ ...                                        sûre
  10   sortir scale * bias + 1 de la boucle ligne 23           scaled_sum:23   2.00 → 1.00   +50%   ✔ ...                                        sûre
  12   acc : 2 variable(s) au lieu d'un tableau en pile ... moments:177     1.83 → 1.17   +36%   ✔ ...                                        sûre
  13   i += 1 ligne 307 ne déborde pas (i < n ...  checked_total:305  1.50 → 1.00   +33%   ✔ ...                                     sûre
  14   fusionner les boucles lignes 271 et 276 : un...  two_passes:271  1.98 → 1.32   +33%   ✔ ...                                        hypothèse
  15   applied_twice : applied sans h, ses appels...  applied:316     2.00 → 1.49   +25%   ✔ ...                                        sûre
  16   i * a, i * b : une addition par tour au lieu d'une ...  stamps:100      2.00 → 1.51   +25%   ✔ ...                                        sûre
  20   p : 2 champ(s) sur 3 lu(s) (value, weight), ...         weighted:35     2.31 → 2.00   +14%   ✔ 1 test(s)                                  hypothèse
  21   out noalias, puis : lire k[0], k[1], k[2] une fois ...  rescale:126     1.32 → 1.16   +12%   ✔ ...                                        hypothèse
  22   rescale_apart : lire k[0], k[1], k[2] une ...  rescale:126     1.32 → 1.17   +11%   ✔ ...                                        sûre
  23   @inline sur clamp, appelée dans la boucle ligne 55      clamped_sum:55 16.77 → 14.96  +11%   ✔ ...                                        sûre
  24   lire p[0].scale, p[0].bias, p[0].shift une fois, ...    affine_sum:74   1.33 → 1.20   +10%   ✔ ...                                        sûre
   ...
  58   struct Sample : champs du plus grand au plus petit ...  weighted:35     2.31 → 2.33    -1%   ✔ 1 test(s)                                  hypothèse
10. sortir scale * bias + 1 de la boucle ligne 23 (calculé une fois, avant)
@@ -22,4 +22,5 @@
     var i: u64 = 0
+    var inv0: u64 = scale * bias + 1
     while (i < n) {
-        s += a[i] * (scale * bias + 1)
+        s += a[i] * inv0
```

- **Les réécritures** :
  - **une annotation** : une seule ligne au-dessus de la boucle, qui reste écrite comme elle est. advise essaie
    les passes de `@opt` (`licm`, `cse`, `strength_reduce`, `lftr`, et `if_convert` là où le prédicteur simulé
    se trompe) et nomme celles qui s'appliquent : `@opt(licm, cse, strength_reduce)`. Rien n'est proposé
    dans une fonction qui a déjà un `@opt` ;
  - **un invariant de boucle** : un calcul dont aucune variable ne change dans la boucle est
    fait une fois, avant elle. Seulement `+ - * & | ^ << >> min max` et les conversions : une
    division pourrait faire planter le programme avant une boucle qui ne tourne jamais.
    Aucune proposition sous `@overflow(check)`, ni dans une fonction qui prend l'adresse
    d'une variable (`&x`), ni dans une boucle qui contient de l'assembleur ;
  - **une lecture répétée** : `p[i].value` lu plusieurs fois, rien entre les lectures qui
    puisse changer la mémoire (une écriture, un appel, de l'assembleur), est lu une fois dans
    une variable ;
  - **l'ordre des champs d'une structure** : du plus grand au plus petit, le bourrage de C
    disparaît (`{ tag: u8, value: u64, weight: u8 }` : 24 → 16 octets) ;
  - **`@inline`** sur une fonction qu'une boucle appelle (ni récursive, ni importée) ;
  - **`tail`** sur un `return f(x)` qui peut être un appel terminal. Vers la fonction
    elle-même, la récursion devient une boucle. Il n'y a pas de boucle « avant » à comparer :
    la table montre le coût de la boucle obtenue, avec « boucle » dans la colonne du gain.
    Vers une autre fonction, le gain est celui des boucles qui l'appellent (`is_odd` dans une
    boucle : 13,5 → 11,5 simulé). Le diff s'affiche même sans gain simulé : la pile ne grandit
    plus ;
  - **le déroulage**, ×2 et ×4, d'une boucle `while (i < n) { ...; i += 1 }` dont le corps
    n'est fait que d'affectations, chacune seule sur sa ligne. Le corps est écrit U fois (la
    copie k lit `i + k`), puis la boucle telle qu'elle était traite les derniers éléments.
    Une somme entière (`s += e`, `s` lu nulle part ailleurs dans le corps) est coupée en U
    parties, réunies après : U chaînes de dépendance au lieu d'une. Une somme flottante est
    proposée des deux façons : entière (résultat identique au bit près), et coupée en parties,
    « l'arrondi change ». Les additions se font alors dans un autre ordre, et le résultat
    flottant n'est comparé qu'à une tolérance relative près (f32 : 1e-4, f64 : 1e-10) ;
    l'écart vu s'affiche (`écart relatif total ≈ 7.6e-07`). Les variables du corps sont renommées dans
    chaque copie. Ni appel (l'`@inline` d'abord), ni `if`. Le gain se compare par élément :
    les cycles d'un tour de la boucle déroulée divisés par U. `weighted` :

    | | Golden Cove : simulé, mesuré | Gracemont : simulé, mesuré |
    |---|---|---|
    | tel quel | 2,33, 2,57 | 3,35, 3,77 |
    | ×2 | 2,33, 2,49 | 3,08, 3,51 |
    | ×4 | 2,16, 2,43 | 2,65, 3,17 |

    `scaled_sum` ne gagne rien (2,00 → 2,00) : deux `imul` par élément, le port 1 la limite,
    pas la boucle. Une somme de `f32` (`s += a[i] * 0.1`), elle, est limitée par la latence de
    l'addition, et la couper paie pleinement :

    | | Golden Cove : simulé, mesuré | Gracemont : simulé, mesuré |
    |---|---|---|
    | tel quel | 4,00, 4,67 | 6,00, 5,97 |
    | ×2, 2 parties | 2,00, 2,40 | 3,00, 2,99 |
    | ×4, 4 parties | 1,00, 1,20 | 1,50, 1,50 |

    Le diff ne s'affiche que pour un gain ;
  - **un tableau par champ** : une fonction qui reçoit `p: ptr<Sample>` et n'en lit que
    certains champs fait venir les autres dans chaque ligne de cache (« 2 champ(s) sur 3
    lu(s) (value, weight), 9 octets utiles sur 24 par élément »). Elle reçoit un tableau par
    champ lu (`p_value: ptr<u64>, p_weight: ptr<u8>`, `p[i].value` devenu `p_value[i]`).
    Ses appelants changent aussi, quand chacun lui passe un tableau de `Sample` du fichier,
    local (`var a: [Sample; N]`) ou global, qui ne sert qu'à `a[i].champ`. Ce tableau devient
    un tableau par champ (`a_tag`, `a_value`, `a_weight`), et l'appel reçoit ceux des
    champs lus. Les tests du fichier vérifient la réécriture ; les `@data` ne veulent plus
    dire la même chose. Sinon, un diagnostic : la fonction est simulée seule, et `--apply`
    refuse. C'est le cas quand un appelant passe autre chose, par exemple un pointeur qu'il
    a reçu. C'est aussi le cas quand aucun appel n'est dans le fichier : les appelants sont
    ailleurs. `weighted`, simulé 2,31 → 2,00, mesuré :

    | n | Golden Cove | Gracemont |
    |---|---|---|
    | 1024 (dans le L1) | 2,51 → 2,39 (−5 %) | 3,78 → 3,13 (−17 %) |
    | 131 072 (3 Mio) | 2,65 → 2,16 (−18 %) | 3,89 → 3,19 (−18 %) |
  - **une plage** : sous `@overflow(check)`, un compteur `i += 1` vérifié alors qu'il ne
    peut pas déborder. Dans `while (i < n) { … i += 1 }` (ou un `do … while`), `i` part de
    0, ce pas est le seul à l'écrire, `n` est du type de `i` et la boucle ne l'écrit pas :
    `i < n` tient juste avant le pas, donc `i + 1 <= n` tient dans le type. Le pas passe dans
    `overflow(wrap) { i += 1 }`, avec un saut de moins par tour. C'est ce que fait rustc en
    release, mais ici avec une preuve, pas une hypothèse. Le reste du corps garde sa
    vérification. Pas de proposition si le corps appelle une fonction ou contient de
    l'assembleur. `checked_total` (`examples/advise.cl`), par tour : simulé Golden Cove
    1,50 → 1,00 et Gracemont 2,00 → 1,68 ; mesuré avec `--method tsc` à n = 65 536,
    2,31 → 1,47 et 2,12 → 1,35.
    Au-delà du compteur, une analyse de plages (`intervals.py`) : un intervalle par variable
    entière avant chaque instruction. Elle tient compte des constantes, des types (un `u8` lu :
    0 à 255), des conversions, des masques (`x & 255`), des décalages, et des tests des `if`
    et des boucles (`i < n - 1` dans la boucle). Une boucle est reprise jusqu'à ce que ses
    plages ne bougent plus ; ce qui grandit encore après trois tours prend tout son type, puis
    le test de la boucle le resserre. Un accumulateur (`s += e`, e ≥ 0, une fois par tour)
    d'une boucle comptée est borné par le nombre de tours, ce que des intervalles seuls ne
    voient pas. Sous `check`, une opération qui sort de son type s'arrête : la suite ne voit
    que les valeurs qui tiennent. Toute affectation vérifiée dont chaque `+ - *` reste dans son
    type passe dans `overflow(wrap) { }`, une déclaration sur trois lignes pour rester
    visible après. Les quatre cas : la somme de `n` octets (`s += u64(a[i])`, au plus
    255 · n), `var j: u64 = i + 1` sous `i < n - 1`, `i += 4` sous `i + 4 <= n`, `x * y`
    de deux valeurs masquées par 255. La borne d'un paramètre peut venir de sa valeur
    `@data` (`n <= 4096`) : c'est alors une hypothèse. Une fonction avec de l'assembleur
    n'est pas analysée ; une variable dont l'adresse est prise, ou écrite dans une boucle à
    `break` ou `continue`, prend tout son type ;
  - **un alignement de boucles** : `@align_loops(32)` sur une fonction dont une boucle
    intérieure, posée sur sa frontière de 16 octets, touche un bloc de 32 octets de plus
    que sa taille n'en demande (« 21 octets, 2 blocs au lieu de 1 »). À chaque tour, le
    front-end va chercher un bloc pour quelques octets. Gracemont lit le code par fenêtres
    de 32 octets ; Golden Cove rejoue ses petites boucles depuis le LSD et ne gagne rien.
    Mesuré avec `--method tsc`, par tour :

    | boucle | Gracemont simulé | Gracemont mesuré | Golden Cove mesuré |
    |---|---|---|---|
    | `apart` (`alias.cl`) | 2,00 → 1,45 | 2,32 → 1,57 | 0,98 → 0,89 |
    | `histogram_max` (`data.cl`) | 2,00 → 1,00 | 2,01 → 1,42 | 1,36 → 1,33 |
    | `sum_with_call` (`control.cl`) | 3,96 → 2,97 | 4,10 → 3,11 | 2,32 → 2,31 |
    | `count_sorted` (`branch.cl`) | 2,09 → 1,82 | 2,01 → 1,81 | 1,00 → 1,08 |
    | `sum_inlined` (`control.cl`) | 2,29 → 2,57 | 2,30 → 2,30 | |

    Le modèle se trompe sur `sum_inlined` : il annonce une perte qui ne se mesure pas
    (#184). L'alignement des données n'a rien à proposer : les globales sont déjà
    sur 32 octets dès 32 octets (une lecture ymm ne coupe jamais de ligne), et l'adresse
    d'un paramètre appartient à l'appelant (`align 32` n'y change que `vmovaps`) ;
  - **des champs chauds et froids** : une fonction qui lit deux champs ou plus d'un
    `p: ptr<Sample>`, mais pas tous, reçoit une structure des seuls champs lus
    (`SampleHot`, du plus grand au plus petit). Les autres vont dans `SampleCold`. Son corps
    ne change pas ; les tableaux de `Sample` de ses appelants deviennent deux tableaux
    (`p_hot`, `p_cold`), comme pour un tableau par champ, et l'appel reçoit `p_hot`. Une
    ligne de cache n'apporte plus que des champs chauds. Si un seul champ est lu, c'est un
    tableau par champ. Comme lui, c'est une hypothèse vérifiée par les tests : les `@data`
    changent de sens. `weighted`, de 24 à 16 octets par élément : simulé dans le L1 sans
    gain (2,31 → 2,33). Mesuré avec `--method tsc` à n = 131 072 (3 Mio → 2 Mio), Golden
    Cove 2,62 → 2,46 et Gracemont 3,87 → 3,62 ; un tableau par champ y fait mieux
    (9 octets) ;
  - **la niche d'une énumération** : une structure qui garde un drapeau 0/1 (`used: u8`) à
    côté d'un champ d'enum qui laisse des valeurs libres (`op: Op`, 4 variantes dans un
    `u8`) perd le drapeau : « absent » s'écrit avec une valeur qu'aucune variante n'a
    (`const OP_NONE = 4`). C'est la niche de Rust, où `Option<Op>` tient en un octet.
    `x.used = 0` devient `x.op = OP_NONE`, `x.used == 1` devient `x.op != OP_NONE`, et
    `x.used = 1` disparaît. `x.used == 1 && x.op == Op.Add` devient `x.op == Op.Add`, un
    chargement et un test de moins : aucune variante ne vaut `OP_NONE`. Conditions : chaque
    usage du drapeau est une écriture de 0 ou 1, ou un test contre 0 ou 1. Une écriture de 1
    a, dans le même bloc, une écriture du champ d'enum, qui dit ce que la case contient. Le
    drapeau lu comme un nombre (`c += u64(s[i].used)`), une enum de 256 valeurs, et rien
    n'est proposé. La disposition change : c'est une hypothèse vérifiée par les tests.
    `count_adds` (`examples/advise.cl`, 2 → 1 octet par case), mesuré avec `--method tsc`
    sur `@data(s = const(1))` (`used = 1, op = Sub` avant, `op = Sub` après) :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 1,50 → 1,00 | 2,27 → 1,06 |
    | Gracemont | 2,00 → 3,00 | 1,99 → 2,98 |

    Sur Gracemont, la boucle raccourcie chevauche deux fenêtres de 32 octets. Le modèle
    prévoit ce recul, et `@align_loops(32)` le rattrape (2,00 simulé, 1,99 mesuré) ;
  - **l'unswitching** : un `if` dont le test ne change d'aucun tour à l'autre (`mode == 1`,
    `mode` un paramètre que la boucle n'écrit pas ; ni lecture mémoire, ni appel, ni division)
    est testé une fois, avant, et la boucle est copiée dans chaque branche, sans lui. Les
    variables déclarées dans la boucle sont renommées dans la seconde copie (`x_0`). La table
    compare la boucle telle qu'elle est écrite à la copie de la branche « alors ». La boucle
    entière doit se réimprimer telle qu'elle est écrite (`reprint.py`) : un commentaire à
    l'intérieur, une annotation (`@expect`), une forme que le parseur réécrit (`if (o)`
    devient `if (o != 0)`), et rien n'est proposé. Sur `scale` (un `* 3` ou un `+ 7` selon
    `mode`, n = 16 384) :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 2,00 → 1,00 | 1,17–1,25 → 1,07 |
    | Gracemont | 1,99 → 2,00 | 2,24 → 2,24 |

    Le branchement est toujours bien prédit : le P-core le paie peu, et le modèle surestime la
    boucle d'origine. Sur l'E-core, rien ne change : les deux boucles chevauchent deux
    fenêtres de 32 octets, et Gracemont en charge une par cycle (voir le modèle Gracemont ;
    le modèle annonçait d'abord 2,00 → 1,20, avant que cette règle y soit).
  - **une version** (le *loop versioning* de LLVM) : ce que `noalias` débloquerait, sans
    l'hypothèse. La fonction reçoit une copie, `rescale_apart`, avec le `noalias` et la
    réécriture qu'il permet. L'original l'appelle quand un test à l'exécution montre que
    les tampons ne se chevauchent pas : chaque pointeur écrit contre les autres, sur les
    éléments que les boucles touchent (`&out[n] <= k || &k[3] <= out`). Sinon, c'est le
    corps d'origine qui tourne. Un `do … while` touche `out[0]` même à n = 0 : la copie
    n'est alors appelée que si `n > 0`. Il n'y a qu'un test par appel. L'étendue de chaque
    accès doit s'écrire avec les paramètres : `p[3]`, `p[i]` avec `i < n`, `p[i + 1]`. Un
    `p[2 * i]` ou un pointeur passé à une autre fonction empêchent la proposition. Le gain
    se lit sur la boucle de la copie (`Rewrite.copy`). `rescale` : simulé Golden Cove
    1,32 → 1,17, Gracemont 1,99 → 2,03 ; mesuré avec `--method tsc`, par élément,
    2,05 → 1,48 et 2,24 → 2,24 ;
  - **un échange de boucles** : deux boucles imbriquées dont l'intérieure parcourt une
    colonne (`k = 64 * i + j`, `i` le compteur intérieur : une ligne plus loin à chaque
    tour, donc une nouvelle ligne de cache). Les boucles sont échangées, et l'intérieure
    parcourt alors une ligne. C'est légal parce que le corps n'écrit pas en mémoire : il ne
    fait que des sommes, dont seul l'ordre change (exact sur des entiers ; sur des
    flottants, l'arrondi change : c'est une hypothèse). Les bornes ne doivent pas dépendre
    l'une de l'autre. Le gain se lit sur la boucle intérieure, par élément : le nombre de
    tours de l'extérieure change (`Rewrite.compared`). `col_sum` (`examples/advise.cl`) :
    simulé Golden Cove 3,37 → 1,00, Gracemont 4,00 → 1,56. Mesuré avec `--method tsc`, en
    cycles pour toute la fonction :

    | | 256 × 64 (128 Kio, en L2) | 4096 × 64 (2 Mio) |
    |---|---|---|
    | Golden Cove | 35 375 → 33 140 | 1 776 580 → 426 219 (÷ 4,2) |
    | Gracemont | 40 615 → 24 876 | 1 310 764 → 400 423 (÷ 3,3) |

    En L2, le prefetcher de Golden Cove suit le pas fixe : l'échange y gagne peu. Hors L2,
    il gagne sur les deux cœurs. Sur la matrice de 2 Mio, le simulateur surestime le coût
    d'une colonne sur Golden Cove (20,8 cycles par élément simulés, 6,8 mesurés : #173) ;
  - **une fusion** : deux boucles à la suite sur le même `0..n`, chaque élément touché à
    `[i]` seulement, la seconde ne lisant aucune variable que la première calcule (une
    somme de toute la première boucle l'interdit) : une seule boucle. Chaque élément est lu
    une fois au lieu de deux, et le surcoût d'une boucle disparaît : c'est la fusion
    d'itérateurs de Rust, écrite à la main. La légalité vient du test de dépendance : tout
    se passe à `[i]`, rien ne passe d'une boucle à l'autre sinon les éléments du même tour.
    Si deux tableaux peuvent se recouvrir avec un décalage, c'est une hypothèse. Le gain
    compare les deux boucles d'avant à la boucle d'après. `two_passes`
    (`examples/advise.cl`), par élément, les deux boucles comptées, mesuré avec
    `--method tsc` :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 1,98 → 1,32 | 3,96 → 3,11 |
    | Gracemont | 4,00 → 1,97 | 4,60 → 2,61 |

    La fission est l'inverse, plus bas ;
  - **une fission** : une boucle qui déborde des registres (des accès à la pile à chaque
    tour, `spills_per_iter`) et dont le corps se coupe en groupes indépendants : des
    instructions qui ne partagent aucune variable écrite dans la boucle, ni un tableau que
    l'une d'elles écrit. Elle devient deux boucles sur `0..n`, le compteur remis à 0 entre
    elles, et chacune tient moins de valeurs à la fois. C'est l'inverse de la fusion, et
    c'est légal pour la même raison. Le gain compare la boucle d'avant aux deux boucles
    d'après (`Rewrite.split`). `two_stats` (14 sommes, 12 accès à la pile par tour), mesuré
    avec `--method tsc` en cycles pour toute la fonction :

    | n | | simulé (par tour) | mesuré |
    |---|---|---|---|
    | 2048 (dans le L1) | Golden Cove | 8,67 → 8,31 | 21 739 → 21 280 (−2 %) |
    | 2048 | Gracemont | 15,00 → 12,81 | 21 761 → 26 645 (+22 %) |
    | 65 536 | Golden Cove | | 583 195 → 574 589 (−1,5 %) |
    | 65 536 | Gracemont | | 691 092 → 785 934 (+14 %) |

    La mesure ne confirme pas le gain. Un spill relu par le store buffer coûte peu, et la
    seconde boucle relit le compteur. Sur Gracemont, le modèle surestime le coût des spills
    et promet un gain que la machine ne donne pas (#188). La proposition reste,
    jusqu'à ce que le modèle soit recalé : vérifier avec `bench` avant de l'appliquer ;
  - **une vectorisation** : un `while` sur des tableaux flottants dont le corps n'écrit que
    des éléments `[i]`, calculés à partir d'éléments `[i]` (`out[i] = a[i] * 2.0 + b[i]`),
    devient `for i in 0..n`. Le langage le génère vectorisé, 8 `f32` ou 4 `f64` par tour.
    Le langage ne vectorise jamais en cachette ; advise dit où il le pourrait. Si deux
    tableaux se recouvrent avec un décalage (`out = a + 1`), le résultat change : c'est
    une hypothèse, sauf si `alias.py` prouve qu'ils sont distincts. Un `a[i + 1]` ou une
    valeur portée d'un tour à l'autre (une somme partielle) empêchent la proposition.
    `axpy` (`examples/advise.cl`), par élément : simulé à n = 4096 (en L1), Golden Cove
    1,01 → 0,13 et Gracemont 2,00 → 0,50 ; mesuré avec `--method tsc` à n = 65 536 (trois
    tableaux en L2), 1,72 → 0,46 et 2,18 → 0,62 ;
  - **une recherche vectorisée** : `while (i < n && a[i] OP x) { i += 1 }` écrite sans
    annotation, ou `while (i < n) { if (a[i] OP x) { break } i += 1 }`, devient `@vectorize
    while (i < n && a[i] OP' x)`, avec la comparaison inverse pour la forme `break`. C'est
    un vecteur d'éléments par test : 8 `f32`, 4 `f64`, 8 `i32`/`u32`, 32 octets. Les
    derniers éléments passent par la boucle scalaire, et rien n'est lu après `n`. Sur des
    flottants, la forme `break` est une hypothèse : la recherche vectorisée s'arrête sur un
    NaN, la boucle d'origine non. Un `u64`, ou `<` sur des octets, n'ont pas de comparaison
    vectorielle : pas de proposition. Le coût d'une boucle générée (`@vectorize`, `for`,
    une réduction) se compare par élément. Mesuré avec `--method tsc` à n = 65 536, en
    cycles pour toute la fonction :

    | | Golden Cove | Gracemont |
    |---|---|---|
    | `first_above` (f32, forme `break`) | 100 394 → 12 582 (÷ 8,0) | 134 674 → 20 437 (÷ 6,6) |
    | `find_byte` (u8, sans annotation) | 65 095 → 4 387 (÷ 15) | 104 411 → 5 140 (÷ 20) |
  - **un paramètre de type `fn` dévirtualisé** : `applied(h: fn(u64) -> u64, a, n)`, dont
    chaque appel du fichier passe la même fonction (`applied(&twice, a, n)`), et où `h` n'est
    qu'appelé (ni écrit, ni passé plus loin, ni rangé). advise propose une copie
    `applied_twice` sans `h`, où les `h(x)` deviennent `twice(x)`, et les appels vont à la
    copie. Si deux appels passent deux fonctions différentes, il n'y a pas de proposition.
    La boucle se compare dans la copie (`Rewrite.copy`). Simulé Golden Cove 2,00 → 1,49,
    Gracemont 3,00 → 3,00 ; mesuré (la même boucle, un appel indirect contre un appel
    direct, `--method tsc`) 3,97 → 1,98 et 5,10 → 3,11. Le simulateur sous-estime l'appel
    indirect sur Gracemont (#187) ;
  - **un idiome** : une boucle sur un tableau flottant, écrite à la main, que fait une
    réduction du langage. Un comptage (`if (a[i] > c) { k += 1 }`) devient `count(x in xs
    if x > c)`, une somme (`s += a[i]`) devient `sum`, `m = max(m, a[i])` devient `max` (ou
    `min`), sur une tranche `slice(a, n)`. La réduction est générée vectorisée : 8 `f32` ou
    4 `f64` par tour, et un masque à la place du branchement pour un filtre. La somme
    additionne dans un autre ordre : l'arrondi change, c'est une hypothèse. Il faut que
    l'indice parte de 0, avance de 1, et ne soit pas lu après la boucle. Les réductions du
    langage ne prennent que des flottants (`count`, `max`) ; le reste attend le langage
    (#168). Par élément, n = 65 536, mesuré avec
    `--method tsc` :

    | | Golden Cove simulé | mesuré | Gracemont simulé | mesuré |
    |---|---|---|---|---|
    | `count` (`above`) | 14,78 → 0,12 | 14,70 → 0,20 | 16,87 → 0,25 | 15,51 → 0,31 |
    | `max` | 4,00 → 0,50 | 3,97 → 0,50 | 3,00 → 0,38 | 2,99 → 0,37 |

    Une boucle qui compte les bits d'un entier non signé, à la main, devient
    `c += popcount(x)`. Deux formes, dans un ordre ou l'autre : bit à bit (`c += x & 1` et
    `x >>= 1`), ou un tour par bit à 1 (`x &= x - 1` et `c += 1`). La boucle laisse `x` à 0 :
    `x = 0` suit quand `x` est relu après. Un `x` signé (`x >>= 1` d'un négatif n'atteint
    jamais 0), une boucle qui fait autre chose, un compteur plus étroit que `x`, et rien
    n'est proposé. `total_bits` (`examples/advise.cl`, des nombres jusqu'à un million, une
    vingtaine de bits), par élément, n = 16 384 :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 34,34 → 1,00 | 44,72 → 1,23 |
    | Gracemont | 47,57 → 2,00 | 43,68 → 2,12 |

    Une boucle de copie (`while (i < n) { b[i] = a[i] ; i += 1 }`, des `u8`, `u64` ou `f32`,
    `i` parti de 0 et non relu) devient `copy_u64(b, a, n)` de `std.mem` (ajouté aux
    `import`), 32 octets par vecteur. Comme pour `memcpy`, les deux blocs ne doivent pas se
    chevaucher. Deux tableaux distincts (deux globales) : la réécriture est sûre. Deux
    paramètres : c'est une hypothèse. La même base, ou `@data(b = a)`, et rien n'est proposé.
    Le gain compare la boucle à celle de `copy_u8`, ramenée à un élément. `copied`
    (`examples/advise.cl`, 2048 `u64`) : Golden Cove simulé 1,00 → 0,125 cycle par élément,
    Gracemont 0,92 → 0,31. Mesuré par copie de 1024 `u64`, voir `std.mem` (726 → 247 et
    2055 → 430 cycles) ;
  - **une dévirtualisation** : `var h: fn(u64) -> u64 = &twice`, que rien ne réaffecte et
    dont la valeur ne sort pas de la fonction : ses appels `h(x)` deviennent `twice(x)`. Un
    appelé inconnu efface tous les registres caller-saved ; un appel direct ne coûte que
    ceux que la fonction écrit vraiment, le prédicteur n'a plus de cible indirecte à
    deviner, et la fonction peut ensuite être `@inline`. `doubled` (`examples/advise.cl`) :
    Golden Cove simulé 3,00 → 1,50, mesuré 4,63 → 2,32 (`--method tsc`). Sur Gracemont, le
    modèle ne voit rien (2,96 → 2,96) et la mesure, faite sur une machine chargée, n'est pas
    concluante (de 3,17 → 3,16 à 2,08 → 2,61 d'un essai à l'autre). Pour un paramètre
    (`applied(&twice, a, n)`), voir plus haut ;
  - **une spécialisation** : `f(x, 10)` appelée dans une boucle, la constante toujours la
    même à cet appel, et `f` n'écrit pas ce paramètre. On propose une copie `f_10` où le
    paramètre devient `comptime width = 10`, et seul cet appel change. Le compilateur plie
    alors ce à quoi le paramètre participe : une division par lui devient une
    multiplication, un produit par 8 un décalage. C'est l'argument `constexpr` de C++ ou le
    paramètre `const` générique de Rust. Pas de proposition pour une fonction récursive,
    `@inline`, ou à variantes. `histo` (`examples/advise.cl`, `bucket(a[i], 10)` fait
    `x / width + x % width`), mesuré avec `--method tsc` :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 20,00 → 3,75 | 19,89 → 4,60 |
    | Gracemont | 18,00 → 5,01 | 17,16 → 5,07 |

    `--method pmu` rend ici des chiffres faux : une boucle qui appelle une fonction ne s'y
    mesure pas encore (#166) ;
  - **un chemin froid** : un `if` dans une boucle dont le bloc ne s'exécute presque jamais
    sur les `@data` (le simulateur compte les passages : au plus une fois sur 20) et fait
    plus qu'une instruction, ou un appel. On propose `@cold` devant : le bloc part après la
    fonction, la boucle file tout droit (un saut non pris), et l'appel rare ne réserve plus
    de registres. C'est le `[[unlikely]]` de C++ ou le `#[cold]` de Rust, mais déduit de la
    part mesurée au lieu d'être deviné. `guarded` (`examples/advise.cl`, `x > 990` une fois
    sur 80, un appel dans le bloc), mesuré avec `--method tsc` :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 1,31 → 1,36 | 2,19 → 1,66 |
    | Gracemont | 3,18 → 2,21 | 3,43 → 2,47 |

    Sur Golden Cove, le modèle prévoit un léger recul, alors que la machine gagne un quart
    (#165) ;
  - **SROA** (*scalar replacement of aggregates*) : un tableau local lu et écrit seulement à
    des indices constants (`acc[0].sum`, `t[2]`), dont le nom n'est jamais passé ailleurs
    (argument d'un appel, `&acc`), devient une variable par case (`acc_sum`, `acc_sq`,
    `t_2`). Elle tient dans un registre, au lieu d'être relue et réécrite en pile à chaque
    tour. Au plus 16 variables ; des champs scalaires seulement ; un indice variable, une
    lecture dans une condition ou une union empêchent la proposition. `moments`
    (`examples/advise.cl`) :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 1,83 → 1,17 | 2,00 → 1,49 |
    | Gracemont | 2,31 → 2,39 | 2,40 → 2,29 |

    Une chaîne qui passe par la pile ne coûte que 2 cycles par tour sur ces cœurs, pas les
    5 d'un load : le transfert store → load est rapide. Quand une autre chaîne domine (un
    `max`, qui fait `cmp` + `cmov`, 2 cycles), la SROA ne gagne rien, ni simulée ni
    mesurée ;
  - **une table** : un `match` dont chaque bras ne fait que donner une constante à la même
    variable (`0 => { c = 3 }`), avec un `else`, devient une table `const` lue à
    `min(op, N)`. La dernière case de la table est la valeur du `else`, et les trous
    prennent aussi cette valeur. On lit une case au lieu de passer par la table de sauts et
    son saut indirect (ou par une chaîne de `cmp`) : il n'y a plus de branchement que le
    prédicteur puisse rater. C'est le *switch-to-lookup* de LLVM. Il faut une valeur `u64`,
    des valeurs de bras entières, positives et inférieures à 256. Pas de proposition sans
    `else` (une valeur qu'aucun bras ne nomme laisse la variable telle quelle), ni pour un
    bras qui fait deux choses, ni sur une énumération. `costs` (`examples/advise.cl`, `op`
    au hasard entre 0 et 5), mesuré avec `--method tsc` :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 26,40 → 2,00 | 23,77 → 3,96 |
    | Gracemont | 19,66 → 2,32 | 21,20 → 2,50 |
  - **`noalias`** sur un paramètre pointeur dont le tampon `@data` n'est partagé par aucun
    autre paramètre, quand il débloque une réécriture que l'analyse d'alias retenait.
    `noalias` seul ne change aucune instruction : la proposition le pose avec ce qu'il
    débloque (aujourd'hui une lecture invariante ou une lecture répétée), et c'est
    l'hypothèse nommée par `--apply`. Le pointeur écrit est préféré (la destination). Un
    `@data(b = a)` qui place `b` dans `a` l'interdit (le langage refuserait aussi ce
    `noalias`). `rescale` (`examples/advise.cl`) : `out[i] = a[i] * k[0] + k[1] >> k[2]`,
    `out` et `k` sont deux `ptr<u64>`. Mesuré avec `--method tsc` :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 1,32 → 1,16 | 2,02 → 1,50 |
    | Gracemont | 1,99 → 2,10 | 2,24 → 2,24 |
  - **sans branchement** : `if (x > lim) { x = lim }` devient `x = min(x, lim)` (`cmp` et
    `cmov`), et `if (x > m) { m = x }` devient `m = max(m, x)`. Seulement si le prédicteur
    simulé rate ce branchement sur les `@data` (au moins 0,02 fois par tour). Sinon, le
    `cmov` place la comparaison sur la chaîne de dépendances, alors qu'un branchement bien
    prédit ne coûte presque rien : un maximum courant change rarement, il n'est pas
    proposé. Entiers de 32 ou 64 bits ; l'autre valeur est un nom ou une constante (calculée
    désormais à chaque tour, elle ne doit pas pouvoir planter) ; un `if` qui fait autre
    chose, ou qui a un `else`, n'est pas proposé. `clipped` (`examples/advise.cl`, x > 500
    une fois sur deux au hasard), mesuré avec `bench --method tsc` sur ses `@data` :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 13,20 → 1,49 | 3,35 → 1,68 |
    | Gracemont | 11,61 → 1,99 | 3,90 → 2,25 |

    Le gain est réel, mais le modèle surestime le coût d'origine : en 20 appels sur les mêmes
    4096 éléments, le prédicteur réel en apprend une partie, et le prédicteur simulé non.
    `bench --method pmu` ne voit aucun gain ici (1,00 → 1,50) : son noyau ne lit pas les
    `@data` (tableaux remplis d'un motif fixe, scalaires à 0, donc `lim = 0`), et le
    branchement y est toujours pris ;
  - **une réduction de force** : `i * k` dans une boucle dont le compteur avance par
    `i += 1` (dernière instruction du corps, pas de `continue`, `i` écrit nulle part
    ailleurs) : une multiplication par tour. Une variable `ix0 = i * k`, posée avant la
    boucle et avancée de `k` avec `i`, la remplace par une addition. C'est juste même en
    débordement : `(i + 1) * k = i * k + k` modulo 2^64. Pas de proposition pour
    `i * 4` ni pour `a[3*i]` : l'adresse ou un `lea` les calculent gratuitement. Pas de
    proposition non plus sous `overflow check`. Dans un `for`, les variables réduites
    avancent à la fin du corps, avant le pas du `for`. Le langage n'accepte pas
    `a[i * k]` avec `k` variable ; l'indice `a[16 * i]`, lui, coûte un `imul` et est proposé. `stamps`
    (`examples/advise.cl`, deux produits) et `mixes` (trois produits), n = 4096 :

    | | simulé | mesuré |
    |---|---|---|
    | `stamps`, Golden Cove | 2,00 → 1,51 | 2,00 → 1,50 |
    | `stamps`, Gracemont | 2,88 → 2,04 | 2,91 → 2,00 |
    | `mixes`, Golden Cove | 3,00 → 1,84 | 3,00 → 2,00 |
    | `mixes`, Gracemont | 3,91 → 2,75 | 3,60 → 2,46 |

    Le modèle a raison ici : `imul` ne passe que par un port (le port 1).

    **LFTR** (le test remplacé, comme dans LLVM) : quand `i` ne sert plus qu'au test
    `while (i < n)` et à son pas, le test porte sur la variable réduite (`ix0 < end0`,
    `end0 = n * c`) et `i` disparaît de la boucle. Une proposition à part, en hypothèse :
    `n * c` ne doit pas déborder (`c` est une constante positive). `i` lu après la boucle :
    pas de LFTR. `spread` (`examples/advise.cl`, `s ^= i * 1000003`), mesuré avec
    `--method tsc` (le noyau PMU ne trouve plus le paramètre de taille quand la borne est
    calculée) :

    | | origine | réduite | + LFTR |
    |---|---|---|---|
    | Golden Cove, simulé | 1,00 | 1,00 | 1,00 |
    | Golden Cove, mesuré | 1,97 | 1,48 | 1,11 |
    | Gracemont, simulé | 2,00 | 1,00 | 1,00 |
    | Gracemont, mesuré | 2,09 | 1,01 | 1,16 |

    Sur Golden Cove, le modèle place la borne sur la chaîne de `s` (1 cycle) et ne voit
    rien à gagner. La machine, elle, gagne à chaque étape ;
  - **une constante** : `var d: u64 = 10` jamais réaffectée (`dataflow.py` : sa seule
    définition, son adresse jamais prise) devient `comptime d = 10` ; `global G: u64 = 5`
    qu'aucune fonction ni aucun test du module n'écrit devient `const G = 5`. C'est une
    hypothèse : du code C lié au programme pourrait l'écrire. Le compilateur écrit alors la
    valeur dans les instructions au lieu de la garder dans un registre ou en mémoire. Une
    division par une constante devient une multiplication (`mul` puis `shr`). Seulement
    `u64` et `i64` : une constante prend le type de l'autre opérande. `tens`
    (`examples/advise.cl`) :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 10,00 → 1,67 | 10,00 → 1,75 |
    | Gracemont | 9,00 → 2,67 | 20,00 → 2,87 |

    Le `div` de 64 bits coûte sur l'E-core deux fois ce que le modèle en dit ;
  - **une lecture invariante** : `p[0].scale` lu à chaque tour, `p` et l'indice inchangés,
    aucune écriture de la boucle qui puisse l'atteindre (`alias.py` : chaque pointeur écrit
    répond `non`) et aucun appel qui pourrait écrire : lu une fois, avant. Toutes les
    lectures invariantes d'une boucle partent ensemble (une seule, l'autre restant, ne
    gagnerait rien). **Sûre** si c'est prouvé : deux objets distincts, un tableau local, une
    boucle sans écriture, et une boucle `do { } while` (elle tourne au moins une fois).
    **Hypothèse** sinon : `noalias`, ou des types d'éléments distincts (`ptr<Params>`
    et `ptr<u32>` : rien dans le langage n'empêche qu'ils se recouvrent), ou un `while` (la
    lecture se fait désormais même si la boucle ne tourne pas, et pourrait lire au-delà d'un
    tampon). `--apply` dit laquelle et demande confirmation. `affine_sum`
    (`examples/advise.cl`, sûre), n = 4096 :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 1,33 → 1,20 | 1,42 → 1,49 |
    | Gracemont | 2,12 → 2,47 | 2,61 → 2,59 |

    Mesuré, rien ne change : trois lectures en cache L1 par tour ne coûtent presque rien,
    le cœur les recouvre avec le reste. Le modèle se trompe dans les deux sens ;
  - **une sous-expression commune** : le même calcul pur (`+ - * & | ^ << >> min max`,
    conversions, sur des scalaires) écrit deux fois dans un bloc, aucune de ses variables
    écrite entre les deux : calculé une fois, dans une variable déclarée avant le premier
    usage (`var cse0: u64 = x * k + m`). Seul le plus grand calcul répété est proposé (pas
    aussi `x * k`). Une écriture en mémoire entre les deux ne gêne pas (elle ne change pas
    une variable locale dont l'adresse n'est pas prise) ; un `if`, une boucle ou un appel
    arrête la recherche. Le calcul d'un indice (`a[i + 4]` deux fois) n'est pas proposé : il
    est dans l'adresse (`[a + i*8 + 32]`), gratuit. Sur `mix` (n = 16 384) :

    | | simulé | mesuré |
    |---|---|---|
    | Golden Cove | 3,00 → 2,17 | 2,96 → 2,19 |
    | Gracemont | 3,90 → 3,55 | 4,70 → 2,92 (machine chargée) |
  - **un appel pur hors de la boucle** : `scale_of(k, m)` dans une boucle, `scale_of` pure
    (`effects.py` : ni écriture mémoire, ni globale écrite, ni assembleur, elle et ce qu'elle
    appelle), ses arguments inchangés par la boucle : appelée une fois, avant. Elle ne doit
    ni piéger (pas de division), ni pouvoir ne pas finir (ni récursion, ni boucle) : elle
    s'exécute désormais même quand la boucle ne tourne pas. Une fonction qui lit la mémoire
    ou une globale (`first(a)`, `k + G`) seulement depuis une boucle qui n'écrit ni mémoire, ni
    globale, ni n'appelle ce qui le pourrait. `sum_scaled` : 3,50 → 2,00 cycles par tour
    simulés ;
  - **le code mort** : une écriture dont aucune lecture ne voit la valeur (`dataflow.py` :
    `x` réécrite avant d'être lue, `t` lue par personne) est retirée, si la calculer ne change
    rien d'autre (ni écriture mémoire, ni appel, ni assembleur, ni division qui pourrait
    piéger). Jusqu'au point fixe : `var x: u64 = a[i] * 3`, lue seulement par `t = x * x`,
    elle-même morte, part aussi (la déclaration reste, sans valeur), et `var t`, qui ne sert
    plus, disparaît. Les lignes après un `return`, un `break` ou un `continue` du même bloc
    sont retirées. Jamais une globale (lue ailleurs), ni une variable dont l'adresse est
    prise (`&x`), ni sous `@overflow(check)`, ni dans une fonction avec de l'assembleur ou des
    `goto`. Une initialisation constante morte (`var last: u64 = 0`) est laissée : elle ne
    coûte rien. L'exemple de `tests/test_advise.py` : 3,01 → 1,00 cycle par tour simulé ;
  - **un prefetch** : dans `while (i < n) { …; i += 1 }`, une lecture `a[j]` après
    `var j = idx[i]` (j non réécrit, ni `a` ni `idx` écrits par la boucle) vient d'une ligne
    que les prefetchers matériels ne devinent pas. En tête du corps :

    ```
    if (64 < n - i) {
        var suivant0: u64 = idx[i + 64]
        prefetcht0 [a + suivant0*8]
    }
    ```

    Le `prefetcht0` se retire aussitôt, son fill buffer attend la ligne, et `a[j]` la trouve
    dans le L1 64 tours plus tard. La distance : la latence de la DRAM divisée par les cycles
    simulés d'un tour, en puissance de 2 de 8 à 64. Le test `64 < n - i` ne lit jamais `idx`
    au-delà de `n`, et ne déborde pas (`i < n`). Un prefetch ne fait jamais de faute, même
    vers une adresse invalide. Pas de proposition si la boucle n'a pas cette forme : sans
    borne, `idx[i + 64]` pourrait lire hors du tableau. Rien sur aarch64 (pas de
    `prefetcht0`), ni pour un élément de structure (pas d'échelle de `lea`). `scattered`
    (`examples/advise.cl`, 16 384 lectures au hasard dans 32 Mio, dix multiplications par
    élément), par tour :

    | | simulé | mesuré (`--method tsc`) |
    |---|---|---|
    | Golden Cove | 11,6 → 10,6 | 11,2 → 10,0 |
    | Gracemont | 34,6 → 32,1 | 53,4 → 31,4 |

    À 65 536 lectures : 13,6 → 10,0 et 69,0 → 31,6 mesurés.

    Le modèle voit le sens du gain mais le sous-estime : il sous-estime la boucle sans
    prefetch (#212 pour Gracemont). Sur une simple somme (`s += a[idx[i]]`), le gain mesuré
    est faible (−4 % et −11 %), et la proposition n'en montre pas ;
- **Le gain est celui du modèle** : la réécriture est compilée et ses boucles simulées à
  côté de celles du source tel qu'il est écrit. La table montre la boucle qu'elle change le
  plus. Un gain nul se montre aussi : lire `p[i].value` une fois ne change rien ici, les
  trois lectures étant déjà fusionnées dans les instructions qui les utilisent.
- **La vérification se fait sur la machine** : les tests du fichier, et chaque fonction avec
  `@data`, appelée sur les mêmes données dans les deux versions. Les deux versions sont
  liées dans un même harnais, leurs symboles renommés par `objcopy`, chacune avec sa copie
  des tampons ; le résultat et les tampons sont comparés octet par octet. Une réécriture qui
  change un résultat est marquée ✘ et `--apply` la refuse. Une structure réordonnée n'est
  vérifiée que par les tests : ses octets de `@data` ne veulent plus dire la même chose.
- **Trois niveaux**, dans la dernière colonne :
  - **sûre** : vérifiée par les tests et par les `@data`, octet par octet ;
  - **hypothèse** : vérifiée par les tests seuls (une structure réordonnée, un tableau par
    champ : la disposition de la mémoire change), ou à une tolérance près (une somme flottante
    coupée en parties). `--apply` demande alors une confirmation, `--oui` la donne d'avance ;
  - **explication** : pas de diff, une ligne qui dit ce que le compilateur fait déjà, pour
    qu'on ne l'écrive pas à la main. Une division non signée par une constante, dans une
    boucle : « déjà une multiplication par l'inverse (mul, shr), pas de div », ou un décalage,
    un masque pour une puissance de deux. `--apply` n'a rien à appliquer.
- **Une instruction n'est réécrite que seule sur sa ligne**, écrite comme l'arbre syntaxique
  l'imprime. Une ligne écrite autrement, ou suivie d'un commentaire, est laissée telle quelle.
- **Mesuré** (P-core) : l'invariant de `scaled_sum` fait passer de 2,84 à 1,72 cycle par
  itération (simulé : 2,00 → 1,00).
- **La structure réordonnée**, sur 131 072 éléments (au-delà du L2) :

  | cœur | simulé (`sim`) 24 → 16 o | mesuré (`bench`) 24 → 16 o |
  |---|---:|---:|
  | Golden Cove | 2,38 → 2,29 | 2,65 → 2,47 |
  | Gracemont | 3,43 → 3,47 | 3,86 → 3,77 |

  Sur l'E-core, la version compacte a d'abord été mesurée plus lente (3,83 → 4,36). La cause
  n'était pas la mémoire : tout dans le L1, l'écart restait. C'était le code. `i * 16` passait
  par `lea r, [i*2]`, une adresse sans base, donc avec un déplacement de 32 bits : 8 octets,
  deux fois par tour. `lea r, [i + i]` dit la même chose en 4 octets, et la version compacte
  devient la plus rapide sur les deux cœurs. Sur l'E-core, l'écart mesuré (3,86 → 3,77) est dans
  le bruit (de 3,52 à 4,02 d'une mesure à l'autre, le L2 du groupe de cœurs est partagé), et le
  modèle les donne égales à 1 % près. `advise` montre le gain du modèle, `bench` dit ce qu'il
  en est sur chaque cœur.
  Ce cas a révélé deux défauts du modèle, corrigés (voir « Accès en rafales » plus bas). Avant
  eux, le modèle croyait la version de 16 octets 1,8 fois plus lente, sur les deux cœurs.

#### Les réécritures écrites en règles (#679)

Quatre réécritures d'`advise` ne sont plus écrites en Python mais en règles : l'invariant, la
réduction de force (avec la LFTR), la table de constantes et la lecture répétée. Leurs règles sont dans
`src/cpu_lang/advise.rules`, la grammaire dans `rules.lark`, le moteur dans `rules.py`. Une
règle est une requête qui lie des **métavariables** (des noms en majuscules), puis un ou
plusieurs blocs `rewrite`, chacun une réécriture du source :

```
rule invariant
    kind "invariant"
    each F from functions() where not overflow_check(F) and not takes_address(F)
    each L from loops(F)
    let W = writes(L) where W is not None
    each S from simple(loop_body(L)) where alone(S)
    each E from value(S) maximal isa(E, BinOp, Convert) and invariant(E, F, W) where ...
    group collect S
    let INV = fresh(F, "inv")
    title f"sortir {E} de la boucle ligne {L.line} (calculé une fois, avant)"
    rewrite
        insert before L `var INV: K = E`
        replace `E` by `INV` in S
end
```

- **La requête** : `each X from …` donne une liaison par élément ; `maximal P` prend les plus
  grands nœuds de l'arbre pour lesquels `P` tient ; `matching `I * C` | `C * I`` filtre par des
  **motifs écrits en cpu-lang**, lus par le parseur du langage, essayés dans l'ordre (une
  métavariable libre est liée par le motif, une métavariable liée doit être égale) ; `every X
  from … matching … collect C` exige que tous les éléments correspondent, les autres
  métavariables unifiées entre eux (le même `T` dans chaque bras d'un `match`) ; `group collect
  S` réunit les liaisons qui ne diffèrent que par `S` ; `order` les trie.
- **Les motifs de chemin** (`along`, le `...` de Coccinelle) : des instructions qui se suivent
  dans un bloc. `_` est n'importe quelle instruction, `when` la condition de chaque instruction
  prise (`X` dans l'expression), `...` autant d'instructions que sa condition le permet, `?` un
  pas facultatif, `||` une autre forme. Comme une expression régulière : le premier départ à
  gauche, `...` le plus long possible, la recherche suivante après la fin de la précédente. La
  lecture répétée s'écrit ainsi : la première lecture de `a[i]`, puis tout ce qui ne change pas
  `a[i]`, puis peut-être une dernière lecture (celle qui écrit la mémoire ou `i`) :

  ```
  each RUN from L.body along `_` when READS(X) and not KEEPS(X) || `_` when READS(X) and KEEPS(X) ... when KEEPS(X) `_` when READS(X) ?
  ```

  Sur un bloc, le chemin reste dans le bloc : un `if` ou une boucle compte pour une
  instruction, ses branches ne sont pas suivies.
- **Le graphe de flot** (`flow(F)`, `cfg.py`) : le même motif sur le graphe de la fonction suit
  les deux côtés d'un `if`, les bras d'un `match`, revient au test d'une boucle, sort par
  `break`, repart par `continue`. Un nœud est une instruction simple ou le test d'une
  instruction composée (la condition d'un `if` ou d'une boucle, la valeur d'un `match`) ; `X`
  est ce qui s'y exécute. Il y a une liaison par chemin qui correspond, depuis chaque nœud, et
  `R` est la suite des instructions prises par les pas (pas celles d'un `...`). La portée des
  écritures (quelle écriture d'une variable une lecture peut voir) s'écrit ainsi :

  ```
  each R from flow(F) along `_` when X is D ... when V not in writes(X) `_` when V in reads(X)
  ```

  Comparée à `dataflow.py`, elle donne les mêmes paires sur les 64 fichiers des exemples, des
  bancs et de la std où les deux s'appliquent. Le code brut, `goto`, `defer` et les boucles
  d'un générateur ne donnent pas de graphe (`None`) ; le corps d'un `scope` ou d'un `sstack`
  est suivi comme un bloc.
- **Les conditions et les valeurs** (`where`, `let`, `title`, `assume`) sont des expressions
  Python, comme les règles de script de Coccinelle, avec les prédicats nommés d'advise
  (`alone`, `invariant`, `writes`, `induction`, `fresh`…, dans `advise._library`).
- **Les modifications** : `insert before X` / `insert at LIGNE [indent X]` ajoutent des lignes,
  `replace `p` by `t` in S` remplace un nœud dans chaque instruction `S` et la réimprime
  (`replace value` dans la valeur seulement, pas dans ce que l'instruction écrit),
  `replace line` et `replace span A to B` remplacent des lignes. Une ligne modèle est du texte
  où une métavariable liée vaut son impression et `{expr}` la valeur de l'expression ; une
  métavariable liée à une liste répète la ligne une fois par élément.

Les règles décident seulement de ce qui se réécrit : le coût est toujours celui du
simulateur, et la vérification celle d'advise. Les quatre règles donnent exactement ce que
donnait le code Python, dans le même ordre (titres, texte réécrit, lignes ajoutées et retirées, hypothèses),
comparé sur les exemples, les bancs, la std et les sources des tests.

**Bilan** (critère de #679) : pour les trois premières, 263 lignes de Python spécifique
deviennent 84 lignes de règles (−68 %), plus 65 lignes de prédicats, 11 de `_induction`
(inchangée) et 18 de raccordement, soit 178 lignes (−32 %). La lecture répétée, avec les motifs
de chemin : 57 lignes deviennent 17 lignes de règle, plus 7 de prédicats et 4 de raccordement,
soit 28 (−51 %). Le moteur et sa grammaire coûtent 752 lignes une fois pour toutes. Le temps
d'advise ne change pas (0,49 s contre 0,45 s pour les trois premières sur 78 fichiers). Les conditions difficiles (la LFTR) restent
des expressions Python : ce qui devient déclaratif, c'est la structure (requête, motifs,
modifications), pas la logique des conditions.

#### Les analyses écrites en Datalog (#680)

Les conditions des réécritures viennent d'analyses qui calculaient chacune leur point fixe à la
main. Deux d'entre elles sont maintenant des règles Datalog, que lit un petit moteur
(`datalog.py`) : `dataflow.py` (quelle écriture d'une variable une lecture peut voir) et la
partie point fixe d'`effects.py` (ce que fait une fonction avec ce qu'elle appelle).

```
% dataflow.py : ce qui arrive à un point du programme
reach_in(M, D) :- edge(N, M), def(N, D, _).
reach_in(M, D) :- reach_in(N, D), var(D, V), !kills(N, V), edge(N, M).
kills(N, V) :- def(N, _, V).
reaching(U, D) :- use(N, U, V), var(D, V), reach_in(N, D).

% effects.py : ce qu'une fonction peut faire, avec ce qu'elle exécute
runs(F, G) :- calls(F, G).
runs(F, H) :- runs(F, G), defined(G), calls(G, H).
may(F, K) :- local(F, K).
may(F, K) :- runs(F, G), local(G, K).
may(F, opaque) :- runs(F, G), !defined(G).
```

Le Python ne fait plus que tirer les faits de l'arbre : pour `dataflow`, les points du
programme (une instruction, un test, la tête d'une boucle) et leurs arêtes, ce que chaque point
écrit (`def`) et lit (`use`) ; pour `effects`, les appels et les effets propres de chaque
fonction (`effects.of`, une lecture de l'arbre sans point fixe, ne change pas).

- **Le langage** : une variable commence par une majuscule, `_` est n'importe quelle valeur,
  une constante est un entier, une chaîne ou un mot en minuscules (`opaque`). Le corps d'une
  règle a des atomes, des atomes niés (`!kills(N, V)`) et des comparaisons (`=`, `!=`, `<`,
  `<=`). `%` commence un commentaire.
- **Ce qui est vérifié à la lecture** : chaque variable de la tête, d'une négation ou d'une
  comparaison est liée par un atome positif ; aucune relation ne dépend de sa propre négation
  (la négation est stratifiée) ; une relation a toujours le même nombre d'arguments.
- **L'évaluation** : strate par strate, semi-naïve (chaque tour joint un atome sur ce que le
  tour précédent a trouvé, les autres sur tout ce qui est connu), avec un index sur les
  colonnes déjà liées. Chaque règle est compilée une fois en plans, un par atome récursif.
  L'ordre des atomes du corps est celui de la jointure : c'est à l'auteur de la règle de
  mettre d'abord ce qui lie le plus.

**Les requêtes des règles de réécriture** : un fichier de règles peut contenir des programmes
Datalog, `datalog NOM ... end`, que ses règles interrogent avec `ask(NOM, faits)` ; la réponse
se lit `Q("relation", A, B)`. Un nœud de l'arbre y est son identité, un entier ou une chaîne
lui-même ; chaque jeu de faits n'est évalué qu'une fois. Dans `advise.rules`, l'invariance
d'une expression dans une boucle est une requête, sur les faits que tire `advise._library`
(`invariance(F)` : les expressions de la fonction, ses boucles et ce que chacune écrit, ses
variables scalaires) :

```
datalog invariance
    invariant(L, E) :- loop(L), imm(E).
    invariant(L, E) :- loop(L), name(E, X), scalar(X), !written(L, X).
    invariant(L, E) :- binop(E, Op, A, B), pure(Op), invariant(L, A), invariant(L, B).
    invariant(L, E) :- convert(E, A), invariant(L, A).
end

rule invariant
    ...
    let Q = ask("invariance", invariance(F))
    each E from value(S) maximal isa(E, BinOp, Convert) and Q("invariant", L, E) where ...
```

Les trois règles qui s'en servent (l'invariant, la réduction de force, la LFTR) donnent les
mêmes réécritures qu'avant.

**Les autres analyses** : la propagation des remises à zéro d'arène (`regions._resets` : les
paramètres `ptr<Arena>` qu'une fonction remet à zéro, elle-même ou par ce qu'elle appelle) est
aussi en Datalog, mêmes résultats sur tout le corpus. Le reste ne s'y prête pas, ou n'y gagne
rien :

- `alias.py` n'a pas de point fixe : c'est une liste de cas dans l'ordre, chacun avec sa raison.
  En Datalog, il faudrait coder l'ordre par des négations, sans rien gagner. Ce que Datalog
  apporterait, c'est une analyse de pointeurs (Andersen, comme Doop) pour les pointeurs locaux,
  aujourd'hui « peut » : une analyse nouvelle, qui changerait les réponses ;
- `intervals.py` calcule sur des intervalles, avec de l'arithmétique et un élargissement
  (widening) : hors du Datalog simple, qui ne connaît que des ensembles finis de faits (il
  faudrait des treillis, comme Flix ou Ascent) ;
- `owns.py` et le corps de `regions.py` vérifient en un seul parcours structuré, sans point
  fixe : les deux côtés d'un `if` doivent s'accorder, une boucle ne consomme pas ce qui est
  déclaré avant elle. Les messages d'erreur (la ligne, la cause) viennent de ce parcours.

**Vérification** (critère de #680) : les mêmes définitions, lectures et portées que l'ancien
`dataflow.py`, et les mêmes résumés que l'ancien `function_effects`, pour les 27 932 fonctions
des exemples, des bancs, de la std et des sources des tests (chacune lue avec et sans les passes
d'expansion). Le temps des deux analyses sur la std passe de 0,78 s à 1,1 s (×1,4, pour un
budget de ×2).

### `cpu-lang profile` : les cycles du programme réel, boucle par boucle

`bench` mesure une boucle avec ses `@data`. `profile` exécute le programme entier, avec ses
vraies entrées, sous `perf record`, et ramène ce qu'il mesure aux boucles du source :

```
$ cpu-lang profile examples/luavm.cl sieve.lbc
Golden Cove (CPU 2) : 1646 M cycles mesurés, IPC 4.13, 2406 échantillons, 0.65 s
  part   boucle    lignes chaudes                   IPC   c/itér. simulé   c/itér. mesuré*   goulot simulé
   98%   run:142   590 (23%), 561 (10%), 615 (4%)   4.20             3.99        4.15 (+4%)   dépendances (...)
run:142 (98% des cycles du programme)
  → La chaîne de dépendances (ligne 161, 169, 170) impose 3.8 c/itér. ...
Gracemont (CPU 10) : 1697 M cycles mesurés, IPC 4.01, ...
```

- **Les arguments après le fichier** vont au programme (un `main`). Sans `main`, `-f f`
  appelle `f` avec ses `@data` par le harnais de `bench`, assez de fois pour un milliard de
  cycles environ.
- **Un cœur de chaque type** de la machine (P-core, E-core), ou celui de `-u`.
- **Le programme est assemblé** avec sa table de lignes (`.loc`) et une étiquette après chaque
  boucle (`.Lf_loop0_end`), ses étiquettes locales gardées (`elfas -L`), lié à adresse fixe
  (`-no-pie`) : une adresse échantillonnée par perf est celle de l'exécutable. Chaque
  échantillon va à la boucle la plus intérieure qui le contient. Ses lignes viennent
  d'addr2line. Le code n'est pas modifié : seuls des symboles s'ajoutent.
- **Cycles et instructions** (espace utilisateur) sont échantillonnés, chaque échantillon
  pesé par sa période. Le noyau limite le nombre d'échantillons par seconde
  (`perf_event_max_sample_rate`) : à période fixe, compter les échantillons sous-estimait
  les cycles de luavm d'un facteur 7.
- **Les itérations sont comptées.** Les sauts pris sont échantillonnés eux aussi, en mode
  précis (`br_inst_retired.near_taken`, PEBS) : l'adresse de l'échantillon est celle du saut
  lui-même. Une étiquette `.Lf_loop0_back0` précède chaque saut en arrière d'une boucle. Les
  échantillons tombés dessus, pesés par leur période, donnent ses itérations : 1,00003 × 10⁸
  sur une boucle de 10⁸. Les cycles de la boucle divisés par ce nombre : ses cycles par
  itération mesurés. `sum_inlined` (control.cl) : 1,52, et 1,58 par `bench`, qui compte
  l'appel en plus. Les cycles des fonctions que la boucle appelle sont comptés chez elles.
  Sans cet événement (un autre processeur), une estimation : instructions par itération
  simulées ÷ IPC mesuré, et rien quand la boucle appelle une fonction.
- **Les boucles chaudes sont simulées sur les entrées du programme.** gdb l'arrête au premier
  appel de chaque fonction chaude, à sa première instruction. Il lit ses entiers dans leurs
  registres System V, et la mémoire derrière chaque pointeur, jusqu'à la fin de sa zone
  mappée (4 Mio au plus). Le simulateur part de ces valeurs et de ces octets au lieu des
  `@data`. Si ces entrées mènent là où le modèle ne suit pas (un appel à la libc exécuté),
  la boucle est simulée sur ses `@data`, et la raison est dite. luavm, cycles par instruction
  Lua (le dispatch d'un `goto` compte comme une itération, pour `profile` comme pour le
  simulateur) :

  | programme | Golden Cove : `@data`, entrées réelles, mesuré | Gracemont : `@data`, entrées réelles, mesuré |
  |---|---|---|
  | `fib.lua` | 5,69, 4,70, 5,47 | 5,50, 5,31, 5,35 |
  | `loop.lua` | 5,69, 3,47, 3,98 | 5,50, 4,35, 4,94 |

  Les `@data` de luavm sont fib : sur `loop`, elles se trompaient de 43 % (P-core), les
  entrées réelles de 13 %. Les pistes du rapport de `sim` suivent les trois premières
  boucles.
- **La boucle la plus chaude est simulée pendant le programme, pas à son début.** Un premier
  appel n'est que le début du programme : sur `sieve`, 1823 itérations de mise en place, 195
  cycles par itération simulés pour 5,64 mesurés. gdb relance donc le programme et attend sa
  première entrée dans la boucle. Il l'interrompt ensuite au quart, à la moitié et aux trois
  quarts de son temps : ses cycles comptés par perf, à 5 GHz supposés. À chaque fois, il
  l'arrête à la tête de la boucle ou à l'un de ses sauts de dispatch, et relève les 16
  registres entiers. Il relève aussi la mémoire inscriptible autour de chacun (1 Mio avant,
  8 Mio après, la pile comprise) et autour des globales. L'interpréteur repart de chacun de
  ces trois états, ses chargements lisent ces octets, et `profile` garde le rapport médian.
  Il affiche les trois résultats, pour voir si le programme change de phase :

  | programme | Golden Cove : trois instantanés → simulé, mesuré | Gracemont : trois instantanés → simulé, mesuré |
  |---|---|---|
  | `sieve.lua` | 3,23, 4,87, 6,05 → 4,87, 5,30 | 3,82, 5,77, 6,55 → 5,77, 5,66 |
  | `fib.lua` | 4,56, 4,64, 4,68 → 4,64, 5,25 | 4,68, 4,89, 5,34 → 4,89, 5,06 |
  | `loop.lua` | 3,39, 3,43, 3,46 → 3,43, 3,98 | 4,27, 4,27, 4,28 → 4,27, 4,94 |

  `sieve` a des phases : le crible lui-même, puis le comptage des nombres premiers. Le
  mesuré de `sieve` sur le P-core varie d'une exécution à l'autre (4,8 à 7,8 sur une machine
  chargée). Les autres boucles chaudes sont encore simulées depuis le premier appel de leur
  fonction.
- **Limites** :
  - la simulation d'une boucle chaude autre que la première part du premier appel de la
    fonction. `profile` le signale quand ce début est trop petit devant les itérations
    comptées ;
  - l'IPC d'une petite région (une fonction de quelques instructions) dérive : un
    échantillon d'instructions tombe parfois quelques instructions plus loin que celle qui
    l'a provoqué (skid) ;
  - x86-64 seulement (perf échantillonne la machine elle-même).

### `cpu-lang pgo` : le poids des variables tiré d'un profil

Quand les registres manquent, l'allocateur garde ceux des variables les plus utilisées. Sans
profil, une occurrence pèse 8 par boucle qui l'entoure (64 fois moins dans un bloc `@cold`) : les
branches d'un `if` ou les bras d'un `match` pèsent autant que le chemin qui s'exécute. Dans
`_json_tape` (std.json), l'octet courant `c` est lu dans chacun des bras de l'aiguillage ; il
pesait plus que la mantisse d'un nombre, lue à chaque chiffre, qui finissait en pile (#550).

`cpu-lang pgo` compte les passages réels :

```
$ cpu-lang pgo bench/json/pgo.cl -m std.json corpus/*.json
✔ src/cpu_lang/lib/std/json.profile (x86_64)
```

Le programme est construit avec un compteur à l'entrée de chaque fonction et de chaque bloc
(chaque côté d'un `if`, chaque bras d'un `match`, chaque corps de boucle), placés sur la fonction
telle que le back end la voit (fonctions `@inline` comprises). Il est lancé avec les arguments
donnés (sous qemu pour `--target aarch64`) ; son `main` écrit les compteurs quand il rend la main
(un programme qui sort par `exit` n'écrit rien). Les comptes vont à côté du source de chaque
fonction : `json.cl` → `json.profile`, une section par cible. Seul le fichier donné est profilé,
sauf les modules nommés par `-m` : le profil d'une bibliothèque ne s'écrit que sur demande.

Les constructions suivantes le lisent seules : une occurrence pèse le nombre de passages de son
bloc par appel de la fonction. Sur le banc DOM de `bench/json`, la mantisse reste en registre ;
moyenne géométrique 158,7 cycles par 64 octets sur l'E-core (168,8 sans profil, 161,9 avant la
vivacité exacte), 99,1 sur le P-core (100,1 et 99,4).

Le profil sert aussi à deux autres choses :

- **Placement des blocs rares.** Le bloc d'un `if` qui s'exécute au plus une fois sur 64 est placé
  comme sous `@cold`, après la fonction : le chemin qui tourne va tout droit, sans sauter
  par-dessus à chaque passage. Sur std.json, 74 blocs sont placés ainsi (12 étaient écrits
  `@cold`). Moyenne géométrique du banc DOM : 156,5 sur l'E-core et 95,0 sur le P-core (158,6 et
  99,5 avec les seuls poids). Quand c'est le `else` qui est rare, la comparaison est retournée
  (comme `!(a < b)` se lit) et l'`else` part après la fonction. Le bras d'un `match` qui ne
  s'exécute presque jamais aussi.
- **Ordre des comparaisons d'un `match`.** Sans table de sauts (valeurs dispersées,
  `lower(chain)`), les valeurs sont comparées une à une : avec un profil, celles des bras qui
  s'exécutent le plus d'abord (`les plus fréquentes d'abord (profil)` dans l'assembleur).
- **Branchements que le simulateur ne peut pas suivre.** Chaque condition simple porte la part
  des fois où elle a été vraie (`(pgo : 40%)` dans le rapport). Le simulateur s'en sert seulement
  là où ses données ne décident pas le branchement (un tableau dont le contenu n'est pas décrit) :
  ailleurs, il suit les valeurs, et donc le vrai motif du branchement. Un `@branch(...)` écrit
  garde la priorité.

Chaque fonction du profil porte une empreinte de son corps : si le source a changé depuis, la
construction s'arrête et demande de refaire le profil (ou de retirer le fichier). L'empreinte ne
lit pas les champs laissés à leur valeur par défaut : un champ ajouté à la syntaxe du compilateur
ne rend pas les profils périmés. Un profil n'est
jamais appliqué à un code qu'il n'a pas mesuré. Avec `--overflow-check`, le profil du fichier
n'est pas lu (le corps des fonctions change) ; ceux des modules importés le sont.

`mise run json-profile` (`bench/json/pgo.sh`) refait celui de std.json sur les deux cibles, à
partir du corpus du banc : à lancer après toute modification de `json.cl`.

**Le profil vaut ce que vaut l'entrée qui l'a fait.** Pour std.json, il se généralise : fait sur
une moitié du corpus, il donne sur l'autre moitié le même gain que fait sur tout le corpus (de
+3,4 à +6,2 % sur l'E-core, de +4,4 à +5,4 % sur le P-core, contre +3,4 à +6,2 % et +4,5 à +5,2 %
quand la moitié mesurée a servi). Pour un interpréteur, non : le profil de `examples/luavm.cl`
dépend du programme Lua lu. Appris sur `fib` ou `loop`, il accélère `loop` de 17 à 18 % sur
l'E-core ; appris sur `sieve`, il ralentit `loop` de 11 % sur le P-core (600 millions
d'instructions de plus : `tags` et `x`, lus à chaque instruction Lua de `loop`, passent en pile).
Aucun profil n'est livré pour `luavm`.

### `@inline` : recopier une fonction à la place de ses appels

`@inline` devant une fonction remplace chacun de ses appels par une copie de son corps. Rien
n'est recopié sans l'annotation : le choix reste écrit dans le source.

```
@inline
fn clamp(x: u64, hi: u64) -> u64 {
    if (x > hi) {
        return hi
    }
    return x
}
...
        t += clamp(a[i], 500)      // le corps à cette place, ses variables renommées (clamp.1.x)
```

- **Une fonction typée**, appelée `f(a)` : ses paramètres deviennent des variables initialisées
  par les arguments, ses variables et ses étiquettes sont renommées à chaque copie, chaque
  `return e` devient une affectation. Un `return` dans une branche fait du reste du corps
  l'autre branche (`if (c) { return a } ; reste` → `if (c) { r = a } else { reste }`).
- **Une fonction en registres** (`fn f(x: rdi)`, finie par `ret`), appelée par `call f` : ses
  instructions remplacent le `call`, sans le `ret`. Les registres sont déjà ceux de l'ABI.
- **Une `@inline` qui en appelle une autre** est recopiée avec sa copie à elle.
- **`return tail f(x)`, quand `f` finit elle-même par `return tail g(y)`** : la copie garde le saut
  (`jmp g`, #416). L'appelant reste une fonction feuille : ni cadre, ni registre sauvé sur ses
  autres chemins. Sans `tail` dans l'appelant, `g` est appelée normalement : il a pu passer
  l'adresse d'une de ses variables. De même si `g` prend plus de 6 arguments.
- **Sur un seul appel** : `inline f(x)` (ou `inline call f`) recopie cet appel-là, d'une
  fonction quelconque ; `noinline f(x)` garde cet appel d'une fonction `@inline`. Une
  fonction récursive recopiée par `inline f(x)` l'est sur un niveau : son propre appel reste.
- **Un `return` que les branches ne peuvent pas absorber** (dans une boucle, un `match`, ou
  suivi de déclarations) devient un saut à la fin de la copie :
  `while (...) { if (a[i] == v) { return i } }` → `k = i ; jmp find.1.end`.
- **Refusé, avec la raison** :
  - la récursion, y compris à travers d'autres `@inline` (`récursif (f → g → f)`) ;
  - une fonction typée qui nomme un registre (recopiée, elle écraserait ceux de l'appelant) ;
  - une variable fixée dans un registre (`var t: u64 in rbx`) ;
  - `inline f(x)` sur une fonction externe (pas de corps), `inline` devant autre chose qu'un
    appel ;
  - une fonction en registres qui touche à la pile (`push`, `rsp` : l'adresse de retour n'y
    serait plus) ou qui a un `ret` avant sa fin ;
  - une table de sauts ;
  - appeler une fonction typée par `call f`, ou une fonction en registres par `f(x)`.
- **Le mode de débordement** (`@overflow(check)`, `--overflow-check`) de la copie s'arrête avec
  elle : l'appelant garde le sien.
- **La fonction elle-même reste** dans le programme (appels depuis un autre fichier, `&f`,
  tests).
- **Le contrat `calls_per_iter`** compte les appels exécutés par itération :
  `@expect(calls_per_iter == 0)` garantit que la boucle n'en fait plus. Le conseil du rapport
  sur les sauts pris dit maintenant « ajoute @inline à f ».

Mesuré sur l'i7-1260P (P-core, `examples/control.cl`) :

| boucle | appel | simulé | mesuré |
|---|---|---:|---:|
| `sum_with_call` | `call square_plus_one` | 3,00 | 2,75 |
| `sum_inlined` | recopié à la main | 1,17 | 1,57 |
| `sum_with_inline` | `@inline` | 1,17 | 1,65 |

Le gain n'est pas toujours là. Avec deux `imul` (x³ + 1), le modèle prévoit 3,0 → 2,0 (le
port 1 limite une fois l'appel parti), mais la machine mesure 2,45 et 2,42 : sans `@inline`,
elle encaisse mieux les deux sauts pris de l'appel que le modèle ne le croit. À vérifier
avec `bench` avant de garder l'annotation.

### `@opt(...)` : des optimisations demandées, à l'endroit où elles agissent

Le compilateur n'optimise pas en cachette : une passe ne tourne que si elle est nommée, dans la
portée où elle est écrite, et dans l'ordre écrit. Un programme sans `@opt` garde exactement le
même assembleur.

```
@opt(sroa(it))                  // avant une fonction ou une boucle
while (it.i < it.n) { ... }

opt(sroa(it), try(sroa(v))) {   // ou sur un bloc
    ...
}
```

Une passe impossible est une erreur, avec sa raison ; sous `try(...)`, le code reste comme il est
et le rapport dit pourquoi. `cpu-lang asm fichier.cl --passes` affiche ce rapport : chaque passe,
ce qu'elle a fait, et le code de la portée après elle. Les portées intérieures passent d'abord.

| Passe | Effet | Refusée si |
|---|---|---|
| `inline(f, depth <= 3, bytes <= 512)` | les appels à `f` de la portée remplacés par son corps ; avec `depth`, les appels que ce corps fait aussi | une limite est dépassée, la chaîne est récursive, `f` est externe ou n'est pas appelée dans la portée |
| `sroa(v)` | la struct locale `v` devient une variable par champ | l'adresse de `v` est gardée ou donnée à un appel qui reste, `v` est copiée en entier, un champ tableau est lu |
| `flatten(it)` | un itérateur externe fondu dans la boucle qui le lit : `next` recopié une fois, `it` en variables | là où `sroa` l'est, ou si `next` ne se recopie pas (récursif, externe, instructions écrites à la main, générateur dont la frame sert ailleurs) |
| `licm` | ce qu'une boucle recalcule à l'identique à chaque tour est calculé avant elle | rien ne peut sortir |
| `cse` | ce qu'un bloc calcule deux fois, sans que rien ne le change entre les deux, est calculé une fois | rien n'est répété |
| `strength_reduce` | `i * k`, avec `i` le compteur d'une boucle, devient une variable qui avance par addition | aucun produit de ce genre, ou sous `overflow(check)` |
| `lftr` | après `strength_reduce` : la boucle se teste sur ce produit, et `i` disparaît | `i` sert à autre chose, ou rien ne prouve que `n * k` tient dans son type |
| `if_convert` | les `if` de la portée deviennent des sélections (`cmov`, `csel`) : les deux valeurs sont calculées, le test choisit | un bras fait plus qu'affecter des entiers ou des pointeurs, ou calcule ce qui peut planter (division, lecture que le test ne fait pas) |
| `fuse` | des boucles à la suite sur les mêmes tours n'en font plus qu'une | l'une utilise une variable de l'autre, ou un élément écrit à un autre tour |
| `fission` | une boucle en plusieurs, une par groupe d'instructions sans rien en commun | tout se tient |
| `require(cycles_per_iter <= 2)` | ne change rien : simule la portée telle que les passes d'avant la laissent, et vérifie le contrat | le contrat n'est pas tenu |

`bytes` compte la taille des fonctions recopiées, assemblées pour la cible, autant de fois qu'elles
le sont. `sroa(v)` se combine avec `inline` : `@opt(inline(step), sroa(it))` recopie `step(&it)`, et
plus rien ne prend l'adresse de `it`. Si `v` est
déclarée avant la portée, ses champs sont lus à l'entrée, et ceux que la portée écrit sont rangés
à la sortie. Sans `sroa`, le compilateur garde déjà en registres les champs qu'une boucle utilise
quand il l'estime rentable ; `sroa` l'exige, ou dit ce qui l'empêche.

`licm` et `cse` ne changent aucun résultat. Une lecture `a[k]` ne passe une écriture que si celle-ci
ne peut pas l'atteindre : deux objets distincts, ou deux paramètres dont l'un est `noalias`. Deux types
d'éléments différents ne suffisent pas, `ptr<u32>(p)` étant la même mémoire. `licm` ne lit avant la
boucle que ce que le premier tour lit toujours, ne sort jamais une division, et laisse en place le
produit flottant d'une somme : `c + a * b` n'a qu'un arrondi sur x86-64.

`if_convert` vaut pour un branchement que le processeur devine mal ; bien deviné, il coûte moins que la
sélection, qui attend toujours ses deux valeurs. Pour `fuse` et `fission`, la portée contient aussi
la mise à zéro du compteur :

```
opt(fuse) {
    for (i = 0; i < n; i += 1) { b[i] = a[i] * 2 }
    for (i = 0; i < n; i += 1) { t += b[i] }
}
```

`fission` vaut quand chaque moitié tient dans un cache que les deux ensemble débordent. Deux tables lues au
hasard, sur Golden Cove (L2 de 1,25 Mio) :

```
@opt(fission)
for (var i: u64 = 0; i < n; i += 1) {
    s += a[(i * 11400714819323198485 >> 20) & mask]
    t ^= b[(i * 14029467366897019727 >> 20) & mask]
}
```

| Tables | une boucle | deux boucles |
|---|---|---|
| 2 × 8 Kio, mesuré | 2,8 | 3,0 |
| 2 × 512 Kio, mesuré | 4,1 | 3,3 |
| 2 × 1 Mio, mesuré | 7,8 | 4,5 |
| 2 × 1 Mio, simulé | 6,0 | 4,8 |

En cycles par tour, les deux boucles additionnées. Quand tout tient déjà en cache, la deuxième boucle ne fait
que coûter.

`@opt(strength_reduce, lftr)` sur `t ^= u64(a[(i * 24) & 4095]) + i * 100`, mesuré sur Golden Cove : 2,00
cycles par tour sans, 1,77 avec `strength_reduce`, 1,35 avec les deux. `lftr` a besoin d'une borne sur `n`
(une constante, un `u32` converti, un `if (n > 1000000) { return 0 }` avant la boucle) : si `n * 24`
débordait, la boucle s'arrêterait trop tôt.

**`flatten(it)`** enlève ce que coûte un itérateur externe : l'appel, la struct en mémoire et le test de
`Option`. Chaque `return Option.Some(x)` de `next` va droit au corps de la boucle, et chaque
`return Option.None` à la sortie. Une chaîne (`Take<Odd<Items<u64>>>`) se fond de la même façon, sur
toute sa profondeur :

```
@opt(flatten(it))
while (var x = next(&it)) { t ^= x }
```

Une struct rendue (`Option<Token>`) se fond aussi : ses champs deviennent des variables. Cycles par
élément, mesurés sur Golden Cove avec les compteurs du processeur :

| | un appel par tour | `@opt(flatten(it))` | à la main |
|---|---|---|---|
| Lexeur, 4 Ko | 23,1 | 11,7 | 10,1 |
| Lexeur, 1 Mo | 56,7 | 47,3 | 48,3 |
| Fusion, 2 × 2048 valeurs | 6,0 à 6,9 | 3,6 | 6,9 |
| Fusion, 2 × 131072 valeurs | 20,3 | 16,0 | 15,1 |

Sur les entrées longues, la mauvaise prédiction des branchements domine (1,5 par jeton, 0,5 par valeur) :
fondre l'itérateur ne l'enlève pas. Les entrées courtes, rejouées, sont apprises par le prédicteur. Un
`@cold` dans `next`, devant le cas « l'autre tableau est fini », vaut un cycle par tour simulé.

#### Ce que le plan promet : `require` et `@opt_budget`

```
@opt(licm, require(cycles_per_iter <= 1.5, spills_per_iter))
while (i < n) { ... }
```

`require` prend les contrats de `@expect` et les vérifie à la compilation. Avec une borne, le contrat doit
tenir ; sans borne, `require(spills_per_iter)`, la valeur ne doit pas être pire que sans les passes. Un
contrat qui ne tient pas est une erreur, avec les deux valeurs :

```
@opt(require(spills_per_iter)) : spills_per_iter : 8.00, sans les passes 0.00
```

`try(require(...))` ramène la portée au code écrit, sans aucune de ses passes, et le rapport dit pourquoi.

- Le cœur simulé est celui du fichier (`target x86_64 uarch gracemont`), ou celui que le contrat
  nomme : `require(gracemont: cycles_per_iter <= 4)`.
- Seules comptent les boucles extérieures de la portée. Un coût par tour est la somme de ces boucles :
  celles que `fuse` réunit, ou que `fission` sépare, se comparent donc telles quelles.
- Une passe peut changer ce qu'est un tour : deux boucles imbriquées n'en font plus qu'une. Si `@data`
  permet de compter les tours, le coût est ramené à un tour d'origine, et le rapport le dit.
- Chaque contrat simule la boucle deux fois : c'est autant de temps de compilation.

`@opt_budget(code_bytes <= +10%, statements <= 400)`, une fois dans le fichier, borne ce que toutes
les passes ajoutent : `code_bytes` la taille du code assemblé, `statements` le nombre d'instructions du
source après les passes ; `+10%` par rapport au même fichier sans ses passes, ou un maximum. Les deux
se comptent, et donnent donc le même résultat sur toutes les machines. Le temps des passes n'est qu'affiché,
à la fin du rapport de `--passes`. Le budget d'un fichier importé ne compte pas.

#### Prouver les passes : `--validate`

```
$ cpu-lang asm gemm.cl --validate -o gemm.s
✔ gemm, licm : prouvée pour toutes les entrées, jusqu'à 3 tours par boucle (384 ms)
✔ gemm, cse : prouvée pour toutes les entrées, jusqu'à 3 tours par boucle (401 ms)
```

Après chaque passe, la fonction d'avant et celle d'après sont exécutées sur des symboles : paramètres et mémoire
quelconques. Le prouveur cherche alors des valeurs qui les distinguent : un résultat, un octet écrit, un arrêt du
programme, ou une lecture que la fonction ne faisait pas. S'il en trouve, c'est une erreur, avec les plus
petites de ces valeurs (chaque paramètre dans l'ordre, ses bits de poids fort à 0 tant que c'est possible) :
les mêmes quel que soit le solveur qui les trouve.

```
@opt(if_convert) : la passe change le programme : le résultat change avec a = 0x0, b = 0x0, n = 3, k = 0
```

La même option existe pour `cpu-lang test`. Ce que la preuve ne couvre pas :

- **Les tours au-delà de la borne**, 3 par boucle, réglable par `--turns`. Une boucle au nombre de tours
  constant est suivie en entier, jusqu'à 100 tours, si rien dans son corps ne dépend des données.
- **L'arithmétique flottante** : prouvé veut dire les mêmes opérations sur les mêmes opérandes.
- **Deux appels d'une même fonction externe aux opérandes écrits autrement** (`ext(p, k)` puis
  `ext(p, (k & 1) | (k & ~1))`) : la mémoire qu'ils laissent n'est la même que pour des opérandes écrits
  pareil. La passe est non vérifiée : « deux appels de ext aux opérandes écrits autrement ».
- **Le passage à l'assembleur** : la preuve porte sur les instructions du source.
- **Ce qu'elle ne sait pas suivre** (opérations atomiques, instructions écrites à la main,
  `overflow(check)`) ou ne conclut pas dans son budget : la passe est marquée `?`, non vérifiée, avec la
  raison. Ce n'est pas une erreur.

La réponse est la même sur toute machine (#931) : les budgets sont comptés, pas chronométrés (10 000
instructions suivies par passe, tous chemins compris ; 100 000 conflits du solveur par question), et le
texte d'une preuve ne contient pas de durée : la commande l'affiche à part, entre parenthèses. La variable
`CPU_LANG_PROOF_TRACE` nomme un fichier où chaque preuve ajoute ce qu'elle a suivi et demandé (les chemins,
les questions et leurs réponses, le verdict) : l'oracle du portage dans ir.cl.

Le prouveur est écrit en Python, sans dépendance, pour être porté dans ir.cl (#931) : des termes
réécrits à la construction (sommes linéaires, lectures à travers les écritures, octets recollés), une
évaluation sur les valeurs du dernier modèle, puis un passage aux bits (chaque question n'emporte que les
portes dont elle dépend, les lectures d'une même mémoire reliées deux à deux) et un solveur CDCL. z3 ne
sert plus qu'aux tests, qui lui reposent les questions. Une compilation ordinaire ne valide rien.

Son portage dans ir.cl commence par les termes (#931, P2) : `bootstrap/smt.cl` est smtterm.py ligne à
ligne, en cpu-lang 0 (tables de lignes et hachage, les mêmes réécritures, les mêmes numéros de ligne,
l'évaluation sous des valeurs). Depuis P7b, les largeurs de 65 à 256 bits (les vecteurs) y sont pour les
constantes, les variables, les fonctions inconnues, `if`, `extract`, `concat`, les sommes et les produits
(et `=` entre eux, qui passe par une différence) : un tel nombre s'écrit dans un u64, tel quel s'il tient
dans 64 bits, sinon comme le rang de sa valeur dans une réserve de mots de 64 bits projetée au premier
besoin, où chaque valeur n'est qu'une fois (deux nombres égaux s'écrivent pareil). Le calcul se fait
modulo 2^256, masqué à la largeur, et les solveurs en tirent les mêmes bits et les mêmes modèles que
Python. Les autres opérations sur plus de 64 bits (décalages, divisions, comparaisons, opérations bit à
bit, `sext`), les largeurs au-delà de 256 et le modèle le plus petit d'un symbole large sont refusés :
« largeur N : pas encore dans ir.cl ». `bootstrap/smtcheck.cl` rejoue un script d'appels (un par ligne :
`add 2 0 1`, `extract 7 0 3`, `eval ...`) et écrit chaque résultat puis les tables ;
`tests/test_bootstrap_smt.py` enregistre les appels qu'optproof fait en prouvant des passes, et les
compare octet pour octet à ceux de Python, avec des scripts tirés au hasard (dont une arithmétique large,
de 65 à 256 bits, aux retenues et dépassements cherchés, comparée nombre pour nombre aux entiers de
Python).

Puis les questions (#931, P3) : `bootstrap/smtsat.cl` est le CDCL de smtsat.py et
`bootstrap/smtblast.cl` les bits et le `Solver` de smtblast.py, ligne à ligne eux aussi : les mêmes
portes, le même cône renuméroté pour chaque question, les mêmes paires d'Ackermann, les mêmes choix
du solveur (activités entières, tas, redémarrages), donc les mêmes réponses, le même nombre de
conflits et les mêmes modèles, le plus petit compris. Les variables de tous les circuits partagent une
numérotation : dans un circuit elles gardent l'ordre de Python, le seul qui compte. Le script de
smtcheck y ajoute les solveurs (`solver 2000`, `sadd 0 1 17`, `spush 0`, `check 0 1 18`, `model 0`,
`smallest 0 2 3 4`, `meval 0 5`, `spop 0`) ; les tests les enregistrent de même, et tirent au hasard
des questions (une factorisation `x * y = c` pour que le CDCL ait des conflits, deux solveurs
interrogés tour à tour). Une table pleine est une erreur (« trop de clauses »), jamais une autre
réponse.

Puis l'exécution symbolique (#931, P4) : `bootstrap/optproof.cl` est optproof.py ligne à ligne, sur
les nœuds du parseur de `bootstrap/parser.cl` : chaque chemin de l'ancienne fonction seul, la nouvelle
sous ses conditions, les mêmes termes dans le même ordre que Python, donc les mêmes questions, les mêmes
réponses et le même contre-exemple. P4 suit les scalaires : `var`, `=`, `if`, `match`, `return`, les
appels des fonctions du module, les entiers de 64 bits au plus et `bool` ; P5 la mémoire, P6 les
boucles (`turns` tours au plus dont le test va des deux côtés, comme `_Run.loop`, puis un tour de plus
et le double pour la fonction d'après), `break`, `continue`, les étiquettes et `jmp` en avant ; P7a les
flottants, comme optproof.py : `f32` et `f64` ont leur largeur, un calcul flottant est une opération
inconnue de ses opérandes (`*:f64`, `u32 -> f32`, `sqrt:f64:f64`), un test flottant aussi, et un
littéral vaut ses bits (`struct.pack`, calculés par `bootstrap/floatlit.cl`, partagé avec les
constantes d'ir.cl) ; P7b les vecteurs (de 128 et 256 bits : `f32x8`, `u8x16`…, sur les nombres larges
de smt.cl) : lus et écrits comme autant d'octets depuis un élément, leurs calculs des opérations
inconnues (`+:f32x8`, `hsum:f64x4:f64`), un littéral répété sur chaque voie, `masked(a[i], on)` lu
à 0 sur les voies éteintes (le bit haut de chaque voie du masque) ; P7c `mulhi` (le produit sur
128 bits, sa moitié haute) et un contre-exemple qui montre un flottant (le `repr` de Python, un `f32`
par le `f64` de même valeur, écrit par `float_write_repr_bits` de std.float). Là où Python dit
« non vérifiée » avec le texte d'une expression ou d'une instruction (le résultat d'une fonction
externe, par exemple), ir.cl s'arrête (code 3, « ir : --validate : …
(pas encore) »), jamais un autre verdict. Ce que Python rend « non vérifiée » sans que ce soit une forme inconnue (plus de 8 appels imbriqués, plus de 20 000 instructions, une
fonction qui finit sans return, un paramètre ou un résultat sans largeur) est un verdict aussi pour
optproof.cl : la preuve s'arrête là, sans autre ligne de trace ni question au solveur, et dit « ligne
L : pourquoi » comme Python. `bootstrap/proofcheck.cl` prouve f
contre f avec le corps de g, deux fonctions d'un fichier, et écrit la trace de la preuve (celle de
`CPU_LANG_PROOF_TRACE`) ; `tests/test_bootstrap_proof.py` la compare octet pour octet à celle de Python,
sur des paires écrites et des paires tirées au hasard.

La mémoire (P5) suit optproof.py aussi : chaque objet (une région `local N nom` pour un tableau local,
`@p` pour un paramètre pointeur `noalias`/`mut`, le nom d'une globale, le tas sinon) est un tableau
d'octets du solveur ; un store écrit ses octets (petit-boutiste), une lecture les relit, et une lecture
que l'ancienne fonction ne faisait pas, ou une mémoire différente à la sortie, change le programme. Un
appel externe écrit ce qu'il atteint (« ext écrit R »). La disposition des structs vient d'une table
passée à `vd_module` (5 mots par ligne : STRUCTS, ELEM_SIZE, SUBSTRUCTS, comme
`exprs.register_structs`) : ir.cl la remplit de ses propres dispositions, proofcheck.cl d'une copie de
test restreinte ; optproof.cl ne calcule aucune disposition. Les tables de la mémoire sont prises par
mmap au premier `--validate`.

ir.cl le branche sur `@opt` : `ir.cl FICHIER --validate [--turns N]` (N de 1 à 16, 3 par défaut)
prouve chaque passe qui change sa portée, comme `opt._Runner.one` : la fonction avec la portée d'avant
contre la même avec celle d'après, et écrit la preuve dans `applied=[...]` (`proof="prouvée pour toutes
les entrées, …"`, ou `"non vérifiée : …"`) ; une passe qui change le programme est une erreur de
passe écrite comme Python (#993 : « @opt(p) : la passe change le programme : … » à la ligne de la
portée, code 1), la passe appliquée quand même. Une passe qui rend la portée telle quelle (le même texte)
n'est pas prouvée. Sans `--validate`, ir.cl ne touche ni au prouveur ni à ses tables.

Avec `--compiler ircl` (ou `CPU_LANG_COMPILER=ircl`), `cpu-lang asm --validate [--turns N]` fait
prouver les passes par ir.cl (P7d) : les mêmes verdicts et le même texte que Python, ligne pour ligne,
lus dans `applied=` ; la durée entre parenthèses est mesurée par ir.cl (`clock_gettime`, par std.sys)
et vient de la ligne `seconds=` de l'IR (version 9). Là où ir.cl s'arrête (code 3), tout le fichier est
compilé et prouvé par Python, après la note « compilé par Python (ir.cl : …) » : jamais un mélange
des deux. Les arrêts qui restent : une portée qui contient un `masked(...)` que le parcours de `@opt`
ne visite pas (#1006) ; les « non vérifiée » où Python cite le texte du source (le résultat d'une
fonction externe, par exemple) ; les opérations sur plus de 64 bits autres que `+`, `*`, `extract`,
`concat` et `if`. Le compilateur Python reste celui par défaut, et `asm --passes` lui reste ;
optproof.py reste l'oracle et le repli jusqu'au retrait de Python (#263). La CI compare les deux sur
les exemples à `@opt` (le job « --validate des exemples par ir.cl contre Python ») et sur les tests
`@opt` du bootstrap (l'oracle, `--set validate`, les deux cibles, ir-cl-aarch64 aussi sous qemu) :
`applied=` identique, preuves comprises, ou un arrêt compté.

Les tables du prouveur tiennent dans la mémoire statique d'ir.cl : un programme compilé par cpu-lang
adresse ses globales en `[rip + s]` (modèle de code petit, relocalisations PC32), donc à moins de 2 Gio
du code, et ir.cl en porte déjà environ 1 Gio (les tables de l'assembleur, `bootstrap/elf.cl`). Les
tailles de smt.cl, smtsat.cl et smtblast.cl sont le quart de celles de P3, sauf trois que les tests de
boucles remplissent (les littéraux des clauses du CDCL, 8 388 608 ; les variables de tous les circuits,
1 048 576, et la table des portes, deux fois plus grande) : 421 Mio en tout. Les scripts de
`tests/test_opt_proof.py` et des tests de boucles n'en remplissent aucune ; une preuve plus longue
(beaucoup de chemins, des produits sur 64 bits) peut en remplir une, et ir.cl s'arrête alors. Les tables
de hachage de smtblast.cl (portes, mots des termes, paires) restent pleines à moitié au plus : au-delà,
« trop de portes » (« mots », « paires »), plutôt qu'une recherche sans fin. Les grandes tables
d'optproof.cl (les paires de ses dict, la trace, les réponses connues) sont projetées (mmap) à la
première preuve : une compilation sans `--validate` ne les touche pas. Une table pleine reste une
erreur, « trop de … », et ir.cl s'arrête.

#### Chercher les passes : `explore --opt`

```
$ cpu-lang explore gemm.cl -f gemm --opt --apply
  plan                                 c/tour
  sans passe                          2304.00
  @opt(licm)                          1397.00   ◀ meilleur
  @opt(strength_reduce, licm)         1397.00
  @opt(strength_reduce)               1484.83
  ...
écrit dans gemm.cl, au-dessus de la boucle ligne 4 : @opt(licm)
```

La commande essaie des suites de passes sur chaque boucle extérieure de la fonction et les simule sur
le cœur du fichier. Elle allonge les trois plans les moins chers, une passe à la fois, puis retire du
meilleur celles dont il se passe. Sans `--apply`, elle ne fait que montrer. Avec, elle écrit la ligne au-dessus de la
boucle : les compilations suivantes lancent ces passes-là et ne cherchent rien. Avant d'écrire, elle
recompile le fichier annoté et vérifie qu'il redonne les boucles simulées.

Une fonction qui a déjà un `@opt` est refusée. Le temps dépend surtout des tours de `@data` :
3 s pour un itérateur filtré, une minute pour trois boucles imbriquées de 24 tours.

`explore --set ... --apply` écrit de même le meilleur point d'une grille, sous la forme d'un `schedule` :

```
$ cpu-lang explore examples/gemm.cl -f kernel --set MR=2,4,6,8 --set NR=2,3 --per "MR*NR" --apply
écrit dans examples/gemm.cl : schedule kernel_MR4_NR2 = kernel(MR = 4, NR = 2)
```

### Une adresse locale ne sort pas de sa fonction

Un tableau local, une struct locale ou `&x` vivent dans le cadre, rendu au retour. Les renvoyer ou
les ranger hors du cadre est une erreur, sur les deux cibles :

```
fn f(i: u64) -> ptr<u64> {
    var t: [u64; 4]
    t[0] = i
    return &t[0]      // erreur : f renvoie une adresse locale (&t[0]) : t est dans son cadre
}
```

Le compilateur suit l'adresse (`frames.py`) à travers une variable, une tranche, un `Option`, un
champ d'une struct locale, et les appels : il sait de quels paramètres vient le résultat de chaque
fonction, donc `return id(&t[0])` est refusé aussi. Un `return tail g(&t[0])` l'est pour la même
raison. L'ordre des instructions n'est pas suivi : un pointeur qui reçoit une adresse locale quelque
part la porte partout.

La ranger là où elle survivrait au cadre est aussi une erreur (#80) : dans une globale, ou à travers
un pointeur qui peut sortir du cadre (un paramètre, de la mémoire prise à un tas, un pointeur
d'origine inconnue), directement, à travers une variable, un appel (`id(&t[0])`) ou le champ d'une
struct locale qui la garde (`r[0] = w`) :

```
fn f(out: ptr<ptr<u64>>) {
    var t: [u64; 4]
    out[0] = &t[1]    // erreur : f range une adresse locale (&t[1]) dans la mémoire que pointe le paramètre out
}
```

La garder dans une variable, un tableau ou une struct locale, ou à travers un pointeur qui ne
désigne que le cadre (`p = &keep[0]`, puis `p[1] = &t[3]`) reste permis. Ce qui échappe encore :
une adresse relue depuis la mémoire, recalculée depuis une variable `u64`, ou rendue par une
fonction externe ou un appel indirect.

### Un tableau ou une struct locale est écrit avant d'être lu

Une struct ou un tableau local vaut ce qu'il restait sur la pile tant que rien n'y est rangé. Le
lire d'abord est une erreur, à la compilation, sans instruction en plus (`inits.py`, #81) :

```
struct P {
    x: u64
    y: u64
}

fn f(n: u64) -> u64 {
    var p: P
    if (n > 3) {
        p.x = n
    }
    return p.x    // erreur : p.x est lu sans avoir été écrit sur tous les chemins avant
}
```

- **Une struct** : chaque champ est écrit sur tous les chemins avant d'être lu. `p.x = 1` écrit
  x, `p.q.a = 1` écrit q, `p = q` et `var p: P = f()` les écrivent tous. Un `if` sans `else`, une
  boucle qui peut ne pas tourner, un bras de `match` : ce qu'un chemin n'écrit pas n'est pas écrit
  après eux.
- **Un tableau** : une lecture de `t[i]` demande qu'un élément ait été écrit sur un chemin avant
  elle (les indices ne sont pas suivis : `t[0] = 1` puis `t[3]` passe), ou plus loin dans la même
  boucle (pour le tour suivant). Un champ écrit à travers un élément (`p.data[i] = v`) suit la
  même règle.
- **L'adresse donnée** (`&p`, `&t[2]`, `p` ou `t` passés entiers, une tranche `t[0..n]`) vaut
  écriture : l'appelé peut la remplir. Une étiquette aussi (un `goto` peut venir de partout), et
  une instruction d'assembleur qui nomme la variable.

Une union (`Option`, `Result`) n'est pas suivie : ses variantes partagent une place. Un scalaire
lu avant d'être écrit reste l'avertissement des registres (`'x' est lu avant d'avoir reçu une
valeur`).

### `?ptr<T>` : un pointeur qui peut être nul, testé avant usage

Un `ptr<T>` n'est jamais nul, autant que le texte permet de le voir : écrire `0` ou `ptr<T>(0)`
dans une variable, un champ, un paramètre ou un résultat `ptr<T>` est une erreur. Un pointeur
qui peut manquer le dit dans son type, `?ptr<T>` : 8 octets, un registre, 0 pour « aucun »
(`nulls.py`, #82).

```
struct Node {
    value: u64
    next: ?ptr<Node>
}

fn sum(p: ?ptr<Node>) -> u64 {
    var s: u64 = 0
    while (p != 0) {         // le test écrit : p est un ptr<Node> dans la boucle
        s += p[0].value
        p = p[0].next        // de nouveau un ?ptr, testé au tour suivant
    }
    return s
}
```

- **Avant un test écrit**, un `?ptr<T>` ne s'indexe pas (`p[i]`, `p[0].next`) et ne va pas où
  un `ptr<T>` ou une `slice<T>` est attendu (variable, champ, paramètre, résultat, `ptr<U>(p)`).
  Le test : `if (p != 0) { ... }`, `while (p != 0)`, la droite de `p != 0 && ...`, ou une sortie
  `if (p == 0) { return ... }` ; `u64(p) != 0` aussi. C'est le seul coût (`test` + `jcc`), et il
  est écrit.
- **Seule une variable** est tenue pour testée, jamais un champ (il peut changer entre deux
  lectures : le ranger dans une variable) ; ni une variable dont l'adresse est prise.
- **0 écrit** (`0`, `ptr<T>(0)`) ne va que là où un `?ptr<T>` est attendu. Un conteneur vide
  garde une adresse alignée qu'il ne lit jamais (`ptr<T>(align_of(T))`, comme
  `NonNull::dangling` de Rust) : `Vec`, `Map`, `Deque`, `Bitset`, `Heap`, `Arena`,
  `SmallString` dans la std. `sys_mmap(addr: ?ptr<u8>, ...)` et le `timeout` de `sys_futex`
  sont des `?ptr`.
- **Ce qui n'est pas suivi** : un `ptr<T>` fait d'un nombre à l'exécution (`ptr<T>(m)` après
  `sys_mmap`, la réponse du noyau se teste là où elle est lue), les résultats multiples
  (`return (p, n)`), une fonction externe.

Vérifié sur les fonctions et les tests écrits, puis `?ptr<T>` devient `ptr<T>` partout : même
disposition, même assembleur.

### `return tail f(x)` : l'appel terminal, écrit et vérifié

`return tail f(x)` dit que l'appel est le dernier acte de la fonction. Le compilateur le
vérifie et en tire la conséquence ; un `return f(x)` sans `tail` reste un appel
(`examples/tail.cl`) :

```
@expect(cycles_per_iter <= 1.1)       // le contrat de la boucle que devient la fonction
@data(n = 100000)
fn sum_to(n: u64, acc: u64) -> u64 {
    @cold
    if (n == 0) {
        return acc
    }
    return tail sum_to(n - 1, acc + n)
}
```
```
sum_to:
.Lsum_to_loop0:
    cmp rdi, 0
    je .Lsum_to_cold0
    add rsi, rdi                  # acc d'abord : il lit n
    sub rdi, 1
    jmp .Lsum_to_loop0
```

- **Vers la fonction elle-même**, la récursion devient une boucle. Chaque `return tail`
  donne aux paramètres leurs nouvelles valeurs, toutes calculées sur les anciennes, puis
  passe à l'itération suivante. Un paramètre est affecté dès qu'aucune valeur restant à
  calculer ne le lit. Un cycle (`gcd(b, a % b)`) fait passer une valeur par une variable.
  Ni `call`, ni `ret`, ni pile qui grandit : `sum_to(3000000, 0)` tourne là où la récursion
  aurait épuisé la pile. La boucle n'a pas de test : elle n'en sort que par ses `return`, et
  son arrière-saut est un `jmp` (un `b` sur aarch64). Un `while (1 == 1)` écrit à la main
  est la même boucle : un `jmp` au lieu de `mov`, `cmp`, `je` (luavm, regvm, `std.file` ;
  mesuré sans effet sur luavm, l'arrière-saut d'une boucle de dispatch ne s'exécute presque
  jamais). Le simulateur la mesure comme les
  autres, et un `@expect` placé avant `fn` est un contrat de cette boucle.
- **Vers une autre fonction**, l'appel devient un saut : les arguments vont dans leurs
  registres, puis l'épilogue (registres callee-saved, cadre), puis `jmp g` au lieu de
  `call g` + `ret`. `g` revient directement à notre appelant. Une fonction dont le seul
  appel est terminal n'a plus de cadre à aligner pour lui. Le simulateur suit le saut dans
  `g`, depuis une boucle qui appelle la fonction. Une fonction externe passe par son entrée
  de PLT (`jmp labs@PLT`). Une fonction sans résultat peut finir par `return tail g(x)`, si
  `g` n'en a pas non plus. Une fonction qui rend une union (`Option<ptr<T>>`, un registre ;
  `Result<u64, u8>`, deux) ou plusieurs valeurs saute aussi vers `g` qui rend la même chose :
  ses résultats sont déjà là où vont les nôtres (`jmp _alloc_slow__Node`, le chemin lent de
  `std.alloc`).
- **Des arguments sur la pile** (au-delà du 6e entier sur x86-64) vont là où notre appelant a
  mis les nôtres : `g` les trouve à `[rsp + 8]`, `[rsp + 16]`... une fois notre épilogue
  passé, comme si notre appelant l'avait appelée. C'est une copie parallèle :
  `tail g(..., y, x)` depuis `f(..., x, y)` échange deux places encore lues. Un argument
  dont la place n'est plus lue par aucun autre est écrit tout de suite. Sinon, l'un d'eux
  attend dans un registre que les autres soient écrits, et le cycle est rompu. `g` ne peut
  pas en prendre plus que nous n'en avons reçu : leur place manquerait. Sur aarch64, huit
  entiers passent en registres, et aucun appel ne passe encore par la pile.
- **Vers elle-même, depuis une boucle de la fonction**, l'appel reste un saut, vers son
  propre début après l'épilogue : un `continue` irait à la boucle intérieure. Seuls les
  `return tail` hors des boucles font de la fonction une boucle.
- **Refusé, avec la raison** :
  - un résultat d'un autre type, un autre nombre d'arguments ;
  - une adresse locale en argument (`&x`, un tableau local, un pointeur qui en vient) ;
    `&p[i]` passe si `p` désigne autre chose que notre cadre. Dans la boucle, l'itération
    suivante réutiliserait cette mémoire ; vers une autre fonction, notre cadre a disparu
    avant le saut ;
  - vers elle-même : un paramètre fixé dans un registre (`x: rdi` : du code brut, avec son
    ABI à lui) ;
  - vers une autre fonction : un appel indirect, plus d'arguments sur la pile que nous n'en
    avons reçu, un flottant sur la pile ;
  - un `@expect` de boucle avant `fn` quand la fonction ne devient pas une boucle.
- **`tail` reste un nom** : `var tail: u64` n'est pas touché. Le mot n'est reconnu qu'entre
  `return` et un nom.
- **Le cas de base garde le LSD** : le `ret` du cas de base sort de la boucle, comme une
  sortie ordinaire. Mesuré : 0,99 cycle par itération avec ses deux sauts pris (le `jne` qui
  contourne le `return`, le `jmp` de retour), soit le débit du LSD. Le modèle croyait à
  2,00 (un saut pris par cycle, depuis l'uop cache) avant d'être corrigé. Avec `@cold`, un
  seul saut pris : 1,00 simulé, 1,00 mesuré. La correction vaut pour toute boucle qui contient
  un `return` : `sum_checked` (`examples/overflow.cl`) passe de 2,00 à 1,50 simulé, pour 1,49
  mesuré (P-core).
- **Deux fonctions qui s'appellent l'une l'autre** (`is_even` / `is_odd`, appelées dans une
  boucle avec `i & 7`, mesurées par `bench`) :

  | cœur | `return f(x)` simulé → mesuré | `return tail f(x)` simulé → mesuré |
  |---|---:|---:|
  | Golden Cove | 13,47 → 19,27 | 8,01 → 12,23 |
  | Gracemont | 13,47 → 20,67 | 9,01 → 12,95 |

  Le gain relatif est bien prévu (−40 % simulé, −37 % mesuré). Le coût absolu est
  sous-estimé de 30 % dans les deux versions ; ce n'est pas encore expliqué.
- **`advise` le propose** : un `return f(x)` qui pourrait être terminal reçoit la
  réécriture `return tail f(x)`, vérifiée comme les autres. Dans une fonction sans résultat,
  il fait de même pour un appel `f(x)` en fin de corps, ou suivi d'un `return` (qui
  disparaît).

### Variantes : une fonction par jeu d'instructions ou par cœur

Une définition suivie de `for` n'est compilée que pour ce jeu d'instructions ou ce cœur ;
celle sans `for` sert ailleurs (`examples/variants.cl`) :

```
fn ones(x: u64) -> u64 for x86_64 {   // popcnt sur x86-64
    var r: u64
    popcnt r, x
    return r
}

fn ones(x: u64) -> u64 {              // ailleurs : la boucle de Kernighan
    ...
}

@expect(golden_cove: cycles_per_element <= 0.09)
schedule dot_tuned = dot(U = 6) for golden_cove
@expect(gracemont: cycles_per_element <= 0.26)
schedule dot_tuned = dot(U = 4) for gracemont
```

- **Le choix** se fait à la compilation, selon `--target` et `--uarch` (sinon les lignes
  `target` et `uarch` du fichier). La variante du cœur l'emporte sur celle du jeu
  d'instructions, qui l'emporte sur la définition sans `for`. `for` accepte plusieurs noms
  (`for golden_cove, gracemont`).
- **Les vérifications** : les variantes d'une fonction ont la même signature (nombre de
  paramètres, leurs types quand ce sont des types, le résultat ; un registre, `x: rdi`,
  peut différer d'un jeu d'instructions à l'autre). Deux variantes pour le même cœur, un nom
  inconnu après `for`, deux définitions sans `for` : des erreurs. Une fonction sans
  variante pour la cible ni définition sans `for` n'existe pas sur cette cible : l'appeler
  est une erreur qui dit quelles variantes existent (`g appelle f, qui n'a pas de variante
  pour aarch64 ni neoverse_n2 (variantes : x86_64)`).
- **`--uarch all`** (`sim`, `bench`) compile le programme pour chaque cœur : chacun est
  simulé, ou mesuré, avec sa variante.
- **Les cœurs hybrides.** Golden Cove et Gracemont forment un seul processeur (Alder Lake) :
  sans épinglage, un même binaire passe de l'un à l'autre, et le noyau peut le déplacer à
  tout moment. Retenir une variante faite pour l'un des deux affiche donc un avertissement :
  `dot_tuned : variante pour Golden Cove retenue ; sur un processeur hybride, le même binaire
  tourne aussi sur Gracemont si le programme n'est pas épinglé (taskset) : il aurait pris la
  variante for gracemont (ligne 51), absente de ce binaire`. Le choix à l'exécution
  (`cpuid`, feuille 0x1A) n'est pas proposé : sans épinglage, le thread peut changer de cœur
  juste après le test.

Les contrats d'un `schedule` s'appliquent aussi à la boucle principale d'une réduction
(`sum`, `max`…) ; avant, ils se perdaient sous le test de longueur qui la précède. La boucle
de reste garde les siens.

### Réductions déclaratives : `sum`, `max`, `min`

On écrit le calcul, les boucles sont générées (même boucle principale que la version écrite
à la main) :

```
fn dot_sum(a: ptr<f32>, b: ptr<f32>, n: u64) {
    comptime U = 4
    var s: f32
    @expect(cycles_per_iter <= 4.0)
    s = sum(i in 0..n, unroll = U) a[i] * b[i]
}
```

Code généré, visible dans `asm` et dans le rapport (deux boucles : `sum, principale` et
`sum, reste`) :

```
i = 0 ; s.0 … s.3 = 0                   // 4 accumulateurs f32x8 indépendants
i.last = n - 32
if (n >= 32) {                          // garde : au moins un pas entier
    do { s.0 += a[i] * b[i] ; … s.3 += a[i + 24] * b[i + 24] ; i += 32 } while (i <= i.last)
}
s.0 += s.1 ; s.2 += s.3 ; s.0 += s.2    // combinaison en arbre (log2 U niveaux)
s = hsum(s.0)                           // somme des 8 voies
if (i < n) { do { s += a[i] * b[i] ; i += 1 } while (i < n) }   // reste, en scalaire
```

- `i` compte les éléments. Le type du résultat décide de la forme :
  - `f32` / `f64` : accumulateurs vecteurs `s.0 … s.(U-1)` de 256 bits (8 floats, 4 doubles ;
    sur aarch64, 128 bits : 4 et 2), puis `hsum`, puis le reste scalaire (`vfmadd231ss`) ;
  - `u64` / `i64` : une somme d'éléments `u64` / `i64` (lus seuls, ou combinés par `+ - & | ^`,
    ou d'éléments `u32` / `i32` élargis, voir `count` plus bas)
    se fait dans des voies `i64x4` sur x86-64 (`vpaddq`, 4 par vecteur, puis `hsum`) ; elle
    déborde exactement comme élément par élément. `std.reduce.sum_u64` (U = 4) : simulé
    0,33 → 0,10 cycle par élément sur Golden Cove, 0,55 → 0,25 sur Gracemont ; sur aarch64,
    des voies `i64x2` (`add v.2d`, puis `addp`) : 0,70 → 0,30 sur Neoverse N2 ;
  - `u32` / `i32` : de même avec des éléments `u32` / `i32`, dans des voies `i32x8`
    (`vpaddd`) ou `i32x4` (`add v.4s`, puis `addv`) ; la somme garde 32 bits. U = 4, par
    élément, `u32` : Golden Cove 0,42 → 0,05, Gracemont 0,55 → 0,12, Neoverse N2 0,90 → 0,15 ;
    Un produit de 32 bits y reste (`vpmulld` ; `mla` sur NEON), U = 4, `a[i] * b[i]` : Golden
    Cove 1,00 → 0,12, Gracemont 1,00 → 0,25, Neoverse N2 1,64 → 0,25 ;
  - toute autre forme entière (8 et 16 bits, un produit de 64 bits) : accumulateurs `s`,
    `s.1` … dans des registres généraux, élément par élément ;
  - `f32x8` … : `s` garde une somme partielle par voie, sans `hsum` ni reste
    (`tail = none` : `n` doit être un multiple non nul du pas).
- `unroll` = nombre d'accumulateurs indépendants : chacun est une chaîne de dépendance
  séparée, l'accumulateur k lisant les éléments décalés de `k × voies`.
- `tail = scalar` (défaut sauf résultat vecteur) ou `tail = none` (hypothèse écrite : pas de
  reste). Avec un reste, le début doit être une constante et la fin une variable.
- Un `@expect` placé avant s'attache à la boucle principale ; `unroll` peut être une
  constante comptime, donc un paramètre de planification : `explore -f dot_sum --set U=1,2,4,6,8`.
- Le code généré est testé sur la machine (assemblé, exécuté, comparé à une boucle C pour
  n = 0, 1, 7, 8, 15, 16, 17, 31, 32, 33, 1003, 2000).

`max` et `min` (résultat flottant) ont la même forme avec `vmaxps` / `vminps` et `hmax` /
`hmin`. Ils n'ont pas d'élément neutre qui soit une constante simple (−∞ demanderait un
chargement) : ils partent du premier élément, diffusé dans toutes les voies, qui compte donc
deux fois sans effet. Hypothèse : au moins un élément.

```
s = a[0] ; s.0 = splat(s) ; s.1 = s.0 …   // vbroadcastss, puis copies (éliminées au renommage)
… do { s.0 = max(s.0, a[i]) … } …          // vmaxps ymm, ymm, [mem]
s = hmax(s.0) ; … s = max(s, a[i]) …       // vmaxss pour le reste
```

Sur Golden Cove `vmaxps` a une latence de 4 sur les ports 0 et 1 : il faut 8 chaînes
pour saturer les deux ports, et `explore` le montre :

```
$ cpu-lang explore examples/expr.cl -f peak --set U=1,4,8,10
   U   c/itér.   élém./itér.   c/élément   goulot
   1      4.00             8       0.500   dépendances (4.00)
   4      4.00            32       0.125   dépendances (4.00)
   8      4.00            64       0.062   ports (4.00)          ◀ meilleur
  10      5.00            80       0.062   ports (5.00)
```

### Multiplication de matrices : micro-noyau bloqué en registres

`examples/gemm.cl` écrit le cœur d'un GEMM (comme BLIS) avec le langage tel quel :
C (MR × 8·NR) += A (MR × k) · B (k × 8·NR), sur des panneaux empaquetés. MR × NR
accumulateurs restent en registres pendant toute la boucle sur k :

```
do {
    comptime for q in 0..NR { bv#q = b[8*q] }            // une ligne de B
    comptime for r in 0..MR {
        x = splat(a[r])                                  // vbroadcastss depuis la mémoire
        comptime for q in 0..NR { acc#r#q += x * bv#q }  // vfmadd231ps
    }
    a += MR                                              // pointeur typé : en éléments
    b += 8*NR
    p += 1
} while (p < k)
```

Ajouts au langage pour l'écrire : noms à plusieurs constantes (`acc#r#q` → `acc1_0`),
`splat(a[r])` depuis la mémoire, `a += 6` sur un `ptr<f32>` qui avance de 6 éléments (24
octets, comme en C). `explore` montre le compromis entre chaînes de FMA, registres et spill :

```
$ cpu-lang explore examples/gemm.cl -f kernel --set MR=2,4,6,8 --set NR=2,3 --per "MR*NR"
  MR   NR   c/itér.   c/FMA   goulot
   2    2      4.00   1.000   dépendances (4 chaînes, latence 4)
   4    2      4.00   0.500   ports (2 FMA/cycle)       ◀ meilleur
   4    3      6.00   0.500   ports (16 registres vecteurs, tous pris)
   6    2      6.00   0.500   ports
   8    2     10.00   0.625   dépendances (19 registres : spill)
```

Sur Gracemont, le plancher est 1 cycle par FMA 256 bits. Les trois variantes de l'exemple
sont exécutées sur la machine et comparées à un produit en C.

### Boucles imbriquées

Une boucle qui en contient une autre est simulée en entier : la boucle interne est aplatie
(son saut de retour devient un branchement ordinaire, prédit par TAGE), comme la boucle d'une
fonction appelée. `examples/nest.cl` (y = A · x, 64 lignes de 1024 floats) :

- boucle externe : 85,3 cycles par ligne (256 loads sur 3 ports), sortie de la boucle interne
  presque toujours prédite (0,08 erreur par ligne), A en flux depuis le L2, x réutilisé en L1 ;
- aliasing 4K signalé : une ligne de 4 Kio ou plus passe par toutes les positions d'une page,
  quelques loads retrouvent la position du store `y[r]` encore en vol ;
- boucle interne seule : l'interpréteur exécute la fonction depuis son début (sauts et boucles
  précédentes compris) jusqu'à la première entrée dans la boucle ; une boucle de reste démarre
  donc avec l'indice laissé par la boucle principale ;
- chaque exécution d'une instruction de la boucle interne a son propre niveau de cache : sur 16
  lectures en chaîne par ligne dont une seule va en L2, 138,9 cycles simulés, 140 mesurés
  (Golden Cove).

`a += n` sur un pointeur typé, `n` variable, avance de `n` éléments en une instruction
(`lea a, [a + n*4]`).

`a + n`, `a - n` et `b - a` sont refusés sur un pointeur typé ou un tableau : des octets ou des
éléments ? Le texte le dit, `&a[n]` (ou `&a[-1]`) pour des éléments, `ptr<f32>(u64(a) + n)` et
`u64(b) - u64(a)` pour des octets. Un `ptr` sans type n'a pas d'éléments et compte en octets.

### GEMM complet : empaquetage et boucles de blocs

`examples/gemm_blocked.cl` met le micro-noyau 6 × 2 dans un GEMM complet
(C += A · B, matrices en lignes, profondeur KC = 256) : B est empaqueté par bandes de
16 colonnes, puis pour chaque bloc de 6 lignes, A est empaqueté (transposé), et chaque bande
de B passe par le noyau. Chaque niveau du nid a son rapport (Golden Cove, m = 48, n = 64) :

| boucle | cycles/itér. | ce qui limite |
|---|---|---|
| noyau (p) | 6,0 | les 2 ports FMA : le plancher |
| bande de B | 1538,5 (1536 de FMA) | rien d'autre : la bande (16 Kio) arrive du L2 en avance, A empaqueté reste en L1 |
| empaquetage de A (par colonne) | 3,75 | front-end : 6 loads et 6 stores scalaires |
| bloc de 6 lignes | 7078,5 | 4 bandes + 960 cycles d'empaquetage de A (13 % ; 3,8 % avec n = 256) |
| empaquetage de B (par bande) | 533 | débit L2 → L1 |

Au total, ≈ 58 800 cycles pour 49 152 au plancher (84 %). Les 14 registres entiers
nécessaires (6 paramètres, 8 pointeurs et compteurs) dépassent les caller-saved : `pb` reprend
rsi quand `b` ne sert plus, 5 variables prennent des callee-saved (`push`/`pop` à l'entrée et à la sortie), sans spill. Le résultat
est comparé à un produit en C sur la machine.

### GEMM général : profondeur, bords, 7e argument

`examples/gemm_general.cl` lève les restrictions : m et k quelconques, n multiple de 8.

- **Profondeur** par tranches de KC = 128 (la dernière plus courte) ; C accumule les tranches.
- **Bords** sans lecture hors des matrices : le dernier bloc de lignes recopie la dernière
  ligne valide à l'empaquetage et l'épilogue n'écrit que `mr` lignes (`if (mr > r)` dans un
  `comptime for`) ; une bande de 8 colonnes duplique son vecteur (`bv1 = bv0`) et n'écrit
  que sa moitié.
- **k est le 7e argument entier** : System V le passe par la pile. Le langage l'accepte
  maintenant : en registre, il est chargé après le prologue (`mov rbx, qword ptr [rsp + 32]`,
  le déplacement tient compte des `push` et du cadre) ; s'il part en mémoire, il reste dans
  l'emplacement de l'appelant (`k → [rsp + 56] (pile)`), sans copie.
- **23 variables entières pour 14 registres** : celles qui ne vivent jamais en même temps
  partagent un registre (`step`, `col`, `r`), 8 des boucles externes vont en pile
  (pondération 8^profondeur), le noyau n'en touche aucune (`@expect(spills_per_iter == 0)`).
  `ptr += n` passe par un registre temporaire quand l'un des deux est en mémoire
  (`mov r11, k` puis `add qword ptr [rsp - 32], r11`).

Simulation (m = 46, n = 72, k = 300) : le noyau garde ses 6,0 c/itér., une bande de KC = 128
coûte 802 cycles pour 768 de FMA, l'empaquetage de A 1,19 c par élément. Une tranche de
profondeur coûte en moyenne 31 198 cycles : 93 600 au total pour un plancher de 62 100 sur
les éléments utiles (66 %). Les bords y pèsent : le noyau calcule 48 × 80 pour 46 × 72 (+16 %).
Testé sur la machine contre du C : m = 1, 7, 13, 46 ; n = 8, 24, 40, 72 ; k = 1, 5, 129, 300.

### Compter : `count`

```
k = count(i in 0..n, unroll = U) a[i] > b[i]      // k: u64 ; ==, !=, <, <=, >, >= (sémantique C, NaN compris)
```

`vcmpps` donne un masque : toutes les voies où la comparaison tient valent −1 en entier.
Deux façons de les compter, au choix (`via`) :

| `via` | par vecteur | ports (Golden Cove) |
|---|---|---|
| `lanes` (défaut) | `vpsubd` : compteurs dans les voies d'un `i32x8`, sommés une fois à la fin | `vcmpps` p0/p1, `vpsubd` p0/p1/p5 |
| `popcnt` | `vmovmskps` (un bit par voie) puis `popcnt`, ajoutés à un entier | `vcmpps`, `vmovmskps` p0, `popcnt` p1 |

`popcnt` met trois uops par vecteur sur les ports 0 et 1 : 0,19 cycle par élément quel que
soit U. `lanes` atteint 0,09 sur Golden Cove (front-end), avec U vecteurs de compteurs (une
chaîne de dépendance chacun) ; sur Gracemont les deux font 0,25. Le reste compare un élément à
la fois (`vcmpss`, bit de la voie 0). Types : `i32x8` / `i64x4` (voies entières, `+`, `-`,
les opérations logiques et les décalages d'une constante), `hsum` d'un `i32x8` vers un `u64` (`vextracti128`, `vpaddd`, `vpshufd`, `vmovd`),
`popcount(m)` d'un masque. Avec des `f32`, la somme finale tient sur 32 bits (n < 2³²).

**Tableaux d'entiers** (`u64`, `i64` : 4 par vecteur ; `u32`, `i32` : 8). La comparaison se
fait dans les voies entières : `vpcmpgtq` / `vpcmpeqq` (`d` sur 32 bits), qui sont signées ;
pour des éléments non signés, les deux côtés voient d'abord leur bit de signe inversé (`vpxor`,
l'ordre est gardé). `<` échange les opérandes ; `>=`, `<=` et `!=` prennent le masque de la
comparaison contraire, inversé. L'autre côté est un élément du même type ou un scalaire,
recopié dans chaque voie avant la boucle (`splat` : `vmovq` + `vpbroadcastq`). Les masques se
soustraient à U vecteurs de compteurs, sommés une fois à la fin (`hsum`). Simulé, Golden Cove,
`count(x in xs if x > lim)` sur des `u64` : 0,25 cycle par élément (13,2 avec la boucle et son
`if`, qui se trompe une fois sur deux sur des données aléatoires) ; Gracemont 0,63. NEON
(128 bits) compare dans les deux signes sans détour : `cmgt` / `cmge`, `cmhi` / `cmhs`, `cmeq`,
et `fcmgt` / `fcmge` / `fcmeq` pour les flottants (`!=` : `mvn` en plus) ; Neoverse N2, U = 4 :
0,50 cycle par élément sur 64 bits, 0,25 sur 32. L'idiome d'`advise`
reconnaît aussi ces boucles, et les sommes d'entiers 64 bits (`sûre` : pas d'arrondi).

**`max` / `min` d'entiers** (`m = max(i in 0..n, unroll = U) a[i]`, `m` du type des éléments :
`u64`, `i64`, `u32`, `i32`). AVX2 n'a pas de `vpmaxuq`, et le modèle (uops.info) ne connaît pas
`vpmaxud` : une comparaison et un mélange, la même forme pour toutes les largeurs, `vpcmpgtq` +
`vblendvpd` (`vpcmpgtd` + `vblendvps` sur 32 bits, dont le bit haut de chaque voie est celui du
masque). Non signés : les accumulateurs gardent le bit de signe inversé, rétabli une fois à la
fin. Comme pour les flottants, le premier élément dans toutes les voies (au moins un élément) ;
les voies passent par un petit tableau en pile, réduites une à une (`cmov`), puis le reste.
Simulé, U = 4, cycles par élément, `u64` : Golden Cove 2,0 → 0,5, Gracemont 3,0 → 1,3
(`vblendvpd` y coûte cher) ; `u32` : 0,21 et 0,5. NEON a `umax` / `smax` sur 32 bits, puis
`umaxv` d'une voie à l'autre : Neoverse N2 2,0 → 0,19 ; pas sur 64 bits, où `cmhi` (`cmgt`
signé) fait le masque et `bit` prend les éléments plus grands : 2,0 → 0,5. `u8`, `i8`, `u16` et
`i16` : un élément à la fois, avec U accumulateurs (`cmp` + `cmov` ou `csel`).

**Somme de `u32` / `i32` dans un `u64` / `i64`** : chaque élément ajouté sur 64 bits (pas de
retour à zéro à 2³²). Le modèle ne connaît pas `vpmovzxdq` : 8 éléments chargés d'un coup, leurs
moitiés basses prises par `vpand` (2³² − 1 dans chaque voie de 64 bits), les hautes par `vpsrlq`
32, les deux ajoutées aux accumulateurs `i64x4`. `i32` : bit de signe inversé d'abord (+ 2³¹
par élément), repris à la fin. Simulé, par élément : Golden Cove 1,0 → 0,17, Gracemont 1,63 →
0,34. NEON élargit en ajoutant : `uaddw` et `uaddw2` (`saddw`) ajoutent les deux éléments bas,
puis les deux hauts, à un accumulateur `i64x2` : Neoverse N2 1,0 → 0,25. L'idiome d'`advise`
la propose quand `s` est un `u64` / `i64`.

### Élément par élément : `for`

```
fn mul(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    for i in 0..n, unroll = U {
        c[i] = a[i] * b[i]
    }
}
```

Chaque instruction du corps passe par un registre visible, `i.v = a[i] * b[i] ; c[i] = i.v`
(`vmovups`, `vmulps`, `vmovups` en mémoire), répétée U fois par itération avec 8 éléments de
décalage ; le reste reprend le même corps en scalaire (`vmovss`, `vmulss`). Même garde et même
reste que pour `sum`. `tail = mask` (flottants, x86-64) finit sous masque ; NEON n'a pas d'accès
masqué, et finit en scalaire.

- Le corps n'affecte que des éléments de pointeurs typés, tous du même type. Par vecteur, sur
  x86-64 puis sur aarch64 (NEON, #347) : `f32`, `u32`, `i32` 8 et 4 éléments ; `f64`, `u64`,
  `i64` 4 et 2. `c[i] += a[i] * b[i]` devient un `vfmadd231ps` ; `max(a[i], b[i])` un `vmaxps`.
- Les entiers se vectorisent pour `+ - & | ^`, et `*` sur 32 bits. Le reste va un élément à la
  fois : 8 et 16 bits, un produit de 64 bits, un décalage, l'appel d'une fonction. Dès que le pas
  dépasse un élément, `tail = scalar` est le défaut : rien n'est écrit après `n`.
- Ce qu'aucun tour ne change est calculé une fois, puis copié dans chaque voie avant la boucle :
  dans `a[i] * (k + k) + k`, `k + k` et `k` (`splat`).
- Une closure appelée dans le corps (`c[i] = f(a[i])`, `comptime f: fn(T) -> T`) y est recopiée,
  comme dans une réduction : la même boucle vectorielle.
- `c[i] = a[i] + b[i]`, U = 2, simulé : `u64` passe de 0,67 à 0,21 cycle par élément sur Golden
  Cove et de 1,00 à 0,50 sur Gracemont ; `u32`, refusé avant, y est à 0,10 et 0,25.
- Hypothèse non vérifiée : les tableaux écrits ne recouvrent pas ceux qui sont lus (pas d'alias).
- Testé sur la machine pour n de 0 à 1024, en vérifiant aussi que rien n'est écrit après n.

`explore` donne le coût par élément : sur Golden Cove, U = 1 bute sur le saut pris (1 cycle
pour 8 éléments), puis le front-end limite (6 uops par cycle) ; Gracemont reste à 0,25 cycle
par élément quel que soit U (ports).

## Le simulateur

1. **Lowering en uops** (`sim/lower.py`) : micro-fusion load+op, macro-fusion
   `cmp+jcc`, zero idioms, move elimination, uops de load/store.
2. **Bornes analytiques** (`sim/analysis.py`) :
   - ports : borne exacte, max sur les ensembles de ports S de `uops(S) / |S|`
   - front-end : uops fusionnés / largeur de renommage
   - dépendances : chaîne portée par la boucle (flot de données, ressources infinies)
3. **Pipeline cycle par cycle** (`sim/pipeline.py`) : renommage in-order, ROB,
   dispatch out-of-order (le plus ancien prêt d'abord), retrait in-order.

4. **Caches** (`sim/interp.py`, `sim/cache.py`, `sim/memory.py`), activés dès que les tailles
   sont connues (`@data` ou `--data`) :
   - un interpréteur exécute les calculs entiers (`add`, `lea`, `cmp`/`jcc`…) avec les valeurs
     des paramètres et produit la trace exacte des adresses. Les tableaux sont alloués à des
     adresses distinctes. Si l'adresse dépend d'une valeur chargée (pointer chasing), la
     simulation est refusée plutôt que devinée ;
   - L1D 48 Ko, L2 1,25 Mo et L3 18 Mo, associatifs et LRU, avec un prefetcher « next line » en L1
     et un streamer en L2 (désactivables : `--no-prefetch`). Sur Golden Cove, le streamer
     continue dans la page de 4 Ko suivante (le « next-page prefetcher » d'Intel) ; ailleurs il
     s'arrête au bout de la page et réapprend le flux dans la suivante. Le streamer suit 32
     pages à la fois (les dernières où un défaut a eu lieu) : des lectures aléatoires dans
     une table de 32 Mio retrouvaient sinon, longtemps après, deux défauts dans une même page,
     et préchargeaient 8 lignes pour chacun (275 octets par lecture venus du L3 au lieu de 128) ;
   - **accès en rafales** : les défauts de cache arrivent souvent groupés (trois au début de
     chaque page sans prefetcher de page suivante, un par ligne d'une matrice), mais le pipeline
     ne mesure que la seconde moitié de ses 200 itérations. Selon la phase, une rafale y
     tombait ou pas, et le coût par itération avec elle : une structure de 16 octets (une
     rafale toutes les 256 itérations) était simulée 1,8 fois plus lente qu'une de 24 (une
     toutes les 170). Couper une rafale pour avoir le bon compte ne vaut pas mieux : un défaut
     seul attend toute la latence, trois d'une même rafale l'attendent ensemble. Le pipeline
     tourne donc deux fois, à la phase qui attend le moins et à celle qui attend le plus, et
     le coût est interpolé à la latence attendue au rythme de toute la trace. Des défauts
     répartis (une lecture aléatoire, où la phase la plus calme attend déjà la moitié de la
     latence attendue) gardent une seule simulation ;
   - par défaut, on simule des **appels répétés** (les données restent en cache si elles tiennent),
     comme le banc de mesure ; `--cold` pour un cache froid. Une trace coupée (trop
     d'itérations pour les simuler toutes) reste chaude si les tampons de la fonction (n
     éléments chacun) tiennent dans le dernier cache : `weighted` sur 3 Mio passait par la
     DRAM, 3,43 / 6,76 simulé (Golden Cove / Gracemont), et vient maintenant du L3 : 2,32 /
     3,34, pour 2,65 / 3,89 mesuré ;
   - chaque load reçoit dans le pipeline la latence du niveau qui l'a servi, avec 16 miss L1 en
     vol au maximum (fill buffers) ;
   - un **prefetch logiciel** (`prefetcht0`, `prfm`) se retire dès que sa ligne est demandée ;
     seul son fill buffer attend la ligne. Dans un gather au corps long (10 multiplications
     par élément lu), le ROB ne tient que quelques itérations, et un `prefetcht0` 32
     itérations en avance cache les défauts : depuis la DRAM, 39,0 → 20,2 cycles mesurés sur
     Golden Cove (30,9 → 20,4 simulés), 108 → 34,7 sur Gracemont (65,8 → 43,0). Retenu dans
     le ROB jusqu'à l'arrivée de sa ligne, il ne cachait rien (Gracemont : 63 → 61 simulés) ;
   - une **borne de bande passante** par niveau (octets par itération / octets par cycle). Le
     pipeline ne modélise pas le débit, donc le résultat annoncé est le maximum des deux. Une
     ligne modifiée qui quitte un niveau est réécrite dans le suivant, sur le même lien : une
     copie dans le L2 déplace 128 o lus et 64 o réécrits par 64 o copiés (« 128 o/itér.
     L2→L1 + 64 o L1→L2 (lignes modifiées) »). Golden Cove : 38 o/cycle du L2 vers le L1 et
     non le pic de 64, mesuré (`bench --method tsc`, données dans le L2) : une somme de
     produits lit 256 o en 6,6 à 7,5 cycles, une copie en 4,5 à 5,1 ; `add_f64` (`std.vec`,
     96 Kio) 6,74 simulés, 7,9 mesurés (2,0 et 3,0 auparavant) ;
   - l'**aliasing 4K** : un load n'est d'abord comparé aux stores plus anciens que sur les bits
     11..0 de l'adresse ; s'ils coïncident avec un store encore en vol (dans la fenêtre du ROB,
     comptée en accès mémoire : 512 instructions à la proportion d'accès de la boucle, ce qui
     vaut aussi pour les longues itérations d'une boucle externe) à une autre adresse, le load attend la vérification complète. Les tableaux simulés ont la
     même position dans leur page (comme de gros `malloc` alignés) ; `@data(c.offset = 64)` en
     décale un. Avec `c` 64 octets en avance, chaque load de `mul` touche le store de `c` d'une
     itération plus tôt : le rapport le signale avec la paire load/store, et
     `@expect(aliasing_4k_per_iter == 0)` le vérifie. Aucune pénalité n'est ajoutée aux cycles
     simulés : mesurée, elle ne se voit pas. `page_apart` (`alias.cl`) est `shift` sans le
     chevauchement, `b` à la même position dans sa page que `a + 8` : chaque load a les 12 bits
     bas du store d'avant, et Golden Cove tourne à 0,97-1,07 cycle comme `apart` (1,00
     simulé), le N2 à 1,26 contre 1,25 pour `apart` ; une copie vectorielle (`c[i] = a[i] * 2.0`, f32x8) dans le L1 ne varie pas non
     plus selon le décalage de `c` (0 à 4064 octets, 3 % au plus) ;
   - les **lignes coupées** : un accès qui franchit une frontière de 64 octets fait deux accès
     L1. Une instruction coupée au moins une fois sur deux reçoit un uop de load (ou d'adresse
     de store) de plus : `dot_sum` avec `@data(a.offset = 4)` coupe 3 loads sur 12 et passe de
     4,00 à 5,00 c/itér. (3 ports de load). Métrique `line_splits_per_iter`.
     `a: ptr<f32> align 32` écrit l'hypothèse d'alignement : un `@data(a.offset = …)` qui la
     contredit est une erreur. `cpu-lang bench` place ses tableaux comme la simulation (début
     de page + `offset`), pour mesurer les mêmes effets.

   Avec `examples/stream.cl`, la même boucle est limitée par le calcul (32 Ko, 2,0 c/itér.),
   par le L3 (4 Mo, 6,4 c/itér.) ou par la DRAM (64 Mo, 18,3 c/itér.).

### Branchements

Un `if` peut porter un profil, ou laisser les données décider. Les deux sources coexistent :

```
@data(n = 4096, a = uniform(0, 255))    // contenu du tableau : uniform, sorted, const, ramp
fn count(a: rdi, n: rsi) {
    ...
    do {
        movzx edx, byte [a + rcx]
        if (rdx >= 128) { add rax, 1 }               // issue calculée depuis le contenu de a
        @branch(taken = 50%)                          // ou déclarée : probabilité que la condition soit vraie
        if (rdx < 16) { add rbx, 1 } else { nop }     // @branch(pattern = "TTN") : motif répété
        add rcx, 1
    } while (rcx < n)
}
```

Un branchement peut aussi porter des contrats, vérifiés avec sa boucle sur ce branchement
seul (le taux par exécution, pas par itération), avec ou sans profil déclaré :

```
@branch(mispredict_rate <= 0.02)          // ce if est bien prédit sur ces données
@branch(taken = 50%, true_rate >= 0.4)    // profil + part des exécutions où la condition tient
if (a[i] >= 128) { c += 1 }

@expect(branches_per_iter == 1)           // sur la boucle : seul son propre saut reste
while (i < n) { m = max(m, a[i]) ... }    // max : maxsd / fmaxnm, aucun saut
```

- **Exécution** : l'interpréteur suit le vrai flot de contrôle. Il lit les valeurs des tableaux
  décrits dans `@data`. Pour un branchement profilé, il tire l'issue (tirage déterministe).
  Si une issue dépend d'une valeur inconnue sans profil, la simulation est refusée.
- **Sauts indirects** (le `jmp` d'un `match`) : la cible est prédite. Sans historique
  (`bimodal`, `gshare`), le BTB redonne la dernière cible de ce saut. Avec `tage` (défaut),
  trois tables étiquetées indexées par le chemin récent (issues des sauts conditionnels et
  cibles des sauts indirects, 8, 32 et 128 bits), comme ITTAGE simplifié. Dans la table des
  branchements, la ligne du saut indirect donne le nombre de cibles et la part de la plus
  fréquente.
- **Flottants et vecteurs** (`sim/vector.py`) : un registre vectoriel y est une liste de voies
  (flottant, entier ou inconnu). Sont suivis : chargements (contenus `@data`, globales et
  constantes `.rodata`, flottants spillés sur la pile), diffusions, `+ - * /`, min, max, racine,
  FMA (132 / 213 / 231), conversions, comparaisons (`vcmpps` et ses 16 prédicats, `vpcmpeqd`,
  `vpcmpgtd`), `vmovmskps` et `vucomiss` (CF, ZF, PF ; NaN : non ordonné). Un résultat f32 est
  arrondi en simple précision. Un paramètre flottant prend sa valeur de `@data(x = 100)`.
  `uniform(0, 99)` donne pour un `ptr<f32>` les flottants 0.0 à 99.0. Exemple :
  `if (a[i] > 49.5)` coûte 14 c/itér. sur `uniform(0, 99)` (0,5 mauvaise prédiction par
  itération) et 2 c/itér. sur `ramp(0, 1)` (trié : le prédicteur ne se trompe qu'une fois).
  Une recherche `@vectorize while` s'arrête dans la simulation au bon vecteur.
- **Prédicteur** (`--predictor`) : `tage` (défaut), `gshare`, `bimodal` ou `perfect`. Les vrais
  prédicteurs ne sont pas documentés ; Golden Cove et Gracemont utilisent des designs de la
  famille TAGE. Le modèle `tage` a une table bimodale de base et 4 tables étiquetées, indexées
  par des historiques globaux de 5, 15, 44 et 130 sauts : la plus longue qui reconnaît le
  contexte prédit. Il apprend un motif de période 30 ou 100 sans erreur (gshare et ses
  14 bits d'historique ratent chaque sortie), et reste à 50 % sur des données aléatoires.
- **Pipeline** : chaque itération suit son chemin réel. Après une mauvaise prédiction, rien
  n'est renommé jusqu'à la résolution du branchement, puis pendant ~18 cycles de redirection (Golden Cove, calibré).
- **Rapport** : une table par branchement (condition vraie, taux de mauvaise prédiction,
  coût), une borne « branchements » et la métrique `@expect(mispredicts_per_iter ...)`.

`examples/branch.cl` reprend le classique trié contre aléatoire : la même boucle prend
14 c/itér. sur des octets aléatoires (50 % de mauvaises prédictions), 1,6 sur un tableau trié
(le `if` saute sur la première moitié : deux sauts pris par itération, voir le front-end)
et 1,2 en version sans branchement (`setae`).

Le pipeline simule des itérations **échantillonnées sur tout le run**, pas une fenêtre contiguë :
avec des données à phases (tableau trié), le mélange des chemins reste représentatif.

### Appels et sauts libres

L'interpréteur suit les appels : les instructions de la fonction appelée entrent dans le
pipeline (marquées `↳ f:` dans le rapport), avec une vraie pile.

- `call` écrit l'adresse de retour, `ret` la relit ; `push` écrit, `pop` relit. Mesures
  uops.info : `call rel32` n'a pas d'uop de saut (le front-end s'en charge), `ret` = un load
  et un saut sur p0/p6.
- Le *stack engine* met à jour `rsp` au décodage : pas de chaîne de dépendances par `rsp`.
  L'adresse de retour est prédite (RSB) : rien n'attend le load de `ret`.
- `call` et `ret` sont deux sauts pris de plus par itération.
- Une fonction appelée peut contenir ses propres boucles : à chaque itération de la boucle
  simulée, l'interpréteur les exécute en entier (leurs branchements passent par le prédicteur,
  chaque exécution compte). Quand une itération exécute beaucoup d'instructions, le pipeline
  en simule moins (environ 20 000 instructions au total, au moins 8 itérations).
- Récursion : une fonction appelée peut s'appeler elle-même, et la fonction de la boucle aussi
  (sa copie a des labels renommés, sa boucle n'est pas la boucle simulée). Au-delà de 10 000
  appels imbriqués, l'interpréteur s'arrête : condition d'arrêt jamais vraie ?

`examples/control.cl` : la même somme coûte 3,0 c/itér. avec un appel par élément, et 1,17 une
fois le calcul recopié dans la boucle. L'exemple montre aussi une sortie anticipée (saut vers un
label après la boucle) et un compte à rebours, qui exige `signed`. `sum_rows` appelle
`row_sum`, qui boucle sur 16 éléments : 18 sauts pris par itération (16 retours de boucle,
`call`, `ret`), 19,4 c/itér.

### Contrôle de flux structuré

`examples/flow.cl` : chaque construction se traduit en sauts visibles, sans coût caché.

- **`while (c) { ... }`** est testé d'abord : `if (c) { do { ... } while (c) }`. Le test
  d'entrée (un `cmp` + `jcc`) ne s'exécute qu'une fois, la boucle garde un seul saut arrière.
- **`for (init; c; pas) { ... }`** : `init`, puis comme un `while` dont le corps finit par le
  pas. `continue` saute au pas (`.L<f>_next<k>`), `break` après la boucle (`.L<f>_end<k>`).
- **`if (c) { break }`** et **`if (c) { continue }`** donnent un seul saut conditionnel vers la
  cible, pas un saut par-dessus un `jmp` (`find` : 1,0 c/itér., la sortie ne coûte rien tant
  qu'elle n'est pas prise).
- **`&&` et `||`** s'arrêtent dès que le résultat est connu : un `cmp` + `jcc` par comparaison
  évaluée, chacun avec sa ligne dans le tableau des branchements (`clipped` : `x < lo || x > hi`,
  deux sauts mal prédits ≈ 11 % du temps chacun, 6 c/itér. au lieu de 1).
- **`!`** ne coûte rien : la comparaison est inversée à la compilation (De Morgan pour `&&` et
  `||`).
- **`return` d'une condition** (`return c >= 'a' && c <= 'z'`, #248) rend 1 ou 0 : il devient
  `if (c >= 'a' && c <= 'z') { return 1 }` puis `return 0`. `return x` seul reste une valeur.
- **Limites** : une condition de boucle qui finit par `||` (il faudrait deux sauts
  arrière) est calculée dans un drapeau, comme une condition avec un appel après `&&` (#248) ;
  `if (...) { break }` reste plus rapide. `@branch` ne s'applique qu'à une comparaison
  simple. Dans une boucle qui a un `break` ou un `continue`, aucune variable n'est « neuve à
  chaque itération » pour l'allocateur : le saut pourrait éviter son écriture.

### Une variable par bloc

Une variable vaut de sa déclaration à la fin de son bloc (#718). Deux blocs voisins peuvent
donc déclarer chacun leur `k`, et deux boucles `for (var i ...)` se suivre. Le second nom est
renommé `k__2` juste après le parsing (`scopes.py`), de sa déclaration à la fin de son bloc. Le
reste du compilateur garde un nom par variable et par fonction, et les rapports montrent
`k__2`. Masquer un nom encore visible, dans le même bloc ou dans un bloc intérieur, reste une
erreur. Les bras d'un `comptime if` n'ouvrent pas de bloc : un seul reste, et ce qu'il déclare
sert après lui.

### Code de sortie : `defer`

`defer { ... }` (ou `defer f(x)`) écrit une fois, à un endroit visible du texte, ce qui doit
passer à chaque sortie du bloc ; pas de destructeur déclenché par un type, pas de liste
d'actions à l'exécution. Le corps est **recopié devant chaque sortie** avant toute autre passe
(`cpu-lang expand` le montre dans la couche « déplié ») :

| sortie | les defers qui passent |
|---|---|
| fin du bloc | ceux du bloc, sauf s'il finit déjà par une sortie |
| `return`, `ret` | ceux de tous les blocs englobants, du plus intérieur au plus extérieur |
| `break`, `continue` | ceux des blocs intérieurs à la boucle quittée (ou continuée) |

Plusieurs defers d'un bloc passent le dernier écrit d'abord ; un defer n'est actif qu'à partir
de sa ligne. `return e` rend la valeur de `e` **avant** les defers : si un defer peut la changer
(e lit la mémoire, appelle, ou lit une variable qu'un defer écrit), `e` est calculé d'abord dans
une variable du type du résultat ; sinon il est calculé après eux, sans variable de plus.

```
fn find(a: ptr<u64>, n: u64, x: u64, stats: ptr<u64>) -> u64 {
    var i: u64 = 0
    defer {                              // recopié devant `return i` et devant `return n`
        stats[0] += 1
        stats[1] += i
    }
    while (i < n) {
        if (a[i] == x) {
            return i
        }
        i += 1
    }
    return n
}
```

`examples/defer.cl` met `find` à côté de `find_by_hand`, où les deux lignes sont écrites deux
fois, avec `@same_as(find_by_hand)` : le même code, instruction pour instruction ; simulé 1,03
et 2,02 c/itér. des deux côtés (Golden Cove, Gracemont) ; mesuré à moins de 2 % l'un de
l'autre.

Refusés, avec la raison : dans le corps, un `return` ou un `ret`, un `goto` ou un label, un
`break` / `continue` qui sortirait du corps, une déclaration (chaque copie la redéclarerait),
un autre `defer` ; un nom que le corps lit et qui est déclaré après le defer ; un `return tail`
sous un defer (il devrait passer après l'appel, qui ne revient pas) ; un defer dans une fonction
à labels ou `goto` (un saut sortirait du bloc sans lui), ou dans une section `lock` (il
passerait après la libération) ; un `return` de plusieurs valeurs sous un defer (pas encore).

### Entiers à plage : `index<lo..hi>`

`i: index<0..64>` est un `u64` qui vaut de 0 à 63 : un fait donné au compilateur, **prouvé à la
compilation, sans aucun coût** (le même assembleur qu'avec `u64`). Aucun test n'est ajouté à
l'exécution : chaque écriture est prouvée par les plages de valeurs de `intervals.py`
(constantes, masques, `%`, décalages, tests des `if` et des boucles), ou refusée avec la plage
trouvée. Le test qu'une preuve demande s'écrit à la main, et se voit :

```
const N = 64

fn get(a: ptr<f32>, i: index<0..N>) -> f32 {   // i < 64 dans le corps, sans le vérifier
    return a[i]
}

fn slot(h: u64, c: u64) -> u64 {
    var k: index<0..N> = (h * 31 + c) & 63      // prouvé : le masque borne la valeur
    return k
}

fn sum(a: ptr<f32>, x: u64) -> f32 {
    var s: f32 = 0.0
    for (var i: u64 = 0; i < 64; i += 1) {
        s += get(a, i)                          // prouvé par le test de la boucle
    }
    if (x < 64) {
        s += get(a, x)                          // prouvé par le if écrit à la main
    }
    return s
}
```

Sans le `if`, `get(a, x)` est une erreur qui le dit : `sum : get(a, x) : i: index<0..64> demande
0 <= x < 64, la valeur va de 0..18446744073709551615. Écris le test : if (x < 64) { ... }`.
De même `k += 1` sans test (`la valeur va de 1..64`), ou `k = k - 1` (`la valeur va de
-1..62, hors de son type : elle reboucle`).

- **Ce qui se prouve** : `var k: index<..> = e`, `k = e`, `k += e`, et chaque argument d'un
  appel à une fonction qui prend un `index<..>` (dans les fonctions et les blocs `test`). Un
  paramètre `index<lo..hi>` vaut lo..hi-1 dans sa fonction, comme une variable `index<..>`
  partout, même après une boucle à `break` : toutes ses écritures sont prouvées.
- **Les bornes** : des entiers ou des `const`, `0 <= lo < hi`. Un compteur de boucle atteint
  la borne pour sortir : il reste un `u64` (`i < 64` suffit à prouver `get(a, i)`), ou prend
  `index<0..65>`.
- **Refusés** : `&k` (une écriture par pointeur ne serait pas prouvée), une fonction à
  paramètre `index<..>` prise par son adresse (ses appels indirects non plus), une fonction à
  instructions brutes, un `index<..>` en résultat, dans une struct, un global ou un élément
  (`ptr<index<..>>`), sans valeur initiale, ou une valeur de `@data` hors de la plage.
- Un appelant écrit en C n'est pas vérifié : la plage est un fait de ce langage.

**Appel discriminant : `index<..> check`.** Un paramètre déclaré `i: index<0..64> check` accepte
aussi un argument non prouvé : l'appel le teste alors juste avant, chez l'appelant
(`@cold if (x >= 64) { ud2 }`, un `cmp` + `jae` vers un piège), et l'appel qui le prouve n'a
aucun test. Le choix se fait à la compilation, appel par appel, et se voit : dans
`cpu-lang expand`, et dans la ligne `vérifications` du rapport de la boucle :

```
fn get(a: ptr<f32>, i: index<0..64> check) -> f32 {
    return a[i]
}
...
        s += get(a, idx[i])     // get(a, idx[i]) (l. 13) : test à l'appel : idx[i] non prouvé
                                //   (0..18446744073709551615), i: index<0..64> check
        s += get(a, i & 63)     // get(a, i & 63) (l. 14) : plage prouvée : i: index<0..64>, aucun test
```

Le test compte dans `checks_per_iter` : `@expect(checks_per_iter == 0)` garantit qu'une boucle
n'appelle que des versions sans test.

**Le test sort de la boucle** quand il y décide la même chose, pour un appel fait à chaque tour
(une instruction du corps lui-même, dans un corps sans `break`, `continue`, `return` ni `goto`) :

| argument | test, une fois avant la boucle |
|---|---|
| invariant : des variables que la boucle n'écrit pas, sans mémoire ni appel (`get(a, k)`) | `k >= 64` |
| le compteur, `while (i < n)` (ou un `for`) dont le pas `i += 1` vient après l'appel, `n` invariant | `n > 64` (`n >= 64` pour `<=`) |
| le même, dans un `do { } while (i < n)` (premier tour sans test) | `i >= 64`, puis `n > 64` |

Un `while` ou un `for` est alors déplié ici comme le fait comptime, `if (i < n) { tests ; do {
... } while (i < n) }` : les tests ne passent que si la boucle tourne. Le rapport le dit,
`get(a, i) (l. 15) : test avant la boucle (i va de i à n - 1) : ...`, et la boucle n'a plus de
test (`checks_per_iter == 0`). Sinon (`get(a, idx[i])`, un appel sous un `if`, un pas avant
l'appel, une variable écrite dans la boucle), le test reste à l'appel. Un argument qui n'est ni une variable ni une constante est
d'abord rangé dans une variable (évalué une fois). Sous `cpu-lang test`, le piège dit la ligne et
la valeur. `check` sur un paramètre qui n'est pas un `index<..>` est refusé.

Après la preuve, `index<lo..hi>` est un `u64` pour tout le reste du compilateur, mais ce qu'il
savait sert encore : **les vérifications que la plage rend inutiles sont retirées**, et le
rapport le dit (ligne `vérifications` de la boucle).

- **Débordement** : sous `@overflow(check)`, `x = e` ou `var x = e` qui lit un `index<..>` et
  dont chaque `+ - *` reste dans son type passe sans test (`overflow(wrap)` autour, visible
  dans `cpu-lang expand`). `var j: u64 = k * 4 + 3` avec `k: index<0..64>` : plus de
  `cmp` + `ja` avant le `imul`, plus de `jc` après l'`add`.
- **Bornes** : sous `@bounds(check)`, `t[k]` avec `k: index<lo..hi>` et une tranche de longueur
  constante au moins `hi` n'a pas de test (règle R4). Une tranche plus courte garde le sien.

```
│   vérifications   var j: u64 = k * 4 + 3 (l. 11) : débordement : aucune vérification
│                   (k: index<0..64> ; au plus 255)
│                   t[k] (l. 12) : R4 : k: index<..64>, 64 <= t.len (64), aucune vérification
```

### Types raffinés : `slice<T, n>` et `{ i < n }`

Une plage borne un paramètre par des constantes. Un raffinement le relie aux autres
paramètres. Chaque appel le prouve à la compilation, et la preuve s'efface : aucun coût à
l'exécution (`examples/refine.cl`).

```
@bounds(check)
fn dot(n: u64, a: slice<f32, n>, b: slice<f32, n>) -> f32 {   // ni test, ni min, ni cmov
    var s: f32
    s = sum((x, y) in zip(a, b)) x * y
    return s
}

@bounds(check)
fn get(a: slice<f32>, i: { i < a.len }) -> f32 {   // un seul chargement
    return a[i]
}
```

- **`a: slice<T, n>`** : une tranche de longueur `n`, un autre paramètre (un `u64`) ou un
  entier. Elle passe par son pointeur seul : `a.len` vaut `n` partout, sans registre ni
  chargement. Deux tranches de longueur `n` sont égales par leur type : `zip(a, b)` n'a aucun
  test avant sa boucle, sous `bounds(check)` aussi, et `zip_shortest(a, b)` aucun `min`.
- **`i: { i < n }`** (un `u64`), **`i: u32 { i + 4 <= a.len }`** : des comparaisons
  `< <= > >= ==` jointes par `&&`, linéaires en les paramètres entiers, les longueurs des
  tranches en paramètre (`a.len`) et des constantes. La condition parle de `i`.

**Obligations.** Chaque appel prouve les raffinements de la fonction appelée, ses arguments
mis à la place des paramètres, à partir des faits connus là où il est :

- les raffinements des paramètres de l'appelant ;
- le test d'un `if` autour de l'appel (son contraire dans le `else`) ;
- le test d'un `if` plus haut dans le bloc dont le `then` sort toujours (`return`, `break`,
  `continue`, un piège) : son contraire vaut pour la suite ;
- le test d'une boucle `for (i = lo; i < hi; ...)`, `while`, `for i in lo..hi` dans son corps ;
- `var m: u64 = x.len` jamais réécrit.

Un fait dont une variable s'écrit dans le bloc n'y sert pas, sauf le test d'une boucle
`while` ou `for` (#676) ou d'un `if` (#677) : il vaut dans le corps, ou dans la branche,
jusqu'à la première écriture d'une de ses variables. `while (i < x.len) { s += get(x, i) ; i += 1 }` est prouvé. Une écriture dans un
`if` ou dans une boucle intérieure arrête le fait dès cette instruction ; un `goto` ou une
étiquette dans le corps l'arrête dès le début. Après `i += 1`, `i < n` devient `i <= n` (`n`
que la boucle n'écrit pas ; `i < n <= 2^64 - 1`, aucun débordement).

Non prouvée, une obligation est une erreur (`pick: get(x, k) : obligation k < x.len non
prouvée ; @bounds(check) la teste`) ; sous `bounds(check)`, un test avant l'appel (`@cold if
(k >= x.len) { piège }`, compté par `checks_per_iter` ; sous `cpu-lang test` :
`ligne 14 : obligation d'un paramètre raffiné non tenue (4, 4), bounds(check)`). Dans un
`while` ou un `for` sans saut (ni `break`, `continue`, `return`, `goto`), le test d'une
obligation d'une instruction du corps dont les deux côtés ne changent pas dans la boucle
sort de la boucle : `if (c) { test ; do { corps } while (c) }`, comme pour `index<..> check`.
Il ne s'exécute que si la boucle tourne, et `checks_per_iter` vaut 0 (« testée avant la
boucle (ne change pas dans la boucle) »). Dans la
fonction, les raffinements sont des faits : un accès `a[i]` qu'ils prouvent n'a aucune
vérification (règle R5, qui sert aussi les tests d'`if` autour d'un accès). Le rapport dit,
pour chaque appel et chaque accès, ce qui a été prouvé et à partir de quoi :

```
│   vérifications   get(x, k) (l. 43) : obligation k < x.len : prouvée (k < x.len)
│                   ends(x, k) (l. 52) : obligation k + 4 <= x.len : prouvée (m + 4 <= x.len, k < m)
│                   a[i + 3] (l. 26) : R5 : i + 3 < a.len prouvé (i + 4 <= a.len), aucune vérification
```

**Sur une variable locale et sur un résultat** (#677) :

```
fn find(n: { n > 0 }, a: slice<u64, n>, x: u64) -> r: { r < n } {
    ...                                // chaque return prouve r < n
}

@bounds(check)
fn hit(a: slice<u64>, x: u64) -> u64 {
    if (a.len < 1) {
        return 0
    }
    var k: u64 = find(a.len, a, x)     // k < a.len pour la suite
    return a[k] + a[find(a.len, a, x)] // aucune vérification
}

@bounds(check)
fn cursor(a: slice<u64>, n: { n < a.len }, steps: u64) -> u64 {
    var k: { k <= n } = 0              // chaque écriture le prouve
    ...
    t += a[k]                          // aucune vérification
    if (k < n) {
        k += 1                         // obligation k + 1 <= n : prouvée (k < n)
    }
```

- **`var k: { k <= n } = e`** (un `u64`, ou `var k: u32 { ... }`) : la déclaration et chaque
  écriture (`k = e`, `k += e`) sont des obligations, `k` remplacé par la nouvelle valeur ;
  entre deux écritures, le raffinement est un fait. Les autres noms sont des paramètres
  entiers (jamais réécrits) ou des `a.len`. Refusés : `&k`, `k` dans une affectation
  multiple, l'`init` ou le pas d'un `for` (« écris-la dans le corps de la boucle »), `k`
  variable de boucle.
- **`-> r: { r < a.len }`** (un `u64`, ou `-> r: u32 { ... }`) : chaque `return e` prouve
  le raffinement avec `e` à la place de `r`. Chez l'appelant, `var x: u64 = find(...)` (ou
  `x = find(...)`) donne le fait, les arguments à la place des paramètres, tant que ni `x`
  ni ces arguments ne s'écrivent ; un appel au milieu d'une expression (`a[find(...)]`,
  un argument) aussi. Un argument qui n'est pas un atome ne donne pas de fait. Refusé sur
  un `extern` ou une méthode d'interface : il n'y a pas de `return` à prouver.

Non prouvée, l'obligation d'une écriture ou d'un `return` suit la même règle que celle d'un
appel : une erreur, ou sous `bounds(check)` un test avant (« testée avant l'écriture »,
« testée avant le return »).

**La décision** est l'élimination de Fourier-Motzkin sur des contraintes linéaires entières :
complète sur les rationnels, donc sûre sur les entiers, rapide sur les quelques variables
d'une obligation. Quand elle ne décide pas (un fait ou le but n'est pas linéaire,
`i * w + j < a.len`, ou plus de 400 contraintes), **un solveur SMT** prend le relais (#677) :
z3, sur les entiers, borné en étapes (`rlimit`, pas en secondes : la même réponse quelle que
soit la charge de la machine). « Inconnu » reste non prouvé, jamais prouvé à tort. Le rapport
dit « prouvé par le SMT ». Chaque réponse est gardée dans un cache avec la version de z3 qui
l'a donnée (`$CPU_LANG_CACHE/refine.json`, sinon `~/.cache/cpu-lang/refine.json`) : une
compilation suivante la relit sans redemander. Sans z3 (dépendance optionnelle :
`uv sync --extra preuve`), une réponse du cache compte encore ; une question qu'il n'a pas
reste non prouvée.

```
@bounds(check)
fn cell(a: slice<u64>, h: u64, w: u64 { h * w <= a.len }, i: { i < h }, j: { j < w }) -> u64 {
    return a[i * w + j]   // R5 : i * w + j < a.len prouvé par le SMT, aucune vérification
}
```

**Ce qu'un fait veut dire.** Un test du programme compare deux valeurs de la machine : seul un
test entre deux atomes (une variable d'un type non signé, une longueur, une constante) est un
fait sur les entiers. `if (k + 1 < x.len)` ne dit rien, `k + 1` peut déborder. Un but sur une
expression (`a[i + 1]`, un argument `k - 1`) est prouvé sur les entiers avec sa valeur ≥ 0 :
`+ - *` sont exacts modulo 2^64, donc `0 <= e < n` veut dire que la machine calcule `e`
lui-même. Le côté du but qui borne l'autre par au-dessus (`n` dans `e < n`, `e` dans `e >= 1`),
s'il est une expression, est aussi prouvé `<= 2^64 - 1` (#677) : `g(i + 1)` pour
`j: { j >= 1 }` n'est pas prouvé, `i = 2^64 - 1` donne 0. Un raffinement est un tel but à chaque appel, donc un fait sur les entiers dans la
fonction.

Refusés, avec un message : écrire un paramètre dont dépend un raffinement ou une longueur ;
une fonction raffinée prise par son adresse (ses appels indirects ne seraient pas prouvés) ;
le résultat raffiné d'un `extern` sans `@trusted` (voir « Contrats des appels externes ») ;
une obligation non prouvée dans la
condition d'une boucle (le test avant l'appel ne la couvrirait qu'une fois) ou dont un côté
est une expression (le test pourrait déborder : range l'argument dans une variable), sauf
`k + n <= m` (atomes), testé `n <= m` puis `k <= m - n`, sans débordement (#696).

### Opérations brutes sur pointeur : `unsafe { }`, `@unsafe`, `@safety(ptr)`

Un `ptr<T>` ne porte pas de longueur : `bounds(check)`, les raffinements et `index<lo..hi>` ne
voient que les tranches. Trois opérations atteignent une mémoire dont le compilateur ne sait
rien (#696, étape 1) :

- `p[i]` sur un `ptr<T>`, champ compris (`p[i].x`) ; `p[0]`, la valeur pointée, n'est pas
  compté : il est aussi sûr que `p` ;
- `&p[k]`, une adresse à n'importe quelle distance de `p` ;
- `ptr<T>(e)` à partir d'un nombre (`ptr<u64>(u64(p) + 8 * i)`) ; `ptr<T>(0)`, le pointeur nul,
  n'est pas compté ;
- `ptr<U>(p)`, `p` un `ptr<T>`, `U` plus grand que `T` (ou de taille inconnue) : `q[0]` lit
  au-delà de ce que `p` désigne (`ptr<u64>(p)`, `p: ptr<u8>`). Vers une taille égale
  (`ptr<i32>(f)`, `f: ptr<f32>`) ou plus petite (`ptr<u8>(w)`), les mêmes octets ou moins :
  pas compté (#696).

`unsafe { ... }` dit qu'elles sont écrites exprès dans le bloc, `@unsafe` devant `fn` dans
toute la fonction. Le code ne change pas : les instructions du bloc restent où elles sont, sans
même une étiquette ; une variable déclarée dedans vaut, comme ailleurs, pour toute la fonction.
`cpu-lang check` liste, pour chaque fonction du
fichier, ses blocs `unsafe` et ses opérations brutes avec leurs lignes, puis le compte de
celles des fonctions importées : la surface à auditer.

```
@safety(ptr)

fn total(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        unsafe {
            s += p[i]       // écrit exprès : pas d'avertissement
        }
    }
    return s
}
```

```
$ cpu-lang check examples/unsafe.cl
  total, pointeurs : 1 bloc unsafe (l. 34-36) ; 1 opération brute dans unsafe
  at, pointeurs : @unsafe ; 1 opération brute dans unsafe
```

Une seule instruction tient aussi sur sa ligne, quelle qu'elle soit : `unsafe { p[i] = 0 }`,
`unsafe { var q: ptr<u8> = ptr<u8>(a) }` (la variable reste visible après, un bloc n'ouvre pas
de portée), `unsafe { munmap(ptr<u8>(a), n) }`, `unsafe { return tail f(&p[k]) }`,
`unsafe { s = sum(i in 0..n) p[i] }`, `@copy` puis `unsafe { p[i] = x }`. Dans une expression,
`unsafe { e }` : `while (unsafe { s[n] } != 0)`. Aucune ligne ne bouge : toute la std est ainsi
sous `@safety(ptr)` (étape 3) sans décaler les numéros de ligne cités dans l'assembleur et les
messages.

**Un pointeur d'origine connue n'est pas brut** (#696, étape 2). Avec `var p: ptr<T> = &a[k]`
(ou `&a.ptr[k]`, ou `a.ptr`), `a` une tranche de `T`, et `p`, `a` et les noms de `k` jamais
réécrits ensuite, `p[i]` est `a[k + i]`, `p[lo..hi]` est `a[k + lo..k + hi]` et `slice(p, n)`
est `a[k..k + n]`. `a.ptr[i]` est `a[i]`, et `slice(&a.ptr[k], n)` s'écrit aussi en place. Sous
`bounds(check)`, ils sont réécrits ainsi et vérifiés comme les accès de `a` : prouvés, sinon
testés. Ailleurs, le code reste tel qu'il est écrit, comme les accès d'une tranche. En
revanche, `slice(p, n)` et `p[lo..hi]` sur un pointeur d'origine inconnue sont des opérations
brutes : la longueur qu'ils donnent est crue sur parole.

```
@bounds(check)
fn from(a: slice<u64>, k: u64, i: u64) -> u64 {
    var p: ptr<u64> = &a[k]
    return p[i]             // a[k + i] : k + i < a.len testé
}
```

**Un bloc alloué connaît sa taille** (#696). Un résultat pointeur raffiné,
`-> r: ptr<T> { r.len == n }`, dit que le pointeur rendu tient `n` éléments. Cela ne se prouve
pas : il n'est admis que sous `@trusted("raison")`, et `n` est un paramètre entier ou une
longueur. `std.alloc` le dit d'`alloc_or_exit`. Chez l'appelant, `var p: ptr<T> =
alloc_or_exit(T, h, n)` donne à `p` l'origine `p.block = slice(p, n)`, déclarée après `p` sous
`bounds(check)`. `p[i]`, `slice(&p[k], m)` et `p[lo..hi]` y sont alors prouvés ou testés contre
`n`. Une tranche locale faite par `slice(p, n)` ou `a[lo..hi]`, jamais réécrite, donne aussi le
fait `s.len == n` (ou `hi - lo`).

```
@bounds(check)
fn window(h: ptr<Heap>, n: u64, k: u64, m: u64) -> u64 {
    var p: ptr<u64> = alloc_or_exit(u64, h, n)
    for (var i: u64 = 0; i < n; i += 1) {
        p[i] = i            // p.block[i] : i < n prouvé, aucune vérification
    }
    var w: slice<u64> = slice(&p[k], m)   // k + m <= n testé, k <= k + m testé
    ...
}
```

**Un paramètre pointeur de longueur connue** (#696, étape 3) : `p: ptr<T> { p.len >= n }`,
`n` un paramètre entier non signé (ou une expression de paramètres) jamais réécrit.

- **Dans la fonction**, `p` vient de la tranche `p.block = slice(p, n)`. `p[i]`, `&p[k]` et
  `slice(&p[k], m)` sont des accès à cette tranche : prouvés ou testés sous `bounds(check)`.
  Ailleurs, ils ne sont ni prouvés ni testés, comme `a[i]` sur une tranche sous `bounds(off)`,
  mais ils ne sont plus des opérations brutes.
- **Chez l'appelant**, l'argument doit venir d'une tranche : `&a[k]`, `a.ptr`, un pointeur
  d'origine connue, un bloc de taille connue, ou un autre paramètre sous contrat. L'obligation
  `k + n <= a.len` est alors prouvée par les faits, sinon testée avant l'appel sous
  `bounds(check)`. Hors de `bounds(check)`, une obligation non prouvée n'est pas testée.
- **Un pointeur d'origine inconnue** fait de l'appel une opération brute : rien ne prouve
  `p.len >= n`, il s'écrit dans `unsafe`.

```
@bounds(check)
fn total(p: ptr<u64> { p.len >= n }, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]                       // i < p.block.len prouvé : aucune vérification
    }
    return s
}

@bounds(check)
fn from(a: slice<u64>, k: u64) -> u64 {
    if (k <= a.len) {
        return total(&a[k], a.len - k)  // k + (a.len - k) <= a.len prouvé
    }
    return 0
}
```

Seule la forme `p.len >= n` (ou `n <= p.len`) est acceptée. `std.mem` l'écrit sur `compare` et
`find`.

**`cpu-lang check --prove FICHIER`** compile chaque fonction du fichier sous `bounds(check)`, sans
changer le code produit. Il compte, fonction par fonction :
- les accès prouvés (règle, faits) ;
- ceux qui demanderaient un test à l'exécution, avec la raison ;
- les opérations brutes restantes.

Une fonction que `bounds(check)` refuse (un `a[i]` dans la condition d'une boucle, où aucun test
ne tient) est mise à part, avec sa raison. La dernière ligne totalise :
`prouvés : 129 sur 190 (67 %) ; testés : 61 ; opérations brutes : 1241`. C'est la mesure de ce que
la std prouve vraiment.

**Contrats des appels externes** (#696). Le code d'un `extern` est hors du programme : on écrit
son contrat une fois. Ses **préconditions** (paramètres raffinés, `slice<T, n>`) sont prouvées
chez l'appelant, comme pour toute fonction. Ses **postconditions** (résultat raffiné) sont
admises sous `@trusted("raison")` devant `extern fn`. Il peut s'agir d'un entier borné, que
l'appelant reçoit comme un fait, ou d'un pointeur de taille connue.

```
@trusted("read(2) rend au plus n")
extern fn c_read(fd: i32, buf: ptr<u8>, n: u64) -> r: u64 { r <= n }

extern fn c_get(a: slice<f32>, i: { i < a.len }) -> f32   // chaque appel prouve i < a.len

@bounds(check)
fn last(a: slice<u8>, buf: ptr<u8>) -> u8 {
    var got: u64 = c_read(0, buf, a.len)
    if (got > 0) {
        return a[got - 1]   // got - 1 < a.len prouvé (got <= a.len, got > 0)
    }
    return 0
}
```

mmap(2) a son enveloppe dans `std.alloc` : `map_or_exit(n) -> r: ptr<u8> { r.len == n }`, sous
`@trusted`. L'erreur (`-errno`) est testée à l'exécution (l'arrêt, code 12), et `unmap(p, n)` rend la
projection.
Le contrat ne couvre pas `MAP_FIXED` (qui peut écraser une autre projection), une projection
de fichier (un `SIGBUS` si le fichier est tronqué) ni `MAP_SHARED` (les autres processus sont
hors du modèle) : ces cas restent des appels à `sys_mmap`, à écrire dans `unsafe`.

**`@unsafe` est contagieux** : un appel à une fonction `@unsafe` est lui aussi une opération
brute, que son appelant écrit dans `unsafe` (ou il est `@unsafe` lui-même). **`@trusted("raison")`**
devant `fn` admet les opérations brutes de la fonction pour la raison écrite, que `check` montre
(`@trusted (« n est le nombre d'éléments de p ») ; 1 opération brute admise`). Ses appelants
n'ont rien à écrire. C'est le dernier recours, quand ni une tranche ni une preuve ne suffisent.
Une raison vide est refusée.

`@safety(ptr)` en tête d'un fichier fait de chaque opération brute hors de `unsafe` un
avertissement. C'est à la demande pour l'instant : 52 exemples sur 70 et 40 modules de la std
en ont. Ils passent dans des blocs `unsafe` un fichier à la fois, puis l'avertissement
deviendra la règle, puis une erreur. Un test n'est pas vérifié : il manipule la mémoire exprès.
La suite (étape 3) passera la std et les exemples dans des blocs `unsafe`, puis fera de
l'avertissement la règle.

### Types distincts : `type Meters = distinct f64`

Un type distinct a les bits et les instructions de sa base, et un nom à lui : **il ne se mélange
jamais implicitement**, ni avec sa base, ni avec un autre type distinct. Aucun coût : le même
assembleur qu'avec `f64`.

```
type Meters = distinct f64
type Feet = distinct f64

fn total(a: ptr<Meters>, n: u64) -> Meters {
    var s: Meters = 0.0                 // un littéral prend le type qu'il rencontre
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

fn to_feet(m: Meters) -> Feet {
    return Feet(f64(m) * 3.28084)       // Meters -> f64 -> Feet : écrit, sans instruction
}
```

Partout où deux types se rencontrent, ils sont les mêmes, ou la conversion s'écrit : les deux
côtés d'un opérateur (sauf le nombre d'un décalage), d'une comparaison, `x = e`, `x += e`,
`var x: T = e`, `return e`, un argument face à son paramètre, dans les structs (`p[i].len`) et
par les pointeurs (`ptr<Meters>`). L'erreur dit quoi écrire :
``f : `m + x` mélange Meters et f64 : écris la conversion, Meters(x), ou f64(m)``.

- `Meters(x)` fait d'un `f64` un `Meters`, `f64(m)` l'inverse : aucune instruction.
- Entre deux types distincts, le chemin passe par la base, écrit : `Meters(f64(ft))`.
- Une autre conversion (`u64(m)`, `f32(m)`) est la conversion ordinaire depuis la base.
- La base est un entier ou un flottant (`u8`..`i64`, `f32`, `f64`) ; un type importé reste le
  même type (`import units`).

### Aiguillage : `match`

```
match (op) {
    0 => { acc += 1 }
    ADD, 2 => { acc = acc * 3 }       // plusieurs valeurs, ou une const
    else => { acc -= 1 }              // facultatif, en dernier
}
```

Un seul bras s'exécute, sans retombée dans le suivant ; `break` / `continue` visent la boucle
qui contient le `match`. Les valeurs sont des constantes entières. Le choix de la compilation est
annoncé dans l'assembleur :

- **valeurs denses** (au moins 4, l'étendue au plus le double de leur nombre) : une table de
  sauts comme gcc la construit, sans relocation, `cmp op, 5 ; ja else ; lea rcx, [rip + table] ;
  movsxd rdx, dword [rcx + op*4] ; add rcx, rdx ; jmp rcx`
  (`# 5: match (op)  [table de sauts : 6 entrées, 1 saut indirect]`). Les trous de la table vont
  au `else`, des valeurs négatives ou décalées sont ramenées à 0 (`add idx, 2`) ;
- **valeur masquée** (`match (x & 7)`, `goto (ins & 255) H`, un masque 2^n − 1) : la valeur
  est sous 2^n par construction, la table a donc 2^n entrées (les absentes vont au `else`) et
  ni `cmp` ni `ja` (`[… ; valeur masquée : sans borne]`), le dispatch de LuaJIT ;
- **valeurs dispersées** : `cmp op, 10 ; je …` pour chacune, puis `jmp else`
  (`[2 comparaison(s) : valeurs dispersées]`).

Le `jmp rcx` est un saut indirect : le prédicteur doit en deviner la **cible**, pas seulement
« pris ou non ». Le simulateur suit la vraie cible (l'interpréteur lit l'index dans le registre)
et la prédit avec un modèle de type ITTAGE (voir *Branchements*). Pour une mini VM qui lit un
opcode par itération : des opcodes aléatoires parmi 5 font 0,8 mauvaise prédiction par
itération (24 c/itér. sur Golden Cove), une séquence qui se répète (0, 1, 2, 3, 0…) est apprise
(2,8 c/itér.). Le rapport montre aussi le coût du test de bornes : un opcode hors table (le
`else`) est un `ja` pris, mal prédit à son tour.

### Entiers étroits, conversions, division

`examples/types.cl`. Une valeur entière est tenue étendue à 64 bits dans son registre : zéros
pour `u8`, `u16`, `u32`, `bool` ; signe pour `i8`, `i16`, `i32`. Chaque extension se voit :

- **lecture d'un tableau** : `a[i]` d'un `ptr<u8>` est un `movzx edx, byte [a + i]`, d'un
  `ptr<i32>` un `movsxd`. Un store écrit la largeur de l'élément (`mov byte [m], cl`).
- **calcul** : en `u32`, les registres 32 bits (`add eax, ecx`) suffisent, écrire `eax` met
  à zéro la moitié haute. `u8`, `u16` et les signés demandent un `movzx`/`movsx` après chaque
  calcul (un `i32` : `movsxd`). Un paramètre étroit est étendu à l'entrée : System V laisse
  ses bits hauts indéfinis (le test sur la machine les remplit exprès).
- **débordement lu ensuite : refusé** (#348). Avec `x: u8 = 200`, `(x + x) >> 1` vaut 72 si la
  somme est ramenée à 8 bits avant le décalage, 200 sinon. Il faut dire lequel : `u8(x + x) >> 1`,
  ou `u8((u64(x) + u64(x)) >> 1)`. La règle vaut pour `+ - * <<` dans un type de moins de 64 bits,
  quand `>>`, `/`, `%`, `min`, `max`, une comparaison ou une conversion plus large lit le résultat.
  Une expression rangée dans un type plus large y est calculée (`var y: u64 = x + x` : rien à dire),
  et ce qui est prouvé tenir passe (`((x & 15) + 1) >> 1`, `i < n && i + 1 < n`).
- **conversions** : élargir est gratuit (`u64(x)` d'un `u8` : aucune instruction), rétrécir
  s'écrit (`u8(x)` : `movzx`), et lire un entier plus large sans conversion est une erreur.
  `f32(i)` donne `vxorps` puis `vcvtsi2ss` : sans le `vxorps`, la conversion attendrait
  l'ancienne valeur du registre, dont elle garde les voies hautes. `i64(f)` : `vcvttss2si`,
  troncature comme en C. Un `u64` ≥ 2^63 converti en flottant est faux (conversion signée).
- **écrire un élément flottant** : `a[i] = f32(i) * x` est calculé au type de l'élément et
  écrit un seul élément (`vmovss [a + i*4]`) ; `d[i] = 0.5` lit la constante en f64. Seul un
  vecteur (`a[i] = v`, `v: f32x8`) écrit 8 éléments.
- **champs de bits** : `x & m` et `(x >> k) & m`, m = 2^n − 1, sans copier `x` : un octet,
  un mot, 32 bits sont un `movzx`/`mov r32` ; les bits 8 à 15 de rax..rdx, un
  `movzx ecx, ah` (le décodage de LuaJIT) ; un champ décalé, `rorx` (BMI2 : rotation vers un
  autre registre, sans drapeaux) puis `movzx`/`and`. Deux instructions au lieu de
  `mov, shr, and`. Sur aarch64, un seul `ubfx x9, x19, #k, #n` au lieu de `lsr, movz, and`.
- **booléens** : `ok = x < y` donne `xor eax, eax ; cmp ; setb al` (la mise à zéro avant le
  `cmp` évite un `movzx`) ; `if (ok)`, `&`, `|`, `^` entre booléens.
- **division entière** : `div` lit rdx:rax et écrit rax (quotient) et rdx (reste). L'allocateur
  laisse ces deux registres libres là où une division a lieu (un paramètre arrivé dans rdx en
  sort à l'entrée), et la division s'écrit seule (`q = a / b`, `r = a % b`). 32 bits ou moins :
  `div ecx` (12 cycles) plutôt que `div rcx` (15). Par une puissance de deux non signée :
  `shr`/`and`, comme un compilateur. Par une autre constante non signée, une multiplication
  par un nombre magique, comme gcc : `x / 10` devient `mov rax, 0xCCCCCCCCCCCCCCCD` /
  `mul x` / `shr rdx, 3` ; quand l'inverse demande 65 bits (7, 641…), la correction
  `((x - t) >> 1) + t` ; le reste, `x - q * d`.
  Signée, par une constante (#288) : `imul` par un nombre de 32 bits puis `sar` et le signe en moins
  (le quotient est tronqué vers 0, pas arrondi en bas) ; sur 64 bits, `mul` donne la moitié haute
  non signée, dont on ôte le nombre magique si `x` est négatif. Par 2^k, `sar` après avoir ajouté
  2^k − 1 à un `x` négatif. Le plus petit `i64` divisé par `-1` boucle ; `idiv` s'arrêtait (SIGFPE).
  aarch64 fait de même (#412) : `umulh` puis `lsr`, sans `udiv` ; pour 32 bits ou moins, un `mul`
  par un nombre de 32 bits quand il suffit, deux instructions de moins pour le construire. Le
  reste prend un `msub`. Signée : `smulh` (32 bits ou moins : `mul`), `asr`. Par une variable :
  `sdiv`, `udiv`.
- **le diviseur n'est pas pipeliné** : son uop occupe p0 plusieurs cycles (6 pour `div r32`,
  10 pour `div r64`, 4 pour `vdivss`, 5 pour `vdivps ymm`). `scale_div` divise chaque élément :
  4 c/itér. ; `scale_mul` multiplie par l'inverse calculé une fois : 1 c/itér. `digits`
  divise par 10 en boucle : 5 c/itér. (`mul` 4 + `shr` 1, chaîne portée par la boucle) ;
  `digits_in`, par une base reçue en paramètre : 15 c/itér., la latence de `div r64`.
  Ces coûts viennent de la table manuelle (les données uops.info extraites ne couvrent pas
  `div` ni les conversions), **vérifiée sur la machine** pour les divisions entières
  (`bench --method tsc`, petit dividende) :

  | cycles (latence / occupation) | Golden Cove | Gracemont |
  |---|---|---|
  | `div r32` / `div r64` | 12 / 6 · 15 / 10 | 16 / 9 · 16 / 9 |
  | `idiv r32` / `idiv r64` | 12 / 6 · 14 / 10 | 15 / 9 · 15 / 9 |

  Les chiffres d'Agner Fog repris au départ étaient justes sur Golden Cove sauf pour `idiv`
  (13 et 18), et faux sur Gracemont, où 32 et 64 bits coûtent pareil : une boucle de `i % 3`
  y était simulée à 12 cycles par itération, mesurée à 9,0. Les 16 cas (débit, latence,
  signé ou non, 32 ou 64 bits, deux cœurs) sont maintenant à moins de 3 %. La latence
  réelle dépend des opérandes (un grand dividende coûte plus) : la table vaut pour des
  valeurs courantes.

### Instructions de bits et d'octets

Elles s'écrivent comme toute instruction, avec des variables pour opérandes
(`rorx r, x, 7`, `blsr x, x`, `vpminub m, va, vb`). Toutes ont leurs mesures uops.info sur les
deux cœurs, et l'interpréteur du simulateur les calcule : une boucle sur les bits à 1
(`while (x != 0) { blsr x, x ; k += 1 }`) fait autant d'itérations simulées que `x` a de bits.

| famille | instructions | à quoi bon (Golden Cove) |
|---|---|---|
| rotations | `rol`, `ror`, `rorx` | hachages ; `rorx` écrit ailleurs et ne touche pas aux drapeaux (p0/p6, 1 c) |
| décalages BMI2 | `shlx`, `shrx`, `sarx` | décalage par n'importe quel registre (pas seulement `cl`), sans drapeaux : pas de dépendance sur eux |
| champs de bits BMI1/2 | `andn`, `blsr`, `blsi`, `blsmsk`, `bzhi`, `pdep`, `pext` | `x & (x - 1)` en une instruction ; `pdep` / `pext` : 3 c sur p1 (les deux cœurs) |
| balayages | `lzcnt`, `bsf`, `bsr`, `bt` | `lzcnt` : log2 ; `bsf` / `bsr` gardent la destination si la source est nulle, donc la lisent (une dépendance de plus que `tzcnt` / `lzcnt`) |
| octets | `bswap`, `sbb` | ordre des octets (données big-endian), retenue |
| mémoire | `prefetcht0/1/2`, `prefetchnta`, `pause` | précharger sans rien écrire (sur aarch64 : `prfm pldl1keep, [p]`) ; `pause` dans une attente active |
| vecteurs d'octets | `vpcmpgtb`, `vpaddb`, `vpsubb`, `vpminub`, `vpmaxub`, `vpshufb`, `vpsadbw` | `vpminub` + `vpcmpeqb` : un octet nul ou un intervalle ; `vpshufb` : une table de 16 entrées par voie (p1/p5, 1 c ; 2 uops sur Gracemont) |
| octets de deux vecteurs | `vpalignr` ; `ext` (aarch64) | `vpalignr d, b, a, 15` : le dernier octet de `a` puis les 15 premiers de `b`, donc l'octet d'avant pour chaque position (p5, 1 c), par voie de 128 bits ; `ext d, a, b, 15` sur NEON (2 c), où l'ordre des sources est l'inverse |
| produit sans retenue | `vpclmulqdq` ; `pmull` (aarch64) | `xor` à la place de `+` ; par un facteur dont tous les bits valent 1, le bit k du résultat est le `xor` des bits 0 à k : un masque de guillemets devient un masque « dans la chaîne » (3 c sur p5, 4 c sur Gracemont, 2 c sur V0 du N2) |
| autres vecteurs | `vpandn`, `vandnps`, `vptest`, `vpcmpeqq`, `vpsll/srl d/q`, `vpsrad`, `vpblendvb`, `vblendvps/pd`, `vsqrtps/pd/ss/sd`, `vroundps/pd`, `vcvtdq2ps`, `vcvttps2dq`, `vinsertf128`, `vinserti128`, `vperm2f128`, `vpermps`, `vpermd` | `vptest` : 6 c de latence jusqu'aux drapeaux (10 sur Gracemont), plus lent qu'un `vpmovmskb` + `test` |

L'interpréteur calcule les opérations sur les octets (`vpaddb`, `vpsubb`, `vpminub`, `vpmaxub`,
`vpcmpgtb`, `vptest`, `vpshufb`, `vpalignr`, `vpclmulqdq`), la logique (`vpand`, `vpandn`, `vpor`,
`vpxor`), les décalages par une constante (`vpsrld`, `vpsllq`...) et les échanges de moitiés
(`vperm2f128`, `vinserti128`, `vextracti128`) ; un registre écrit par octets se relit par mots
de 64 bits, et l'inverse. Un test compare ces résultats à ceux du processeur, sur des registres
tirés au hasard. Les autres instructions vectorielles laissent leur résultat inconnu. Le produit
128 bits s'écrit `h = mulhi(a, b)` (ci-dessous) : `mul` écrit `rdx:rax` sans les nommer, le
langage le traite donc comme une division, qui réserve ces deux registres.

### Bits à 1 : `popcount(x)`

`popcount(x)` d'un entier de 32 ou 64 bits (`u32`, `u64`, `i32`, `i64`, une variable) : le
nombre de ses bits à 1. Sur x86-64, c'est une instruction, `popcnt rax, rdi` (`popcnt eax, edi`
sur 32 bits ; p1, 3 c sur Golden Cove). Le Neoverse N2 n'a pas de popcount scalaire (le `cnt`
des registres généraux arrive avec Armv8.9). Le compilateur passe donc par un registre
vecteur : `fmov d16, x9`, `cnt v16.8b, v16.8b` (les bits de chaque octet), `addv b16, v16.8b`
(les huit octets additionnés), `fmov w9, s16`. Coûts du N2 : ceux du modèle LLVM, pas encore
mesurés (`fmov` d'un registre général : M0, 3 c). Un entier plus étroit (`u8`) est refusé :
`popcount(u64(x))` l'écrit. L'interpréteur du simulateur calcule le résultat sur les deux
cibles : un branchement sur la parité de `popcount` est prédit comme sur la machine. Sur un
masque (`f32x8`), `popcount(m)` compte toujours les voies (voir `count`). Sur aarch64, un masque
(`f32x4`, `f64x2`) se compte par `addv` / `addp` (chaque voie vaut 0 ou -1), `fmov`, puis
`sub x, xzr, x` : pas de `movemask` sur NEON.

### Mathématiques : `std.math`

| fonction | précision | en voies |
|---|---|---|
| `exp(T, x)`, `exp_all(T, dst, a, n)` | au plus 1 ULP (f32 : mesuré sur les 2³² valeurs) | `f32x8` / `f64x4` (aarch64 : `f32x4` / `f64x2`) |
| `log(T, x)`, `log_all` | au plus 1 ULP (f32 : les 2³² valeurs) | idem |
| `sin(T, x)`, `cos(T, x)`, `sin_all`, `cos_all` | au plus 1 ULP sur tous les f64, grands arguments compris | f64 ; f32 un par un, calculé en f64 |
| `tanh(T, x)`, `tanh_all` | au plus 1 ULP | f64 ; f32 calculé en f64 |
| `exp_fast(T, x)`, `exp_fast_all` | au plus 3 ULP, x dans [-708, 709] ([-87, 88] en f32) ; NaN non défini | comme `exp` |

`T` est `f32` ou `f64`. Rien n'appelle la libm : un seul noyau générique par fonction, écrit sur
`V` (`f64`, `f64x4`, `f64x2`...) avec `fma`, `select` et `bitcast`.
- **exp** : `x = k ln 2 + r`. k sort des bits bas de `fma(x, 1/ln 2, 1,5·2⁵²)`. ln 2 est coupé en deux (Cody et Waite) et r garde son reste. Polynôme de Taylor de degré 13 (7 en f32). `1 + r` est ajouté sans perte (Fast2Sum), puis k est mis dans l'exposant par une addition entière.
- **log** : à la fdlibm, `x = 2^k m` avec m dans [√2/2, √2), s = f / (2 + f), puis la série d'atanh.
- **sin, cos** : `x = n π/2 + r`, r gardé en deux flottants.
  - Jusqu'à 2²⁰ : π/2 en trois parties, n·P2 retranché sans perte.
  - Au-delà : les bits de 2/π (Payne et Hanek, 4 mots de 64 bits), sur un chemin `@cold`.
  - n mod 4 choisit entre le sinus et le cosinus, et le signe, par les bits.
- **tanh** : Taylor sous 1/4 ; au-dessus, `1 - 2 / (e^2|x| + 1)` en deux flottants.

Les boucles `_all` testent un vecteur entier d'un coup. Exemple pour exp en f32 : `|x| > 87` ou
NaN, en deux comparaisons, un `|` de masques et `popcount`. Si une voie sort, le vecteur passe un
par un, sur un chemin `@cold`. Les voies ordinaires n'ont donc ni bornes, ni retouche des
sous-normaux, ni `select` des cas spéciaux. Les tests (`tests/test_math.py`) comparent chaque
résultat à la valeur exacte (`decimal`), un par un et en voies, sur les deux cibles.

Contre la glibc (cycles pour 4096 valeurs, Golden Cove ; `bench src/cpu_lang/lib/std/math.cl
--against`) : 3 à 6 fois moins que la boucle à -O2, un appel `exp` / `log` par valeur. Face à
-O3 -ffast-math, gcc appelle les versions vectorielles de libmvec (moins précises : jusqu'à
4 ULP). Rapports :
- `exp_fast` : 0,8 à 1 ;
- `log` : 1 à 1,1 ;
- `exp` : 1,3 à 1,6 ;
- `tanh` : 1,4 ;
- `sin`, `cos` : 2,4, qui calculent les deux polynômes pour chaque voie.

Gracemont reste à 2,5 à 4,5 fois libmvec : ses opérations 256 bits sont coupées en deux.

### Entiers : `std.int`

| fonction | rend | code |
|---|---|---|
| `checked_add(T, a, b)`, `checked_sub`, `checked_mul` | `Option<T>`, `None` si le résultat ne tient pas | l'opération, son flag, un test |
| `saturating_add(T, a, b)`, `_sub`, `_mul` | la borne de `T` la plus proche | l'opération, son flag, `cmov` / `csel` (aucun saut) |
| `wrapping_add(T, a, b)`, `_sub`, `_mul` | le résultat bouclé, même sous `overflow(check)` | l'opération |
| `clz(T, x)`, `ctz(T, x)` | zéros en tête, en queue ; la largeur de `T` si `x` est nul | `lzcnt`, `tzcnt` ; `clz`, `rbit` + `clz` |
| `rotl(T, x, k)`, `rotr(T, x, k)` | la rotation, `k` modulo la largeur | `k` littéral, 32 et 64 bits : `rorx`, `ror` |
| `bswap(T, x)` | les octets dans l'autre ordre | `bswap`, `rev` (puis un décalage sous 64 bits) |
| `bit_reverse(T, x)` | les bits dans l'autre ordre | `rbit` ; x86 : `bswap` et trois échanges par masques |

`T` est un entier de 8 à 64 bits, signé ou non. x86-64 n'a pas d'instruction pour `bit_reverse`.
Une rotation d'un compte variable, ou sur 8 et 16 bits, est faite de deux décalages. Sous
64 bits, `clz` et `ctz` ajoutent un bit juste après ceux de `x`, qui arrête le compte à zéro.

Le compilateur reconnaît la rotation écrite à la main, `(x << 7) | (x >> 57)`, pour un `u32` ou
un `u64`. Une fonction `@inline` appelée avec un compte littéral la donne aussi : ce littéral est
écrit dans les décalages de la copie. Écrits directement, `shl`, `shr`, `sar`, `rol` et `ror` de
x86 ne comptent que par une constante ou par `cl` : une autre variable est refusée.

Un `if (size_of(T) == 8)` est décidé à la compilation : chaque instance d'une fonction générique
ne garde que la branche de son type.

### Produit haut : `mulhi(a, b)`

`h = mulhi(a, b)` : les 64 bits hauts du produit 128 bits de deux `u64` (`mov rax, a` /
`mul b`, le résultat dans `rdx`). Comme `/` et `%`, il prend `rax` et `rdx` : seul sur sa
ligne, ou sorti d'abord d'une expression (`x = (mulhi(a, b) ^ (a * b)) + 1`). Il sert aux
hachages rapides (`std.hash`) : après `mul`, `rax` tient déjà la moitié basse, et un `a * b` qui
suit ne refait pas la multiplication. `n / 10` s'écrit maintenant tel quel, le compilateur fait lui-même
`mulhi(n, 0xCCCCCCCCCCCCCCCD) >> 3` (sans `div`) (uops.info, Golden Cove : 3 à
4 c de latence pour `mul r64`, 14 à 18 pour `div r64`, un par 10 cycles au mieux). L'interpréteur
du simulateur le calcule.

### Débordement : `add_overflow`, `sub_overflow`, `mul_overflow`

`examples/overflow.cl`. `+`, `-` et `*` bouclent modulo 2^n, comme la machine : aucun test
n'est ajouté là où on n'en demande pas. Le débordement se demande :
`var (r: i64, o: bool) = add_overflow(a, b)` rend le résultat (bouclé, le même que `a + b`) et
un `bool`, lu dans les flags que l'opération écrit de toute façon. Signé ou non selon le type
de `r` ; `a` et `b` sont des variables ou des constantes. Sur 8 et 16 bits, les flags de la
machine ne disent rien à cette largeur : l'opération est faite exactement sur 64 bits, ramenée
au type, et comparée (`cmp` + `setne`, `cset ne`).

Le `bool` lu aussitôt ne passe pas par un registre : `if (o)` ou `select(o, x, r)` juste après
prend le flag lui-même (`add` + `jc`, `adds` + `csel hs`), sans `setcc` ni second `cmp`. De même
pour `var neg: bool = b < 0` puis `select(neg, l, m)` : `cmp` + `cmovl`. Il faut que rien n'écrive
les flags entre les deux : sur x86, une addition suffit à garder le `bool`, sur aarch64 non
(`boolflags.py`). Lu une autre fois plus loin, le `bool` est fait aussi, mais le saut lit encore le
flag. Le débogueur ne montre pas un `bool` resté dans les flags. Ni une égalité entre flottants sur
x86 (un masque, `vcmpsd`), ni une instruction écrite à la main ne changent.

| | x86 | aarch64 |
|---|---|---|
| `add` / `sub`, signé | `add` + `seto` | `adds` + `cset vs` |
| `add`, non signé | `add` + `setc` (la retenue) | `adds` + `cset hs` |
| `sub`, non signé | `sub` + `setc` (l'emprunt) | `subs` + `cset lo` (pas de retenue) |
| `mul`, signé | `imul` + `seto` | `mul` + `smulh` + `asr` + `cmp` + `cset ne` (32 bits : `smull`) |
| `mul`, non signé | `mul` (rdx:rax) + `setc` | `mul` + `umulh` + `cmp` + `cset ne` (32 bits : `umull`) |

Ce que les deux machines font différemment se voit : sur x86, toute opération écrit les
flags, le test coûte un `setcc` ; sur aarch64, `add` ne les écrit pas, il faut `adds`, et
aucune multiplication n'en écrit : le débordement d'un produit se calcule (la moitié haute,
puis une comparaison). Le `bool` est mis à zéro avant l'opération (`xor`) quand son registre
le permet : `setc dl` seul écrirait 8 bits et garderait une dépendance sur l'ancien `rdx`.
Un `mul` non signé prend `rax` et `rdx`, comme une division. L'interpréteur du simulateur
suit la retenue et le débordement (CF, OF ; C, V) : le branchement sur `o` est calculé, pas
deviné (`count_overflows` voit le débordement au 41ᵉ tour, 3^41 > 2^64).

**Vérifier partout : `@overflow(check)`.** Sur une fonction (`@overflow(check)` avant `fn`)
ou un bloc (`overflow(check) { ... }`), chaque `+`, `-`, `*` entier est suivi d'un saut vers un
piège en fin de fonction : `add` + `jo` (signé), `add` + `jc` (non signé) ; `adds` + `b.vs` /
`b.hs` / `b.lo` sur aarch64. Le piège est `ud2` (SIGILL ; `brk`, SIGTRAP, sur aarch64), et
`cpu-lang test` l'annonce : `signal 4 (débordement, overflow(check) : ud2)`.
`overflow(wrap) { }` revient au bouclage à l'intérieur. Les adresses ne sont pas vérifiées, ni
les boucles `for … unroll` et `@vectorize while`, ni l'indice d'une réduction (`i.last = n - 16`
boucle exprès, gardé par `n >= 16`). Une `sum` d'entiers l'est : elle rend le total exact, ou
s'arrête.

- Éléments de 32 bits au plus, lus tels quels (`a[i]`) : ajoutés sur 64 bits, en vecteurs pour
  `u32` / `i32`, puis un seul test que le total tient dans le type du résultat, quel que soit
  l'ordre (hypothèse : moins de 2³¹ éléments). Aucun test si le type le garantit (`u32` dans un
  `u64`). `u8` et `u16` sont donc acceptés ici.
- Éléments de 64 bits, ou une expression (`a[i] * b[i]`) : dans des registres généraux, chaque
  opération suivie de son saut. Avec des signes mélangés, une somme partielle peut s'arrêter
  alors que le total tiendrait.

Simulé, U = 4, cycles par élément (sans vérifier → en vérifiant) : `u32` 0,05 → 0,17 sur Golden
Cove, 0,12 → 0,33 sur Gracemont, 0,15 → 0,25 sur Neoverse N2 ; `u64` 0,10 → 0,63, 0,25 → 0,63
et 0,30 → 1,05. Hors d'une `sum`, un `u8`/`u16` (calculé en 32 bits, sans flag à sa largeur) est refusé.
Un produit non signé ne laisse pas de flag utile à `imul`, il se vérifie autrement :

- par une constante c : une borne testée avant, `cmp a, max / c` + `ja` (un uop fusionné), puis
  `imul` ;
- `u32 * u32` : le produit 64 bits exact (`imul rax, rsi`), sa moitié haute doit être nulle
  (`shr` + `jne`) ;
- `u64 * u64` : `mul` (rdx:rax) + `jc`, comme une division : seul sur sa ligne, ou sorti d'abord
  de l'expression (`c | a * b` devient `t = a * b`, puis `c | t`) ;
- aarch64 : `umulh` (ou `lsr #32` du produit) puis `cbnz` vers le piège, une instruction.

Le saut n'est jamais pris, toujours prédit, mais il coûte, et la mesure le montre
(`examples/overflow.cl`, `bench --method tsc`) :

| c/itér. (2 additions vérifiées, 5 non) | simulé | Golden Cove | Gracemont |
|---|---|---|---|
| signé : `add` + `jo` | 2,00 / 2,20 | 2,04 | 2,39 |
| non signé : `add` + `jc` | 1,50 / 2,20 | 1,59 | 2,39 |
| 4 additions vérifiées par tour (signé ou non) | 3,00 | 2,98 | 3,59 |

Golden Cove fusionne `add` + `jc` en un uop, pas `add` + `jo` (manuel d'optimisation
d'Intel : `add`, `sub`, `cmp` ne fusionnent pas avec `jo`, `js`, `jp` ; `inc`, `dec` pas non plus
avec les sauts sur la retenue). Le simulateur fusionnait tout : la règle est corrigée et
mesurée. Gracemont ne fusionne rien, signé et non signé y coûtent pareil. Et quand chaque
opération est vérifiée, le goulot devient les sauts : deux par cycle (p0, p6 ; jmp0, jmp1),
quelle que soit la fusion. (L'écart de Gracemont, +0,5 c, est déjà celui de la boucle sans
vérification : 1,99 mesuré contre 1,50, la limite connue des petites boucles.)

**Tout le fichier : `--overflow-check`.** `cpu-lang sim`, `asm`, `build`, `test`, `bench`,
`check` acceptent `--overflow-check` : chaque fonction du fichier est compilée comme si elle
portait `@overflow(check)` (les fonctions importées gardent leur mode ; `@overflow(wrap)` et
`overflow(wrap) { }` bouclent toujours). Le même source, dans les deux modes, se compare :

```
cpu-lang sim examples/types.cl -f mean                    # 1,00 c/itér.
cpu-lang sim examples/types.cl -f mean --overflow-check   # 1,50 : add i, 1 + jc, un saut de plus
```

Sur les 97 boucles des exemples (Golden Cove, simulé) : 65 ne changent pas (flottants, vecteurs,
boucles déclaratives) ; une petite boucle entière coûte typiquement 1,5× (le compteur vérifié :
deux sauts par tour, dont un seul pris) ; `digits` 1,38× (`n / 10` reste un `mul` non vérifié,
c'est le compilateur qui le fait). Les tests des exemples passent avec l'option, une fois dit
ce qui boucle exprès : `regvm` émule une machine 64 bits, ses `add`, `sub`, `mul` et ses
décalages négatifs s'écrivent `overflow(wrap) { regs[a] = regs[b] + regs[c] }`, ce qui ne change
rien au code par défaut. Un effet de plus, dans le modèle : un saut de plus par tour double
l'historique dont le prédicteur a besoin pour voir la sortie d'une boucle courte (16 tours :
32 bits au lieu de 16), une table plus longue apprend moins vite, et la boucle de mise à zéro
de `histogram_max` est simulée à 3,4 c/itér. contre 1,0 sur une fenêtre courte.

### Opérations atomiques : `atomic_add`, `cas`, `fence`

Un élément de la mémoire lu, modifié et écrit d'un seul geste, que les autres cœurs voient en
entier ou pas du tout. Chaque opération est seule sur sa ligne, comme une division :

| source | x86 | aarch64 (LSE) |
|---|---|---|
| `atomic_add(c[i], v)` | `lock add [m], v` | `ldaddal v, xzr, [m]` |
| `old = atomic_add(c[i], v)` | `lock xadd [m], r` (r : l'ancienne valeur) | `ldaddal v, old, [m]` |
| `ok = cas(c[i], attendu, neuf)` | `lock cmpxchg [m], r` (attendu dans rax) + `sete` | `casal` + `cmp` + `cset` |
| `old = atomic_swap(c[i], v)` (#196) | `xchg [m], r` (verrouillé sans préfixe ; r : l'ancienne valeur) | `swpal v, old, [m]` |
| `fence()` | `mfence` | `dmb ish` |
| `fence(acquire)` (#197) | rien (x86 garde l'ordre des loads) | `dmb ishld` |
| `fence(release)` (#197) | rien (x86 garde l'ordre des stores) | `dmb ish` |

L'élément est un `u64` ou un `i64` ; les opérandes sont des variables ou des constantes. L'ordre
est le plus strict (seq_cst) : le `lock` de x86 est une barrière complète, `ldaddal` et `casal`
ont acquire + release. `cas` ne prend que rax : une variable vivante autour garde rdx.

**Le prix, sur un seul cœur**, sans personne d'autre sur la ligne (mesuré sur un i7-1260P,
`cpu-lang bench examples/atomics.cl`) :

| boucle | Golden Cove simulé / mesuré | Gracemont simulé / mesuré |
|---|---|---|
| `count_shared` : `atomic_add(c[0], 1)` par tour | 18 / 17,9 | 18 / 17,9 |
| `two_counters` : deux cellules indépendantes | 36 / 35,7 | 36 / 35,9 |
| `tickets` : `last = atomic_add(c[0], 1)` | 18 / 17,9 | 18 / 19,4 |
| `publish` : `c[i] = i` puis `fence()` | 45 / 45,1 | 24 / 24,2 |
| `count_batched` : compté dans un registre, publié à la fin | 1 / 0,6 | 1 / 1,1 |

Une opération verrouillée attend que tout ce qui la précède soit retiré et que les stores
soient écrits dans le L1 (le store buffer vidé : 6 cycles après le retrait sur le P-core, 8 sur
l'E-core), et aucune autre ne commence avant qu'elle ait fini : 18 cycles pour un `lock add`,
19 pour `lock cmpxchg`, 39 pour `mfence` sur le P-core mais 16 sur l'E-core. Deux cellules sans
lien ne vont donc pas plus vite qu'une. Les loads d'autres cellules continuent pendant ce temps
(8 loads à côté d'un `lock add` : toujours 18 cycles). Le simulateur le dit dans une borne à part :

```
borne atomiques       36.00  2 × lock add : l'un après l'autre, après tout ce qui précède ◀ goulot
```

et `@expect(bottleneck == atomiques)` en fait un contrat. Un load de la cellule qu'une
opération verrouillée vient d'écrire ne la reçoit pas du store buffer : il attend qu'elle soit
écrite, 17 cycles de plus sur le P-core, presque rien sur l'E-core. Une boucle `cas` + retry
seule : 33 mesurés, 34 simulés (P) ; 22 et 19 (E). Ce que le modèle ne voit pas encore : du
travail entier indépendant ne se superpose qu'en partie à une opération verrouillée (40 `add`
à côté d'un `lock add` : 25 cycles mesurés, 18 simulés).

Sur le Neoverse N2 (mesuré par le job arm64 de la CI) : `ldaddal` sur une cellule 13 cycles par
tour (12,97), le ticket 12,98, une écriture puis `dmb ish` 11,98 ; le simulateur donne 13, 13
et 12. Deux cellules : 19,96 mesurés, 26 simulés : le N2 superpose en partie des atomiques sur
des lignes différentes, ce que le modèle (une à la fois) ne fait pas encore.

**Plusieurs cœurs sur une ligne.** `@data(threads = 4)` fait exécuter la boucle par 4 cœurs au
même rythme (`c.stride = k` : le cœur t sur `c + t*k` octets ; sans stride, la même cellule).
Une opération verrouillée prend d'abord la ligne au cœur qui l'a écrite, puis s'exécute, et les
cœurs passent l'un après l'autre : chacun attend N × (opération + transfert de la ligne).
Le transfert vaut ≈33 cycles entre P-cores et ≈25 entre E-cores d'une grappe, déduits de la
mesure. `contended_per_iter` compte ces opérations disputées, la borne « atomiques » les
facture, et un conseil propose le remède. `cpu-lang bench` lance vraiment les 4 threads, un par
cœur, avec une barrière active avant chaque appel, et mesure le cœur 0 :

| `examples/atomics.cl`, 4 cœurs | P-cores simulé / mesuré | E-cores simulé / mesuré |
|---|---|---|
| `shared_by_4` : une cellule pour tous | 204 / 187 à 199 | 172 / 164 à 180 |
| `same_line_4` : une cellule chacun, 8 o d'écart | 204 / 133 à 249 | 172 / 154 à 172 |
| `own_line_4` : une ligne chacun (64 o) | 18 / 18,0 | 18 / 18,0 |
| `cas_by_4` : lire, ajouter, `cas`, recommencer | 391 / 285 à 655 | 359 / 323 à 367 |

Sur le Neoverse N2 (job arm64 de la CI, 4 cœurs) : `shared_by_4` 90 cycles mesurés,
`same_line_4` 97, `own_line_4` 13,0, `cas_by_4` 293. La ligne y voyage en ≈10 cycles,
d'où 92 simulés pour une cellule partagée.

Les fourchettes viennent de plusieurs séries, avec ou sans autres programmes en marche. Le
matériel lui-même n'est pas régulier : un cœur garde parfois la ligne pour quelques opérations
de suite (à 2 cœurs sur une cellule : 72 à 107 mesurés, 102 simulés). Le faux partage coûte ici
autant que le vrai : 8 octets d'écart ne protègent de rien, une ligne chacun rend les 18 cycles
d'un cœur seul.

**Un `cas` disputé.** La boucle `old = c[0]` puis `cas` fait venir la ligne deux fois : une copie
partagée pour le load, puis la ligne entière pour le `cas`. Un `cas` dont un autre cœur a changé
la cellule entre-temps échoue et recommence. Le simulateur compte N × (opération + 2 transferts)
× (1 + p × (N − 1)) essais, p ajusté sur la mesure : 0,05 sur les P-cores, 0,1 sur les E-cores,
0,4 sur le N2. À 2 P-cores 178 simulés (161 à 194 mesurés), à 4 391 (285 à 655 : le matériel
varie du simple au double d'une série à l'autre), à 2 E-cores 152 (150 à 165), à 4 359 (323 à
367). Sur le N2, à 4 cœurs, 290 simulés pour 293 mesurés par la CI (un seul point).


**Contrats à plusieurs cœurs.** Le même modèle de cohérence donne trois contrats :

- `races_per_iter` : les accès de la boucle qui touchent des octets qu'un autre cœur touche
  aussi, l'un des deux par un store simple. Deux atomiques ne font pas de course, ni des loads
  seuls, ni un load simple de la cellule qu'un `cas` écrit. `@expect(races_per_iter == 0)` en
  fait un contrat, et le conseil nomme l'instruction et sa ligne. Dans `racy_by_4`,
  `c[0] += 1` à 4 cœurs fait 1 course par tour (2 sur aarch64 : `ldr` et `str`). La même
  boucle avec `atomic_add` (`shared_by_4`) n'en fait aucune. La version fautive est aussi la
  plus rapide : 1,4 cycle mesuré contre 194, chaque cœur relit sa propre valeur dans son store
  buffer, et des incréments se perdent.
- `atomics_per_iter` : les opérations atomiques exécutées par tour (`lock add`, `ldaddal`,
  `cas`...), sans `@data`. `@expect(atomics_per_iter <= 0.01)` dit que le compteur est tenu en
  registre et publié une fois (`count_batched`).
- `rc_ops_per_iter` : les opérations sur le compteur d'un `rc<T>` exécutées par tour (`rc_inc`,
  `rc_dec` : ce que Perceus n'a pas retiré, #99).
- `@expect(own_lines)` : chaque cœur n'écrit que des lignes à lui. C'est décidé **à la
  compilation**, par `@data` seul : un tampon écrit a un `x.stride` multiple de 64, un
  `x.offset` multiple de 64, et chaque élément écrit (`c[3]`, `c[0].champ`) tient dans le pas
  d'un cœur. Un indice variable est refusé, car sa portée n'est pas connue à la compilation.
  `false_sharing_per_iter` et `sharing_per_iter` le mesurent alors en simulation, après coup.
  Le contrat statique ne coûte aucune simulation et vaut pour toutes les données, la métrique
  vaut pour les données simulées.

```
erreur: @expect(own_lines) : 'c[0]' : faux partage, c.stride = 8 n'est pas un multiple de 64 :
les cœurs t et t + 1 se partagent une ligne
```

La pile de chaque cœur est à lui : les spills et tableaux locaux ne comptent pas comme partagés.

**L'ordre mémoire : là où x86 et Arm diffèrent.** `atomic_load(c[i])` et `atomic_store(c[i], v)`
lisent et écrivent une cellule entière, vue d'un bloc par les autres cœurs. Un dernier argument
affaiblit l'ordre, qui est seq_cst par défaut : `atomic_store(c[i], v, release)`,
`atomic_load(c[i], acquire)`, `atomic_add(c[i], 1, relaxed)`, `cas(c[i], e, n, acquire)`.

| source | x86 (TSO) | aarch64 |
|---|---|---|
| `atomic_load`, relaxed / consume / acquire / seq_cst | `mov` (tous) | `ldr` / `ldr` / `ldapr` / `ldar` |
| `atomic_store`, relaxed / release / seq_cst | `mov` / `mov` / `lock xchg` | `str` / `stlr` / `stlr` |
| `atomic_add`, relaxed / acquire / release / seq_cst | `lock add` (tous) | `ldadd` / `ldadda` / `ldaddl` / `ldaddal` |
| `cas`, idem | `lock cmpxchg` (tous) | `cas` / `casa` / `casl` / `casal` |
| `atomic_swap`, idem | `xchg` (tous) | `swp` / `swpa` / `swpl` / `swpal` |

Sur x86, chaque store garde son ordre et chaque load acquiert : release et acquire sont un `mov`
simple. `publish_release` et la même boucle avec un store simple ont le même code, et la même
mesure (3,32 et 3,33 cycles sur le P-core). Seul un store seq_cst a besoin d'un verrou, pour
qu'un load qui le suit ne passe pas devant : `lock xchg`, 17 cycles seul, 22,4 après un store
simple sur le P-core (le store n'est écrit qu'une fois le `lock xchg` fini, 23 simulés), 19,4 sur
l'E-core (superposé, 21 simulés). Un `fence()` coûte 45. Sur x86, `relaxed` ne fait rien gagner :
`count_relaxed` reste un `lock add` à 18 cycles. Sur aarch64 l'ordre se paie instruction par
instruction (`ldadd` n'a pas de barrière, `ldaddal` les deux). Le modèle du N2 ne facture pas encore
cette différence : `stlr`, `ldapr` et `ldar` y coûtent un accès simple, et les variantes LSE le prix
de `ldaddal`. Le job arm64 de la CI mesure `publish_release`, `publish_seq_cst`, `consume_acquire`
et `count_relaxed` pour le calibrer.

**`consume`** (#97) : `atomic_load(slot[0], consume)` est le `rcu_dereference` de Linux. C'est un
chargement simple (`mov`, `ldr`), et ce qui est lu à travers l'adresse chargée vient après lui :
la dépendance d'adresse suffit sur les deux processeurs. Cela ne vaut que pour ces lectures-là ;
une lecture qui ne passe pas par cette adresse n'est pas ordonnée.
- Le modèle de coût ne le compte pas comme une atomique : `atomics_per_iter` reste à 0, alors
  qu'un `acquire` y compte 1.
- La co-simulation des courses (#93) le prend comme une acquisition : ce que l'écrivain a écrit
  avant de publier (un `atomic_store` release) est vu.
- Helgrind et DRD (#92) le prennent aussi comme une acquisition.
- Aucune passe ne le replie ni ne le sort d'une boucle.
- Seul `atomic_load` le prend : un store ou un `atomic_add` avec `consume` est refusé.

`@expect(publishes(data before flag))` sur une boucle : un cœur qui voit l'écriture de `flag`
voit aussi celles de `data` qui la précèdent. C'est vérifié à la compilation, **pour la cible**.
Avec `flag[0] = i`, le contrat passe sur x86 (TSO) mais il est refusé sur aarch64 :

```
erreur: @expect(publishes(c before flag)) : flag écrit par un store simple ; sur aarch64 les
stores ne gardent pas leur ordre, un autre cœur peut voir flag avant c.
atomic_store(flag[i], v, release) (stlr) ou fence() avant
```

Un store release ou seq_cst, un atomique release (`ldaddl`) ou un `fence()` entre les deux le
satisfont sur les deux cibles. Le store simple passe sur x86, mais `races_per_iter` le signale
quand un autre cœur lit `flag` : c'est une course dans le langage, même si le matériel la
tolère.

### Verrous : `lock(m[i]) { ... }`

`examples/locks.cl`. Une section critique : un seul cœur à la fois l'exécute.

```
lock(m[0]) {        prendre : cas(m[0], 0, 1, acquire) ; s'il échoue, attendre avec pause()
    c[0] += 1           qu'un load relaxed lise 0, puis réessayer (test and test-and-set : le
}                       cœur qui attend lit sa copie de la ligne, sans la prendre à chaque essai)
                    rendre : atomic_store(m[0], 0, release)
```

Sur x86 : `lock cmpxchg`, `pause`, `mov` ; sur aarch64 : `casa`, `yield`, `ldr`, `stlr`. La
section refuse un appel, une division, et tout ce qui sauterait la libération (`return`,
`goto`, un `break` hors d'une boucle de la section). Ses accès ne sont pas des courses : le
verrou les ordonne. `pause()` existe aussi seul : 165 cycles sur le P-core, 62 sur l'E-core
(mesurés), pendant lesquels rien ne démarre après lui.

Contrats : `held` (les cycles entre la prise et la libération, simulés ; une section courte se
fait pendant que le `cas` finit) et `lock_shared_lines` (les lignes qui portent à la fois un
verrou et des données de sa section).

**À plusieurs cœurs.** Avec un seul cœur en attente, le verrou coûte ce qu'un `cas` disputé
coûte. Au-delà, à chaque libération, les cœurs en attente se ruent sur le verrou, et les `cas`
perdants reprennent la ligne au gagnant. Le simulateur facture une prise N × (opération +
transfert) × (1 + h × (N−1)(N−2)/2), plus les sections des N − 1 autres. h est ajusté sur la
mesure : 0,6 sur les P-cores, 0,37 sur les E-cores, et une estimation de 0,5 sur le N2, que le job
arm64 de la CI mesure.

| `examples/locks.cl` | P-cores simulé / mesuré | E-cores simulé / mesuré |
|---|---|---|
| `alone` : un cœur | 25 / 28 | 24 / 24 à 25 |
| `by_2` : deux cœurs, un compteur protégé | 112 / 88 à 122 | 91 / 95 à 131 |
| `by_4` : quatre cœurs | 594 / 498 à 704 | 380 / 352 à 430 |
| `counted_apart` : chacun compte, une atomique à la fin | 1 / 0,7 | 1 / 1,1 |

Pour un `add`, quatre cœurs paient ainsi 600 cycles par prise. Le contrat `held` et le conseil le
disent, et le remède est de compter chacun de son côté. Le verrou et la donnée sur une même ligne
(`same_line`) se mesurent plus lents sur les P-cores (163 à 240 cycles, contre 128 à 152 pour une
autre ligne). Les séries sur les E-cores sont trop dispersées pour conclure. `lock_shared_lines`
le signale, sans coût simulé. Une donnée sur la ligne voisine (`apart`, `m[8]`) se mesure aussi
plus lente que dans un autre tampon (`by_2`) : le préchargeur d'Intel apparie les lignes par
128 o, ce qui n'est pas simulé.

### Threads : `scope { spawn(stack = N) f(...) }`

`examples/threads.cl` (#190). Un programme sans libc crée ses threads lui-même :

```
scope {
    spawn(stack = 16384) partial(a, q, &parts[0])      f tourne dans un thread à lui
    spawn(stack = 16384) partial(&a[q], q, &parts[1])
}                                                       ici, les deux threads sont finis
return parts[0] + parts[1]
```

`spawn` ne rend rien et `f` non plus : ses résultats passent par des pointeurs. À la fin du
`scope`, et à chaque sortie (`return`, `break`), chaque thread du scope est attendu : aucun ne
lui survit, et rien de ce qu'il écrit ne se lit avant. `cpu-lang expand` montre ce que deviennent
`scope` et `spawn` : des appels à `std.thread` (`import std.thread`) et un `defer`.

- **La pile** : `stack = N` est obligatoire, aucune taille n'est choisie à ta place. `mmap` donne
  N octets (arrondis à la page) au-dessus d'une garde de 1 Mio (de l'espace d'adressage, pas de
  mémoire ; #375) : un débordement s'arrête là (SIGSEGV),
  sans écraser autre chose. Le compilateur calcule la pile de `f` et de ce qu'il appelle (adresse
  de retour, registres sauvegardés, cadre, zone rouge), l'écrit en tête de `__spawn_f` dans
  l'assembleur, et refuse un N trop petit. Une récursion ou un appel par pointeur : un
  avertissement dit que N n'est pas vérifié.
- **La création** : `clone3` (ou `clone`, si le noyau ou qemu-user répond ENOSYS), dont le
  compilateur écrit le code (`cl_clone3`) : le thread repart sur sa pile, y prend `f` et ses six
  arguments au plus (des entiers ou des pointeurs), appelle `f`, puis sort (`exit`, lui seul).
- **L'attente** : le noyau écrit 0 dans l'identifiant du thread qui sort et réveille qui l'attend
  (`CLONE_CHILD_CLEARTID`, futex) : aucune attente active. Puis `munmap` rend la pile.
- **L'épinglage** (#191) : `spawn(stack = N, pin = ecore(*)) f(...)` ; aussi `pcore(*)`,
  `pcore(i)`, `ecore(i)` : le i-ème processeur logique de cette sorte (avec l'hyperthreading, deux
  par P-core). Les listes sont lues dans `/sys/devices/cpu_core/cpus` et `cpu_atom/cpus` ; ailleurs,
  chaque processeur en ligne est un P-core, et `ecore` arrête le programme (code 72). Le thread,
  avant d'appeler sa fonction, se donne l'affinité voulue (`sched_setaffinity(0)`, le masque
  préparé par le parent) : il naît sur son cœur, et lui seul migre. Avant #205, le parent prenait
  lui-même l'affinité le temps du `clone` : deux migrations, ≈ 750 000 cycles vers un E-core.
  Une fonction que chaque `spawn` épingle sur des E-cores est simulée (`sim`) et mesurée (`bench`)
  avec le modèle Gracemont, sauf `--uarch` donné. Sur aarch64 (une seule sorte de cœur), `ecore`
  est refusé.
- **Le placement choisi** (#205) : `spawn(stack = N, pin = auto) f(...)`. À la compilation, la
  boucle de f est simulée avec son `@data` sur Golden Cove et sur Gracemont : son temps sur
  chacun (cycles par itération × itérations, aux fréquences turbo de l'i7-1260P). Un E-core seul
  lit aussi la mémoire moins vite : ce qui compte, c'est ce qu'un thread y perd, pas sa borne. Les
  threads `auto` d'une même fonction sont placés ensemble : ceux qu'un E-core ralentit le plus
  prennent les P-cores (quatre au plus), les autres vont sur des E-cores, chacun démarrant
  ≈ 100 µs plus tard (mesuré). `cpu-lang asm` écrit le choix et ses deux temps en tête de
  `__spawn_f` ; `sim` et `bench` font tourner f sur le cœur choisi. Sur aarch64, rien n'est épinglé.

  `examples/placement.cl`, cycles par appel (le thread qui lance sur un P-core) :

  | | simulé | mesuré |
  |---|---:|---:|
  | crunch et stream, `auto` (deux P-cores) | 181 394 | 0,92 à 1,21 M |
  | les mêmes, crunch sur un E-core et stream sur un P-core | 196 008 | 1,53 à 2,10 M |

  Avec cinq threads (`five_auto` : quatre crunch sur les P-cores, stream sur un E-core), la mesure
  ne tranche pas encore : 1,46 à 1,96 M contre 1,47 à 1,64 M tout sur les E-cores, avec un P-core
  pris par un autre programme pendant la mesure. La co-simulation compte chaque instruction au
  débit, sans la latence des chaînes (#607), et le modèle surestime le flux DRAM d'un E-core
  (#613).
- **Le coût** : environ 11 µs pour créer puis attendre un thread sur un P-core (i7-1260P,
  `./threads`). Un `spawn` dont la fonction n'a ni boucle ni appel le signale : elle coûte moins
  que son thread.
- **Refusé** : un `spawn` hors d'un `scope` ; un programme qui appelle la libc (son état, `errno`
  ou `malloc`, n'existerait pas dans le thread) ; une fonction qui rend une valeur ; plus de six
  arguments, ou un `f32` ; une option inconnue.
- **Ce que les threads empruntent** (#90) : ce qu'un `spawn` prête vit jusqu'à ce que le scope
  attende ses threads. Une locale du scope ou d'avant lui, une liste d'une arène, l'arène
  elle-même se prêtent sans risque. Refusé, à la compilation :

  | | |
  |---|---|
  | `&c[0]` (ou `c`, un tableau) d'une variable déclarée dans un bloc du scope (une boucle, un `if`) | sa case servirait à autre chose (le tour suivant) pendant que le thread la lit |
  | un `defer` du scope qui touche une variable prêtée | il s'exécute avant que les threads ne soient attendus ; écrit avant le scope, il s'exécute après |
  | `arena_reset` / `arena_free` / `arena_init` d'une arène dont un thread lit une valeur ou reçoit `&ar` | sa mémoire serait rendue pendant que le thread s'en sert |
  | allouer dans une arène donnée à un thread (`&ar`), ou la donner à deux | une arène n'a pas de verrou |

  Allouer dans une arène dont un thread ne fait que lire une liste reste permis : rien de ce
  qu'il lit ne bouge. Les équivalents de `pthread_create` / `pthread_join` sont `thread_make`,
  `thread_start` et `thread_join_all` : `cpu-lang expand` les montre, l'assembleur les appelle
  (`call` / `bl`). Ce qui n'est pas suivi : un pointeur copié dans une autre variable avant le
  `spawn` (seuls `x`, `&x`, `&x[i]` donnés au spawn sont vus), et la mémoire du tas.

### Une copie par thread : `tls var`

```
tls var hits: u64
tls var seen: [u64; 4]

fn count(n: u64, out: ptr<u64>) {
    for (var i: u64 = 0; i < n; i += 1) {
        hits += 1            // la copie de ce thread
    }
    out[0] = hits
}
```

- **Où elle vit** : dans `.tbss`, toujours à zéro au départ d'un thread (pas de valeur initiale).
  Son adresse vient du pointeur de thread : `mov rax, qword ptr fs:[0]` puis
  `lea rax, [rax + hits@tpoff]` sur x86, `mrs` de `tpidr_el0` puis deux `add` (`:tprel_hi12:`,
  `:tprel_lo12_nc:`) sur aarch64. C'est le TLS ELF standard, en « local exec ».
- **Le thread principal** : sans la libc, chaque `@entry` (le `_start` ajouté par `build` compris)
  commence par `cl_tls_init`, qui donne au thread principal un bloc pris dans `.bss` (`arch_prctl`
  sur x86, `msr tpidr_el0` sur aarch64). Avec la libc, c'est la libc qui le fait.
- **Chaque `spawn`** : le bloc du thread est pris en bas de sa pile, et clone3 reçoit
  `CLONE_SETTLS`. `stack = N` le compte : le compilateur ajoute sa taille à ce qu'il exige
  (« … et 64 pour ses arguments, 160 pour ses tls var »).
- **Limites** : les threads du banc (`@data(threads = N)`) partagent le bloc du thread principal.

### Dormir et réveiller : `wait` / `wake`

`wait(&c[0], v)` dort tant que `c[0]` vaut `v`, et rend tout de suite si la cellule a déjà
changé. `wake(&c[0], n)` réveille au plus `n` threads qui dorment sur la cellule et rend combien
(#194). C'est le futex du noyau (`FUTEX_WAIT_PRIVATE`, `FUTEX_WAKE_PRIVATE`), qui compare le
demi-mot bas de la cellule (32 bits). `wait` peut rendre sans réveil : relis la cellule et attends
de nouveau (`examples/wait.cl`).

Le prix est un appel système à chaque fois, mesuré sur un i7-1260P (en cycles) :

| | P-core | E-core |
|---|---:|---:|
| `wake` sans personne à réveiller | 376 | 680 |
| `wait` sur une valeur qui n'y est plus | 550 | 948 |
| passage de la balle (`ball`) : wake, puis l'autre thread repart | 5 500 | 7 250 |

La co-simulation (`sim -f ball`) fait dormir le thread jusqu'au `wake` sur sa cellule. Il repart
`wake_latency` cycles après, une valeur tirée de `ball` ; les deux autres coûts ont été mesurés à
part. Avec n = 200 : −3 % sur P-core, −1 % sur E-core. Un thread qui dort sans personne pour le
réveiller arrête la simulation (« un wake perdu ? »).

### Tourner, puis dormir : `lock(m[i]) @spin(N) { … }`

`lock(m[i]) @spin(N)` tente N fois de prendre le verrou, chaque fois après un `pause` et un load
qui doit lire 0. Ensuite il s'endort sur le futex (#195). La cellule vaut 0 (libre), 1 (pris) ou
2 (pris, avec quelqu'un qui dort) ; c'est le mutex 3 de *Futexes are tricky* (U. Drepper). La
sortie est un `atomic_add` de −1, suivi d'un `wake(&m[i], 1)` seulement si la cellule valait 2.
N est écrit dans le source : aucune heuristique de bibliothèque ne le choisit. Il faut
`import std.thread` (`wait`, `wake`).

Trois threads × 5000 prises d'une section courte (`examples/spinlock.cl`, i7-1260P) : tourner
(`@spin(100)`) coûte 2,3 M cycles et dormir tout de suite (`@spin(0)`) 2,25 M sur les P-cores.
La co-simulation donne −50 % et −9 % sur les P-cores, +4 % et −71 % sur les E-cores (#518). Depuis
#196, un `pause` y coûte ses cycles mesurés (165 sur le P-core, 62 sur l'E-core) : 100 tours
laissent au thread qui tient le verrou le temps de le reprendre, et la co-simulation fait dormir
les autres plus tôt que la machine.

### Verrous équitables : `lock(m[i]) @ticket { … }`, `lock(q[i]) @mcs(node) { … }`

`examples/fair_locks.cl` (#196). Le verrou simple (test and test-and-set) n'est pas équitable :
celui qui vient de le rendre le reprend souvent, et à chaque sortie les cœurs en attente se ruent
sur la ligne. Deux verrous servent dans l'ordre d'arrivée.

```
lock(m[0]) @ticket {     deux mots : m[0] le prochain ticket, m[1] celui qui est servi
    c[0] += 1            prendre : my = atomic_add(m[0], 1) (lock xadd, ldadd), puis pause()
}                        jusqu'à ce qu'un load acquire de m[1] lise my
                         rendre : atomic_store(m[1], my + 1, release)

lock(q[0]) @mcs(node) {  q[0] : le dernier arrivé (0 : libre) ; node : un ptr<u64> écrit par
    c[0] += 1            le programme, sa ligne à lui ; node[0] le suivant, node[1] 1 s'il attend
}                        prendre : prev = atomic_swap(q[0], node) ; s'il y en avait un,
                         prev[0] = node, puis pause() jusqu'à node[1] == 0 (sur sa propre ligne)
                         rendre : node[0] nul ? un cas de q[0] de node à 0 ; s'il échoue,
                         attendre node[0] ; puis suivant[1] = 0 (la seule ligne du suivant)
```

Le maillon est écrit par le programme : un par thread, sur sa ligne (`&nodes[8 * k]`, ou
`node.stride = 64` dans `@data(threads = N)`). Un `@ticket` envoie la ligne servie à tous ceux
qui attendent à chaque sortie ; un `@mcs` ne touche que la ligne du suivant.

Mesuré (i7-1260P, `cpu-lang bench examples/fair_locks.cl`, cycles par prise, N threads qui
ajoutent 1 au même compteur, partis ensemble ; machine pas tout à fait au repos) :

| E-cores | 2 | 4 | 8 |
|---|---|---|---|
| test and test-and-set | 109 | 164 | 394 |
| `@ticket` | 271 | 540 | 597 |
| `@mcs` | 402 | 425 | 407 |

| P-cores | 2 | 4 |
|---|---|---|
| test and test-and-set | 99 | 242 |
| `@ticket` | 200 | 480 |
| `@mcs` | 518 | 426 |

Le coût d'une prise MCS ne dépend pas de N : le temps total croît comme N, là où le verrou simple
triple de 4 à 8 cœurs. Pour une section courte et peu de cœurs, le verrou simple reste le plus
rapide, parce qu'il est injuste : il garde la ligne sur le même cœur.

Le simulateur d'une boucle `@data(threads = N)` facture une prise `@ticket` ou `@mcs`
N × (opération + 2 transferts), plus les sections des N − 1 autres : linéaire. Il surestime encore
MCS (1 349 cycles simulés à 4 E-cores). La co-simulation d'un `scope` voit le verrou simple
presque sans dispute (50 cycles par prise, 394 mesurés à 8 cœurs) : #518.

### Lecture majoritaire : `lock(s[i]) @seq(write | read)`, `lock(m[i]) @write | @read`

`examples/seqlock.cl` (#197). Un écrivain rare, des lecteurs nombreux.

```
lock(s[0]) @seq(write) {   s[0] pair tant que personne n'écrit ; prendre : attendre qu'il soit
    d[0] = x               pair, cas de v à v + 1 ; fence(release) (dmb ish sur Arm : l'acquire
    d[1] = x               de casa tient sa lecture, pas son écriture, avant les stores qui
}                          suivent) ; rendre : atomic_store(s[0], v + 2, release)

lock(s[0]) @seq(read) {    le lecteur n'écrit rien : v1 = load acquire de s[0] jusqu'à ce qu'il
    a = d[0]               soit pair ; le bloc ; fence(acquire) (dmb ishld sur Arm, rien sur
    b = d[1]               x86) ; v2 = s[0] ; tout est refait si v2 != v1
}
```

Le bloc d'un lecteur peut être refait : le compilateur y refuse un store en mémoire, une atomique
et un appel. `lock(m[0]) @read { }` / `@write { }` : un mot, 4 × lecteurs + 2 quand un écrivain
attend ou tient le verrou. Un lecteur attend que ce bit soit nul, puis fait un cas de v à v + 4 ;
l'écrivain pose le bit (les nouveaux lecteurs attendent : il passe avant eux), puis attend que les
lecteurs sortent (le mot vaut 2).

Un écrivain (312 écritures, 8 `pause` entre deux) et trois lecteurs (20 000 lectures chacun),
i7-1260P, cycles par appel :

| | E-cores simulé / mesuré | P-cores simulé / mesuré |
|---|---|---|
| `seq_3` (seqlock) | 442 007 / 569 759 (−22 %) | 593 580 / 631 907 (−6 %) |
| `rw_3` (lecteurs-écrivain) | 13,4 M / 9,9 M (+35 %) | 13,1 M / 9,9 M (+32 %) |

Une lecture coûte ≈ 28 cycles avec le seqlock (les lecteurs n'écrivent jamais : la ligne reste
partagée), ≈ 500 avec le verrou lecteurs-écrivain (chaque lecteur prend la ligne du compteur).
Le test de l'exemple, lancé nativement sur le N2 par la CI, est le test d'ordre mémoire : une
barrière manquante y laisserait voir une paire à moitié écrite.

### Données gardées : `guarded_by(m[i])` (#87)

Une globale déclarée `guarded_by(m[0])` ne se nomme que sous `lock(m[0])`, écrit de la même
façon. C'est l'analyse « thread safety » de Clang, en plus simple : une section critique est
lexicale (`lock` refuse appels, `return`, `goto`), donc le compilateur sait à chaque ligne quels
verrous sont tenus.

```
global m: [u64; 1]
global hits: [u64; 64] guarded_by(m[0])
global total: u64 guarded_by(m[0])

fn count(i: u64) {
    lock(m[0]) {
        hits[i] += 1                // m[0] est tenu : accepté
        total += 1
    }
}
```

**Refusé**, à la compilation :

| | |
|---|---|
| lue ou écrite hors de `lock(m[0])` (une fonction, un test, un impl) | `hits est gardée par m[0] (guarded_by) : lue hors de lock(m[0])` |
| sous un autre verrou (`lock(m[1])`) | `écrite hors de lock(m[0])` |
| écrite sous `lock(m[0]) @read` ou `@seq(read)` | `écrite sous un verrou de lecture : un lecteur n'écrit pas` |
| le nom seul d'un tableau gardé (son adresse) | `son nom seul est son adresse, qui survivrait à la section ; écris hits[i]` |
| sur une `const` | `une constante n'a pas de verrou` |

Des verrous imbriqués comptent tous. Toutes les sortes de verrou sont reconnues (`@spin`,
`@ticket`, `@mcs`, `@write`, `@seq(write)`). Un paramètre ou une variable locale du même nom
cache la globale. La vérification se fait sur le fichier tel qu'il est lu (`guards.py`), avant
que les verrous ne deviennent des atomiques. Rien ne reste à l'exécution : l'assembleur est
celui du programme sans `guarded_by`. Seules les globales du fichier sont gardées : un champ de
struct, ou une globale importée lue depuis un autre fichier, ne l'est pas.

### Ordre des verrous : `lock_order m < n` (#88)

Deux threads qui prennent deux verrous dans un ordre opposé peuvent s'attendre l'un l'autre
pour toujours. `lock_order m < n`, au niveau du fichier, dit l'ordre : m d'abord, n ensuite.
Prendre m pendant que n est tenu est une erreur de compilation. Un élément est un tableau (`m` :
chacune de ses cases) ou une case (`m[0]`). `a < b < c` s'enchaîne, et l'ordre est transitif.

```
global m: [u64; 1]
global n: [u64; 1]
lock_order m < n

fn transfer() {
    lock(m[0]) {
        lock(n[0]) {                // dans l'ordre écrit : accepté
            ...
        }
    }
}
```

**Refusé**, à la compilation :

| | |
|---|---|
| `lock(m[0])` dans `lock(n[0])` | `lock_order met m[0] avant n[0] ; ... s'attendraient l'un l'autre (interblocage)` |
| le même verrou repris (`lock(m[0])` dans `lock(m[0])`), même sans `lock_order` | `le verrou est déjà tenu, le thread s'attendrait lui-même` |
| dès qu'un `lock_order` est écrit, deux verrous imbriqués sans ordre écrit | `leur ordre n'est pas écrit ; ajoute lock_order q < m` |
| deux cases d'un même tableau (`m[i]` puis `m[j]`) sans ordre entre elles | `m[0] < m[1] : deux cases de m, ordonnées une à une` |
| un cycle dans l'ordre écrit | `lock_order : m vient avant lui-même` |

La vérification est complète : une section critique est lexicale et ne contient pas d'appel,
donc chaque imbrication est visible dans le texte. Sans `lock_order` dans le fichier, seul le
verrou repris est refusé. Rien ne reste à l'exécution (`guards.py`).

### Qui touche une globale : `local`, `shared`, `frozen` (#89)

L'équivalent de `Send` / `Sync`, pour les globales du fichier. Le **code concurrent** est une
fonction lancée par `spawn`, le corps d'un `scope` (ses threads tournent à côté), celui d'un
`parallel for`, et toute fonction du fichier qu'ils appellent.

| Qualificatif | Règle |
|---|---|
| aucun (`local`, le défaut) | le code concurrent ne la lit ni ne l'écrit, sauf par une atomique (la case d'un verrou en est une) ; dans un `parallel for`, `g[i]`, i la variable de la boucle, reste permis |
| `shared global` | atomiques seulement, partout, threads ou pas : `atomic_load`, `atomic_store`, `atomic_add`, `cas`, `atomic_swap` ; son nom seul et `&g[i]` (une adresse) sont refusés |
| `frozen global` | écrite avant que les threads ne tournent (ou après le scope), lue seulement dans le code concurrent ; aucune atomique ne l'écrit |
| `guarded_by(m[i])` | sous `lock(m[i])` (voir plus haut), quel que soit le qualificatif |

```
import std.thread

shared global hits: [u64; 1]
frozen global step: [u64; 1]

fn count(n: u64) {
    var k: u64 = step[0]                     // frozen : lue dans un thread
    for (var i: u64 = 0; i < n; i += 1) {
        atomic_add(hits[0], k)               // shared : une atomique
    }
}
```

Avec `global hits` et `hits[0] += 1` dans `count`, lancée quatre fois (`racy_by_4`, dans
tests/test_sharing.py) :
`count : hits est locale (sans qualificatif) : écrite dans count, lancée en thread ligne 13 ;
déclare-la shared (atomiques), frozen (lue seulement) ou guarded_by(m[i])`. Pour `shared`, un
store simple serait vu à moitié ou perdu, un load simple gardé dans un registre ;
`atomic_store(g[i], v, relaxed)` et `atomic_load(g[i], relaxed)` coûtent un `mov` (un `str`, un
`ldr`). Un qualificatif sur une `const` ou une `tls var` est refusé. Rien ne reste à
l'exécution : l'assembleur est celui du programme sans qualificatif (`sharing.py`).

**Un own<T> donné à un thread.** `spawn f(n)`, n un `own<T>` et le paramètre de f un
`own<T>` : n passe au thread, qui le possède et le libère. Celui qui l'a lancé ne s'en sert plus
(`n est donné à un thread (spawn, ligne 15) : celui qui l'a lancé ne l'utilise plus`). Le
prêter à un thread (un paramètre `ptr<T>` ou `ref<T>`, `&n[i]`) est refusé : les deux s'en
serviraient en même temps, et il pourrait être libéré avant la fin du thread.

**Limites.** Seules les globales du fichier, nommées telles quelles, sont vérifiées : une adresse
donnée à un thread (`spawn f(&buf[0])`) est un pointeur, que rien ne suit ici. `examples/sharing.cl`
est `shared_by_4`.

### Se retrouver : `barrier(b[i], n)`

`examples/barrier.cl` (#198). Les n threads attendent ici que tous soient arrivés. Deux mots :
b[i] compte les arrivées, b[i + 1] est la génération (sense-reversing, sans état propre à chaque
thread). Chacun lit la génération, puis `atomic_add(b[i], 1)` ; le dernier remet b[i] à 0 et
avance la génération (release), les autres attendent avec `pause()` qu'elle change.

Le contrat `@expect(barrier_cycles <= X)` donne le coût d'un passage, simulé comme une chaîne de
latences : N × (opération + transfert entier de la ligne) + transfert + un `pause` (ceux qui
attendent voient la génération changer à leur tour suivant). Dans une boucle `@data(threads =
N)`, le cœur simulé arrive le dernier, et la boucle ne descend pas sous ce coût.

| 4 cœurs, un passage | simulé | mesuré |
|---|---|---|
| E-cores | 634 | 664 |
| P-cores | 737 | 866 |

La co-simulation d'un `scope` fait payer la chaîne depuis #594, avec un écart de −35 % à 4 E-cores
et de −18 % à 8 E-cores, contre −70 % et −74 % avant. Voir « Une ligne disputée » ci-dessous.
Un i7-1260P n'a pas 16 cœurs d'un même type : la mesure s'arrête à 8 E-cores.
### Une ligne disputée : ce que la co-simulation fait payer

#594. Quand plusieurs cœurs se disputent une ligne (un verrou, le compteur d'une barrière), la
co-simulation d'un `scope` suit trois règles.

- **Une demande arrive en retard.** La demande d'une ligne qu'un autre cœur détient atteint ce
  cœur un demi-transfert plus tard. L'accès se fait alors avec la mémoire de ce moment-là : le
  thread qui vient de rendre le verrou a eu le temps de le reprendre, la ligne encore dans son
  cache.
- **Une demande à la fois.** La ligne sert une demande à la fois, et une opération verrouillée la
  garde jusqu'à sa fin. Les arrivées à une barrière forment ainsi une chaîne.
- **Une copie invalidée se relit.** Une copie invalidée par l'écriture d'un autre cœur se relit en
  passant par la ligne : ceux qui attendent font la queue entre deux arrivées.

`bench/coherence/pingpong.c` mesure ce que le modèle approche. Sur un i7-1260P, un transfert
(la moitié d'un aller simple) coûte :

| paire | un transfert |
|---|---|
| deux P-cores | ≈ 80 cycles |
| deux E-cores d'un même module (L2 partagée) | ≈ 105 cycles |
| deux E-cores de deux modules | ≈ 67 cycles |
| un P-core et un E-core | ≈ 75 cycles (P) |

Le modèle compte 100 cycles partout.

Sur un verrou à `pause` tenu par trois threads, 3 à 10 % des prises seulement changent de thread.

| co-simulé contre mesuré | avant | après |
|---|---|---|
| `barrier.cl` meet_2 / 4 / 8, E-cores | +15 / −54 / −74 % | −20 / −35 / −18 % |
| `barrier.cl` meet_2 / 4, P-cores | +105 / −48 % | +46 / −25 % |
| `spinlock.cl` three, P / E | −50 / +4 % | +0 / +12 % |
| `spinlock.cl` three_sleep, P / E | −9 / −71 % | +20 / +24 % |

Il reste deux écarts connus :
- La co-simulation fait changer le verrou de thread trop rarement (moins de 1 % des prises, #621).
- Elle ignore la topologie : deux E-cores d'un module ou de deux modules coûtent la même chose (#622).

### Une barrière en arbre : `barrier(b[i], n) @tree(k, id)`

#599. À 8 threads et plus, la ligne de la barrière plate reçoit les n arrivées l'une après
l'autre. En arbre, les threads (id de 0 à n − 1) forment des groupes de k, chaque groupe avec
son compteur sur sa propre ligne, et le dernier arrivé d'un groupe monte d'un niveau. Le dernier
arrivé à la racine avance la génération, b[i + 1], que tous attendent. Une ligne ne reçoit plus
que k arrivées, et la chaîne a log_k(n) étages. C'est `barrier_tree` de std.thread.

La place : b[i], b[i + 1], puis une ligne de 8 mots par nœud, à partir de b[i + 8]. Il y a
⌈n/k⌉ + ⌈n/k²⌉ + … + 1 nœuds : 64 mots pour n = 8 et k = 2, 32 pour k = 4.

| 8 E-cores, 2000 passages | simulé | mesuré |
|---|---|---|
| `barrier(b[0], 8)` | 3 662 867 | 4 501 062 |
| `@tree(2, id)` | 2 028 135 (×1,81) | 3 036 837 (×1,48) |
| `@tree(4, id)` | 1 828 114 (×2,00) | 3 058 520 (×1,47) |

Depuis #594, la co-simulation voit le gain, mais elle le surestime. Elle compte 100 cycles pour
chaque transfert, alors qu'entre deux modules d'E-cores le banc de ping-pong en mesure ≈ 67, et
≈ 105 dans un même module (#622).

### Un producteur, un consommateur : `std.chan`

`Chan<T, N, B>` (#199) : un anneau de N cases (une puissance de 2) entre un producteur et un
consommateur, dans std, écrit en cpu-lang. `chan_send(T, N, B, &c, x) -> bool` (0 : plein),
`chan_recv(T, N, B, &c) -> Option<T>` (None : rien de publié), `chan_flush` publie ce qui reste.
Quatre lignes de 64 octets avant les cases : ce que chacun écrit seul, et les deux positions
publiées (release / acquire), écrites une fois tous les B messages. L'anneau commence à une
adresse multiple de 64.

`examples/chan.cl`, 20 000 messages : entre deux P-cores, 1,53 M cycles avec B = 1, 0,46 M avec
B = 64 ; deux E-cores d'un même groupe partagent leur L2, et B n'y change rien (≈ 285 000). La
co-simulation ne voit pas encore l'effet du lot (#518).

#### Un contrat sur un scope : `@expect(transfers_per_msg <= x, per = n)`

#596. Écrit juste avant `scope { ... }`, le contrat porte sur la co-simulation de la fonction,
lancée avec ses @data.

- **Les métriques** : `transfers`, les lignes que les threads du scope ont reçues d'un autre
  cœur (le total), ou `transfers_per_msg`, ce total divisé par `per`. `per` est un nombre, ou un
  paramètre que @data donne : n messages, n passages.
- **La vérification** : `cpu-lang sim` et `cpu-lang test` vérifient le contrat, et `test` échoue
  s'il ne tient pas. Chaque scope a ses contrats ; `@expect(gracemont: ...)` ne vaut que sur ce
  cœur.
- **La mesure** : `cpu-lang bench` affiche en regard les chargements dont la ligne venait modifiée
  d'un autre cœur, comptés par perf (HITM), pour comparer seulement. Ils sont comptés autour de
  `--reps` appels, tous les scopes de l'appel ensemble.

| `examples/chan.cl`, lignes par message | co-simulation | mesuré, 2 P-cores (HITM) |
|---|---|---|
| B = 1 | 0,243 | 0,462 |
| B = 64 | 0,141 | 0,136 |

Avec B = 64, la mesure recoupe la co-simulation. Avec B = 1, la machine reçoit deux fois plus de
lignes : c'est l'effet du lot que la co-simulation ne voit pas (#518). Deux E-cores d'un même
module partagent leur L2 : une ligne qui passe de l'un à l'autre ne passe pas par le L3, et perf
ne la compte pas (0,017).

#### Courses et ordre des verrous : `@expect(races == 0)`, `@expect(lock_cycles == 0)`

#93, `examples/program_races.cl`. Écrit devant un `scope` comme les contrats de #596, il porte
sur toute la co-simulation de la fonction : elle et tous ses threads, le programme entier. La
co-simulation suit alors ce qui ordonne les threads (`src/cpu_lang/sim/hb.py`, des horloges
vectorielles comme Helgrind ou TSan, sur l'exécution simulée) :

- un `spawn` : le thread commence après ce que son parent a fait avant ;
- le join de la fin du `scope` : ce que ses threads ont fait vient avant la suite ;
- une atomique (`atomic_add`, `cas`, `atomic_swap`, `atomic_load`, `atomic_store`, et celles des
  verrous) sur une case : elle voit ce que les atomiques d'avant y ont publié, et publie ce qui la
  précède. Chacune compte comme acquire et release à la fois : la co-simulation n'a pas de tampon
  d'écriture, le réordonnancement du processeur reste l'affaire de `@expect(publishes(...))` ;
- un `wake` : les threads qu'il réveille voient ce que le réveilleur a fait avant.

**`races`** compte les courses : deux accès au même octet, par deux threads, que rien n'ordonne,
dont au moins une écriture simple (deux atomiques ne font jamais une course). Chacune est comptée
une fois, par sa paire de lignes. La pile d'un thread lancé est à lui ; celle du thread qui
appelle est partagée (les tableaux qu'il passe à ses threads).

**`lock_cycles`** compte les cycles dans l'ordre de prise des verrous : un thread qui prend un
`lock` en tenant d'autres ajoute les arêtes « tenu → pris ». Un cycle est un interblocage qui
attend son ordonnancement, même si l'exécution simulée a pris les verrous un thread à la fois.
`lock_order` (#88) refuse déjà, à la compilation, deux verrous imbriqués dans le désordre d'un
même fichier ; ici, l'ordre se voit à travers les appels et les fichiers.

`cpu-lang sim` et `cpu-lang test` vérifient le contrat, et `test` échoue s'il ne tient pas. Le
contrat s'écrit `== 0` ou comme une borne haute (`races <= 2`). Sans `lock` dans `counted_by_2` :

```
✘ counted_by_2, ligne 49 : @expect(races == 0) (golden_cove) : 1
    course : ligne 16 et ligne 16 (écriture / lecture)
```

Deux verrous pris dans les deux ordres, `m[0]` puis `m[8]` aux lignes 18 et 19, `m[8]` puis `m[0]`
aux lignes 26 et 27 :

```
✘ ligne 61 : @expect(lock_cycles == 0) (golden_cove) : 1
    verrous pris dans les deux ordres : 18 puis 19, mais 26 puis 27
```

Le suivi ne se fait que si un contrat le demande : il coûte. Il ne voit que l'exécution simulée,
un ordonnancement (le plus tôt d'abord), et `--schedules N` (#208) ne le refait pas sous d'autres.
Pour le binaire réel, `cpu-lang test --helgrind` (#92).

### Plusieurs producteurs : `std.mpmc`

`Mpmc<T, N>` (#200) : la file bornée de Vyukov, N cases (une puissance de 2), chacune avec son
numéro de séquence. `mpmc_send(T, N, &q, x) -> bool` (0 : pleine), `mpmc_recv(T, N, &q) ->
Option<T>` (None : vide) ; avec un seul consommateur, `mpsc_recv` lit sans cas. Producteurs et
consommateurs se disputent chacun leur position, sur deux lignes à part.

`examples/mpmc.cl`, ≈ 20 000 messages sur les E-cores : 224 cycles par message à 2 producteurs et
un consommateur, 449 à 4, 561 à 7. La co-simulation ne fait pas payer les cas qui échouent et va à
l'inverse (#592) ; le contrat `contended_per_msg` attend des contrats sur un `scope` (#596).

### Libérer ce qu'une structure sans verrou a défait : `std.epoch`

`Epoch` (#96), la récupération par époques (EBR, comme crossbeam-epoch), écrite en cpu-lang
comme `std.arena`. Un `pop` sans verrou défait un nœud par un `cas`, mais un autre thread peut
encore le lire : le libérer tout de suite serait une utilisation après libération. Avec
`std.epoch`, on le retire, et il n'est libéré qu'une fois qu'aucun thread épinglé ne peut plus
le lire. Il n'y a pas de compteur de références.

- **Utilisation** :
  - `epoch_init(&e, ctx)` ;
  - chaque thread : `var me: u64 = epoch_register(&e)` (16 threads au plus ; au-delà, piège) ;
  - une opération : `epoch_pin(&e, me)` … `epoch_unpin(&e, me)` ;
  - un nœud défait : `epoch_retire(&e, me, u64(p), free)`. `free` est une fonction
    `fn f(ctx: u64, p: u64)`, donnée à la compilation : son appel est recopié ;
  - à la fin, plus personne d'épinglé : `epoch_flush(&e, free)` ;
  - `epoch_pending(&e)` compte les nœuds retirés pas encore libérés.
- **Le principe** : l'époque globale avance de 1 quand tous les threads épinglés l'ont vue. Un
  nœud retiré à l'époque x n'est libéré qu'à x + 2. Chaque thread a trois sacs, un par époque
  modulo 3, de 64 nœuds chacun. Un sac plein fait avancer l'époque, et attend si un thread est
  encore épinglé à l'époque d'avant.
- **Le coût** :
  - épingler : une écriture par opération, pas par pointeur (`xchg` sur x86-64, `swpal` sur
    aarch64 : une barrière complète, les lectures des nœuds ne passent pas avant) ;
  - désépingler : un `mov`, ou `stlr` sur aarch64 ;
  - retirer : une écriture dans le sac ; tous les 32 retraits, un passage sur les mots des
    threads.

  Chaque thread a son mot sur sa ligne, et ses sacs sur une autre.
- **L'exemple** : `examples/epoch.cl`, une pile de Treiber.
  - `cpu-lang test` : 4 threads, 80 000 `pop` ; aucun nœud libéré n'est lu (la libération les
    empoisonne), et tous sont libérés. Libérer dès le `pop` est attrapé
    (`tests/test_epoch.py`).
  - `@expect(races == 0)` sur le `scope` : co-simulé (#93), chaque libération vient après les
    lectures de son nœud. Libéré dès le `pop`, le détecteur signale la course entre la lecture du
    lien et l'empoisonnement.
  - Le simulateur (Golden Cove), un seul thread : 72 cycles par push + pop avec les époques,
    31 sans, soit environ 41 cycles, surtout le `xchg`. À 4 threads, la ligne de la tête domine :
    les threads attendent des lignes 93 % du temps, et sans époques c'est déjà 96 %.

### Des lecteurs à coût nul : `std.rcu`

`Rcu` (#97), la RCU à états calmes (QSBR, comme `liburcu-qsbr`), écrite en cpu-lang. Une table
lue très souvent et changée rarement : les lecteurs n'ont ni atomique ni barrière, et c'est
l'écrivain qui attend.

- **Lecteur** :
  - `var me: u64 = rcu_register(&r)` (16 lecteurs au plus) ;
  - lire : `var t: ptr<Table> = ptr<Table>(atomic_load(slot[0], consume))`, puis `t` ;
  - `rcu_quiescent(&r, me)` de temps en temps, hors de toute lecture : il ne tient plus rien ;
  - `rcu_offline(&r, me)` avant de dormir ou de finir, `rcu_online` pour revenir.
- **Écrivain** :
  - publier la nouvelle : `atomic_store(slot[0], u64(neuve), release)` ;
  - `rcu_synchronize(&r)` : chaque lecteur en ligne est passé par un état calme depuis ;
  - libérer l'ancienne.

  S'il est aussi lecteur, il se met hors ligne avant, sinon il s'attendrait lui-même.
- **Le principe** : `rcu_synchronize` avance un compteur global, puis attend que le mot de
  chaque lecteur (la valeur du compteur à son dernier état calme, sur sa ligne) l'ait rattrapé.
- **Le coût** :
  - lire : un `mov` (un `ldr` sur aarch64) ;
  - un état calme : un store release puis une barrière (`mfence` ; `stlr` + `dmb ish`). La
    barrière empêche les lectures suivantes de passer avant le store. Elle s'amortit sur
    beaucoup de lectures.
- **L'exemple** : `examples/rcu.cl`, trois lecteurs et un écrivain qui publie 2 000 tables dans
  deux tampons, à tour de rôle. L'ancienne table est empoisonnée après la période de grâce.
  - `cpu-lang test` : aucun poison n'est lu, sur x86-64 et aarch64. Sans `rcu_synchronize`,
    le test échoue.
  - `cpu-lang sim` : la boucle de recherche tient `@expect(atomics_per_iter == 0)`, à 1,67
    cycle par recherche ; avec `acquire` au lieu de `consume`, elle compterait 1.
  - `@expect(races == 0)` sur le `scope` : 0. Sans période de grâce, le détecteur signale les
    courses entre les lectures et l'empoisonnement. C'est lui qui a trouvé une faute dans le
    premier jet de l'exemple : la première mise à jour réécrivait la table publiée.

### Une mémoire en attente bornée : `std.hazard`

`Hazard` (#98), les pointeurs protégés (hazard pointers, `std::hazard_pointer` de C++26), écrits
en cpu-lang. Avec les époques, un thread arrêté au milieu d'une opération empêche de libérer
tout ce qui fut retiré depuis. Avec les pointeurs protégés, il ne retient que les nœuds qu'il
protège : la mémoire en attente reste bornée.

- **Utilisation** :
  - `hazard_init(&h, ctx, 0)` (1 : la variante membarrier, plus bas) ;
  - chaque thread : `var me: u64 = hazard_register(&h)` (16 threads au plus ; au-delà, piège) ;
  - lire un nœud : `var p: u64 = hazard_protect(&h, me, j, &s[0].head)`, la case j (0 ou 1) ;
    puis `hazard_clear(&h, me, j)` ;
  - un nœud défait : `hazard_retire(&h, me, u64(p), free)`, `free` comme pour `std.epoch` ;
  - à la fin, plus personne ne lit : `hazard_flush(&h, free)` ; `hazard_pending(&h)` compte
    les nœuds en attente, `hazard_scan(&h, me, free)` balaie tout de suite.
- **Le principe** : protéger, c'est écrire l'adresse lue dans une case de son thread, puis
  relire la source. Si elle n'a pas changé, le nœud était encore atteignable après l'écriture de
  la case, et tout balayage qui suit la voit. Un thread qui retire garde le nœud dans sa liste.
  Tous les 64 retraits, il balaie : il lit les cases de tous les threads (32 au plus) et libère
  ce qu'aucune ne tient. Un balayage libère donc au moins la moitié de la liste. Chaque thread
  a au plus 64 nœuds en attente, quoi que fassent les autres.
- **Le coût** :
  - protéger : une écriture et une barrière store-load par pointeur (`xchg` ; `swpal`). Sans
    la barrière, la relecture de la source passerait avant l'écriture de la case, et un
    balayage pourrait ne pas la voir. La barrière coûte ≈ 20 cycles sur Golden Cove (simulé
    20, mesuré 21), ≈ 17 sur Gracemont (simulé 18), 6 sur Neoverse N2 (simulé) ;
  - effacer : un `mov`, ou `stlr` sur aarch64 ;
  - retirer : une écriture ; tous les 64 retraits, un balayage avec un `mfence` (`dmb ish`).
- **La variante membarrier** : `hazard_init(&h, ctx, 1)` inscrit le processus
  (`sys_membarrier`, qui piège si le noyau refuse), puis `hazard_protect_asym` remplace
  `hazard_protect`. Protéger n'est plus qu'un `mov` (un `str`). Le balayage fait faire une
  barrière à chaque processeur qui fait tourner un thread du processus, par une interruption.
  Mesuré par `clock_gettime` (le simulateur ne voit pas le noyau) : ≈ 60 ns quand le thread est
  seul, ≈ 860 ns quand trois autres tournent. La variante gagne quand chaque retrait vient après
  plus de ≈ 200 protections. Les deux variantes ne se mélangent pas dans un domaine.
- **L'exemple** : `examples/hazard.cl`, la pile de Treiber de `std.epoch`.
  - `cpu-lang test` : 4 threads, 80 000 `pop`, dans les deux variantes ; aucun nœud libéré n'est
    lu, et tous sont libérés. Un thread arrêté avec un nœud protégé ne retient que lui, pendant
    qu'un autre en retire 10 000 : jamais plus de 63 nœuds en attente.
  - `@expect(races == 0)` sur le `scope` : co-simulé, 0. Libérer dès le `pop` est attrapé par
    le test et par le détecteur (`tests/test_hazard.py`).
  - `cpu-lang bench -f protect_fence --method tsc` puis `protect_asym` : la barrière, mesurée
    et simulée.

### Un pool et le vol de travail : `std.work`

`Work` (#204), écrit en cpu-lang : `work_start(&w, &heap, n_p, PIN_P, n_e, PIN_E)` lance n_p
threads sur des P-cores et n_e sur des E-cores (0 au lieu de PIN_P / PIN_E : où le noyau veut),
plus celui qui appelle. Une tâche est une fonction `fn(arg: u64, w: ptr<Work>)` et son argument :
`work_spawn(&w, &f, arg)` la pousse en bas de la deque de Chase-Lev du thread qui l'appelle (sans
cas, sauf pour reprendre la dernière tâche), un thread sans travail la vole en haut d'une autre
(un cas) ; `work_wait(&w)` fait travailler aussi celui qui appelle jusqu'à la fin de tout ;
`work_stop` arrête les threads. Chaque thread a son bloc du tas (2048 tâches, 32 Kio), son haut,
son bas et ses compteurs sur des lignes à part ; un thread sans travail dort sur un futex après 64
tours, et work_spawn le réveille. Le pool compte les tâches, les vols et les cas tentés
(`work_tasks`, `work_steals`, `work_cas`) : `steals_per_task` et `cas_per_steal` en découlent, et
les tests les bornent en attendant des contrats sur un `scope` (#596).

`examples/work.cl` (fork/join récursif), E-cores, cycles par appel, threads compris :

| | simulé | mesuré |
|---|---:|---:|
| tri rapide de 8192 u64, 1 thread | 216 919 | 1 083 777 |
| tri rapide, 4 threads | 407 173 | 681 959 |
| somme coupée en 512 tâches, 1 thread | 167 006 | 219 967 |
| somme, 2 threads | 169 743 | 257 917 |
| somme, 4 threads | 252 325 | 366 188 |

Le tri gagne ×1,59 à 4 threads. La somme est trop courte : chaque thread coûte son spawn
(≈ 58 000 cycles simulés, l'un après l'autre). Sur 50 000 clés, 0,01 à 0,03 vol par tâche et 1,0
à 1,2 cas par vol. La co-simulation compte chaque instruction au débit, sans latence (#607) : le
tri à un thread y est cinq fois trop rapide ; elle ne compte pas les lignes du `Work`, posé sur la
pile de celui qui appelle (#610).

### Explorer les ordonnancements : `cpu-lang test --schedules N`

#208. Chaque test qui lance des threads (un `scope` avec `spawn`) tourne aussi dans la
co-simulation, ses threads entrelacés instruction par instruction sur une seule mémoire, sous N
ordonnancements PCT (Burckhardt et al., ASPLOS 2010).

- **Les priorités** : chaque thread reçoit une priorité au hasard, d ou plus, et le thread prêt
  de plus haute priorité avance.
- **Les points de changement** : d − 1 points sont tirés parmi les k pas d'une exécution. Au
  j-ième, le thread qui allait avancer tombe à la priorité d − j, sous tous les autres.
- **La garantie** : un bogue qui demande d − 1 contraintes d'ordre entre n threads est trouvé par
  un ordonnancement avec une probabilité d'au moins 1 / (n k^(d−1)).
- **Le rejeu** : l'ordonnancement i a la graine S + i, et la co-simulation est déterministe :
  `--schedules 1 --seed X` le rejoue exactement.
- **L'attente active** : un thread qui exécute `pause` passe sous les autres, comme celui qui
  avance 20 000 pas de suite alors qu'un autre pourrait avancer. Sans cela, une haute priorité
  qui tourne en attendant une basse ne finirait pas.
- **Un échec**, c'est un `assert` faux, tous les threads qui attendent (un `wake` perdu), ou trop
  de pas.

```
cpu-lang test examples/pct.cl --schedules 200
✔ pct : un producteur, un consommateur, 20 valeurs dans l'ordre  200 ordonnancement(s) PCT (d = 3, graines 1 à 200) : aucun ne le casse
```

Dans l'anneau SPSC de `examples/pct.cl`, publier la queue avant d'écrire la case est un bogue
d'ordre que le test sur la machine ne voit pas. 12 ordonnancements sur 200 le trouvent ; le
premier, graine 3, se rejoue avec `--schedules 1 --seed 3`. Les ordonnancements ne voient que
les entrelacements, pas les réordonnancements du processeur : la co-simulation n'a pas de tampon
d'écriture, donc un `release` oublié dont seul ce tampon montrerait l'effet passe.

### Attendre sans thread : `async fn`, `await`, `poll(&t)` et `std.task`

`examples/async.cl` (#206). Un `async fn` est une machine à états, celle des générateurs (#65),
reprise par `poll(&t)` :

```
async fn ready(c: ptr<u64>, k: u64) -> u64 {
    await until(c[0] >= k)                // rend la main tant que la condition est fausse
    return c[0]
}

@expect(frame_bytes <= 64)                // la taille de la frame, vérifiée à la compilation
async fn sum_ready(c: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var k: u64 = 0; k < n; k += 1) {
        var v: u64 = await ready(c, k + 1)  // la frame de ready est un champ de celle-ci
        s += v
    }
    return s
}

var t: sum_ready.frame = sum_ready(c, n)  // ne lance rien : l'état 0 et les paramètres
var r: Option<u64> = poll(&t)             // Option.None : pas fini ; Some(v) : fini
```

- **`await until(c)`** devient `while (!(c)) { yield }`. La condition est testée d'abord, et rien
  n'est rangé quand elle tient déjà ; une reprise la teste de nouveau.
- **`await g(x)`** et `y = await g(x)` : la frame de g est un champ de la frame de l'appelant
  (`await1`). Elle y est créée (l'état 0 et les paramètres que g lit au début), puis
  `g__poll(&frame.await1)` est appelé jusqu'à `Some`. Entre deux appels, la main revient à celui
  qui fait `poll`.
- **Chaque point d'attente** range dans la frame les variables vivantes après lui, puis l'état,
  et rend `Option.None`. `return v` rend `Option.Some(v)`. Un `async fn` sans valeur se reprend
  par `poll(&t) -> bool` (vrai : fini).
- **Aucune allocation** : les frames contiennent les frames, toutes les tailles sont connues.
  `cpu-lang layout` montre chaque champ et pourquoi il est là ; `cpu-lang asm` nomme les points
  de reprise en tête de `X__poll`.
- **Refusé** : `await` hors d'un `async fn` ; appeler un `async fn` sans créer sa frame ; un
  `async fn` qui s'attend lui-même (sa frame contiendrait la sienne) ; un `yield` ; un résultat
  struct ou tableau ; une frame copiée.

`std.task` fait tourner plusieurs `async fn` sans valeur sur un seul thread. Le tableau des
tâches est donné par l'appelant : `task_init(&ts)`, `task_add(&ts, &t)` (le compilateur passe
`X__task`, `X__poll` derrière un pointeur de fonction, et l'adresse de la frame), puis
`task_run(&ts)`, qui reprend chacune à son tour jusqu'à la fin de toutes et rend le nombre de
reprises.

Le coût d'une reprise, en cycles :

| | Golden Cove simulé | mesuré | Gracemont simulé | mesuré |
|---|---:|---:|---:|---:|
| `drive` : `poll`, deux `goto` (sum_ready, puis ready) | 31,2 | 15,0 | 19,0 | 19,9 |
| `pingpong` : `task_run`, un appel indirect par tâche | 21,0 | 29,9 | 26,0 | 31,9 |

Sur un P-core, `drive` tourne depuis le LSD ; le modèle le croit borné par les décodeurs (#616).

### Les entrées-sorties par io_uring : `std.uring`

`std.uring` (#207), écrit en cpu-lang sur `async fn` :

```
var r: Ring
uring_init(&r, 64)                          // faux : io_uring refusé (noyau, seccomp, qemu-user)
async fn reader(r: ptr<Ring>, fd: i32, buf: ptr<u8>, n: u64) {
    var got: i64 = await uring_read(r, fd, buf, n, 0)
}
task_add(&ts, &a)                           // des frames de reader, comme pour std.task
uring_run(&r, &ts)                          // les tâches, et le noyau entre deux tours
```

- **Les anneaux** : deux anneaux SPSC partagés avec le noyau. On écrit les requêtes (SQE) dans
  l'un, il écrit les fins (CQE) dans l'autre. C'est le protocole de `std.chan` : un indice de tête
  et un de queue, chacun écrit par un seul côté. Ils sont sur 32 bits, donc publiés par
  `fence(release)` puis une écriture, et lus par une lecture puis `fence(acquire)`.
- **`uring_read`** prend une case (64 requêtes en vol au plus), pose sa SQE, puis attend sa fin
  par `await until`.
- **`uring_run`** reprend chaque tâche à son tour, puis fait **un** appel `io_uring_enter` pour
  toutes les requêtes du tour. Il attend au moins une fin quand des requêtes sont en vol et
  qu'aucune fin n'est à lire. `uring_enters` et `uring_requests` comptent les appels et les
  requêtes.

`examples/uring.cl` (`cpu-lang build`, puis `./uring FICHIER MORCEAU`) lit un fichier de 64 Mio
par `read`, puis par k lecteurs io_uring. Le fichier est dans le cache des pages : c'est le coût
des appels et des copies qui se mesure. P-core, meilleur de 5, ns par morceau :

| fichier sur ext4 | read | k = 1 | k = 2 | k = 4 | k = 8 |
|---|---:|---:|---:|---:|---:|
| morceaux de 4 Kio | 375 | 491 | 424 | 395 | 376 |
| appels système pour 16 384 morceaux | 16 384 | 16 385 | 8 193 | 4 097 | 2 049 |
| morceaux de 64 Kio | 3 685 | 3 686 | 3 610 | 3 682 | 3 630 |

À k = 8, io_uring lit au débit de `read` avec huit fois moins d'appels système. Une requête
seule coûte ≈ 116 ns de plus (l'anneau et la reprise de la tâche). En morceaux de 64 Kio, la
copie domine et tout se vaut.

Sur tmpfs, chaque lecture part dans un thread du noyau (io-wq) : deux changements de contexte par
requête, et 1 101 ns par morceau de 4 Kio à k = 8 contre 678 pour `read`.

### Couper une boucle : `parallel(threads = T, split = S, id = t) for`

`examples/parallel.cl` (#201). Une boucle `for (var i: u64 = lo; i < hi; i += 1)` coupée entre T
threads, écrite en un `scope` et des `spawn` (`cpu-lang expand` le montre) : le corps devient une
fonction `__parL_f(t, args)`, qui relit lo, hi, T et chaque variable de la fonction que le corps
lit (entiers et pointeurs). `stack = N` change la pile des threads (65536 sinon).

| split | les itérations du thread | atomiques par itération |
|---|---|---|
| `static` | un bloc de ⌈(hi − lo) / T⌉ | 0 |
| `dynamic(C)` | des blocs de C, pris par `atomic_add` sur un compteur seul sur sa ligne | 1 / C |
| `guided(C)` | des blocs de (ce qui reste) / 2T, au moins C, pris par un cas | ≈ log |

Le corps est vérifié (#91). Une écriture en mémoire par un pointeur de la fonction va dans la case
de l'itération, `p[i]` ; un pointeur écrit n'est lu qu'en `p[i]`. Une variable de la fonction n'est
pas affectée (chaque thread a sa copie), et un appel ne reçoit pas un de ses pointeurs. Une écriture
entre la prise et la remise d'un `lock` est libre, une atomique aussi. Deux pointeurs vers la même
mémoire ne sont pas vus. `id = t` nomme le numéro du thread (0 à T − 1).

Sur 4 E-cores, un triangle (l'itération i coûte i tours) : 768 000 cycles en `static`, 489 000 en
`dynamic(16)`, 483 000 en `guided(4)`. Des itérations égales et peu chères : `static` 339 000,
`dynamic(16)` 618 000 (les cœurs se disputent le compteur, ce que la co-simulation ne fait pas
payer : #592).

### Couper des tranches : `parallel(threads = T) for (&o, x) in zip(c, a)` (#91)

`examples/parallel_slices.cl`. Les itérateurs sur tranches (`x in a`, `zip`, `zip_shortest`,
`enumerate`, `rev`, un filtre `if`) se coupent aussi : les itérations sont les éléments, de 0 à
`c.len` (le plus petit pour `zip_shortest`), réparties par `split` comme plus haut. Chaque bloc
a..b d'un thread exécute la boucle d'un seul thread, inchangée (vectorisée), sur les sous-tranches
`c[a..b]`, `a[a..b]` : disjointes par construction, donc aucune course, décidé à la compilation.

- Les tranches parcourues ne se nomment pas dans le corps : chaque thread n'en a qu'un morceau.
- On écrit par une place (`&o`), ou par `p[i]`, i l'indice de `enumerate` ; cet indice est celui
  de la tranche entière (le thread lui ajoute le début de son bloc).
- Les autres tranches que le corps lit lui arrivent entières (deux mots, pointeur et longueur).
- Sous `bounds(check)`, l'appelant teste une fois les longueurs égales de `zip`, puis chaque thread
  vérifie comme la boucle le ferait.
- `chunks<k>` n'est pas encore coupé.
- `parallel(...) for i in lo..hi { }` est une boucle comptée, comme `for (var i ...)`, sans option.

La co-simulation de `axpy_4` (4 threads sur 4096 éléments) : aucune ligne ne passe d'un thread à
l'autre. Mesuré, 1 048 576 f32 en trois tranches (12 Mo, depuis la DRAM) : 1 023 000 cycles sur un
P-core, 547 000 sur quatre (1,9 fois mieux) ; sur des E-cores, 1 373 000 contre 1 149 000 (les quatre
E-cores d'un groupe partagent leur L2).

### Réduire en parallèle : `s = sum(i in lo..hi, threads = T) a[i] * a[i]`

`examples/reduce.cl` (#202). L'option `threads = T` (2 à 64) de `sum`, `max`, `min`, `count` : T blocs
égaux, chacun réduit par la boucle habituelle (vectorisée) avec les pointeurs du thread pris au
début de son bloc ; `i` n'y sert que d'indice, `p[i]`. Le résultat du thread t va dans la case t
d'un tableau de l'appelant, à 64 octets de la case t − 1 : jamais deux dans une ligne, où que le
tableau commence. L'appelant combine en arbre, (p0 + p1) + (p2 + p3) : pour un même T, le résultat
flottant est le même d'une exécution à l'autre (le test le refait 20 fois).
### Monter en charge : `@expect(scaling(N) >= S)`

`examples/scaling.cl` (#203). La fonction reçoit son nombre de threads en paramètre
(`parallel(threads = t)`) ; `@data(t = scaling(1, 2, 4, 8))` le nomme avec ses valeurs (la plus grande
sert aux autres simulations). `cpu-lang scale FICHIER` co-simule l'appel pour chaque valeur (un
processus par valeur), `--measure` le mesure aussi ; speedup S(N) = T(1) / T(N), puis deux lois
ajustées sur les points :

```
Amdahl   S(N) = N / (1 + σ (N − 1))                σ : la part qui ne se parallélise pas
USL      S(N) = N / (1 + σ (N − 1) + κ N (N − 1))  κ : le prix des lignes qui passent d'un cœur à l'autre
```

Le diagnostic lit la co-simulation au plus grand N : les spawns (le moment où part le dernier thread)
ou les lignes attendues. `@expect(scaling(4) >= 1.5)` avant `fn` borne le speedup à 4 threads, pour
le simulé et le mesuré (`@expect(gracemont: scaling(4) >= 2.5)` : sur ce cœur seulement). Chaque
spawn coûte ≈ 38 000 cycles, l'un après l'autre : à 4 E-cores, `spread` va 2,9 fois plus vite mesuré,
1,6 fois simulé (la co-simulation ne compte pas la latence des chaînes, #607).

### Plusieurs codes à la fois : `sim` sur un `scope`

`cpu-lang sim examples/mpmd.cl -f pc` simule `pc` **et** les threads de son `scope` ensemble
(#193) : un producteur et un consommateur, chacun sur son cœur (le modèle de son `pin`), avec une
seule mémoire.

- **Co-simulation** : chaque thread a son interpréteur et son horloge. Celui qui est en retard
  avance d'une instruction ; les threads se rencontrent en mémoire dans l'ordre de leurs
  horloges. Une instruction coûte 1 / largeur du cœur. Un load d'une ligne qu'un autre cœur a
  modifiée attend `coherence_latency`, et une opération verrouillée ou un fence attend son coût.
  Une attente active (un index relu en boucle) tourne vraiment.
- **std.thread n'est pas interprété** (mmap, clone3, futex) : un spawn coûte `spawn_cycles` au
  thread qui le fait, et un join `join_cycles`. Mesuré sur un i7-1260P : 38 000 et 18 000 cycles
  sur les P-cores, 58 000 et 29 000 sur les E-cores.
- **L'affichage** : une ligne et une timeline par cœur (█ calcule, ▓ attend une ligne, ▒ noyau,
  · attend ses threads), les lignes reçues, la part du temps à les attendre.
- **`cpu-lang bench`** mesure l'appel entier, threads compris, sur un cœur de ce type par
  thread (taskset), et le compare au total simulé.
- **L'écart publié** (#518, en tête de `examples/mpmd.cl`) : producteur / consommateur +82 %
  (P-cores) et +171 % (E-cores), ping-pong −27 % et −48 %. Le RFO de celui qui écrit, le
  recouvrement des transferts et une latence par couple de cœurs manquent au modèle.

### Ce que les cœurs partagent : L3, DRAM, SMT

`examples/scaling.cl`. Chaque cœur lit son propre tampon (`a.stride`) : pas de ligne commune,
pas de course. Pourtant, N cœurs ne vont pas N fois plus vite dès que les données sortent des
caches privés. Le simulateur, à `@data(threads = N)` :

- partage la **capacité** : un cache commun garde les données de tous, et chacun en a sa part
  (le L3 de 18 Mio pour 12 cœurs ; sur les E-cores, le L2 de 2 Mio d'une grappe de 4) ;
- compte les **liens communs** : une borne `bus` de N × octets par itération / débit du lien
  pour tous. Le débit a été mesuré : DRAM → L3, 21 o/cycle pour les P-cores et 10,5 pour les
  E-cores ; L3 → L2 d'une grappe d'E-cores, 16. Contrat `@expect(bottleneck == bus)` ;
- donne `scaling`, le débit des N cœurs rapporté à celui d'un seul (N = parfait), simulé deux
  fois (seul, puis à N). Contrat `@expect(scaling >= 3.5)`.

| `examples/scaling.cl`, 4 cœurs, cycles par 128 o | P-cores simulé / mesuré | E-cores simulé / mesuré |
|---|---|---|
| `sum_l3_by_4` : 2 Mio chacun | 6,4 / 8,0 à 8,6 (scaling 4) | 32 / 32,3 à 32,6 (bus) |
| `sum_dram_by_4` : 8 Mio chacun | 24,4 / 24,3 à 27,7 (bus) | 48,8 / 47,7 à 48,9 (bus) |

Sur les P-cores, chacun a son propre lien vers le L3 : 4 cœurs y vont 4 fois plus vite qu'un
seul. Les 4 E-cores d'une grappe passent, eux, par un seul lien : 9,4 cycles à 1, 16 à 2, 32 à 4.
La lacune : un cœur seul sur 8 Mio est sous-estimé (6,4 simulés, 12 mesurés sur le P-core ;
8 Mio tiennent dans le L3 au simulateur, pas sur la machine). Le `scaling` de `sum_dram_by_4`
est donc simulé à 1,05, pour 2,0 mesuré. Le SLC du N2 est partagé, mais le débit de ses liens
n'est pas mesuré.

**SMT : `@data(threads = 2, smt = 2)`.** Les deux threads tournent sur un même cœur, comme deux
hyperthreads. Le simulateur partage ses ports et son front-end (borne `smt` : deux fois celle
d'un thread), ses caches (chacun en a la moitié, liens compris), et ne fait pas voyager les
lignes entre eux (une seule L1). La latence d'une chaîne reste celle d'un thread seul.

| SMT sur un P-core | seul (mesuré) | deux threads simulé / mesuré |
|---|---|---|
| `ports_smt` : 5 add indépendants | 1,08 | 2,0 / 2,36 : deux threads ne font pas plus qu'un |
| `chain_smt` : une chaîne de mul | 3,46 | 3,0 / 3,57 : le double du débit d'un cœur |
| `add_smt` : `atomic_add` sur une cellule commune | | 36 / 37, contre 72 à 76 entre deux cœurs |

Gracemont et le N2 n'ont pas de SMT : les deux threads y tournent sur deux cœurs, en simulation
comme au banc, et le conseil le signale.

### Constantes, globales, chaînes, tableaux locaux

`examples/data.cl`. Où vit chaque donnée, et ce que coûte d'y accéder, se lit dans l'assembleur :

- **`const N = 16`** : remplacée par sa valeur partout (aucune mémoire), y compris dans une
  taille de tableau, local ou global (`var h: [u64; N]`, `const T: [u8; N] = [...]`).
- **`const POP: [u8; 16] = [...]`, `const MSG = "..."`** : en `.rodata` (une chaîne finit
  par 0). x86 n'a pas d'adressage `[rip + index]` : une fonction qui lit `POP[i]` reçoit à
  l'entrée un pointeur du même nom, `lea POP, [rip + POP]`, qui prend un registre (visible
  dans l'allocation). Écrire dans une constante est une erreur.
- **les valeurs sont des expressions constantes**, pliées à la compilation (aucune
  instruction) : `| ^ & << >> + - * / %`, parenthèses, et les constantes entières du fichier,
  membres d'enum compris, même déclarées plus loin. Une liste peut tenir sur plusieurs lignes :

  ```
  const SUM: [u64; 3] = [
      Op.Li | 1 << 8 | 1000 << 32,     // li r1, 1000
      Op.Add | 1 << 24,                // add r0, r0, r1
      N * 4 - 1,
  ]
  const MASK = (1 << 20) - 1
  ```

  Comme sur la machine, un décalage prend son nombre de bits modulo 64 ; un nom inconnu est
  une erreur (`'Y + 1' n'est pas calculable à la compilation`).
- **`global calls: u64 = 0`** : en `.data` (ou `.bss` s'il vaut 0), lu et écrit en place
  (`add qword ptr [rip + calls], 1`) : une lecture-écriture mémoire par accès, comme une
  variable évincée. Un scalaire global est `u64`/`i64`/`f32`/`f64` ; `const SCALE: f32 = 0.5`
  va en `.rodata` (`vmulss x, x, dword ptr [rip + SCALE]`). Les globales sont exportées
  (`.globl`) : le C les voit.
- **`var h: [u64; 16]`** : sur la pile, adressé depuis rsp (`[rsp + x*8 - 128]`) : dans la
  zone rouge si la fonction n'appelle rien et que tout tient en 128 octets, sinon dans le
  cadre (`sub rsp`). Passé à une fonction, c'est son adresse (`lea rdi, [rsp + 16]`).
- **`a[i]` dans une condition** : contre une constante, lu en place (`cmp byte ptr [MSG + n], 0`,
  `while (MSG[n] != 0)`), sinon chargé d'abord.
- **Une condition compare des expressions** : `while (i < n && a[i] * 2.0 <= limit)`,
  `if ((n & 1) == 1)`, `if (x > 0)` sur un f32 (la constante prend le type d'en face :
  `0.0`). Un côté calculé l'est dans un temporaire au moment du test : `a[i] * 2.0` n'est lu
  que si `i < n` (comme en C). Un **appel** ou une **division entière** passe d'abord par une
  variable (`if (double(k) < n)` → `var __c18_0 = double(k)`), parce qu'il écrit des
  registres que l'allocation doit voir ; dans une boucle, elle est recalculée à chaque tour
  (dans le latch). Après `&&` / `||`, un appel ne serait évalué que si le premier terme ne
  décide pas : c'est une erreur, qui demande de le calculer avant.
- **Littéraux** : une constante prend le type de l'expression : `x * 3 + 1` sur un f32 donne
  `3.0` et `1.0` en `.float` (un FMA), `0.5 + F[0]` est un calcul f32 (pas f64 comme en C).
- **store → load à une adresse calculée** : le simulateur relie chaque load au store en vol
  qui a écrit ses octets (adresses réelles de la trace). `h[x] += 1` (histogramme) : avec
  des octets tous égaux, chaque incrément attend le précédent par la mémoire, 7 c/itér. ;
  avec 16 cases aléatoires, les chaînes se recouvrent (≈1 c/itér.). Un store qui ne couvre
  qu'une partie du load (écrire un octet, relire 8) ne transfère pas : le load attend
  l'écriture (≈+12 cycles, approximatif). Dans une boucle intérieure, chaque exécution du load
  est reliée à son propre store, et la fenêtre compte les instructions exécutées : une GEMM
  naïve (n = 24) analysée à la boucle extérieure est simulée à 1397 cycles, 1495 mesurés. Métriques `store_forwards_per_iter`,
  `forward_fails_per_iter`.
- **renommage mémoire** (Golden Cove, Gracemont) : `mov [rsp - 8], rdx` puis
  `mov rdx, [rsp - 8]` ne coûte aucune latence, le cœur passe le registre au renommage. Mesuré
  (`bench --method tsc`) : avec un `imul` derrière, 2,8 à 3,0 cycles par tour sur Golden Cove,
  comme l'`imul` seul (4,96 contre 4,98 sur Gracemont) ; le simulateur en comptait 9. La règle
  modélisée suit les mesures : un `mov` d'un registre entier, relu à la même base +
  déplacement, sans index. Une opération en place sans registre source l'est aussi
  (`add qword [rsp - 8], 1`, `inc`, `neg`, `shl` d'un immédiat) : répétée, 1,0 cycle par tour
  mesuré et simulé (1,15 sur Gracemont). Avec un registre (`add [rsp - 8], rax`), Golden Cove
  attend le transfert (7,0 à 8,0 cycles mesurés, 7 simulés), pas Gracemont (1,15). Attendent
  aussi `[rdi + r8*8]` (5,97 ; 6) et les vecteurs (`vmovups` d'un `xmm` : 7,96 ; 8). Un spill
  entier ne coûte donc presque rien sur ces cœurs, sauf
  modifié en place par un registre sur Golden Cove ; un spill vectoriel, si. Non modélisé :
  `add r, 1` puis `mov [m], r` puis `add qword [m], 1` (7,6 mesurés, 1,4 simulé). Paramètres
  `memory_renaming` et `memory_renaming_in_place` du modèle.

### Structures

`examples/structs.cl`. Une `struct` est disposée comme en C : chaque champ aligné sur sa
taille, la taille arrondie au plus grand alignement (`struct Item { id: u32, weight: u8,
price: f64 }` : 0, 4, 8, 16 octets au total). `p[i].y` est `[p + i*16 + 4]`, et le coût de
l'adressage se voit :

- **pas de 16 octets** : x86 n'a que les échelles 1, 2, 4 et 8. `i*16` se calcule à part,
  `lea t, [i*2]` puis `[p + t*8 + 4]` : un `lea` par instruction source (partagé par ses
  accès). 12 octets : `lea t, [i + i*2]` puis `*4` ; sinon `mov` + `imul`.
- **pointeur qui avance** : `p += 1` ajoute 16, et `p[0].x` est `[p]`, `p[0].y` `[p + 4]` :
  plus d'index. `step_pointer` : 1,49 c/itér. contre 1,67 pour `step_indexed`.
- **AoS contre SoA** : sommer les `x` d'un tableau de `Particle` tire 16 octets de L2 par
  élément (une ligne de 64 octets ne porte que 4 `x`), contre 4 pour un tableau de `f32` :
  4 fois plus de lignes à faire venir pour la même somme. Le rapport le chiffre en
  **octets utiles** (octets lus ou écrits / octets des lignes touchées : 25 % contre 100 %),
  et un contrat le fixe : `@expect(useful_bytes_ratio >= 0.9)`.
- les champs étroits se lisent comme les éléments étroits (`movzx` pour un `u8`).

- **Champs d'une struct locale** (#393) : dans une fonction qui a une boucle, un champ `u64`,
  `i64`, `f32`, `f64` ou pointeur de `var v: S` devient une variable, `v.len`, quand la boucle s'en
  sert assez. Un appel qui reçoit `&v` est entouré de ses copies, visibles dans l'assembleur
  (`# v[0].len = v.len` avant, `# v.len = v[0].len` après), seulement pour les champs modifiés ou
  relus ; si elles coûtent plus qu'elles ne rapportent (un appel à chaque tour), le champ reste en
  mémoire. `v` entière y reste si son adresse peut être gardée : passée à une fonction `extern` ou
  par pointeur, rangée, rendue, convertie ; de même s'il y a un `@copy` de `v`, un atomique, des
  instructions ou des sauts écrits à la main. Un tableau écrit `[S; 1]` reste en pile : `advise`
  propose de le remplacer.
- **Champ pointeur d'une struct locale** (#484) : `it.p[i]` lit l'élément `i` à travers le pointeur
  `it.p`, comme `it[0].p[i]` ; `it.p[i].x`, `it.p[i] = v` et `&it.p[i]` aussi.
- **Copie d'une struct entière** : jamais silencieuse, et comptée. `p[i] = q[j]` est une erreur
  qui en dit le coût (`copie une struct Big entière : 56 octets, 3 load(s) et 3 store(s) (32 o + 16 o +
  8 o). Écris @copy sur la ligne d'avant pour l'accepter`). Avec `@copy` sur la ligne d'avant,
  la copie se fait par morceaux, le plus large d'abord (ymm 32 o, xmm 16 o, puis 8 / 4 / 2 / 1 o
  par un registre général, bourrage compris), et le rapport l'annonce :
  `# 19: @copy p[i] = q[i + 1]  [struct Big : 56 o en 3 morceau(x), 32 o + 16 o + 8 o]`.
  Le rapport de la boucle liste les copies qu'elle fait (ligne `copies`), et
  `@expect(copies_per_iter == 0)` garantit qu'elle n'en fait aucune (sur x86-64 et aarch64).
- **Coût par construction** : le haut niveau ne cache pas ce qu'il coûte. Le rapport d'une
  boucle a une ligne `coût par construction`, une entrée par sorte de construction qu'elle
  contient : tests de bornes (`bounds(check)`, `index<..> check`), tests de débordement
  (`overflow(check)`) et copies de structs (`@copy`). Le coût est mesuré, pas estimé : la
  boucle est analysée une seconde fois sans les instructions de la construction (la mémoire
  comprise), et le coût est la différence, `tests de débordement (4 instr.) : 1.16 c/itér.`
  sur 3 cycles. Une construction cachée derrière le goulot coûte 0 : des tests de bornes dans
  une boucle limitée par la mémoire, `tests de bornes (2 instr.) : 0.00 c/itér.`. Chaque coût
  est un contrat, nul sans la construction : `@expect(checks_cycles_per_iter <= 0.2)`,
  `overflow_cycles_per_iter`, `copies_cycles_per_iter`.
- **Appels indirects comptés** : `@expect(indirect_calls_per_iter == 0)` garantit que la
  boucle n'appelle rien par un pointeur de fonction (`call rax`, `blr x9`) ni ne saute par la
  table d'un `match` (`jmp r10`, `br x16`). Leur coût n'est pas mesuré : la fonction appelée
  n'est pas simulée.
- **Struct par valeur dans une fonction** : `var best: Item` réserve la struct dans le cadre
  de pile (un tableau d'un élément, `best[0]` dans l'assembleur) ; `best.price` se lit et
  s'écrit en place (`vmovsd xmm0, [rsp - 16]`), la struct n'est jamais chargée entière dans
  des registres. La remplir ou la recopier est une copie comme une autre, donc annotée :
  `@copy` puis `best = p[i]`, `@copy` puis `out[0] = best`. `var best: Item = p[0]` est
  refusé (la copie y serait implicite).
- **Struct passée ou renvoyée par valeur** : `fn f(it: Item)`, `-> Item`, `g(best)` passent
  par adresse ; l'appelé ne copie que ce qu'il modifie (voir « Structs passées et renvoyées
  par valeur » plus bas). `var best: Item = g(p)` écrit directement dans `best`.

### Structs imbriquées

```
struct Vec2 { x: f32, y: f32 }
struct Body { tag: u8, pos: Vec2, vel: Vec2, mass: f64 }    // 32 o

b[i].pos.x = b[i].pos.x + b[i].vel.x * dt    // [b + i*32 + 4] : un seul décalage
var v: ptr<Vec2> = &b[i].vel                  // l'adresse de la struct intérieure
```

Une struct contenue par valeur est disposée comme en C : alignée sur son propre alignement,
ses champs à plat dans ceux de l'extérieure (`pos.x` à 4, `vel.y` à 16). L'accès ne coûte rien
de plus qu'un champ simple, le décalage est additionné à la compilation. `cpu-lang layout`
montre les champs aplatis et les trous (3 o après `tag`, que l'alignement de `Vec2` impose, puis
4 avant `mass`). L'ordre des déclarations est libre ; une struct qui se contient elle-même par
valeur, directement ou non, est une erreur (`A -> B -> A`), un `ptr<A>` brise le cycle. Une
struct intérieure entière se copie avec `@copy`, vers une autre ou vers une variable struct
(`@copy` puis `t = b[i].pos`, `b[i].pos = b[j].vel`) : `[struct Vec2 : 8 o en 1 morceau(x)]`,
un seul `mov` de 8 octets aller et retour ; sans `@copy`, une erreur dit ce que la copie coûte.
Ailleurs elle n'est pas une valeur (`z = p[0].pos` : choisis un champ) ; son adresse en est une.

### Champs tableaux

```
struct Tampon { tete: u64, data: [u64; N * 2], pts: [Vec2; 4] }

r[0].data[i] = v              // r: ptr<Tampon>   mov [r + i*8 + 8], v
t.pts[i].y                    // var t: Tampon
total(r[0].data, n)           // seul : un ptr<u64> vers le premier élément
somme(t.data[..])             // t locale : la tranche de ses éléments
```

Le tableau est dans la struct, posé comme en C ; sa taille est une expression constante. Lire ou
écrire un élément est un seul accès sur x86-64, sans instruction d'adresse en plus. Sur aarch64, qui
n'additionne pas une base, un indice et un décalage dans une adresse, un `add` précède l'accès si
l'indice est variable. Pour `p[i].data[j]`, deux indices variables, l'adresse `&p[i].data` est
calculée d'abord.

Les éléments sont des entiers, des flottants, des `ptr<T>`, des `enum`, des types distincts ou des
structs ; pas de tableau de tableaux. Un indice constant hors du tableau est une erreur, un
indice variable n'est pas vérifié. `r.data = ...` est refusé : écris les éléments un par un, ou
copie la struct avec `@copy`. Une boucle `for i in` ou une réduction demande un pointeur :
`var d: ptr<u64> = t.data`.

### Structs passées et renvoyées par valeur

```
fn dot(a: Vec2, b: Vec2) -> f32 { return a.x * b.x + a.y * b.y }   // lues en place
fn scaled(v: Vec2, k: f32) -> Vec2 { v.x = v.x * k ... return v }   // v modifiée : copiée
var b: Vec2 = scaled(a, 3.0)                                         // écrite directement dans b
@copy
p[i].pos = add(p[i].pos, scaled(p[i].vel, dt))
```

L'appel est réécrit comme un compilateur le ferait, et le listing le montre :

- **un paramètre struct passe par son adresse.** Un appelé qui ne fait que le lire le lit chez
  l'appelant : `dot` fait 4 accès `[a]`, `[a + 4]`, `[b]`, `[b + 4]`, aucune copie. Un appelé qui
  le modifie, ou prend son adresse, le copie d'abord dans son cadre (`[v_in]` → `[rsp - 8]`) :
  la copie qu'une valeur impose, faite une fois, là où elle sert. **Au-delà de 16 octets, cette
  copie s'écrit** dans la déclaration, `fn f(v: Big copy)`, sinon c'est une erreur qui en dit le
  coût (`f : v est modifié, donc recopié à l'entrée : struct Big, 32 octets, 1 load(s) et 1
  store(s) (32 o). Écris `v: Big copy` pour l'accepter`). Jusqu'à 16 octets (un `xmm`, ou deux
  registres), elle se fait sans un mot, et se compte comme les autres. `copy` sur un paramètre
  que l'appelé ne fait que lire est refusé (il n'y a pas de copie), de même que sur un type
  qui n'est pas une struct.
- **un résultat struct est écrit là où l'appelant le veut**, par un premier paramètre caché
  `ret_out` (le `sret` de System V) : `var b: Vec2 = scaled(a, 3.0)` passe `&b`,
  `@copy p[i].pos = f(...)` passe `&p[i].pos`. Pas de temporaire ni de seconde copie, sauf si
  la destination est aussi un argument (`c = add(c, a)` : un temporaire, puis la copie).
  Dans la condition d'une boucle, `while (total(mk(i)) < 30)`, la struct est recalculée avant
  chaque test.
- un appel à résultat struct passé à un autre (`add(x, scaled(v, k))`) va d'abord dans une
  variable ; utilisé dans une expression (`1 + g(p)`), c'est une erreur : range-le d'abord.

C'est la convention du langage, pas celle de System V, qui passe jusqu'à 16 octets dans des
registres : une `extern fn` avec une struct par valeur reste une erreur.

### Pointeurs de pointeurs : `ptr<ptr<u8>>`, `argv`

```
fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var a: ptr<u8> = argv[1]          // mov rax, [argv + 8] : un élément de 8 octets, une adresse
global WORDS: [ptr<u8>; 3]            // un tableau de chaînes
var back: ptr<ptr<u8>> = ptr<ptr<u8>>(raw)
```

Un pointeur est un élément comme un autre, de 8 octets : `ptr<ptr<T>>` à toute profondeur,
tableaux de pointeurs, conversions et `size_of(ptr<ptr<u8>>)`. `main(argc, argv)` reçoit les
arguments de la ligne de commande (testé : un exécutable construit puis lancé).

### Tranches : `slice<T>`

```
@data(a.len = 1024)
fn total(a: slice<f32>) -> f32 {      // a → rdi:rsi (a_ptr, a_len) ; x0:x1 sur aarch64
    var s: f32 = 0
    var i: u64 = 0
    while (i < a.len) {               // cmp i, a_len
        s += a[i]                     // [a_ptr + i*4], sans vérification
        i += 1
    }
    return s
}

fn tail(a: slice<f32>, k: u64) -> slice<f32> {
    return a[k..]                     // rax = &a_ptr[k], rdx = a_len - k
}

extern fn write(fd: i32, s: slice<u8>) -> i64   // write(fd, buf, count) : l'ABI C de la paire
var hello: slice<u8> = "salut"        // longueur constante : hello.len vaut 5 partout
```

Une tranche est une paire (pointeur, longueur), et rien d'autre : deux variables `a_ptr` et
`a_len`, visibles dans l'allocation du rapport. Elle passe dans deux registres consécutifs et
revient dans `rax:rdx` : c'est l'ABI C de la plateforme pour `struct { T *ptr; size_t len; }`,
donc un `extern fn` la reçoit comme C l'attend.

- `a.len` se lit seulement ; `a.ptr` est le pointeur ; `a[i]` n'est pas vérifié.
- `a[lo..hi]`, `a[lo..]`, `a[..hi]`, `a[..]` : sur une tranche, un `ptr<T>` (la fin est alors
  obligatoire) ou un tableau `[T; N]` (la fin vaut N) ; `slice(p, n)` ; une chaîne littérale.
- une tranche locale jamais réaffectée, de longueur constante, n'a pas de variable de longueur.
- `@data(a.len = …)`, `@data(a = uniform(0, 9))` décrivent ses deux parties.
- un appel peut encore donner la tranche en deux arguments, `f(p, n)` pour
  `f(a: slice<u8>)`, quand leur nombre le dit : mêmes registres, mêmes appelants.
- aucune conversion implicite entre tranche et pointeur ; une tranche dans une
  struct ou une union (#296) y occupe 16 octets, l'adresse puis la longueur : `t = p[i].texte` la
  lit, `p[i].texte = s[1..]` l'écrit, `p[i].texte.len` et `p[i].texte[j]` se lisent sur place.

**Page protégée.** `cpu-lang test` appelle aussi une fois chaque fonction à tranches qui a un
`@data`, chaque tranche placée pour finir exactement contre une page `mprotect(PROT_NONE)` :
lire ou écrire `a[a.len]` plante, et le test le dit, même sans vérification dans le code.

```
✔ @data total  (g.cl:1)
✘ @data overrun  (g.cl:12)  accès après la fin de 'a' (a.len = 1000), 0 o plus loin
✔ @data aligned  (g.cl:24)  'b' : 7 o avant la page protégée (align)
```

Un `align` déclaré est respecté : l'écart qu'il laisse avant la page est signalé (un
dépassement de moins de cet écart passe). `--no-guard` saute ces appels. `bench` ne protège
rien : coller la fin à une page déplacerait le début, donc l'alignement et les ensembles de
cache, et les mesures ne seraient plus comparables. Dans la simulation et dans `bench`, le
tampon d'une tranche fait exactement `a.len` éléments (sans `a.len` dans `@data` : la plus
grande valeur donnée, comme les autres tampons).

**Vérification des bornes.** `@bounds(check)` sur une fonction, `bounds(check) { }` ou
`bounds(off) { }` sur un bloc : chaque `a[i]` est d'abord comparé à `a.len`.

```
@bounds(check)
fn get(a: slice<u32>, i: u64) -> u32 {
    return a[i]             // cmp rdx, rsi ; jae .Lget_cold0 (macro-fusionnés, jamais pris)
}                           // .Lget_cold0: ud2   (brk #1 sur aarch64), après le code
```

Le saut est déclaré jamais pris : il coûte une uop fusionnée par accès, sans mauvaise
prédiction, et `@expect(checks_per_iter == 0)` compte ceux qui restent dans une boucle. Sous
`cpu-lang test`, le piège devient un appel au harnais qui dit où, et avec quoi :
`ligne 39 : indice 4 hors de la tranche (longueur 4), bounds(check)`.

**Sous-tranches** (#696). Sous `bounds(check)`, `a[lo..hi]` sur une tranche ou un tableau est
vérifié aussi : d'abord `hi <= a.len`, puis `lo <= hi`. Le second test attrape aussi un `hi`
qui a débordé, puisqu'il est alors plus petit que `lo`. Chacun est prouvé comme un raffinement
(Fourier-Motzkin, puis le SMT), sinon testé, et décidé à la compilation quand les deux côtés
sont des constantes (`a[1..5]` sur un `[u64; 4]` : une erreur). `a[lo..]` ne teste que
`lo <= a.len`, `a[..hi]` que `hi <= a.len`. Le rapport le dit, et le harnais montre la borne
fautive : `indice 10 hors de la tranche (longueur 8)` pour `a[4..10]`.

```
@bounds(check)
fn cut(a: slice<u64>, k: u64, n: u64) -> slice<u64> {
    return a[k..k + n]      // k + n <= a.len testé, k <= k + n testé
}

@bounds(check)
fn rest(a: slice<u64>, k: u64) -> slice<u64> {
    if (k <= a.len) {
        return a[k..]       // k <= a.len prouvé par le if : aucun test
    }
    return a[..0]
}
```

Sur un `ptr<T>`, la fin n'a pas de longueur à laquelle se comparer : c'est l'affaire de
`unsafe` (voir « Opérations brutes sur pointeur »).

**Vérifications retirées quand elles sont prouvées**, par des règles fixes, et le rapport
de chaque boucle dit pour chaque accès ce qui a été fait :

| règle | forme | ce qui reste |
|---|---|---|
| R1 | `while (i < a.len)` (ou `sum(i in 0..a.len)`), `a[i]` lu avant toute écriture de `i` dans le tour | rien |
| R2 | `while (i < n)`, `a[i + k]` (k ≥ 0 constant, `n` inchangé dans la boucle) | un test avant la boucle : `n + k <= a.len` si elle tourne |
| R3 | indice constant, longueur constante | rien, ou une erreur de compilation |
| R4 | `a[k]`, `k: index<lo..hi>`, longueur constante au moins `hi` | rien |
| R5 | `a[e]` où `e < a.len` découle des raffinements et des tests autour (voir « Types raffinés ») | rien |
| R6 | `a[e]` dans une condition (`while (i < n && a[i] != x)`, un `if` composé) : `e < a.len` découle de ce qui précède dans la chaîne de `&&` (#696) | rien |

Un accès lu ou écrit comme vecteur (`var v: f32x8 = a[i]`, `a[i] = v`) couvre `a[i..i + 8]` :
il est prouvé ou testé sur sa dernière voie, `a[i + 7]`, et non par R1/R2, qui ne connaissent
qu'un élément (#710).

Une condition de boucle `i < n && ...` sert aussi à R1 et R2 pour le corps : le corps ne tourne
que si chaque côté est vrai. Un accès dans une condition que rien ne prouve reste refusé
(aucun test n'y tient) : range-le d'abord dans une variable.

Un test sur une somme (`i + w <= n`) devient un fait quand la somme ne peut pas déborder :
ses termes sont bornés par les faits connus, et la longueur d'une tranche reste sous 2^62
(elle décrit de la mémoire). Dans `while (i + w <= n)`, où `i` n'est écrit qu'une fois par
tour par `i += k` (`k` constant) et où `w` et `n` ne changent pas, `i <= n + k` à chaque test.
La somme est alors exacte, et `s[i + j]` avec `j < w` est prouvé. Après
`if (n == 0) { return }`, un `n` non signé vaut au moins 1.

Invariants de compteurs (#696) : dans `while (i < n)`, où `i += 1` et `x += d` (`d` vaut 0 ou 1,
`u64(c)`) sont chacun une instruction du corps, sans `if` autour ni `break`, `continue` propres,
`x <= i` à l'entrée reste vrai à chaque test et après la boucle, et chacun reste au moins sa
valeur d'entrée. Un compteur seulement baissé par `x -= k`, premier dans son bras d'un `if`
dont la condition prouve `x >= k` (`if (start > 0) { start -= 1 ... }`), reste au plus sa valeur
d'entrée (`n / 2` compte pour `n`). Après `x -= k`, `x >= k` connu, chaque fait sur `x` vaut pour
`x + k`. Après un accès `a[k]` testé, `k < a.len` est un fait jusqu'à l'écriture de `k`.

Après `while (i < n && ...) { ... i += 1 }`, où `i` n'est écrit que là, `n` ne change pas et
`i <= n` à l'entrée : `i <= n`. Un `if (i == n) { return }` laisse alors `i < n` (`i != n` et
`i <= n`), et le `a[i]` qui suit est prouvé :

```
while (i < n && a[i] == b[i]) {   // R6
    i += 1
}
if (i == n) {
    return 0
}
return a[i] < b[i]                // R5 : i < a.len prouvé (i < n, n <= a.len)
```

```
│   vérifications   a[i] (l. 21) : R2 : un test avant la boucle (n <= a.len)
│            a[i + 1] (l. 21) : R2 : un test avant la boucle (n + 1 <= a.len)
│   vérifications   a[i * 2] (l. 34) : gardée : indice non affine en i
```

Sinon la vérification reste dans le tour, avec sa raison : indice non affine, après
l'écriture de `i`, borne modifiée dans la boucle, `do-while` (le premier tour n'est pas
testé), hors d'une boucle sur la tranche. Le test de R2 échoue avant la boucle même si un
`break` l'aurait arrêtée à temps : c'est le prix d'aucune vérification par tour.

Refusés, avec un message : un `a[i]` dans la condition d'une boucle ou dans une condition
composée (`&&`, `||` : le vérifier avant l'évaluerait même quand le côté gauche l'évite) ;
dans une boucle générée (`sum`, `for i in lo..hi`), un indice autre que `i + k`.

### Itérateurs : `for x in a`, `zip`, `enumerate`

```
s = sum((x, y) in zip(a, b), unroll = 4) x * y    // la boucle de dot_sum, mêmes cycles (4,00)
for (&o, x) in zip(c, a), unroll = 2 {            // o est la place c[i] : o = ... l'écrit
    o = x * 2.0
}
for (i, x) in enumerate(a) {                      // i est l'indice
    if (x > lim) { found = i ; break }
}
for x in a { s += x }                             // x est a[i], une valeur
```

Un itérateur n'existe pas à l'exécution : il se déplie avant tout le reste en une boucle sur
un indice, selon une table fixe, et le rapport dit laquelle (une ligne par itérateur) :

| forme | devient |
|---|---|
| `sum`, `max`, `min`, `count` sur un itérateur | la réduction générée sur `0..n` (options : unroll, tail) |
| `for` dont le corps n'affecte que des éléments (`o = ...`) | la boucle vectorisée `for i in 0..n` (options : unroll, tail) |
| tout autre `for` | une boucle scalaire `for (i = 0; i < n; i += 1)`, sans option |

`n` est `a.len`. `zip` exige des longueurs égales : testées avant la boucle sous
`bounds(check)` (`ligne 27 : zip de longueurs différentes (5 et 4)` sous `cpu-lang test`),
supposées sinon, sans test quand elles sont prouvées (`a: slice<T, n>`, `b: slice<T, n>`,
voir « Types raffinés ») ; `zip_shortest` prend la plus petite, une fois avant la boucle et sans
branchement (`min(a.len, b.len)` : `cmp` + `cmova`). Chaque élément lu ou écrit est `a[i]` avec
`i < n <= a.len` : aucune vérification dans le tour (R1), `checks_per_iter == 0`. Un nom lié
est une valeur : `x = ...` est une erreur qui propose `&x`. Les formes f32 restent propres à
x86 (vecteurs de 256 bits), comme les boucles générées qu'elles deviennent ; les formes
entières tournent aussi sur aarch64.

#### Filtres : `if` après l'itérateur

```
s = sum(x in a if x > 0.0, unroll = 4) x          // vcmpps + vandps : aucun branchement
s = sum(x in a if x > lim) x                      // entiers : cmp + cmov (csel sur aarch64)
k = count(x in a if x > 0.0) x < 3.0              // deux masques, vpand
k = count(x in a if x > 0.0)                      // le filtre est ce qu'on compte
for (&o, x) in zip(c, a) if x > 2.0 { o = 2.0 }   // boucle scalaire, un if par élément
```

Dans une réduction, le filtre devient un masque et l'élément écarté vaut 0 : `(x > 0) & x`
sur des flottants, les deux masques combinés pour `count`. Sur des entiers, l'élément est
chargé une fois et la comparaison lit le registre : `mov r, [a + i*8]`, `xor z, z`,
`cmp r, lim`, `cmovbe r, z` (`ldr`, `cmp`, `csel r, r, xzr, hi` sur aarch64). Une première
forme, `x & (0 - (x > lim))`, rechargeait l'élément et passait par `setcc`, `neg`, `and` :
3,67 cycles pour deux éléments sur Golden Cove, contre 2,51 avec `cmov`. Pas de branchement,
donc pas de mauvaise prédiction quelle que soit la répartition des données. Un `for` filtré
reste une boucle scalaire avec un `if`.

Refusé, avec la raison :

| écrit | message |
|---|---|
| `max(x in a if ...)`, `min(...)` | pas d'élément neutre pour les voies écartées (−inf en mémoire) : pas encore |
| `for ... if ..., unroll = 2` | une écriture filtrée ne se vectorise pas (store masqué ou compaction) |
| `sum(x in a if x > f(a)) x` | double parcours : `f(a)` lit toute la tranche à chaque élément |
| `i in 0..n if ...` | un filtre porte sur un itérateur |
| `collect(a)`, `sort(a)`, `flat_map(a)` | allocation cachée, plusieurs passes, nombre d'éléments inconnu |

#### Recherches et pli : `find`, `any`, `all`, `fold`

```
i = find(x in s) x == c                  // l'indice du premier, s.len sinon : c'est str_find
r = any(x in a) x < 0.0                  // bool
r = all((x, y) in zip(a, b)) x == y      // deux tranches, un vecteur de chaque par test
h = fold(x in a) h * 31 + x              // dans l'ordre, depuis la valeur de h avant
```

Une recherche devient la boucle `@vectorize while` : `find` et `any` tournent tant que
l'élément ne correspond pas (la comparaison inverse), `all` tant qu'il correspond ; `any` donne
`i < a.len`, `all` donne `i == a.len`. Une constante, ou une expression, est calculée une fois
dans une variable, que `@vectorize` diffuse. `str_find` s'écrit maintenant en une ligne : même
assembleur sur x86 et aarch64, mêmes cycles (1,79 par 32 octets sur Golden Cove). Quand le
type ou la comparaison n'a pas de forme vectorielle (`u64`, ou `<` sur des octets), la boucle
reste scalaire et le rapport le dit (`while scalaire (u64, <= : pas de comparaison
vectorielle)`). Sur des flottants, l'inverse de `x > 0` est `x <= 0` : un NaN arrête la
recherche comme s'il correspondait.

`fold` garde l'ordre des éléments, un par un, là où `sum` réassocie (plusieurs accumulateurs,
des vecteurs). Le résultat est exactement celui de la boucle scalaire, et son coût est la
chaîne à travers l'accumulateur, visible par `carried(h)` : `s = fold(x in a) s + x` sur des
f32 coûte 2 cycles par élément sur Golden Cove (la latence de `vaddss`), contre une fraction de
cycle pour `sum`. Une option (`unroll`) est une erreur : elle changerait l'ordre. Un filtre
`fold(x in a if x < 10)` devient un `if`.

#### Par vecteurs, à rebours, compacté : `chunks`, `rev`, `compact`

```
for (&o, v) in chunks<8>(c, a) { o = v * v }      // f32x8 par tour, reste masqué
for v in chunks<8>(a), tail = none { acc = acc + v }
h = fold(x in rev(a)) h * 3 + x                   // de la fin au début
k = compact(x in a if x > lim, into = out)        // les retenus en tête de out, k = combien
```

`chunks<k>(a, b, ...)` donne des vecteurs entiers (`f32x8` pour `chunks<8>` de `f32`) ; les
tranches avancent ensemble et ont la même longueur, comme avec `zip`. Le corps calcule sur
des vecteurs, ses accumulateurs compris. Le reste (moins de k éléments) repasse une fois sous
un masque (`tail = mask`, défaut) : `vmaskmovps` ne lit ni n'écrit rien après la fin. Avec
`tail = scalar`, le reste passe un élément à la fois, le corps sur des scalaires (`vmovss`,
`vmulss`) : seulement quand le corps ne touche que ses noms et des scalaires ; un accumulateur
`f32x8` est refusé (`le corps lit 'acc' (f32x8)`), un élément seul ne s'y combine pas. Avec
`tail = none`, la longueur doit être un multiple de k : testé avant la boucle sous
`bounds(check)` (`chunks : longueur 6, pas un multiple de 4`), supposé sinon. NEON n'a pas de
chargement masqué : sur aarch64, `chunks<4>` (`f32x4`) avec `tail = none` ou `scalar`. `break` et
`continue` sont refusés (le reste masqué refait le corps).

`rev(a)` parcourt de la fin au début : `i = a.len ; while (i > 0) { i -= 1 ; ... }`, une
boucle scalaire. Pour `sum`, `max`, `min`, `count`, `any`, `all`, l'ordre ne change rien, la
boucle reste celle de l'avant. `k = find(x in rev(a)) x == c` donne l'indice du dernier élément
qui correspond (`a.len` sinon, comme `find`) : une boucle scalaire de la fin qui s'arrête au
premier trouvé, avec la comparaison écrite (un NaN ne correspond pas).

`compact` range les éléments retenus au début de `out` et rend leur nombre. Sur des entiers,
sans branchement : `out[k] = x` est écrit à chaque tour et `k` avance du résultat de la
comparaison (`cmp`, `seta`, `add`) ; l'élément suivant écrase un élément écarté. Sur des
flottants, un `if` par élément. `out` doit avoir `a.len` places : testé avant la boucle sous
`bounds(check)` (`compact : 3 places pour 10 éléments`), supposé sinon ; aucun test dans la
boucle.

Sur des `f32`, `via = permute` compacte 8 éléments par tour sans branchement, par une table de
permutations AVX2 :

```
k = compact(x in a if x > lim, into = out, via = permute)
    vmovups ymm4, [a + i*4]        // 8 éléments
    vcmpps  ymm5, ymm4, lim, 14    // x > lim : un masque
    vmovmskps r9, ymm5             // 8 bits
    popcnt  rsi, r9                // combien sont retenus
    vmovups ymm6, [table + r9*32]  // la permutation : les voies retenues d'abord
    vpermps ymm4, ymm6, ymm4
    vmovups [out + k*4], ymm4      // 8 écrites, les rsi premières comptent
    add     k, rsi
```

La table fait 8 Kio de `.rodata` (256 lignes de 8 indices), ajoutée au module quand une
fonction s'en sert ; le reste (moins de 8) passe par la boucle scalaire. Simulé sur
1000 éléments : 2,17 cycles pour 8 sur Golden Cove (0,27 par élément) et 4,53 sur Gracemont
(0,57), contre 1,51 et 1,60 cycle **par élément** pour la forme scalaire, dont la simulation
suppose en plus le `if` bien prédit. Le corps doit être l'élément lui-même et le filtre
`x OP clé`.

### Pointeurs de fonction : `fn(u64, u64) -> u64`, `&f`

```
global PRIMS: [fn(u64, u64) -> u64; 3]      // une table de primitives, 8 o par entrée
PRIMS[0] = &add                             // lea rax, [rip + add]
var f: fn(u64, u64) -> u64 = PRIMS[op]
acc = f(acc, i)                             // call r13 : un appel indirect
```

Un type `fn(...) -> T` est une adresse de 8 octets : variable, paramètre, élément de tableau.
`&f` prend l'adresse d'une fonction du programme ; une variable de ce type s'appelle comme une
fonction, et les arguments suivent System V comme pour un appel direct. Ce que coûte
l'indirection se lit dans l'assembleur :

- **l'appelé est inconnu** : tous les registres caller-saved sont perdus, comme pour la libc.
  Dans une boucle, `acc`, `i` et `n` passent en callee-saved (`push rbx` ... à l'entrée) ;
  avec un appel direct, seuls les registres que la fonction écrit vraiment comptaient.
- **l'adresse elle-même** : appelée dans son registre (`call r13`) si aucun argument ne
  l'écrase ; arrivée dans un registre d'argument (`apply(h, x, y)` : `h` dans `rdi`, que
  prend `y`), elle passe d'abord par `r11` (`mov r11, rdi` puis `call r11`), dans la même
  copie parallèle que les arguments.
- **la prédiction** : `call r13` est un saut indirect, prédit par le BTB / ITTAGE comme le
  `jmp` d'une table de sauts.
- **vérifié** : `var h: fn(u64) -> u64 = &add` avec `add` à deux paramètres est une erreur ;
  `&puts` aussi (une fonction de la libc passerait par la GOT, non gérée).
- **simulé** : chaque fonction du programme a une adresse (`&f`), les stores de 8 octets
  sont retenus à toute adresse connue (`PRIMS[0] = &add` avant la boucle), et `call r11`
  va à la fonction que désigne la valeur du registre. Les cibles possibles sont les
  fonctions dont le programme prend l'adresse ; chaque appel est un événement du
  prédicteur indirect, comme le `jmp` d'un `match` :

  ```
  23   call f  [3 cible(s) ; colonne : part de la plus fréquente]   données   33%   0.5%
  ```

  `PRIMS[i % 3]` alterne add, mul, sub : la rotation est apprise (0,5 % de mauvaises
  prédictions). Mesuré (`bench --method tsc`, 100 000 itérations) : 9,93 cycles sur
  Golden Cove pour 10,00 simulés ; la division `i % 3` borne la boucle, l'appel et son
  retour passent dans son ombre. Une table jamais remplie, ou une adresse qui n'est pas une
  fonction, est signalée plutôt que devinée.

### Pointeurs : accès chaînés et adresses

```
struct Node { value: i64, next: ptr<Node>, kids: ptr<u32> }   // ptr<Node> dans Node : permis

v = p[0].next[0].next[0].value     // chaque maillon : un chargement dépendant
p[i].kids[j] = x                   // aussi comme cible
bump(&count)                       // l'adresse d'une variable
var q: ptr<i64> = &p[i].value      // d'un champ ; &p[i] : d'un élément ; &G : d'une globale
```

- **chaîne** : le pointeur de chaque maillon est d'abord chargé dans sa variable, et
  l'assembleur le montre (`# 16: __c16_0 = p[0].next` puis `mov rax, [rdi + 8]`,
  `mov rcx, [rax + 8]`, `mov rax, [rcx]`). L'adresse d'un chargement vient du précédent :
  c'est une chaîne de latences (5 cycles par maillon en L1 sur Golden Cove, bien plus hors
  cache), que ni le réordonnancement ni le préchargement ne raccourcissent, celui des listes
  chaînées. Indexer un champ qui n'est ni un `ptr<T>` ni un
  tableau est une erreur.
- **pointeur plié** (règles de x86-64) : `var e: ptr<f32> = ptr<f32>(u64(p) + n - 16)` ne prend ni
  instruction ni registre si `e`, `p` et `n` ne changent plus et si `e` ne sert qu'à des accès :
  `e[0]` s'écrit `[p + n - 16]`. L'assembleur le note `f32@p[n - 16]`, et `cpu-lang check` liste
  ces pointeurs. Avec un indice comme `n`, seulement hors des boucles et sans appel : dans une
  boucle, une adresse à deux registres coûte plus cher. Sous gdb, `e` n'a plus d'emplacement.
  Sur aarch64, dont les adresses n'ont pas `base + indice + constante` : seulement si `e` n'est lu
  ou écrit qu'une fois, ou pour `p + 16` à des places constantes.
- **`&x`** sur une variable locale ou un paramètre : la variable vit **en mémoire**, à une
  place fixe du cadre, pour toute la fonction (`lea rdi, [rsp]`). Chaque lecture devient un
  chargement, chaque écriture un store, et l'annotation le dit : `['count' vit en mémoire :
  son adresse est prise, chaque lecture est un chargement]`. Un paramètre est recopié de son
  registre dans la pile à l'entrée.
- **`&p[i].f`, `&p[i]`** : le `lea` de l'opérande mémoire, sans accès
  (`lea rax, [rdi + rcx*8]`). **`&G`** : `lea r, [rip + G]` ; un tableau global est déjà
  son adresse.
- `&x` est de type `ptr<T>` (T, celui de x) : `var q: ptr<u32> = &p[0].value` sur un
  `i64` est une erreur. Une conversion explicite (`u64(&x)`) reste possible.
- **indice calculé** : une adresse x86 ou arm64 prend un registre fois une constante (`i`,
  `i + k`, `k*i + c`). Un autre indice (`a[idx[i]]`, `d[v[0].len]`, `a[i * j]`) est d'abord
  calculé dans sa variable, et l'assembleur le montre (`# 15: __c15_0 = v[0].len` puis
  `mov [d + __c15_0*8], x`). Dans la condition d'une boucle, il est relu à chaque test. Après
  `&&` ou `||`, il n'est lu que si les termes d'avant ne décident pas (voir plus bas, les
  appels) : `i < n && a[idx[i]] > 0` ne lit `idx[i]` que quand `i < n`.
- **somme d'indices** (`a[i + j]`, `a[i + j - 1]`, `a[i - j]`, #387) : une adresse x86 n'a qu'un
  index en plus de sa base, donc la somme est calculée à l'adresse même (`lea t, [i + j]`, puis
  `[a + t*4]`), une fois par instruction : `a[i + j] += 5` additionne une fois. Elle ne lit pas la
  mémoire : elle est permise après `&&`.
- **un appel rangé ailleurs que dans une variable** (`v[0].len = f(x)`, `w.data = alloc(n)`) :
  l'appel est fait d'abord, dans sa variable, puis le résultat est stocké.

### Une VM à bytecode : switch ou code threadé (`examples/vm.cl`)

Un interpréteur lit un opcode, saute à son code, recommence : tout se joue sur la prédiction
du saut indirect. `examples/vm.cl` écrit la même VM trois fois :

```
@data(ops = COLLATZ, args = COLLATZ_ARG)       // le paramètre pointe sur le programme
fn run_threaded(ops: ptr<u8>, args: ptr<u32>) -> u64 {
    ...
    @threaded
    while (going != 0) {
        match (ops[pc]) {
            Op.Even => { ... }
            ...
        }
    }
}
```

- **`run_switch`** : un `match` en fin de boucle, donc **un seul** `jmp` indirect pour tous
  les opcodes (le `switch` d'un interpréteur en C).
- **`@threaded`** : la boucle se termine par un `match`, et le compilateur **recopie** à la fin
  de chaque bras la suite de l'itération : le latch, le test de boucle (sortie si faux), les
  instructions avant le `match`, puis le dispatch. Chaque opcode a son propre saut indirect,
  comme le `goto *table[op]` des interpréteurs threadés en C. L'assembleur annote chaque copie
  (`[table de sauts : 12 entrées, 1 saut indirect ; copie du dispatch après le bras 5
  (@threaded) ; Op : 12/12 variantes]`). Une `var` déclarée avant le `match` devient une
  affectation dans les copies.
- **`goto`** (`run_goto`) : le threading écrit à la main, comme `goto *table[op]` en C.
  `goto (ops[pc]) [h_set, h_load, …]` saute à une étiquette de la fonction par une table de
  sauts (toujours une table, même à 2 étiquettes) ; un index hors table continue après le
  `goto`. `labels HANDLERS = [h_set, h_load, …]` nomme la liste une fois, puis
  `goto (ops[pc]) HANDLERS` à la fin de chaque gestionnaire. Plus de test de boucle par
  opcode : seul `h_halt` revient au `while`. Dans une boucle, le simulateur compte une
  itération par saut de `goto` (un gestionnaire), puisque l'arc de retour n'est plus emprunté.
- **`labels H = [...] else h_bad`** : une seule table pour tous les `goto (v) H`, des adresses
  de 64 bits (`.data.rel.ro`, relogées au chargement), dont l'adresse est dans une variable
  `H`, posée une fois à la déclaration (`lea` ; `adrp` + `add` sur aarch64). Le saut devient
  `jmp qword ptr [H + v*8]` sur x86, `ldr x16, [H, v, lsl #3] ; br x16` sur aarch64, la forme
  de LuaJIT. Comme la table est partagée, un index au-delà va à `h_bad`, et non plus après le
  `goto`. La table a autant d'entrées que la plus large valeur masquée (`goto (ins & 255) H` :
  256), les absentes vers `h_bad`. `H` est une variable comme une autre : `@hot(H)`,
  `@expect(in_register(H))`. Sans `else`, chaque `goto` garde sa table relative.
- les programmes sont des constantes, avec les noms de l'enum :
  `const COLLATZ: [u8; 9] = [Op.SetR, Op.Load, Op.Even, …]` (une constante entière du fichier
  peut figurer dans une liste de valeurs).

Simulé sur Golden Cove, programme Collatz depuis 27 (la suite des opcodes dépend de la parité) :

| prédicteur | `run_switch` | `run_threaded` | `run_goto` |
|---|---|---|---|
| `--predictor gshare` (sauts indirects : BTB seul) | 32,1 c/itér., 1,10 mauvaise prédiction/itér. | 8,6 c/itér., 0,32 | 9,0 c/itér., 0,31 |
| `--predictor tage` (ITTAGE simplifié, défaut) | 4,1 c/itér., 0,10 | 2,9 c/itér., 0,14 | 2,8 c/itér., 0,12 |
| instructions exécutées par opcode / dans le code | 13,3 / 51 | 12,3 / 148 | 10,3 / 117 |

Avec un BTB seul, le saut partagé redonne la cible de l'opcode précédent, presque toujours
fausse. Les sauts recopiés, eux, prédisent chacun le successeur habituel de leur opcode :
×3,7. Avec un prédicteur indexé par le chemin récent, le saut partagé est bien prédit lui
aussi, et l'avantage du code threadé se réduit à ses instructions en moins (pas de retour en
tête de boucle : 12,3 contre 13,3 instructions par itération). C'est le constat de Rohou,
Swamy et Seznec (« Branch prediction and the performance of interpreters — Don't trust
folklore », CGO 2015) sur Haswell. Le prix : 148 instructions au lieu de 51, 9 lignes de cache
au lieu de 4.

### Une machine à registres complète (`examples/regvm.cl`)

Un assembleur et un interpréteur, écrits en cpu_lang avec la bibliothèque standard :

```
cpu-lang build examples/regvm.cl -o regvm
./regvm examples/regvm/fib.s         # fib(0) .. fib(20), récursif : call / ret, pile en mémoire
./regvm examples/regvm/sieve.s       # les 168 premiers sous 1000
./regvm examples/regvm/collatz.s     # le plus long vol de Collatz sous 100 000 : 77031, 350
echo 'li r1, 7
mul r1, r1, 6
print r1' | ./regvm                  # 42 ; une erreur : « ligne 2 : instruction inconnue »
```

- **le source** : 16 registres de 64 bits, `add r0, r0, r1` ou `add r0, r0, 5`, `load` /
  `store` dans une mémoire de 65 536 mots, `beq`, `blt`, `bnez`, `call` / `ret`, `print`,
  étiquettes, commentaires `;`. `std.file` lit le fichier (ou l'entrée standard), `std.map`
  tient les étiquettes et les mnémoniques, `std.array` reçoit le bytecode. Deux passes :
  les adresses des étiquettes, puis l'encodage.
- **une instruction = un `u64`**, comme le bytecode de Lua : opcode, trois registres de 8
  bits, une constante `i32` en haut, lue par un seul `sar` (`s = i64(w)`, `s >> 32`).
  L'assembleur choisit l'opcode d'après la forme des opérandes (`Add` ou `AddI`) : aucun
  gestionnaire ne teste si son opérande est un registre.
- **threadée** : chaque gestionnaire décode l'instruction suivante et saute par
  `goto (op) H` (27 sauts indirects, un par gestionnaire). Les registres de la machine
  sont un tableau sur la pile (`[rsp + a*8]`) : `add r2, r2, r1` est un load, un load, un
  store, et l'instruction suivante relit `r2` par store forwarding.
- **la pression sur les registres s'y voit** : 12 variables vivantes dans `run` ; un 13e
  pointeur pour les valeurs de `print` partirait en mémoire, et chaque `print` le
  rechargerait (`mov rax, qword ptr [rsp]`) : elles sont rangées après la mémoire de la
  machine, adressées par `mem`, déjà en registre. `shl r1, r2, 3` et
  `shl r1, r2, r3` sont un seul `shlx` (le nombre de bits lu dans `c` ou dans un registre
  de la machine).

Mesuré (`cpu-lang bench examples/regvm.cl -f run --uarch all`) et simulé, `COLLATZ`
(départs sous 1000 : 442 696 instructions de la machine) :

| | Golden Cove | Gracemont |
|---|---|---|
| mesuré (TSC, cycles cœur) | **4,2** c / instruction (4,1 GHz) | **4,9** (3,4 GHz) |
| simulé sur 10 000 itérations | 4,0 (−6 %) | 4,7 (−4 %) |
| simulé sur 200 itérations (défaut de `sim`) | 5,8 (+37 %) : 0,18 mauvaise prédiction / instr. | |
| `--predictor gshare`, 200 itérations | 14,0 : 0,56 mauvaise prédiction | |

La suite des opcodes de Collatz dépend de la parité de chaque valeur, mais le prédicteur
(ITTAGE, simulé par `tage`) finit par l'apprendre : sur 10 000 itérations, il ne reste
que 0,04 mauvaise prédiction par instruction, et le front-end (environ 18 uops par
instruction) devient la limite. Une fenêtre de 200 itérations ne montre que l'apprentissage.
Le binaire complet (`collatz.s`, 100 000 départs, 79,6 M instructions) prend 0,08 s
épinglé sur un P-core : 1 ns par instruction, cohérent avec la mesure. Les deux bytecodes
simulés sont des constantes du fichier, écrites champ par champ
(`Op.SubI | 1 << 8 | 1 << 16 | 1 << 32`) ; un test vérifie qu'ils sont bien ceux que
produit l'assembleur.

### Énumérations et unions étiquetées

```
enum Op: u8 { Push, Add, Mul, Jump = 7, Halt }    // u64 sans `: u8`

union Value {          // l'étiquette (u8), puis la place commune des variantes
    Int: i64
    Real: f64
    Text: ptr<u8>
}

struct Instr { op: Op, arg: u32 }                  // 8 o : op est un u8
```

- `Op.Push`… sont des constantes (0, 1, 2, 7, 8), `Op` un type entier (son type de base) :
  paramètre, variable, champ, `ptr<Op>`. Aucune instruction ne s'y ajoute.
- **`match` exhaustif** : sur une valeur de type `Op`, les bras disent quelles variantes ils
  traitent. Sans `else`, une variante oubliée est une erreur (`match (code[pc].op) sur Op :
  Halt sans bras`). L'annotation de l'assembleur le dit :
  `[table de sauts : 9 entrées, 1 saut indirect ; Op : 5/5 variantes]`. Ces contrôles sont
  faits pour les deux cibles.
- **une valeur hors de l'enum est décidée par écrit** (#264). `Op` est un type entier : un
  octet lu en mémoire ou une valeur calculée peut valoir 9. Sans `else`, un `match` sur une
  enum est une erreur, même si chaque variante a son bras (`une valeur hors de Op (lue en
  mémoire, calculée) ne prendrait aucun bras ; écris else => { ... } pour elle, ou match assume
  (code[pc].op) si elle est impossible`). Il y a deux réponses :
  - `else => { ... }` traite cette valeur ;
  - `match assume (code[pc].op) { ... }` écrit l'hypothèse qu'elle n'arrive pas, comme un
    `noalias` écrit à la main. Le test de bornes disparaît : la table est indexée directement
    (`supposé dans Op : sans borne`), et une chaîne de comparaisons saute au dernier bras sans
    comparer (`jmp <match: 200, supposé>`). Sous `cpu-lang test`, le test revient et vérifie
    l'hypothèse : `ligne 24 : match assume : la valeur 9 ne prend aucun bras`.

  `assume` et `else` ensemble sont refusés : l'un dit qu'aucune autre valeur n'arrive, l'autre
  la traite. L'étiquette d'une union n'est pas concernée : elle s'écrit avec sa variante.
  `match assume` marche aussi sur un entier quelconque : la valeur est l'une de celles des bras.
- **union** : une struct dont le champ `tag` (constantes `Value.Int`, `Value.Real`…) est
  suivi des variantes, toutes au même décalage, aligné pour la plus exigeante.
  `cpu-lang layout` la montre (`union Value · 16 o · bourrage 7 o` : 1 octet d'étiquette,
  7 de trou, 8 de charge) et `@expect(size <= 16)` s'y applique. Lecture et écriture :
  `v[i].tag = Value.Real`, `v[i].Real = 2.5`, comme un champ.
- **la variante lue est celle du bras** : dans `match (v[i].tag)`, le bras `Value.Int` qui
  lit `v[i].Real` lirait les octets d'un entier comme un flottant. C'est une erreur (`union
  Value : ce bras traite Value.Int, et lit la variante Real`). Écrire une autre variante
  reste permis, c'est ainsi qu'une valeur en change. Hors d'un `match`, rien n'est vérifié.

### Littéraux de caractères : `'a'`, `'\n'`

Un caractère est l'octet qui le code (ASCII) : un entier comme un autre, accepté partout où
un entier l'est (expressions, conditions, bras de `match`, listes de `const`, arguments) :

```
if (c >= '0' && c <= '9') { v = v * 10 + (c - '0') }   // cmp dil, 48 : un immédiat, rien en mémoire
match (c) { ' ', '\t', '\n' => { ... } }
const SEP: [u8; 3] = [';', ',', ':']
```

Échappements : `\n \r \t \0 \\ \' \"` et `\xHH`. Un seul octet ASCII : `'é'` (deux octets
en UTF-8) est une erreur. L'assembleur montre la valeur (`cmp dil, 48`) : c'est ce que le
processeur compare.

### Littéraux : constantes en mémoire

`examples/literals.cl`. x86 n'a pas d'immédiat flottant : `x * 0.5` lit une constante en
`.rodata` (`.LC0`), du type de l'expression. Un scalaire : 4 ou 8 octets
(`vsubsd xmm1, xmm0, qword ptr [rip + .LC2]`) ; un vecteur : la valeur dans chaque voie,
32 octets pour `f32x8`, pliés dans l'instruction (`vfmadd231ps ymm1, ymm0, [rip + .LC0]`).
C'est un load de plus par utilisation (dans une boucle, depuis L1), et une ligne de cache
à garder chaude. Une même valeur sous une même forme : une seule constante. `x = 0.0` ne lit
rien (`vxorps`). Une chaîne `"texte"` est un tableau anonyme (`.Lstr0`, octets puis 0) dont
on passe l'adresse ; deux chaînes égales partagent le tableau. Dans un appel variadique, un
littéral flottant est un `f64`, comme en C.

`1.5`, `1e22`, `1.5e-3`, `2E6` : un point, un exposant, ou les deux. `1e3` est un flottant, `1000` un
entier, `0x1e3` un entier aussi (483). Un littéral trop grand pour son type (`1e999`, ou `1e39` en
`f32`) est une erreur, pas l'infini.

### Programmes autonomes : `main`, la libc, gdb

`examples/hello.cl`. `cpu-lang build` produit un exécutable si le programme a un `main`,
sinon un fichier objet (`--obj` le force). La libc n'est liée que si le programme s'en sert :

- **avec la libc** : le programme ou ses imports déclarent un `extern fn` (`puts`, `malloc`) ;
  il est lié par `cc`, et `build` dit pour qui (`✔ hello (exécutable, avec la libc : puts,
  printf)`).
- **sans libc** (#272) : aucun `extern fn` ; il est lié seul (`-nostdlib -static`), un binaire
  statique de quelques Kio. Le noyau le lance à son `@entry` ; s'il n'en écrit pas, `build`
  en ajoute un, écrit en cpu-lang (`nolibc.py`), qui appelle `main()` ou `main(argc, argv)`
  puis passe son résultat à exit_group (`✔ cat (exécutable, sans libc : _start ajouté, @entry
  vers main)`). `examples/cat.cl` copie un fichier par `std.sys` (`sys_openat`, `sys_read`,
  `sys_write`, un tampon de `sys_mmap`), sur x86-64 comme sur aarch64 (sous qemu, sans
  sysroot). Le harnais de `cpu-lang test` est écrit en cpu-lang (`lib/harness/tests.cl`,
  #294) : `ld` suffit (elfas assemble), `cc` ne sert que si le programme testé appelle la libc. Celui de
  `bench`, de `profile` et des comparaisons d'`advise` aussi (`lib/harness/bench.cl`, plus une
  centaine de lignes d'assembleur par cible pour l'horloge et les registres d'arguments) : seul
  `bench --against` demande un compilateur C, celui de la référence.
- **lancer un programme** (`std.proc`, #947) : `proc_run(&c, entrée, &sortie, &erreurs, &h)` est
  `subprocess.run(capture_output=True)` de Python, sans libc. `Cmd` tient les arguments
  (`cmd_arg`) et l'environnement (`cmd_init(&c, envp)`, celui de `main(argc, argv, envp)` ; 0 :
  vide). Sans `/`, le programme est cherché dans le `PATH` de cet environnement (`/bin:/usr/bin`
  sans lui, `os.defpath`) : chaque chemin est essayé par `execve`, et l'enfant sort avec 127 si
  aucun ne passe. Le code rendu est celui de `returncode` : le code de sortie, ou `-signal`.
  L'entrée est écrite puis fermée, la sortie et les erreurs lues ensemble par `ppoll` : un tube
  plein ne bloque pas l'enfant. `proc_spawn` et `proc_wait` séparent les deux moitiés (`io` :
  `PROC_PIPE_IN | PROC_PIPE_OUT | PROC_PIPE_ERR`). Règles de sûreté : les chaînes C (chemins,
  argv, envp) sont faites avant `clone` ; entre `clone` et `execve`, l'enfant ne fait que `dup3`,
  `execve` et `exit_group` (pas de tas) ; les tubes sont ouverts en `O_CLOEXEC` (ils ne fuient pas
  dans un autre enfant, `dup3` sur 0, 1, 2 ôte le drapeau) ; un `EINTR` est refait ; avec une
  entrée, `proc_run` ignore `SIGPIPE`, comme Python au démarrage. `fork` est `clone(SIGCHLD)`
  (`sys_fork`) : aarch64 n'a pas d'appel `fork`. Sous qemu-user, les enfants sont les binaires de
  l'hôte (`/bin/sh`), lancés par le noyau : `execve` traverse l'émulateur.

Ce que coûte un appel à du code que le compilateur ne voit pas reste lisible :

- **`extern fn puts(s: ptr<u8>) -> i32`** : `call puts@PLT`, un saut indirect par la PLT vers
  la libc chargée au lancement. Son code est inconnu : tous les registres caller-saved sont
  perdus (pour une fonction du programme, seuls ceux qu'elle écrit vraiment).
- **ce qui survit à l'appel** : une variable lue *après* l'appel va dans un registre
  callee-saved (`push rbx` à l'entrée) ou, pour un flottant, en mémoire : System V n'a aucun
  registre vectoriel callee-saved. Une variable dont la dernière lecture est l'argument même
  de l'appel n'a pas à survivre : elle reste dans un registre caller-saved, hors des
  registres d'arguments (charger `rsi` ne doit pas écraser ce qu'on lira pour `rdx`).
- **appel système** (#272) : `syscall(n, a1, ..., a6) -> i64` parle au noyau Linux sans la
  libc. Le numéro et au plus six arguments vont dans les registres du noyau : `rax`, `rdi`,
  `rsi`, `rdx`, `r10`, `r8`, `r9` sur x86-64 ; `x8`, `x0`-`x5` puis `svc #0` sur aarch64.
  Ce n'est pas un `call` : rien n'est empilé, la pile n'a pas à être alignée, et seuls `rcx`
  et `r11` (x86-64) sont perdus en plus du résultat. `fn write(fd, p, n) -> i64 { return
  syscall(1, fd, p, n) }` donne `mov rax, 1`, `syscall`, `ret`. Le résultat est celui du
  noyau : une erreur est un négatif (`-9` : EBADF). Le simulateur ne voit pas le noyau : une
  boucle qui fait un appel système n'est pas simulée, et le rapport le dit. Une fonction du
  programme nommée `syscall` reste la sienne.
- **`@entry`** (#272) : là où le noyau lance le programme, sans la libc. `@entry fn
  _start(argc: u64, argv: ptr<ptr<u8>>) { var code: i32 = main(argc) ; syscall(60, code) }` :
  le corps est du langage ordinaire. Le compilateur met devant quelques instructions fixes et
  annoncées, qui lisent ce que le noyau a laissé sur la pile : `mov rdi, qword ptr [rsp]`
  (argc), `lea rsi, [rsp + 8]` (argv), puis `push 0`, une adresse de retour nulle qui donne à
  la pile la forme d'un appel (aarch64 : `ldr x0, [sp]`, `add x1, sp, #8`, `mov x30, xzr`).
  Il n'y a personne où revenir : `return` est refusé, et la fin de la fonction est un piège
  (`ud2`, `brk #1`) ; un appel système exit doit venir avant. Les paramètres sont `argc`,
  `argv`, `envp`, ou leurs premiers.
- **variadiques** (`printf(f: ptr<u8>, ...)`) : `al` = nombre de registres vectoriels passés
  (`mov eax, 1` / `xor eax, eax`), et un flottant y est un `f64` comme en C : passer un `f32`
  est une erreur qui demande `f64(x)`.
- **chaînes en argument** : `puts(HELLO)` calcule l'adresse dans le registre d'argument,
  `lea rdi, [rip + HELLO]`, sans garder de pointeur dans un registre.
- **infos de débogage** : `build` émet `.file` / `.loc` (table de lignes DWARF) : `gdb ./hello`,
  `break hello.cl:35`, `perf annotate` relie les instructions aux lignes du `.cl`
  (`asm` ne les émet pas, pour rester lisible). Une fonction importée garde les lignes de son
  propre fichier (`.file 2 ".../std/map.cl"`) : `break map_get__Str_u64` (l'instance) ouvre `map.cl`, et `bt` passe
  d'un fichier à l'autre.
- **les variables dans gdb** : `build` écrit aussi le DWARF des fonctions et des variables
  (`.debug_info`, comme gcc), tiré de l'allocation : chaque variable est là où le compilateur
  l'a mise, un registre ou une case du cadre (`[rsp + k]`), avec son type décrit en C.

  ```
  (gdb) break map_get__Str_u64
  Breakpoint 1, map_get__Str_u64 (m=0x7fffffffd0b0, k=0x7fffffffd000) at .../std/map.cl:261
  (gdb) print *m
  $1 = {ctrl = 0x7ffff7e99500 "@+x}:\016WO<JSLX...", slots = 0x7ffff7e99200, over = 0x7ffff7e99520 "", mask = 1, len = 24, left = 4, cap = 32}
  (gdb) print m->slots[0]
  $2 = {key = {ptr = 0x55555555c6a8 "halt", len = 4}, value = 0}
  ```

  Une variable dans un registre n'y est valable que sur sa durée de vie telle que
  l'allocateur l'a calculée (c'est là qu'il lui garde son registre) : ailleurs le registre
  sert à une autre variable, ou un appel l'a écrasé, et gdb dit `<optimized out>` plutôt que
  d'afficher une valeur fausse (une liste de positions dans `.debug_loc`). `break f`
  s'arrête après le prologue (`prologue_end`), quand les paramètres sont recopiés à leur
  place.
- **la pile, cadre par cadre** : chaque fonction décrit son cadre (`.cfi_*` : `push`, `pop`,
  `sub rsp`, les retours anticipés et leurs épilogues). `bt`, `up` et `finish` retrouvent
  l'appelant ; ses variables en registre callee-saved sont relues là où l'appelé les a
  empilées, ses tableaux dans son propre cadre ; un registre caller-saved y est
  `<not saved>` (`.cfi_undefined`), puisque l'appelé ne le préserve pas. Sans cela, gdb
  montrait `main (argc=1431671368, argv=0x4)` : les registres de l'appelé.
- **mémoire et vecteurs** : une variable en mémoire (spill, tableau local, argument sur la
  pile) est repérée depuis le CFA, juste où que soit `rsp`, et n'est montrée qu'une fois
  écrite (avant : `<optimized out>`, pas le contenu quelconque de la pile) ; sa case n'étant
  jamais réutilisée, elle reste visible jusqu'à la fin de la fonction. Un vecteur est un
  tableau de voies : `f32x8` dans `ymm3` s'affiche `{2, 4, 6, 8, 10, 12, 14, 16}`, et
  `print w[7]` donne une voie.
- **limite** : le simulateur ne voit pas dans la libc ; une boucle qui l'appelle est
  analysée statiquement mais pas simulée (le rapport le dit).

### Modules : `import`

```
import outils.somme      // outils/somme.cl à côté de ce fichier, sinon la bibliothèque livrée (std.*)
```

Un module est un fichier `.cl`. Ses fonctions, `extern`, structs et globales rejoignent le
programme sous leur propre nom (un seul espace de noms, comme en C) : un nom défini deux fois
est une erreur, un module atteint par deux chemins n'est fusionné qu'une fois, un import
circulaire est signalé. Chaque module est d'abord vérifié seul, et une erreur est signalée
dans son propre fichier (`import bad : bad.cl:2: nom inconnu 'y'`). Des fonctions et
globales importées, seules celles que le fichier atteint sont compilées (un appel, `&f`, un nom, de
proche en proche ; #419) : `import std.string` sans s'en servir ne coûte rien. Ce que le fichier
définit lui-même reste toujours, ses `schedule` compris. Pour offrir une fonction importée à du C,
écris une fonction qui l'appelle. `sim` n'analyse que les boucles du fichier donné, sauf `-f nom`.

`import std.reduce as r` garde les noms à part : les fonctions et globales du module
deviennent `r.sum_f32`, `r.X` (dans le module aussi : ses propres appels suivent, une variable
locale du même nom n'est pas touchée), et le programme peut avoir son propre `sum_f32`. Les
`extern` (symboles C) et les structs restent globaux ; `mem.free(p)` atteint `free`. Les
symboles de l'assembleur portent le préfixe (`r.sum_f32:`), visibles dans `perf` et `gdb`.

### Test différentiel : `cpu-lang fuzz`

```
cpu-lang fuzz --seed 1 --count 50 --keep fuzz/
```

génère des programmes aléatoires de fonctions entières (arithmétique u64, décalages,
divisions, `if` / `while` avec `&&` `||` `!`, appels entre fonctions, beaucoup de variables
vivantes, plus de 6 arguments), calcule avec un petit évaluateur Python ce que chaque appel
doit rendre, puis les exécute sur la machine par des blocs `test`. Un résultat différent est
un défaut du compilateur ; `--keep` garde le programme, rejouable par sa graine.

Défauts trouvés et corrigés par les premières campagnes : un `if` dont la branche « alors »
se termine par un `if` interne sans `else` effectif tombait dans le `else` (saut manquant) ;
`cmp` avec une constante de 64 bits ou une constante à gauche (`5 < x`) ; deux arguments sur
la pile comparés (deux opérandes mémoire) ; un repliement `comptime` qui dépassait 64 bits,
ou décalait `-3 >> 29` comme un entier signé (désormais laissé à la machine, qui connaît le
type) ; les copies des paramètres à l'entrée faites l'une après l'autre (`p3 : rcx → r9`
écrasait r9 avant que `p5 : r9 → r15` ne le lise ; désormais une copie parallèle) ;
trop peu de registres gardés pour les calculs intermédiaires (si une fonction en manque,
elle est allouée une seconde fois en gardant libres autant de registres que ses expressions
en demandent, nombre de Sethi-Ullman ; les noyaux qui tiennent du premier coup ne changent pas) ;
un argument calculé dans son registre (`p1 + 16871836306206027404` vers r9) prenait r9 lui-même
comme temporaire pour la constante de 64 bits, et écrasait `p1` : résultat faux.

Les temporaires suivent maintenant la vivacité au point courant :

- un registre libre dans toute la fonction d'abord ; sinon celui d'une variable **morte à
  cette instruction** (elle n'est plus relue), affiché sous son nom de registre (`mov rdx, p5`
  quand `p2`, dans rdx, ne sert plus) : pas de seconde allocation, pas de push ;
- dans le test d'une boucle, rien n'est prêté (il s'exécute à la fin du corps, où toute
  variable de la boucle peut vivre) ;
- si la seconde allocation ne trouve pas assez de registres caller-saved (6 paramètres dans
  rdi…r9), les paramètres les moins utilisés quittent leur registre ABI : copiés à l'entrée,
  placés comme des variables (callee-saved ou mémoire).

- pendant que les arguments d'un appel se chargent, le registre de la variable qui recevra
  le résultat peut servir de temporaire (l'appel l'écrit après), sauf si un argument la lit.

Depuis, 1200 programmes aléatoires sur 1200 (graines 0, 1000, 2000, 3000) sont identiques à
l'évaluation Python, sans refus.

Chaque graine donne aussi un second programme, sur les **entiers de toute largeur** (#386,
`fuzztypes.py`) : `i8` à `i64`, `u8` à `u64`, `bool`, conversions, comparaisons signées,
`min` / `max`, `select`, tableaux locaux, variables en pile. L'évaluateur ramène chaque opération
à son type. Là où un débordement serait lu ensuite (#348), la conversion est écrite une fois sur
deux ; sinon le compilateur doit la réclamer, ou avoir prouvé que rien ne déborde.

Défauts trouvés et corrigés par les premiers programmes :

- x86-64 : `i16(i16(a) + i16(a))` avec `a: i8` était ramené à 8 bits. La conversion intérieure
  ne coûte rien, elle était retirée, et le type de la somme relu sur ce qui restait ;
- les deux cibles : `u32(a + b)` avec `a: u16`, `b: u32` prenait le type du premier opérande ;
- les deux cibles : `select(c, x, a << 8)` rangé dans un `i32` avec `a: i8` calculait `a << 8` sur
  8 bits, comme l'opérande d'une division dans une expression (`1 + (a * 8) / b`) ;
- x86-64 : `return u64(p[k] >> 2)` avec `p: ptr<i8>` décalait en non signé ;
- x86-64 : `v = f(t[3], u[6], …)` pouvait écraser l'adresse de `t` pendant le chargement des
  arguments, quand elle partageait son registre avec `v`, ou était rechargée dans celui d'un autre argument ;
- x86-64 : `b = x < 9223372036854775806` ne s'assemblait pas (`cmp` prend 32 bits), et une
  expression qui demande plus de 4 registres intermédiaires était refusée (jusqu'à 9 maintenant).

### Une deuxième cible : aarch64

```
cpu-lang test prog.cl --target aarch64      # assemblé pour aarch64, exécuté sous qemu-aarch64
cpu-lang fuzz --count 300 --target aarch64
cpu-lang asm prog.cl --target aarch64
```

Le cœur de référence sera le **Neoverse N2** (les machines arm64 de GitHub Actions). Le
frontal est partagé (analyse, `comptime`, structures, appels sortis des conditions) ; la
sélection d'instructions est propre à la cible, pas une traduction de celle de x86, car c'est
ce que la machine fait autrement que le langage doit montrer :

```
    mul x9, x6, x6                                // 5: s += i * i
    add x7, x7, x9                                // 5: s += i * i     trois opérandes
    add x6, x6, #1                                // 6: i += 1         la constante dans l'instruction
    cmp x6, x8                                    // 4: i < n          seul cmp écrit les drapeaux
    b.lo .Lsq_loop3                               //                   lo : inférieur non signé
    movz x9, #38188 / movk x9, #43992, lsl #16... // une constante de 64 bits, 16 bits à la fois
    udiv x16, x9, x10 / msub x7, x16, x10, x9     // le reste : a - (a / b) * b
```

ABI AAPCS64 : arguments dans x0-x7, résultat dans x0, adresse de retour dans x30, sauvée
avec x29 par `stp x29, x30, [sp, #-N]!` (sauf dans une feuille sans rien en pile : pas de
cadre). Deux variables qui ne vivent jamais en même temps partagent un registre (#399,
`homes.py`), d'après les mêmes durées de vie que sur x86. Une variable qui vit à travers un appel va dans
x19-x28 (d8-d15 pour un flottant), que l'appelé préserve. Les autres vont d'abord dans ce que
personne ne sauve : x8, x7... x2, puis deux des temporaires (x15, x14), et v31, v30... pour un
flottant. Sans place, les moins utilisées vont dans le cadre. Un paramètre reste où il arrive, sauf
dans un registre du résultat (x0, x1). Une fonction qui contient un `goto` garde un registre par variable. Un pointeur copié (`ptr<u64>(dst)`) partage le registre de l'original si aucun des deux
ne change. Les arguments d'un
appel sont alors chargés comme une copie parallèle : une valeur dont le registre est
encore lu par un argument suivant attend dans un temporaire. Sur le N2, rien ne ralentit et
regvm passe de 180,4 à 175,4 cycles par itération simulés ; les calculs intermédiaires
dans x9-x15, le côté le plus exigeant d'une expression d'abord ; un argument est calculé
directement dans son registre. Un fichier qui nomme la machine x86 (`x: rax`,
`[rsp + 8]`, `f32x8`, `target x86_64`) reste x86 : il est refusé avec une explication.

Ce qui est pris en charge : entiers de toutes largeurs et `bool`, `f32` / `f64` scalaires,
pointeurs typés et champs de structures, globales et chaînes, tableaux locaux, fonctions,
appels directs et indirects (la libc comprise : `examples/hello.cl` tourne), `if` / `while` /
`do` / `for`, `&&` `||` `!`, `break` / `continue`, `match` (une table d'offsets en `.rodata`
puis `br`, ou `cmp` / `b.eq` si les valeurs sont éparses), `goto (op) [...]`, `&x` et
`&p[i].f`, résultats multiples (x0, x1 / d0, d1), structures par valeur et `@copy`
(`ldp` / `stp` de 16 octets), les contrats `align N` vérifiés par `cpu-lang test`.
`examples/vm.cl` (la VM à bytecode) passe ses tests sur les deux cibles : la ligne
`uarch golden_cove`, seule, choisit le cœur simulé sans fixer le jeu d'instructions. Ce que la machine fait autrement se voit dans l'assembleur :

```
    ldrsw x9, [x8, x6, lsl #2]        // s += a[i] (i32) : l'indice mis à l'échelle dans l'adresse,
    add x7, x7, x9                    //   le chargement étend le signe lui-même
    adrp x9, hits                     // hits += 1 : une globale, la page de 4 Kio de son adresse...
    ldr x9, [x9, :lo12:hits]          //   ...puis les 12 bits du bas dans l'instruction
    add x9, x9, #1
    adrp x17, hits
    str x9, [x17, :lo12:hits]
    add x0, x19, x20 / uxtb w0, w0    // u8 : calculé en 64 bits, ramené à 8 bits (comme movzx)
    lsl w9, w19, w20                  // u32 << n : forme 32 bits, n modulo 32 comme sur x86
    scvtf d16, x21 / fdiv d17, d16, d17   // flottants dans d16-d31 ; d8-d15 sauvés par l'appelé
    movz x16, #16420, lsl #48 / fmov d16, x16   // 10.0 : ses bits, sans lecture en mémoire
```

Les entiers étroits restent étendus à 64 bits dans leur registre (comme sur x86), après
toute opération qui peut déborder de leur largeur. Les arguments entiers et flottants se
comptent à part (x0-x7, v0-v7), y compris pour `printf`.

Vérifié sous qemu : 1300 programmes du fuzz identiques à l'évaluation Python ; les 31
programmes de la suite de tests qui ne nomment pas la machine passent les mêmes tests sur
les deux cibles (aucune différence), `regvm.cl` et `std.str` compris. Restent refusés, avec
la raison : les vecteurs de 256 bits (`f32x8`, `u8x32` : NEON en a 128), et ce qui est
propre à x86 par nature (un registre nommé, `[rsp + 8]`, une instruction écrite à la main).

**Les vecteurs : NEON, 128 bits.** `f32x4` (4 flottants) et `f64x2` (2 doubles) existent sur
les deux cibles : un xmm sur x86, un registre v de NEON sur aarch64. NEON nomme les lanes dans
chaque opérande ; `c + a * b` devient `fmla`, qui ajoute à son accumulateur ; `splat`, `hsum`,
`hmax` / `hmin`, `min` / `max`, `a[i]` (les 16 octets à partir de a[i]) et `a[i] = v` sont
pris en charge. `examples/vec128.cl` passe ses tests sur les deux cibles, et l'assembleur
montre ce qui diffère :

```
    vmovups xmm1, [rdi + rax*4]               x86 : l'index multiplié par 4 dans l'adresse,
    vfmadd231ps xmm0, xmm1, [rsi + rax*4]     un opérande en mémoire : 5 instructions par tour
    add x9, x8, x7, lsl #2                    aarch64 : un ldr q multiplie son index par 16
    ldr q16, [x9]                             ou pas du tout : un add par tableau (gardé
    add x10, x1, x7, lsl #2                   pour a[i + 4] : [x9, #16]), et rien en
    ldr q17, [x10]                            mémoire dans le calcul
    fmla v31.4s, v16.4s, v17.4s               8 instructions par tour
    faddp v0.4s, v31.4s, v31.4s / faddp s0, v0.2s   hsum : par paires, 4 -> 2 -> 1
```

Le 256 bits de x86 (`f32x8`) est refusé sur aarch64 plutôt que découpé en deux registres en
silence : la largeur de la machine reste visible. Un vecteur vit dans v16-v31, qu'un appel
ne préserve pas (de v8-v15, seule la moitié basse l'est) : un vecteur qui
vit à travers un appel a 16 octets dans le cadre, et y attend pendant l'appel (`str q31,
[x29, #64]` avant le `bl`, `ldr q31` après : deux accès mémoire par vecteur et par appel,
visibles dans le simulateur).

**Les recherches (`@vectorize`) sur NEON.** `while (i < n && a[i] OP x) { i += 1 }` avec
`@vectorize` teste un vecteur par tour sur les deux cibles : 8 f32 ou 32 octets sur x86, 4 f32
(`i32x4`, 2 f64) ou 16 octets (`u8x16`) sur aarch64. Comme la cible n'est choisie qu'après
l'analyse du source, comptime écrit les deux versions et `sema` garde la sienne. NEON n'a
pas de `movemask` : `shrn` réduit chaque lane de moitié et le masque de 128 bits tient dans un
registre général, 4 bits par octet (`examples/search.cl`) :

```
    ldr q30, [x8, x7]                    16 octets (un index d'octets : pas d'add)
    cmeq v30.16b, v30.16b, v31.16b       0xff où s[i] == c
    shrn v30.8b, v30.8h, #4              4 bits par lane : 64 bits en tout
    fmov x6, d30                         vers un registre général ; 0 : on continue
    rbit x6, x6 / clz x6, x6             puis la lane : clz(rbit(m)) / 4
```

Pour `a[i] <= x` : `fcmge` (opérandes échangés) puis `mvn`, pour qu'un NaN arrête la recherche
comme sur x86. L'interpréteur suit ces lanes (le vecteur qui arrête la boucle est le bon :
2001e tour pour 8001 dans `ramp(0, 1)`). Sur le N2 de la CI : 2,09 cycles par test de 16
octets, 2,39 par test de 4 i32 ; le simulateur 1,99 et 2,41. Le modèle de LLVM fait occuper M0
3 cycles à `fmov x, d` (3,00 par test) ; le guide d'Arm le place sur V1 en 2 cycles,
pipeliné, et la mesure lui donne raison.

**Le simulateur sur aarch64.** `cpu-lang sim prog.cl --target aarch64` simule les boucles sur
un modèle du **Neoverse N2** (`neoverse_n2`, choisi d'office pour cette cible ; un fichier
qui nomme `uarch golden_cove` passe au N2 quand on le compile pour aarch64). Le même
simulateur que pour x86 (interpréteur, caches, prédicteur, front-end, pipeline) ; ce qui
change est dit par la cible :

- l'interpréteur suit les instructions générées (drapeaux NZCV de `cmp` / `tst` / `fcmp`,
  `ldp` / `stp`, accès pré/post-indexés, `adrp` + `:lo12:`, tables de saut) : sur les
  exemples compilables pour les deux cibles, chaque boucle fait les mêmes itérations, les
  mêmes accès et les mêmes branchements (c'est cette comparaison qui a trouvé `p += 1` sur un
  `ptr<Struct>` qui n'avançait que d'un octet) ;
- les coûts sont ceux du modèle d'ordonnancement de LLVM pour le N2 : ports B0-B1
  (branchements), S0-S1 M0-M1 (entiers), V0-V1 (flottants), L0-L2 (loads), D0-D1 (données
  des stores). LLVM donne un uop entier de plus à un accès avec index registre (`ldr x9,
  [x19, x22, lsl #3]`) ; le guide d'Arm non, et la mesure lui donne raison (`popcount_table` :
  2,17 cycles mesurés, 2,50 avec ce uop, 2,20 sans ; `apart` : 1,25, 1,88 / 1,18) : seul un
  `ldr q` le garde. La mise à jour de la base d'un `[sp], #48` en prend un ; `cmp` et `b.lo`
  restent deux instructions (pas de fusion). Les boucles d'un cycle (5 instructions, un saut
  pris par cycle : `sum_bytes`, `mean`) sont mesurées 13 à 20 % plus lentes que simulées, sans
  cause établie. `fdiv s` : 10 cycles non pipelinés pour LLVM, mais `scale_div` (`types.cl`)
  est mesuré à 1,50 cycle par élément (10,00 simulés) ; ses données sont des entiers (1 à 100),
  une sortie anticipée du diviseur est probable, à vérifier sur des mantisses quelconques ;
- NEON : `fadd` / `fmul` / `fmla` (2, 3, 4 cycles) sur V0-V1, `fdiv` sur V0 seul (10
  cycles pour `.4s`, 15 pour `.2d`), un `ldr q` en 6 cycles et un uop entier de plus avec
  un index registre. Une `fmla` dure 4 cycles, mais son accumulateur peut arriver 2 cycles
  après les facteurs (le guide d'optimisation d'Arm) : une chaîne de `fmla` sur le même
  accumulateur en fait une tous les 2 cycles. Le modèle de LLVM l'ignore (llvm-mca : 4) ;
  le N2 de la CI mesure 2,07 sur `dot` (`vec128.cl`), le simulateur 2,00. `dot4` (quatre
  accumulateurs) fait quatre fois le travail en 3,4 cycles, limité par le front-end
  (5 instructions par cycle) : `base + i * 4`, qu'un `ldr q` ne sait pas calculer, est
  gardé dans un registre tant que ni `i` ni la base ne changent, et `a[i + 4]` devient
  `ldr q17, [x9, #16]` (2 `add` par tour au lieu de 8). Un test `x == 0` / `x != 0` devient
  `cbz` / `cbnz` (ni `cmp` ni drapeaux) ;
- le code a une taille fixe (4 octets par instruction) : pas besoin d'assembleur pour placer
  les lignes de code, l'uop cache du N2 (1,5 K macro-ops) en livre 8 par cycle, le
  renommage 5.

`--compare` recoupe avec `llvm-mca -mcpu=neoverse-n2` : latences et nombres d'uops sont
identiques pour toutes les instructions des exemples, sauf `fdiv` (LLVM compte ses 10 cycles
sur V0 comme 10 micro-ops, nous comme un uop qui occupe V0). Les cycles par itération
diffèrent quand il y a des branchements (llvm-mca ne prédit rien) et de 20 % sur les petites
boucles : llvm-mca renomme 5 uops par cycle, le guide d'Arm annonce 5 macro-ops (jusqu'à
10 uops). Les contrats des exemples portables (`cores.cl` : faux partage, `structs.cl` :
octets utiles, `data.cl` : transfert store → load) tiennent aussi sur le N2.

**La mesure sur un vrai N2.** `cpu-lang bench prog.cl --target aarch64` chronomètre l'appel
entier avec `cntvct_el0` (le compteur du timer générique, lisible sans droits, 1 GHz depuis
Armv8.6) et convertit en cycles par une chaîne de `add x0, x0, x1` dépendants (1 cycle
chacun sur le N2), comme `rdtsc` sur x86. Sur une machine arm64 le programme est compilé
par le `cc` du système ; ailleurs par le compilateur croisé et exécuté sous qemu, et le
rapport prévient que ces temps sont ceux de l'émulateur. La CI a un job sur le runner arm64
de GitHub (`ubuntu-24.04-arm`, un Azure Cobalt 100 : des cœurs Neoverse N2) : il exécute
les tests de `vm.cl`, `regvm.cl`, `vec128.cl` et `search.cl` nativement, puis mesure les exemples portables contre le simulateur
et publie le tableau dans le résumé du job.

Outils : `sudo apt install gcc-aarch64-linux-gnu qemu-user` (le compilateur croisé lie avec
la libc aarch64, qemu exécute ; `cpu-lang test` les appelle).

### Vectorisation : le vérifier, ne pas l'espérer

Le langage ne vectorise pas en cachette : `sum`, `for i in 0..n` et les types `f32x8` donnent
des instructions vectorielles, une boucle `while` sur `a[i]` reste scalaire. Le rapport le
montre (`vectorisation : 256 bits · 5 op. vectorielle(s), 0 flottante(s) scalaire(s) / itér.`)
et un contrat le garantit :

```
@expect(vector_bits == 256)       // ymm : échoue si la boucle est scalaire (0) ou en xmm (128)
@expect(scalar_fp_per_iter == 0)  // aucune opération ss / sd dans la boucle
```

**Les derniers éléments** d'une boucle `for i in 0..n` (moins d'un pas) : `tail = scalar`
(défaut, une boucle scalaire `vaddss`…), `tail = none` (n multiple du pas, aucune fin) ou
`tail = mask` : un vecteur à la fois sous un masque, `n - i` diffusé et comparé à
`0, 1, …, 7` (`vmovd`, `vpbroadcastd`, `vpcmpgtd`), lectures et écriture par `vmaskmovps`. Les
voies éteintes ne sont ni lues (pas de faute après la fin du tableau) ni écrites. Le coût
est visible : sur Golden Cove le store masqué fait 3 uops (p0 + p49 + p78), le reste masqué
d'`axpy` 2,5 c/itér. contre 2,0 pour la boucle principale ; la boucle scalaire en fait
jusqu'à 7 fois plus d'itérations.

Métriques : `vector_bits` (opération vectorielle la plus large : 0, 128, 256, 512),
`packed_ops_per_iter`, `scalar_fp_per_iter`. Toutes les boucles flottantes de `std.reduce` et
`std.vec` portent `@expect(vector_bits == 256)`.

**SSE et AVX** : le code généré est entièrement en encodage VEX (`vaddps`, `vmovups`...), avec
`vzeroupper` avant chaque `ret` qui suit l'usage de ymm. Une instruction SSE écrite à la main
(`addps xmm0, [p]`) est signalée : son opérande mémoire doit être aligné sur 16 o (sinon faute,
sauf `movups` / `movdqu`), elle n'écrit que 128 bits et laisse le haut des ymm, ce qui, mélangé
à de l'AVX, coûte une transition d'état ou une fausse dépendance. Les formes VEX n'exigent
aucun alignement (sauf `vmovaps` / `vmovdqa`) ; le coût d'un mauvais alignement est une ligne
coupée (`line_splits_per_iter`, voir le simulateur).

**L'alignement, vérifié des deux côtés** : `a: ptr<f32> align 32` est une hypothèse écrite
dans la signature. La simulation la confronte à `@data(a.offset = …)` ; `cpu-lang test`
la vérifie sur la machine : dans le binaire de test seulement, chaque fonction commence par
`test rdi, 31 ; jnz` (ou `test qword ptr [rsp + 8], 63` pour un argument sur la pile), et
une adresse mal alignée fait échouer le test avec le paramètre et l'adresse reçue :

```
✘ registre décalé  (al.cl:18)  ligne 3 : 'a' doit être aligné sur 32 o, reçu 0x64d300c02044
```

**`vmovaps` quand l'alignement est prouvé** : dans une fonction, `a[i]` d'un vecteur devient
`vmovaps` (au lieu de `vmovups`) si `a` est un paramètre `align N` jamais réécrit, `N` au moins
la largeur du vecteur, et si l'indice est toujours un multiple suffisant (chaque écriture de `i`
est une constante ou un pas constant : `i = 0`, `i += 16`) :

```
    # 3: c[i] = i.v  [aligné sur 32 o prouvé (c align 64, i multiple de 16) : vmovaps]
    vmovaps [rdx + rax*4], ymm0
```

Les deux s'exécutent pareil sur une adresse alignée ; sur une adresse qui ne l'est pas,
`vmovups` coupe des lignes sans rien dire, `vmovaps` fait une faute (SIGSEGV). Une hypothèse
`align` fausse devient donc un plantage plutôt qu'un ralentissement invisible. Sans preuve
(`for i in k..n`, `a += 4`, pointeur sans `align`), l'accès reste `vmovups`. Une instruction
écrite à la main n'est jamais changée.

Le code de `build` n'a pas le test d'entrée (aucun coût) ; `alloc_f32` et les autres donnent des
adresses alignées sur 64 o, `global buf: [f32; 256] align 64` une globale alignée.

**Recherche vectorisée : `@vectorize while`.** Une boucle de recherche s'écrit comme en scalaire,
et l'annotation demande la version par vecteurs :

```
@vectorize
@expect(vector_bits == 256)
while (i < n && a[i] <= x) {
    i += 1
}
```

8 éléments f32 (4 en f64) sont testés à la fois : `vmovups`, `vcmpps` avec le prédicat de
sortie (`a[i] <= x` sort sur `NLE_US` : un NaN arrête la recherche, comme en scalaire),
`vmovmskps`, puis `tzcnt` pour retrouver le premier élément qui sort. La sortie est dans le
test de boucle (`i.b == 0 && i + 8 <= n`), donc rien n'est pris tant que rien n'est trouvé : un
seul saut pris par vecteur. Les derniers éléments passent par un vecteur de plus,
celui qui finit à `n` (il reteste des éléments déjà vus) ; un tableau plus court qu'un vecteur,
par la boucle scalaire d'origine. Rien n'est lu après `n`. Pour des octets sur x86,
16 à 31 éléments passent par un xmm. `@vectorize(unroll = 4)` teste quatre vecteurs à la fois
(leurs masques réunis par `vpor` ou `vpand`, `orr` ou `and` sur NEON) : `find` et `compare` de
`std.mem` s'en servent. Le rapport nomme les deux boucles
(`@vectorize, 8 f32 par test`, `@vectorize, reste`). Sur Golden Cove : 1,5 c par vecteur de 8,
contre 1 c par élément en scalaire. Formes acceptées : `while (i < n && a[i] OP x) { i += 1 }`
sur f32 / f64 (les six comparaisons), `==` / `!=` sur i32 / u32 (`vpcmpeqd`, la clé
diffusée par `vmovd` + `vpbroadcastd`), et `==` / `!=` sur u8 / i8 : **32 octets par test**
(`vpcmpeqb`, `vpmovmskb`, la clé diffusée par `vpbroadcastb` ; une constante, `s[i] == 32`,
passe d'abord par une variable), et sur i64 / u64 (4 par test : `vpcmpeqq`, `vmovmskpd` ;
2 sur NEON, `cmeq .2d`). Pour `==`, le masque est inversé par un seul
`xor edx, 0xffffffff` (32 bits : la constante tient dans l'instruction). Simulé sur 4096
octets : 128 itérations, 1,8 c par vecteur sur Golden Cove (`vpmovmskb` : 4 c de latence,
p0) et 2,8 sur Gracemont (9 c), contre 1 et 1,2 c **par octet** en scalaire. Le simulateur
suit les octets : un tampon `ptr<u8>` décrit par `@data` se charge en 32 voies d'un octet.
La clé peut aussi être un second tableau du même type, `while (i < n && a[i] == b[i])` : un
vecteur de chacun par test (deux `vmovups`), aucune diffusion. `str_eq` s'en sert : 2,25 c
par 32 octets sur Golden Cove, 3,3 sur Gracemont (au lieu d'environ 1 c par octet). Une autre forme est une erreur qui le dit, plutôt
qu'une boucle restée scalaire sans le dire.

### Bibliothèque standard : `import std.*`

`examples/stdlib.cl` s'en sert. Chaque fonction écrite dans le langage porte **ses contrats de
coût par élément, pour le P-core et pour l'E-core**, vérifiés par
`cpu-lang sim src/cpu_lang/lib/std/reduce.cl --uarch all` et par les tests :

| module | fonctions | Golden Cove | Gracemont |
|---|---|---|---|
| `std.reduce` | `sum(T, a, n)`, `dot`, `sum_overflow` (→ `(T, bool)`), `min`, `max` (→ `Option<T>`), `argmin`, `argmax` (→ `Option<u64>`), `count`, `any`, `all` (une closure : `count(f32, xs, \|x\| x > 1.5)`) ; `T` : `f32`, `f64`, entiers de 8 à 64 bits. Instances nommées, avec contrats : `sum_f32`, `sum_f64`, `sum_u64`, `sum_u32`, `dot_f32`, `max_f32`, `min_f32` | 0,06 à 0,34 c/élém. (instances nommées) | 0,12 à 0,7 |
| `std.vec` | `map(T, dst, a, n, \|x\| ...)`, `zip(T, dst, a, b, n, \|x, y\| ...)`, `scan(T, dst, a, n, init, \|acc, x\| ...)` : `T` `f32`, `f64`, entiers de 8 à 64 bits ; `@inline`, la boucle écrite à la main. `add_f32`, `mul_f32`, `fma_f32`, `copy_f32`, `add_f64`, avec contrats | 0,06 à 0,875 c/élém. | 0,16 à 1,0 |
| `std.search` | `lower_bound(T, a, n, x)`, `upper_bound`, `partition_point(T, a, n, \|x\| ...)` : dans un tableau trié, un indice, `n` si rien ne convient ; aucun saut ne dépend des éléments, au-delà de 16 Kio, les deux milieux suivants sont préchargés. `partition(T, a, n, \|x\| ...)` (ordre non gardé), `unique(T, a, n)` : rendent un nombre d'éléments, sans branchement. `reverse(T, a, n)`, `rotate(T, a, n, k)` : en vecteurs | [contre C++](std-contre-c.md) | idem |
| `std.sort` | `sort(T, a, n, tmp)` : radix, un octet par passe ; `T` : entiers de 8 à 64 bits, `f32`, `f64` (ordre total IEEE : -NaN, -inf, ..., -0.0, +0.0, ..., +inf, +NaN) ; `tmp` : `n` éléments donnés par l'appelant. `sort_by(T, a, n, \|x, y\| ...)` : pdqsort sur place, partition sans branchement. `stable_sort(T, a, n, tmp, \|x, y\| ...)` : fusion, les égaux gardent leur ordre | [contre C++](std-contre-c.md) | idem |
| `std.mem` | `copy(T, dst, src, n)`, `move` (chevauchement permis), `fill(T, dst, x, n)`, `compare(T, a, b, n)` (-1, 0 ou 1), `find(T, a, n, x)` (→ `Option<u64>`) ; `copy_u8`, `copy_u64` : écrit dans le langage, sans la libc | `copy`, `fill` : 64 o/cycle simulés | 26 et 32 o/cycle simulés |
| `std.libc` | `malloc`, `calloc`, `aligned_alloc`, `realloc`, `free`, `memcpy`, `memmove`, `memset`, `memcmp` ; `alloc_f32`, `alloc_f64`, `alloc_u64`, `alloc_u8` (alignés sur 64 o, jamais NULL) ; `printf`, `puts`, `putchar` : la libc | libc | libc |
| `std.arena` | `Arena`, `arena_init(&ar, &h, octets)`, `arena_alloc(T, &ar, n)` (→ `Option<ptr<T>>`), `arena_bytes`, `arena_reset`, `arena_free` : allocation par incrément sur un tas de `std.alloc`, écrite dans le langage | ~12 instructions, sans appel | idem |
| `std.sstack` | `sstack { … }` (bloc), `sstack_alloc(T, n)` (→ `Option<ptr<T>>`), `sstack_alloc_or_exit`, `sstack_bytes(n, align)`, `sstack_mark`, `sstack_release`, `sstack_used`, `sstack_trim(keep)` : la seconde pile du thread (#370) | une douzaine d'instructions, sans appel | idem |
| `std.array` | `Vec<T>` (`data`, `len`, `cap`), `vec_init(T, &v)`, `vec_push(T, &v, &h, x)` (→ `bool`), `vec_push_or_exit`, `vec_reserve(T, &v, &h, n)`, `vec_push_reserved(T, &v, x)`, `vec_grow(T, &v, &h, n)` (→ `Option<ptr<T>>`, n places à écrire), `vec_extend(T, &v, &h, xs)`, `vec_pop`, `vec_at(T, &v, i)` (→ `Option<T>`), `vec_ptr` (→ `Option<ptr<T>>`), `vec_slice` (→ `slice<T>`), `vec_truncate`, `vec_free(T, &v, &h)` : tableau qui grandit, sur un tas de `std.alloc` passé à l'appel, sans la libc | `vec_push` sur un `Vec` local : 1 c simulé | 2 |
| `std.num` | `num_write_u64(out, x)`, `num_write_i64` (→ nombre d'octets ; 24 inscriptibles à `out`), `num_parse_u64(s)` (→ `(valeur, octets lus)`, 0 lu : pas de chiffre ou trop grand), `num_parse_i64` : 8 chiffres à la fois dans un registre, sans libc | [contre C++](std-contre-c.md) | idem |
| `std.args` | `Args`, `args_init`, `args_next` (→ `ARG_POS`, `ARG_LONG`, `ARG_SHORT`, `ARG_END`), `args_is`, `args_value`, `args_u64`, `argv_text` : la ligne de commande dans les formes de click (#947) | quelques comparaisons par argument | idem |
| `std.float` | `float_parse(s)` (→ `(f64, octets lus)`, 0 lu : pas de nombre) : le `f64` le plus proche, exact, sans libc ; `inf` et `nan` compris. `float_parse_f32(s)` : le `f32` le plus proche, arrondi une seule fois. `float_write(out, x)` (→ nombre d'octets ; 32 inscriptibles à `out`) : le texte le plus court qui se relit exactement ; `float_write_f32(out, x)` : celui d'un `f32`. `float_write_repr(out, x)` : `repr(x)` de Python ; `float_fixed`, `float_exp`, `float_general(out, x, n)` : `.nf`, `.ne`, `.ng` de Python, arrondis comme lui (#947). Une table de 10 Ko, présente dès qu'on appelle l'une d'elles | [contre C++](std-contre-c.md) | idem |
| `std.string` | `String` (toujours sur le tas) et `SmallString` (23 octets dans la struct), 24 octets chacune : `string_init`, `string_push(&s, &h, c)` (→ `bool`), `string_append(&s, &h, texte)`, `string_insert(&s, &h, i, texte)`, `string_write_u64`, `string_write_i64`, `string_write_f64`, `string_write_f32`, `string_reserve`, `string_clear`, `string_as_slice` (→ `slice<u8>`, sans copie), `string_append_or_exit`, `string_free` ; `small_init`, `small_push`, `small_append`, `small_write_u64`, `small_write_i64`, `small_write_f64`, `small_write_f32`, `small_clear`, `small_as_slice`, `small_on_heap`, `small_free` | un octet poussé : 2,7 c simulés | 6 c |
| `std.hash` | `interface Hash { hash(k: Self) -> u64, eq(a: Self, b: Self) -> bool }` : les entiers, et `Str` (`ptr`, `len`) pour les chaînes ; `fields_hash`, `fields_eq` : une struct comme clé, champ par champ ; `hash_bytes(s)` (wyhash) | `hash_bytes` : 48 octets en 6,2 c simulés | 48 octets en 5,2 c |
| `std.map` | `Map<K, V>` (`K: Hash`), `map_init(K, V, &m)`, `map_put(K, V, &m, &h, k, v)` (→ `bool`), `map_put_or_exit`, `map_get(K, V, &m, k)` (→ `Option<V>`), `map_ptr` (→ `Option<ptr<V>>`), `map_has`, `map_ptr_or_put(K, V, &m, &h, k, first)` (une seule recherche, pour compter), `map_del` (→ `bool`), `map_reserve`, `map_clear`, `map_free`, `for (s in map_each(K, V, &m))` : table de hachage sur un tas de `std.alloc`, sans la libc | `map_get`, clé `u64`, en L1 : 8,5 c simulés (trouvée), 14,7 (absente) | 14,8 et 17,0 |
| `std.deque` | `Deque<T>`, une file à deux bouts (un anneau) : `deque_init(T, &d)`, `deque_push_back(T, &d, &h, x)` et `deque_push_front` (→ `bool`), `deque_pop_front(T, &d)` et `deque_pop_back` (→ `Option<T>`), `deque_at(T, &d, i)`, `deque_len`, `deque_reserve`, `deque_free` |
| `std.queue` | File de priorité dans un `Vec<T>` : `queue_push(T, &q, &h, x, before)` (→ `bool`), `queue_pop(T, &q, before)` (→ `Option<T>`), `queue_make(T, a, n, before)` ; `before` est une closure, `\|a, b\| a.due < b.due` |
| `std.iter` | `interface Iterator(comptime T: type)` : `next(&it) -> Option<T>` ; `interface ChunkIterator(comptime V: type)` : `next_chunk(&it) -> Option<Chunk<V>>`, un vecteur et ses voies valides |
| `std.bitset` | `Bitset` : `bitset_init(&b, &h, bits)`, `bitset_set`, `_clear`, `_flip`, `_has`, `bitset_next(&b, i)`, `bitset_count`, `bitset_and`, `_or`, `_xor`, `_minus` (sur place), `for (i in bitset_each(&b))` |
| `std.file` | `file_map(chemin)`, `file_read(fd)` (→ `(octets, longueur)`, un 0 après ; une longueur négative est l'erreur du noyau), `file_unmap` : un fichier entier, sans la libc | `mmap` : rien n'est copié | idem |
| `std.pool` | `Pool`, `pool_init(&pl, &h)`, `pool_alloc(T, &pl)` (→ `Option<ptr<T>>`), `pool_free(T, &pl, p)`, `pool_live`, `pool_release` : objets d'un type, libérables un par un (liste libre), sur un tas de `std.alloc` | réutiliser : 1 lecture + 1 écriture ; libérer : 4 instructions | idem |
| `std.rc` | `rc<T>`, `rc<T, shared>`, `rc<T, biased>`, `rc<T, frozen>`, `rc_new(T, &h)`, `rc_clone(a)`, `rc_drop(a)`, `rc_count(a)`, `rc_unique(a)`, `rc_make_mut(a)`, `rc_freeze(a)` : plusieurs propriétaires, comptés ; les paires inutiles retirées, l'objet seul ni testé ni copié, le bloc réutilisé, les immortels non comptés, les champs `rc<U>` lâchés (#99) ; le comptage biaisé, simple pour le thread propriétaire (#100) | `add qword [c], 1` ; `shared` : `lock add`, `lock xadd` ; `biased` : `cmp` au propriétaire (`fs:[0]`) + `add` ; `rc_ops_per_iter` | `ldr` + `add` + `str` ; `ldadd`, `ldaddl` ; `biased` : `mrs tpidr_el0` + `cmp` |
| `std.epoch` | `Epoch`, `epoch_init(&e, ctx)`, `epoch_register`, `epoch_pin(&e, me)`, `epoch_unpin`, `epoch_retire(&e, me, p, free)`, `epoch_try_advance`, `epoch_flush`, `epoch_pending` : récupération par époques (EBR) pour les structures sans verrou (#96) | épingler : un `xchg` par opération ; ≈ 41 c par opération, un thread seul | `swpal` |
| `std.rcu` | `Rcu`, `rcu_init`, `rcu_register` (→ numéro), `rcu_quiescent(&r, me)`, `rcu_offline`, `rcu_online`, `rcu_synchronize`, `rcu_period` : RCU à états calmes (QSBR) ; lire : `atomic_load(slot[0], consume)` (#97) | lire : un `mov`, `atomics_per_iter == 0` ; un état calme : `mfence` | `ldr` ; `stlr` + `dmb ish` |
| `std.hazard` | `Hazard`, `hazard_init(&h, ctx, asym)`, `hazard_register`, `hazard_protect(&h, me, j, &src)` (→ l'adresse protégée), `hazard_protect_asym`, `hazard_clear`, `hazard_retire(&h, me, p, free)`, `hazard_scan`, `hazard_flush`, `hazard_pending` : pointeurs protégés, mémoire en attente bornée ; variante membarrier (#98) | protéger : un `xchg` par pointeur (≈ 20 c) ; variante : un `mov`, un `membarrier` par balayage | `swpal` ; `str` |
| `std.handle` | `Slots<T>`, `Handle<T>`, `slots_init(T, &s, &h, cap)`, `slot_new(T, &s, &k)` (→ `bool`), `slot_get(T, &s, k)` (→ `ptr<T>`, piège si libérée), `slot_alive`, `slot_free(T, &s, k)`, `slots_live`, `slots_free` : poignées générationnelles, indice et génération sur 32 bits (#83) | un accès : 2 lectures + `cmp` + `jne` (`@branch(check)`, compté par `checks_per_iter`) | idem |
| `std.str` | `str_len`, `str_eq`, `str_hash` (FNV-1a), `str_find`, `str_parse_u64`, `str_copy`, `str_concat`, `str_from_u64`, `str_print` : des `slice<u8>` | `str_hash` 4 c/octet (dépendances) ; `str_find` 2 c, `str_eq` 2,5 c / 32 octets | 6 ; `str_find` 3, `str_eq` 3,5 / 32 |
| `std.text` | `text_find(s, quoi)` (une sous-chaîne), `text_starts_with`, `text_ends_with`, `text_trim` ; les générateurs `text_split(s, c)` et `text_lines(s)`. Rien n'est copié : les morceaux sont des tranches de `s` (#285) | 32 octets par bloc | 32 octets par bloc |
| `std.int` | `checked_*`, `saturating_*`, `wrapping_*` (`add`, `sub`, `mul`), `clz`, `ctz`, `rotl`, `rotr`, `bswap`, `bit_reverse`, pour tout entier de 8 à 64 bits (#288) | scalaire | scalaire |
| `std.rand` | `Xoshiro` (xoshiro256**) et `Pcg` (PCG64, XSL-RR 128/64) : `xoshiro_seed(graine)` (splitmix64), `xoshiro_next(&r)` (→ `u64`), `xoshiro_f64` (→ `[0, 1)`, 53 bits), `xoshiro_below(&r, n)` (sans biais, Lemire), `xoshiro_fill(&r, a, n)`, `xoshiro_jump` (2^128 pas) ; `pcg_seed`, `pcg_init(état, suite)`, `pcg_next`, `pcg_f64`, `pcg_below`. L'état est une struct de l'appelant (#290) | `xoshiro_next` : 3,0 c simulés ; `pcg_next` 7,2 | 4,0 ; 9,8 |
| `std.utf8` | `utf8_valid(s)` (Keiser et Lemire), `utf8_count(s)` : les caractères | 6,7 c / 32 octets non ASCII | 13,5 c |
| `std.json` | `json_index(s, out)` (→ `Result<u64, JsonError>`) : l'étage 1 d'un parseur, les positions des signes et du début de chaque chaîne, nombre ou mot ; l'UTF-8 est vérifié ; `s.len + 16` places dans `out` (#429, #430) | 16,2 c / 64 octets ASCII sans élément à écrire ; 1,07 × simdjson sur son corpus ([contre simdjson](json-contre-simdjson.md)) | 24,2 c ; 1,14 × simdjson |
| `std.json` | `json_parse(&d, &h, s)` (→ `Result<u64, JsonError>`) : le texte entier, une bande au format de simdjson dans `d.tape` (genre dans l'octet du haut ; `{` `[` : la place d'après la fin et le nombre d'éléments ; nombres `l` `u` `d` suivis de leur valeur) et les chaînes sans échappements dans `d.text` ; `JsonDoc` se réutilise (`json_init`, `json_reserve`, `json_free`), le texte n'a pas besoin d'octets en plus après lui ; mêmes erreurs que simdjson (#431) | 1,42 × simdjson DOM, de bout en bout (bande identique sur son corpus) | 1,48 × |
| `std.json` | lecture selon un schéma (#433) : `json_open(&c, &d, &h, s)` puis `json_enter`, `json_find(&c, "clé")`, `json_array` / `json_next`, et `json_object(T, &c, &out)`, fait à la compilation pour la struct `T` : chaque champ (`u64`, `i64`, `f64`, `bool`, `JsonStr`, `Option<u64>` pour `null`, ou une struct) nomme une clé, dans l'ordre du document ; les autres clés sont passées en comptant les crochets (comme On-Demand), un document qui ne suit pas le schéma est refusé (`JsonError.Schema`). Exemples : `bench/json/schema.cl` | 1,15 à 1,36 × simdjson On-Demand (`twitter`, `citm_catalog`) | 1,25 à 1,37 × |
| `std.io` | `print`, `eprint`, `print_u64`, `print_i64`, `print_f64`, `print_f32` (un appel système, tout de suite) ; `Writer` sur un tampon donné : `writer_init(&w, fd, tampon)`, `write_str`, `write_byte`, `write_u64`, `write_i64`, `write_f64`, `write_f32`, `writer_flush` (→ `bool`) ; `Reader` : `reader_init(&r, fd, tampon)`, `for (line in reader_lines(&r))`, `reader_line` : sans la libc | un appel système par tampon plein ou vide | idem |
| `std.sys` | `sys_read`, `sys_write`, `sys_openat`, `sys_close`, `sys_lseek`, `sys_mmap`, `sys_mremap`, `sys_mprotect`, `sys_munmap`, `sys_clock_gettime`, `sys_getpid`, `sys_getcwd`, `sys_exit_group`, `sys_membarrier`, `sys_pipe2`, `sys_dup3`, `sys_fork`, `sys_execve`, `sys_wait4`, `sys_ppoll`, `sys_kill`, `sys_rt_sigaction` ; `AT_FDCWD`, `O_*`, `PROT_*` (dont `PROT_EXEC`), `MAP_*`, `CLOCK_MONOTONIC`, `MEMBARRIER_CMD_*` : le noyau Linux sans la libc (#272), une variante par cible pour les numéros | un appel système (le simulateur ne voit pas le noyau) | idem |
| `std.proc` | `Cmd` (`cmd_init`, `cmd_arg`, `cmd_free`), `proc_run` (`subprocess.run(capture_output=True)` : code de sortie ou `-signal`, sortie et erreurs lues par `ppoll`), `proc_spawn`, `proc_wait`, `proc_close` : un programme lancé et attendu sans libc (#947) | des appels système | idem |
| `std.jit` | `jit_arch()` (0 x86-64, 1 aarch64 : la machine où tourne le programme), `jit_alloc(n)` (→ `?ptr<u8>`, en lecture-écriture), `jit_seal(code, n)` (en lecture-exécution, le cache d'instructions à jour), `jit_unseal`, `jit_free`, `jit_size`, `jit_call0(code)`, `jit_call1(code, a)`, `jit_call2(code, a, b)` (→ `u64`, un appel indirect) : du code écrit à l'exécution puis appelé, jamais écrivable et exécutable à la fois (W^X, #229). aarch64 : `jit_seal` nettoie chaque ligne de 64 o (`dc cvau`), attend (`dsb ish`), invalide les lignes d'instructions (`ic ivau`), attend, puis `isb` (#230) ; ces quatre instructions s'écrivent aussi à la main | `jit_seal` : un `mprotect` ; l'appel : `call r` | idem |
| `std.alloc` | `Heap`, `heap_init(&h, plafond)`, `heap_init_in(&h, mem, octets)`, `heap_init_guard(&h, plafond)` (un tas de garde sous `cpu-lang test`, #85), `alloc(T, &h, n)` (→ `Option<ptr<T>>`), `dealloc(T, &h, p, n)`, `alloc_or_exit`, `heap_release` : un allocateur écrit dans le langage, sur `mmap`, sans la libc (#273). Un tas explicite (un par thread, sans verrou) ; libérer redonne la taille (pas d'en-tête devant le bloc) ; 81 classes de taille, une liste libre chacune ; au-delà de 64 Kio, un `mmap` par bloc. Le plafond du tas atteint, `alloc` rend None : un module qui s'emballe n'arrête pas les autres | réutiliser un bloc de 16 à 256 o : 19 instructions, sans pile ni appel ; un bloc pris puis rendu : 10 cycles (13 sur Gracemont, 11,6 sur N2), contre glibc 2,2× plus rapide ; le reste : un saut terminal vers le chemin lent | idem |

- Le nombre d'accumulateurs de chaque réduction vient d'`explore` : 4 pour `sum_f32` (latence 2
  du `vaddps`, 2 ports), 6 pour `dot_f32` (latence 4 du FMA), 8 pour `max_f32`.
- Gracemont coupe chaque opération de 256 bits en deux : deux fois moins d'éléments par cycle.
- `add_f64` sur 4096 éléments : 96 Kio, plus que le L1 ; le contrat le dit (L2).
- Un paramètre ou une variable locale masque la globale de même nom (comme en C) : sans cela,
  le `a` d'une fonction importée se heurtait au tableau global `a` du programme.
- **Pointeurs typés** : `ptr<f32>(p)` voit la même adresse comme des f32 (depuis un autre
  pointeur ou une adresse u64), sans aucune instruction : `var a: ptr<f32> = ptr<f32>(raw)`
  reprend le registre de `raw` quand `raw` ne sert plus (la copie disparaît). `u64(p)` donne
  l'adresse (`u64(a) & 63` : alignement).
- **Copie** (`std.mem`) : `copy_u64(dst, src, n)` copie n éléments, comme `memcpy` (sans
  chevauchement), mais en cpu-lang : le simulateur voit sa boucle. x86-64 : deux `vmovups`
  ymm par tour (les octets vus comme des `f32`, les bits copiés tels quels). aarch64 : deux
  registres q (`u8x16`) par tour. Les derniers octets passent par un vecteur qui recouvre les
  précédents, et un bloc plus court qu'un vecteur par deux accès qui se recouvrent (#276). `copy_u64` appelle
  `copy_u8` avec n · 8 octets ; des `f32` se copient par `copy_u8(ptr<u8>(b), ptr<u8>(a), n << 2)`
  (`std.vec` a déjà son `copy_f32`). Pour 1024 `u64` (8 Kio, dans le L1),
  `--method tsc`, appel compris : Golden Cove 726 → 247 cycles face à la boucle élément par
  élément (simulé 1046 → 156), Gracemont 2055 → 430 (simulé 2063 → 343). `rep movsb` ne
  s'écrit pas dans le langage (il fixe rdi, rsi et rcx). Le `memcpy` de la libc, `bench`
  ne sait pas le mesurer : l'interpréteur ne voit pas son code. Testé sur les deux cibles
  (n de 0 à 200 octets, rien d'écrit après n).
- **Allocation typée** : `alloc_f32(n)` arrondit à un multiple de 64 o et aligne sur 64
  (`aligned_alloc`) : aucune ligne partagée avec un autre bloc (pas de faux partage), aucun
  vecteur de 32 o à cheval sur deux lignes. `free(ptr<u8>(a))` la rend. Testé sur la machine
  (alignement, n de 1 à 729 éléments écrits puis relus).
- **`size_of(T)`, `align_of(T)`** : constantes, comme C dispose le type (une struct, une
  union, `u32`, `f32x8`, `ptr`, `ptr<Node>`) : `size_of(Node)` devient `16` dans l'instruction.
  Une expression de constantes qui le contient est pliée : `HEAP_SMALL / size_of(T)` est `4096`
  dans l'instance pour `Node`, pas une division à l'exécution (un `udiv` sur aarch64).
- **Allocateur** (`std.alloc`, #273) : écrit dans le langage, sur `mmap`, sans libc. Le tas
  est explicite (`var h: Heap`, `heap_init(&h, plafond)`), libérer redonne la taille
  (`dealloc(Node, &h, p, n)`), et `alloc(Node, &h, n)` rend un `Option<ptr<Node>>` : None quand
  le plafond du tas ou le noyau refuse, jamais un arrêt caché (`alloc_or_exit` pour un script).
  Un bloc repris de sa liste libre : 19 instructions, sans pile ; le chemin lent est un saut
  terminal (`jmp _alloc_slow__Node`). `heap_init_in(&h, mem, octets)` pose un tas sur une
  mémoire fournie, sans appel système : c'est ainsi que `heap_churn` porte un contrat par cœur
  (Golden Cove ≤ 10,5 cycles par paire alloc/dealloc, Gracemont ≤ 13,5, Neoverse N2 ≤ 12),
  que `cpu-lang bench` confirme à 1 % près. Contre la libc, sur un même cœur
  (`examples/alloc_vs_malloc.c`, le meilleur de chacun en alternance) :

  | cœur | `std.alloc` | glibc | jemalloc |
  |---|---|---|---|
  | Golden Cove | 6,2 à 6,8 ticks TSC | 13,9 à 14,7 (2,2×) | 10,0 à 10,3 (1,5×) |
  | Gracemont | 13,0 | 24,1 à 26,2 (1,85×) | 26,1 (1,95×) |

  C'est son cas le plus favorable (une taille, LIFO), et ce qu'il ne paie pas est voulu : pas
  d'en-tête à relire (la taille est redonnée), pas de tas de thread à trouver ni de verrou (le
  tas est passé). Un tas ne se partage pas entre threads.
- **Arène** (`std.arena`) : un bloc pris à un tas de `std.alloc` (`arena_init(&ar, &h,
  octets)`, sans libc), puis `arena_alloc(Node, &ar, n)` arrondit, compare et additionne, et
  rend un `Option<ptr<Node>>` : None quand l'arène est pleine, rien ne s'arrête tout seul (#273).
  Le chemin rapide fait une douzaine d'instructions, sans appel, que le simulateur suit. Les objets se suivent en mémoire dans l'ordre
  d'allocation : une liste construite d'un trait se parcourt comme un tableau, et le
  préchargeur le voit. `arena_reset` libère tout d'un coup ; pas de libération individuelle.

  **Régions** (#78) : ce qu'une arène donne meurt avec `arena_reset`, vérifié à la compilation,
  sans coût (`regions.py`).
  - **La région** : une `Arena` locale ou globale (un tableau d'arènes compte pour une), ou un
    paramètre `ptr<Arena>`, l'arène de l'appelant.
  - **Ce qui lui appartient**, sans annotation : ce que rend `arena_alloc(T, &ar, n)`, ou toute
    fonction à qui on donne `&ar` et qui rend un pointeur (`push(&ar, head, v)`), puis ce qui le
    reçoit (variable, `Option`, tranche) et les pointeurs lus dans ses objets (`n[0].next`).
  - **Mort après** `arena_reset(&ar)`, `arena_free(&ar)`, `arena_init(&ar, …)`, ou l'appel
    d'une fonction qui en fait un sur son paramètre : le lire, écrire à travers, le comparer ou
    le passer est une erreur, jusqu'à ce que la variable reçoive une nouvelle valeur. L'ordre est
    celui des instructions ; les deux côtés d'un `if` et les tours d'une boucle se rejoignent (la
    remise à zéro d'un côté compte), un côté qui sort (`return`, `break`) ne compte pas.

    ```
    var head: ptr<Node> = push(&ar, ptr<Node>(0), 1)
    arena_reset(&ar)
    return head[0].value   // erreur : 'head' pointe dans l'arène ar, remise à zéro par arena_reset ligne …
    ```
  - **Rangé** seulement dans un objet de la même arène (listes, arbres, graphes). Dans une
    globale, un objet d'une autre arène ou une mémoire d'origine inconnue (ce que pointe un
    paramètre, le tas), il survivrait à la remise à zéro : erreur. Un tableau local le garde
    comme une variable.
  - **Rendu** : une fonction rend un pointeur de l'arène de son paramètre (l'appelant le suit),
    jamais d'une arène locale.
  - **Écrit** : `ptr<Node in ar>`, `slice<u8 in ar>`, `Option<ptr<Node in ar>>`, pour une
    variable, un paramètre (`ar` un autre paramètre, ou une arène globale) ou le résultat. Ce qui
    est reçu doit venir de `ar` ; à l'appel, `ar` est l'arène passée pour ce paramètre. Puis
    `in ar` est effacé des types : le même assembleur qu'avec `ptr<Node>`.
  - **Non suivi** : un pointeur converti en `u64` puis reconverti, gardé dans une struct autre
    qu'`Option` ou une tranche, ou rangé par une fonction qui l'a reçu en paramètre sans `in ar`.

- **Fuites et utilisations après libération, dans le simulateur** (#86) : deux contrats avant
  `fn`, `@expect(leaks == 0)` et `@expect(use_after_free == 0)`. `cpu-lang sim` (et `cpu-lang
  test`, pour les fonctions du fichier) exécute la fonction une fois, de son entrée à son
  `return`, avec ses `@data`, appels suivis (`sim/allocs.py`). Les allocateurs ne sont pas
  exécutés mais modélisés à l'appel (leur chemin lent appelle `mmap`, #638) : `alloc` et
  `alloc_or_exit` rendent un bloc neuf de `n * size_of(T)` octets, `dealloc` le libère,
  `heap_release(&h)` libère les blocs de h sauf les gros (> 64 Kio, comme `std.alloc`) ;
  `pool_alloc` / `pool_free` ; `malloc`, `calloc` et `free` de la libc. `std.arena` tourne tel
  qu'écrit, et ce que rendent `arena_alloc` et `arena_bytes` est suivi : `arena_reset` ou
  `arena_free` le libère. Une lecture ou une écriture dans un bloc libéré (et pas redonné
  depuis) est une utilisation après libération, une double libération aussi ; un bloc encore
  alloué au retour est une fuite. Le rapport donne la ligne de l'accès, ou celle de
  l'allocation :

  ```
  @expect(leaks == 0)
  @data(n = 10)
  fn churn(n: u64) -> u64 {
      var h: Heap
      heap_init(&h, 1 << 20)
      ...
          var p: ptr<Node> = alloc_or_exit(Node, &h, 1)   // jamais rendu par dealloc
  }
  // ✘ churn, ligne 8 : @expect(leaks == 0) : 10  (alloué ligne 17 (16 o), ...)
  ```

  Une seule exécution : un chemin que ces `@data` ne prennent pas n'est pas vérifié. Un appel
  système exécuté (hors des allocateurs modélisés) arrête la vérification, avec la ligne.
- **Seconde pile** (`std.sstack`, #370) : une pile par thread pour les données seulement, comme
  la *secondary stack* d'Ada / GNAT. `sstack { … }` marque son sommet à l'entrée et le remet à
  chaque sortie du bloc : sa fin, un `return`, un `break` (une marque prise, puis un `defer`
  ajouté par `sstacks.py`, visibles dans `cpu-lang expand`). Dans le bloc,
  `sstack_alloc(T, n)` avance le sommet et rend un `Option<ptr<T>>`, `None` si la pile est
  pleine. La taille peut venir de l'exécution. Une fonction peut aussi rendre à son appelant ce
  qu'elle a pris (`fn upper(s) -> slice<u8>`) ; c'est le bloc de l'appelant qui le libère.
  - **Ce qu'elle ne touche pas** : ni `rsp`, ni pointeur de cadre, ni zone rouge.
  - **Le sommet** : une seule `tls var` de trois mots (sommet, fin, début), donc une adresse
    de thread (`fs:[0]`, `tpidr_el0`) pour les trois.
  - **La réservation** (#371) : à la première allocation du thread, un `mmap` de 32 Gio avec
    `MAP_NORESERVE`. Ce sont des adresses : seules les pages touchées coûtent de la RAM. Si le
    noyau la refuse (`vm.overcommit_memory = 2`, où `MAP_NORESERVE` ne compte pas ; une limite
    `RLIMIT_AS`), `sstack_alloc` rend `None` et `sstack_alloc_or_exit` le dit sur stderr.
  - **La garde** : 64 Kio en `PROT_NONE` après la fin. Une écriture qui dépasse tombe dedans
    (SIGSEGV) au lieu d'écrire dans la mémoire d'un autre.
  - **Après un pic** : `sstack_trim(keep)` rend au noyau (`madvise(MADV_DONTNEED)`) les pages
    au-delà du sommet + `keep` octets, et le RSS redescend. Le seuil est écrit par le
    programme : rien n'est rendu tout seul.
  - **Le chemin rapide** : une lecture du sommet et de la fin, une comparaison, une écriture,
    sans appel. Le chemin lent (réserver) est `@cold`.

  **Sûreté** (#372) : ce qui vient de la seconde pile ne survit pas à son bloc, vérifié à la
  compilation, sans aucun coût à l'exécution.
  - **Provenance** : une variable locale prend celle de ce qu'elle reçoit, sans annotation.
  - **Bornes de fonction** : une fonction qui prend sur la seconde pile hors d'un bloc le dit
    dans son résultat, `-> slice<u8 in sstack>` (ou `ptr<T in sstack>`), et son appelant le
    prend dans son bloc.
  - **Refusé** (une erreur chacun) :
    - le ranger en mémoire ou dans une globale ;
    - le garder dans une variable déclarée hors du bloc ;
    - le rendre sans `in sstack` dans le résultat, ou depuis le bloc qui le libère ;
    - le prendre hors d'un bloc sans le déclarer.
  - **Fonctions qui rendent un pointeur** : leur résultat peut être un de leurs arguments (une
    sous-tranche). Il hérite donc de leur provenance.
  - **Après la vérification**, `in sstack` est effacé des types : le code est celui d'un
    `ptr<T>`.
  - **Non suivi** :
    - une adresse convertie en entier (`u64(p)`), puis reconvertie ;
    - ce que fait la fonction appelée de son paramètre (même limite que les tableaux locaux,
      #80) ;
    - `sstack_mark` / `sstack_release` écrits à la main : la fonction gère alors son sommet
      elle-même.
- **Tableaux sur la pile d'appel** (#373, `examples/stack_arrays.cl`) :
  `var buf: [T; n] on stack @max(N)` prend n éléments sur la pile d'appel à l'exécution, et les
  rend au retour de la fonction. `buf` est un `ptr<T>`. C'est l'arène la plus rapide : quelques
  instructions, sans appel, la mémoire chaude en L1 et dans le TLB.
  - **Le code** : n > N va au piège (`ja` vers `ud2` ; `b.hi` vers `brk` sur aarch64). Puis
    `sub rsp, n * size_of(T)`, `and rsp, -64` (le début aligné sur 64 octets, `rsp` toujours
    aligné sur 16 aux appels), `buf = rsp`. Un n constant donne un seul `sub rsp, k`, et N plus
    petit que n est une erreur de compilation.
  - **Le cadre** : `rsp` bouge pendant la fonction. Sur x86-64, `rbp` est donc pris pour toute
    la fonction : `push rbp`, `mov rbp, rsp` une fois le cadre réservé, puis les variables
    évincées, les tableaux fixes et les arguments reçus par la pile sont adressés depuis `rbp`.
    Les arguments sortants restent adressés depuis `rsp`, là où l'appel les attend.
    `mov rsp, rbp` avant chaque retour rend tout. Plus de zone rouge. Sur aarch64, `x29` tient
    déjà le cadre : une fonction feuille garde le sien, et `mov sp, x29` ouvre l'épilogue.
  - **Ce qui le dit** : `cpu-lang check` (« f: rbp pris par le cadre dynamique (tableaux sur la
    pile, 575 o au plus ; pas de zone rouge) »), `cpu-lang layout` (le cadre en `[rbp + k]`), et
    les directives `.cfi_def_cfa_register` pour gdb et perf.
  - **La pile des threads** : l'analyse de `spawn(stack = …)` (#190) compte N éléments, plus 63
    octets d'alignement.
  - **Le sondage** (#375, `examples/stack_probe.cl`) : rien n'est placé sous une pile sur
    `stack_guard` octets, une règle par cible (1 Mio sur Linux : `stack_guard_gap` sous la pile
    du thread principal, `std.thread` en réserve autant sous les siennes ; 0 sur un système qui
    engage sa pile page par page, comme Windows et `__chkstk` : tout serait sondé). Les tableaux
    d'une fonction prennent moins que la garde, bornes additionnées (N éléments chacun, 63
    octets d'alignement) : pas de sondage. Au-delà de la fin de la pile, le `sub rsp` tombe dans
    la garde et l'accès suivant s'arrête (SIGSEGV), sans rien écraser. Sinon, chaque tableau est
    sondé avant d'être pris : n ramené à N au plus (au-delà, c'est le piège), puis une écriture
    par page de 4096 octets, du haut vers le bas, sous le pointeur de pile (`mov qword ptr [r],
    0` ; `str xzr, [x]`). La première page hors de la pile est dans la garde. La règle est
    écrite pour chaque tableau sur la ligne « vérifications » de `cpu-lang sim`.

    Le coût, par page sondée (2 Mio pris, 511 pages, la pile déjà en mémoire) :

    | | Golden Cove | Gracemont |
    |---|---:|---:|
    | simulé | 9,6 c | 6,0 c |
    | mesuré | 11,7 c | 12,1 c |

    Environ 6 000 cycles pour 2 Mio : une ligne neuve et une page TLB neuve à chaque écriture.
  - **Refusé** (une erreur chacun) :
    - dans une boucle, hors d'un bloc `stack { }` : chaque tour en prendrait plus, rien n'est
      rendu avant le retour ;
    - dans une fonction `@inline`, ou recopiée par `inline f(x)` ; dans un `gen fn` ou un
      `async fn` : le corps part dans une autre fonction ;
    - avec un `return tail` : l'appelé tournerait sur ce que le saut a rendu ;
    - un `@max` qui n'est pas une constante.
  - **Non suivi** : un pointeur vers le tableau qui sortirait de la fonction (comme pour les
    tableaux locaux fixes, #80).
  - **Le bloc `stack { … }`** (#374) : `stacksave` / `stackrestore` écrits en clair. Le pointeur de
    pile est gardé à l'entrée du bloc (`mov r, rsp` ; `mov xN, sp`) et remis à chaque sortie :
    sa fin, un `break`, un `continue`, un `return` (un `defer`, comme `sstack { }`). Les tableaux
    `on stack` du bloc sont rendus là ; ils peuvent donc être dans une boucle, la pile reste
    bornée (un million de tours dans `examples/stack_arrays.cl`). Un bloc sans tableau ne coûte
    rien : ni `mov`, ni `rbp`.

    ```
    for (var r: u64 = 0; r < rounds; r += 1) {
        stack {
            var buf: [u64; n] on stack @max(64)
            ...
        }                                  // mov rsp, r10 : ce tour rendu
    }
    ```

  `bench/sstack.cl`, cycles par requête : prendre un tampon de 8 à 64 octets, y écrire et le
  rendre, 4096 fois.

  | | seconde pile | `std.arena` | tas `std.alloc` | `malloc` / `free` (C -O2) |
  |---|---:|---:|---:|---:|
  | Golden Cove | 10,0 | 15,4 | 17,5 | 20,3 |
  | Gracemont | 13,8 | 23,1 | 25,5 | 30,8 |

  Limites :
  - la seconde pile d'un thread fini n'est pas rendue au noyau ;
  - le simulateur n'interprète pas `mmap` et repasse par le chemin lent à chaque tour (#638).
- **Chaînes** (`std.str`) : une chaîne est une tranche `slice<u8>` (`str_eq(a, b)`,
  `str_find(s, ' ')`, `str_hash(s)`) ; les fonctions qui en fabriquent en rendent une
  et écrivent dans une arène, avec un 0 final pour la libc : `str_copy`, `str_concat` et
  `str_from_u64(&ar, x)` rendent un `Option<slice<u8>>`, None si l'arène est pleine. Une tranche passe dans les deux registres d'une adresse suivie d'une
  longueur : l'ancienne forme `str_eq(a, an, b, bn)` reste acceptée et donne le même
  assembleur (vérifié sur x86 et aarch64). Un littéral (`"bonjour"`) donne une tranche de
  longueur constante, ou un `ptr<u8>` terminé par 0 : `str_len` le mesure. Tout est écrit dans le langage, octet par octet, avec des contrats par cœur :
  `str_hash` est bornée par sa chaîne `xor` → `imul` (4 cycles par octet sur Golden Cove, 6
  sur Gracemont : la latence d'`imul`, aucun parallélisme possible) ; comparer ou chercher
  coûte environ un cycle par octet (une comparaison et un branchement par octet) ; `str_find`
  et `str_eq` sont vectorisées (`@vectorize`, 32 octets par test : moins de 2 et 2,5 cycles
  par vecteur sur Golden Cove).
- **Tableau qui grandit** (`std.array`, #281) : `Vec<T>`, 24 octets. Le tas est passé à chaque
  appel qui peut allouer : on voit où. S'il refuse, `vec_push`, `vec_reserve` et `vec_extend`
  rendent 0 et le tableau est intact ; `vec_push_or_exit` arrête le programme, écrit exprès.
  Plein, il double : un bloc neuf, une copie, l'ancien rendu (une adresse ou une tranche n'est
  valable que jusque-là ; `vec_extend` accepte une tranche du tableau lui-même). Le chemin rapide
  est copié chez l'appelant (`@inline`) : une comparaison, l'élément, `len` ; agrandir est une
  fonction à part, appelée d'un bloc `@cold`. Dans une boucle, `len`, `cap` et `data` d'un `Vec`
  local restent en registres (« Champs d'une struct locale ») : 1 cycle simulé par push sur
  Golden Cove. Un `Vec` reçu par adresse les relit à chaque push : `vec_grow` donne alors n cases
  d'un coup. Une struct se pousse par valeur et se lit sur place par `vec_ptr`, ou
  en copie par `vec_at` et `vec_pop` (#392).
- **Nombres et texte** (`std.num`, #286) : huit chiffres tiennent dans un registre, un par octet.
  Des multiplications les séparent ou les réunissent tous à la fois : ni boucle par chiffre, ni
  table de chiffres. Une valeur qui dépasse un `u64` rend 0 octet lu, au lieu de boucler modulo 2^64
  (`str_parse_u64` suit la même règle). `bench/num.cl` mesure contre `std::to_chars` et
  `std::from_chars` : de 0,61 à 1,02 sur Golden Cove, de 0,75 à 1,29 sur Gracemont, où lire des
  nombres de 1 à 4 chiffres reste plus lent.
- **La ligne de commande** (`std.args`, #947) : `args_next(&a)` lit les arguments un par un, dans
  les formes de click (les outils Python de cpu-lang) : `--nom`, `--nom=valeur`, `-x`, un groupe
  `-xyz`, `-ovaleur`, `--` (la suite est positionnelle), `-` seul (un positionnel). Il rend
  `ARG_POS` (`a.value`), `ARG_LONG` ou `ARG_SHORT` (`a.name`), puis `ARG_END`. `args_is(&a, "nom")`
  compare le nom lu ; `args_value(&a)` prend la valeur (après `=`, le reste d'un groupe, ou
  l'argument suivant même s'il commence par `-`), 0 s'il n'y en a pas ; `args_u64(&a)` la lit en
  entier, tout le texte ou rien. Aucune table d'options ni message : l'appelant décide et écrit
  ses erreurs. `args_init(&a, argc, argv)` saute `argv[0]`.
- **Lire un flottant** (`std.float`, #286) : `float_parse` rend le `f64` le plus proche du nombre
  écrit, quel que soit le nombre de chiffres. Trois chemins : une opération sur deux `f64` exacts ;
  l'algorithme d'Eisel et Lemire (un produit par une puissance de 5 sur 128 bits) ; et, au-delà de
  19 chiffres, quand les premiers ne suffisent pas, une comparaison en grands entiers sur la pile.
  Comparé bit à bit à Python, milieux exacts entre deux flottants compris. `bench/float.cl` mesure
  contre `strtod` (glibc) : 4 à 9 fois plus rapide ; et contre `std::from_chars` (libstdc++) :
  de 0,6 à 1,06. Les longueurs (chiffres, exposant, signe) ne décident presque d'aucune branche :
  le point est ôté dans le registre, et deux bornes se testent en une comparaison.
  `float_parse_f32` (#413) convertit ce `f64`, sauf quand il tombe exactement entre deux `f32` : le
  texte est alors comparé à ce milieu. Convertir sans ce test arrondit deux fois, et se trompe.
- **Écrire un flottant** (`std.float`, #286) : `float_write` écrit le moins de chiffres qui se relisent
  exactement, et parmi eux le plus proche du nombre : `0.1`, `1234.5`, `100.0`, `1e22`, `1.5e-7` (la
  notation à exposant en dessous de 0.0001 et à partir de 10^16, comme Python). L'algorithme est
  Schubfach, avec la table de la lecture : un produit par une puissance de 10 sur 128 bits, puis des
  comparaisons sur 64 bits ; trop près d'une égalité, le calcul exact reprend. Les chiffres sont
  faits huit par huit, les zéros de la fin comptés dans le registre, le point inséré de même.
  Plusieurs millions de valeurs comparées à Python sur x86-64. Contre `std::to_chars` : de 0,37 à
  0,62 sur Golden Cove, de 0,38 à 0,68 sur Gracemont, de 0,47 à 1,00 sur Neoverse N2 ; contre `printf("%.17g")`, 5 à 25 fois plus
  rapide.
  `float_write_f32` (#420) : 0.1 en `f32` s'écrit `0.1`, pas `0.10000000149011612`. 64 bits de la
  puissance de 10 suffisent, sans chemin de repli. Les 2^32 valeurs ont été comparées à
  `std::to_chars` : aucune différence. De 0,48 à 0,57 fois son temps sur Golden Cove, de 0,64 à 0,73
  sur Gracemont ; de 1,09 à 1,22 sur Neoverse N2, plus lent : près de la moitié des instructions y vont à
  la pile, faute de partager les registres (#399).
- **Écrire un flottant comme Python** (`std.float`, #947) : les outils portés en cpu-lang (#947)
  affichent leurs nombres octet pour octet comme leurs versions Python. `float_write_repr(out, x)` écrit
  `repr(x)` : `float_write` et l'exposant de Python (`1e+22`, `1.5e-07` : un signe toujours, deux
  chiffres au moins) ; `float_write` ne change pas. `float_fixed(out, x, n)`, `float_exp(out, x, n)`
  et `float_general(out, x, n)` écrivent `f"{x:.{n}f}"`, `f"{x:.{n}e}"` et `f"{x:.{n}g}"` (`:g` nu :
  `n = 6`) dans une tranche, et rendent le nombre d'octets, 0 si elle est trop courte ou si `n`
  dépasse `FLOAT_MAX_PRECISION` (100) ; `FLOAT_FIXED_BYTES + n` octets suffisent toujours.
  L'arrondi est celui de Python : correct sur la valeur binaire exacte, au pair dans une égalité
  exacte (`0.125` en `.2f` donne `0.12`, `2.5` en `.0f` donne `2`) ; `-0.00` garde son signe ; `nan`
  n'a jamais de signe. Les chiffres viennent d'un grand entier sur la pile, `2 · |x| · 10^s`, divisé
  par des puissances de 5 et de 2 en retenant si un reste non nul est tombé : le dernier bit et ce
  reste décident l'arrondi. C'est lent à côté de `float_write` (des divisions par mot), fait pour
  afficher des rapports, pas pour sérialiser. Le `%` de Python (`x * 100.0` puis `f`), le signe `+`
  et la largeur restent à l'appelant. Comparé à `format` de Python sur les deux cibles, les
  égalités exactes, les sous-normaux, les extrêmes et les seuils de `g` (`1e-05`, `1e+16`) compris.
- **Chaînes qui grandissent** (`std.string`, #291) : deux types plutôt qu'une optimisation cachée,
  le coût se lit dans le nom. `String` est un `Vec<u8>` : une allocation dès le premier octet, puis
  un accès direct. `SmallString` garde jusqu'à 23 octets dans la struct (`std::string` : 15 en 32
  octets) ; chaque accès teste où est le texte, et une tranche d'un texte court pointe dans la
  struct : elle ne suit pas une copie. Les deux rendent une `slice<u8>`, que prennent `std.str` et
  `hash_bytes`. Ajouter à une chaîne un morceau d'elle-même est permis. Un million de chaînes
  construites puis rendues, en ticks TSC par chaîne sur un P-core d'Alder Lake :

  | longueur | `String` | `SmallString` | `std::string` |
  |---|---:|---:|---:|
  | 1 à 15 octets | 39 | 14 | 16 |
  | 16 à 23 octets | 38 | 12 | 67 |

  Pousser octet par octet dans une `SmallString` coûte presque deux fois le prix d'une `String` :
  un appel et deux tests par octet. `bench/string.cl` mesure le reste.
- **Table de hachage** (`std.map`, #282) : `Map<K, V>`, la disposition de SwissTable. Les cases
  {clé, valeur}, puis un octet de contrôle par case, dans un seul bloc : vide, ou prise avec 7
  bits du hachage. Les cases vont par groupes de 16, dont les octets se comparent en une
  instruction (`vpcmpeqb` + `vpmovmskb`, ou `cmeq` + `shrn`) : une clé absente ne lit presque
  jamais une case. Un octet de débordement par groupe dit si une clé a dû aller plus loin : une
  recherche ne suit que si le bit de sa clé (un parmi 8) est allumé, même quand le groupe est
  plein. À 85 %, 12 clés absentes sur 100 lisent un deuxième groupe, au lieu de 41. Pleine aux
  7/8, la table double, ou se refait à la même taille si des retraits ont perdu la place. Une clé
  est un type qui a un `impl Hash` ; une `Str` n'est pas copiée, ses octets doivent vivre aussi
  longtemps que la table. Un mauvais hachage ne rend rien faux, seulement lent.
  `bench/map.cl` la compare à `std::unordered_map` : deux à trois fois plus rapide pour remplir,
  supprimer, et chercher dans une grande table ; devant aussi sur une petite table pleine à 85 %,
  clé présente ou absente ; à égalité sur Golden Cove pour une clé absente d'une petite table à
  moitié vide.
- **Conteneurs** (`std.deque`, `std.queue`, `std.bitset`, #283). `Deque<T>` est un anneau dont la
  capacité est une puissance de deux : une place se calcule par un « et ». Plein, il double. Deux
  compteurs, `head` et `tail`, et pas de longueur : un ajout derrière et un retrait devant n'écrivent
  pas la même case, l'un n'attend pas l'autre. La file
  de priorité est un tas binaire dans un `Vec<T>` ; retirer descend le trou jusqu'à une feuille en
  choisissant l'enfant sans branchement, puis remonte le dernier élément, qui reste presque toujours
  en bas. `Bitset` garde à 0 les bits du dernier mot au-delà de sa taille : compter et parcourir
  n'ont pas de cas particulier. `bench/containers.cl` les mesure contre `std::deque`,
  `std::priority_queue` et `std::bitset`.
- **Hachage** (`std.hash`, #284) : `hash_bytes` est wyhash (version finale 4, graine 0), vérifiée
  contre un modèle en Python pour toutes les longueurs de 0 à 200. Jusqu'à 16 octets, des lectures
  qui se recouvrent et deux produits, sans boucle ; à partir de 48, trois chaînes indépendantes.
  Qualité testée : un bit de la clé change chaque bit du hachage une fois sur deux, au bruit près.
  Un entier coûte une multiplication, avec un repli de la moitié haute pour 64 bits : sans lui,
  des clés comme `i << 48` ou les bits d'un `f64` tombaient dans quelques groupes d'une `Map`. Ce
  mélange est testé sur neuf familles de clés, il n'a pas l'avalanche de wyhash. La graine est
  connue : rien de tout cela ne protège d'un adversaire qui choisit les clés. `str_hash` (FNV-1a)
  reste dans `std.str`. `bench/hash.cl` mesure les clés courtes et `Map<Str, u64>`.
- **Hasard** (`std.rand`, #290) : xoshiro256** et PCG64, aux sorties identiques à celles de
  `xoshiro256starstar.c` et de `pcg64_random_r` pour le même état (vérifié par les tests du module,
  saut de 2^128 pas compris). La graine passe par splitmix64. `below(n)` prend la moitié haute du
  produit 64 × 64 → 128 et ne retire qu'une fois sur 2^64 / n au plus (le chemin rare est `@cold`).
  PCG64 tient son état de 128 bits dans deux mots : `mulhi` et trois produits, la retenue par
  `select` (un branchement serait mal prédit une fois sur deux). `bench/rand.cl` contre la
  référence C sur `__uint128_t` : 1,0 à 1,2 × sur Golden Cove, 1,2 à 1,4 × sur Gracemont. Remplir
  un tableau par quatre flux entrelacés ne gagne rien en scalaire, en C non plus (16 mots d'état,
  et un tour borné par le front-end) ; en voies il faudrait des décalages de vecteurs d'entiers (#628).
- **Écrire et lire** (`std.io`, `std.file`, #287), sans la libc. `print` fait un appel système tout
  de suite : rien n'est perdu si le programme plante, mais une boucle de `print` est lente. Pour un
  gros volume, un `Writer` remplit un tampon que l'appelant fournit (local, global ou pris sur un
  tas) et ne le vide que plein. Chaque `write_*` rend un `bool` : 0 si le noyau a refusé, `w.error`
  dit pourquoi, et ce qui attendait reste dans le tampon. Après un refus, plus rien ne part tant que
  `w.error` n'est pas remis à 0 (`writer_flush` et tout `write_*` qui doit vider rendent 0) : ce qui
  est sorti reste un début exact de ce qu'on a écrit, jamais un texte troué, même pour qui ne lit
  pas les `bool` (#893). `writer_flush` envoie la fin : sans lui, elle est perdue. `Reader` rend les lignes une à une, des tranches du tampon valables jusqu'à la
  suivante : le saut de ligne est cherché par `str_find`, vectorisée. Une ligne qui ne tient pas dans
  le tampon arrête la lecture avec `READER_TOO_LONG`, jamais coupée en silence. `file_map` place un
  fichier entier en mémoire sans le copier ; un tube ou `/proc` est lu dans un bloc qui double.
  `bench/io.cl` les mesure contre `fwrite`, `printf` et `getline` de la glibc.
- **Appel terminal** : après `return f(x)`, ou `f(x)` suivi de `return`, la fonction ne relit
  rien ; aucune variable n'a donc à survivre à cet appel, même si elle est relue plus bas
  sur l'autre branche d'un `if`. C'est ce qui garde un chemin rapide sans sauvegarde de registres.
- **Poignées générationnelles** (`std.handle`, #83) : pour les objets à durée de vie longue et
  imprévisible, là où l'analyse statique ne prouve rien. Une `Handle<T>` tient dans 8 octets :
  l'indice de la place (`index: u32`) et sa génération (`gen: u32`). `slot_get(Node, &s, k)`
  compare la génération de la poignée à celle de la place, `cmp` + `jne` vers un piège rangé
  après la fonction ; `slot_free` avance la génération, et toute poignée plus ancienne tombe
  dans le piège (une utilisation après libération, une double libération). Le test est écrit
  `@branch(check)` devant le `if` : jamais pris, compté par `checks_per_iter` comme un test de
  bornes, vu par le simulateur ; sous `cpu-lang test`, le piège dit la ligne
  (« vérification écrite en échec (@branch(check)) »). Les places ne bougent pas (capacité fixée
  à `slots_init`) ; une place arrivée à la génération 2^32 - 1 n'est plus reprise.

  ```
  import std.handle
  var s: Slots<Node>
  slots_init(Node, &s, &h, 1024)
  var k: Handle<Node>
  if (slot_new(Node, &s, &k) == 0) { ... }    // plein
  var n: ptr<Node> = slot_get(Node, &s, k)    // mov, mov, cmp, jne : un test par accès
  slot_free(Node, &s, k)
  ```
- **Pool** (`std.pool`) : la libération un par un, d'objets d'un type, sans calculer de
  classe. `pool_init(&pl, &h)` sur un tas de `std.alloc`, puis `pool_alloc(Node, &pl)` (un
  `Option<ptr<Node>>`) et `pool_free(Node, &pl, n)`. Un bloc libéré garde dans ses 8 premiers
  octets l'adresse du libéré précédent, la liste libre ne coûte donc rien. `pool_alloc` reprend
  le dernier libéré (encore dans le cache), sinon demande un bloc au tas ; `pool_free` :
  `mov rax, [p + 8]` / `mov [p + 8], x` / `mov [x], rax` et le compteur d'objets vivants.
  `pool_release(Node, &pl)` rend les blocs libres au tas.
- **Jamais NULL** : `alloc_*` s'arrête (`abort`, message sur stderr) si la mémoire manque
  (`perror` : la raison donnée par la libc) ou si `n × taille` déborderait 64 bits (au-delà
  de 2^56 éléments : sans ce contrôle, un bloc trop petit serait alloué). `n = 0` donne un
  bloc valide de 64 o. `malloc` peut rendre NULL, comme en C : `if (p == 0) { ... }`.
  Testé sur la machine (0, débordement, 128 Pio refusés).
- **`-> noreturn`** (`extern fn abort() -> noreturn`) : rien ne suit l'appel. Aucune valeur n'a
  à lui survivre, ni aux appels qui le précèdent dans le même bloc sans lire de variable
  (`write(2, "...", n) ; abort()`). Les branches d'erreur d'`alloc_*` coûtaient trois
  `push` / `pop` sur le chemin normal : plus aucun, `n` reste dans rdi.
- Les fonctions de la libc restent opaques pour le simulateur.

### Tests : `test "nom" { ... assert(...) ... }`

```
test "somme u64" {
    var s: u64 = sum_u64(T, 4)
    assert(s == 10)
}
```

`cpu-lang test fichier.cl` exécute les tests **sur la machine** : chaque bloc devient une
fonction `cl_test_k() -> u64` (`assert(c)` : `if (!(c)) { return <ligne> }`), assemblée comme
par `build` et appelée par un harnais lui aussi écrit en cpu-lang, un processus fils par test
(un plantage n'échoue que son test) :

```
✔ double  (tt.cl:11)
✘ faux exprès  (tt.cl:27)  ligne 30 : assert(s == 10)
✘ plante  (tt.cl:33)  signal 11 (plantage)
```

- `assert` n'existe que dans un bloc `test` ; les blocs sont ignorés par `build`, `sim`, `check`.
- Les tests d'un module ne sont pas importés, ni les globales dont seuls ses tests se servent.
- `std.reduce` et `std.vec` ont leurs tests : chaque fonction comparée à une boucle scalaire
  pour n de 0 à 64 (boucle principale vide, pleine, chaque taille de reste), et une
  sentinelle vérifie que rien n'est écrit après n.
- Les conditions sur des flottants (`if (x < y)`, `assert(m == want)`) sont des `vucomiss` /
  `vucomisd`, qui posent les drapeaux comme une comparaison non signée (`jb`, `ja`, `je`).
  Elles comparaient auparavant par un `cmp xmm` que l'assembleur refusait. Un NaN rend `==`
  vrai : corrigé. `<` et `<=` sont testés à l'envers (`b > a` : `ja` / `jae`, faux sur NaN),
  `==` vérifie aussi PF (`jp`), comme en C : sur NaN, tout est faux sauf `!=`. L'interpréteur
  du simulateur suit les flottants (voir *Branchements*) : une branche sur un flottant décrit
  par `@data` se décide sur sa valeur, sinon sur son `@branch`.
- `assert` prend une expression : `assert(sum_u64(T, 4) == 10)`, `assert(F[1] > 2.0)`,
  `assert(ok)` ; un côté calculé passe par une variable du type de l'autre côté.

#### Le tas de garde : `heap_init_guard` (#85)

Étage 3 de #76, comme Electric Fence : dans un test, `heap_init_guard(&h, plafond)` à la place
de `heap_init` donne un tas de garde. Chaque bloc a ses propres pages, sa fin contre une page
protégée (`mprotect`) ; un bloc rendu est protégé tout entier et gardé en quarantaine (les 1024
derniers, les plus anciens rendus au noyau). `std.pool`, `std.arena`, `Vec`... qui prennent ce
tas en profitent sans rien changer. Le test s'arrête et dit pourquoi :

```
✘ fuite  (g.cl:28)  fuite : 2 bloc(s) jamais rendu(s) (ligne 9 : 2), tas de garde
✘ après libération  (g.cl:38)  utilisation après libération : bloc alloué ligne 9, rendu ligne 42, octet 0, tas de garde
✘ après la fin  (g.cl:46)  accès après la fin d'un bloc de 24 o alloué ligne 49, 0 o plus loin, tas de garde
✘ deux fois  (g.cl:53)  ligne 58 : double libération d'un bloc alloué ligne 9, déjà rendu ligne 57, tas de garde
✘ taille  (g.cl:61)  ligne 65 : dealloc de 32 o pour un bloc de 16 o, tas de garde
```

- **Les fuites** : à la fin de chaque test, les blocs encore alloués, comptés par ligne
  d'allocation. Pour un `Pool`, `assert(pl.live == 0)` dit la même chose plus tôt, avec son
  compteur.
- **La ligne** : `cpu-lang test` écrit `cl_site(ligne)` devant chaque instruction du fichier
  testé qui appelle (même de loin) `alloc` ou `dealloc` ; le tas la garde avec le bloc. C'est la
  ligne la plus proche de l'allocation dans le fichier : celle de `alloc` dans `make`, pas celle
  de l'appel à `make`.
- **Le binaire de test seulement** : `std.alloc` teste `h.guard` sous `comptime if (CL_TESTING
  == 1)`, une constante que `cpu-lang test` passe à 1. Ailleurs (`asm`, `sim`, `bench`),
  `heap_init_guard` est `heap_init` et `alloc` est inchangé : le tas de garde fausserait les
  mesures (un `mmap` par bloc), il n'est donc jamais là quand on mesure.
- **Ce qui échappe** : un débordement plus petit que le bourrage d'alignement (le bloc finit à
  `align_of(T)` près de la page protégée), une lecture avant le début du bloc, une adresse
  calculée qui tombe dans un autre bloc.

#### Sous valgrind : `cpu-lang test --memcheck` (#84)

Étage 3 aussi : memcheck travaille sur le binaire, donc sur l'assembleur généré (ASan, lui,
instrumente le C à la compilation). `cpu-lang test --memcheck f.cl` lance les tests sous
`valgrind --tool=memcheck --leak-check=full`. Le tas de `std.alloc` n'est pas `malloc` : dans le
binaire de test seulement, `alloc`, `dealloc`, `std.pool` et `std.arena` disent à valgrind leurs
blocs par des requêtes client (`MALLOCLIKE_BLOCK`, `FREELIKE_BLOCK`, `MAKE_MEM_NOACCESS` /
`UNDEFINED` / `DEFINED` : la séquence `rol rdi, 3 ; rol rdi, 13 ; rol rdi, 61 ; rol rdi, 51 ;
xchg rbx, rbx` de `valgrind.h`, dans `lib/harness/valgrind_x86_64.s`). Hors de valgrind, ces
requêtes ne font rien ; hors du binaire de test (`asm`, `sim`, `bench`), elles n'existent pas
(`comptime if (CL_TESTING == 1)`). Un test dont le processus a une erreur échoue, avec la ligne
du `.cl` (la plus proche dans le fichier testé) :

```
✘ fuite  (m.cl:42)  memcheck : ligne 10 : fuite de 16 o ; ligne 10 : fuite de 16 o
✘ après libération  (m.cl:52)  memcheck : ligne 58 : lecture invalide de 8 o
✘ non initialisée  (m.cl:63)  memcheck : ligne 70 : valeur non initialisée lue
✘ arène remise à zéro  (m.cl:76)  memcheck : ligne 85 : écriture invalide de 8 o
```

- **Ce que valgrind voit** : un bloc rendu (lu ou écrit ensuite), un octet jamais écrit dont une
  décision dépend, un bloc perdu (plus aucune adresse ne le désigne), l'arène après
  `arena_reset`. Un bloc repris aussitôt par la liste libre redevient valide pour lui : le tas de
  garde (`heap_init_guard`) attrape ce cas, pas memcheck.
- **x86-64 seulement** : sous qemu, valgrind ne tourne pas ; `--memcheck` le dit et s'arrête.
  Le harnais d'aarch64 a sa séquence aussi (`valgrind_aarch64.s`), pour une machine aarch64.
- **Pour valgrind** : les lignes `.cfi_undefined` (utiles à gdb) sont retirées du binaire de
  `--memcheck`, sans quoi il ne remonte pas la pile ; un mot en `.data` fait que le segment
  inscriptible est lu depuis le fichier, ce qu'il attend pour lire symboles et lignes.

#### Courses : `cpu-lang test --helgrind`, `--drd` (#92)

Étage 3, pour les threads : `examples/races.cl`. `--helgrind` ou `--drd` lance les tests sous
l'outil de valgrind (TSan, lui, instrumente le code à la compilation). Les deux suivent pthreads ;
les threads, verrous et atomiques de cpu-lang n'en sont pas. Le binaire de test leur dit donc ce
que chacun signifie, par des requêtes client (`cl_hg`, `src/cpu_lang/races.py`) :

- **la fin d'un thread** : le noyau la signale par un futex, qu'ils ne suivent pas. Après sa
  fonction, le thread dit happens-before sur son bloc de contrôle, et `thread_join` dit
  happens-after dessus ;
- **une section `lock`** : les mots du verrou sortent de la vérification, puis « pris » et
  « rendu » encadrent la section. Ce qu'il garde est vérifié, et Helgrind voit l'ordre des prises ;
- **une atomique** : sa case sort de la vérification. Une écriture `release` (ou `seq_cst`) dit
  happens-before sur la case, une lecture `acquire` (ou `seq_cst`) happens-after : un drapeau
  publié ordonne ce que le lecteur fait ensuite, comme le processeur.

Hors de `--helgrind` / `--drd`, rien de tout cela n'existe (`comptime if (CL_RACES == 1)`, et
l'abaissement de `lock` sans annotation) : l'assembleur est le même. Un test où l'outil voit une
erreur échoue, avec la ligne :

```
✘ racy_by_4  (races.cl:63)  helgrind : ligne 22 : course : lecture de 8 o ; ligne 22 : course : écriture de 8 o
✔ shared_by_4  (races.cl:75)
✔ locked_by_4  (races.cl:87)
✘ deux_ordres  (races.cl:101)  helgrind : ligne 56 : verrous pris dans les deux ordres, 56 puis 57, mais 48 puis 49 avant
```

- **Helgrind** voit les courses et les verrous pris dans les deux ordres, même par un seul
  thread (l'interblocage qui attend deux threads).
- **DRD** voit les courses, pas l'ordre des verrous. Il suit aussi les tableaux sur la pile
  (`--check-stack-var=yes`), où les tests gardent les leurs. Il ne libère un thread qu'à son
  `pthread_join` : au-delà de quelques centaines de threads dans un test, il s'arrête, et le
  test le dit (« drd s'est arrêté (drd_thread.c:227) »). Il est aussi bien plus lent sur un
  programme qui fait beaucoup d'atomiques (`examples/mpmc.cl`).
- **x86-64 seulement**, comme `--memcheck`, et un outil à la fois.

### Disposition de la mémoire : `cpu-lang layout`

Où vit chaque donnée, à l'octet près :

- **structures** : décalage, taille et type de chaque champ, **trous** de bourrage
  (`struct Item { id: u32, weight: u8, price: f64 }` : 3 octets perdus avant `price`, 19 %),
  alignement, nombre d'éléments par ligne de 64 o. Des contrats les fixent, vérifiés à la
  compilation (erreur qui nomme les trous) :

  ```
  @expect(padding == 0)
  @expect(size <= 16)
  struct Item { price: f64, id: u32, weight: u8, flags: u8, n: u16 }
  ```
- **globales** : section (.rodata/.data/.bss), décalage, alignement, lignes de cache
  occupées. `global buf: [f32; 256] align 64` la pose sur une ligne ; l'assembleur
  (`.p2align`) et le simulateur la placent de la même façon (mêmes lignes coupées, même
  aliasing 4K).
- **TLB de données** : chaque accès traduit sa page (DTLB de premier niveau, STLB, puis
  parcours de la table des pages : 7 + 20 cycles ajoutés au load sur Golden Cove, 8 + 160
  sur Gracemont). Un cœur ne mène que quelques parcours à la fois (2 sur Golden Cove, 4 sur
  Gracemont) : un load qui doit parcourir la table attend qu'un des parcours en cours finisse.
  Valeurs ajustées (`bench --method tsc`, i7-1260P) sur 65 536 lectures aléatoires de 4 Mio
  de lignes réparties sur 8 192 pages, au-delà du STLB : dépendantes, 79,5 cycles chacune
  sur Golden Cove (80,9 simulés) et 199 sur Gracemont (197) ; indépendantes, 9,88 (9,92) et
  32,1 (30,6). Gracemont parcourait la table en 35 cycles et sans limite : 8,9 simulés pour
  32,1 mesurés. Une colonne de matrice
  (un saut de 32 Kio par accès, 4096 pages pour 2048 entrées de STLB) parcourt la table à
  chaque accès ; `@data(page_kib = 2048)` simule des pages de 2 Mio, qui couvrent tout avec
  64 pages. Métriques `dtlb_misses_per_iter`, `page_walks_per_iter`. Celles d'un défaut de DTLB
  servi par le STLB restent des approximations publiées (les compteurs `DTLB_LOAD_MISSES.*` demandent
  `perf_event_paranoid ≤ 2`).
- **plusieurs cœurs, une ligne** (`examples/cores.cl`) : `@data(threads = 4, counts.stride = 8)`
  fait exécuter la boucle par 4 cœurs au même rythme, le cœur t sur `counts + t*8` (un
  tableau sans `stride` est commun). Le simulateur suit la cohérence des lignes (MESI
  simplifié) et sépare le **vrai partage** (mêmes octets) du **faux partage** (octets
  différents, même ligne de 64 o) : métriques `sharing_per_iter`, `false_sharing_per_iter`,
  contrat `@expect(false_sharing_per_iter == 0)`. Un load qui n'est pas servi par son propre
  store buffer attend la ligne (≈100 cycles, approximatif). Le coût sur les stores n'est pas
  simulé, et c'est mesuré : sur cette machine, des compteurs voisins coûtent ×1,27 (`+=`) et
  ×1,0 à ×1,4 (stores seuls) ; le store buffer et la fusion des stores l'absorbent. Une
  première version qui facturait chaque store prédisait ×14 : retirée. `cpu-lang bench` lance
  vraiment les N threads, chacun sur un cœur à lui (pas l'hyperthread d'un autre), avec le
  même décalage, et mesure le cœur 0 (voir les atomiques, plus haut). Avec `@data(smt = 2)`,
  les deux threads tournent sur les deux hyperthreads d'un même cœur.
- **pile de chaque fonction** : registres sauvegardés, zone rouge ou cadre, adresse de chaque
  variable évincée et de chaque tableau local, et l'**alignement réellement garanti** : rsp
  vaut 8 mod 16 à l'entrée, un cadre l'aligne sur 16, jamais sur 32. Un tableau de flottants
  lu en ymm peut donc couper des lignes : c'est signalé.

### Fonctions typées

`fn f(a: ptr<f32>, n: u64) -> f32` déclare ses paramètres et son résultat ; `y = f(a, n)`,
`f(a, n)` seul sur sa ligne et `return expr` font le reste. Tout ce qu'un appel coûte reste
visible dans l'assembleur et le rapport (`examples/functions.cl`) :

- **appels dans les expressions** : `x = h(g(a), b) - g(0)`, `return sq(x) + sq(y)`,
  `T[g(1)]`, `match (g(x))`. Chaque appel est d'abord calculé dans sa propre variable, les plus
  internes d'abord, de gauche à droite, et l'assembleur le montre comme une instruction à part
  (`# 18: var __c18_0: u64 = g(a)` puis `var __c18_1: u64 = h(__c18_0, b)`) : un appel écrit
  les registres caller-saved, l'allocateur doit le voir là où il a lieu. Une division entière
  dans une expression est sortie de la même façon (`x = a / b + 1`, `return (a / b, a % b)`).
  Une fonction à plusieurs résultats n'est pas une valeur : `d(a) + 1` est une erreur qui
  propose `a, b = d(a)`. Dans une condition, un appel, un indice ou une division après `&&` / `||` n'est
  calculé que si les termes d'avant ne décident pas (#248) : la condition est alors calculée
  dans un drapeau `u8`, terme par terme (`if (k < n && f(s[k]))` donne `__c = 0 ; if (k < n)
  { __c = f(s[k]) != 0 }`, puis `if (__c != 0)`), et une boucle la recalcule à la fin de chaque
  tour. Ce test coûte un saut de plus que la forme écrite à la main ; une condition sans rien à
  calculer garde son code ;

- **arguments** chargés dans les registres System V (rdi, rsi... ; xmm0, ymm1...) ; au-delà
  du 6e entier, posés en bas du cadre (`mov qword ptr [rsp + 8], 40`) ; chaque argument est
  calculé directement dans son registre, qu'aucun temporaire de son calcul ne peut prendre ;
- **registres, appel par appel** : une variable vivante à travers un appel évite les registres
  que **cet appel-là** touche : ses arguments, le résultat, et ce que l'appelée écrit vraiment
  (analysé, transitivement ; inconnu, libc ou récursion : tous les caller-saved). Une variable
  qui ne traverse que `one(x)` peut donc occuper rsi...r9, les arguments d'un autre appel
  (avant : l'union de tous les appels de la fonction, qui envoyait des variables en
  callee-saved avec `push`/`pop`). `norm2` garde `s` en xmm2 parce que `sq` n'écrit que xmm0.
  Sinon, callee-saved (`fib` : n, a en rbx, rbp), ou la pile. Un paramètre dont le registre
  est écrit par un appel qu'il traverse est recopié à l'entrée (`mov rbx, rdi`) ;
- **arguments en copie parallèle** : une variable peut être dans le registre d'un autre
  argument ; chaque argument est chargé quand plus aucun autre ne lit sa destination, et un
  cycle (rsi ↔ rcx) passe par un temporaire, recopié dès que possible
  (`code(f, e, d, c, b, a)` : trois échanges, deux temporaires suffisent). Testé sur la machine
  (échange, cycle de 3, rotation, inversion, expressions, flottants) ;
- **résultat où il arrive** : `y = f(...)` et `return y` préfèrent rax / xmm0, et partagent
  ce registre avec un argument qui meurt à l'appel : `t = six(..., r)` puis `return t` ne
  coûte aucune copie. `hello.cl` : `m` est calculé directement dans xmm0 pour `printf` ;
- **pile** : `rsp` aligné sur 16 à chaque appel (`sub rsp, 8` si les `push` ne suffisent pas) ;
- **résultat** dans rax / xmm0 / ymm0 ; `return x * x` se calcule directement dans xmm0
  (`vmulss xmm0, xmm0, xmm0`) ; une fonction sans `-> type` reçoit un `ret` implicite ;
- **coût** : `norm2` (un appel à `sq` par élément) coûte 3 c/itér. sur Golden Cove : `call`,
  `ret` et le retour de boucle sont 3 sauts pris, le front-end en suit un par cycle.
- **plusieurs résultats** : `fn divmod(a: u64, b: u64) -> (u64, u64)` renvoie `return (q, r)`
  comme le System V renvoie une petite struct : les entiers dans rax puis rdx, les flottants dans
  xmm0 puis xmm1 (`-> (f64, f64, u64)` : xmm0, xmm1, rax). L'appelant les reçoit avec
  `var (q: u64, r: u64) = divmod(a, b)` ou `q, r = divmod(a, b)`. Aucun passage par la mémoire :
  au-delà de deux résultats par classe, c'est une erreur qui le dit (le System V les renverrait
  par un pointeur caché, donc une copie). Les copies se font toutes ensemble, et un croisement
  (`q` dans rdx, `r` dans rax) coûte un seul `xchg`. L'assembleur annonce où vont les résultats :
  `# 4: return (q, r)  [résultats dans rax, rdx]` et
  `# 18: q, r = divmod(a, b)  [résultats : q <- rax, r <- rdx]`.

### Front-end

Les instructions passent par le front-end avant le renommage :

- **Disposition du code** : chaque fonction est assemblée par elfas (les octets de GNU `as`), qui donne la taille
  exacte de chaque instruction (colonne « o »). Par exemple, `cmp rdx, 128` fait 7 octets,
  parce que 128 ne tient pas dans un immédiat signé de 8 bits. Le rapport indique aussi la taille
  de la boucle, les lignes de 64 octets qu'elle occupe et son alignement.
- **uop cache (DSB)** : 8 uops par cycle, et **un seul saut pris par cycle**. Un saut pris
  s'exécute sur p0 ou p6, comme un saut non pris (mesuré : 41 sauts pris par tour servis par
  l'uop cache, `uops_dispatched` 30,8 sur p0 et 10,6 sur p6).
- **Décodeurs legacy (MITE)**, avec `--frontend mite` (code trop gros pour l'uop cache, ou
  premier passage) : une fenêtre alignée de 32 octets par cycle, 6 instructions au plus. Une
  instruction à cheval sur deux fenêtres est décodée avec celle qui contient sa fin. Chaque saut
  pris fait repartir sur une nouvelle fenêtre. L'alignement de la boucle compte donc.
- Une file de 144 uops (IDQ) sépare le front-end du renommage. Après une mauvaise prédiction,
  le front-end s'arrête jusqu'à la résolution du saut.

`examples/frontend.cl` : à données égales, un `if` dont le cas fréquent ne saute pas tourne à
1,0 c/itér. ; écrit dans l'autre sens, il saute à chaque fois : 2,0 depuis l'uop cache
(`--frontend dsb`), 1,0 rejoué par le LSD (le cas par défaut, mesuré 1,07). Déroulée deux fois,
3,0 et 1,5 (mesuré 1,6). En décodage legacy, la première version passe à 2,0 : la boucle (26
octets, début à +16) est à cheval sur deux fenêtres de 32 octets.

**Cache d'instructions.** Le rapport mesure l'empreinte du code exécuté (la boucle et les
fonctions qu'elle appelle) : lignes de 64 octets, uops, sites de saut. Il la compare au L1i
(32 Ko, 8 voies, set par set), à l'uop cache (4096 uops) et au BTB (12K entrées).

- `--frontend auto` (défaut) : LSD si la boucle peut être rejouée (voir ci-dessous), sinon
  uop cache si le code y tient, décodeurs legacy sinon. `--frontend lsd|dsb|mite` force une source.
- Si le code déborde du L1i, les lignes sont simulées (L1i devant le L2/L3, prefetch de ligne
  suivante) : le front-end attend chaque ligne manquante la latence du niveau qui la sert.
- Le **premier passage à froid** (lignes venues de la DRAM) est donné à part : c'est un coût
  unique, pas par itération.

Une boucle de 4200 instructions AVX de 9 octets (37 Ko) déborde des deux : 63 défauts L1i par
itération, décodeurs legacy. Hypothèses : le L1i ne partage pas le L2/L3 avec les données
dans le modèle, pas d'iTLB.

**Les voies de l'uop cache** (Golden Cove ; Intel ne publie pas la géométrie, elle est
mesurée sur l'i7-1260P avec `idq.dsb_uops`, `idq.mite_uops`, `lsd.uops`,
`dsb2mite_switches.penalty_cycles`). Le code est rangé par fenêtres de 64 octets, chacune
en **voies** ; une voie finit à un saut pris à chaque passage (`jmp`, ou un `jcc` toujours
pris), à 6 uops, ou à la fin de la fenêtre. Seul le code exécuté prend des voies (un bras de
`match` jamais choisi n'en prend pas).

| fenêtre de 64 o, blocs finis par un `jmp` | uops du décodeur | cycles / tour |
|---|---|---|
| 5 blocs de 2 `add` | 0,3 sur 16 | 4,9 |
| 6 blocs de 2 `add` | 5,4 sur 19 | 12,5 |
| 6 blocs d'un seul `add` | 4,1 sur 13 | 12,9 |
| 6 blocs de 4 `add` (84 o : 4 + 2 par fenêtre) | 0,1 sur 31 | 5,6 |
| 6 blocs finis par un `jne` toujours pris | 4,3 sur 19 | 12,9 |
| 10 blocs finis par un `je` jamais pris | 0 sur 31 | 5,2 |
| 3 blocs de 11 `nop` (12 uops : 2 voies chacun) | 17,4 sur 37 | 7,6 |

Au-delà de **5 voies** par fenêtre, une partie du code vient des décodeurs, avec ~7 cycles à
chaque bascule ; on y reste jusqu'au prochain saut pris. Ce n'est pas toute la fenêtre : 6
blocs en boucle donnent 1,7 bloc décodé par tour, 8 blocs 3,7 (LRU les manquerait tous). Le
modèle garde 5 voies par fenêtre qui déborde, remplacées au hasard (tirages déterministes),
et bascule vers les décodeurs à chaque voie absente. Sur `run_switch` (`vm.cl`) : 0,24
bascule et 1,5 uop décodée par itération simulées, 0,25 et 1,2 mesurées ; 6,62 cycles
simulés pour 6,83 mesurés (4,73 avant, −30 %). Les autres exemples ne changent pas : les
gestionnaires de `luavm` sont plus longs qu'une fenêtre n'a de voies. Le rapport le dit à la
ligne `code` (« fenêtre(s) de 64 o en partie hors de l'uop cache »).

**Contrats sur le code.** Que le code tienne dans le L1i ou l'uop cache se vérifie comme le
reste, par `@expect` sur la boucle (son corps et les fonctions qu'elle appelle) :

```
@expect(frontend == lsd)             // d'où viennent les uops : lsd | dsb | mite
@expect(code_lines <= 2)             // lignes de 64 o exécutées
@expect(code_uops <= 4096)           // capacité de l'uop cache (Golden Cove)
@expect(branch_sites <= 64)          // sauts à garder dans le BTB
@expect(l1i_misses_per_iter == 0)    // en régime établi : le code reste dans le L1i
```

Un déroulage trop généreux, une fonction appelée qui grossit, un `comptime for` de trop :
le contrat échoue (`sim` sort en 1) au lieu de laisser le front-end ralentir en silence.
Le passage à froid (premier appel), lui, est un coût unique affiché à part.

**LSD (loop stream detector).** Sur Golden Cove, une boucle sans saut ni appel indirect
dont les uops tiennent dans l'IDQ (144) est rejouée depuis cette file : jusqu'à 6 uops par
cycle, à travers le saut arrière, sans uop cache, sans décodeurs, sans lecture du L1i. Les
sauts internes ne l'en empêchent pas (mesuré, `lsd.uops` contre
`uops_issued.any`, trois `add` et la boucle) :

| saut interne                    | cycles | uops émises | LSD  |
|---------------------------------|-------:|------------:|-----:|
| aucun                           |   1,60 |        4,18 | 3,95 |
| `jcc` jamais pris               |   1,04 |        6,07 | 6,00 |
| `jcc` toujours pris             |   1,04 |        5,07 | 5,00 |
| `jcc` pris une fois sur deux    |   1,59 |        5,57 | 5,50 |
| un `jmp`                        |   1,30 |        5,07 | 4,29 |
| cinq `jmp` (vers l'instruction suivante) | 12,0 |  9,11 | 0    |

`search.cl` `first_above` sort aussi du LSD (7,9 uops sur 8,3 par itération). Douze `add r, imm32` (7 octets, 4 par fenêtre de 32 o) coûtent 4,0 c/itér. par les
décodeurs et 2,9 rejoués par le LSD (mesuré 2,86 à 2,92 : l'`add rax, 1` replié s'exécute aussi).
Gracemont n'a pas de LSD dans le modèle.

**Des parts reproductibles.** La part des tours que le LSD sert quand le chemin change
(`exp(-lsd_relock × changements)`) et ce qu'un appel répété garde de ses erreurs de prédiction
(`(mémoire / m) ** falloff`, `a × q ** -b`) ne passent pas par la libm (dont glibc choisit la
variante au démarrage : le dernier bit peut changer d'une machine à l'autre) mais par
`sim/detmath.py` : exp, log et pow écrits avec `+ - * /` seuls, sans FMA, un polynôme fixe
(Taylor au degré 13 après réduction par ln 2 ; atanh jusqu'à s^23). Les mêmes bits partout, et
le portage du simulateur en cpu-lang (#947) les refait à l'identique. Écart à la libm : 1 ULP
pour exp, 2 pour log, une vingtaine pour pow ; aucune sortie de `cpu-lang sim` ni contrat n'a
changé sur les exemples et les bancs.

**Les `jmp` dans le LSD.** Ce qui arrête le rejeu n'est pas le `jmp`, c'est une fenêtre de 64
octets qui demande plus de voies que l'uop cache n'en a (cinq ; un saut pris finit une voie).
Un `add` et un `jmp` vers l'instruction suivante, répétés dans une fenêtre : 90 à 96 % rejoués
jusqu'à quatre `jmp` (1,9 cycle), rien à partir de cinq (12 cycles). Espacés, les `jmp` sont
suivis à trois par cycle, saut arrière compris (les `jcc`, `call` et `ret` à deux) :

| `jmp` par tour | 2 | 4 | 6 | 8 |
|---|---:|---:|---:|---:|
| mesuré | 1,01 | 1,67 | 2,34 | 3,00 |
| simulé | 1,00 | 1,67 | 2,34 | 3,00 |

Un `if` / `else` dont le `else` est sauté passe de 2,0 cycles simulés à 1,17 (mesuré 1,17 à
1,20). Trois de suite : 2,83, mesuré 3,0. Cinq de suite : 3,0, mesuré 4,0, non expliqué. Au-delà
des cinq voies, le modèle surestime : 19 cycles pour cinq `jmp` serrés, 8 à 12 mesurés.

**Les appels dans le LSD.** Golden Cove rejoue aussi une boucle qui appelle une fonction, avec
le corps de cette fonction : `lsd.uops` égal aux uops émises, pour une chaîne de 1 à 5 appels
imbriqués (`f1` appelle `f0`, ...) comme pour `sum_with_call` (99 %). La fonction appelée doit
être du code sans branchement du programme. La récursion `is_even` / `is_odd`, dont le chemin
change à chaque tour (`i & 7`), reste à 0 % dans le LSD. Depuis le LSD, le front-end suit deux
sauts pris par cycle à l'intérieur du tour (un `call` et son `ret`), plus le saut arrière. Le
modèle suivait un saut par cycle depuis l'uop cache : 2 cycles par niveau d'appel au lieu de 1.

Sur Gracemont, la même chaîne coûte 2 cycles par niveau, puis 4 à partir de la profondeur 2.
Ce n'est pas le nombre de sauts : 13 `jcc` pris espacés passent à un par cycle. C'est le cadre.
Chaque fonction de cpu-lang fait `sub rsp, 8` / `add rsp, 8` autour de son appel, pour aligner
la pile. Écrire `rsp` après un `call` ou un `ret` force le stack engine à replier son décalage
dans `rsp` : une uop de synchronisation sur la chaîne de `rsp`, soit 2 cycles par écriture et 4
par niveau. Avec `push` / `pop` à la place, que le stack engine suit seul : 1 cycle par saut
pris, sans palier. Golden Cove ne paie rien de tel. Mesuré (`perf stat`, l'autre hyperthread
au repos ; avant, les mesures de ce cas étaient faussées par lui, du simple au double) :

| profondeur (sauts pris) | 0 (3) | 1 (5) | 2 (7) | 3 (9) | 4 (11) | 5 (13) |
|---|---:|---:|---:|---:|---:|---:|
| Golden Cove, mesuré | 1,36 | 3,02 | 4,02 | 5,02 | 6,02 | 8,03 |
| Golden Cove, simulé | 1,50 | 2,50 | 3,50 | 4,50 | 5,50 | 6,50 |
| Gracemont, mesuré | 4,01 | 6,01 | 8,02 | 12,0 | 16,0 | 20,0 |
| Gracemont, simulé | 3,00 | 5,00 | 8,00 | 12,0 | 16,0 | 20,0 |

La règle de livraison a été choisie parmi plusieurs, sur 22 mesures. Une boucle qui appelle
`f0` (profondeur 0) ou `f1` (profondeur 1), avec 0 à 8 `nop` de plus, et des boucles sans
appel. Chaque cycle délivre au plus 6 uops, sans couper une instruction (un `call` fait 2
uops), et s'arrête au 2e saut pris interne. Le saut arrière n'en fait pas partie, mais un seul
passe par cycle. Mesuré (cycles par itération, autre hyperthread au repos) et simulé :

| `nop` en plus | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| profondeur 0, mesuré | 1,02 | 1,23 | 1,42 | 2,02 | 2,01 | 2,02 | 2,02 | 2,28 | 2,46 |
| profondeur 0, simulé | 1,00 | 1,33 | 1,50 | 2,00 | 2,00 | 2,00 | 2,00 | 2,33 | 2,50 |
| profondeur 1, mesuré | 2,02 | 3,02 | 3,02 | 3,02 | 3,02 | 3,02 | 3,03 | 3,03 | 3,41 |
| profondeur 1, simulé | 2,00 | 2,50 | 2,50 | 3,00 | 3,00 | 3,00 | 3,00 | 3,50 | 3,50 |

19 points sur 22 à 0,1 cycle près. Les trois autres sont des demi-cycles en profondeur 1 : la
machine arrondit au cycle entier là où le modèle alterne entre deux tours. Les variantes
essayées font moins bien : compter le saut arrière, couper un `call`, finir le cycle après
chaque `ret`, ou interdire un appel après le saut arrière.

**Les sauts pris depuis le LSD** : deux par cycle, pas un. Blocs espacés par `.p2align 5`,
chacun finissant par un `jcc` toujours pris, tout rejoué par le LSD :

| sauts pris par tour | cycles | sauts pris par cycle |
|--------------------:|-------:|---------------------:|
| 2                   |   1,12 |                 1,78 |
| 3                   |   1,61 |                 1,86 |
| 5                   |   2,55 |                 1,96 |
| 8                   |   4,05 |                 1,98 |

Pour 8 sauts, `uops_dispatched` donne 4,00 sur p0 et 4,01 sur p6 : la limite est celle des
deux ports de saut. Le saut arrière, lui, reste à un par cycle : une boucle de 1 à 6 uops
tourne à 1,01 cycle par tour ; au-delà, le tour suivant démarre dans le même cycle (7 uops :
1,23 ; 13 : 2,21). Le modèle suit les deux règles : `jumps_over` passe de 2,0 à 1,0 simulé
(mesuré 1,07), `jumps_over_unrolled` de 3,0 à 1,5 (1,6), `branch.cl` `count_sorted` de 1,44
à 1,01 (1,18).

**Une boucle à cheval sur deux fenêtres de 64 o** perd en partie le LSD, au profit des
décodeurs : six `add r, imm32` et la boucle (48 octets), 1,70 cycle tant qu'ils tiennent dans
une fenêtre, de 1,77 à 2,40 selon l'octet de départ quand ils la débordent (`lsd.uops` de 7 à
2,3 sur 7). `search.cl` `find` (la boucle vectorielle, 35 octets) tombe entièrement aux
décodeurs à son adresse dans le harnais (3,0 cycles), au LSD une fois alignée sur 64
(1,70). Non modélisé : la règle n'est pas nette (ni « toute instruction à cheval », ni « toute
boucle sur deux fenêtres »). Le modèle simule 1,50 pour `find`, mesuré 2,0 à 2,3.

**Un saut bien prédit casse une chaîne** : `overflow.cl` `count_overflows` (x *= 3, remis à 1
au débordement, tous les 41 tours) passe de 3,06 à 2,21 cycles simulés avec le LSD, mesuré
3,7 à 4,25. La chaîne du `mul` (4 cycles) se rompt à chaque remise à 1 : quand le prédicteur
du modèle l'a vue venir, les tours suivants démarrent une nouvelle chaîne sans attendre
l'ancienne. Le cœur, lui, rate chaque remise à 1 (0,025 saut mal prédit par itération, contre
0,01 simulé) : c'est le prédicteur du modèle qui est trop bon.

Non modélisés : le LSD à cheval sur deux fenêtres, les pénalités de préfixes
changeant la longueur, les restrictions du décodeur complexe.

Hypothèses actuelles : pas d'aliasing store→load, sauf sur les emplacements fixes de la pile
(`[rsp ± k]` : spill), reliés comme des registres, et entre les adresses que `@data` rend
communes ;
sans `@data`, loads toujours en L1. Latences et débits des caches : approximations
(Chips and Cheese, Intel), à calibrer avec `cpu-lang bench`.

### Deux microarchitectures : Golden Cove et Gracemont

L'i7-1260P a deux types de cœurs : `--uarch golden_cove` (P-cores, CPU 0-7, défaut) et
`--uarch gracemont` (E-cores, CPU 8-15). `cpu-lang uarch list` les affiche, et `bench`
s'épingle sur le bon type de cœur.

Gracemont diffère sur presque tout ce que le langage rend visible :

| | Golden Cove | Gracemont |
|---|---|---|
| front-end | uop cache 4096 uops, 8 uops/cycle | pas d'uop cache : 2 grappes de 3 décodeurs, un bloc par cycle |
| renommage | 6 de large | 5 de large |
| ports | 5 ALU, 3 loads, 2 stores | 4 ALU, 2 sauts, 2 loads, 2 stores, 3 vectoriels |
| vecteur | 256 bits | 128 bits : une opération ymm = 2 uops, un accès ymm = 2 accès |
| macro-fusion cmp+jcc | oui | non (hypothèse) |
| L1d / L1i / L2 | 48 Ko / 32 Ko / 1,25 Mo | 32 Ko / 64 Ko / 2 Mo partagé par 4 cœurs |

uops.info ne donne **pas de ports** pour Gracemont, faute de compteurs par port sur ce cœur.
Le simulateur affecte chaque uop à une classe d'unités (ALU, sauts, vecteur) et déduit le
nombre de ports du débit mesuré de la forme registre : `add` 0,25 donne 4 ALU, `imul` 0,5
donne 2 ports, `vpand ymm` (2 uops) 0,67 donne 3 ports. Le rapport l'indique (« ports déduits
du débit mesuré »).

Quelques résultats : `dot_4acc` passe de 4,0 à 8,0 c/itér. (16 loads de 128 bits sur 2 ports ;
llvm-mca `-mcpu=gracemont` annonce 6,0, mais uops.info mesure un débit d'un `vmovups ymm`
par cycle). `falls_through` (`examples/frontend.cl`) passe de 1,0 à 1,5 : un bloc de
7 instructions se décode à 3 par cycle et par grappe, et les deux grappes se relaient.

**Une fenêtre de 32 octets par cycle.** Une boucle de 6 instructions (20 octets à partir de
+16) était simulée entre 1,20 et 1,66 cycle par tour ; mesurée (compteurs, CPU 10), elle
en fait 2,00, avec 0, 1, 2 ou 3 lectures parmi ses instructions. La même boucle, placée à
+32, donc dans une seule fenêtre de 32 octets alignée, mesure 1,61 (ses ports ALU). C'est
le chargement : une fenêtre alignée de 32 octets par cycle. Le modèle coupe donc chaque bloc
(jusqu'au saut pris suivant) en morceaux aux frontières de fenêtre, et le prédicteur en
distribue un par cycle. Tous les morceaux d'un bloc vont à la même grappe ; un saut pris
fait passer à l'autre. Le remplissage d'alignement qui suit un `ret` n'est pas compté : une
instruction fait au plus 15 octets. Sur 43 fonctions mesurées sur l'E-core (exemples et
sondes), l'écart médian entre simulé et mesuré passe de 18,9 % à 11,0 % : 17 se
rapprochent, 3 s'éloignent. Ce sont `count_random` et `count_declared` (déjà loin : 10,6
simulés pour 2,9 mesurés), et `sum_checked` (3,47 → 3,00 pour 3,60). La chaîne d'appels de
`test_nested_calls_per_core` tombe juste : 4, 8, 16 cycles pour 4,01, 8,02, 16,0 mesurés
(l'ancien modèle donnait 3 à la profondeur 0). `falls_through` reste court : 1,99 simulé,
2,93 mesuré.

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

Le simulateur est l'outil de tous les jours ; ces trois commandes servent à
**vérifier et calibrer** le modèle.

**`sim --compare`** : un second modèle, sans permissions. Le même corps de boucle passe dans
`llvm-mca` (modèle `alderlake` de LLVM). On compare les cycles par itération, puis
la latence et le nombre d'uops instruction par instruction. Un désaccord désigne
une entrée suspecte dans l'un des deux modèles.

**`bench`** : la mesure réelle. Un harnais écrit en cpu-lang appelle la fonction en lisant les compteurs PMU
(`perf_event_open`, espace utilisateur), épinglé sur un P-core, pour deux tailles.
La différence entre les deux annule le coût de l'appel, et le nombre exact
d'itérations se déduit des instructions retirées. Le banc vérifie aussi les
hypothèses du simulateur (miss L1D, mauvaises prédictions).

**`bench --method tsc`** : sans droit particulier (`perf_event_paranoid` à 4, la valeur
d'Ubuntu et Debian, interdit les compteurs ; `--method auto`, le défaut, y passe seul) et
pour toute fonction qui a des `@data`, pas seulement un noyau à taille variable :

```sh
cpu-lang bench examples/regvm.cl -f run --uarch all   # un P-core et un E-core
```

- **l'appel entier**, avec les valeurs de la simulation : `@data(code = COLLATZ)` passe
  l'adresse de la globale, `a = uniform(0, 255)` un tampon au même contenu octet pour octet,
  au même décalage dans sa page, `x = 2000` sur un `f32` 2000.0 dans xmm0 / s0 (le harnais
  déclare 6 entiers et 8 doubles : System V et AAPCS64 les comptent à part ; un f32 est passé
  dans les 32 bits bas d'un double). Globales et tampons reprennent leur état initial avant
  chaque appel (hors chronométrage), sauf un tampon que le premier appel n'a pas modifié : il
  n'est plus recopié, les appels sont des appels répétés comme ceux du simulateur. Un gather
  qui lit 4 Mio d'une table de 32 Mio trouvait sinon ses lignes chassées du L3 par la copie
  de la table : 29,2 cycles par lecture sur Golden Cove au lieu de 9,9 (47,0 au lieu de 32,1
  sur Gracemont).
- **des cycles cœur, pas du temps** : le TSC compte à fréquence fixe ; chaque essai mesure
  l'horloge du cœur par une chaîne de `add rax, rdx` dépendants (1 cycle chacun, avant et
  après les appels). Pas `add rax, 1` : Golden Cove l'élimine au renommage (environ 5 par
  cycle mesurés), la chaîne mentirait. Par essai l'appel le plus rapide, puis la **médiane**
  des essais : la fréquence varie de quelques % d'une fenêtre à l'autre, et le minimum
  retenait l'essai où le rapport sortait bas (2,8 cycles pour une chaîne de `imul` à 3).
- **par itération** : l'interpréteur du simulateur compte les itérations de la boucle
  principale sur les mêmes données ; le tableau dit aussi celles des autres boucles,
  comprises dans l'appel.
- **la fenêtre simulée** : autant d'itérations que l'appel, au plus 10 000 (`--simulate`).
  Les prédicteurs apprennent : sur la VM `regvm`, 200 itérations donnent 5,8 cycles,
  10 000 donnent 4,0, pour 4,2 mesurés.
- **l'autre hyperthread du cœur** : il partage ports, caches et tampons. Le banc lit son
  activité (`/proc/stat`) pendant la mesure et avertit au-delà de 10 % : une boucle active
  sur le CPU jumeau fait passer `regvm` de 4,3 à 5,8 cycles par instruction.
- **la fréquence bouge pendant un essai** : chaque essai étalonne avant et après ; si les deux
  rapports diffèrent de plus de 2 %, l'essai est refait (le rapport dit combien). Sans cela,
  une boucle de `div` sur Gracemont a été mesurée à 4,7 cycles au lieu de 9 pendant que la
  suite de tests chargeait la machine.
- **un appel trop court est refusé** : sous 20 fois le coût d'un appel vide (et 2 000
  ticks), lire le TSC coûte autant que ce qu'on mesure ; le banc le dit et demande une
  taille plus grande dans `@data`, plutôt qu'un chiffre faux (une machine virtuelle de la CI
  a ainsi rendu 0 cycle pour un appel de 16 itérations).
- **vérifié** : une chaîne de `imul` dépendants mesure 2,97 cycles par itération sur
  Golden Cove (latence 3) et 4,99 sur Gracemont (latence 5), simulés 3,00 et 5,00.
- **les compteurs du cœur, quand ils sont permis** (`perf_event_paranoid` ≤ 2, x86-64, un
  thread) : une passe d'appels à part, après les appels chronométrés, lit les cycles, les
  instructions et les sauts mal prédits autour de chaque appel (`perf_event_open`, espace
  utilisateur, moins ceux d'un appel vide). Un second tableau les met en face de la
  simulation, par itération. À part, parce qu'un `ioctl` juste avant l'appel entre dans le
  noyau, qui dérange caches et prédicteurs : dans la fenêtre du TSC, `run_switch` passait
  de 6,84 à 7,65 cycles. Les cycles comptés recoupent ceux du TSC (6,66 à 6,85 contre 6,76
  à 6,98), sans conversion d'horloge.
- **la fenêtre ne dépasse pas l'exécution** : une boucle sans `@data` est simulée en mode
  libre (le retour en arrière toujours pris : sa borne est inconnue). Une boucle qui, sur
  des données connues, sort réellement après au moins 8 itérations s'arrête maintenant là.
  Avant, la fenêtre de `bench` (autant d'itérations que l'appel) faisait tourner
  `run_switch` après son `Halt`, en répétant le bras `Halt` : 11,6 instructions par
  itération au lieu des 13,3 comptées par le cœur, 3,27 cycles simulés au lieu de 4,73.
  Les simulations des exemples (`cpu-lang sim`, fenêtre de 200) ne changent pas.
- **les uops par port** (Golden Cove) : la même passe lit aussi `uops_dispatched.port_*`
  (sept compteurs, en groupes de quatre ; `pmu_port_events` dans le modèle du cœur). Un
  troisième tableau les compare aux ports où la simulation a envoyé ses uops. Gracemont n'a
  pas ces compteurs. Validé sur les 58 boucles des exemples (`bench --method tsc`, CPU 5, son
  autre hyperthread au repos). Le compteur compte aussi les uops rejouées ou exécutées sur le
  mauvais chemin. Il gonfle donc avec les branchements mal prédits (`count_random` : 3,8 uops
  simulées, 10,2 comptées), les opérations atomiques (`two_counters` : 10 contre 24) et les
  stores qui recouvrent une lecture (`alias:shift` : p4 p9 1,0 contre 6,7). Restent 43
  boucles, sans mauvaise prédiction, sans atomique, au même nombre d'instructions. Le total
  d'uops y est juste (rapport médian 1,01), et 37 sur 43 sont à 20 % près, port par port. Un
  biais demeure : p6 reçoit 0,27 uop par itération de plus que simulé, p5 et p11 0,11 de
  moins. Deux autres choix de port font moins bien. Lier le port dès l'allocation, comme sur
  Gracemont : écart total 1,18 par boucle contre 1,11. Préférer p6 à charge égale ne change
  rien. Un défaut trouvé et corrigé : un diviseur compte une uop sur son port, pas ses 4
  cycles d'occupation (`scale_div` comparé à 4,00 sur p0 pour 1,00 mesuré).
- **la source des uops** (Golden Cove) : une passe de plus lit les cycles, `idq.mite_uops`,
  `idq.dsb_uops` et `lsd.uops` (`pmu_source_events`). Le rapport donne la part des
  décodeurs, de l'uop cache et du LSD, et la source simulée. Il signale une passe dont plus
  de la moitié des uops viennent des décodeurs alors que la simulation suppose l'uop cache
  ou le LSD, et toute passe comptée 1,3 fois plus lente que le meilleur appel chronométré.
  Le régime du front-end change d'une passe à l'autre, pour le même binaire :
  `frontend.cl` `jumps_over_unrolled` a passé des passes entières aux décodeurs
  (`idq.mite_uops` ≈ toutes les uops, 3,4 fois plus lent ; 6 passes sur 8 dans un
  processus), `jumps_over` aussi (74 à 100 % des uops, 2,6 à 3,2 cycles contre 1,0). Le
  TSC garde l'appel le plus rapide et ne le voit pas ; la moyenne des compteurs, si.
  Non modélisé : la cause. Ni les voies de l'uop cache partagées avec l'entrée de la
  fonction (une boucle à 4 voies, sous la limite de 5, reste aux décodeurs 8 passes sur 12 ;
  une autre, qui la dépasserait, jamais), ni l'appel vide placé derrière. Le seul indice
  net : déplacer la boucle de `jumps_over_unrolled` de 16 octets ou plus la fait
  disparaître (0 passe sur 12, contre 5 sur 12).
- **`--method auto` garde la fonction entière** quand le harnais à deux tailles ne reproduirait
  pas les `@data` : contenus des tampons (`uniform`, `const`), deux tampons liés
  (`b = a, b.offset = 8`), threads. `alias.cl`, `shift` mesurait ainsi 0,89 cycle (des
  tampons distincts, sans la chaîne store → load), contre 7,04 au TSC, simulé 7.

**Ce que les ports ont appris** (microbenchmarks, `uops_executed.thread` contre
`uops_issued.any`) :

| boucle (P-core)                    | cycles | uops émises | exécutées |
|------------------------------------|-------:|------------:|----------:|
| 1 `add rax, 1`                     |   1,02 |        2,03 |      2,02 |
| 8 `add rax, 1` (chaîne)            |   1,62 |        9,03 |      3,07 |
| 16 `add rax, 1`                    |   3,03 |       17,04 |      4,77 |
| 8 `add rax, 127`                   |   2,70 |        9,13 |      4,82 |
| 8 `add rax, 2047` (et au-delà)     |   8,04 |        9,06 |      9,04 |
| 8 `lea r10, [rip + tab]`           |   8,06 |        9,06 |      9,05 |

- **`lea r, [rip + symbole]` ne passe que par p1** : 8 par tour prennent 8 cycles. C'est la
  forme `LEA_R_D32` d'uops.info, que la recherche ne trouvait pas (elle cherchait
  `LEA_D32`, p0156). Il sert à chaque `match` en table de sauts.
- **l'`add` immédiat est replié au renommage, mais pas toujours** : environ un par cycle
  s'exécute encore sur un port ALU, et un immédiat de 2047 ou plus n'est jamais replié
  (entre 127 et 1000, en partie). Le modèle exécute le premier `add`/`sub`/`inc`/`dec`
  immédiat de chaque cycle de renommage, sans latence : dans une chaîne store → load,
  `add rcx, 1` coûte 0 cycle (6,02 cycles par tour), `add rcx, rbx` un (7,10). Au-delà de
  1023, il est exécuté avec sa latence.
- **`run_switch`** : les uops exécutées se recoupent (9,3 simulées, 9,1 mesurées par
  itération ; p1 1,09 contre 1,65 au lieu de 0,44). Mais le simulateur charge p5/p11 (2,14
  contre 0,85) là où le cœur charge p0, p1 et p6 : même total sur les ports ALU, autre choix
  de port (le cœur le fixe à l'allocation, le modèle prend le moins chargé à l'exécution).
  Le temps n'en dépend pas ici.

**Gracemont aux compteurs** (E-core, CPU 10 ; pas de compteur par port, mais le topdown
`topdown_be_bound.*` et `uops_issued.any`). `bench -u gracemont` sur tous les exemples : les
petites boucles mesuraient 2 cycles là où le modèle en donnait 1 à 1,6. Microbenchmarks :

| boucle (E-core)                          | mesuré | modèle avant | après |
|------------------------------------------|-------:|-------------:|------:|
| 2 `add` ; `add rax, 1` ; `cmp` ; `jb`    |   1,06 |         1,00 |  1,00 |
| 3 `add` ; `add rax, 1` ; `cmp` ; `jb`    | 1,67 à 2,0 |     1,25 |  1,66 |
| 4 `add` ; …                              | 1,58 à 2,0 |     1,50 |  1,51 |
| 6 `add` ; …                              |   2,06 |         2,00 |  2,00 |
| 4 `add` ; `sub rsi, 1` ; `jnz`           |   1,36 |              |       |

- **le port est choisi à l'allocation** : le temps perdu est compté dans
  `topdown_be_bound.non_mem_scheduler` (l'ordonnanceur entier est plein), pas dans le
  front-end ni dans l'allocation. Une uop liée à un port dès l'allocation y attend même quand
  une autre ALU est libre ; une chaîne courte (`add rax, 1` → `cmp` → `jb`) en souffre plus que
  `sub` → `jnz` à nombre d'uops égal. Le modèle de Gracemont fixe maintenant le port à
  l'allocation (celui qui a le moins d'uops en attente, `ports_at_alloc`) ; Golden Cove garde
  le choix à l'exécution (3 `add` : 1,08 mesuré, 1,00 simulé). Sur les exemples, l'écart moyen
  passe de 38,8 % à 36,1 % : `sum_i…` −30 % → +1 %, `regvm` −15 % → −7 %, `consume` −20 % → −2 %,
  mais `row_sum` −27 % → +18 % ; `find`, `apart`, `local` restent à −26 à −31 %.
- **`dec` / `inc` après un autre écrivain des flags** coûte : `add rbx, r12 ; dec rdi ; jnz`
  1,29 cycle, 1,06 avec `sub rdi, 1` (même nombre d'uops, `uops_issued.any` 3,06 dans les deux
  cas). `dec` garde CF, qu'il doit prendre au dernier écrivain. Non modélisé : le compilateur
  n'émet ni `inc` ni `dec`.
- **lire `dh` après `shr rdx, 16`** ne coûte rien de plus sur Gracemont (une chaîne
  `shr ; movzx edx, dh ; lea` : 3,06 cycles, comme avec `dl`), mais 2 cycles sur Golden Cove
  (5,05 contre 3,05). Les deux sont déjà dans les latences d'uops.info. Ce qui ralentissait
  luavm sur l'E-core avec le décodage `al`/`ah` (plus d'emplacements `fe_bound.decode`) ne se
  reproduit pas isolément.

**Le prédicteur aux compteurs** (`branch-misses`). Une boucle dont un saut est pris sauf une
fois tous les P tours (deux sauts par tour) :

| P (tours)         | 16    | 24    | 32    | 41    | 44    | 48    | 64    |
|-------------------|------:|------:|------:|------:|------:|------:|------:|
| Golden Cove : manqués par période | 0,005 | 0,028 | 0,79 | 1,01 | 0,90 | 1,02 | 1,02 |
| Gracemont         | 0,006 | 0,009 | 0,011 | 0,015 | 0,016 | 1,33 | 1,11 |

- **l'historique du modèle était trop long** : son TAGE (historiques de 5, 15, 44 et 130
  issues) apprenait jusqu'à P = 65. `overflow.cl` `count_overflows` (x *= 3, remis à 1 tous
  les 41 tours) y perdait sa chaîne de `mul` à chaque remise à 1 bien prédite : 2,21 cycles
  simulés, 3,7 à 4,25 mesurés, 0,01 saut mal prédit pour 0,025. Chaque cœur a maintenant ses
  longueurs (`tage_histories`), cherchées pour donner les mêmes bornes : Golden Cove
  (4, 10, 22, 46), Gracemont (5, 15, 36, 88). Gracemont retient deux fois plus loin que
  Golden Cove. `count_overflows` : 4,51 cycles, 0,03 saut mal prédit par itération.
- **un appel répété est connu du prédicteur** : le harnais de `bench` rappelle la fonction avec
  les mêmes données, et le cœur retient ses sauts d'un appel à l'autre. La simulation de
  `bench` passe donc deux fois les issues dans le prédicteur et compte la seconde
  (`repeated`) ; `cpu-lang sim` garde un seul passage (des données vues une fois). `luavm` :
  0,054 saut mal prédit par itération à froid, 0,022 ainsi, 0,005 mesuré ; 5,35 cycles → 4,72,
  mesuré 4,60.
- **non reproduit** : `run_switch` (l'interprète de Collatz de `vm.cl`) rate 31 fois par appel
  le test de parité (113 issues, sans période), même au second passage ; le cœur en rate
  environ 5. Il retient une suite que le modèle, dont l'historique ne garde que des bits
  pris / non pris, ne peut pas distinguer en 46 issues ; le vrai historique est un chemin de
  sauts pris (adresses et cibles), plus riche à longueur égale. Y verser les cibles des sauts
  indirects n'aide pas.

**`run_switch` aux compteurs** (`vm.cl`, Golden Cove : 6,7 cycles par itération mesurés,
4,7 simulés). Les compteurs lus autour des seuls appels (pas la calibration du harnais, qui
est une chaîne de `add` : elle domine un `perf stat` du programme entier et fausse le topdown)
disent où passe le temps, par itération :
- **0,01 saut mal prédit**, pour 0,107 simulés : l'écart n'est pas là, le prédicteur du
  modèle est même trop pessimiste (voir « le prédicteur aux compteurs » : c'est la parité de
  Collatz, que le cœur retient d'un appel à l'autre) ;
- **1,8 cycle de bascule du cache d'uops vers le décodeur** (`dsb2mite_switches.penalty_cycles`),
  1,2 uop sur 11 venant du décodeur classique (`idq.mite_uops`), alors que le simulateur dit
  que le code « tient dans l'uop cache ». `frontend_retired.dsb_miss` les place toutes dans
  une fenêtre de 64 octets, 0x1f00-0x1f3f : cinq bras du `match`, chacun fini par son `jmp`,
  plus deux sauts conditionnels. La fenêtre voisine, presque aussi chargée, tient dans le
  cache : ses bras ne servent pas au programme de Collatz. D'où le modèle des voies de l'uop
  cache (plus haut), qui ramène l'écart de −30 % à −3 % ;
- **2,0 cycles d'attente de chargements** (`exe_activity.bound_on_loads`) : la chaîne pc →
  opcode → entrée de la table → `jmp` ;
- 3,1 sauts pris par itération, 11 uops, aucun port saturé.

**`calibrate`** : des paramètres du modèle déduits de mesures. Chaque sonde est un petit noyau
dont le coût dépend surtout d'un paramètre. Elle est mesurée par `bench`, puis simulée avec
plusieurs valeurs du paramètre ; la valeur dont la simulation reproduit la mesure est
l'estimation (interpolée entre entiers, jamais extrapolée hors de l'intervalle essayé).

```sh
cpu-lang calibrate --uarch golden_cove      # sur un P-core
cpu-lang calibrate --uarch gracemont        # sur un E-core (pmu cpu_atom)
cpu-lang calibrate --uarch gracemont --method tsc  # sans droits : l'appel entier chronométré
```

| sonde | paramètre | noyau |
|-------|-----------|-------|
| `fusion` (Gracemont) | `macro_fusion` | 6 `cmp` + `jcc` jamais pris et 6 `add` : 4,2 c/itér. sans fusion, 3,5 avec |
| `load_chain` | `load_latency_gpr` | `mov rdx, [p + rdx]` ; `and edx, 0` : latence du load + 1 |
| `mispredict` | `mispredict_penalty` | saut sur un bit xorshift, ≈ 50 % de mauvaises prédictions : +0,47 c/itér. par cycle de pénalité |
| `store_forward` | — (vérification) | store puis load de `[rsp - 8]`, + 1 : simulé contre mesuré |

Les sondes s'enchaînent : chaque estimation est appliquée au modèle avant les suivantes (la
macro-fusion change les uops du noyau `mispredict`). Le LSD de Golden Cove n'est pas calibré par
`calibrate` : ses règles viennent des compteurs (`lsd.uops`, voir le front-end).

Testé sans matériel (la « mesure » y est une simulation avec d'autres valeurs, retrouvées
par l'inférence). **Exécuté sur l'i7-1260P** avec `--method tsc` (n = 100 000 tours par
sonde), valeurs reportées dans le modèle :

| sonde | Golden Cove (mesuré · avant → après) | Gracemont (mesuré · avant → après) |
|-------|--------------------------------------|------------------------------------|
| `fusion` | (non sondé : les ports de saut bornent) | 4,18 c · pas de fusion, confirmé |
| `load_chain` | 5,96 c · 5, confirmé | 4,97 c · 4, confirmé |
| `mispredict` | 16,8 à 17,1 c · 15 → **18** | 16,0 c · 12 → **10** |
| `store_forward` | 0,9 à 1,9 c (6 simulés) → renommage mémoire | 1,99 c (6 simulés) → renommage mémoire |

La sonde `store_forward` a révélé le **renommage mémoire** (voir « renommage mémoire »). Et
avec n = 4096, `mispredict` tombe à 5,7 cycles sur Golden Cove : le prédicteur apprend la
suite des 4096 bits xorshift, rejouée à l'identique d'un appel à l'autre (pas Gracemont :
16,0). Le simulateur n'apprend pas d'un appel au suivant. `count_random` (`branch.cl`,
32 768 octets aléatoires), qu'on croyait dans ce cas (12,5 cycles simulés, 3,5 mesurés), ne
l'était pas : le harnais remplissait un tampon sans type (`a: rdi`) d'une valeur 0..255 par
mot de 8 octets, alors que la boucle lit des octets ; 7 octets sur 8 valaient 0, le
branchement était pris une fois sur 16 (6,06 instructions par itération comptées au lieu de
6,5). Rempli à la taille de ses accès, il mesure 12,1 cycles et 0,44 saut mal prédit par
itération (13,2 et 0,50 simulés) : le cœur n'apprend presque rien de 32 768 tirages.
La machine doit être au calme : d'autres processus chargés faussent les cycles mesurés.

Ubuntu interdit par défaut les compteurs aux utilisateurs (`perf_event_paranoid = 4`).
Réglage permanent, à faire une fois :

```sh
echo 'kernel.perf_event_paranoid = 2' | sudo tee /etc/sysctl.d/60-perf.conf
sudo sysctl --system
```

### Bootstrap : le compilateur en cpu-lang

L'épique #246 réécrit le compilateur en cpu-lang. Le compilateur Python sert d'oracle bit à
bit pendant la transition. Première pièce, le lexeur (#247) : `bootstrap/lex.cl`, construit
sans la libc, donne le flux de `cpu-lang lex FICHIER` (src/cpu_lang/lexemes.py) octet pour
octet, sur les exemples, la std et lui-même, en x86-64 comme en aarch64.

```
cpu-lang lex examples/cat.cl | head -3       # ligne:colonne GENRE texte
1:1 NL \n
11:1 NAME import
11:8 NAME std
```

Le compilateur auto-hébergé est écrit dans un sous-ensemble gelé, **cpu-lang 0** (#249). Une
nouveauté s'écrit donc une fois, dans le compilateur Python, et se porte après la parité.
`cpu-lang subset FICHIER` refuse ce qui en sort, dans le code du fichier seulement (la std
qu'il importe est libre), et `tests/test_subset.py` l'applique à `bootstrap/*.cl`.
- **Dedans :**
  - les entiers et `bool`, les pointeurs, les tranches et les tableaux fixes ;
  - les structures, les enums et les unions ;
  - les fonctions, qui peuvent appeler la std générique (`vec_push(u64, &v, &h, x)`) mais pas
    définir de générique ;
  - `var`, `if` / `else`, `while`, `for`, `do`-`while`, `break`, `continue`, `return` ;
  - `match`, `defer`, `assert`, `for x in a`, `unsafe { }`, les résultats multiples.
- **Dehors :**
  - les flottants, les vecteurs et les registres, l'assembleur en ligne ;
  - les étiquettes et les `goto`, `comptime`, les closures, les générateurs, `async` ;
  - les threads et les atomiques ;
  - les directives de performance : `@hot`, `@inline`, `@opt`, les planifications, les
    contrats, les variantes par cible ;
  - `extern`.

Deuxième pièce, le parser (#250). Les deux compilateurs doivent donner le même arbre, et
`cpu-lang ast FICHIER` l'écrit : un élément par ligne (imports, globales, structures, enums,
fonctions), en S-expressions. Chaque nœud s'écrit `(Classe champ champ ...)`, ses champs dans
leur ordre ; un champ laissé à sa valeur par défaut est sauté, et ceux qui suivent sont nommés.

```
cpu-lang ast examples/cat.cl | sed -n 2p
(Global "CHUNK" "u64" nil [65536] 1 13)
```

`bootstrap/parser.cl` est ce parser écrit en cpu-lang 0, en bibliothèque (`bootstrap/parse.cl`
en écrit l'arbre par la bibliothèque `bootstrap/astdump.cl`, `parse_source(&p, chemin, texte)` le
donne) : une descente récursive, avec les
priorités binaires par la méthode de Pratt. Il lit les lexèmes de `bootstrap/lexer.cl` (la
bibliothèque que `lex.cl` utilise aussi) et range l'arbre dans un `Vec<u64>`, huit mots par
nœud, les listes chaînées. Il écrit le texte de `cpu-lang ast` octet pour octet sur les
fichiers du sous-ensemble : les sources du bootstrap (lui-même compris), deux exemples et un
fichier de cas limites (`tests/data/bootstrap/edges.cl`), en x86-64 comme en aarch64. Hors du
sous-ensemble, il s'arrête sur une erreur avec sa ligne et sa colonne. Il lit ses propres
42 Ko en 3 ms ; le parser Python met 0,86 s, dump compris.

Il lit tout cpu-lang 0 : en plus des fonctions, globales et structures, `for x in s`
(`&x`, `(i, x) in enumerate(s)`, `i in lo..hi`), `do { } while (c)`, `defer`, `match`, les
enums et les unions, les blocs `test` avec `assert`, `unsafe { }` (ses lignes dans
`unsafe_blocks`, celles d'un bloc d'une ligne en tête, comme le parser Python qui les lit avant
la grammaire), `@safety(ptr)` et `?ptr<T>`. `cpu-lang ast` écrit aussi les blocs `test`, après
les fonctions, puis chaque autre champ du module qui n'est pas à sa valeur par défaut,
`nom=valeur` sur sa ligne (`target="x86_64"`, `generic_uses=[["Vec" 12]]`).

Au-delà de cpu-lang 0, il lit `target` et `uarch`, et les attributs d'une fonction : `@data`
(valeurs, lois, `b = a`, `scaling(...)`), `@inline`, `@hot`, `@align_loops`, `@overflow`,
`@bounds`, `@unsafe`, `@trusted`, `@same_as`, `@comptime`, `@entry`, et les `@expect` avant une
fonction ou une boucle (leur valeur écrite comme le `repr` d'un flottant Python), `@carries`.
`scope`, `spawn`, `parallel`, les opérations atomiques (`atomic_add`, `cas`, un ordre en dernier
argument) et les fonctions intégrées (`hsum`, `splat`, `mulhi`...) aussi.
De même pour les génériques (`struct Vec(comptime T: type)`), `extern fn`, `tls`, `align`,
`shared global`, les variantes (`fn f() for x86_64`), `@branch` et `@cold`.
Aussi : les listes et chaînes d'initialisation des globales, leurs valeurs constantes repliées
à la fin du fichier, `comptime N = v`, `comptime if`, les flottants, les types `fn(T) -> T`,
`interface` et `impl`, et `lock(m[i])` sous toutes ses formes (dépliée comme le fait `parser.py`).
Les réductions (`s = sum(i in 0..n) e`), `overflow(wrap) { }`, `bounds(check) { }`, `comptime for`
`select(c, x, y)`, les instructions, les étiquettes et les opérandes mémoire `[a + i*8]` sont lus aussi.
De même pour les closures, les paramètres raffinés, `async`/`await`, `gen`/`yield`,
`@vectorize`, les tableaux `on stack`, `comptime assert`, `labels` et `goto`.
Ainsi que `schedule`, `noalias`, `return tail`, les génériques à valeurs (`Chan<u64, 1024, 1>`),
`@copy`, `stack { }`, `@threaded`, `barrier(...) @tree`, `slice<T, n>`, `-> r: { ... }` et
`while (var x = f())`. Puis `if (var x = f())`, `var k: { k <= n }`, `barrier(b[i], n)` (déplié),
`@opt(...)` avant une fonction, `for x in s if c`, `comptime for f in fields(T)`, `sstack { }`,
`size_of(Slot<K, V>)`, `masked(a[i], on)` et `fma(a, b, c)`. Ses textes vivent dans une arène
réservée d'un coup : une tranche lue ne bouge pas quand l'arène grandit.
Enfin `chunks<8>(a)`, `ptr<T in sstack>`, `f(x)?`, `field(p, f) = x`, les bras d'un `comptime if`
(qui n'ouvrent pas de bloc) et les tables `= |i| f(i)` : comme `parser.py`, il les remplit en
faisant tourner les fonctions `@comptime` sur l'arbre (des entiers ; `if`, boucles, appels), et
s'arrête sur ce qu'il ne sait pas évaluer. Il donne ainsi le même arbre sur tout le corpus : les
exemples, la bibliothèque standard et les bancs (`test_the_whole_corpus_gives_the_same_tree`).

Ses erreurs s'écrivent comme celles du parser Python : `FICHIER:L:C: erreur: syntaxe invalide
près de '...'`, avec le contexte de lark (quarante caractères de chaque côté sur la ligne, un
`^` sous le lexème) et l'indice sur un mot réservé. Un caractère qu'aucun lexème ne commence
est refusé à sa place, comme le fait le lexeur de lark. Une conversion à deux valeurs donne
l'erreur du transformeur (`'u64(x)' prend un argument (conversion)`). Le texte est le même
sur les erreurs du sous-ensemble. Ailleurs, lark connaît toute la grammaire et lit parfois
plus loin sur la ligne : `x y` est une instruction, `x:` une étiquette, et `ptr<u8>` un seul
lexème. La colonne peut alors différer, mais la ligne reste la même. Sur 600 mutations des
fichiers du sous-ensemble (un lexème retiré, doublé, ou un autre ajouté devant), 556 messages
sont identiques et 38 sont sur la même ligne ; les 6 restantes sont des programmes valides
hors de cpu-lang 0.

Il a relevé des manques (#722), comblés depuis :
- une tranche rendue par un appel passe en argument : `write_str(&w, kind_name(k))` range
  d'abord `kind_name(k)` dans sa variable, dans un appel seul, `var`, `=` ou `return` ;
- `for (; k < n; k += 1)` et `for (init; c; )` s'écrivent, sans initialisation ou sans pas ;
- une taille d'accès (`word`, `byte`...) n'est un mot-clé que devant ` ptr` ou ` [`, avec une
  espace : ailleurs, `word` et `word[j]` sont des noms ; `opt` n'en est un que dans
  `opt(...) {`, et une fonction peut s'appeler `opt`.

- l'espace de noms des imports : `import lexer as lx` existait déjà (`lx.number`, voir
  « Modules ») ; `bootstrap/ir.cl` le suit maintenant (`modules._prefixed` : les fonctions et les
  globales du module, celles de ses imports comprises, copiées sous `lx.`, ses appels suivis, une
  variable locale du même nom laissée ; `lx.free(p)` atteint l'extern `free` ; ses génériques
  et leurs closures aussi, `c.apply__closure1` ; ses impls restent globales). Un module qui importe
  lui-même sous un alias se préfixe encore (`m.b.helper`) ;
- `parallel for (; c; pas)` est refusé à la syntaxe (`parallel for : son init et son pas`) : la
  boucle sans init ni pas devient un `if` autour d'un `do ... while`, que `parallel` ne coupe pas.
  Sans pas, la variable de `for (var j: u64 = 0; j < n; )` est déclarée dans le bloc qui entoure
  la boucle (elle y reste visible), comme dans `parser.py` ; `parse.cl` et `ir.cl` lisent ces
  formes comme Python.

`sp` reste un nom de registre, comme `rax` ou `x0` : une fonction typée peut écrire des
instructions, et `mov x0, sp` doit désigner le registre. Le message le dit (« 'sp' est un nom de
registre, choisis un autre nom »).

Les lexèmes sont atomiques et sans contexte :
- `NAME` comprend les mots-clés ;
- `INT` couvre l'hexadécimal, le décimal et les caractères `'a'` ;
- `FLOAT` est écrit sans son signe ;
- `STRING` garde son texte tel qu'écrit ;
- `OP` est l'opérateur le plus long, mais `>` est toujours seul : `ptr<ptr<u8>>` ferme deux types,
  et le parser lit `>` `>` collés comme un décalage ;
- `NL` est une suite de fins de ligne, commentaires compris.

Le lexeur contextuel de lark fabrique, lui, des lexèmes composites pour son LALR (`nom[`,
`ptr<u64>(`, `-1.5`, `@cold`), dont le genre dépend de l'état du parser. Le test vérifie que
chacun d'eux est exactement une suite de lexèmes atomiques : les deux découpent le texte aux
mêmes endroits.

Sur le corpus (926 Ko, 211 000 lexèmes), `lex` met 0,02 s, `lexemes.py` 0,31 s, et le seul
lexeur de lark 0,69 s. Le lexeur a relevé ce qui manquait au langage. Ces manques sont
comblés (#248), et `lex.cl` est réécrit avec, plus court (262 lignes de code au lieu de 304),
à la même vitesse :
- `return c >= 'a' && c <= 'z'` (#717) ;
- un appel ou un indice après `&&` ou `||`, calculé seulement s'il le faut :
  `while (k < s.len && is_digit(s[k]))` (#717) ;
- une boucle qui finit par un `||` (#717) ;
- une variable par bloc : deux blocs voisins déclarent chacun leur `k` (#719).

### L'IR (#251)

Après l'arbre, l'analyse sémantique et l'IR : sans optimiseur, les deux compilateurs doivent
écrire le même assembleur. `cpu-lang ir FICHIER [--target aarch64]` écrit l'IR dont
l'assembleur est tiré (`irdump.py`) : la version du format (`cpu-lang-ir 9`), une fonction par
ligne, puis une globale par ligne, puis `externs=[...]`, `applied=[...]` (les passes de `@opt`,
sans leur durée), `structs=[...]` (version 7) et `target="x86_64"`. Une fonction donne son nom, sa ligne, ses paramètres et
leurs registres, son cadre, ses instructions (étiquettes et boucles à leur place, chaque
instruction avec ses opérandes, sa ligne, son texte source et son origine) et ses tables de
saut. Viennent ensuite ses champs meta (version 2), toujours nommés et omis à leur défaut : ses
contrats (`vs_c`, `scaling` et `scaled` sur x86-64, `scopes`, `memory`, `same_as`, `core`), puis
ce que le simulateur en reçoit (`data` et `contents` de `@data`, `elems` et `pointees` de ses
paramètres pointeurs, `entry_regs` : le registre d'arrivée d'un paramètre placé ailleurs,
`aligns`). Puis, en version 3, d'où elle vient : `source`, le fichier d'une fonction importée
(omis pour le fichier compilé), `variables`, ses paramètres puis ses déclarations (nom, type,
ligne, paramètre ou non : ce que le débogueur montre ; sur aarch64 les paramètres seuls), et
`names`, le registre de chacune qui en a un (x86-64). En version 4, ce que les vérifications de
sûreté admettent : `unsafe_blocks` (les lignes de chaque `unsafe { }`), `unsafe` (`@unsafe fn`),
`trusted` (le texte de `@trusted`) et `borrows` (ses paramètres `mut`). En version 5, `fused` : les
générateurs recopiés dans ses boucles et ses machines à états (les notes de son assembleur). Ses
opérations brutes sur pointeur (`raw`) et ce que `bounds(check)` a fait de chaque accès (`sites`)
n'y sont pas : ce sont des analyses, que `cpu-lang check` refait depuis le source. En version 6, où l'allocateur a mis ses variables : `allocated` (variable → registre, ou sa
case : `[rsp + 8] (pile)` sur x86-64, `[x29, #24]` sur aarch64, ses tableaux locaux compris ;
ce que `cpu-lang check` affiche et ce que le simulateur lit pour les spills) et `frame_arrays`
(aarch64 : les octets de chaque tableau local depuis x29, un intervalle écrit `[début fin]`). En
version 8, à côté d'`allocated`, les durées de vie que DWARF donne au débogueur (x86-64) : `spans`
(variable → `[première dernière]`, en positions d'instructions de l'arbre) et `segments` (variable →
ses morceaux `[[début fin] ...]`, des trous où son registre sert à une autre). Ils ne portent que
sur les noms de `variables`, dans leur ordre, un nom une fois : les autres noms que voit
`live_ranges` (globales, temporaires des passes) n'intéressent pas DWARF, seul lecteur de ces
champs. Une variable dans les drapeaux (un `setcc` retiré par `boolflags`) n'y est pas ; les deux
champs manquent quand les durées de vie ne sont pas connues (un `goto`) et sur aarch64. En version 7, la ligne `structs=[...]` du programme donne chaque struct et chaque union
telles qu'elles sont disposées, par nom : `(Layout "Inner" 8 4 [["a" "u8" 0] ["b" "u32" 4]])`, sa
taille, son alignement, puis ses champs avec leur type et leur décalage, dans l'ordre où DWARF les
montre (une struct tenue par valeur y est un champ, pas ses champs à elle ; une `slice<T>` est la
struct `slice__T`). C'est ce qu'une globale de ce type occupe et ce que le débogueur en montre :
le `Program` relu n'a plus besoin du registre des tailles qu'`exprs.register_structs` remplit
pendant l'analyse (#922). `sizes.py` les lit. En version 9, sous `--validate` seulement (quand une
passe porte une preuve), la ligne `seconds=[...]` suit `applied=` : le temps de chaque passe, une
valeur par passe dans l'ordre (`Applied.seconds`), que `asm --validate` affiche en « (N ms) ».
Mesuré, jamais le même deux fois : les comparaisons entre Python et ir.cl l'ignorent, et sans
`--validate` l'IR reste le même texte à chaque fois (#931). Les valeurs s'écrivent comme dans `cpu-lang ast`. Les analyses (`folded`, `raw`,
`sites`, état du simulateur) n'en font pas partie : les outils les recalculent. Aucun chemin de la machine n'y figure : le texte est
le même partout. `source` est donc relatif : `std/sys.cl` pour un module de la bibliothèque
(depuis son dossier), `mods/couleurs.cl` pour un module de l'utilisateur (depuis le dossier du
fichier compilé), `../ailleurs/m.cl` pour un module hors de ce dossier (un lien symbolique : le
chemin est résolu, comme Python lit l'import ; `bootstrap/ir.cl` refuse un module atteint par un
lien plutôt que d'écrire un autre chemin). `cpu-lang ir --front FICHIER` écrit à la place l'arbre que l'abaissement
reçoit, après les passes communes (`sema.prepared`) : un `while` y est un `if` autour d'un
`do-while`. Les passes auto-hébergées se vérifient là, l'abaissement sur l'IR.

Ce texte est aussi le format d'échange des outils Python (#260) : `irload.load(texte)` en refait le
`Program` (l'inverse d'`irdump`), quel que soit le compilateur qui l'a écrit. Chaque valeur est
relue selon le type du champ qu'elle remplit (un flottant s'écrit entre guillemets, un dict
`[[clé valeur] ...]`) : `irdump.dump(irload.load(t)) == t`, et les champs écrits sont égaux à ceux
du programme de départ ; les autres (les analyses) gardent leur valeur par défaut, la cible d'une
fonction est celle du programme et ses `globals` (ce que l'interpréteur du simulateur place en
mémoire, dans cet ordre) les globales du programme qui vivent en mémoire, les constantes
flottantes (`.LC0`...) comprises : la même règle sur les deux cibles, que le compilateur suit
aussi. La première ligne porte la version : elle monte quand un champ
est ajouté, retiré ou écrit autrement. `irload` lit les versions 1 (le code seul), 2 (le code et
sa meta), 3 (et `source`, `variables`, `names`), 4 (et `unsafe_blocks`, `unsafe`, `trusted`,
`borrows`), 5 (et `fused`), 6 (et `allocated`, `frame_arrays`), 7 (et `structs=`) et 8 (et `spans`,
`segments`) et refuse une version plus récente, comme une ligne mal formée (`IrFormatError`, avec la
ligne et la colonne). `irload.load(texte, dossier)` rend à `source` son chemin, cherché comme
l'import : dans le dossier du fichier compilé d'abord, puis dans la bibliothèque (`lib=`, celle de
cpu-lang par défaut) ; DWARF (`.file`) et les rapports le relisent ainsi. Sans dossier, `source`
reste tel qu'écrit. `bootstrap/ir.cl` écrit la meta lui aussi ; un champ qu'il ne sait pas
encore écrire le fait refuser (code 3), jamais écrire un autre texte.

`--via ir` fait travailler les outils sur ce texte : `cpu-lang sim`, `bench`, `check`, `advise` et
`asm` prennent le programme tel qu'`irload` le relit depuis le texte de son IR (`irload.through`),
au lieu de celui que `sema` leur donne (`--via python`, le défaut). `advise` relit ainsi chaque
version qu'il compile, l'originale et chaque réécriture. Le code, l'allocation, les contrats et les
globales viennent alors du texte seul. Ce que le format laisse de côté (`irload.ANALYSES` : les
variables repliées dans les adresses, ce que `bounds(check)` a fait de
chaque accès, les opérations brutes sur pointeur) est refait depuis le source par la même passe
avant (`sema`), puis recopié fonction par fonction. Ce que disent les outils ne change pas :
`sim`, `check` et `asm` écrivent le même texte sur les deux cibles, DWARF compris, et `bench`
construit la même mesure (les mêmes arguments, tampons et globales). Seuls ses temps mesurés
varient d'une mesure à l'autre.

Le texte suffit au chemin du code : dans un processus qui ne tient que lui, l'analyseur syntaxique,
`sema` et `exprs` refusés à l'import, `irload` puis `codegen` redonnent l'assembleur du chemin
direct sur les deux cibles, les structs, unions et `tls var` compris, avec `--debug` aussi : les
durées de vie de DWARF viennent du texte (`tests/test_ir_alone.py`). Les outils qui travaillent sur
l'IR (`codegen`, `a64emit`, `dwarf`, le simulateur, `bench`, `values`, le harnais) n'importent rien
du compilateur. Les types des valeurs (`Type`, `TYPES`) sont dans le module feuille `valuetypes.py`,
les tailles des structs dans `sizes.py`, lues du programme (`IrFunction.layouts`, la table de
`structs=`) ; le harnais n'importe le front qu'au moment de compiler son moteur. L'émission aarch64
(`a64emit.py`, l'ancien `aarch64.generate`, que `aarch64` réexporte) est à part de l'abaissement. Le
périmètre de #260 est ce chemin du code : `check`, `advise`, le TUI, `explore` et `calibrate` gardent
le front Python jusqu'à #263.

`bootstrap/ir.cl` est cette analyse en cpu-lang 0 (elle importe `bootstrap/parser.cl`) :
`./ir FICHIER` écrit l'IR de `cpu-lang ir`, octet pour octet. Pour chaque fonction, comme
Python : les constantes repliées (`comptime`), le `while` récrit, les durées de vie exactes
(flot de données sur les positions des instructions), les registres (paramètres dans ceux de
System V, la valeur rendue dans rax, une copie dans le registre de sa source, un registre
gardé libre quand les variables sont trop nombreuses), les instructions (`gen_int`,
`int_binop`, `lea`, `rorx`, `movzx`, `shlx`, sauts de `&&` et `||`) et les copies repliées.
Une boucle dont la condition finit par `||` la calcule dans un drapeau u8, au latch
(`conditions.hoist`).
Quand les registres manquent, `ir.cl` reprend l'allocation comme sema : des registres gardés libres
pour les calculs (autour des seules instructions qui en manquent, puis partout), des variables dans
rbx..r15 (push et pop) ou sur la pile (red zone, `sub rsp` au-delà), des paramètres copiés hors de
leur registre à l'entrée. `ir FICHIER -v` montre chaque allocation sur stderr.
Les appels aux fonctions du module : arguments dans les registres de System V (une copie
parallèle, un cycle par un temporaire), résultat dans rax ; les appelées sont abaissées d'abord,
et une variable vivante à travers un appel évite les registres que cet appel écrit (ce que
l'appelée écrit, ses arguments, rax) ; un cadre garde rsp aligné sur 16. Un appel dans une
expression ou une condition est calculé avant, dans une variable `__c<ligne>_<k>`
(`conditions.hoist`) ; une condition dont un terme après le premier appelle est calculée dans
un drapeau, terme par terme, et une boucle la recalcule au latch. Une division entière est
seule dans son instruction (calculée avant sinon) : par 2^k un décalage ou un `and`, par une
autre constante une multiplication par un nombre magique (`mul`), sinon `div`, rdx:rax gardés
libres pour elle.
`ir FICHIER --target aarch64` (ou la ligne `target aarch64`) écrit l'IR d'aarch64 : une sélection
à part, comme `aarch64.py`. Les registres des variables viennent de leurs durées de vie
(`homes.assign`) : un paramètre là où il arrive, puis x8 et les registres d'arguments libres,
x15 et x14 prêtés par les temporaires, enfin x19 à x28 ; les autres vont dans le cadre
(`[x29, #k]`, `stp x29, x30` et les callee-saved par paires). Trois opérandes, `cmp` + `b.cc`,
`cbz`, xzr pour zéro, les constantes par `movz` / `movk`, `movn` ou un seul `orr`, `udiv` +
`msub`, une division par une constante par `umulh`, `ubfx`, `ror` ; `ret` sur place sans cadre.
Un appel calcule chaque argument dans son registre (x0 à x7), sauf celui dont le registre tient
encore une variable lue plus loin (il attend dans un temporaire), puis `bl` ; le résultat vient
de x0. Une variable vivante à travers un appel prend x19 à x28, et une fonction qui appelle a
toujours un cadre.
Sur aarch64, tous les entiers : u8 à u64, i8 à i64 et leurs conversions. Une variable étroite est
gardée étendue à 64 bits (`sxtb`, `uxth`, `mov w` après une opération qui peut déborder, un
paramètre, le résultat d'un appel ou une conversion), un décalage étroit se fait sur un registre w,
une division signée par une constante passe par `asr` ou `smulh` (un nombre magique de 32 bits en
32 bits), sinon `sdiv`, et une comparaison signée donne `b.lt`... Les temporaires de
`conditions.hoist` prennent le type de ce qu'ils calculent (`Kinds`).
Sur x86-64 aussi, tous les entiers, comme `exprs.Lowerer` :
- un calcul étroit se fait sur les registres de 32 bits, puis il est ramené à son type (`movzx`, `movsx`, `movsxd`, `mov r32, r32`) ;
- un paramètre étroit est étendu à l'entrée (System V laisse ses bits hauts indéfinis) ;
- une division signée passe par `cdq`/`cqo` + `idiv`, ou par une constante (`sar`, nombre magique par `imul` ou `mul`) ;
- une comparaison signée donne `jl`... ;
- une rotation par une variable donne `rol r, cl` : rcx est gardé pour son compte, et les variables vivantes là l'évitent.

Sur x86-64, les pointeurs `p[i]` (`index_mem`) :
- l'indice est affine (`i`, `k*i + c`, `i + j`) : la constante va dans le déplacement, un facteur 3, 5 ou 9 passe par `lea`, un autre par `imul`, une somme de variables par un temporaire ;
- un élément étroit se lit par `movzx`, `movsx` ou `movsxd`, et s'écrit par la vue basse du registre ;
- `p[i] += x` devient `add [p + i*8], x` ;
- une condition compare l'élément en place (`cmp qword [p + i*8], 0`) ;
- une variable sur la pile est chargée dans un temporaire pour servir de base ou d'indice.

Sur aarch64, `p[i]` (`aarch64.address`) se lit `[x8, x6, lsl #3]`, ou `[x8, #16]` pour un indice
constant (un déplacement trop grand passe par un registre) ; `ldrb`, `ldrsh`, `ldrsw`... étendent en
lisant, `strb` et `strh` écrivent la vue w, et `p[i] op= e` lit puis écrit.

Les boucles `for (init; c; pas)` deviennent `init ; if (c) { do { corps ; pas } while (c) }`, le
pas au latch (là où va `continue`), comme `comptime` ; `while (1)` boucle par un `jmp` (ou un `b`)
sans condition ; les `@expect` d'une boucle restent sur son `IrLoop`, et `@data` ne change rien.
Une `const` entière est remplacée par son nombre ; les globales s'écrivent après les fonctions, la
taille `[T; N]` comptée. Sur x86-64, une globale `u64` ou `i64` modifiable se lit et s'écrit en
place (`qword [nom]`, `[rip + nom]`), comme une variable déversée, sans jamais prendre de registre ;
sur aarch64, `adrp` donne sa page, puis `ldr` / `str` à `:lo12:nom` (une écriture passe par x17), et
une rotation ne se reconnaît que sur une variable de la fonction. Les imports se lisent depuis le
dossier du fichier qui importe, puis depuis `--lib DOSSIER` (la bibliothèque, pour `std.*`) ; leurs
fonctions et leurs globales suivent celles du fichier, et seules restent celles qu'il atteint. Un
import avec `as` est encore refusé. Une enum (pas une union) donne ses constantes (`Op.Add`,
des globales repliées), et son type devient sa base partout (paramètres, variables, résultats,
pointeurs, champs), comme `enums.Retype`. Une struct de champs entiers ou pointeurs
se lit et s'écrit par un `ptr<S>` : `p[i].f` à `base + i * taille + déplacement` ; une struct d'autres
champs, une variable struct, une union ou une struct générique sont refusées. Une division peut lire
un `p[i]` (dividende ou diviseur). Les `extern` sont lus (ceux des imports compris, le même une
fois) ; un appel d'un extern variadique ou `noreturn` est refusé.
Le `@branch` d'un `if` (`taken`, `pattern`) va dans le `BranchInfo` de son saut, et une comparaison
`signed` reste signée quand elle est inversée. Sur x86-64, une fonction écrite en instructions
(paramètres et variables épinglés à des registres, `do`/`while` et `if` sur des registres) donne
l'IR de sema : chaque instruction telle qu'écrite (table `isa_table()`, tirée de `isa.TABLE`),
`vzeroupper` avant `ret` quand ymm sert, un `ret` implicite. Elle ne mêle pas encore variables
typées et instructions, ni sauts, labels ou appels écrits. Les avertissements sortent sur stderr
avant l'IR, comme ceux de sema : un registre lu avant d'avoir reçu une valeur (`_Fn.track`, sur
toute fonction), un callee-saved écrit sans être sauvegardé, une comparaison entre entiers signé
et non signé ; sur x86-64 triés par ligne, sur aarch64 dans l'ordre des fonctions.
`match`, sur x86-64 : une table de sauts pour des valeurs denses (`idx = v - lo`,
`cmp` + `ja` vers else, `lea` / `movsxd` / `add`, `jmp` par la table, `tables=` sur la fonction),
sinon une comparaison par valeur (`cmp` + `je`) ; chaque bras sous son label, puis `jmp` vers la
fin. Sur une enum, l'annotation compte les variantes traitées ; `dispatch_part` marque
l'aiguillage, et dans une boucle qui finit par le match, ce qui le précède, le latch et le test.
Sur aarch64, comme `aarch64.py` : `cmp` + `b.eq` par valeur, ou `cmp` + `b.hi` puis `adrp` / `add`
`:lo12:` / `ldrsw` / `br x16` par la table ; chaque bras finit par `b` vers la fin.
La valeur peut être une expression sans appel (`match (ops[pc])`, `match (a + b)`) : sur x86-64,
calculée dans un temporaire étendu à 64 bits avant l'aiguillage. `match (x & m)`, avec
`m = 2^n - 1` : une table de `2^n` entrées, sans `cmp` ni borne.
`@threaded while` (la boucle finit par le match) : après chaque bras, le test de la boucle recopié
(sortie s'il est faux, `loop_test=1`), les instructions avant le match (une déclaration devient
l'affectation de sa valeur) et l'aiguillage ; sur x86-64 une table par copie (`_table0`...), sur
aarch64 la même table lue par un autre `br`. Un aiguillage à court de registre fait recommencer
l'allocation avec plus de registres gardés libres, comme `sema`.
`goto (v) [a, b]` et `goto (v) H` (`labels H = [...]` sans `else`) : les étiquettes de la fonction
(`.Lf_nom`), l'aiguillage d'un match vers elles, une valeur hors de la liste continuant après ; sur
x86-64 toujours une table, sur aarch64 la règle du match ; `dispatch=1` sur le saut indirect dans
une boucle. Une fonction qui en contient n'a pas de durées de vie (`live_ranges` rend None) : sur
x86-64 toutes ses variables se chevauchent, traversent chaque appel, sans position (`pos=-1`) ; sur
aarch64 chacune prend un registre dans l'ordre des déclarations (`declare`, sans `fn.shared`).
`labels H = [...] else d` (la table absolue partagée) reste refusé.
`size_of(T)` et `align_of(T)` (un entier, un pointeur, `bool`, `f32`, `f64`, une struct) deviennent
des nombres (`exprs.fold_sizes`) ; l'instruction qui en contient replie ses constantes, ses blocs
compris (`n * 1`, `x << 0`, `x + 0` : la gauche seule). Refusés : dans l'en-tête d'un `for`, et une
fonction qui en a et dont un `if` compare deux nombres (`exprs._decided` le déciderait).
`union U { a: u64, b: u16, none }` (sans paramètre de type) : le tag (`u8`) en 0, chaque variante
au premier déplacement aligné pour toutes, la taille arrondie au plus grand alignement
(`exprs._register_union`) ; un `match` sur `p[i].tag` noté `union U : n/n variantes`. Refusés :
l'union sans tag (deux variantes, une seule valeur, pointeur, slice, bool ou enum :
`enums._with_niche`), l'union par valeur dans une variable, le bras de `match` qui lit une variante
qu'il ne traite pas (une erreur pour sema), et sur x86-64 deux variantes d'une même base lues dans
une instruction (`exprs.Lowerer.mem_types` charge la même adresse avec le type de la dernière).
`struct Pair(comptime T: type)` et `union Maybe(comptime T: type)` : chaque `Pair<u32>` écrit dans un
type (paramètres, variables, conversions, résultats, globales, champs, `size_of`) devient l'instance
`Pair__u32`, faite une fois, ses champs substitués (`generics._union_instances`), le plus intérieur
d'abord (`ptr<Box<Pair<u8>>>`). Refusés : un paramètre numérique (`comptime N: u64`), un nom générique
sans ses types, un argument qui n'est pas un type, plus de 64 instances.
`fn sum(comptime T: type, a: ptr<T>, n: u64) -> T` : chaque appel `sum(u32, a, n)` appelle l'instance
`sum__u32` (`generics.instantiate`), faite une fois : `T` remplacé dans les types, `T(x)` une
conversion, `size_of(T)`, `max_of(T)`, `min_of(T)`, `is_signed(T)` et `is_float(T)` des nombres, le
`comptime if` que `T` décide ; une instance appelle d'autres génériques avec ses types. Les instances
suivent les fonctions, dans l'ordre où Python les fait, avec `instance="sum(T = u32)"` (et le module de
la générique, `module="mods.scales"`). Un `comptime if (size_of(u8) == 8)` se décide aussi hors des
génériques. Un paramètre `comptime f: fn(T, T) -> bool` reçoit le nom d'une fonction : l'instance est
nommée d'après ses types puis ses fonctions (`apply__u64_twice`, `instance="apply(T = u64, f = twice)"`),
chaque `f(x)` appelle la fonction donnée, et `f` se repasse à une autre générique. Une borne
d'interface (`comptime K: Hash`) prend un type qui l'implémente : `K.hash(k)` appelle `u64__hash`, la
méthode de l'impl, et `u64.hash(a)` s'écrit aussi directement. Les méthodes des impls de la std sont
renommées `Type__f` (`generics._impls`), dans l'ordre de leur interface, après les fonctions et avant
les instances. Une closure donnée à `comptime f` devient une fonction `g__closureN__f`, faite avant
les autres arguments de l'appel ; l'instance est nommée `g__u64_closure1`, avec
`instance="g(T = u64, f = |x, y| x + y)"`, et chaque `f(x)` est un `inline` de la closure. Ses
captures `[k]` deviennent des paramètres `f__k` de l'instance, renommés `g__k` quand la closure est
repassée. `acc = f(acc, a[i])`, `if (less(x, y))` et `select(before(y), ...)` s'écrivent avec son
expression (`generics._in_reductions`) ; la closure, recopiée, ne laisse pas de fonction. Refusés,
dans une fonction atteinte seulement : une interface à paramètres (`Iterator<T>`), `next(&it)`, un
paramètre comptime numérique, une slice donnée pour `ptr<T>, u64`,
`max(T, xs)`, `T.f(...)`, une instruction que sa copie ne connaît pas encore. Un `@copy d[i] = x`
dont la cible tient dans un registre (`generics.one_value` : `d[i]` d'un `ptr<T>`, une variable de type
`T`, `d[i].key` d'un `ptr<MapSlot<K, V>>`, le type donné un scalaire ou un pointeur) devient une
affectation simple ; une struct entière (`slots[i] = old[j]` de `std.map`) reste une copie.

`@copy p[i] = q[j]` copie une struct entière par morceaux, les plus larges d'abord : sur x86-64
`vmovups` par ymm0 (32 octets, `vzeroupper` devant chaque `ret` ensuite) ou xmm0 (16), puis 8, 4, 2,
1 par un registre entier (`exprs.struct_copy`) ; sur aarch64 `ldp` / `stp` par x16, x17, puis `ldr`,
`ldrh`, `ldrb` (`aarch64.copy`). La première lecture porte `copy=` la taille. Refusés : un champ
struct (`p[i].pos = v[0]`), un tableau local de structs, deux structs différentes.

`overflow(wrap) { }` est accepté : c'est le mode par défaut, sans instruction ; ses deux marques
gardent chacune une position (`exprs.live_ranges`). `overflow(check)` et `bounds(...)` restent refusés.
`@inline` et `inline f(x)` (`inline.py`) : après le hoisting, avant `views.fold`, chaque appel devient
une copie du corps, ses paramètres et ses variables renommés (`add3.1.x`), chaque `return e` une
affectation, le reste du corps dans la branche qui ne sort pas ; `return f(a)` d'un corps à un seul
`return` rend sa valeur telle quelle, ailleurs une variable à lui (`add3.r.3`) ; un compte de décalage
constant (`rotl(x, 7)`) écrit dans la copie. `noinline f(x)` reste un appel, montré avec son mode.
Refusés : un `return` qui demanderait un saut à la fin de la copie (dans une boucle, un `match`), une
fonction écrite en instructions, `return tail`, plusieurs résultats, un mode `@overflow` ou `@opt` dans
le corps copié, une récursion.
Des éléments pointeurs (`n[0].next`, `q[2]` d'un `ptr<ptr<u8>>`) lus et écrits comme des entiers de
64 bits. `p[i].next[j].x` : le pointeur de chaque maillon chargé d'abord dans sa variable
(`var __c12_0: ptr<Node> = p[i].next`, `_Hoister.chain`), dans une expression, un test (calculé avant,
comme un appel : refusé après `&&` / `||` s'il n'est pas le premier terme) ou une cible.
`comptime N = v` (ou `comptime N: u32 = v`) dans une fonction : un nombre, visible jusqu'à la fin de
son bloc, replié comme une `const` (`parser.settle`) ; l'instruction s'en va, les positions ne la
comptent pas. Refusés : une valeur qui n'est pas un nombre entier, ou qui ne tient pas dans son type.
`defer { ... }` et `defer f(x)` : le corps copié avant chaque sortie de son bloc (sa fin, un `return`,
un `break` / `continue`), le dernier écrit d'abord, comme `defer.rewrite`, avant toute autre passe ;
`return e` que les defers pourraient changer : `e` d'abord dans `defer.rN`. Les instructions écrites
y passent aussi (un `ret` écrit déroule tous les blocs). Les erreurs de `defer.py` (un return, un goto,
une déclaration ou un autre defer dans le corps, un nom déclaré après le defer, un defer dans une
fonction à labels ou goto, `return tail`) sont écrites comme Python : `FICHIER:L:1: erreur: ...`.
Refusé : un corps avec une instruction qu'`ir.cl` ne copie pas encore (for each, scope, ...).
`?ptr<T>` (`nulls.check`, avant les defers) : testé avant d'être indexé, donné ou converti en `ptr<T>`
(`if (p != 0)`, `while`, `&&`, `||`, `!`, un `return` plus tôt, une variable dont l'adresse est prise
jamais tenue pour testée), puis écrit `ptr<T>` partout ; ses erreurs écrites comme Python
(`FICHIER:L:1: erreur: ...`), et 0 donné à un `ptr<T>` aussi, dès qu'un `?ptr` est écrit quelque part.
Les erreurs du parseur (syntaxe, transformeur, `@comptime`) et celles de `defer.py` et `nulls.py`
sortent comme la CLI de Python les écrit (`cli._expanded`, #1019) : sur stderr, coupées à 80 colonnes
comme rich les coupe, code 2. Dans un module
importé, l'erreur est enveloppée comme `modules.resolve` l'enveloppe, une fois par niveau :
`main.cl:1:1: erreur: import m : /chemin/absolu/m.cl:2: syntaxe invalide près de ...` ; de même
`module introuvable (a/b.cl)` et `import circulaire (m.cl)`. `parse.cl` garde son format (stdout,
une ligne, code 1). Comme lark lit tout le fichier avant le transformeur, la première erreur du
transformeur attend la fin du module : une erreur de syntaxe plus bas passe avant (#1021). Une ligne
`unsafe { stmt }` est lue sans ses accolades (`parser._unsafe_lines`), sa colonne et son contexte
d'erreur aussi. Le point d'arrêt d'une erreur de syntaxe diffère encore parfois de celui de lark
(`for for (`, un label `x:` suivi d'autre chose : #1027). `modules.resolve` analyse chaque module importé seul
(`sema.analyze`), fonctions non atteintes comprises ; ir.cl ne le fait pas encore (#1025). Il refuse
donc (code 3) un module local importé qui a une fonction, une globale ou un test que rien
n'atteint, ainsi que toute erreur écrite après la lecture d'un tel module. Les modules de la
bibliothèque et ceux du dossier `bootstrap/` du dépôt (reconnus par leur chemin absolu, à côté de
`--lib`) en sont exemptés ; un test vérifie que chacun d'eux passe l'analyse seul. Refusés : une erreur des passes (`@comptime`, defer, nulls) quand un module vient
d'ailleurs que de la bibliothèque, ou qu'un import est introuvable (Python voit d'abord les modules
importés, et n'enveloppe la leur qu'à partir du deuxième niveau) ; un caractère que rich compte sur
zéro ou deux cellules ; un import circulaire qui revient au fichier compilé ; deux modules qui
définissent le même nom
(`modules._merge`) ; l'appel d'une fonction `@comptime` dans la valeur d'une constante (#1020).
`pointers.check` (après les instances génériques) : `p + k`, `k + p`, `p - k`, `q - p` et un tableau
plus un nombre sur un pointeur typé, un `ptr<A>` donné, rendu, déclaré ou mis dans un champ où un
`ptr<B>` est voulu ; ses erreurs écrites comme la CLI de Python, sur stderr, coupées à 80 colonnes,
code 2. Refusé : un message qui nommerait une instance générique, une adresse donnée par une
variable `fn(...)`.
`narrow.check` (après `unsafes.mark`, avant `generators.fuse`) : un calcul étroit qui peut déborder
et dont les bits perdus sont relus (`(x + x) >> 1`, `min(x * y, y)`, le test d'un `select`, une
comparaison, une conversion plus large, un paramètre étroit) ; les intervalles d'`intervals.Ranges`
(les `rg_*` de lftr, ici avec les types des globales, des paramètres et des déclarations, les `while`
et les `for`, les accumulateurs d'une boucle comptée). Ses erreurs écrites comme la CLI de Python
(stderr, 80 colonnes, code 2), dans les fonctions, les tests, les instances et les closures.
Un `for each`, une réduction ou un `while` `@vectorize` qu'`ir.cl` déplie plus tôt que Python sont lus
tels qu'écrits (une copie prise avant `comptime.reduction`). Refusés : un intervalle dont la décision
dépend dans une fonction au `comptime for` déjà déplié, une analyse qui
échoue (un calcul de plus de 255 bits, une boucle qui ne se stabilise pas), une erreur dans un
programme sans struct ni type étroit (Python la voit selon ses instances génériques), une closure
qui lit un nom sans le capturer. Sur x86-64, une constante hors de son type étroit (`y - 5000000000`
pour un `u32`, l'erreur d'abaissement de `exprs.check`) est refusée : l'instruction abandonnée et la
suite de l'abaissement ne sont pas encore écrites ; aarch64 la prend, comme Python.
Refusé aussi : un pointeur qui ne nomme qu'une place d'un autre (`var d: ptr<u64> = p`,
`var d: ptr<u64> = &p[i]`, `var e: ptr<u32> = ptr<u32>(u64(p) + n - 16)`, chacun écrit une fois) :
Python le replie dans les accès (`views.fold`, `views.aliases` sur aarch64), pas encore `ir.cl`. Sur x86-64, un
tel pointeur lu aussi comme une valeur (`d == p`, `g(d)`) n'est pas replié (`views._Uses`) : abaissé.
`unsafe { }`, `@unsafe`, `@trusted` : rien dans l'IR (`unsafes.py` les compte pour `check`). Sous
`@safety(ptr)`, une fonction où une opération pourrait être brute hors de `unsafe` (un accès, une
conversion en pointeur, un appel) est refusée : ses avertissements ne sont pas encore écrits.
Opérations atomiques (`exprs.Lowerer.atomic`, `aarch64.atomic`) : `atomic_load`, `atomic_store`,
`atomic_add`, `atomic_swap`, `fence`, `pause`, `ok = cas(c[i], e, n)`, seules sur leur ligne, sur
un élément `c[i]` u64 / i64. x86-64 : le `mov` d'un load ou d'un store relaxed / release marqué
`atomic=1` (`consume=1`), jamais replié par `folds.fold_copies` ; `cas` : `lock cmpxchg` (l'attendu
dans rax, qu'aucune variable vivante là n'occupe) puis `sete`. aarch64 : LSE (`ldadd*`, `swp*`,
`cas*`, `ldapr`, `ldar`, `stlr`, `dmb`, `yield`), l'adresse seule dans un registre ; `cas` : x16,
puis `cmp` et `cset`. `lock(m[i]) { }` et ses sortes (`@ticket`, `@mcs`, `@seq`, `@read`,
`@write`) : l'instruction qui prend le verrou porte `section="acquire"`, celle qui le rend
`section="release"` (la dernière atomique ou `lock ...` de l'opération), et les boucles engendrées
gardent leur rôle (« prise du verrou »...). Refusés : `rc_inc`, `rc_dec`, `@spin(n)` (futex, hors
du module).
`fn f() for x86_64` / `for aarch64` (`variants.select`) : pour chaque nom, la variante de la cible,
sinon la définition sans `for`. Refusés : une variante pour un cœur (`for golden_cove`), des
signatures différentes, `--target` contraire à la ligne `target` du fichier, l'appel d'une fonction
inconnue : sur aarch64, elle était abaissée en `bl` sans un mot.
`syscall(n, ...)` (`exprs.SYSCALL`) : le numéro et au plus six arguments, des constantes ou des
variables entières, dans les registres du noyau (x86 : rax, rdi, rsi, rdx, r10, r8, r9, puis
`syscall` ; aarch64 : x8, x0..x5, puis `svc #0`), `reads=[...]` sur l'instruction. Le noyau n'écrit
que rax, rcx et r11 sur x86 : un cadre seulement pour des variables en mémoire.
`comptime if` (`comptime.decide`) : la condition, des comparaisons de const entières liées par
`&&`, `||` et `!`, choisit la branche, qui reste seule à sa place ; si elle finit par `return`,
`break` ou `continue`, la suite n'est pas compilée. Refusés : une condition que les const ne
décident pas (une variable, un type, `size_of`), une fonction générique, un comptime local ou un
`defer` dans la branche.
Les `bool` (variables, paramètres, résultats) : un octet, 0 ou 1, comme un `u8`, jamais étendu sur
aarch64 (`normalize`). Écrits de 0, 1, d'un bool ou de l'appel d'une fonction bool ; lus par
`if (b)`, `b == 1`, `b != 0`, passés à un paramètre bool, rendus. `b = x < y` : `cmp` puis
`setcc` (x86) ou `cset` (aarch64), puis `boolflags.reuse` : un bool que teste l'instruction
d'après, sans rien qui écrive les drapeaux entre, leur laisse le saut (`jae`, `b.hs`) et
disparaît quand plus rien ne le lit ; un côté que `cmp` ne prend pas est d'abord rangé dans une
variable (`conditions.compared`). `if (f(x))` d'une fonction bool : l'appel dans un bool `__c`,
puis `__c != 0`. `lo & hi` (`|`, `^`) de deux bool, et `bool(e)` : `e` dans son type, jamais
normalisé. `u64(c)` (`i32(d)`, `u8(c)`) : l'octet du bool, 0 ou 1, étendu comme celui d'un `u8`,
ce qui permet `edge += u64(c)` de `std.sort`. `ok = cas(...)` : voir les opérations atomiques.
Refusés : un autre calcul sur un bool, un type qui en contient un (`ptr<bool>`, un champ, une
globale).
`return tail g(x)` : les arguments comme pour un appel, puis `jmp g` à la place de `call g`
(`tail=1`, `args=[...]`), l'épilogue devant comme devant un `ret` ; ce que `g` écrit compte dans ce
qu'écrit la fonction. Une fonction dont les seuls appels sont des `return tail` n'a pas de cadre
aligné (ses variables en mémoire en ont un). Sur aarch64 : `b g` (`tail=1`), l'épilogue (`ldp` des
callee-saved, de x29 et x30) recopié devant à la ligne du `return`, et une telle fonction est une
feuille. Refusés : `g` elle-même (Python en fait une boucle), des arguments sur la pile, une
adresse en argument.
Après les imports, `p` ne tenait que le dernier module lu : il reprend le fichier et ses imports
fusionnés (`merged_view`) avant les passes (`comptime if`, bool, `?ptr`), qui voient ainsi toutes
les fonctions et nomment le fichier dans leurs erreurs.
`scope { }` sans spawn est réécrit comme `threads.rewrite` : `scopeL.threads = 0` à l'entrée,
`thread_join_all` à chaque sortie (un `defer`), le bloc lui-même sans test (`block=True`, comme un
`comptime if` ou un `{ }`). Les chaînes des fonctions du fichier et de ses imports deviennent les
tableaux const `.LstrN` (`comptime._literals`), même dans les fonctions jamais atteintes ; une chaîne
lue par une fonction abaissée reste refusée. Sous `@safety(ptr)`, seuls comptent comme bruts les
appels que `unsafes.py` compte : `slice(p, n)`, une fonction `@unsafe`, une fonction dont un
paramètre `ptr` porte un contrat ; `p[0]`, `a[i]` d'un tableau (local ou global) et `&x` ne sont
pas bruts, `p[i]` d'un pointeur l'est. Ne sont pas bruts non plus, comme pour `unsafes._Raw` :
`ptr<T>(0)` ; `ptr<U>(q)` quand `q` est déjà une adresse (variable `ptr`, `slice`, tableau, `&x`, champ
pointeur `b[0].data`) et que `U` n'est pas plus large que `T` (`ptr<u8>(q)` jamais) ; `p[i]`, `t[a..b]`
d'un pointeur d'origine connue (`p: ptr<T> { p.len >= n }`, `var p: ptr<T> = &a[k]` ou `a.ptr`, `a`
une slice, jamais réécrits) ; `slice(q, n)` d'une telle origine ou d'un champ à points
(`s[0].v.data`, que `pointers._Checker` ne type pas) ; `t[..n]` d'un tableau ou d'une slice. Le
reste, une opération que Python compterait peut-être, garde le refus.
Un tableau global lu par une fonction lui donne un pointeur du même nom, posé à l'entrée
(`comptime._with_globals` : `lea G, [G]`, `adrp` + `add :lo12:G` sur aarch64) ; `G` donné à une
fonction, son adresse dans le registre de l'argument ; `&G`, le pointeur ; une chaîne, l'adresse de
son `.LstrN`. Sur x86, un tableau lu seulement à des indices constants est lu sans son pointeur
(`views.globals_at`) : `T[k]` devient `u64@&T[8k]`, à `[rip + T + 8k]`. De même pour toute
déclaration `var t: ptr<u8> = "abc"` de la fonction, dans un `if` ou une boucle aussi : déclarée une
fois, jamais récrite ni passée, lue à des indices constants, elle devient `u8@&.Lstr0[k]` (et
disparaît si rien ne la lit). Le parcours des chaînes, celui des tableaux globaux et celui des
appels génériques partagent leurs champs (`walk_roles`) : réductions, `comptime N = v`, closures,
`parallel for`, `for (x in g())`. `&p[i]` est l'adresse de
l'élément (`lea [p + i*8]`, `add x9, p, i, lsl #3`).
Un tableau local `var t: [T; N]` d'entiers vit dans le cadre, après les cases (x86 : aligné sur
32 octets ou sur son élément, `[rsp + k]` ; aarch64 : sur 16 octets, `[x29, #k]`) ; `t` et `&t`
sont son adresse. `ptr<T>(e)` n'est aucune instruction, et `var p = ptr<T>(a)` une copie qui peut
prendre le registre de `a`. `cl_clone3`, que std.thread appelle, est un builtin comme `syscall`.
`spawn(stack = N) f(...)` dans un `scope` s'écrit comme Python l'écrit (threads.rewrite) :
`thread_make`, les six mots, `thread_start`, et `__spawn_f` après toutes les fonctions ; la pile
de `f` et de ce qu'il appelle est lue de l'IR (stacks.check) : trop petite, ou incalculable, le
programme est refusé. Sur aarch64, `var d: ptr<T> = p` lue comme une valeur n'a pas de
déclaration : `d` est `p`, le même registre (views.aliases) ; ses accès gardent le type de `d`
(`var q: ptr<u8> = ptr<u8>(p)`, `q[3]` : `ldrb`).
Sur x86-64, deux lectures de la même adresse dans une instruction (`u32@p[0]` et `p[0]`,
`p: ptr<i32>`) prennent le type de la dernière, comme `Lowerer.narrow` (un dict clé l'opérande mémoire).
Sur x86-64, une fonction à variables typées peut aussi écrire des instructions (`tzcnt k, x`) :
chaque variable y est son registre, sa durée de vie suit ce que l'instruction lit et écrit (le
premier opérande écrit entier n'est pas lu) ; une copie `@inline` d'une telle fonction perd
les copies de ses paramètres et de son résultat (fields.promote). Sur aarch64, seuls `rbit`,
`clz` et `rev` sur des variables entières : une variable du cadre est chargée dans un temporaire
avant, rangée après quand l'instruction l'écrit (aarch64.raw_spilled).
Une fonction `-> (a, b)` d'entiers rend `return (a, b)` dans rax, rdx (x0, x1), une division
dans ces valeurs calculée avant ; `a, b = f(x)` reçoit les deux résultats par des copies faites
toutes à la fois (`xchg` pour un échange ; sur aarch64, par des temporaires).
Une union d'entiers (`Option<u64>`, `Result<u32, u8>`, `union V { a: u64, b: u32, none }`) vit
dans deux variables, `r.tag` (u8) et `r.i` (le type des variantes, u64 s'ils diffèrent) : rendue
comme `(u8, porteur)`, donnée en deux paramètres, `return f(x)` reçu dans un temporaire `try1`.
`Option<ptr<T>>` (une niche) n'a pas d'étiquette : `o.i` seul, `Option.None` le pointeur nul,
`o.tag == Option.X` un test du pointeur. Une niche en mémoire, d'un bool ou d'une enum, un flottant, `?`, un `match` ou un élément en mémoire : la fonction est refusée si elle est atteinte.
Un pointeur qui ne nomme qu'une place d'un autre (`ptr<u32>(u64(p) + 16)`, `&p[i]`, `p`), jamais
écrit ensuite et lu seulement comme base d'accès, est replié dans ses accès (views.fold) :
`e[k]` devient `u32@p[octets]`, la déclaration disparaît ; sur aarch64 seulement ce qui y coûte
moins. Les interfaces et les impls d'un module de la bibliothèque sont acceptées tant que rien
n'appelle leurs méthodes ; une fonction générique n'est refusée que si elle est atteinte.
`&f`, `f` une fonction, est son adresse (`lea [rip + f]`, `adrp` + `add :lo12:f`) ; un type
`fn(...)` est une adresse de 64 bits sans signe. Un appel par une variable `fn` est refusé.
`&x`, `x` une variable entière, la met dans sa case du cadre (`lea [rsp + k]`, `add x29, #k`) :
chaque lecture est un chargement, un paramètre y est copié à l'entrée.
`var s: S` tient une struct par valeur : un tableau `[S; 1]` du cadre, `s.a` lu et écrit en place,
`&s` son adresse, `@copy s = p[i]` par morceaux. Dans une boucle, ses champs les plus lus passent
dans des variables (fields.promote), rangés avant un appel qui reçoit `&s`, relus après ; chaque
lecture pèse comme dans Python (8 par boucle, `taken` ou 1/2 par branche, 1/n par bras de `match`). Une struct donnée par valeur
passe par son adresse : lue en place, recopiée à l'entrée si la fonction l'écrit ; rendue, elle est
écrite par `ret_out`, premier paramètre caché (`var m: S = f(a)` devient `f(&m, a)`). Un résultat
struct en argument d'un autre appel, une union en mémoire : la fonction est refusée si elle est atteinte.
`@same_as(ref)` est vérifié comme `sema.check_same_as` (mêmes types de paramètres, même résultat),
`@align_loops(N)` donne `loop_align=N` sur x86-64.
`@cold if` saute quand la condition est vraie vers son bloc, placé après le code de la fonction
(`cold=[...]`). Sur x86-64, un appel dans un bloc froid ne compte pas pour les registres : les
variables vivantes qu'il écrirait sont gardées dans le cadre autour de lui (`exprs._cold_saves`) ;
sur aarch64, c'est un appel comme un autre. Les flottants scalaires (`f32`, `f64`) passent sur
x86-64 : des registres xmm, `a * b + c` fusionné (`vfmadd231sd`), les littéraux en `.rodata`
(`.LCk`), les comparaisons par `vucomisd` (avec `jp` pour `==` et `!=`) ; une fonction à
flottants qui appelle (hors `return tail`), un flottant en mémoire et aarch64 sont encore refusés ;
les vecteurs `f32x8` et `f32x4` sont lus et écrits (`vmovups`, comme la copie de `std.mem`), sans
calcul. Une `slice<T>` devient
ses deux parties, `a_ptr` et `a_len` (`slices.rewrite`) : `a.len`, `a[i]`, `a.ptr`, `a[lo..hi]`,
`slice(p, n)`, une chaîne, un résultat slice rendu en paire, un champ slice (`{ ptr, len }` en
mémoire) ; une struct par valeur dans une autre a ses champs aplatis (`p[0].src.len`) ;
`slice<T, n>`, `bounds(check)` et les itérateurs sont encore refusés. Sur x86-64, le 7e paramètre
entier et les suivants passent par la pile (System V) : rangés à `[rsp + 8k]` avant l'appel, au bas
du cadre (`outgoing`), chargés après le prologue chez l'appelée (`stack_args`) ; sur aarch64, huit
registres suffisent. Les `@expect` d'une boucle suivent ses copies (inline, instances, slices).
Sur aarch64, les vecteurs entiers de 128 bits (`u8x16`, `i32x4`) sont lus et écrits (`ldr q` /
`str q`, de v31 vers le bas comme `homes.assign`), pas encore calculés ; un `add` / `sub` d'une
constante au-delà de 12 bits est coupé en deux (une frame de plus de 4 Kio).
Une fonction a jusqu'à 384 variables (des ensembles de six mots de bits, par position pour les
durées de vie) ; la comparaison d'un élément de tableau local s'écrit comme Python, le déplacement du
tableau à part (`cmp qword [rsp + 16 + 8], 0`).
Un champ tableau d'une struct (`regs: [u64; 8]`) est un seul accès, `c[0].regs[k]` en
`[c + k*8 + 8]` (`arrayfields.rewrite`), `c[0].regs` son adresse ; jusqu'à 2048 fonctions.
`h = mulhi(a, b)` donne `mov rax, a ; mul b ; mov h, rdx` (x86-64, puis `l = a * b` devient
`mov l, rax`, `products.py`) ou `umulh` (aarch64). Les poids de `fields.promote` sont des f64
calculés comme Python (au plus proche pair, sommes de Neumaier, l'ordre d'un `set` de CPython) :
`bootstrap/ir.cl` les tient en bits dans des u64, sans instruction flottante.
`bootstrap/lex.cl`, `bootstrap/lexer.cl`, `bootstrap/parse.cl` et `bootstrap/parser.cl` donnent
l'IR de Python sur x86-64 et sur aarch64, et `bootstrap/ir.cl` aussi sur lui-même : `ir ir.cl`
écrit octet pour octet ce qu'écrit `cpu-lang ir bootstrap/ir.cl` (environ 22 Mo, 1 480 fonctions),
sur les deux cibles.

Premier jalon : tous les entiers et les pointeurs `p[i]`, sur x86-64 et aarch64. Le reste est
refusé (`ir : ...`, code 3), jamais abaissé autrement.
Une écriture que le noyau refuse (disque plein) arrête `ir` avec `ir : écriture impossible` et le
code 4, pas 3 : ce n'est pas un refus d'`ir.cl`, et la sortie n'est jamais tronquée en silence
(#893). `lex` et `parse` font de même (`lex : ...`, `parse : ...`, code 4).

### L'assembleur x86-64 (#252)

`ir FICHIER --asm` écrit, à la place de l'IR, l'assembleur de `cpu-lang asm FICHIER` octet pour
octet (`codegen.generate`, sans `-g`) : chaque fonction avec ses notes en tête (l'instance d'une
générique, les générateurs fusionnés, les machines de `next(&g)` et des `async fn`, la pile d'un
`__spawn_f`, les paramètres `mut`), l'expression source au-dessus de ses instructions, chaque
instruction complétée à 44 colonnes puis sa ligne et son texte, les boucles sur `.p2align 4` (ou
`@align_loops`), les tables des `match` ; puis `cl_clone3`, `cl_tls_init` et `cl_tls_thread` quand
ils servent, et les données (`.rodata`, `.data`, `.bss`, `.tbss`, le pool des `.LCk`). Le corpus de
l'IR, la std, les exemples, les sources du bootstrap et les programmes de `cpu-lang fuzz` donnent
l'assembleur de Python ; ce qui n'est pas encore écrit est refusé (`ir : asm : ...`, code 3).

`ir FICHIER --asm --debug` écrit ce que `cpu-lang build` assemble (`codegen.generate(debug=...)`, le
`-g` de gdb et de perf) : la table des `.file` (le fichier, puis le chemin réel de chaque module
importé), un `.loc` par ligne (`prologue_end` à la première ligne du corps), les `.cfi_*` qui suivent
`push`, `pop`, `rsp` et `rbp` (l'état du corps rétabli après chaque `ret` ou `jmp`), l'étiquette de
fin de chaque fonction ; puis `.debug_abbrev`, `.debug_info` (chaque fonction, ses paramètres et ses
variables, leurs types : entiers, flottants, bool, pointeurs, tableaux, structs, unions (à tag ou niche de pointeur), la
`slice__T` d'un champ slice, vecteurs) et `.debug_loc` (où chacune a sa valeur : sa durée de vie, un
registre ou une case du cadre depuis le CFA, un registre non gardé rendu à un appel). Le `comp_dir`
est le répertoire courant (`sys_getcwd` de std.sys), comme chez Python. Une variante slice est refusée
(`ir : asm --debug : ...`). Sur aarch64, `aarch64.generate(debug=...)` n'écrit que les `.file` (après
les `.arch_extension`, le chemin sans échappement) et un `.loc` à chaque changement de ligne (le corps
d'une boucle repart sans ligne) : `ir FICHIER --target aarch64 --asm --debug` écrit le même texte.

### L'assembleur aarch64 (#253)

L'assembleur aarch64 (#253) : `ir FICHIER --target aarch64 --asm` écrit le texte de
`cpu-lang asm --target aarch64`, octet pour octet. Chaque fonction : `.globl`, `.type`, `.p2align 6`,
son instance (`// instance de sum(T = f32)`) et ses paramètres `mut` (noalias), puis ses instructions
telles que l'abaissement les a rangées (le texte sur 44 colonnes, puis `// ligne: origine`), ses
étiquettes et ses boucles, `.size`. Ensuite les tables de sauts (`.word cible - table`), les
`.arch_extension` que demandent ses mnémoniques (lse, aes, dotprod, rcpc, placées en tête), `cl_clone3`
s'il est appelé, `cl_tls_init` et `cl_tls_thread` (le bloc des `tls var`, ou des souches `.weak`), et
les globales : `.rodata`, `.data`, `.bss`, `.tbss` (`%object`, le tableau d'une struct à sa taille).
Les notes en tête de fonction : chaque générateur fusionné dans une boucle, la machine à états de
`next(&g)` ou d'un async fn (ses points de reprise et leurs lignes), la tâche `X__task` de std.task,
et en haut de `__spawn_f` la pile que demande `f` (`stacks.check`, en comptant le `b` d'un `return
tail g(x)`, et le bloc des `tls var` de chaque thread).

### Le point fixe (#255) et la double compilation (#256)

ir.cl démarre à son propre `@entry fn _start` (main, puis `sys_exit_group`) : `cpu-lang build` n'en
ajoute pas, et le texte que donne `ir ir.cl --asm` est exactement celui qui est lié. `@entry` est
porté dans ir.cl comme dans sema (x86-64 : argc, argv, envp chargés depuis la pile, `push 0`, chaque
`ret` devenu `ud2` ; aarch64 : `ldr x0, [sp]`, `mov x30, xzr`, un cadre toujours, `brk #1` à la fin) ;
ce que `parser._check_entry` refuse (un `return`, un résultat, d'autres paramètres) est refusé.

```sh
uv run python -m cpu_lang.bootstrap_fixpoint --target x86_64 --out DIR [--stage1 EXE] [--ddc [--check BINAIRE]]
```

- étape 1 : ir.cl bâti par Python (`cpu-lang build bootstrap/ir.cl`) ;
- étape 2 : ir.cl compilé par l'étape 1 (`--asm`), assemblé par elfas (`bootstrap/elfas.cl`,
  celui de `cpu-lang build`) puis lié comme `build` lie un programme sans libc
  (`cc -nostdlib -static`) ;
- étape 3 : la même chose par l'étape 2.

Aucune étape ne passe par `as` (#888) : `as` ne sert qu'une fois, à bâtir elfas₁ (l'amorce, gardée
en cache ou donnée par `$CPU_LANG_ELFAS`).

L'étape 2 et l'étape 3 doivent être identiques octet pour octet, leur texte puis leur exécutable :
le compilateur se compile en lui-même. Le texte de l'étape 2 doit aussi être celui de `cpu-lang asm
bootstrap/ir.cl`. Un job de la CI le vérifie à chaque commit, sur x86-64 et sur aarch64 (natif, le
runner Neoverse N2).

`--ddc` est la double compilation de Wheeler contre « Trusting Trust » : le second compilateur,
indépendant, que demande la technique est le compilateur Python. Le binaire sous test (`--check
BINAIRE`, venu d'ailleurs : une graine, une version publiée ; l'étape 3 sans lui) doit être l'étape 2
rebâtie depuis Python, octet pour octet, et compiler chaque source du compilateur
(`bootstrap/*.cl`) dans le texte que donnent la chaîne issue de Python (l'étape 1) et `cpu-lang asm`
lui-même. Leur égalité dit que ce binaire est ce que dit son source, rien de caché dedans. `--ddc`
assemble aussi elfas par lui-même : le texte d'elfas (celui que `cpu-lang build bootstrap/elfas.cl`
assemble, `_start` compris), assemblé par elfas₁, donne elfas₂ ; le même texte assemblé par elfas₂
donne elfas₃. Les deux objets et les deux exécutables doivent être identiques : une fois amorcé,
l'assembleur se reproduit sans `as`. Le job de la CI la rejoue à chaque commit, sur les deux cibles. Pour la rejouer à la main sur un binaire :

```sh
uv run python -m cpu_lang.bootstrap_fixpoint --target x86_64 --out /tmp/ddc --check ./ir-cl
```

Les étapes écrivent ce que `cpu-lang build` assemble, informations de débogage comprises
(`ir --asm --debug` : `.file`, `.loc`, `.cfi_*` et DWARF sur x86-64, `.file` et `.loc` sur
aarch64) ; la référence est le texte de `build`
(`codegen.generate(debug=...)`). L'étape 1, l'étape 2 et l'étape 3 ont le même sha256. Les chemins
des `.file` et le comp_dir sont absolus : les étapes et le compilateur Python tournent depuis la
racine du dépôt, sur le même chemin de source, et restent identiques entre elles ; le binaire dépend
en revanche de l'emplacement du dépôt (#155).

### La graine (#262)

Sans le compilateur Python, cpu-lang se rebâtit depuis sa graine, versionnée dans le dépôt :
`bootstrap/seed/CIBLE/` (x86_64, aarch64) tient `ir.s.gz` (ir.cl compilé par lui-même, `--asm`, sans
informations de débogage), `elfas.s.gz` (elfas.cl avec le `@entry fn _start` que `cpu-lang build`
lui ajoute) et ce `entry.cl` (le `_start` de `nolibc`, pour rebâtir elfas depuis son source).
`bootstrap/seed/SOURCES` liste les sources dont elle vient, au format de `sha256sum -c`. Les textes
sont compressés (gzip sans nom ni date : le même texte, les mêmes octets) : ir.s fait environ 38 Mo en
x86-64 et 33 Mo en aarch64, 3,7 et 2,7 Mo une fois compressés.

```sh
sh bootstrap/seed/rebuild.sh [DOSSIER]                       # sans Python : sh, gzip, as, cc, cmp
uv run python -m cpu_lang.bootstrap_seed --update [--target T] [--verify]
uv run python -m cpu_lang.bootstrap_seed --status            # code 1 si la graine n'est pas celle des sources
```

`rebuild.sh` (sh POSIX) travaille pour la machine qui le lance : `as` assemble une seule fois
elfas.s (elfas0), elfas0 assemble ir.s (ir0), ir0 compile `bootstrap/ir.cl` (ir1 : le compilateur
des sources, mais compilé comme compile la graine, qui peut dater), ir1 le compile (ir2), ir2 encore
(ir3) : ir2 et ir3, texte et exécutable, doivent être identiques. Puis elfas se reproduit : ir2
compile elfas.cl avec `entry.cl`, elfas0 l'assemble (elfas1), elfas1 l'assemble de nouveau (elfas2),
même objet et même exécutable. cc ne sert qu'à lier (`-nostdlib -static`). Le job CI
« graine » le lance sur chaque cible, sans Python.

`bootstrap_seed --update` écrit la graine avec ir.cl bâti par Python (`ircl.binary`), `--verify` la
compare de plus au texte du compilateur Python (quelques minutes par cible). La graine monte à chaque
release (le workflow de release vérifie `--status`) et dès qu'un changement des sources dépasse ce
qu'elle compile (une construction qu'elle ne connaît pas encore : le job graine échoue, la PR lance
`--update`). Entre deux, elle peut dater : le job du point fixe le vérifie avec `--check-seed
bootstrap/seed/CIBLE`, qui assemble son ir.s (seed_ir), lui fait compiler l'ir.cl courant (seed1),
puis seed1 le compile à son tour, sans débogage : le texte et l'exécutable doivent être ceux de
l'étape 2 sans débogage de la chaîne issue de Python. Quelle que soit sa version, la graine mène au même compilateur. Quand elle est celle des
sources (SOURCES), son ir.s et son elfas.s doivent de plus être les textes de l'étape 1, et seed_ir
cette étape 2.

L'oracle bit à bit (#254) compare les deux compilateurs : pour chaque fichier, cible (x86-64,
aarch64) et sortie (`ir`, `asm`), le texte de `cpu-lang ir|asm FICHIER --target T` contre celui de
`ir FICHIER --target T --lib LIB [--asm]`, sorties d'erreur comprises. Un refus (code 3, `ir : ...`)
est compté, un fichier que Python refuse est écarté ; toute autre différence fait échouer le run.
L'IR de Python est aussi relu par `irload` : un texte qui ne redonne pas le même texte compte comme
une divergence (`irload : ...`).

```sh
uv run cpu-lang build bootstrap/ir.cl -o ir-cl
uv run python -m cpu_lang.bootstrap_oracle ./ir-cl                  # le corpus : tests du bootstrap, exemples, bancs, std
uv run python -m cpu_lang.bootstrap_oracle ./ir-cl --set fuzz --seed 7 --count 40   # les programmes de cpu-lang fuzz
uv run python -m cpu_lang.bootstrap_oracle ./ir-cl --set self      # ir.cl lui-même
```

`ir.cl FICHIER --front` écrit à la place l'arbre que l'abaissement reçoit, comme `cpu-lang ir
--front` (`sema.prepared`) : les imports du fichier, ses globales et ses structs, les fonctions
atteintes (`module=` et `source=` pour une fonction importée), puis `externs=[...]`, par la
bibliothèque `bootstrap/astdump.cl` que `parse.cl` emploie aussi. Un nœud qu'elle ne sait pas écrire
est un refus (code 3). C'est l'oracle des récritures de l'arbre, celles de `@opt` d'abord (#261) :
`bootstrap_oracle --mode front` le compare à Python, à part du mode `both`. Au départ (#261, PR 0),
un fichier sur cinq du corpus donnait le même arbre. L'arbre porte maintenant aussi ce que les passes
notent : `raw=` (`unsafes.mark`, chaque opération de pointeur brute, admise ou non), `instance=` et
`numbers=` d'une instance générique, `niche=` (`enums._with_niche`), `by_value=` (structvars),
l'enum d'un `match`, son total et ses variantes sans bras, les enums, les tests, `target=`, `uarch=`
et les externes que le compilateur fournit (`syscall`). Environ trois fichiers sur cinq du corpus
donnent alors le même arbre. Pour `raw=`, `unsafes._size` lit les tailles de `exprs.struct_sizes`
(#930, #937) : les structs du module posées avant `enums.resolve`, hors génériques et unions ;
`ir.cl` les suit (`sf_laid_size`) : une struct tenant une union ou une enum reste de taille
inconnue, un champ que ce port ne pose pas encore (tableau, vecteur) est refusé (code 3).

`@opt(...)` sur une fonction passe par `ir.cl` comme par `opt.run` (#261, PR 1 de 8) : après les
copies `@inline` et les appels terminaux, avant `fields.promote`, les fonctions appelées d'abord.
`sroa(v)` est portée avec ses refus (l'adresse de `v` donnée à un appel ou gardée, `v` copiée en
entier, un tableau dans `v`, une opération atomique), `try(sroa(v))` les rapporte. L'IR et
`--front` écrivent `applied=[...]` comme Python, sans le temps de chaque passe (jamais le même
deux fois : `cpu-lang ir --front` ne l'écrit plus non plus). ir.cl refuse encore (code 3) les autres
passes, une passe refusée sans `try` (l'erreur de Python n'est pas encore écrite) et une union dont
deux champs servent. `parser.cl` lit `@opt(...)` avant une boucle et les blocs `opt(...) { }` (deux
marques autour des instructions, comme `parser.py`), et rejette comme lui un `@opt` avant une autre
instruction.

Les portées à l'intérieur d'une fonction suivent (#261, PR 3) : `@opt(...)` avant une boucle,
`opt(...) { }`, dans une branche ou un bras, et le `@opt` d'une fonction `@inline` recopié avec son
corps (refermé après la copie, comme `inline._closed`). ir.cl les prend comme `opt._innermost` :
les plus intérieures d'abord, la portée détachée du corps pendant ses passes, le reste de la
fonction, sans marques, servant de `Scope.rest`. `sroa(v)` d'une struct déclarée hors de la portée
lit ses champs à l'entrée (`var v.a = v[0].a`, à la ligne de la marque) et range ceux écrits à la
sortie, sauf si la portée finit par `return` ; ses refus : un `break` ou un `continue` qui sort de
la portée, `v` déclarée dedans et lue dehors, son adresse gardée ou `v` copiée en entier hors de la
portée (`fields._Flow` sur le reste, `_lent` du module). Une vue `var q: ptr<S> = &v` est `v` elle-
même (`fields._forwarded`), sur une copie du corps : une passe refusée le rend tel quel.

`licm` et `cse` suivent (#261, PR 4), avec les textes d'`optmotion.py` : ce qu'une boucle calcule
pareil à chaque tour sorti avant elle (les boucles intérieures d'abord, puis les variables qu'elles
ont laissées, sorties encore si elles le peuvent), ce qu'un bloc calcule deux fois fait une fois (le
plus grand calcul d'abord, jusqu'à la boucle ou l'affectation qui le change). Les types viennent
d'un port de `conditions.Kinds` (un nom déclaré deux fois de deux types est refusé, code 3), les
lectures de `Motion.reaches`. Pour deux bases, ir.cl porte ce qu'en dit `alias.may_alias`
(PR 4b) : deux objets (globaux ou tableaux locaux), un tableau local et un paramètre, deux
paramètres dont l'un est `noalias` ne se touchent pas ; tout le reste (un pointeur calculé, des
types d'éléments distincts, une base inconnue) peut. Un appel dans une boucle ou entre deux calculs
qui lisent la mémoire ne les arrête pas si la fonction appelée est pure
(`effects.function_effects`) : elle, et tout ce qu'elle appelle, n'écrit ni en mémoire ni dans une
globale, sans code brut ni appel indirect ; une fonction hors du module ne l'est pas.

`strength_reduce` et `lftr` suivent (#261, PR 5), avec les textes d'`optinduct.py` : `i * k`, i un
compteur de la boucle et k qui n'y change pas, devient une variable augmentée à chaque pas de i ;
puis le test `i < n` passe sur ce produit et i disparaît. Pour une borne qui n'est pas une
constante, ir.cl porte `intervals.Ranges` (PR 5b, `rg_*`) : l'intervalle de chaque variable entière
avant chaque instruction, sur la fonction où la portée est remise à sa place (`Scope.placed`), avec
les tests, les masques, les décalages, les conversions, les boucles tournées jusqu'à ce qu'elles se
stabilisent (élargies après trois tours), `overflow(check)` et `overflow(wrap)`. Les bornes sont des
entiers de 256 bits en complément à deux, comme les entiers de Python tant qu'ils y tiennent ; un
calcul qui en sortirait, un type `index<lo..hi>`, un `while` ou un `for` pas abaissé sont refusés
(code 3), mais seulement si lftr a besoin de la borne. `n * k` est alors calculé avant la boucle
(`ix_fin`).

`if_convert`, `fuse` et `fission` suivent (#261, PR 6), avec les textes d'`optloops.py` : un if dont
chaque bras n'affecte que des variables entières ou des pointeurs devient des variables `pick`
calculées toujours et un `select` ; deux boucles comptées à la suite sur les mêmes tours n'en font
qu'une, une boucle se coupe en autant de boucles que ses instructions ont de groupes qui ne se
touchent pas (`Motion.reaches` pour les accès). Une copie d'un `if` (`il_copy`) garde ses contrats
`@branch(...)`.

`flatten(it)` suit (#261, PR 7), avec les textes d'`optflat.py` : chaque `next(&it)` de la portée
(une boucle `while (var x = next(&it))`, un `if`, un appel qui ne rend rien comme `it = lexer(text)`,
un `return next(&it[0].inner)` à toute profondeur) devient une copie du corps de la fonction, ses
returns des sauts vers le corps ou la sortie ; un résultat en struct (`ret_out`) est construit en
place (`built_in`, `by_field`). Puis `sroa(it)` et des autres structs laissées par les copies, puis
`tidy` (les copies `var x = y`, les allers-retours d'une boucle, les sauts vers la ligne suivante).
`sroa` suit désormais les sauts vers une étiquette de la portée (`optscope.jumps_inside`), les champs
aplatis d'une struct intérieure (`inner.seen`, `exprs.STRUCTS`) et vérifie qu'aucun membre d'une union
n'en chevauche un autre (`opt._apart`). Refusés (code 3) : une instruction écrite à la main ou un
`goto` dans la fonction recopiée, un paramètre au nom de registre, les unions à niche.

`inline(f, depth <= 3)` suit (#261, PR 2) : `parser.cl` lit les limites (`nom <= valeur`, rendues
par `str` comme Python), ir.cl vérifie les arguments, cherche les fonctions (les instances d'un
générique comprises), les appels de la portée, la récursion et la profondeur, avec les messages de
`opt._inline`, puis recopie les appels par l'inliner de `inline.py` (un état neuf, chaque fonction
vue sans `@inline`, les copies numérotées après les noms déjà pris ; avec `depth`, les appels des
copies aussi). `bytes <= n` est refusé (code 3) : la taille assemblée des fonctions ne se mesure pas
encore dans ir.cl.

`--front` est une option interne, pour l'oracle seulement : tant qu'elle diffère de Python sur un
fichier du corpus, aucun outil ne l'emploie. `cpu-lang ir --front --compiler ircl` écrit l'arbre de
Python, après la note `compilé par Python (ir.cl : --front, pour l'oracle seulement)`.

```sh
uv run python -m cpu_lang.bootstrap_oracle ./ir-cl --mode front --out divergences
```

`--part K/N` partage le corpus, `--out DOSSIER` y garde chaque divergence (source, deux sorties),
`--inject` ajoute un octet à la première sortie d'ir.cl : le run doit alors échouer. La CI lance le
job `bootstrap` à chaque commit (le corpus en trois parts, 40 graines de fuzz nouvelles par run,
ir.cl sur lui-même), après avoir vérifié qu'une divergence injectée est vue.

### L'objet ELF sans `as` (#257)

`bootstrap/elf.cl` est l'assembleur de cpu-lang, écrit en cpu-lang, et `bootstrap/elfas.cl` le
programme qui l'emploie (`cpu-lang build bootstrap/elfas.cl -o elfas`) : `elfas prog.s -o prog.o` lit le
texte de `cpu-lang asm` (ou de `ir --asm`) et écrit l'objet ELF que donnerait `as prog.s -o prog.o` :
mêmes octets dans chaque section, mêmes réadressages, mêmes symboles. L'éditeur de liens du système
(`ld`, ou `cc`) fait toujours l'exécutable. Les instructions x86-64 passent par l'encodeur
`std.asm.x64` (#232), écrit pour servir aussi au JIT :

```
var x: X64
x64_clear(&x)
var cc: u64 = 0
x.mn = x64_mnemonic("add", &cc)
x64_reg_op(&x, 0, x64_reg("rax"))
x64_imm_op(&x, 1, 1000)
x64_encode(&x)                                 // x.out[0..x.len] : 48 05 e8 03 00 00
```

Les choix sont ceux de gas, sans `-O` : la forme courte de l'accumulateur, l'immédiat sur un octet
dès qu'il tient, `d1` pour un décalage de 1, `90+r` pour `xchg` avec `rax`, `mov r64, imm32` étendu
avant `movabs`, `[rbp]` écrit `[rbp + 0]`, BMI2 en VEX à 3 octets. L'assembleur refait aussi ce que
gas décide :

- les sauts vers une étiquette de la section commencent courts et s'allongent tant que l'un d'eux ne
  tient pas (un point fixe ; les alignements sont recalculés à chaque tour) ;
- `.p2align` dans le code se remplit des nop de gas (de 1 à 11 octets, le reste d'abord ; après une
  donnée, un `90` d'abord) ;
- un `call` vers un symbole global ou absent garde un `R_X86_64_PLT32` ; un saut vers un symbole de
  la section est résolu, `[rip + s]` aussi si `s` est local ;
- un réadressage vers un symbole local passe par le symbole de sa section ; `.long A - B` entre deux
  sections devient `R_X86_64_PC32` ;
- `.double` et `.float` : le nombre le plus proche (`float_parse_bits`, `float_parse_f32_bits` de
  `std.float`, qui rendent ses bits : `elf.cl` reste dans cpu-lang 0, sans `f64`). Un texte
  exactement au milieu de deux `f32` est refusé : gas ne l'arrondit pas au pair.

Sur aarch64 (`elfas prog.s -o prog.o --target aarch64`), l'encodeur `std.asm.a64` lit une table (nom,
forme des opérandes, opcode de base) et fait les choix de gas : `mov x, #imm` en `movz`, puis `movn`,
puis `orr` (un masque logique) ; `add #-n` devient `sub #n`, `bic #m` devient `and #~m` ; `lsl #12`
dès que l'immédiat le demande ; `ldr` / `str` au déplacement aligné non signé, `ldur` / `stur` sinon ;
`sp` prend la forme étendue (`uxtx`) ; `uxtb` et `uxth` toujours sur `w`. Une étiquette nommée comme un
registre (`bl h3`, `adrp x0, w6`) reste une étiquette. Les réadressages : `b`, `bl`, `b.cond`, `cbz`,
`tbz` vers un local de la section sont résolus, sinon `JUMP26`, `CALL26`, `CONDBR19`, `TSTBR14` ;
`adrp` et `:lo12:` (`ADR_PREL_PG_HI21`, `ADD_ABS_LO12_NC`, `LDST8` à `LDST128_ABS_LO12_NC` selon
l'accès), `:tprel_hi12:` et `:tprel_lo12_nc:` (TLS, contre le symbole lui-même), `.quad s`
(`ABS64`), `.word A - B` entre sections (`PREL32`). Les symboles de correspondance `$x` et `$d`
suivent gas : une instruction, `.zero` et `.p2align` changent l'état de la section ; `.word`,
`.asciz`... seulement dans une section de code ou après un premier état ; un alignement de code dont
le bourrage n'est pas un multiple de 4 commence par des zéros (`$d`) puis des `nop` (`$x`) ; de deux
symboles à la même adresse, le dernier reste ; celui de la fin d'une section disparaît. Chaque
section a son symbole de section. Les vecteurs et flottants ont leur table (`a64_vector`) : un
mnémonique partagé (`add`, `orr`, `mov`, `mvn`...) la prend quand ses opérandes sont des registres
`v`, `b`, `h`, `s`, `d` ou `q` ; `mov` devient `orr` (v.16b), `ins`, `umov` ou `dup` selon ses
opérandes ; `fmov #1.0` écrit l'immédiat sur 8 bits ; les listes `{v0.16b, v1.16b}` de `tbl`.

Ce qui n'est pas encore écrit est refusé (`elfas : ligne N : ...`, code 3), jamais assemblé autrement.
Écrits : les instructions entières, BMI2, les vecteurs (AVX, AVX2, FMA : une table de
`std.asm.x64`, nom, préfixe, carte, opcode, W et forme des opérandes ; VEX sur 2 octets dès que
possible, et comme gas un move entre registres dont la source est haute et la destination basse
prend la forme « ranger » pour les garder), les sections, données et symboles, TLS ; sur aarch64,
les instructions entières, LSE, les accès acquire / release, les barrières et registres système,
NEON et les flottants, et les informations de débogage qu'écrit `cpu-lang build` par défaut (#860).
Pas encore : SSE sans VEX (le compilateur ne l'émet pas).

Le débogage (#860) se fait comme gas :

- `.file n "dir/nom"` et `.loc fichier ligne [colonne] [prologue_end]` deviennent `.debug_line`
  (DWARF 3, base -5, portée 14). Une `.loc` vaut pour l'instruction qui la suit. Deux `.loc` de
  suite : la première vaut à l'adresse courante. La colonne reste celle de la dernière `.loc` qui en
  donne une. Une séquence par section, dans l'ordre de leur première ligne, réadressée par
  `DW_LNE_set_address`. Sur aarch64, les avances d'adresse comptent des instructions de 4 octets.
  Le répertoire et le nom se séparent au dernier `/` ; un fichier à la racine (`"/x.cl"`) garde
  son nom entier, dans le répertoire 0, comme gas (#897).
- `.cfi_startproc` à `.cfi_endproc` deviennent `.eh_frame` (« zR », pcrel sdata4). Les opérations
  écrites avant la première instruction de la procédure vont dans un CIE, partagé par les FDE qui
  commencent pareil. Chaque FDE est aligné sur 4 octets, le dernier sur 8. Un décalage du CFA qui
  passe sous zéro donne `DW_CFA_def_cfa_offset_sf`. Sur aarch64, le premier CIE est suivi d'un `$d`.
- Le texte qui n'a pas de `.debug_info` (celui d'aarch64 : `aarch64.py` n'écrit que les lignes)
  reçoit l'unité que gas y ajoute : `.debug_info` (l'unité, puis un `DW_TAG_subprogram` par
  fonction de taille non nulle, dans l'ordre où gas crée ses symboles), `.debug_abbrev`,
  `.debug_aranges`, `.debug_str`. Le répertoire de l'unité est le répertoire courant
  (`sys_getcwd` de `std.sys`). Seule différence avec gas : le producteur est « cpu-lang elfas », pas « GNU AS 2.46 ».
  `elfas --producer "GNU AS 2.46"` écrit celui de gas. Il ne sert qu'à comparer les objets octet pour
  octet (les tests prennent la version de `as --version`).
- Sur aarch64, un réadressage vers une fonction locale garde son symbole, comme gas : il ne passe pas
  par le symbole de sa section.

`push imm` et `andn` (BMI1) sont aussi écrits.

`tests/test_asm_fuzz.py` le vérifie instruction par instruction : il tire des lignes de chaque
mnémonique des tables de `std.asm.x64` et `std.asm.a64` (sur aarch64, il cherche d'abord quelles
formes d'opérandes gas prend pour chacun), garde celles que gas assemble, puis compare les octets de
`.text` et les réadressages des deux objets ; une différence est réduite à sa ligne seule. Les formes
que gas prend et qu'on ne code pas encore sont refusées : un nombre d'opérandes inattendu (`adc` à
trois opérandes d'APX, `idiv eax, m`), `jmp dword ptr` (lointain), `movsx r, r32`, `push r16`,
`mov x, x, lsl #n`, `prfum`, `scvtf v, v, #fbits`, `fcmeq v, v, #0`, `adr x, #imm`. Comme gas, un
immédiat de 32 bits s'étend sur son signe avant le choix de l'octet (`and si, 0xFFFFFFFF` : `83 /4 ff`),
mais `-65535` garde son immédiat de 16 bits ; `lock` vient après `66`.

#### elfas assemble ce que bâtit cpu-lang

`cpu-lang build`, `test`, `bench`, `profile` (le harnais, `harness.link`), la disposition du code du
simulateur (`sim/layout.py`) et la taille du code d'`@opt` (`bytes`) assemblent avec elfas
(`cpu_lang.elfas`). Seul l'éditeur de liens du système reste : `ld`, ou `cc` pour la libc. `profile`
garde les étiquettes `.L` avec `elfas -L`, comme `as -L`. Pour cela, elfas prend aussi `rdtsc`,
`rdtscp`, sur aarch64 `dc cvau` / `civac` / `cvac` / `zva` et `ic ivau` (ceux de `jit_seal`), et `.att_syntax prefix` (des lignes de données seulement, l'adresse d'une fonction pour
`bench`). Les textes du harnais n'emploient plus ce qu'il ne prend pas : `vmovsd` plutôt que `movsd`
(le code compilé demande déjà AVX), des étiquettes nommées plutôt que `1:` / `1b`, la boucle de
`cl_chain` écrite plutôt que `.rept`, `mov` + `movk` plutôt que `ldr x, =n`, un saut `cl_fn_k` plutôt
que `.set`. Une section nommée sans drapeaux prend ceux d'`as`, d'après le préfixe de son nom :
`.data.rel.ro` (les tables de sauts partagées) et `.data.*` sont allouées et écrivables, `.rodata.*`
allouée, `.text.*` exécutable, `.bss.*` sans octets. Assembler avec elfas est plus rapide qu'avec
`as` : 0,01 s contre 0,02 s pour `vm.s` (55 Ko), 0,08 s contre 0,11 à 0,21 s pour un texte de 1,9 Mo.

elfas est bâti une fois par le compilateur Python (environ 2 min), puis gardé dans le cache :
`$CPU_LANG_CACHE`, sinon `$XDG_CACHE_HOME/cpu-lang`, sinon `~/.cache/cpu-lang`. Le binaire s'appelle
`elfas-MACHINE-CLÉ`. La clé est le hash de ses sources : `bootstrap/elfas.cl`, `bootstrap/elf.cl` et
les modules de la std qu'ils atteignent par leurs `import` (`std.asm.x64`, `std.asm.a64`, `std.float`,
`std.io` et les siens...). Un octet changé dans l'un d'eux donne une autre clé, donc un autre binaire :
un cache périmé ne masque jamais un changement. `tests/test_elfas.py` vérifie que ces sources sont
exactement les fichiers que le compilateur lit pour bâtir elfas.

Le compilateur n'entre pas dans la clé : `tests/test_bootstrap_elf.py` et le point fixe rebâtissent
elfas avec le compilateur du commit. Les vieux binaires restent dans le dossier ; on peut l'effacer.
Le bâtir est la seule fois où `as` assemble : pour ce build, `CPU_LANG_AS=gas` fait passer
`elfas.assemble` par `as`. `$CPU_LANG_ELFAS` nomme un binaire déjà bâti. `python -m cpu_lang.elfas key`
donne la clé, et `python -m cpu_lang.elfas build x86_64|aarch64 FICHIER` bâtit elfas pour une cible.

En CI, le job `elfas` lit la clé et cherche les deux binaires (x86_64, aarch64) dans `actions/cache`.
S'ils manquent, il les bâtit en parallèle (environ 3 min), puis il les passe en artefact. Les autres
jobs en dépendent et posent `CPU_LANG_ELFAS` sur celui de leur machine.

Le point fixe et la double compilation (`cpu_lang.bootstrap_fixpoint`) assemblent encore leurs
étapes avec `as` (#888).

#### L'assembleur en mémoire, pour le JIT (#258)

`bootstrap/elf.cl` est aussi une bibliothèque : `import elf` (le fichier à côté du programme) assemble
un texte sans écrire d'objet. On obtient les octets de chaque section et la liste des réadressages,
ceux qu'aurait le `.o`. Un JIT place le code dans une zone de `std.jit`, applique lui-même les
réadressages, puis scelle la zone :

```
import elf
import std.jit

if (elfas_assemble(texte, 0) != 0) { ... }       // 0 : x86-64, 1 : aarch64 ; 3 : texte trop grand
var t: u64 = elfas_section(".text")               // 0 si absente
var code: ptr<u8> = elfas_bytes(t)                // elfas_size(t) octets, à copier dans la zone
for (var r: u64 = 0; r < elfas_relocs(); r += 1) {
    var k: u64 = elfas_rel_symbol(r)              // EL_NONE : la section elfas_rel_target(r)
    var v: u64 = ...                              // l'adresse visée + elfas_rel_addend(r)
    var p: u64 = ...                              // l'adresse de elfas_rel_offset(r) dans elfas_rel_section(r)
    elfas_patch(ptr_vers_p, elfas_rel_type(r), p, v)   // 0 ; 1 trop loin ; 2 type non pris
}
```

| Fonction | Rend |
|---|---|
| `elfas_assemble(texte, a64)` | 0 ; repart de zéro à chaque appel (les résultats précédents sont perdus) |
| `elfas_sections()`, `elfas_section(nom)`, `elfas_section_name(s)` | les sections, de 1 à n ; 0 si absente |
| `elfas_size(s)`, `elfas_align(s)`, `elfas_flags(s)`, `elfas_nobits(s)` | taille, alignement, drapeaux ELF (2 allouée, 1 écrivable, 4 exécutable), 1 pour `.bss` |
| `elfas_bytes(s)` | ses octets, valables jusqu'au prochain `elfas_assemble` |
| `elfas_relocs()`, `elfas_rel_section(r)`, `elfas_rel_offset(r)` | les réadressages (de 0 à n - 1), où écrire |
| `elfas_rel_type(r)`, `elfas_rel_addend(r)` | le type ELF (`R_X86_64_*`, `R_AARCH64_*`) et l'addend |
| `elfas_rel_symbol(r)`, `elfas_rel_target(r)` | le symbole visé, ou `EL_NONE` et la section visée (un local passe par sa section, comme dans le `.o`) |
| `elfas_symbol(nom)`, `elfas_symbol_name(k)` | un symbole (`EL_NONE` s'il n'apparaît pas), son nom |
| `elfas_symbol_section(k)`, `elfas_symbol_value(k)`, `elfas_symbol_global(k)` | sa section (0 : à résoudre par l'appelant), son décalage, 1 s'il est global |
| `elfas_patch(at, type, p, v)` | écrit le réadressage en `at` (adresse `p`, valeur visée `v`) ; 0, 1 hors de portée, 2 non pris |

`elfas_patch` prend sur x86-64 `R_X86_64_64`, `PC32`, `PLT32`, `32`, `32S` ; sur aarch64 `ABS64`,
`PREL32`, `JUMP26`, `CALL26`, `CONDBR19`, `TSTBR14`, `ADR_PREL_PG_HI21`, `ADD_ABS_LO12_NC` et
`LDST8` à `LDST128_ABS_LO12_NC`. Les réadressages TLS rendent 2. Une ligne refusée arrête le
processus (code 3, `elfas : ligne N : ...`), comme dans le programme. Les sauts et les choix d'encodage
sont ceux de l'objet : les octets sont ceux de `as`.

Un seul espace de noms : `ir.cl` et `parser.cl` doivent pouvoir importer la bibliothèque. Ses noms
commencent par `elfas_`, et ceux d'`elf.cl` qui croisaient ceux du compilateur portent `el_` / `EL_`
(`el_fail`, `el_expr`, `el_number`, `EL_NONE`...). Dans `std.asm.a64`, `a64_reg` et `a64_lanes` deviennent
`a64_regno` et `a64_vlanes`. `tests/test_bootstrap_elf_mem.py` vérifie qu'aucun nom ne se croise.
Il vérifie aussi que la bibliothèque contient les octets et les réadressages de `as`, et qu'un code
assemblé en mémoire, placé, réadressé puis appelé rend le bon résultat sur les deux cibles. Les
tableaux globaux d'`elf.cl` ont des tailles nommées (`[u8; NSRC]`) : ir.cl plante sur un module
importé dont un tableau global a une taille littérale (#886).

### Les fonctions `@comptime` compilées pour l'hôte (#258)

`bootstrap/ctjit.cl` (importé par `parser.cl`) écrit le code des tables `= |i| f(i)` pour la
machine où tourne le compilateur, pas pour la cible : x86-64 ou aarch64 selon `jit_arch()` de
`std.jit`, que l'on compile avec `--target aarch64` ou non. `parser.cl` parcourt l'arbre (`jc_*`)
avec le même sous-ensemble que son interpréteur (`ev`, `step`, `run`) : des `u64`, `var`, les
affectations (`+=`...), `if`, `while`, `for`, `break`, `continue`, `return`, les opérateurs
entiers (`+ - * / % & | ^ << >>`, `min`, `max`, les comparaisons), les conversions entières, `!`, `&&` et `||` paresseux, les constantes du fichier et
les appels de fonctions `@comptime` à paramètres `u64`. Le texte (une machine à accumulateur :
`rax` / `x0`, les opérandes empilés, une case de cadre par variable) est assemblé en mémoire par
`elfas_assemble`, placé dans une zone `jit_alloc`, réadressé (`elfas_patch`), scellé
(`jit_seal`) puis appelé.

Les gardes reprennent les erreurs de l'interpréteur : le budget de pas (le même compte, un pas
par expression et par instruction, retiré d'un registre, `r15` / `x28`, à chaque tronçon sans
branchement), la division par zéro, une fin de fonction sans `return`, un `break` hors d'une
boucle, 150 appels imbriqués au plus (`evaluate.MAX_DEPTH`, compté dans `JT_ST[5]` ; l'interpréteur
compte les siens dans `EV_DEPTH`), et 2 Mio de pile au plus. Une garde qui part rend la main tout de suite. L'élément se
rejoue alors dans l'interpréteur, qui écrit l'erreur exacte. Une forme que l'interpréteur
refuserait, ou un nom lu là où sa déclaration n'a peut-être pas tourné, et la table entière
passe par l'interpréteur seul.

Le JIT remplit les tables par défaut : la table compilée, chaque élément y tourne avec le budget
qui reste, et seul l'élément dont une garde part passe par l'interpréteur (le même budget, donc la
même erreur, au même pas). Une table refusée, ou que le JIT ne peut pas placer (`jit_alloc`, un
texte trop long), passe entière par l'interpréteur. `parse --jit-check` et `ir --jit-check`
remplissent en plus chaque table deux fois, d'abord par le JIT, puis par l'interpréteur. Ils
comparent la valeur de chaque élément et le budget qui reste après lui, et l'écrivent sur stderr
(`comptime jit : T : identique, éléments : 256`, `refusée`, `garde à l'élément 5`,
`différence à l'élément k`). Une différence donne le code 4. La sortie ne change pas d'un octet
(`tests/test_bootstrap_ctjit.py`, les deux cibles).

Les comparaisons se font comme `evaluate.py` (#891) : dans le type de leurs côtés (`Evaluator.kind`
: une variable `u64`, une conversion, un appel qui rend un `iN`, une opération sur eux ; un
littéral ou une constante prennent le type de l'autre côté, le plus large des deux l'emporte, le
premier à largeur égale). Les deux côtés y sont ramenés, puis comparés signés si ce type est un
`iN`. `i64(a) - 50 < 0` et `s(a) < 0` (`s` rendant un `i64`) sont donc signées ; le mot `signed`
n'y change rien, et des littéraux seuls sont signés dès que l'un est négatif. L'interpréteur
(`kd_compare`) et le JIT (`kd_jt`, `jt_wrap`, `jt_flip`) suivent la même règle.

L'arithmétique aussi (`Evaluator.expr`, `Evaluator.apply`) : une opération se calcule dans son type,
ou dans celui de ce qui la reçoit s'il est plus large, et son résultat y est ramené. Une valeur est
un entier de Python : ses 64 bits et son signe (`EV_NEG` dans l'interpréteur ; dans le JIT, connu à
la compilation : négative dès que son bit 63 l'est pour un `iN` ou un littéral négatif). Donc :

- `/` et `%` divisent les valeurs absolues, puis donnent le signe : vers zéro, le reste du signe du
  dividende (`v = v / NEG` avec `const NEG = -3`) ; un quotient qui ne tient pas dans `i32`/`i64`
  est une erreur (`jt_divide`, une garde) ;
- `>>` d'un `iN` négatif est arithmétique (`JT_SAR`), `min` et `max` comparent dans leur type ;
- `i8(i8(a) * i8(3))` déborde dans `i8`, `bool(2)` vaut 1 ;
- un élément qui ne tient pas dans le type de la table (`wrap(elem, v) != v`) est une erreur ;
- sous `overflow(check)` (un bloc ou `@overflow(check)`), `+ - *` dont le résultat exact ne tient
  pas dans le type est une erreur (`2 * 9223372036854775808 déborde d'un u64, sous overflow(check)`).
  L'interpréteur calcule ce résultat sur 128 bits (`kd_exact`) ; ses modes suivent
  `Evaluator.block` (`ev_mode_act`) : chaque appel repart en `wrap`, la fin d'un bloc rend le mode
  du bloc qui l'entoure, mais pas un `break` (le contrôle reste jusqu'au mode suivant, comme dans
  `evaluate.py`). Le JIT refuse une fonction qui contient `overflow(check)` : la table passe par
  l'interpréteur.

Les erreurs sont celles de `evaluate.py`, mot pour mot (#905), précédées de `FICHIER:L:1: erreur:
'T': `, `L` la ligne de la table `T`. Une erreur d'`Evaluator.stop` nomme la fonction qui tourne (la
table elle-même pour le corps de `|i|`) et la ligne de son instruction en cours (`d, à la
compilation : division par zéro (ligne 4)`, `plus de 2002000 pas`, `-9223372036854775808 / -1 ne
tient pas dans i64`). Cette ligne suit `frame.line` : celle de l'appelant revient après un appel, le
pas d'un `for` garde celle de la dernière instruction de son corps, la boucle reprend la sienne à
chaque tour. Une erreur d'`Evaluator.call` montre l'appel, ses arguments tels que reçus (`f(-1, 0) :
se termine sans return`, `break hors d'une boucle`, `continue hors d'une boucle`). Un élément :
`élément 2 : 300 ne tient pas dans u8 (u8(...) le tronque)`. `ev_*_fail` les écrivent dans
`parser.cl`. Les formes que l'interpréteur ne prend pas gardent l'erreur de syntaxe générale.

`python -m cpu_lang.fuzzcomptime SEED` écrit un programme `@comptime` au hasard dans ce
sous-ensemble (des constantes négatives, des fonctions de chaque type entier, des tables qu'une
fonction lit). L'oracle du bootstrap le compare à Python (`bootstrap_oracle --set comptime`, un job
de la CI) : `ir.cl --jit-check` remplit chaque table par le JIT et par l'interpréteur, qui doivent
s'accorder, puis donne l'IR de Python octet pour octet ; un programme que Python refuse (un élément
qui ne tient pas, une division par zéro) doit l'être aussi. `tests/test_bootstrap_ctjit.py` en
passe 60 par `parse.cl`, sur les deux cibles.

### Le compilateur comme banc d'essai (#259)

`python -m cpu_lang.bootstrap_bench EXE` mesure ir.cl bâti (`EXE`) comme un programme : ce qu'il
coûte en instructions et en cycles selon la taille du source, et sa vitesse contre `cpu-lang ir`.

```sh
uv run python -m cpu_lang.bootstrap_bench ./ir-cl --instructions      # les instructions seules
uv run python -m cpu_lang.bootstrap_bench ./ir-cl --markdown          # temps, cycles, × Python
```

Deux séries de sources : le corpus (les sources du bootstrap, `examples/luavm.cl`, `std.json`), dont
on compte les lexèmes avec ceux des modules importés, chacun une fois ; et une rampe de programmes
générés de 1, 2, 4… 2^k fonctions (une même fonction renommée, chacune appelant la précédente). Les
instructions et les cycles de la rampe sont ajustés à une droite `a × lexèmes + b`. Le rapport donne
aussi la pente log-log (1 : linéaire, 2 : quadratique), globale puis entre les deux plus grands
points. C'est une linéarité *constatée*, pas prouvée : la preuve serait un contrat `@cost` sur les
décomptes (#174), qui n'existe pas encore.

Les instructions retirées (perf, espace utilisateur, sur un P-core) ne dépendent pas de la charge de
la machine : `--instructions` ne compte qu'elles et se lance n'importe quand. Les temps et les
cycles, eux, en dépendent. Sans `--unchecked`, le banc refuse de démarrer si la charge moyenne
dépasse `--max-load` (2). Il refuse aussi son résultat si la charge a monté pendant la mesure, ou
si l'autre hyperthread du cœur épinglé a travaillé plus de 10 % du temps. Avec `--unchecked`, le
résultat est marqué NON PUBLIABLE. Chaque mesure est la médiane de `--reps` essais (5), épinglés par
taskset sur `--cpu` (par défaut le dernier P-core).

Premier constat, en instructions (#879) : la rampe coûte environ 20 000 instructions par lexème
jusqu'à 256 fonctions, puis la pente monte (environ 1,4 entre 1 024 et 2 048 fonctions). Sur les
gros fichiers réels, l'écart est bien plus grand : 557 000 instructions par lexème pour `std.json`,
2,6 millions pour ir.cl lui-même. Presque tout ce coût vient de l'allocation de registres, qui
reparcourt le corps de la fonction pour chaque paire de variables (`copy_of`).

Après #879 (#946) : environ 25 600 instructions par lexème sur la rampe (pente 1,06), mais encore
935 000 par lexème pour ir.cl. Le profil (perf, `--call-graph lbr`) en donne trois causes :
pointers.check, qui relisait tout le corps pour chaque nom qu'il type (28 %) ; les comparaisons de
noms, qui lisaient les deux textes même de longueurs différentes ; et `append`, qui reparcourait une
liste jusqu'au bout à chaque ajout. La table des déclarations par fonction (`pk_declared`), la
longueur comparée d'abord dans `same_text` et une queue gardée (`tail_push`) ramènent ir.cl à
493 milliards d'instructions (797 avant), parse.cl à 27 (50) et std.json à 2,0 (2,3), avec la même
sortie. Restent les recherches linéaires par nom (`global_named`, `fn_index`, `pk_sig`, `vindex` :
environ 30 % sur parse.cl).

### Les tests par ir.cl (#261)

La suite de tests passe peu à peu du compilateur Python à ir.cl. `CPU_LANG_COMPILER` choisit celui
de `compile_source` et `compile_ok` (`tests/conftest.py`) : `python` par défaut, ou `ircl`. Avec
`ircl`, le source passe par ir.cl, et `irload` relit son IR en `Program` (le format de `cpu-lang
ir`, #260). Ce qu'ir.cl refuse (code 3) ou rejette (code 1) revient en diagnostics d'erreur : les
lignes qu'il écrit (`FICHIER:L: erreur: …`, ses avertissements aussi), ou sinon une seule,
`ir.cl : <son refus>`. Un test d'erreur vérifie donc d'abord le refus ; le texte suivra quand les
messages de sema.py seront portés. Les tests du compilateur Python lui-même portent la marque
`python_only` : ils sont sautés sous `ircl`.

`cpu_lang/ircl.py` fournit ir.cl comme `elfas.py` fournit l'assembleur. Il est bâti une fois par
Python et gardé dans le cache (`ircl-<machine>-<clé>`, la clé étant le hash d'ir.cl et de ce qu'il
importe). `CPU_LANG_IR_CL` nomme le dossier de binaires déjà bâtis (`ir-cl-x86_64`,
`ir-cl-aarch64`, ceux du job ir-cl de la CI).

```sh
CPU_LANG_COMPILER=ircl uv run pytest tests/test_calls.py --ircl-counts comptes.json
```

À la fin, `ir.cl : N programmes abaissés, R refusés, E en erreur ; T test(s) appellent encore le
compilateur Python`. T compte les tests qui passent encore par `sema.analyze`, directement ou par
une commande : c'est ce qui reste à migrer. `--ircl-counts` écrit ces comptes en JSON, avec la
liste de ces tests et `reasons` : les refus et les erreurs groupés par cause, la première ligne de
ce qu'a dit ir.cl sans le fichier, les noms cités (`'x'`, `` `x` ``, « x ») devenus X et les nombres
devenus N (`ircl.reason`), du plus fréquent au plus rare. Le job « tests sous ir.cl » de la CI lance
toute la suite ainsi, en six parts. Il ne bloque pas : il mesure la migration et publie ses comptes
dans le résumé du run, avec les dix causes les plus fréquentes de chaque part.

`build`, `asm` et `ir` prennent aussi `--compiler python|ircl` (sinon `CPU_LANG_COMPILER`, sinon
`python`). Avec `ircl`, le texte est celui d'ir.cl : `ir.cl --asm` (avec `--debug` pour build) pour
l'assembleur, son IR pour `cpu-lang ir`, identiques à ceux de Python octet pour octet. Ce qu'ir.cl
ne sait pas encore faire est compilé par Python, précédé d'une note qui dit pourquoi :

```
note: compilé par Python (ir.cl : des variantes par cible ou par cœur, pas encore)
```

`--overflow-check` est passé à ir.cl. ir.cl l'applique comme Python (`parser.checked`) : chaque
fonction du fichier est dans ce mode dès son début, après ses constantes comptime, et son
`X.profile` n'est pas lu. ir.cl prend de même `--bounds-check` (`parser.bounded`, ce que lit
`check --prove`), mais il refuse encore bounds(check). Vont à Python : ce qu'ir.cl refuse (code 3), un cœur
avx512, les variantes par cible ou par cœur (`fn f() for x86_64`), `asm --passes` et `--validate`.
Les erreurs du programme sont celles qu'ir.cl écrit (code 1). `asm --compiler ircl --via ir` est admis et ne change
rien : le programme d'ir.cl est déjà relu depuis le texte de son IR ; s'il revient à Python, `--via ir`
s'applique à celui-ci.

Le `_start` que build ajoute à un programme sans libc reste écrit par Python
(`nolibc.entry_source`), dans un fichier que la CLI donne à ir.cl par `--entry FICHIER`. ir.cl
le lit après tout le reste, comme `cli._expanded` l'ajoute après `expand_module` : ses fonctions
viennent après celles que le programme atteint, avec les lignes de ce texte.

### L'IR relue en cpu-lang (#947)

Les outils portés en cpu-lang (#947 : simulateur, uarch, advise, bench, profile...) lisent l'IR
comme les outils Python la lisent aujourd'hui par `irload`. `bootstrap/irload.cl` est ce lecteur,
suivi de l'écrivain : il relit un texte de `cpu-lang ir` et l'écrit à nouveau, comme
`irdump.dump(irload.load(texte))`.

```sh
cpu-lang build bootstrap/irload.cl -o irload
cpu-lang ir prog.cl > prog.ir
./irload prog.ir                     # le même texte, octet pour octet
```

Il se compose de quatre bibliothèques :

- `irarena.cl` : l'arène. Chaque valeur est un nœud étiqueté (nil, entier, flottant, texte, liste,
  tuple, dict, range, objet d'une classe) rangé dans des `Vec` sur le tas dynamique. Il n'y a
  aucune grande table statique (la limite de 2 Gio, décision de #947). L'arène fournit aussi
  l'égalité de Python (`1 == 1.0`, `[] != ()`, un dict sans ordre).
- `irschema.cl` : les classes de l'IR (celles d'`irload.CLASSES`). Pour chaque champ : son nom, son
  type écrit comme en Python (`str | nil`, `tuple[int, ...]`), son défaut écrit comme irdump l'écrit
  (`nil`, `[]`, `(Imm 1)`) et, pour `IrFunction`, la version du format qui l'a apporté. Ce fichier
  est **généré** depuis les dataclasses d'`ir.py` et `syntax.py` (`python -m cpu_lang.irschema
  --write`), et un test échoue s'il n'est pas à jour. Après le retrait du compilateur Python (#263),
  `ir.py` disparaît : `irschema.cl` devient alors la source de vérité et le générateur est retiré.
- `irread.cl` : le lecteur. Il lit les versions 1 à 9 en deux temps, comme `irload.py` : les valeurs
  brutes de la ligne, puis chacune typée par le champ qu'elle remplit (`_value`, `_member` : un objet
  dans un champ de liste, une union, une clé de dict répétée, un entier dans un champ flottant, tout
  se lit comme en Python). Il refuse ce que Python refuse (code 2, `irload : ...`), y compris un champ
  d'une version plus récente que l'en-tête.
- `irwrite.cl` : l'écrivain, pour la version 9. Une valeur s'écrit comme avec `astdump.node` (un
  flottant comme `repr`, par `float_write_repr_bits` de std.float). Un champ égal à son défaut est
  sauté et ceux qui le suivent sont nommés, tous à partir de `vs_c` pour `IrFunction`. Le temps des
  passes de `applied=` est mis à 0 ; il est écrit à part, dans `seconds=`, quand une passe a une
  preuve.

ir.cl n'a plus d'écrivain à lui : son texte de `cpu-lang ir` passe par ces mêmes bibliothèques.
Chaque fonction est construite dans l'arène en objets des classes d'`irschema.cl` (le rang de chaque
classe et de chaque champ y est généré en constante : `XO_IrInstr`, `XO_IrInstr_pos`), un champ
laissé absent étant à son défaut ; `irwrite.cl` l'écrit, puis l'arène est vidée avant la fonction
suivante. Les globales, les `.LCk` des littéraux flottants, `externs=`, `structs=` et `target=`
suivent de la même façon. Pour `applied=`, l'instantané que `astdump.cl` écrit au moment où la passe
tourne (le corps change ensuite) est relu par `irread.cl` en nœuds typés, les classes de `syntax.py`,
puis écrit comme le reste : un seul écrivain, et un instantané mal formé est refusé plutôt qu'écrit.
Plus tard (#975), `astdump.cl` construira ces nœuds lui-même, et `--front` passera aussi par
`irwrite.cl`.

Ce qu'`irload.cl` ne relit pas encore comme Python est refusé avec le code 3, jamais écrit
autrement : un entier hors de 64 bits, un flottant qui n'est pas écrit par `repr` (`1_0.5`, ` inf`),
un `frozenset`, une `source` absolue, un caractère au-delà de U+024F hors d'un texte, ou que `repr`
écrirait peut-être échappé dans un message.

Un texte que Python refuse est refusé avec le code 2 et le message d'`IrFormatError` (ou de la
`ValueError`, de la `TypeError` que lève Python), octet pour octet : `irload : ligne 3, colonne 41 :
IrFunction : IrFunction.__init__() missing 1 required positional argument: 'line'`. La colonne compte
des caractères, comme Python ; une valeur lue s'écrit comme son `repr` (`'x'`, `[1, None]`,
`_Obj(cls='Name', pos=['x'], named={})`), un type comme `str(type)` (`<class 'int'>`,
`list[cpu_lang.ir.JumpTable]`, `<enum 'Level'>`). Pour ces noms, `irschema.cl` dit le module de chaque
classe (`xs_module`) et l'ordre des champs sans défaut du `__init__` quand il n'est pas celui
d'irdump (`xs_required`).

L'oracle : `python -m cpu_lang.bootstrap_oracle ./irload --set irload [--count N] [--part K/N]`.
Pour chaque fichier du corpus, pour `bootstrap/ir.cl` lui-même et pour les programmes du fuzz
(graines `--seed`, `--count`), sur les deux cibles, le texte de `cpu-lang ir` relu par `irload.cl`
doit revenir octet pour octet. Pour les refus, `--set irerrors [--seed S] [--count N]` : le texte IR
de quelques programmes, chaque fois altéré une fois au hasard (un caractère retiré ou ajouté, une
valeur remplacée, une ligne coupée, un champ donné deux fois ou retiré, l'en-tête changé), doit donner
ce que donne Python : le même message et le code 2, ou le texte relu et le code 0.

### Les modèles de microarchitecture en cpu-lang (#947)

Les modèles des cœurs (`uarch/model.py` et les tables de `golden_cove.py`, `gracemont.py`,
`neoverse_n2.py`) sont aussi portés, pour le simulateur en cpu-lang :

- `bootstrap/uarch.cl` : les structures, dans l'ordre des dataclasses (`Uarch`, `UaCache`, `UaTlb`,
  `UaCost`). Tout vit sur le tas dynamique (`UaModel`) : un texte est un numéro dans la table des
  textes du modèle (chacun une seule fois), un ensemble de ports un masque `u64`, un flottant
  les bits de son `f64` dans un `u64` (le sous-ensemble du bootstrap n'a pas de flottants ; écrit par
  `float_write_repr_bits`), un champ
  `X | None` le champ plus `has_<champ>`, un tuple un `Vec`, un dict le `Vec` de ses entrées par clé
  triée ; les coûts sont en plus indexés par une table de hachage (`cost_index`, std.map sur `Str`).
- `bootstrap/uarchtab.cl` : les tables manuelles, **générées** depuis les objets Python
  (`python -m cpu_lang.uarchtab --write` ; un test échoue si le fichier n'est pas à jour). Une
  fonction par dataclass écrit les valeurs par défaut, puis chaque cœur ce qui en diffère. Après le
  retrait du compilateur Python (#263), ce fichier devient la source de vérité.
- `bootstrap/uarchdump.cl` : l'écriture du modèle en texte.

```sh
cpu-lang build bootstrap/uarchdump.cl -o uarchdump
./uarchdump | diff - <(python -m cpu_lang.uarchdump)    # rien : octet pour octet
```

Le texte (`python -m cpu_lang.uarchdump`, l'oracle) : `cpu-lang-uarch 1`, puis pour chaque cœur
`(Uarch clé)` et un champ par ligne, `chemin=valeur` : un tuple `chemin=#N` puis `chemin[i]`, un
dict `chemin=#N` puis `chemin["clé"]` par clé triée, `None`, `True`/`False`, les flottants comme
`repr`, les textes entre guillemets, les ports `{2 3 10}` ; enfin `default=` et `defaults`.

Les coûts mesurés d'uops.info (`adl-p.json`, `adl-e.json`, ~380 Ko chacun) sont lus au démarrage,
comme `costs.load`, par `bootstrap/uarchjson.cl` : std.json en fait la bande, parcourue pour remplir
les variantes (`UaVariant`, `UaLatency` : les clés d'une latence gardées dans l'ordre du JSON) et
l'index mnémonique → variantes (std.map sur `Str`). Le fichier est cherché dans le dossier de données
à côté de la bibliothèque, `LIB/../uarch/data/` (LIB : le `--lib` des outils). S'il manque : code 2,
avec son chemin. Ce que ce lecteur ne lit pas comme Python (une clé deux fois, une valeur d'un autre
type, une clé de latence inconnue, un texte que std.json refuse) est refusé, code 3.

```sh
./uarchdump --variants --lib src/cpu_lang/lib | diff - <(python -m cpu_lang.uarchdump --variants)
```

std.json lit les deux fichiers en ~3,5 ms (200 lectures : 0,31 à 0,44 s, un cœur fixé), contre
22,5 ms pour `json.loads` de Python ; tout `uarchdump --variants` (3 Mo écrits) prend 20 ms.

Le coût qu'une instruction reçoit du simulateur est choisi par `bootstrap/uacost.cl`, comme
`sim/lower.py` (`costs.lookup(ua, instr, shape(instr))`) et `sim/lower_a64.py` (`chosen_cost`), sur
l'IR relue par `irread.cl`. D'abord la table manuelle (`mov:rr`, `div:32`, `mov`), gardée pour un
diviseur (`busy` > 1), une instruction sérialisante ou un `mov` éliminé au renommage ; sinon la
variante d'uops.info dont les opérandes vont (`match` : registres, tailles mémoire, plages des
immédiats, formes de `lea`, la forme r32 de `vmovmskps`), convertie comme `from_uops_info` (les uops
des accès mémoire retirés, la latence des registres, les slots). Sans ports mesurés (Gracemont), le
nombre de ports vient du débit : `round(uops / débit)`, calculé en arithmétique entière, exactement
la division flottante arrondie de Python suivie de l'arrondi à l'entier pair. La sémantique des
instructions (`isa.TABLE` et les ensembles d'isa.py) et les registres (`registers.py`) sont dans
`bootstrap/isa.cl`, remplis par `bootstrap/isatab.cl`, **généré** comme uarchtab.cl
(`python -m cpu_lang.isatab --write`, avec un test de fraîcheur).

```sh
cpu-lang ir prog.cl --target T > prog.ir
./uarchdump --costs prog.ir --lib src/cpu_lang/lib | diff - <(python -m cpu_lang.uarchdump --costs prog.ir)
```

Le texte : `cpu-lang-uarch-costs 1`, puis pour chaque fonction `(IrFunction "nom")` et, pour chaque
instruction (boucles aplaties) et chaque cœur de la cible, `I "mnémonique" CŒUR` suivi de `None`
(inconnue du modèle), de `memory` (un accès aarch64, abaissé sans coût) ou de
`ports=[{0 1} {5}] latency=L slots=S busy=B serial=K source="..." form="..." note="..."`. L'oracle du
corpus : `python -m cpu_lang.bootstrap_oracle ./uarchdump --set uarchcost`. Ce que Python refuserait
par une exception (un registre inconnu, un port hors de `PORT_DIGITS`) est refusé, code 3.

### Le simulateur en cpu-lang (#947, étape 3)

Les outils portés ne sont pas le compilateur : leurs sources sont dans `bootstrap/` pour importer
ses modules (uarch.cl, uacost.cl, irread.cl...), sous le préfixe `sim_` (`subset.TOOL_PREFIXES`),
**hors du sous-ensemble gelé** (les flottants y sont permis), et ils sont compilés par ir.cl, jamais
par Python ni par la graine : la graine et le point fixe ne lisent qu'ir.cl, elfas.cl et ce qu'ils
importent. La CI les bâtit dans le job `ir-cl` (`ircl.build_tool`, qui refuse le repli sur Python
de `--compiler ircl`), pour x86-64 et aarch64, et les compare à Python dans le job `bootstrap`
(`--set sim`).

`bootstrap/sim_dump.cl` écrit ce qu'écrit `python -m cpu_lang.simdump`, octet pour octet ; ce qu'il
ne sait pas encore simuler est refusé (code 3), jamais écrit autrement. Première marche (P1) :
l'abaissement de chaque boucle en uops (`sim/lower.py`, `sim/lower_a64.py`, porté dans
`bootstrap/sim_lower.cl` sur les coûts d'uacost.cl) : micro-fusion des charges, macro-fusion
cmp + jcc, zero idiom, élimination des mov, repli des `add r, imm` au renommage, renommage mémoire,
accès découpés ; sur aarch64 les accès nommés, l'index d'un registre q, la base mise à jour, les
atomiques LSE, l'accumulateur de fmla lu tard. Registres canoniques, emplacements de pile
(`mem:rsp-8`) et notes y sont des textes internés : un uop ne porte que des entiers.

```sh
cpu-lang ir prog.cl --target T > prog.ir
./sim_dump --uops prog.ir --lib src/cpu_lang/lib | diff - <(python -m cpu_lang.simdump --uops prog.ir)
python -m cpu_lang.bootstrap_oracle ./sim_dump --set sim     # le corpus, les deux cibles
python -m cpu_lang.bootstrap_oracle ./sim_dump --set sim --sample 30   # 30 fichiers fixes
```

En CI, le job `scope` calcule les chemins changés depuis la base de fusion avec master (une PR, une
branche d'essai) : le set sim complet (8 parts) ne tourne que si le diff touche le simulateur
(`bootstrap/sim_*.cl`, les modules de `sim_dump.cl`, `src/cpu_lang/sim/`, `simdump.py`, les tables
des cœurs `src/cpu_lang/uarch/`) ou le format de l'IR (`irdump.py`, `irschema.py`) ; sinon une part
compare l'échantillon `--sample 30` (les deux cibles, tous les modes). La nuit et une release
lancent toujours les 8 parts.

Le texte : `cpu-lang-sim-uops 1`, puis pour chaque fonction `(IrFunction "nom")` et, pour chaque
boucle (ordre d'`IrFunction.loops`) et chaque cœur de la cible, `(IrLoop K "label" CŒUR)` suivi du
corps abaissé : pour chaque instruction abaissée `L [i j] fused=F modeled=B measured=B renamed=B`
(ses instructions dans `IrLoop.instrs`, deux si fusionnées ; les cibles de saut sont celles
d'`IrLoop.labels`), une ligne `N "note"` par note, puis une ligne par uop :
`U genre ports={..} latency=L srcs=[..] uops=[..] writes=[..] secondary=B busy=N serial=N
late={"reg": N} after="..." folded=B`.

Deuxième marche (P2) : les bornes statiques d'`analysis.py`, portées dans
`bootstrap/sim_analysis.cl` sur le corps abaissé : `port_bound` (le maximum, sur les ensembles de
ports, des uops qu'ils doivent absorber, divisé par leur taille), `frontend_bound`,
`dependency_bound` (64 itérations à ressources infinies, la chaîne critique et la croissance de
chaque registre), `rename_traits` et `carried_variables` (sans les transferts mémoire, qui viennent
avec les caches). Les sommes de flottants suivent `sum()` de Python (compensée, Neumaier) : les
bornes sont identiques bit pour bit. Une variable déversée (`"[rsp + 8] (pile)"` dans `allocated`)
y est nommée par son emplacement, `mem:rsp+8`.

```sh
./sim_dump --bounds prog.ir --lib src/cpu_lang/lib | diff - <(python -m cpu_lang.simdump --bounds prog.ir)
```

Le texte : `cpu-lang-sim-bounds 1`, les mêmes en-têtes `(IrFunction ..)` et `(IrLoop ..)`, puis
pour chaque boucle et chaque cœur `B ports=X {..} frontend=X deps=X chain=[..]`, `G {"reg": X, ...}`
(la croissance, dans l'ordre de première écriture), `R merges=X false=X eliminated=X`,
`C ["nom" ...]` (ce qu'une itération passe à la suivante), puis `W`, `WG`, `WR` : les mêmes bornes
avec des poids synthétiques (0,5, 1,0, 1,5 tour à tour, la moitié des branches prises, une
itération sur deux les entrées paires seulement), pour vérifier les sommes pondérées. Flottants en
`repr`. `--set sim` de l'oracle compare les deux textes, `--uops` et `--bounds`.

Troisième marche (P3) : `pipeline.simulate`, porté dans `bootstrap/sim_pipeline.cl`, avec ses
défauts : 200 itérations, le corps entier à chaque itération (une boucle droite, sans prédicteur),
le cache d'uops (les décodeurs en grappes sur Gracemont, qui n'en a pas), chaque chargement servi
par le L1 avec la latence de son uop. Le renommage, le départ du plus ancien prêt, les ports non
pipelinés, les opérations verrouillées, les adds repliés au renommage et le retrait y sont ceux de
Python, cycle pour cycle.

```sh
./sim_dump --pipeline prog.ir --lib src/cpu_lang/lib | diff - <(python -m cpu_lang.simdump --pipeline prog.ir)
```

Le texte : `cpu-lang-sim-pipeline 1`, les mêmes en-têtes, puis pour chaque boucle et chaque cœur
`S iterations=N cycles=N cpi=X fetch_stall=N rob_full=N miss_cycles=N miss_load=N`, `E [..]` (le
cycle où se retire la dernière instruction de chaque itération), `P {port: X, ...}` et `D {..}`
(l'occupation et les uops partis de chaque port par itération, sur la moitié stable), `Q K {..}`
pour chaque entrée du corps, puis les enregistrements des deux dernières itérations :
`I it idx renommage départ fin retrait [ports] [uops]` (`None` : aucun uop d'exécution). `--set sim`
compare aussi ce texte.

Quatrième marche (P4) : le front-end d'`analyze_loop`, dans un mode **synthétique**, sans
interpréteur : ce n'est pas ce qu'écrit `cpu-lang sim` pour une boucle à branches. Le code est celui
de `loop_code` (les blocs @cold et les appelés suivis, avec les copies @rec ; sur une `CodeError`,
`X "message"` puis la boucle seule), abaissé entier, avec `_stack_syncs` ; le chemin d'une itération
est celui de `_straight_path` quand la boucle appelle, sinon le corps entier (`paths=None` : ce que
l'interpréteur décide d'une boucle à branches attend P6, et `lsd_relock` avec lui).
`bootstrap/sim_code.cl` suit le code et le dispose : sur x86-64, il ne réécrit pas l'émetteur, il lit
le `.s` du compilateur (`--asm`), recolle les fonctions dans l'ordre de `code_layout`, place une
étiquette `.Lcl_N` avant chaque instruction, assemble le tout en mémoire avec `bootstrap/elf.cl` et
lit les décalages (code 3 si le `.s` ne correspond pas à l'IR) ; sur aarch64, chaque instruction
fait quatre octets. `bootstrap/sim_cache.cl` porte `icache` (l'empreinte, le L1i et le L2 avec leur
préchargement, la passe à froid) et `bootstrap/sim_front.cl` les sources de `frontend` (le LSD, le
cache d'uops par fenêtres et ses voies, les décodeurs simples ou en grappes) et `delivery_cycles`.

```sh
cpu-lang asm prog.cl > prog.s
./sim_dump --frontend prog.ir --asm prog.s --lib src/cpu_lang/lib | diff - <(python -m cpu_lang.simdump --frontend prog.ir)
```

Le texte : `cpu-lang-sim-frontend 1`, les mêmes en-têtes, puis pour chaque boucle et chaque cœur
`K code=N loop=N body=N owners=[..]`, `H [..]` (le chemin, en entrées du corps, s'il y en a un),
`O [..]` et `N [..]` (le décalage et la longueur de chaque instruction du code), `F ...`
(l'empreinte et la passe à froid), `T [..]` (les sauts pris par itération), `W {k: fenêtre voie}`
(les fenêtres du cache d'uops qui débordent), `V source=S replayable=B delivery=X` (la source
qu'`analyze_loop` choisit), puis le résultat de `pipeline.simulate` avec ce front-end (les lignes de
`--pipeline`). `--set sim` compare aussi ce texte.

## Développement

```sh
mise run test-concerned  # les tests des fichiers modifiés depuis origin/master (règles : tests/concerned.toml)
mise run check      # lint + mypy strict + tests (en parallèle, puis ceux qui mesurent la machine, seuls)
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
                 gracemont.py                # E-cores
                 uops_info.py costs.py      # import uops.info, choix de la forme mesurée
                 data/adl-p.json adl-e.json # mesures uops.info (CC BY 3.0)
  sim/           lower.py  analysis.py  pipeline.py
                 code.py                          # la boucle et les fonctions qu'elle appelle
                 interp.py  cache.py  memory.py   # exécution, caches, bande passante
                 predictor.py                     # prédicteurs de branchement
                 frontend.py  layout.py           # front-end (DSB/MITE), disposition via elfas
                 icache.py                        # empreinte du code, L1i, uop cache, BTB
  mca.py                                   # comparaison avec llvm-mca
  bench.py       benchrun.py               # mesure sur le CPU réel (lib/harness/bench.cl)
  calibrate.py                             # sondes : paramètres du modèle déduits des mesures
  exprs.py                                 # types, allocation, traduction des expressions
  calls.py                                 # registres écrits par un appel, valeurs écrasées
  reals.py                                 # les constantes comptime f32 et f64, arrondies comme la machine
  evaluate.py                              # les fonctions @comptime, exécutées à la compilation
  comptime.py                              # constantes, répétitions, planifications (schedule), réductions sum
  explore.py                               # comparaison de planifications
  optproof.py                              # validation des passes @opt (--validate)
  smtterm.py  smtblast.py  smtsat.py       # son prouveur : termes, bits, CDCL
  smtops.py                                # les termes avec les opérateurs de Python
  report.py      cli.py                    # rendu terminal (Rich), CLI (Typer)
  tui.py                                   # vue interactive (Textual)
```

## Feuille de route

- [x] Bootstrap : le lexeur en cpu-lang (`bootstrap/lex.cl`), même flux que `cpu-lang lex` (#247)
- [x] Charger les coûts depuis uops.info au lieu de la table manuelle
- [x] Validation PMU : harnais de bench épinglé sur un P-core, comparaison simulé / mesuré
- [x] Second avis llvm-mca
- [x] Compteurs par port (UOPS_DISPATCHED.*) pour valider la pression par port : 37 boucles
  sur 43 à 20 % près, total juste ; p6 sous-estimé de 0,27 uop par itération (non expliqué)
- [x] Simulateur de caches (L1/L2/L3, LRU, prefetchers) et tailles déclarées (`@data`)
- [x] Prédicteur de branchement (bimodal, gshare), profils `@branch(...)` et contenus `@data(a = ...)`
- [x] Prédicteur de type TAGE (défaut)
- [x] `calibrate` : pénalité de mauvaise prédiction, latence du load, macro-fusion (Gracemont), store→load
- [x] Exécuter `calibrate` sur le CPU réel et reporter les valeurs (`--method tsc`, sans droits)
- [x] Front-end : uop cache, décodeurs legacy, sauts pris, tailles d'encodage et alignement
- [x] LSD (capacité en uops ; boucles sans branchement interne ni appel)
- [x] Front-end, suite : voies de l'uop cache par fenêtre de 64 o, mesurées (LSD.UOPS, IDQ.*, DSB2MITE)
- [x] LSD : boucles à branchements conditionnels internes (mesuré : rejouées)
- [ ] LSD à cheval sur deux fenêtres de 64 o, remplacement exact des voies
- [x] bench : la source des uops par passe comptée ; une passe aux décodeurs signalée
- [ ] Les passes entières aux décodeurs (`jumps_over*`) : cause à trouver
- [x] Modèle Gracemont (E-cores) : grappes de décodeurs, 128 bits, ports déduits du débit
- [x] Gracemont : macro-fusion (absente, confirmée) et pénalité de mauvaise prédiction (10) mesurées sur E-core
- [ ] Prédicteur : apprentissage d'un appel à l'autre (Golden Cove retient 4096 branchements aléatoires rejoués)
- [x] Comparaisons signées, labels et sauts libres, appels (pile, stack engine, RSB)
- [x] Fonctions appelées contenant des boucles, récursion
- [x] Cache d'instructions : L1i, capacité de l'uop cache (choix automatique), BTB, premier passage
- [ ] iTLB, L1i partageant le L2 avec les données
- [x] Vue interactive (Textual) : `cpu-lang tui`
- [x] Couche haut niveau 1 : types, allocation visible, expressions
- [x] Couche haut niveau 2 : `comptime for` (déroulage généré)
- [x] Couche haut niveau 3 : `schedule` (paramètres de planification) et `explore`
- [x] Critère d'admission du haut niveau, test d'équivalence `@same_as(ref)` (sim et bench) (#53)
- [x] `cpu-lang expand` : le dépliage couche par couche, jusqu'à l'assembleur (#54)
- [x] `defer` : le code de sortie recopié devant chaque sortie du bloc (#60)
- [x] Entiers à plage `index<lo..hi>` : chaque écriture et chaque argument prouvés à la
  compilation, sans test ajouté ; les vérifications de débordement et de bornes qu'ils rendent
  inutiles retirées, dans le rapport (#61)
- [x] Types distincts `type Meters = distinct f64` : jamais mélangés implicitement, sans coût (#61)
- [x] Types raffinés `slice<T, n>`, `i: { i < a.len }` : obligations prouvées à chaque appel
  (Fourier-Motzkin, faits des `if` et des boucles), testées sous `bounds(check)` sinon, effacées ;
  `zip` sans test, `zip_shortest` sans `min` (#104)
- [x] Raffinements dans les boucles : le test d'un `while` vaut jusqu'à la première écriture,
  `i += 1` laisse `i <= n`, le test d'une obligation invariante sorti de la boucle (#676)
- [x] Raffinements sur les locales (`var k: { k <= n }`) et les résultats (`-> r: { r < a.len }`),
  SMT de secours (z3) avec ses réponses en cache, dépassement vers le haut d'un argument
  expression suivi (#677)
- [x] Opérations brutes sur pointeur (`p[i]` sur un `ptr<T>`, `&p[k]`, `ptr<T>(u64)`) : listées par
  `check`, `unsafe { }` et `@unsafe` les disent voulues, avertissement hors de `unsafe` sous
  `@safety(ptr)` (#696, étape 1)
- [x] Pointeur d'origine connue (`p = &a[k]`, `a.ptr`) : `p[i]` vérifié comme `a[k + i]` sous
  `bounds(check)`, plus une opération brute ; `slice(p, n)`, `p[lo..hi]` d'origine inconnue,
  brutes (#696)
- [x] Bloc de taille connue : `-> r: ptr<T> { r.len == n }` admis sous `@trusted`, dit
  d'`alloc_or_exit` ; `p[i]`, `slice(&p[k], m)` vérifiés contre `n` sous `bounds(check)` ;
  `var s = slice(p, n)` donne `s.len == n` (#696)
- [x] Contrats des appels externes : préconditions prouvées chez l'appelant, résultat raffiné
  admis sous `@trusted` devant `extern fn` ; `map_or_exit(n)` / `unmap` sur mmap(2) (#696)
- [x] `unsafe { stmt }` sur une ligne, `unsafe { e }` dans une expression ; std.rand,
  std.arena, std.task, std.file, std.num, std.sstack, std.str, std.hash et std.utf8 sous
  `@safety(ptr)`, chaque opération brute dans `unsafe` (#696, étape 3)
- [x] Toute la std sous `@safety(ptr)`, instances de ses génériques comprises (#696, étape 3)
- [x] Paramètre pointeur de longueur connue `p: ptr<T> { p.len >= n }` : accès prouvés dans la
  fonction, obligation prouvée ou testée chez l'appelant ; appel brut si l'argument n'a pas
  d'origine connue (#696, étape 3)
- [x] `cpu-lang check --prove` : chaque fonction sous `bounds(check)`, accès prouvés, testés,
  opérations brutes (#696)
- [x] R6 : un accès dans une condition, prouvé par ce qui le précède dans la chaîne de `&&` ;
  la condition `i < n && ...` d'une boucle sert à R1/R2 (#696)
- [x] Faits sur une somme sans débordement (`i + w <= n`), compteur de boucle borné,
  `n != 0` vaut `n >= 1` ; après une boucle, `i <= n`, et `i != n` devient `i < n` (#696)
- [x] Un accès vectoriel testé sur sa dernière voie (#710)
- [x] Contrats `p.len >= n` sur std.math (`exp_all`, `log_all`, `sin_all`…), `_text_equal`,
  std.search (`partition_point`, `lower_bound`, `upper_bound`, `partition`) ; une obligation
  `k + n <= a.len` non prouvée est testée sans débordement (`n <= a.len`, puis
  `k <= a.len - n`) (#696)
- [x] Contrats sur `_heapsort`, `_partition`, `_partition_equal` de std.sort (#696)
- [x] Invariants de compteurs (`edge <= i`, compteur baissé sous garde), décalage après `x -= k`,
  fait après un accès testé : std.sort 15 accès prouvés sur 21 (#696)
- [x] `ptr<U>(p)` qui élargit l'élément (`ptr<u64>` d'un `ptr<u8>`) est une opération brute (#696)
- [x] `@unsafe` contagieux (un appel est une opération brute), `@trusted("raison")` : opérations
  brutes admises, raison listée par `check` (#696)
- [x] Sous-tranches `a[lo..hi]` vérifiées sous `bounds(check)` : `hi <= a.len` et `lo <= hi`, prouvés
  ou testés (#696)
- [x] Appel discriminant `index<..> check` : un argument non prouvé testé à l'appel, un argument
  prouvé sans test, dans le rapport et `checks_per_iter` (#219)
- [x] Coût par construction : tests de bornes, de débordement, copies de structs, mesuré par la
  boucle analysée sans eux ; contrats `*_cycles_per_iter` et `indirect_calls_per_iter` (#55)
- [x] Choix de planification nommés : `comptime D = table`, `match lower(D)` (table, tree, chain),
  `p: ptr<S> layout(L)` (aos, soa : un pointeur par champ), `schedule` et `explore` (#56)
- [x] Génériques par `comptime T: type` : une instance par jeu de types à l'appel (`sum__f32`),
  `schedule sum_f32 = sum(T = f32)`, identique à la version écrite à la main (#57)
- [x] Interfaces statiques : `interface` + `impl`, `comptime T: Shape`, `T.area(p, i)` en appel
  direct ; `indirect_calls_per_iter == 0` (#58)
- [x] Closures en `comptime f: fn(T) -> T` : `|x| [k] x * k` copiée sur place, captures écrites et
  par valeur, registres seulement, jamais échappée (#59)
- [x] Structs génériques : `struct Vec(comptime T: type)`, une instance par type écrit, montrée par
  `layout` ; `size_of(Vec<u64>)`, `ptr<Vec<u64>>(p)` (#271)
- [x] Option / Result (`std.option`, unions génériques) en registres, `?` en branchement visible
  (`@branch(taken = 0.01)`), niches montrées par `layout` (#62)
- [x] Emprunts légers : `dst: mut ptr<f32>`, `noalias` déduit et annoncé, double emprunt et emprunt
  non prouvé refusés à l'appel, rien ne s'échappe (#63)
- [x] Propriété linéaire `own<T>` : consommé une fois sur chaque chemin (fuite, double libération,
  utilisation après refusées), `raw` / `leak` écrits, le même assembleur que `ptr<T>` (#77)
- [x] Références de second ordre `ref<T>` : ni rangées ni rendues, pas de libération pendant un
  prêt, `mut ref<T>` exclusive d'où `noalias` déduit (#79)
- [x] Générateurs sans pile (#65) : `gen fn`, `yield`, `for (x in g(...))` fusionné (le coût de la
  boucle écrite à la main), `next(&g)` par une machine à états, frame chez l'appelant montrée par
  `layout` (`docs/conception-coroutines.md`)
- [x] `match` sur une enum : sans `else`, une valeur hors de l'enum est une erreur ; `match assume`
  retire le test de bornes (vérifié sous `cpu-lang test`) ; exhaustivité contrôlée sur aarch64 aussi (#264)
- [x] Variantes par jeu d'instructions ou par cœur (`fn f() for x86_64`, `schedule g = f() for gracemont`)
- [ ] Choix de la variante à l'exécution (type de cœur), pour un programme épinglé
- [x] `@inline` (fonctions typées et en registres), contrat `calls_per_iter`
- [x] Copies explicites : un paramètre struct modifié de plus de 16 octets se déclare `copy`,
  contrat `copies_per_iter` (#64)
- [x] `inline f(x)` / `noinline f(x)` sur un seul appel ; `return` dans une boucle recopiée
- [x] `cpu-lang profile` : cycles et IPC mesurés par boucle du source, à côté de la simulation
- [x] `cpu-lang pgo` : passages comptés par bloc, `X.profile` à côté du source, poids de l'allocateur tirés du profil (#550), blocs rares placés hors du chemin, parts mesurées pour le simulateur
- [x] `cpu-lang advise` : invariant, lecture répétée, ordre des champs, `@inline` ; gain simulé,
  vérifiées sur la machine, `--apply N`
- [x] `advise` : le déroulage (×2, ×4, sommes entières coupées en parties)
- [x] `advise` : la structure de tableaux, appliquée avec ses appelants (diagnostic sinon)
- [x] `advise` : le déroulage des sommes flottantes, vérifié à une tolérance près
- [x] `advise`, infrastructure : un module d'effets commun (`effects.py` : écritures, lectures et
  écritures mémoire, appels, assembleur, pièges, `&x` ; fonctions pures et `const` à travers
  les appels) (#5)
- [x] `advise`, infrastructure : def-use (`dataflow.py` : quelle écriture atteint quelle
  lecture, boucles, `break` / `continue`, `match` ; assembleur et sauts : conservateur) (#6)
- [x] `advise`, infrastructure : réécrire une plage de lignes par un bloc réimprimé depuis
  l'arbre (`reprint.py` : if / else if / else, while, do-while, for ; refus d'une plage qui ne
  se réimprime pas telle quelle, commentaire ou annotation) (#8)
- [x] `advise` : l'unswitching, un `if` invariant testé avant la boucle, une copie par
  branche (#19)
- [x] `advise` : le code mort, écritures mortes (point fixe) et lignes après return / break /
  continue (#13)
- [x] `advise` : sortir un appel pur de la boucle (#27)
- [x] `advise` : les sous-expressions communes (#11)
- [x] `advise` : les lectures invariantes sorties de la boucle, sûres ou sous hypothèse (#15)
- [x] `advise` : une valeur qui ne change jamais devient `comptime` (locale) ou `const`
  (globale, hypothèse) (#14)
- [x] `advise` : réduction de force, `i * k` remplacé par une variable avancée de `k` (#12) ;
  dans les boucles `for` aussi, et la LFTR (#127)
- [ ] modèle Golden Cove : `s ^= i * 1000003`, 1,00 simulé, 1,97 mesuré (`spread`) (#164)
- [x] `advise` : if-conversion (`min` / `max`) proposée seulement si le prédicteur simulé
  rate (#23)
- [x] `advise` : `noalias` proposé avec la réécriture qu'il débloque (#35)
- [x] `advise` : un `match` de constantes devient une table lue sans branchement (#24)
- [x] `advise` : SROA, un tableau local à indices constants devient des variables (#29)
- [x] `advise` : `@cold` proposé sur un `if` que les `@data` passent rarement (#25)
- [x] `advise` : une copie spécialisée pour un argument constant (#26)
- [x] `advise` : dévirtualisation d'une variable locale de type `fn` (#28)
- [x] `advise` : un comptage, une somme, un max écrits à la main deviennent la réduction
  du langage (#17)
- [x] `advise` : une recherche écrite à la main devient `@vectorize while` (#171)
- [x] `advise` : dévirtualiser un paramètre de type `fn` par une copie (#167)
- [x] `advise` : un compteur qui ne peut pas déborder, sans vérification sous
  `@overflow(check)` (analyse de plages, #34)
- [x] `@align_loops(32)` et `advise` : une boucle sur deux blocs de 32 octets, alignée (#33)
- [x] `advise` : séparer les champs chauds et froids d'une structure (#31)
- [x] `advise` : une copie `noalias` appelée après un test de chevauchement à l'exécution
  (*loop versioning*, #22)
- [x] `advise` : échange de deux boucles imbriquées qui parcourent une colonne (#21)
- [x] `advise` : fusion de deux boucles sur le même intervalle (#20)
- [x] `advise` : fission d'une boucle qui déborde des registres (#172) ; mesurée sans gain,
  le modèle des spills sur Gracemont à recaler (#188)
- [x] `advise` : un `while` élément par élément devient un `for` vectorisé (#16)
- [x] `advise` : un `prefetcht0` 8 à 64 tours en avance devant une lecture `a[idx[i]]` (#32)
- [x] Modèle mémoire : le harnais ne recopie plus un tampon que l'appel ne modifie pas, streamer
  limité à 32 pages, parcours de table en nombre limité, prefetch logiciel retiré tout de
  suite (#183)
- [ ] prédicteur simulé : il n'apprend pas des données rejouées d'un appel à l'autre ; le
  vrai, si (`clipped` : 13,2 simulés, 3,35 mesurés) (#160)
- [ ] `bench --method pmu` : le noyau ignore les `@data` (motif fixe, scalaires à 0) ; une
  réécriture qui dépend des données se mesure avec `--method tsc` (#161)
- [ ] `bench --method pmu` : une borne de boucle calculée à partir d'un paramètre
  (`end0 = n * c`, après LFTR) n'est pas reconnue (#162)
- [ ] modèle Gracemont : `div r64` par tour, 20 cycles mesurés (`tens` de `examples/advise.cl`),
  9 simulés (#163)
- [x] `bench` : une fonction nommée comme une variable locale du harnais (`f`, `p`) ne
  compilait pas ; le harnais l'appelle par un pointeur déclaré hors de `main`
- [x] simulateur : une fausse chaîne portée à travers un appel. L'interpréteur s'arrêtait à
  un appel fait avant la boucle (`var f: u64 = first(a)`), et la boucle était alors prise
  dans l'ordre de son code : le corps de l'appelée après le tour entier, une chaîne `imul` →
  `scale_of` → `imul` qui n'existe pas (6,00 simulé au lieu de 2,32). L'interpréteur suit
  maintenant les appels d'avant la boucle (`bench` mesure aussi ces fonctions), et sans
  exécution, une boucle en ligne droite passe dans chaque appelée là où elle est appelée
- [x] modèle Gracemont : une fenêtre de 32 octets chargée par cycle (une boucle à cheval sur
  deux fenêtres : 2,00 mesuré, 1,20 simulé avant), un bloc reste dans sa grappe ; écart
  médian sur 43 fonctions mesurées 18,9 % → 11,0 %
- [ ] modèle Gracemont : `falls_through` (1,99 simulé, 2,93 mesuré), `sum_checked` (3,00,
  3,60), `count_random` (10,7, 2,9), `xor_load` (1,62, 1,37)
- [x] `advise` : l'invariant, la réduction de force et la table de constantes écrits en règles
  (`advise.rules`, moteur `rules.py`), mêmes sorties qu'avant (#679)
- [x] Règles : motifs de chemin (`along`, `...`, `when`, `?`), `order`, `replace value` ; la
  lecture répétée écrite en règle (#679)
- [x] Règles : chemins à travers les branches d'un `if` et les boucles (graphe de flot,
  `cfg.py`) (#679)
- [x] Analyses en Datalog : `dataflow.py` et le point fixe d'`effects.py` écrits en règles
  (`datalog.py`), mêmes résultats (#680)
- [x] Datalog : les prédicats des règles de réécriture en requêtes (`datalog ... end` dans un
  fichier de règles, `ask`) ; l'invariance d'`advise.rules` (#680)
- [x] Datalog : la propagation des remises à zéro d'arène (`regions._resets`) ; `alias.py`,
  `intervals.py`, `owns.py` examinés : pas de point fixe ou hors du Datalog simple (#680)
- [ ] Datalog : une analyse de pointeurs (Andersen) pour les pointeurs locaux d'`alias.py`
- [x] `advise` : trois niveaux, sûre / hypothèse (confirmée par `--apply`) / explication (ce
  que le compilateur fait déjà : la division par une constante) (#10)
- [x] `advise`, infrastructure : alias (`alias.py` : non / peut / certain, par `noalias`, types
  d'éléments distincts, `@data(b = a)`, globales et tableaux locaux distincts) (#7)
- [x] Défauts en rafales : le coût ne dépend plus de la phase de la fenêtre mesurée ; prefetcher
  de page suivante sur Golden Cove
- [x] Gracemont : la structure de 16 octets mesurée plus lente venait de `lea r, [i*2]` (sans
  base : 8 octets) ; `lea r, [i + i]` : 4,37 → 3,63, plus rapide que 24 octets (3,84)
- [x] `weighted` sur 3 Mio simulé 6,76 sur Gracemont, mesuré 3,84 : la trace coupée était
  simulée à froid, depuis la DRAM ; ses tampons tiennent dans le L3 : 3,34 (2,32 sur Golden
  Cove, mesuré 2,65)
- [x] Gracemont : la structure de 16 octets simulée 6 % plus lente que celle de 24 (3,54 contre
  3,34), mesurée un peu plus rapide (3,77 contre 3,86, de 3,52 à 4,02 : le L2 du groupe de cœurs
  est partagé). Trois défauts. Gracemont continue lui aussi dans la page suivante (une somme
  sur 4 Mio coûte ce qu'elle coûte sur 512 Kio, 1,36 cycle). Une trace coupée réchauffait les
  caches avec sa seule partie simulée : les 2 Mio tenaient dans le L2 ; les données restent
  maintenant dans les niveaux qu'elles occupent (deux fois leur taille au moins). Sans rafales,
  le pipeline partait de la phase 0 de la fenêtre, au hasard : il part de celle dont l'attente
  est la plus proche de celle de l'exécution. Simulé 3,43 et 3,47
- [x] `return tail f(x)` : un appel terminal à soi-même devient une boucle, vers une autre
  fonction un `jmp` (x86-64 et aarch64) ; proposé par `advise`
- [x] `return tail` dans une boucle de la fonction (un saut vers son début), vers une fonction
  externe (PLT), dans une fonction sans résultat ; `advise` y compris `f(x)` puis `return`
- [x] `return tail` avec des arguments sur la pile (à la place des nôtres, copie parallèle)
- [x] Appels mutuels (`is_even` / `is_odd`) : deux défauts du modèle trouvés. L'échantillonnage
  se repliait (`n = 100000` : une itération sur 500, `i & 7` ne valait que 0 ou 4), et un
  `jmp`, `call` ou `ret` vers l'instruction suivante du code n'était pas compté comme pris
  (une boucle sans données : 1 saut pris par itération, même avec 78 appels). Version `tail`
  10,0 simulé pour 12,0 mesuré (8,0 avant) ; `run_switch` 6,59 pour 7,07 mesuré (5,31 avant)
- [x] Appels imbriqués : les « 3,2 cycles de plus » de Golden Cove venaient de l'autre
  hyperthread (mesures du simple au double). Golden Cove rejoue les appels depuis le LSD, 2
  sauts pris par cycle ; Gracemont paie la synchronisation du stack engine après chaque
  `sub rsp` / `add rsp` qui suit un `call` ou un `ret` (4 cycles par niveau)
- [ ] Golden Cove, LSD avec appels : trois demi-cycles sur 22 mesures (profondeur 1 avec 1, 2
  ou 7 `nop` de plus : la machine arrondit au cycle entier, le modèle alterne)
- [x] aarch64 : une fonction feuille (ou dont le seul appel est terminal) garde ses variables
  dans les registres d'arguments, sans sauvegarde
- [x] `profile` : compter les itérations (sauts en arrière échantillonnés, mode précis)
- [x] `profile` : simuler sur les entrées réelles du programme (gdb au premier appel)
- [x] `profile` : simuler la boucle la plus chaude pendant le programme (trois instantanés gdb), pas à son début
- [x] Réductions déclaratives (`s = sum(i in 0..n, unroll = U) ...`) : la boucle est générée
- [x] Pointeurs typés (`ptr<f32>`, `a[i]`), scalaires `f32`/`f64`, `hsum`, reste de boucle visible
- [x] Réductions `max`, `min` (`hmax`, `hmin`, `splat`) ; coût par élément des boucles générées
- [x] Opérations élément par élément (`for i in 0..n { c[i] = a[i] * b[i] }`)
- [x] Réduction `count(cond)` : masques, deux méthodes (`via = lanes | popcnt`) comparées
- [x] `@expect` étendu : `bottleneck == ports|frontend|dependances|memoire|branchements`,
  `cycles_per_element` (boucles générées), `spills_per_iter`, `footprint_kib`
- [x] Aliasing 4K détecté sur les adresses de `@data` (`x.offset`, `aliasing_4k_per_iter`)
- [x] Bande passante : lignes modifiées réécrites au niveau inférieur, L2→L1 de Golden Cove mesuré
- [x] Pénalité d'aliasing 4K : mesurée (Golden Cove, N2 dans la CI), invisible, donc pas ajoutée
- [x] Lignes coupées (uop de load en plus), `align N` sur les pointeurs, banc placé comme la simulation
- [x] Contrats par type de cœur (`@expect(gracemont: ...)`), `sim --uarch all`
- [x] Micro-noyau GEMM bloqué en registres (`acc#r#q`, `splat(a[r])`, pointeurs typés en éléments)
- [x] Simulation des boucles imbriquées (boucle interne aplatie, caches sur toute la traversée)
- [x] GEMM complet : boucles de blocs et empaquetage autour du micro-noyau
- [x] GEMM : blocs en profondeur (KC < k), bords (m quelconque, n multiple de 8)
- [x] Arguments entiers au-delà du 6e passés par la pile (System V)
- [x] Fonctions typées : `-> type`, `return`, appels `y = f(a, n)`, ret et vzeroupper implicites
- [x] Allocation par durée de vie (registres réutilisés entre variables qui ne coexistent pas)
- [x] Contrôle de flux : `while`, `for` à l'exécution, `break`, `continue`, `else if`, `&&`, `||`
- [x] Types : entiers 8/16/32 bits, `bool`, conversions, `/` et `%` (diviseur non pipeliné modélisé)
- [x] Données : tableaux locaux, globales et constantes (.rodata/.data/.bss), chaînes
- [x] `struct` (disposition C, champs par pointeur, pas non puissance de 2 via lea / imul)
- [x] Simulation : dépendance store → load à une adresse calculée (histogramme), transfert bloqué
- [x] Programmes autonomes : `extern fn` (libc, variadiques), `cpu-lang build` → exécutable avec `main`, `.loc`
- [x] Littéraux flottants (constantes .rodata, vecteur entier) et chaînes dans les expressions
- [x] Mémoire : octets utiles par ligne, `cpu-lang layout`, contrats de `struct`, `align` des globales
- [x] TLB de données (DTLB, STLB, parcours de table), pages de 2 Mio (`@data(page_kib = 2048)`)
- [x] Plusieurs cœurs sur une même boucle (`@data(threads = N, x.stride = k)`) : cohérence, faux partage
- [ ] Coût du faux partage sur les stores (store buffer, fusion) : à modéliser et calibrer
- [x] Allocation appel par appel ; arguments en copie parallèle ; résultat dans rax / xmm0
- [x] Plusieurs résultats (`-> (u64, u64)` dans rax:rdx, xmm0:xmm1), reçus en copie parallèle
- [x] Structs imbriquées par valeur (champs aplatis, disposition C, cycles refusés)
- [x] Instructions de bits (BMI1/2, rotations, balayages) et d'octets vectoriels, mesurées et interprétées
- [x] `ptr<ptr<T>>`, tableaux de pointeurs, `main(argc, argv)`
- [x] `mulhi(a, b)` : produit 128 bits (`mul`), division par une constante sans `div`
- [x] `x / d`, `x % d` par une constante non signée : multiplication par l'inverse, faite par le compilateur
- [x] Débordement explicite : `r, o = add_overflow(a, b)` (et `sub`, `mul`), flags lus (x86, aarch64)
- [x] `@overflow(check)` / `overflow(check) { }` : arrêt au débordement (`jo` / `jc` → `ud2`), coût
  mesuré ; macro-fusion selon la table d'Intel (`add` + `jo` ne fusionne pas)
- [x] `--overflow-check` : le fichier entier vérifié, pour comparer les deux modes ; produits
  non signés vérifiés (borne, produit 64 bits, `mul` / `umulh` + `cbnz`)
- [x] Opérations atomiques (`atomic_add`, `cas`, `fence`) : `lock` / LSE, leur coût sur un cœur
  (sérialisées, mesurées), une borne « atomiques »
- [x] Contention entre cœurs : une ligne disputée par des atomiques (N × (opération +
  transfert)), `contended_per_iter`, `bench` sur N cœurs à la fois (`@data(threads = N)`)
- [x] Contrats à plusieurs cœurs : `races_per_iter` (course de données : un store simple sur des
  octets d'un autre cœur), `atomics_per_iter`, `@expect(own_lines)` vérifié à la compilation
- [x] Ordre mémoire : `atomic_load` / `atomic_store`, un ordre sur chaque atomique (`relaxed`,
  `acquire`, `release`, `seq_cst`) ; x86 `mov` / `lock xchg`, aarch64 `ldar` / `ldapr` / `stlr`
  / `ldadd{a,l}` / `cas{a,l}` ; `@expect(publishes(data before flag))` selon la cible
- [ ] Le coût de l'ordre sur le N2 (`stlr`, `ldar`, `ldadd` contre `ldaddal`) : à mesurer par la CI
- [x] Échecs d'un `cas` disputé : la ligne vient deux fois (load puis cas), 1 + p × (N−1) essais,
  ajustés sur la mesure (P, E, N2)
- [x] Verrous : `lock(m[i]) { }` (test and test-and-set, `pause()` / `yield`), contrats `held` et
  `lock_shared_lines`, le troupeau à la libération (ajusté sur la mesure, P et E)
- [ ] Le troupeau sur le N2, la donnée sur la ligne du verrou, la paire de lignes d'Intel : non simulés
- [x] Ce que les cœurs partagent : capacité du L3 (et du L2 d'une grappe d'E-cores), liens DRAM → L3
  et L3 → grappe (borne `bus`, débits mesurés), contrat `scaling`
- [x] SMT : `@data(threads = 2, smt = 2)`, ports, front-end et caches partagés, pas de transfert
  de ligne ; le banc épingle les deux hyperthreads d'un cœur
- [ ] Un cœur seul sur 8 Mio (sous-estimé de moitié), le débit des liens du N2, plusieurs cœurs à
  deux threads
- [x] `std.io`, `std.file` sans libc : `print`, `Writer`, `Reader`, fichiers entiers par `mmap`, mesurés contre la glibc (#287)
- [x] Pointeurs de fonction (`fn(...) -> T`, `&f`, appels indirects, tables de fonctions)
- [x] Structs passées et renvoyées par valeur (par adresse, copie seulement si l'appelé écrit, `ret_out`)
- [x] `std.str` : chaînes (adresse + longueur), hachage, comparaison, analyse, concaténation dans une arène
- [x] `size_of` / `align_of` ; `std.arena` (allocation par incrément visible du simulateur)
- [x] `std.array` : `Vec<T>`, tableau qui grandit sur un tas explicite, mesuré contre `std::vector` (#281)
- [x] `std.map` : `Map<K, V>`, table de hachage à groupes SIMD, mesurée contre `std::unordered_map` (#282)
- [x] `std.deque`, `std.queue`, `std.bitset` : file à deux bouts, file de priorité, ensemble de bits (#283)
- [x] `std.num` : entiers en texte et retour, mesurés contre `std::to_chars` (#286)
- [x] `std.float` : un `f64` lu dans un texte, exact, et écrit au plus court, mesuré contre `std::from_chars`, `std::to_chars`, `strtod` et `printf` (#286)
- [x] `std.string` : `String` sur le tas et `SmallString` en place, mesurées contre `std::string` (#291)
- [x] `std.hash` : wyhash pour les octets, mélange des entiers, qualité testée (#284)
- [x] `std.rand` : xoshiro256** et PCG64, sorties de référence, intervalle sans biais, mesurés contre C (#290)
- [x] `std.pool` : libération individuelle par liste libre, au-dessus de l'arène (sur le tas de `std.alloc` depuis #273)
- [x] gdb : variables et paramètres (DWARF tiré de l'allocation, plages de validité), structures, fichiers importés
- [x] Simulation des appels indirects (`call rax`) : adresses des fonctions, stores suivis
- [x] Littéraux de caractères (`'a'`, `'\n'`, `'\x1b'`), partout où un entier est accepté
- [x] Erreur de syntaxe sur un mot réservé : le mot est nommé (`'word' est un mot réservé`)
- [x] Expressions constantes dans les `const` / `global` (pliées), listes sur plusieurs lignes
- [x] Variables en mémoire (spill) utilisables comme base ou indice d'adresse, en lecture et en écriture
- [x] `bench --method tsc` : appel entier avec ses `@data`, sans droits PMU, P-core et E-core
- [x] CI (lint, mypy, tests avec exécutables, fuzz, démo) ; release sur tag `v*` (wheel, sdist)
- [x] Décalages par une variable (`shlx`, `shrx`, `sarx`), nombre de bits modulo 64
- [x] Exemple : machine à registres complète (assembleur texte, bytecode 64 bits, dispatch threadé)
- [x] `goto (op) [étiquettes]` / `labels H = [...]` : saut indirect calculé (code threadé écrit à la main)
- [x] VM à bytecode d'exemple ; `@threaded` (dispatch recopié par bras) ; `@data(p = GLOBALE)`
- [x] Accès chaînés `p[i].next[j].x` (chargements dépendants visibles) et adresses `&x`, `&p[i].f`
- [x] `enum` (match exhaustif) et unions étiquetées (disposition, variante lue vérifiée par bras)
- [x] Temporaires choisis selon la vivacité (registre d'une variable morte, paramètres sortis de leur registre ABI)
- [x] Appels imbriqués et divisions entières dans les expressions (calculés d'abord, dans l'ordre)
- [x] `syscall(n, ...)` : appel système Linux dans les registres du noyau, x86-64 et aarch64 (#272)
- [x] `std.sys` (appels système par cible) et `@entry` (le point d'entrée sans libc) (#272)
- [x] Liaison sans libc automatique quand aucun `extern fn` (`_start` ajouté en cpu-lang), `examples/cat.cl` (#272)
- [x] `std.alloc` : allocateur sur `mmap`, tas explicite plafonné, `alloc` → `Option`, `dealloc` avec la taille (#273)
- [x] `std.arena`, `std.pool` génériques sur le tas de `std.alloc`, l'échec rendu ; `std.str` suit (#273)
- [x] La std contre C : `bench --against` (gcc -O2 et -O3 -ffast-math), contrat `@expect(vs_c <= r)`, `docs/std-contre-c.md` (#274)
- [x] Contrat du chemin rapide de `std.alloc` sur les trois cœurs, banc contre glibc et jemalloc (`examples/alloc_vs_malloc.c`) (#273)
- [x] Indices calculés (`a[idx[i]]`, `d[v[0].len]`) et appels rangés dans un champ ou un élément :
  d'abord dans leur variable, montrée par l'assembleur
- [x] `match` : table de sauts (relative, comme gcc) ou comparaisons ; saut indirect prédit (ITTAGE simplifié)
- [x] Recherche vectorisée (`@vectorize while`) : vcmpps / vpcmpeqd + vmovmskps + tzcnt ;
  octets : vpcmpeqb + vpmovmskb, 32 par test (`str_find`) ; deux tableaux, `a[i] == b[i]` (`str_eq`)
- [x] Structs : copie annotée (`@copy`), variable locale `var it: Item` dans le cadre ; pas de
  passage par valeur (erreur avec son coût)
- [x] Modules (`import`)
- [x] Bibliothèque standard : std.reduce, std.vec (avec contrats P/E), std.mem, std.libc et std.io (libc)
- [x] Blocs de test (`test "nom" { assert(...) }`), exécutés sur la machine par `cpu-lang test`
- [x] Une entrée manuelle qui occupe son port plusieurs cycles (`busy`, le diviseur) passe avant
  la mesure uops.info : les tables complètes (conversions, divisions mesurées) sont réimportées
- [x] Comparaisons flottantes conformes à C sur NaN ; `assert` sur une expression (`assert(f(x) == 3)`)
- [x] Suivre les valeurs flottantes et vectorielles dans l'interpréteur (vucomiss, vcmpps + vmovmskps)
- [x] Conversion entre types de pointeurs (`ptr<f32>(p)`), allocations typées alignées (`alloc_f32`)
- [x] Écrire une expression dans un élément flottant (`a[i] = f32(i) * x`, `d[i] = 0.5`)
- [x] `alloc_*` ne rend jamais NULL (abort avec message), taille contrôlée
- [x] Fonctions qui ne reviennent pas (`extern fn abort() -> noreturn`) : rien à garder à travers elles
- [ ] GEMM : n quelconque (stores masqués `vmaskmovps`), plusieurs cœurs
- [x] Spill visible quand les registres manquent (zone rouge, transfert store→load)
- [x] Spill avec cadre de pile (fonctions qui appellent), choix des variables à évincer selon l'usage
- [x] Registres callee-saved (push/pop visibles) avant la pile pour les variables utilisées en boucle
- [x] `@expect(in_register(...))` : une variable en registre dans toute la fonction, vérifié à la
  compilation (x86 et aarch64), avec l'emplacement et la raison quand ce n'est pas le cas
- [x] `@hot(...)` : jamais évincées, registres préservés d'abord, vérifié ; un appel externe sur
  un chemin jamais pris n'empêche plus la simulation (elle s'arrête seulement s'il est exécuté)
- [x] `@cold` sur un `if` : bloc après la fonction, poids divisés par 64, sauvegardes autour de
  ses seuls appels (x86) ; le simulateur suit le bloc et revient
- [x] aarch64 : les registres préservés vont aux variables les plus utilisées quand ils ne
  suffisent pas (avant : les premières déclarées)
- [ ] Un saut pris de plus par tour (sauter par-dessus un bloc) : coûteux au simulateur, pas
  mesuré sur la machine
- [x] `@expect(dispatch_instrs <= N)` : le chemin d'un gestionnaire au suivant, lu dans le code
- [x] Dispatch : supprimer la borne quand l'opcode tient dans la table (`goto (ins & 255)` :
  256 entrées, ni `cmp` ni `ja`)
- [x] Dispatch : une table d'adresses partagée, sa base dans une variable
  (`labels H = [...] else d` : `jmp [H + op*8]`). Mesuré sur luavm : rien de gagné, le
  registre de `H` coûte plus que les 3 instructions qu'il économise
- [x] Un sous-ensemble de Lua (`examples/lua/`), sa VM threadée (`examples/luavm.cl`) et le
  script de comparaison (`examples/lua/bench.py`)
- [x] La comparaison avec `luajit -joff` : `fib` 0,72×, `loop` 1,17×, `sieve` 1,00× (P-core) au départ ; 0,44×, 0,78×, 0,80× ensuite
- [x] Extraire un champ de bits sans copie (`movzx`, `movzx r32, ah`, `rorx` ; `ubfx` sur
  aarch64) : `loop` passe de 1,17× à 0,98× contre `luajit -joff`
- [x] Tranches `slice<T>` : paire (pointeur, longueur) en deux registres, `a[lo..hi]`, chaînes,
  résultat en `rax:rdx`, `extern fn` à l'ABI C (#67)
- [x] Page protégée après chaque tranche dans `cpu-lang test` (`--no-guard`), tampons de
  `a.len` éléments dans la simulation (#68)
- [x] `@bounds(check)`, `bounds(check|off) { }` : `cmp` + `jae` vers `ud2` / `brk`, le site,
  l'indice et la longueur sous `cpu-lang test`, `checks_per_iter` (#69)
- [x] Retrait des vérifications prouvées (R1, R2 hissée avant la boucle, R3), rapport par
  accès (#70)
- [x] `std.str` en `slice<u8>`, les appels (adresse, longueur) gardés, même assembleur (#71)
- [x] Itérateurs `for x in a`, `zip` (longueurs égales), `zip_shortest`, `enumerate`,
  `&o` pour écrire, dépliés en boucles sur un indice, sans vérification par tour (#72)
- [x] `min` / `max` entiers sans branchement : `cmp` + `cmov` (x86), `csel` (aarch64)
- [x] Filtres `sum(x in a if x > 0) x`, `count(... if ...)` en masques, sans branchement (#73)
- [x] `find` / `any` / `all` dépliés en `@vectorize while`, `fold` dans l'ordre (#74) ;
  `str_find` en une ligne, même code
- [x] `chunks<k>` (reste masqué, scalaire ou aucun), `rev` (avec `find` depuis la fin), `compact`
  sans branchement sur des entiers, et par table de permutations AVX2 sur des f32 (#75)

## Licence

MIT : voir [LICENSE](../LICENSE).
