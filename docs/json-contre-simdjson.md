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

- L'étage 1 est au niveau de simdjson sur Golden Cove (1,03 × en moyenne, de 0,93 à 1,13 ×), un peu
  derrière sur Gracemont (1,15 ×). Il exécute environ 12 % d'instructions de plus que simdjson : les
  contrats de `std.json` le tiennent.
- Le document entier coûte 1,22 × simdjson DOM sur Golden Cove et 1,30 × sur Gracemont (1,40 et
  1,46 × avant les trois changements qui suivent).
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
  - Le pire est maintenant `github_events` et `twitter` (1,34 à 1,35 ×), puis `update-center`
    (1,33 ×) : des objets aux clés nombreuses, où l'étage 2 passe son temps dans les chaînes courtes.
- La lecture selon un schéma est à 1,14 à 1,32 × On-Demand sur Golden Cove, 1,27 à 1,38 × sur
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

g++ 15.2.0 (Ubuntu), cpu-lang 6ac406d.

### P-core (cpu 0)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 28.6 | 127 | 25.7 | 114 | 1.11 |
| canada.json | 32.1 | 136 | 32.0 | 128 | 1.00 |
| citm_catalog.json | 24.1 | 123 | 25.8 | 111 | 0.93 |
| github_events.json | 24.5 | 119 | 23.8 | 107 | 1.03 |
| gsoc-2018.json | 26.1 | 94 | 24.6 | 89 | 1.06 |
| instruments.json | 28.7 | 129 | 27.4 | 122 | 1.05 |
| marine_ik.json | 37.1 | 163 | 38.4 | 149 | 0.97 |
| mesh.json | 34.1 | 160 | 35.6 | 147 | 0.96 |
| mesh.pretty.json | 24.6 | 126 | 25.4 | 115 | 0.97 |
| numbers.json | 31.4 | 130 | 27.9 | 122 | 1.13 |
| random.json | 44.5 | 196 | 41.7 | 179 | 1.07 |
| semanticscholar-corpus.json | 40.1 | 123 | 37.3 | 112 | 1.08 |
| tree-pretty.json | 27.2 | 128 | 27.8 | 120 | 0.98 |
| twitter.json | 29.6 | 139 | 29.6 | 128 | 1.00 |
| twitterescaped.json | 27.4 | 128 | 26.3 | 117 | 1.04 |
| update-center.json | 30.3 | 130 | 27.1 | 119 | 1.12 |
| moyenne géométrique | | | | | 1.03 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 71.5 | 370 | 54.7 | 268 | 1.31 |
| canada.json | 227.4 | 1271 | 192.5 | 962 | 1.18 |
| citm_catalog.json | 64.5 | 326 | 55.2 | 272 | 1.17 |
| github_events.json | 64.9 | 326 | 48.2 | 233 | 1.35 |
| gsoc-2018.json | 58.2 | 199 | 46.6 | 151 | 1.25 |
| instruments.json | 80.8 | 420 | 68.7 | 345 | 1.18 |
| marine_ik.json | 220.0 | 1090 | 193.6 | 854 | 1.14 |
| mesh.json | 215.6 | 1213 | 193.6 | 1009 | 1.11 |
| mesh.pretty.json | 135.8 | 714 | 116.6 | 559 | 1.16 |
| numbers.json | 196.6 | 1043 | 172.7 | 831 | 1.14 |
| random.json | 113.4 | 564 | 92.7 | 451 | 1.22 |
| semanticscholar-corpus.json | 97.5 | 359 | 78.4 | 254 | 1.24 |
| tree-pretty.json | 77.8 | 390 | 63.3 | 318 | 1.23 |
| twitter.json | 76.8 | 348 | 57.2 | 266 | 1.34 |
| twitterescaped.json | 102.4 | 452 | 87.2 | 413 | 1.17 |
| update-center.json | 97.4 | 401 | 73.0 | 299 | 1.33 |
| moyenne géométrique | | | | | 1.22 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 55.7 | 255 | 42.0 | 186 | 1.32 |
| citm_catalog.json | 39.3 | 199 | 34.4 | 162 | 1.14 |
| moyenne géométrique | | | | | 1.23 |

### E-core (cpu 8)

Étage 1 (positions, UTF-8 vérifié)

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 54.7 | 127 | 41.0 | 114 | 1.33 |
| canada.json | 57.7 | 136 | 51.4 | 128 | 1.12 |
| citm_catalog.json | 48.7 | 123 | 39.7 | 111 | 1.23 |
| github_events.json | 48.4 | 119 | 36.7 | 107 | 1.32 |
| gsoc-2018.json | 40.7 | 94 | 36.0 | 89 | 1.13 |
| instruments.json | 55.1 | 129 | 45.9 | 122 | 1.20 |
| marine_ik.json | 66.5 | 163 | 68.8 | 149 | 0.97 |
| mesh.json | 63.7 | 160 | 65.4 | 147 | 0.97 |
| mesh.pretty.json | 49.8 | 126 | 42.6 | 115 | 1.17 |
| numbers.json | 55.6 | 130 | 46.0 | 122 | 1.21 |
| random.json | 80.8 | 196 | 73.5 | 179 | 1.10 |
| semanticscholar-corpus.json | 57.4 | 123 | 52.8 | 112 | 1.09 |
| tree-pretty.json | 53.3 | 128 | 44.2 | 120 | 1.21 |
| twitter.json | 57.1 | 139 | 49.7 | 128 | 1.15 |
| twitterescaped.json | 50.2 | 128 | 45.3 | 117 | 1.11 |
| update-center.json | 59.0 | 130 | 51.6 | 119 | 1.14 |
| moyenne géométrique | | | | | 1.15 |

Document entier : bande de cpu-lang contre DOM de simdjson

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| apache_builds.json | 123.0 | 370 | 81.3 | 268 | 1.51 |
| canada.json | 378.2 | 1271 | 271.5 | 962 | 1.39 |
| citm_catalog.json | 107.8 | 326 | 81.9 | 272 | 1.32 |
| github_events.json | 114.7 | 326 | 76.6 | 233 | 1.50 |
| gsoc-2018.json | 83.6 | 199 | 64.6 | 151 | 1.29 |
| instruments.json | 138.0 | 420 | 103.6 | 345 | 1.33 |
| marine_ik.json | 340.7 | 1090 | 287.3 | 854 | 1.19 |
| mesh.json | 368.8 | 1213 | 325.5 | 1009 | 1.13 |
| mesh.pretty.json | 229.2 | 714 | 179.2 | 559 | 1.28 |
| numbers.json | 317.0 | 1043 | 242.7 | 831 | 1.31 |
| random.json | 184.1 | 564 | 146.8 | 451 | 1.25 |
| semanticscholar-corpus.json | 141.1 | 359 | 110.3 | 254 | 1.28 |
| tree-pretty.json | 130.0 | 390 | 99.3 | 318 | 1.31 |
| twitter.json | 121.7 | 348 | 93.2 | 266 | 1.31 |
| twitterescaped.json | 151.0 | 452 | 140.9 | 413 | 1.07 |
| update-center.json | 145.5 | 401 | 109.6 | 299 | 1.33 |
| moyenne géométrique | | | | | 1.30 |

Lecture selon un schéma contre On-Demand

| fichier | cpu-lang c/64 o | instr/64 o | simdjson c/64 o | instr/64 o | rapport |
|---|---:|---:|---:|---:|---:|
| twitter.json | 89.3 | 255 | 64.7 | 186 | 1.38 |
| citm_catalog.json | 67.4 | 199 | 53.2 | 162 | 1.27 |
| moyenne géométrique | | | | | 1.32 |
