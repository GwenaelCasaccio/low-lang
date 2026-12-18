# std.json contre simdjson

Le parseur JSON de la bibliothèque standard (`std.json`, épique #156) mesuré contre simdjson, sur son
propre corpus. Le tableau entier se refait par `bench/json/run.sh` (#434) :

- **simdjson 5.4.1** : l'amalgame (`simdjson.h`, `simdjson.cpp`) de sa version publiée, compilé par
  `g++ -O3 -std=c++17 -march=native` ; son choix d'implémentation à l'exécution : `haswell` (AVX2) sur
  Alder Lake, `arm64` (NEON) sur Neoverse N2 ;
- **le corpus** : les 16 fichiers de `simdjson-data/jsonexamples`, commit `4197c425` ; le script
  vérifie leurs sommes SHA-256 (`bench/json/sha256.txt`) ;
- **cpu-lang** : `bench/json/schema.cl` compilé pour la cible de la machine, avec les fonctions de
  `std.json` qu'il appelle ; `bench/json/harness.cc` relie les deux.

Chaque mesure vérifie d'abord que les deux côtés lisent la même chose : mêmes positions à l'étage 1,
même bande au mot près pour le document entier, mêmes valeurs (un résumé de tout ce qui est lu) pour
le schéma ; sinon la ligne porte « DIFFÉRENT ». Le temps est le meilleur de plusieurs passes (5 à 300
selon la taille), en cycles et instructions utilisateur sur un cœur épinglé (`perf_event_open`, le
PMU de la sorte de cœur) ; sans compteurs (runners de GitHub), en nanosecondes. Unités : par 64
octets de texte. Le rapport est cpu-lang / simdjson : sous 1, cpu-lang va plus vite.

Les quatre mesures :

- **étage 1** : `json_index` contre `stage1` de simdjson : positions des signes et des débuts de
  valeurs, UTF-8 vérifié ;
- **document entier** : `json_index` puis `json_build` (la bande au format de simdjson) contre
  `dom::parser::parse` ;
- **schéma** (#433) : `tweets` (les champs du banc `partial_tweets` de simdjson, sur `twitter.json`)
  et `performances` (sur `citm_catalog.json`) contre leurs équivalents On-Demand.
- **JSON Lines** : `json_split_lines` et `json_next_line`, un thread par cœur, contre `parse_many`
  (voir plus bas) ; en Go/s, en temps réel.

## Ce qu'on en retient

- L'étage 1 est au niveau de simdjson sur Golden Cove (1,03 × en moyenne, de 0,94 à 1,17 ×), un peu
  derrière sur Gracemont (1,15 ×). Il exécute environ 12 % d'instructions de plus que simdjson : les
  contrats de `std.json` le tiennent.
- Le document entier coûte 1,13 × simdjson DOM sur Golden Cove et 1,22 × sur Gracemont (1,40 et
  1,46 × avant les quatre changements qui suivent).
  - `_json_tape` est une seule grande boucle où vivent une trentaine de variables. Les registres
    gardés libres pour les calculs ne le sont plus que là où une instruction en a besoin, et un
    paramètre peu lu (`n`) laisse son registre à une variable lue à chaque élément (`c`) : 207 accès
    à la pile au lieu de 140 sans les réels.
  - Les réels courts (au plus 19 chiffres, sans exposant) se lisent dans la bande, sans appel :
    8 chiffres d'un coup, puis la division exacte sous 2^53, ou l'arrondi exact de `std.float`
    au-delà. `numbers` passe de 1,56 à 1,14 ×, `canada` de 1,40 à 1,18 ×, `mesh` de 1,48 à 1,11 ×.
  - `twitterescaped` (2,06 × au départ : ses chaînes sont presque toutes des échappements `\uXXXX`)
    est à 1,17 × : les échappements qui se suivent se décodent sans reclasser un bloc, et cinq
    `\uXXXX` de trois octets d'un coup, par vecteurs.
  - Une fonction mise en ligne dans la boucle avec plusieurs `return` y laisse son résultat vivant
    d'un tour à l'autre (il est écrit sous condition) : `_json_quick`, `_json_word` et la fin de la
    bande n'en ont plus qu'un. Le chemin des entiers n'utilise que `pos`, `c` et trois variables à
    lui, et ne déborde plus sur la pile ; `while (1)` ne teste plus rien. De 4 à 10 % d'instructions
    en moins sur chaque fichier : `twitter` passe de 1,34 à 1,22 ×, `update-center` de 1,33 à
    1,15 ×, `mesh` de 1,11 à 1,06 ×.
  - Le pire est maintenant `github_events` et `apache_builds` (1,23 à 1,28 ×) : des objets aux clés
    nombreuses. Chaque clé coûte encore trois choix entre le texte et sa copie de fin (`far`), et
    simdjson exécute toujours 20 % d'instructions de moins.
- La lecture selon un schéma est à 1,12 à 1,32 × On-Demand sur Golden Cove, 1,27 à 1,39 × sur
  Gracemont ; l'étage 1 en est une bonne part (On-Demand le fait aussi, sur tout le texte).

### Un noyau 128 bits pour Gracemont ? (#432)

Gracemont coupe chaque instruction AVX2 en deux moitiés de 128 bits : un noyau d'étage 1 écrit en
SSE/128 bits (une variante `for gracemont`) pouvait sembler plus juste. Mesuré : il est plus lent sur
tout le corpus (1,17 à 1,55 × simdjson, contre 0,93 à 1,34 × pour le noyau AVX2). Il lui faut 225
instructions par 64 octets au lieu de 143, et ses 16 registres xmm forcent à recharger les constantes
de classement. Le noyau AVX2 reste donc celui des deux cœurs ; simdjson fait le même choix (`haswell`
sur les deux).

### JSON Lines en parallèle

Un texte d'un document par ligne se lit par plusieurs threads (#189) sans rien partager.
`json_split_lines` le coupe en parts de tailles proches aux fins de ligne. Chaque thread lit les
documents de sa part avec `json_next_line`, dans son `JsonDoc` et son `Heap`, donnés par
l'appelant. L'appelant écrit le `scope { spawn ... }`, et le compilateur vérifie la pile de chaque
thread (pas d'appel par pointeur). `bench/json/run.sh` le mesure :

- le texte : les `statuses` de `twitter` (une ligne chacun), ou `canada` entier, répétés jusqu'à 32 Mo ;
- côté cpu-lang : un thread par cœur physique ;
- côté simdjson : `parse_many`, sur un thread ;
- en temps réel (Go/s), le meilleur de 20 passes, création et attente des threads comprises.

| fichier | threads | cpu-lang Go/s | simdjson parse_many Go/s | rapport |
|---|---:|---:|---:|---:|
| twitter.json (7200 docs) | 1 | 2.50 | 3.19 | 1.27 |
| canada.json (17 docs) | 1 | 1.10 | 1.19 | 1.08 |
| twitter.json (7200 docs) | 2 | 4.61 | 3.18 | 0.69 |
| canada.json (17 docs) | 2 | 1.97 | 1.19 | 0.60 |
| twitter.json (7200 docs) | 4 | 7.97 | 3.20 | 0.40 |
| canada.json (17 docs) | 4 | 3.09 | 1.16 | 0.37 |
| twitter.json (7200 docs) | 12 | 11.97 | 3.05 | 0.25 |
| canada.json (17 docs) | 12 | 3.48 | 1.13 | 0.33 |

Avec un thread, le rapport est proche de celui du document entier. Avec deux threads, cpu-lang
passe devant. Avec quatre P-cores, il est 2,5 fois plus rapide que simdjson sur un cœur (8 Go/s). Sur
les 12 cœurs physiques (4 P et 8 E), `twitter` monte à 12 Go/s. `canada` gagne peu au-delà de 4 : ses
17 documents de 2 Mo, coupés en 12 parts, laissent les threads des E-cores finir les derniers.

### Limites

- **AVX-512** : simdjson a une implémentation `icelake` (AVX-512), plus rapide là où elle tourne ;
  Alder Lake n'a pas d'AVX-512, et cpu-lang ne sait pas encore l'écrire (#144) : rien n'est comparé
  là.
- **Neoverse N2** : le tableau se refait sur un runner arm64 de GitHub (`.github/workflows/json-bench.yml`,
  à chaque changement de `std.json` ou du banc), mais ses compteurs de performance sont fermés : les
  colonnes y sont en nanosecondes, sans instructions, et le runner est parfois un Neoverse V3 (#391).
- **La partie à l'exécution** de #433 (un schéma connu seulement au lancement, compilé alors) attend
  la compilation à l'exécution (#236).

## Alder Lake (i7-1260P), le 2026-12-18

g++ 15.2.0 (Ubuntu), cpu-lang 0aefa29.

### P-core (cpu 0)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 28.3 | 127 | 25.8 | 114 | 1.10 |
| canada.json | 32.2 | 136 | 32.1 | 128 | 1.00 |
| citm_catalog.json | 24.1 | 123 | 24.9 | 111 | 0.97 |
| github_events.json | 24.5 | 119 | 23.8 | 107 | 1.03 |
| gsoc-2018.json | 25.7 | 94 | 24.7 | 89 | 1.04 |
| instruments.json | 28.5 | 129 | 27.3 | 122 | 1.05 |
| marine_ik.json | 37.7 | 163 | 38.2 | 149 | 0.99 |
| mesh.json | 34.3 | 160 | 35.6 | 147 | 0.96 |
| mesh.pretty.json | 24.6 | 126 | 26.0 | 115 | 0.94 |
| numbers.json | 31.5 | 130 | 28.0 | 122 | 1.12 |
| random.json | 45.3 | 196 | 41.6 | 179 | 1.09 |
| semanticscholar-corpus.json | 38.3 | 123 | 36.6 | 112 | 1.05 |
| tree-pretty.json | 27.1 | 128 | 27.9 | 120 | 0.97 |
| twitter.json | 29.8 | 139 | 30.0 | 128 | 1.00 |
| twitterescaped.json | 26.9 | 128 | 26.1 | 117 | 1.03 |
| update-center.json | 31.7 | 130 | 27.1 | 119 | 1.17 |
| moyenne géométrique | | | | | 1.03 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 66.8 | 349 | 54.1 | 268 | 1.23 |
| canada.json | 223.1 | 1206 | 192.2 | 962 | 1.16 |
| citm_catalog.json | 60.6 | 308 | 55.1 | 272 | 1.10 |
| github_events.json | 60.8 | 307 | 47.5 | 233 | 1.28 |
| gsoc-2018.json | 56.6 | 191 | 47.9 | 151 | 1.18 |
| instruments.json | 73.6 | 379 | 69.1 | 345 | 1.07 |
| marine_ik.json | 209.1 | 982 | 193.3 | 854 | 1.08 |
| mesh.json | 204.4 | 1086 | 193.5 | 1009 | 1.06 |
| mesh.pretty.json | 130.0 | 656 | 117.5 | 559 | 1.11 |
| numbers.json | 188.7 | 962 | 170.6 | 831 | 1.11 |
| random.json | 103.8 | 522 | 93.2 | 451 | 1.11 |
| semanticscholar-corpus.json | 92.2 | 340 | 79.2 | 254 | 1.16 |
| tree-pretty.json | 69.9 | 358 | 64.0 | 318 | 1.09 |
| twitter.json | 69.3 | 329 | 57.0 | 266 | 1.22 |
| twitterescaped.json | 95.0 | 431 | 87.9 | 413 | 1.08 |
| update-center.json | 89.3 | 376 | 78.0 | 299 | 1.15 |
| moyenne géométrique | | | | | 1.13 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 55.2 | 253 | 41.8 | 186 | 1.32 |
| citm_catalog.json | 39.0 | 199 | 34.7 | 162 | 1.12 |
| moyenne géométrique | | | | | 1.22 |

### E-core (cpu 8)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 54.8 | 127 | 40.6 | 114 | 1.35 |
| canada.json | 57.8 | 136 | 50.7 | 128 | 1.14 |
| citm_catalog.json | 48.7 | 123 | 39.6 | 111 | 1.23 |
| github_events.json | 48.8 | 119 | 36.7 | 107 | 1.33 |
| gsoc-2018.json | 40.7 | 94 | 35.9 | 89 | 1.13 |
| instruments.json | 55.1 | 129 | 45.9 | 122 | 1.20 |
| marine_ik.json | 66.6 | 163 | 69.8 | 149 | 0.95 |
| mesh.json | 63.6 | 160 | 66.9 | 147 | 0.95 |
| mesh.pretty.json | 49.8 | 126 | 42.8 | 115 | 1.16 |
| numbers.json | 55.5 | 130 | 46.2 | 122 | 1.20 |
| random.json | 81.2 | 196 | 73.9 | 179 | 1.10 |
| semanticscholar-corpus.json | 57.4 | 123 | 52.9 | 112 | 1.09 |
| tree-pretty.json | 53.7 | 128 | 44.3 | 120 | 1.21 |
| twitter.json | 57.3 | 139 | 49.7 | 128 | 1.15 |
| twitterescaped.json | 50.2 | 128 | 45.4 | 117 | 1.10 |
| update-center.json | 58.9 | 130 | 51.5 | 119 | 1.14 |
| moyenne géométrique | | | | | 1.15 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 117.4 | 349 | 93.7 | 268 | 1.25 |
| canada.json | 364.3 | 1206 | 271.0 | 962 | 1.34 |
| citm_catalog.json | 103.2 | 308 | 81.9 | 272 | 1.26 |
| github_events.json | 108.0 | 307 | 76.3 | 233 | 1.42 |
| gsoc-2018.json | 82.3 | 191 | 64.7 | 151 | 1.27 |
| instruments.json | 125.3 | 379 | 103.7 | 345 | 1.21 |
| marine_ik.json | 325.3 | 982 | 287.9 | 854 | 1.13 |
| mesh.json | 348.2 | 1086 | 325.5 | 1009 | 1.07 |
| mesh.pretty.json | 222.3 | 656 | 179.7 | 559 | 1.24 |
| numbers.json | 302.5 | 962 | 242.8 | 831 | 1.25 |
| random.json | 169.6 | 522 | 146.1 | 451 | 1.16 |
| semanticscholar-corpus.json | 135.2 | 340 | 110.5 | 254 | 1.22 |
| tree-pretty.json | 118.5 | 358 | 99.2 | 318 | 1.19 |
| twitter.json | 115.1 | 329 | 93.6 | 266 | 1.23 |
| twitterescaped.json | 147.1 | 431 | 141.0 | 413 | 1.04 |
| update-center.json | 137.2 | 376 | 110.1 | 299 | 1.25 |
| moyenne géométrique | | | | | 1.22 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 89.6 | 253 | 64.7 | 186 | 1.39 |
| citm_catalog.json | 67.6 | 199 | 53.1 | 162 | 1.27 |
| moyenne géométrique | | | | | 1.33 |
