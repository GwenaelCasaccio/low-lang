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

- L'étage 1 est au niveau de simdjson sur Golden Cove (1,02 × en moyenne, de 0,95 à 1,12 ×), un peu
  derrière sur Gracemont (1,13 ×). Il exécute environ 12 % d'instructions de plus que simdjson : les
  contrats de `std.json` le tiennent.
- Le document entier coûte 1,15 × simdjson DOM sur Golden Cove et 1,22 × sur Gracemont (1,40 et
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
    lui, et ne déborde plus sur la pile. Le compilateur ôte le `cmp r, 0` qui suit un `and` et
    le test de `while (1)`. De 5 à 10 % d'instructions en moins sur chaque fichier : `twitter` passe
    de 1,34 à 1,22 ×, `update-center` de 1,33 à 1,22 ×, `mesh` de 1,11 à 1,04 ×.
  - Le pire est maintenant `github_events` et `apache_builds` (1,27 à 1,29 ×) : des objets aux clés
    nombreuses. Chaque clé coûte encore trois choix entre le texte et sa copie de fin (`far`), et
    simdjson exécute toujours 20 % d'instructions de moins.
- La lecture selon un schéma est à 1,14 à 1,33 × On-Demand sur Golden Cove, 1,25 à 1,38 × sur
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

g++ 15.2.0 (Ubuntu), cpu-lang febe7b0.

### P-core (cpu 0)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 28.3 | 126 | 25.7 | 114 | 1.10 |
| canada.json | 32.0 | 135 | 32.1 | 128 | 1.00 |
| citm_catalog.json | 24.3 | 122 | 25.7 | 111 | 0.95 |
| github_events.json | 24.4 | 118 | 23.8 | 107 | 1.02 |
| gsoc-2018.json | 26.4 | 93 | 24.7 | 89 | 1.07 |
| instruments.json | 28.7 | 128 | 27.4 | 122 | 1.05 |
| marine_ik.json | 37.6 | 162 | 38.2 | 149 | 0.98 |
| mesh.json | 34.4 | 159 | 35.6 | 147 | 0.97 |
| mesh.pretty.json | 24.6 | 125 | 25.4 | 115 | 0.97 |
| numbers.json | 31.3 | 129 | 27.9 | 122 | 1.12 |
| random.json | 43.5 | 194 | 41.3 | 179 | 1.05 |
| semanticscholar-corpus.json | 38.3 | 122 | 35.9 | 112 | 1.07 |
| tree-pretty.json | 27.1 | 127 | 27.8 | 120 | 0.97 |
| twitter.json | 29.4 | 138 | 29.9 | 128 | 0.98 |
| twitterescaped.json | 26.4 | 127 | 26.1 | 117 | 1.01 |
| update-center.json | 29.6 | 129 | 27.1 | 119 | 1.09 |
| moyenne géométrique | | | | | 1.02 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 68.7 | 344 | 54.1 | 268 | 1.27 |
| canada.json | 223.5 | 1208 | 193.2 | 962 | 1.16 |
| citm_catalog.json | 61.2 | 306 | 55.1 | 272 | 1.11 |
| github_events.json | 63.1 | 303 | 48.8 | 233 | 1.29 |
| gsoc-2018.json | 56.8 | 188 | 47.2 | 151 | 1.20 |
| instruments.json | 73.8 | 378 | 69.0 | 345 | 1.07 |
| marine_ik.json | 209.9 | 985 | 194.2 | 854 | 1.08 |
| mesh.json | 201.0 | 1092 | 194.1 | 1009 | 1.04 |
| mesh.pretty.json | 129.1 | 658 | 117.0 | 559 | 1.10 |
| numbers.json | 186.7 | 965 | 172.8 | 831 | 1.08 |
| random.json | 104.8 | 517 | 92.3 | 451 | 1.14 |
| semanticscholar-corpus.json | 90.5 | 335 | 75.5 | 254 | 1.20 |
| tree-pretty.json | 69.6 | 356 | 63.3 | 318 | 1.10 |
| twitter.json | 69.6 | 326 | 57.2 | 266 | 1.22 |
| twitterescaped.json | 95.9 | 427 | 87.5 | 413 | 1.10 |
| update-center.json | 90.3 | 371 | 73.9 | 299 | 1.22 |
| moyenne géométrique | | | | | 1.15 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 56.8 | 252 | 42.7 | 186 | 1.33 |
| citm_catalog.json | 39.1 | 198 | 34.3 | 162 | 1.14 |
| moyenne géométrique | | | | | 1.23 |

### E-core (cpu 8)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 54.3 | 126 | 40.9 | 114 | 1.33 |
| canada.json | 57.2 | 135 | 51.6 | 128 | 1.11 |
| citm_catalog.json | 47.9 | 122 | 39.9 | 111 | 1.20 |
| github_events.json | 48.1 | 118 | 37.0 | 107 | 1.30 |
| gsoc-2018.json | 39.9 | 93 | 36.4 | 89 | 1.10 |
| instruments.json | 54.3 | 128 | 45.8 | 122 | 1.19 |
| marine_ik.json | 66.4 | 162 | 69.5 | 149 | 0.96 |
| mesh.json | 62.9 | 159 | 65.8 | 147 | 0.96 |
| mesh.pretty.json | 49.2 | 125 | 42.8 | 115 | 1.15 |
| numbers.json | 54.8 | 129 | 46.2 | 122 | 1.19 |
| random.json | 81.0 | 194 | 74.2 | 179 | 1.09 |
| semanticscholar-corpus.json | 56.3 | 122 | 52.9 | 112 | 1.06 |
| tree-pretty.json | 53.3 | 127 | 44.3 | 120 | 1.20 |
| twitter.json | 56.6 | 138 | 49.6 | 128 | 1.14 |
| twitterescaped.json | 49.6 | 127 | 45.3 | 117 | 1.10 |
| update-center.json | 58.5 | 129 | 51.8 | 119 | 1.13 |
| moyenne géométrique | | | | | 1.13 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 117.8 | 344 | 81.5 | 268 | 1.45 |
| canada.json | 369.1 | 1208 | 268.8 | 962 | 1.37 |
| citm_catalog.json | 103.4 | 306 | 81.8 | 272 | 1.27 |
| github_events.json | 107.6 | 303 | 76.6 | 233 | 1.41 |
| gsoc-2018.json | 80.4 | 188 | 64.6 | 151 | 1.24 |
| instruments.json | 125.0 | 378 | 104.1 | 345 | 1.20 |
| marine_ik.json | 320.4 | 985 | 286.8 | 854 | 1.12 |
| mesh.json | 341.5 | 1092 | 325.0 | 1009 | 1.05 |
| mesh.pretty.json | 217.2 | 658 | 179.9 | 559 | 1.21 |
| numbers.json | 293.0 | 965 | 243.1 | 831 | 1.21 |
| random.json | 170.9 | 517 | 146.8 | 451 | 1.16 |
| semanticscholar-corpus.json | 132.3 | 335 | 106.4 | 254 | 1.24 |
| tree-pretty.json | 120.1 | 356 | 99.3 | 318 | 1.21 |
| twitter.json | 115.2 | 326 | 93.2 | 266 | 1.23 |
| twitterescaped.json | 145.4 | 427 | 140.9 | 413 | 1.03 |
| update-center.json | 138.3 | 371 | 110.0 | 299 | 1.26 |
| moyenne géométrique | | | | | 1.22 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 88.9 | 252 | 64.5 | 186 | 1.38 |
| citm_catalog.json | 66.7 | 198 | 53.2 | 162 | 1.25 |
| moyenne géométrique | | | | | 1.31 |
