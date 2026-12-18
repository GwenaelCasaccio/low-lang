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

- L'étage 1 est au niveau de simdjson sur Golden Cove (1,04 × en moyenne, de 0,93 à 1,17 ×), un peu
  derrière sur Gracemont (1,14 ×). Il exécute environ 12 % d'instructions de plus que simdjson : les
  contrats de `std.json` le tiennent.
- Le document entier coûte 1,09 × simdjson DOM sur Golden Cove et 1,19 × sur Gracemont (1,40 et
  1,46 × avant les changements qui suivent).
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
  - La vivacité exacte (#551) et les poids tirés d'un profil (`cpu-lang pgo`, #550, #554) : le
    profil de `std.json` (`src/cpu_lang/lib/std/json.profile`, fait sur ce corpus) dit quelles
    variables de `_json_tape` restent en registre, et place hors du chemin les 74 blocs qui ne
    s'exécutent presque jamais. De 1,13 à 1,09 × sur Golden Cove, de 1,22 à 1,19 × sur Gracemont ;
    sur Golden Cove, `github_events` passe de 1,28 à 1,19 × et `twitter` de 1,22 à 1,12 ×. Le
    gain ne vient pas d'un profil appris sur les fichiers mesurés : fait sur la moitié du corpus,
    le profil donne le même gain sur l'autre moitié (README, `cpu-lang pgo`).
  - Le pire est maintenant `apache_builds` et `github_events` (1,23 et 1,19 × sur Golden Cove, 1,39
    et 1,35 × sur Gracemont ; `apache_builds` y passe de 117,4 à 113,0 cycles, mais simdjson a été
    mesuré à 81,3 au lieu de 93,7 cette fois) : des objets aux clés
    nombreuses. Chaque clé coûte encore trois choix entre le texte et sa copie de fin (`far`), et
    simdjson exécute toujours 20 % d'instructions de moins.
- La lecture selon un schéma est à 1,13 à 1,37 × On-Demand sur Golden Cove, 1,28 à 1,40 × sur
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
| twitter.json (7200 docs) | 1 | 2.82 | 3.22 | 1.14 |
| canada.json (17 docs) | 1 | 1.13 | 1.18 | 1.05 |
| twitter.json (7200 docs) | 2 | 5.37 | 2.98 | 0.56 |
| canada.json (17 docs) | 2 | 2.00 | 1.09 | 0.55 |
| twitter.json (7200 docs) | 4 | 9.73 | 3.23 | 0.33 |
| canada.json (17 docs) | 4 | 3.31 | 1.09 | 0.33 |
| twitter.json (7200 docs) | 12 | 12.86 | 3.21 | 0.25 |
| canada.json (17 docs) | 12 | 3.62 | 1.12 | 0.31 |

Avec un thread, le rapport est proche de celui du document entier. Avec deux threads, cpu-lang
passe devant. Avec quatre P-cores, il est 3 fois plus rapide que simdjson sur un cœur (9,7 Go/s). Sur
les 12 cœurs physiques (4 P et 8 E), `twitter` monte à 12,9 Go/s. `canada` gagne peu au-delà de 4 : ses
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

g++ 15.2.0 (Ubuntu), cpu-lang a218e3b (vivacité exacte, poids et blocs rares tirés du profil de `std.json`).

### P-core (cpu 0)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 30.2 | 127 | 25.8 | 114 | 1.17 |
| canada.json | 32.2 | 136 | 32.2 | 128 | 1.00 |
| citm_catalog.json | 24.1 | 123 | 25.9 | 111 | 0.93 |
| github_events.json | 24.5 | 119 | 23.8 | 107 | 1.03 |
| gsoc-2018.json | 26.4 | 94 | 24.6 | 89 | 1.07 |
| instruments.json | 30.2 | 129 | 27.4 | 122 | 1.10 |
| marine_ik.json | 37.7 | 163 | 38.4 | 149 | 0.98 |
| mesh.json | 34.5 | 160 | 35.6 | 147 | 0.97 |
| mesh.pretty.json | 24.6 | 126 | 26.0 | 115 | 0.95 |
| numbers.json | 31.9 | 130 | 28.0 | 122 | 1.14 |
| random.json | 44.9 | 196 | 41.5 | 179 | 1.08 |
| semanticscholar-corpus.json | 38.0 | 123 | 36.8 | 112 | 1.03 |
| tree-pretty.json | 27.1 | 128 | 27.9 | 120 | 0.97 |
| twitter.json | 30.0 | 139 | 30.0 | 128 | 1.00 |
| twitterescaped.json | 27.5 | 128 | 26.1 | 117 | 1.05 |
| update-center.json | 31.7 | 130 | 27.2 | 119 | 1.17 |
| moyenne géométrique | | | | | 1.04 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 66.3 | 346 | 53.9 | 268 | 1.23 |
| canada.json | 218.4 | 1199 | 192.1 | 962 | 1.14 |
| citm_catalog.json | 55.2 | 307 | 55.2 | 272 | 1.00 |
| github_events.json | 56.9 | 304 | 47.9 | 233 | 1.19 |
| gsoc-2018.json | 56.3 | 191 | 47.8 | 151 | 1.18 |
| instruments.json | 71.5 | 378 | 68.9 | 345 | 1.04 |
| marine_ik.json | 202.9 | 981 | 195.1 | 854 | 1.04 |
| mesh.json | 198.5 | 1086 | 195.0 | 1009 | 1.02 |
| mesh.pretty.json | 125.9 | 654 | 116.7 | 559 | 1.08 |
| numbers.json | 183.3 | 962 | 170.0 | 831 | 1.08 |
| random.json | 101.1 | 522 | 92.8 | 451 | 1.09 |
| semanticscholar-corpus.json | 89.7 | 337 | 77.1 | 254 | 1.16 |
| tree-pretty.json | 65.7 | 357 | 63.6 | 318 | 1.03 |
| twitter.json | 64.0 | 325 | 57.0 | 266 | 1.12 |
| twitterescaped.json | 88.0 | 426 | 87.3 | 413 | 1.01 |
| update-center.json | 83.7 | 375 | 73.8 | 299 | 1.13 |
| moyenne géométrique | | | | | 1.09 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 57.2 | 251 | 41.7 | 186 | 1.37 |
| citm_catalog.json | 39.2 | 198 | 34.6 | 162 | 1.13 |
| moyenne géométrique | | | | | 1.25 |

### E-core (cpu 8)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 54.7 | 127 | 41.2 | 114 | 1.33 |
| canada.json | 57.7 | 136 | 51.8 | 128 | 1.11 |
| citm_catalog.json | 48.7 | 123 | 40.1 | 111 | 1.21 |
| github_events.json | 48.6 | 119 | 36.9 | 107 | 1.32 |
| gsoc-2018.json | 40.4 | 94 | 36.3 | 89 | 1.11 |
| instruments.json | 55.0 | 129 | 45.6 | 122 | 1.21 |
| marine_ik.json | 66.7 | 163 | 70.3 | 149 | 0.95 |
| mesh.json | 63.6 | 160 | 66.2 | 147 | 0.96 |
| mesh.pretty.json | 49.9 | 126 | 42.6 | 115 | 1.17 |
| numbers.json | 55.5 | 130 | 45.9 | 122 | 1.21 |
| random.json | 81.3 | 196 | 73.7 | 179 | 1.10 |
| semanticscholar-corpus.json | 57.5 | 123 | 52.5 | 112 | 1.10 |
| tree-pretty.json | 52.8 | 128 | 44.0 | 120 | 1.20 |
| twitter.json | 57.3 | 139 | 49.9 | 128 | 1.15 |
| twitterescaped.json | 49.9 | 128 | 45.0 | 117 | 1.11 |
| update-center.json | 59.2 | 130 | 51.6 | 119 | 1.15 |
| moyenne géométrique | | | | | 1.14 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 113.0 | 346 | 81.3 | 268 | 1.39 |
| canada.json | 356.4 | 1199 | 271.1 | 962 | 1.31 |
| citm_catalog.json | 100.9 | 307 | 81.9 | 272 | 1.23 |
| github_events.json | 103.1 | 304 | 76.5 | 233 | 1.35 |
| gsoc-2018.json | 78.7 | 191 | 65.0 | 151 | 1.21 |
| instruments.json | 123.7 | 378 | 103.8 | 345 | 1.19 |
| marine_ik.json | 311.8 | 981 | 288.5 | 854 | 1.08 |
| mesh.json | 326.9 | 1086 | 317.4 | 1009 | 1.03 |
| mesh.pretty.json | 213.8 | 654 | 176.2 | 559 | 1.21 |
| numbers.json | 290.5 | 962 | 242.0 | 831 | 1.20 |
| random.json | 166.9 | 522 | 146.0 | 451 | 1.14 |
| semanticscholar-corpus.json | 133.8 | 337 | 110.3 | 254 | 1.21 |
| tree-pretty.json | 115.1 | 357 | 100.0 | 318 | 1.15 |
| twitter.json | 111.2 | 325 | 93.6 | 266 | 1.19 |
| twitterescaped.json | 139.2 | 426 | 141.8 | 413 | 0.98 |
| update-center.json | 135.1 | 375 | 110.6 | 299 | 1.22 |
| moyenne géométrique | | | | | 1.19 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 90.7 | 251 | 64.7 | 186 | 1.40 |
| citm_catalog.json | 67.7 | 198 | 53.1 | 162 | 1.28 |
| moyenne géométrique | | | | | 1.34 |
