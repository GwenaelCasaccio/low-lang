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

- L'étage 1 est au niveau de simdjson sur Golden Cove (1,03 × en moyenne, de 0,95 à 1,15 ×), un peu
  derrière sur Gracemont (1,13 ×). Il exécute environ 12 % d'instructions de plus que simdjson : les
  contrats de `std.json` le tiennent.
- Le document entier coûte 1,30 × simdjson DOM sur Golden Cove et 1,37 × sur Gracemont. Une bonne part
  de l'écart restant est l'allocation des registres de `_json_tape` : une seule grande boucle où vivent
  une trentaine de variables, dont une partie reste en mémoire. Les registres gardés libres pour les
  calculs ne le sont plus que là où une instruction en a besoin, ce qui a rendu les leurs aux boucles
  courtes (la lecture d'un entier) : 1,40 → 1,30 ×. Le pire était `twitterescaped` (2,06 ×) : ses
  chaînes sont presque toutes des échappements `\uXXXX`. Les échappements qui se suivent se décodent
  sans reclasser un bloc, et cinq `\uXXXX` de trois octets d'un coup, par vecteurs : les chiffres
  placés par `pshufb` / `tbl` là où sortent leurs octets UTF-8, les décalages faits par table. Il est
  à 1,22 × (1,09 × sur Gracemont). Le pire est maintenant `numbers` (1,50 ×, 1,58 × sur Gracemont) :
  les fichiers de nombres (`canada`, `numbers`, `mesh`, `marine_ik`) passent leur temps dans la
  lecture des réels (`_json_real`, l'arrondi exact de `std.float`).
- La lecture selon un schéma est à 1,16 à 1,32 × On-Demand sur Golden Cove, 1,24 à 1,36 × sur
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

g++ 15.2.0 (Ubuntu), cpu-lang 13e42ae.

### P-core (cpu 0)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 28.8 | 128 | 25.8 | 114 | 1.12 |
| canada.json | 32.2 | 137 | 32.2 | 128 | 1.00 |
| citm_catalog.json | 24.8 | 124 | 25.7 | 111 | 0.96 |
| github_events.json | 24.6 | 121 | 23.8 | 107 | 1.03 |
| gsoc-2018.json | 26.5 | 95 | 24.6 | 89 | 1.08 |
| instruments.json | 29.5 | 130 | 27.4 | 122 | 1.08 |
| marine_ik.json | 37.2 | 164 | 38.1 | 149 | 0.97 |
| mesh.json | 34.6 | 161 | 35.6 | 147 | 0.97 |
| mesh.pretty.json | 24.8 | 127 | 26.1 | 115 | 0.95 |
| numbers.json | 31.4 | 131 | 27.9 | 122 | 1.13 |
| random.json | 42.7 | 197 | 42.1 | 179 | 1.01 |
| semanticscholar-corpus.json | 37.8 | 124 | 36.1 | 112 | 1.05 |
| tree-pretty.json | 27.2 | 129 | 27.9 | 120 | 0.98 |
| twitter.json | 29.7 | 140 | 30.0 | 128 | 0.99 |
| twitterescaped.json | 28.1 | 130 | 26.1 | 117 | 1.08 |
| update-center.json | 31.3 | 131 | 27.1 | 119 | 1.15 |
| moyenne géométrique | | | | | 1.03 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 75.6 | 376 | 58.2 | 268 | 1.30 |
| canada.json | 264.2 | 1448 | 192.4 | 962 | 1.37 |
| citm_catalog.json | 68.5 | 330 | 55.2 | 272 | 1.24 |
| github_events.json | 69.0 | 329 | 48.1 | 233 | 1.43 |
| gsoc-2018.json | 58.5 | 202 | 47.8 | 151 | 1.23 |
| instruments.json | 82.0 | 411 | 68.8 | 345 | 1.19 |
| marine_ik.json | 246.9 | 1245 | 193.9 | 854 | 1.27 |
| mesh.json | 257.0 | 1397 | 194.2 | 1009 | 1.32 |
| mesh.pretty.json | 148.7 | 770 | 116.9 | 559 | 1.27 |
| numbers.json | 258.2 | 1350 | 172.1 | 831 | 1.50 |
| random.json | 115.7 | 567 | 92.0 | 451 | 1.26 |
| semanticscholar-corpus.json | 99.5 | 365 | 78.1 | 254 | 1.27 |
| tree-pretty.json | 81.2 | 389 | 64.4 | 318 | 1.26 |
| twitter.json | 78.4 | 352 | 57.0 | 266 | 1.38 |
| twitterescaped.json | 106.8 | 457 | 87.9 | 413 | 1.22 |
| update-center.json | 99.1 | 408 | 74.1 | 299 | 1.34 |
| moyenne géométrique | | | | | 1.30 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 55.1 | 256 | 41.6 | 186 | 1.32 |
| citm_catalog.json | 39.6 | 200 | 34.1 | 162 | 1.16 |
| moyenne géométrique | | | | | 1.24 |

### E-core (cpu 8)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 53.6 | 128 | 41.3 | 114 | 1.30 |
| canada.json | 56.1 | 137 | 51.2 | 128 | 1.10 |
| citm_catalog.json | 46.9 | 124 | 39.8 | 111 | 1.18 |
| github_events.json | 47.7 | 121 | 37.0 | 107 | 1.29 |
| gsoc-2018.json | 40.3 | 95 | 36.2 | 89 | 1.11 |
| instruments.json | 53.5 | 130 | 45.5 | 122 | 1.18 |
| marine_ik.json | 65.6 | 164 | 69.2 | 149 | 0.95 |
| mesh.json | 62.4 | 161 | 65.3 | 147 | 0.96 |
| mesh.pretty.json | 48.2 | 127 | 42.6 | 115 | 1.13 |
| numbers.json | 53.7 | 131 | 46.0 | 122 | 1.17 |
| random.json | 80.5 | 197 | 74.0 | 179 | 1.09 |
| semanticscholar-corpus.json | 56.5 | 124 | 52.7 | 112 | 1.07 |
| tree-pretty.json | 51.9 | 129 | 43.9 | 120 | 1.18 |
| twitter.json | 56.1 | 140 | 49.6 | 128 | 1.13 |
| twitterescaped.json | 49.3 | 130 | 45.0 | 117 | 1.10 |
| update-center.json | 58.5 | 131 | 51.4 | 119 | 1.14 |
| moyenne géométrique | | | | | 1.13 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 126.6 | 376 | 82.1 | 268 | 1.54 |
| canada.json | 421.2 | 1448 | 271.2 | 962 | 1.55 |
| citm_catalog.json | 121.6 | 330 | 81.8 | 272 | 1.49 |
| github_events.json | 116.6 | 329 | 75.3 | 233 | 1.55 |
| gsoc-2018.json | 84.8 | 202 | 64.8 | 151 | 1.31 |
| instruments.json | 136.0 | 411 | 103.5 | 345 | 1.31 |
| marine_ik.json | 384.8 | 1245 | 286.4 | 854 | 1.34 |
| mesh.json | 413.6 | 1397 | 319.3 | 1009 | 1.30 |
| mesh.pretty.json | 249.4 | 770 | 180.1 | 559 | 1.38 |
| numbers.json | 384.5 | 1350 | 243.0 | 831 | 1.58 |
| random.json | 190.0 | 567 | 146.6 | 451 | 1.30 |
| semanticscholar-corpus.json | 144.4 | 365 | 109.6 | 254 | 1.32 |
| tree-pretty.json | 130.7 | 389 | 100.2 | 318 | 1.30 |
| twitter.json | 122.6 | 352 | 93.2 | 266 | 1.31 |
| twitterescaped.json | 153.6 | 457 | 141.4 | 413 | 1.09 |
| update-center.json | 149.3 | 408 | 110.3 | 299 | 1.35 |
| moyenne géométrique | | | | | 1.37 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 87.9 | 256 | 64.5 | 186 | 1.36 |
| citm_catalog.json | 65.8 | 200 | 53.1 | 162 | 1.24 |
| moyenne géométrique | | | | | 1.30 |
