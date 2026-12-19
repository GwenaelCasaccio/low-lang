# Coroutines sans pile : conception (#65)

Le ticket demande la conception avant le code. Voici ce qui est décidé (2026-12-14) :

- des **générateurs seuls** : `yield`, sans `async`, `await` ni ordonnanceur ;
- une frame **chez l'appelant**, de taille connue à la compilation, jamais sur le tas ;
- deux façons de consommer un générateur : **`for (x in g)`, fusionné** sans frame, et
  **`next(&g)`**, qui rend un `Option<T>` et passe par une machine à états ;
- la frame ne range que les **variables vivantes à travers un `yield`** (et les paramètres
  que le début du corps lit).

Le piège nommé par le ticket est un `async` avec un runtime caché. Ici, aucun code ne tourne
sans être écrit à l'endroit où il tourne. Une coroutine reprend seulement quand son appelant
l'appelle. Elle s'arrête seulement à un `yield` écrit. Sa mémoire est une struct que l'appelant
déclare et que `layout` montre.

## Écrire un générateur

```
gen fn range(a: u64, b: u64) -> u64 {
    var i: u64 = a
    while (i < b) {
        yield i
        i += 1
    }
}
```

- `gen fn` déclare un générateur. `-> u64` est le type de chaque valeur rendue par `yield`. Il
  ne peut pas y avoir de `return valeur` : un `return` seul, ou la fin du corps, termine le
  générateur.
- Le type rendu est un scalaire qui tient en registre (entier, flottant, pointeur, enum,
  booléen). C'est la même limite que pour `Option<T>` (#62), que `next` rend. Une struct est
  refusée ; on rend un pointeur vers elle.
- **Sans pile** : seul le corps du générateur se suspend. Un `yield` ne s'écrit pas dans une
  fonction appelée par le générateur, ni dans une closure. Un générateur n'est pas récursif.
- Les paramètres `comptime` marchent comme ailleurs (#57) : `gen fn iota(comptime T: type,
  n: T) -> T` donne une instance par type.

## Consommer un générateur, première façon : `for`, fusionné

```
var s: u64 = 0
for (x in range(0, n)) {
    s += x
}
```

Le corps du générateur est copié dans la boucle, comme une closure (#59). Chaque `yield e`
devient `x = e`, suivi du corps de la boucle :

- `continue` saute juste après le `yield` ;
- `break` sort du générateur entier ;
- `return` sort de la fonction qui contient la boucle.

Il n'y a ni frame, ni état, ni appel : l'assembleur est celui d'une boucle `while` écrite à la
main, et le simulateur, `advise` et `report` le voient comme tel. L'assembleur le dit
(`# for (x in range(0, n)) : fusionné, aucune frame`).

Deux règles rendent la copie identique au code écrit à la main, instruction pour instruction
(testé) :

- quand `yield` rend une variable du générateur et que la boucle ne modifie pas `x`, `x` est
  cette variable, sans copie ;
- un paramètre jamais modifié, appelé avec une constante (`above(a, n, 500)`), devient cette
  constante (`cmp v, 500`, pas un registre).

**Coût visible.** Le corps de la boucle est copié une fois par `yield` du générateur. Un
générateur à trois `yield` triple le corps. L'assembleur le dit (`corps copié 3 fois`), et
au-delà de quatre copies il rappelle que `next(&g)` garde un seul corps.

## Consommer un générateur, seconde façon : `next`, avec une frame

Quand on reprend un générateur plus tard (deux générateurs entrelacés, un générateur gardé
dans une struct ou rangé dans une globale), on garde sa frame :

```
import std.option

var g: range.frame = range(0, n)  // ne lance rien : range les paramètres lus au début, état 0
var h: range.frame = range(5, m)
var x: Option<u64> = next(&g)
while (x.tag == Option.Some) {
    ... x.Some ...
    x = next(&g)
}
```

- **Créer** une frame, `range(0, n)`, n'exécute pas le corps : `g.state = 0`, puis un
  rangement par paramètre que le début du corps lit. C'est une struct, posée dans la pile de
  l'appelant. `g = range(0, m)` la recrée : le générateur repart du début.
