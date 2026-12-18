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

- L'étage 1 est au niveau de simdjson sur Golden Cove (1,07 × en moyenne, de 0,96 à 1,25 ×), un peu
  derrière sur Gracemont (1,14 ×). Il exécute environ 12 % d'instructions de plus que simdjson : les
  contrats de `std.json` le tiennent.
- Le document entier coûte 1,40 × simdjson DOM sur Golden Cove et 1,46 × sur Gracemont. Le pire était
  `twitterescaped` (2,06 ×) : ses chaînes sont presque toutes des échappements `\uXXXX`. Les
  échappements qui se suivent se décodent maintenant sans reclasser un bloc, et cinq `\uXXXX` de trois
  octets d'un coup, par vecteurs : les chiffres placés par `pshufb` / `tbl` là où sortent leurs octets
  UTF-8, les décalages faits par table. Il est à 1,28 × (1,14 × sur Gracemont), sous la moyenne. Le
  pire est maintenant `numbers` (1,56 ×, 1,66 × sur Gracemont) : les fichiers de nombres (`canada`,
  `numbers`, `mesh`, `marine_ik`) passent leur temps dans la lecture des réels (`_json_real`,
  l'arrondi exact de `std.float`).
- La lecture selon un schéma est à 1,15 à 1,36 × On-Demand sur Golden Cove, 1,25 à 1,37 × sur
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
| twitter.json (7200 docs) | 1 | 2.14 | 2.91 | 1.36 |
| canada.json (17 docs) | 1 | 0.85 | 1.13 | 1.33 |
| twitter.json (7200 docs) | 2 | 4.05 | 2.75 | 0.68 |
| canada.json (17 docs) | 2 | 1.52 | 1.10 | 0.72 |
| twitter.json (7200 docs) | 4 | 7.05 | 2.74 | 0.39 |
| canada.json (17 docs) | 4 | 2.45 | 1.12 | 0.46 |
| twitter.json (7200 docs) | 12 | 10.93 | 2.90 | 0.27 |
| canada.json (17 docs) | 12 | 2.75 | 1.14 | 0.41 |

Avec un thread, le rapport est celui du document entier. Avec deux threads, cpu-lang passe devant.
Avec quatre P-cores, il est 2,6 fois plus rapide que simdjson sur un cœur (7 Go/s). Sur les 12 cœurs
physiques (4 P et 8 E), `twitter` monte à 11 Go/s. `canada` gagne peu au-delà de 4 : ses 17 documents
de 2 Mo, coupés en 12 parts, laissent les threads des E-cores finir les derniers.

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

g++ 15.2.0 (Ubuntu), cpu-lang 27e5b69.

### P-core (cpu 0)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 29.7 | 131 | 25.8 | 114 | 1.15 |
| canada.json | 33.3 | 140 | 32.1 | 128 | 1.04 |
| citm_catalog.json | 24.8 | 127 | 24.9 | 111 | 0.99 |
| github_events.json | 25.2 | 124 | 23.8 | 107 | 1.06 |
| gsoc-2018.json | 27.5 | 98 | 24.6 | 89 | 1.12 |
| instruments.json | 31.4 | 133 | 27.3 | 122 | 1.15 |
| marine_ik.json | 38.5 | 167 | 38.5 | 149 | 1.00 |
| mesh.json | 35.0 | 164 | 35.6 | 147 | 0.98 |
| mesh.pretty.json | 25.1 | 130 | 25.4 | 115 | 0.99 |
| numbers.json | 32.6 | 134 | 28.1 | 122 | 1.16 |
| random.json | 44.0 | 201 | 41.9 | 179 | 1.05 |
| semanticscholar-corpus.json | 40.0 | 127 | 36.7 | 112 | 1.09 |
| tree-pretty.json | 28.1 | 132 | 27.9 | 120 | 1.01 |
| twitter.json | 31.4 | 144 | 30.0 | 128 | 1.05 |
| twitterescaped.json | 29.7 | 133 | 26.1 | 117 | 1.14 |
| update-center.json | 32.3 | 134 | 27.1 | 119 | 1.19 |
| moyenne géométrique | | | | | 1.07 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 80.4 | 408 | 55.3 | 268 | 1.45 |
| canada.json | 269.2 | 1495 | 192.0 | 962 | 1.40 |
| citm_catalog.json | 77.0 | 362 | 55.9 | 272 | 1.38 |
| github_events.json | 72.0 | 354 | 47.6 | 233 | 1.51 |
| gsoc-2018.json | 61.8 | 212 | 47.4 | 151 | 1.30 |
| instruments.json | 88.3 | 451 | 67.7 | 345 | 1.30 |
| marine_ik.json | 270.2 | 1320 | 193.3 | 854 | 1.40 |
| mesh.json | 287.2 | 1492 | 193.6 | 1009 | 1.48 |
| mesh.pretty.json | 163.4 | 815 | 117.0 | 559 | 1.40 |
| numbers.json | 265.4 | 1392 | 169.9 | 831 | 1.56 |
| random.json | 127.1 | 627 | 94.1 | 451 | 1.35 |
| semanticscholar-corpus.json | 103.0 | 390 | 75.6 | 254 | 1.36 |
| tree-pretty.json | 86.7 | 430 | 63.3 | 318 | 1.37 |
| twitter.json | 82.7 | 381 | 56.8 | 266 | 1.46 |
| twitterescaped.json | 112.0 | 490 | 87.2 | 413 | 1.28 |
| update-center.json | 105.6 | 449 | 73.4 | 299 | 1.44 |
| moyenne géométrique | | | | | 1.40 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 57.1 | 259 | 41.5 | 186 | 1.38 |
| citm_catalog.json | 39.7 | 203 | 34.2 | 162 | 1.16 |
| moyenne géométrique | | | | | 1.26 |

### E-core (cpu 8)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 54.3 | 131 | 40.8 | 114 | 1.33 |
| canada.json | 56.9 | 140 | 51.1 | 128 | 1.11 |
| citm_catalog.json | 47.2 | 127 | 39.8 | 111 | 1.19 |
| github_events.json | 48.7 | 124 | 36.8 | 107 | 1.32 |
| gsoc-2018.json | 42.9 | 98 | 36.4 | 89 | 1.18 |
| instruments.json | 55.0 | 133 | 45.4 | 122 | 1.21 |
| marine_ik.json | 65.8 | 167 | 69.0 | 149 | 0.95 |
| mesh.json | 62.9 | 164 | 65.3 | 147 | 0.96 |
| mesh.pretty.json | 48.9 | 130 | 42.5 | 115 | 1.15 |
| numbers.json | 54.8 | 134 | 45.7 | 122 | 1.20 |
| random.json | 81.3 | 201 | 73.6 | 179 | 1.10 |
| semanticscholar-corpus.json | 57.6 | 127 | 52.8 | 112 | 1.09 |
| tree-pretty.json | 52.5 | 132 | 44.6 | 120 | 1.18 |
| twitter.json | 56.3 | 144 | 49.6 | 128 | 1.13 |
| twitterescaped.json | 49.3 | 133 | 45.0 | 117 | 1.10 |
| update-center.json | 58.6 | 134 | 51.4 | 119 | 1.14 |
| moyenne géométrique | | | | | 1.14 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 132.0 | 408 | 81.7 | 268 | 1.62 |
| canada.json | 444.4 | 1495 | 272.2 | 962 | 1.63 |
| citm_catalog.json | 128.3 | 362 | 82.1 | 272 | 1.56 |
| github_events.json | 122.6 | 354 | 75.6 | 233 | 1.62 |
| gsoc-2018.json | 89.0 | 212 | 65.2 | 151 | 1.37 |
| instruments.json | 147.7 | 451 | 104.0 | 345 | 1.42 |
| marine_ik.json | 413.9 | 1320 | 287.6 | 854 | 1.44 |
| mesh.json | 458.9 | 1492 | 326.1 | 1009 | 1.41 |
| mesh.pretty.json | 274.6 | 815 | 179.6 | 559 | 1.53 |
| numbers.json | 401.4 | 1392 | 242.3 | 831 | 1.66 |
| random.json | 202.0 | 627 | 146.3 | 451 | 1.38 |
| semanticscholar-corpus.json | 147.6 | 390 | 110.0 | 254 | 1.34 |
| tree-pretty.json | 145.9 | 430 | 98.3 | 318 | 1.48 |
| twitter.json | 133.8 | 381 | 93.4 | 266 | 1.43 |
| twitterescaped.json | 161.7 | 490 | 141.3 | 413 | 1.14 |
| update-center.json | 160.2 | 449 | 110.6 | 299 | 1.45 |
| moyenne géométrique | | | | | 1.46 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 88.0 | 259 | 64.4 | 186 | 1.37 |
| citm_catalog.json | 66.3 | 203 | 53.2 | 162 | 1.25 |
| moyenne géométrique | | | | | 1.31 |
