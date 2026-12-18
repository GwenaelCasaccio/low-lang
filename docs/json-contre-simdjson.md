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

- L'étage 1 est au niveau de simdjson sur Golden Cove (1,08 × en moyenne, de 0,96 à 1,25 ×), un peu
  derrière sur Gracemont (1,13 ×). Il exécute environ 12 % d'instructions de plus que simdjson : les
  contrats de `std.json` le tiennent.
- Le document entier coûte 1,40 × simdjson DOM sur Golden Cove et 1,48 × sur Gracemont. Le pire était
  `twitterescaped` (2,06 ×) : ses chaînes sont presque toutes des échappements `\uXXXX`. Les
  échappements qui se suivent se décodent maintenant l'un après l'autre, sans reclasser un bloc, avec
  des tables hexadécimales déjà décalées comme simdjson : 1,50 × (1,44 × sur Gracemont). Les fichiers de nombres (`canada`, `numbers`, `mesh`, `marine_ik`) passent leur temps dans la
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

g++ 15.2.0 (Ubuntu), cpu-lang 01d2129.

### P-core (cpu 0)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 30.2 | 131 | 25.7 | 114 | 1.17 |
| canada.json | 33.5 | 140 | 32.0 | 128 | 1.05 |
| citm_catalog.json | 24.8 | 127 | 25.8 | 111 | 0.96 |
| github_events.json | 25.2 | 124 | 23.8 | 107 | 1.06 |
| gsoc-2018.json | 27.5 | 98 | 24.5 | 89 | 1.12 |
| instruments.json | 31.6 | 133 | 27.3 | 122 | 1.16 |
| marine_ik.json | 38.1 | 167 | 38.2 | 149 | 1.00 |
| mesh.json | 35.3 | 164 | 35.6 | 147 | 0.99 |
| mesh.pretty.json | 25.1 | 130 | 25.9 | 115 | 0.97 |
| numbers.json | 32.5 | 134 | 27.9 | 122 | 1.17 |
| random.json | 44.6 | 201 | 42.0 | 179 | 1.06 |
| semanticscholar-corpus.json | 40.0 | 127 | 35.9 | 112 | 1.11 |
| tree-pretty.json | 28.2 | 132 | 27.9 | 120 | 1.01 |
| twitter.json | 31.3 | 144 | 30.1 | 128 | 1.04 |
| twitterescaped.json | 30.0 | 133 | 26.1 | 117 | 1.15 |
| update-center.json | 33.8 | 134 | 27.1 | 119 | 1.25 |
| moyenne géométrique | | | | | 1.08 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 79.3 | 409 | 53.9 | 268 | 1.47 |
| canada.json | 269.6 | 1495 | 192.3 | 962 | 1.40 |
| citm_catalog.json | 72.6 | 362 | 55.1 | 272 | 1.32 |
| github_events.json | 70.8 | 353 | 48.7 | 233 | 1.45 |
| gsoc-2018.json | 60.9 | 210 | 46.4 | 151 | 1.31 |
| instruments.json | 86.8 | 451 | 68.5 | 345 | 1.27 |
| marine_ik.json | 272.8 | 1320 | 193.4 | 854 | 1.41 |
| mesh.json | 285.9 | 1492 | 192.9 | 1009 | 1.48 |
| mesh.pretty.json | 162.9 | 815 | 116.9 | 559 | 1.39 |
| numbers.json | 266.4 | 1392 | 172.8 | 831 | 1.54 |
| random.json | 125.1 | 628 | 93.8 | 451 | 1.33 |
| semanticscholar-corpus.json | 103.7 | 391 | 78.0 | 254 | 1.33 |
| tree-pretty.json | 85.6 | 430 | 63.2 | 318 | 1.35 |
| twitter.json | 81.5 | 381 | 57.1 | 266 | 1.43 |
| twitterescaped.json | 131.8 | 617 | 87.9 | 413 | 1.50 |
| update-center.json | 105.0 | 449 | 75.3 | 299 | 1.39 |
| moyenne géométrique | | | | | 1.40 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 56.9 | 259 | 41.5 | 186 | 1.37 |
| citm_catalog.json | 39.6 | 203 | 34.6 | 162 | 1.14 |
| moyenne géométrique | | | | | 1.25 |

### E-core (cpu 8)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 54.3 | 131 | 40.8 | 114 | 1.33 |
| canada.json | 56.8 | 140 | 51.1 | 128 | 1.11 |
| citm_catalog.json | 47.0 | 127 | 39.8 | 111 | 1.18 |
| github_events.json | 47.8 | 124 | 37.0 | 107 | 1.29 |
| gsoc-2018.json | 40.3 | 98 | 36.1 | 89 | 1.11 |
| instruments.json | 54.0 | 133 | 45.7 | 122 | 1.18 |
| marine_ik.json | 65.3 | 167 | 68.7 | 149 | 0.95 |
| mesh.json | 62.2 | 164 | 65.3 | 147 | 0.95 |
| mesh.pretty.json | 48.2 | 130 | 42.6 | 115 | 1.13 |
| numbers.json | 54.4 | 134 | 46.0 | 122 | 1.18 |
| random.json | 80.1 | 201 | 73.5 | 179 | 1.09 |
| semanticscholar-corpus.json | 56.8 | 127 | 52.6 | 112 | 1.08 |
| tree-pretty.json | 52.3 | 132 | 44.1 | 120 | 1.18 |
| twitter.json | 56.7 | 144 | 49.7 | 128 | 1.14 |
| twitterescaped.json | 50.7 | 133 | 45.4 | 117 | 1.12 |
| update-center.json | 59.0 | 134 | 52.0 | 119 | 1.13 |
| moyenne géométrique | | | | | 1.13 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 131.9 | 409 | 82.3 | 268 | 1.60 |
| canada.json | 446.6 | 1495 | 269.9 | 962 | 1.65 |
| citm_catalog.json | 127.2 | 362 | 82.1 | 272 | 1.55 |
| github_events.json | 121.9 | 353 | 76.5 | 233 | 1.59 |
| gsoc-2018.json | 85.4 | 210 | 64.8 | 151 | 1.32 |
| instruments.json | 148.2 | 451 | 104.1 | 345 | 1.42 |
| marine_ik.json | 423.2 | 1320 | 287.0 | 854 | 1.47 |
| mesh.json | 462.3 | 1492 | 318.9 | 1009 | 1.45 |
| mesh.pretty.json | 263.6 | 815 | 179.4 | 559 | 1.47 |
| numbers.json | 402.5 | 1392 | 242.6 | 831 | 1.66 |
| random.json | 202.2 | 628 | 146.8 | 451 | 1.38 |
| semanticscholar-corpus.json | 147.8 | 391 | 109.6 | 254 | 1.35 |
| tree-pretty.json | 145.6 | 430 | 99.0 | 318 | 1.47 |
| twitter.json | 132.8 | 381 | 93.8 | 266 | 1.42 |
| twitterescaped.json | 202.4 | 617 | 140.7 | 413 | 1.44 |
| update-center.json | 157.9 | 449 | 110.1 | 299 | 1.43 |
| moyenne géométrique | | | | | 1.48 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 88.4 | 259 | 64.9 | 186 | 1.36 |
| citm_catalog.json | 66.2 | 203 | 53.2 | 162 | 1.25 |
| moyenne géométrique | | | | | 1.30 |