- **`next(&g)`** reprend le générateur. Il rend `Option.Some(v)` au prochain `yield`, et
  `Option.None` à la fin, puis à chaque appel suivant. Le résultat revient en deux registres,
  comme tout `Option` (#62), et se lit avec `?`, `match (x.tag)` ou `x.tag == Option.Some`.
  Le programme importe `std.option` et écrit `Option<u64>` quelque part : sans cela, l'erreur
  le dit.
- `next` emprunte la frame avec `mut` (#63) : `&g` doit être un emprunt exclusif prouvé.
  Une fonction qui reçoit une frame la déclare `g: mut ptr<range.frame>` et appelle `next(g)`.
  Une frame suspendue ne se copie pas : la copier dupliquerait le générateur en silence.
  Écrire `var h: range.frame = g` est une erreur.

### La machine à états

`next(&g)` appelle une fonction émise, `range__next(gen.frame: mut ptr<range.frame>) ->
Option<u64>`, construite comme du source et compilée comme toute fonction :

1. Elle commence par `goto (gen.frame[0].state) [range.debut, range.reprise1, ...]` : la table
   de sauts du `goto` qui existe déjà (un saut indirect). Un état au-delà de la table, celui
   d'un générateur fini, tombe sur `return Option.None`.
2. Au début, elle recharge les paramètres que le corps lit. Pour chaque `yield e`, elle range
   dans la frame les variables vivantes après lui (sauf un paramètre que le corps ne modifie
   jamais : il est déjà dans la frame), écrit l'état k, et rend `Option.Some(e)`.
3. Juste après, l'étiquette `range.repriseK` recharge ces variables. Le `goto` y saute, même
   au milieu d'une boucle : l'IR n'a que des étiquettes et des sauts, une boucle y est un saut
   en arrière comme un autre.
4. Un `return`, ou la fin du corps, écrit l'état « fini » et rend `Option.None`.

L'assembleur l'annonce et nomme chaque point de reprise :

```
range__next:
    # générateur range : machine à états, 1 point(s) de reprise ; range.frame.state : 0 début · 1 après le yield l.6 · 2 fini
    # gen.frame : noalias, déduit de mut (emprunt exclusif, vérifié à chaque appel)
    ...
.Lrange__next_range.reprise1:
    mov rcx, [rdi + 8]       # b
    mov rdx, [rdi + 16]      # i
```

Il n'a pas fallu construire la machine à états dans l'IR, comme prévu au départ : le langage a
déjà des étiquettes, `jmp` et `goto (e) [...]`. x86-64, aarch64, le simulateur et `advise`
voient une fonction ordinaire.

## La frame : seulement ce qui traverse un `yield`

Une variable est rangée dans la frame si elle est vivante juste après au moins un `yield`, ou
si le début du corps la lit. Le corps ne commence qu'au premier `next` : les paramètres qu'il
lit attendent donc dans la frame. Le calcul est une analyse de vivacité sur le corps du
générateur, instruction par instruction, à travers les boucles, `break`, `continue` et les
sauts d'une fusion intérieure. Les autres variables restent en registres et ne coûtent rien.
`layout` montre la frame comme une struct, avec la raison de chaque champ :

```
struct range.frame · 32 o · alignement 8 · frame du générateur range (ligne 3) · bourrage 7 o
   décalage   champ   type   octets   pourquoi dans la frame
          0   a       u64         8   paramètre, lu au début
          8   b       u64         8   paramètre, lu au début ; vivante au yield l.6
         16   i       u64         8   vivante au yield l.6
         24   state   u8          1   0 début · 1 après le yield l.6 · 2 fini
```

Une variable morte à chaque `yield` n'y est pas, et le titre le dit (`hors de la frame : t`).
Les champs sont rangés du plus grand au plus petit, les paramètres d'abord, l'état à la fin.
`a` et `i` ne vivent jamais en même temps et pourraient partager une place : ce n'est pas
fait. Une variable dont on prend l'adresse (`&x`) et qui traverse un `yield` est refusée : son
adresse ne survivrait pas à la reprise. Un tableau de taille fixe qui traverse un `yield` est un
champ de la frame (#362), après l'état : il est lu et écrit sur place, jamais copié, et son adresse
tient d'un `next` à l'autre. Une tranche est refusée.

## Ce qui est refusé

| cas | message |
|---|---|
| `yield` hors d'un `gen fn` | `yield 1 : seulement dans le corps d'un gen fn (sans pile), pas dans f` |
| `gen fn` sans type rendu | `écris le type de ce que rend yield, -> u64` |
| `return v` dans un générateur | `un générateur rend ses valeurs par yield ; return seul le termine` |
| type rendu qui ne tient pas en registre | `yield rend une valeur en registre ; rends un pointeur` |
| générateur qui se parcourt lui-même | `g se fusionne dans lui-même ; un générateur n'est pas récursif` |
| générateur appelé comme une fonction | `range est un générateur ; il se parcourt, for (x in range(0, n))` |
| `for (x in f(...))`, `f` pas un générateur | `f n'est pas un générateur (gen fn)` |
| copier une frame | `une frame de générateur ne se copie pas` |
| `next(n)` sur autre chose qu'une frame | `next prend l'adresse d'une frame de générateur, next(&g)` |
| `next` sans `std.option` | `next(&g) rend un Option<u64> ; import std.option` |
| `&x` sur une variable qui traverse un `yield` | `&x, mais x traverse un yield : son adresse ne survit pas à la reprise` |
| une variable nommée `state` dans un générateur repris par `next` | `'state' nomme le champ d'état de la frame` |

## Étapes de l'implémentation

Les cinq étapes sont faites, et l'assembleur des exemples existants est resté inchangé à
chacune :

1. **Syntaxe.** `gen fn`, `yield e`, `for (x in g(...))`, `T.frame` et `next(&g)`.
2. **Fusion.** `for (x in range(...))` copie le corps, de source à source (generators.py).
3. **Frame.** La vivacité aux `yield`, et la struct `range.frame` montrée par `layout`.
4. **Machine à états.** `range__next`, et `next(&g)` en appel ordinaire avec l'emprunt `mut`.
5. **Exemple.** `examples/generators.cl` : `total` fusionné coûte ce que coûte
   `total_by_hand` sur Golden Cove et Gracemont (`@same_as`, écart 0) ; `merge` entrelace deux
   générateurs par `next`.

## Laissé de côté

- La reprise avec une valeur envoyée (`resume(g, v)`) : écartée, choix 1. `async fn`, `await`
  et un ordonnanceur (`std.task`) sont venus avec #206, sur la même machine à états (README).
- Une frame sur le tas, ou passée comme tampon brut : écartée, choix 2.
- Un `yield` de struct par valeur. Il attendra que `Option<T>` accepte autre chose qu'un
  scalaire (#62).
- Une frame dans une frame : un générateur repris par `next` qui en reprend un autre par
  `next`. La fusion d'un générateur dans un autre marche, y compris dans un générateur repris
  par `next`.
- `@expect(size <= 16)` sur la frame : la frame se voit dans `layout`, mais aucun contrat ne
  s'y écrit encore.
- Une frame en globale ou dans un champ de struct : la création ne vise qu'une variable locale.
