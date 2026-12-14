# Coroutines sans pile : conception (#65)

Le ticket demande la conception avant le code. Voici ce qui est décidé (2026-12-14) :

- des **générateurs seuls** : `yield`, sans `async`, `await` ni ordonnanceur ;
- une frame **chez l'appelant**, de taille connue à la compilation, jamais sur le tas ;
- deux façons de consommer un générateur : **`for (x in g)`, fusionné** sans frame, et
  **`next(&g)`**, qui rend un `Option<T>` et passe par une machine à états ;
- la frame ne range que les **variables vivantes à travers un `yield`**.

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
(`# for x in range(0, n) : fusionné, aucune frame`).

**Coût visible.** Le corps de la boucle est copié une fois par `yield` du générateur. Un
générateur à trois `yield` triple le corps. L'assembleur le dit (`corps copié 3 fois`), et
au-delà d'une limite c'est un avertissement qui propose `next`.

## Consommer un générateur, seconde façon : `next`, avec une frame

Quand on reprend un générateur plus tard (deux générateurs entrelacés, un générateur gardé
dans une struct ou rangé dans une globale), on garde sa frame :

```
var g: range.frame = range(0, n)  // ne lance rien : range les paramètres utiles, état 0
var h: range.frame = range(5, m)
while (true) {
    var x: Option<u64> = next(&g)
    match (x) { ... }
}
```

- **Créer** une frame, `range(0, n)`, n'exécute pas le corps : l'appel range les paramètres
  et met l'état à 0. C'est une struct, et elle se pose où une struct se pose : la pile, une
  globale, un champ.
- **`next(&g)`** reprend le générateur. Il rend `Option.Some(v)` au prochain `yield`, et
  `Option.None` à la fin, puis à chaque appel suivant. Le résultat revient en deux registres,
  comme tout `Option` (#62), et se lit avec `?` ou `match`.
- `next` emprunte la frame avec `mut` (#63) : `&g` doit être un emprunt exclusif prouvé.
  Une frame suspendue ne se copie pas : la copier dupliquerait le générateur en silence.
  Écrire `var h: range.frame = g` est une erreur.

### La machine à états

`next(&g)` appelle une fonction émise, `range__next(f: mut ptr<range.frame>) -> Option<u64>`.

1. Elle commence par aiguiller sur `f[0].state` : 0 pour le début, k pour la reprise après le
   k-ième `yield`, et une valeur finale pour un générateur fini. L'aiguillage est une suite de
   comparaisons, ou une table de sauts au-delà de quatre états (`JumpTable`, déjà là pour
   `match`). Son profil de branchement par défaut favorise l'état le plus fréquent, la reprise
   dans la boucle ; `@branch` le change.
2. Pour chaque `yield e`, elle range les variables vivantes dans la frame, écrit l'état k, et
   rend `Some(e)`.
3. Pour chaque reprise k, elle recharge ces variables et saute juste après le `yield`, même au
   milieu d'une boucle.

L'assembleur nomme chaque point de reprise :

```
range__next:
    # générateur range : 2 états de reprise, frame de 24 o (layout range.frame)
    ...
.Lrange_resume1:   # reprise 1 : après le yield de la ligne 4 ; recharge i, b
```

**Où se fait la traduction.** Le saut au milieu d'une boucle ne s'écrit pas en source :
le langage n'a pas de `goto`. La machine à états se construit donc au niveau de l'IR (sema),
avec les étiquettes (`IrLabel`) et les sauts qui existent déjà. Ensuite, x86-64, aarch64, le
simulateur et `advise` ne voient qu'une fonction ordinaire. C'est la partie la plus risquée
de l'implémentation.

## La frame : seulement ce qui traverse un `yield`

Une variable est rangée dans la frame si elle est vivante juste après au moins un `yield`.
Le calcul est une analyse de vivacité sur le corps du générateur, et un paramètre est une
variable comme une autre. Les autres variables restent en registres et ne coûtent rien.
`layout` montre la frame comme une struct :

```
range.frame : 24 o, alignée sur 8 (générateur range, ligne 1)
   0  state  u8    0 début · 1 après le yield l.4 · 2 fini
      (7 o de bourrage)
   8  i      u64   vivante au yield l.4
  16  b      u64   paramètre, vivant au yield l.4
  a : paramètre, mort avant le premier yield, pas dans la frame
```

Les champs sont ordonnés pour limiter le bourrage, comme dans une struct. `@expect(size <= 16)`
s'écrit au-dessus du `gen fn` et se vérifie sur la frame, comme sur une struct. Une variable
dont on prend l'adresse (`&x`) et qui traverse un `yield` est refusée : son adresse pointerait
dans une frame qui peut être ailleurs à la reprise suivante.

## Ce qui est refusé

| cas | message |
|---|---|
| `yield` hors d'un `gen fn`, dans une closure ou dans une fonction appelée | `yield : seulement dans le corps d'un gen fn (sans pile)` |
| `return v` dans un générateur | `un générateur rend ses valeurs par yield ; return seul le termine` |
| type rendu qui ne tient pas en registre | même message que `Option<T>` (#62) |
| générateur récursif | `range s'appelle : un générateur sans pile n'a qu'une frame` |
| copier une frame suspendue | `g est une frame de générateur : elle ne se copie pas ; passe &g` |
| `&x` sur une variable vivante à travers un `yield` | `x traverse le yield l.4 : son adresse ne survit pas à la reprise` |
| `for (x in g)` sur une frame déjà créée | `for fusionne un appel de générateur ; pour une frame, appelle next(&g)` |

## Étapes de l'implémentation

Une étape par commit, et l'assembleur des exemples reste inchangé à chaque étape.

1. **Syntaxe.** `gen fn`, `yield e`, `for (x in g(...))`, `T.frame` et `next(&g)`, avec les
   erreurs du tableau ci-dessus qui ne dépendent pas de la vivacité.
2. **Fusion.** `for (x in range(...))` copie le corps, un passage de source à source comme
   `inline` ; il gère `break`, `continue`, `return` et l'annonce dans l'assembleur. C'est le cas
   le plus courant, et il suffit seul pour un premier exemple.
3. **Frame.** La vivacité aux `yield` et la struct `range.frame` montrée par `layout`, avec
   `@expect`. La création `range(0, n)` remplit la frame.
4. **Machine à états.** `range__next` construite dans l'IR : aiguillage, rangements,
   recharges et sauts de reprise, avec les commentaires dans l'assembleur. Puis `next(&g)` en
   appel ordinaire, avec l'emprunt `mut` de #63.
5. **Exemple et documentation.** `examples/generators.cl` montre une fusion et deux
   générateurs entrelacés par `next`, mesurés par `report` et `bench`. Le README reçoit sa
   section et sa ligne de liste.

## Laissé de côté

- `async` et `await`, un ordonnanceur, et la reprise avec une valeur envoyée
  (`resume(g, v)`) : écartés, choix 1.
- Une frame sur le tas, ou passée comme tampon brut : écartée, choix 2.
- Un `yield` de struct par valeur. Il attendra que `Option<T>` accepte autre chose qu'un
  scalaire (#62).
- La fusion d'un générateur dans un autre (`for (x in g)` dans un `gen fn`) : à l'étape 2,
  elle marche si le générateur intérieur est fusionné ; le cas d'une frame dans une frame
  attend un besoin réel.
