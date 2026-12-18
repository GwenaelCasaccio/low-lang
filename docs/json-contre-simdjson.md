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

Les trois mesures :

- **étage 1** : `json_index` contre `stage1` de simdjson : positions des signes et des débuts de
  valeurs, UTF-8 vérifié ;
- **document entier** : `json_index` puis `json_build` (la bande au format de simdjson) contre
  `dom::parser::parse` ;
- **schéma** (#433) : `tweets` (les champs du banc `partial_tweets` de simdjson, sur `twitter.json`)
  et `performances` (sur `citm_catalog.json`) contre leurs équivalents On-Demand.

## Ce qu'on en retient

- L'étage 1 est au niveau de simdjson sur Golden Cove (1,07 × en moyenne, de 0,96 à 1,25 ×), un peu
  derrière sur Gracemont (1,13 ×). Il exécute environ 12 % d'instructions de plus que simdjson : les
  contrats de `std.json` le tiennent.
- Le document entier coûte 1,40 × simdjson DOM sur Golden Cove et 1,47 × sur Gracemont. Le pire était
  `twitterescaped` (2,06 ×) : ses chaînes sont presque toutes des échappements `\uXXXX`. Les
  échappements qui se suivent se décodent maintenant l'un après l'autre, sans reclasser un bloc, avec
  une table hexadécimale déjà décalée comme simdjson, et chaque caractère décodé s'écrit en un mot :
  1,48 × (1,35 × sur Gracemont). Le pire est maintenant `numbers` (1,55 ×, 1,66 × sur Gracemont). Les fichiers de nombres (`canada`, `numbers`, `mesh`, `marine_ik`) passent leur temps dans la
  lecture des réels (`_json_real`, l'arrondi exact de `std.float`).
- La lecture selon un schéma est à 1,15 à 1,36 × On-Demand sur Golden Cove, 1,25 à 1,37 × sur
  Gracemont ; l'étage 1 en est une bonne part (On-Demand le fait aussi, sur tout le texte).

### Un noyau 128 bits pour Gracemont ? (#432)

Gracemont coupe chaque instruction AVX2 en deux moitiés de 128 bits : un noyau d'étage 1 écrit en
SSE/128 bits (une variante `for gracemont`) pouvait sembler plus juste. Mesuré : il est plus lent sur
tout le corpus (1,17 à 1,55 × simdjson, contre 0,93 à 1,34 × pour le noyau AVX2). Il lui faut 225
instructions par 64 octets au lieu de 143, et ses 16 registres xmm forcent à recharger les constantes
de classement. Le noyau AVX2 reste donc celui des deux cœurs ; simdjson fait le même choix (`haswell`
sur les deux).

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

g++ 15.2.0 (Ubuntu), cpu-lang 142838c.

### P-core (cpu 0)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 30.3 | 131 | 25.7 | 114 | 1.18 |
| canada.json | 33.1 | 140 | 32.1 | 128 | 1.03 |
| citm_catalog.json | 24.8 | 127 | 25.8 | 111 | 0.96 |
| github_events.json | 25.3 | 124 | 23.8 | 107 | 1.06 |
| gsoc-2018.json | 27.7 | 98 | 24.7 | 89 | 1.12 |
| instruments.json | 31.5 | 133 | 27.4 | 122 | 1.15 |
| marine_ik.json | 38.1 | 167 | 38.2 | 149 | 1.00 |
| mesh.json | 34.9 | 164 | 35.7 | 147 | 0.98 |
| mesh.pretty.json | 25.1 | 130 | 26.0 | 115 | 0.97 |
| numbers.json | 32.6 | 134 | 28.0 | 122 | 1.16 |
| random.json | 44.7 | 201 | 41.0 | 179 | 1.09 |
| semanticscholar-corpus.json | 38.5 | 127 | 36.0 | 112 | 1.07 |
| tree-pretty.json | 28.3 | 132 | 28.0 | 120 | 1.01 |
| twitter.json | 31.0 | 144 | 30.0 | 128 | 1.03 |
| twitterescaped.json | 30.0 | 133 | 26.1 | 117 | 1.15 |
| update-center.json | 32.3 | 134 | 27.1 | 119 | 1.19 |
| moyenne géométrique | | | | | 1.07 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 79.9 | 409 | 54.9 | 268 | 1.45 |
| canada.json | 270.5 | 1495 | 193.0 | 962 | 1.40 |
| citm_catalog.json | 77.0 | 362 | 55.2 | 272 | 1.39 |
| github_events.json | 71.5 | 353 | 48.4 | 233 | 1.48 |
| gsoc-2018.json | 60.5 | 210 | 46.8 | 151 | 1.29 |
| instruments.json | 87.0 | 451 | 69.0 | 345 | 1.26 |
| marine_ik.json | 273.9 | 1320 | 195.2 | 854 | 1.40 |
| mesh.json | 288.2 | 1492 | 193.5 | 1009 | 1.49 |
| mesh.pretty.json | 163.1 | 815 | 117.0 | 559 | 1.39 |
| numbers.json | 266.3 | 1392 | 171.3 | 831 | 1.55 |
| random.json | 125.0 | 628 | 93.3 | 451 | 1.34 |
| semanticscholar-corpus.json | 103.3 | 391 | 77.2 | 254 | 1.34 |
| tree-pretty.json | 86.1 | 430 | 63.4 | 318 | 1.36 |
| twitter.json | 81.6 | 381 | 56.9 | 266 | 1.43 |
| twitterescaped.json | 129.8 | 610 | 87.6 | 413 | 1.48 |
| update-center.json | 105.2 | 449 | 73.4 | 299 | 1.43 |
| moyenne géométrique | | | | | 1.40 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 57.1 | 259 | 41.7 | 186 | 1.37 |
| citm_catalog.json | 39.8 | 203 | 35.0 | 162 | 1.14 |
| moyenne géométrique | | | | | 1.25 |

### E-core (cpu 8)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 54.2 | 131 | 40.9 | 114 | 1.33 |
| canada.json | 57.1 | 140 | 51.3 | 128 | 1.11 |
| citm_catalog.json | 47.4 | 127 | 39.8 | 111 | 1.19 |
| github_events.json | 48.5 | 124 | 36.9 | 107 | 1.31 |
| gsoc-2018.json | 42.1 | 98 | 36.3 | 89 | 1.16 |
| instruments.json | 54.6 | 133 | 45.8 | 122 | 1.19 |
| marine_ik.json | 65.3 | 167 | 69.7 | 149 | 0.94 |
| mesh.json | 62.2 | 164 | 65.7 | 147 | 0.95 |
| mesh.pretty.json | 48.3 | 130 | 42.7 | 115 | 1.13 |
| numbers.json | 54.4 | 134 | 46.1 | 122 | 1.18 |
| random.json | 80.4 | 201 | 74.3 | 179 | 1.08 |
| semanticscholar-corpus.json | 56.9 | 127 | 52.5 | 112 | 1.08 |
| tree-pretty.json | 52.5 | 132 | 44.5 | 120 | 1.18 |
| twitter.json | 56.1 | 144 | 50.0 | 128 | 1.12 |
| twitterescaped.json | 49.9 | 133 | 45.3 | 117 | 1.10 |
| update-center.json | 58.3 | 134 | 51.9 | 119 | 1.12 |
| moyenne géométrique | | | | | 1.13 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 132.1 | 409 | 81.6 | 268 | 1.62 |
| canada.json | 441.7 | 1495 | 269.1 | 962 | 1.64 |
| citm_catalog.json | 130.1 | 362 | 82.0 | 272 | 1.59 |
| github_events.json | 123.2 | 353 | 76.0 | 233 | 1.62 |
| gsoc-2018.json | 87.9 | 210 | 64.4 | 151 | 1.37 |
| instruments.json | 148.6 | 451 | 103.9 | 345 | 1.43 |
| marine_ik.json | 418.2 | 1320 | 287.7 | 854 | 1.45 |
| mesh.json | 452.0 | 1492 | 318.1 | 1009 | 1.42 |
| mesh.pretty.json | 260.3 | 815 | 178.2 | 559 | 1.46 |
| numbers.json | 402.2 | 1392 | 242.9 | 831 | 1.66 |
| random.json | 201.6 | 628 | 146.8 | 451 | 1.37 |
| semanticscholar-corpus.json | 149.3 | 391 | 109.9 | 254 | 1.36 |
| tree-pretty.json | 146.6 | 430 | 99.3 | 318 | 1.48 |
| twitter.json | 132.2 | 381 | 93.9 | 266 | 1.41 |
| twitterescaped.json | 189.8 | 610 | 140.7 | 413 | 1.35 |
| update-center.json | 157.8 | 449 | 110.3 | 299 | 1.43 |
| moyenne géométrique | | | | | 1.47 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 87.9 | 259 | 64.5 | 186 | 1.36 |
| citm_catalog.json | 66.3 | 203 | 53.2 | 162 | 1.25 |
| moyenne géométrique | | | | | 1.30 |
