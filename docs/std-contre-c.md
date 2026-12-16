# La std contre C

Chaque fonction de la std, mesurée contre son équivalent C (`lib/std/ref/<module>.c`, même nom,
même signature), sur ses `@data`, par le même harnais, sur le même CPU, tour à tour (le meilleur
de 3 de chaque côté). Deux C : gcc -O2 pour la machine, ce qu'un programmeur C obtient sans
rien demander, et gcc -O3 -ffast-math, C autorisé à réordonner une somme ou un max comme
cpu-lang l'écrit dans son source. Le rapport est cpu-lang / le meilleur des deux : sous 1,
cpu-lang est plus rapide. Un contrat `@expect(vs_c <= r)` avant `fn` le borne ; la CI native le vérifie.

Régénérer une section : `cpu-lang bench src/cpu_lang/lib/std/<module>.cl --against --markdown
docs/std-contre-c.md` (`--uarch all` : chaque type de cœur de la machine).

<!-- std.reduce · Golden Cove -->
### std.reduce · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `sum_f32` | 9 380 | 130 395 | 22 783 | 0.41 | <= 0.75 ✔ |
| `sum_f64` | 12 702 | 130 427 | 32 598 | 0.39 | <= 0.75 ✔ |
| `sum_u64` | 16 787 | 65 233 | 23 305 | 0.72 | <= 1.2 ✔ |
| `sum_u32` | 9 807 | 11 792 | 12 529 | 0.83 | <= 1.25 ✔ |
| `dot_f32` | 16 981 | 130 396 | 21 237 | 0.80 | <= 1.25 ✔ |
| `max_f32` | 9 484 | 260 665 | 32 595 | 0.29 | <= 0.5 ✔ |
| `min_f32` | 9 389 | 260 609 | 32 583 | 0.29 | <= 0.5 ✔ |
<!-- fin std.reduce · Golden Cove -->

<!-- std.reduce · Gracemont -->
### std.reduce · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `sum_f32` | 11 353 | 195 830 | 24 438 | 0.46 | <= 0.75 ✔ |
| `sum_f64` | 22 637 | 195 448 | 48 955 | 0.46 | <= 0.75 ✔ |
| `sum_u64` | 22 642 | 88 936 | 27 905 | 0.81 | <= 1.2 ✔ |
| `sum_u32` | 11 244 | 13 982 | 13 955 | 0.81 | <= 1.25 ✔ |
| `dot_f32` | 22 767 | 195 889 | 24 533 | 0.93 | <= 1.25 ✔ |
| `max_f32` | 10 261 | 195 679 | 25 643 | 0.40 | <= 0.5 ✔ |
| `min_f32` | 10 273 | 195 894 | 25 660 | 0.40 | <= 0.5 ✔ |
<!-- fin std.reduce · Gracemont -->

<!-- std.vec · Golden Cove -->
### std.vec · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `add_f32` | 23 986 | 71 225 | 26 505 | 0.90 | <= 1.3 ✔ |
| `mul_f32` | 33 144 | 77 269 | 29 728 | 1.11 | <= 1.3 ✔ |
| `fma_f32` | 33 215 | 94 490 | 28 790 | 1.15 | <= 1.3 ✔ |
| `copy_f32` | 21 325 | 44 551 | 21 522 | 0.99 | <= 1.3 ✔ |
| `add_f64` | 84 233 | 100 226 | 82 998 | 1.01 | <= 1.3 ✔ |
<!-- fin std.vec · Golden Cove -->

<!-- std.vec · Gracemont -->
### std.vec · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `add_f32` | 33 341 | 78 662 | 33 389 | 1.00 | <= 1.3 ✔ |
| `mul_f32` | 33 398 | 78 594 | 33 426 | 1.00 | <= 1.3 ✔ |
| `fma_f32` | 35 883 | 102 561 | 35 886 | 1.00 | <= 1.3 ✔ |
| `copy_f32` | 28 527 | 73 478 | 28 620 | 1.00 | <= 1.3 ✔ |
| `add_f64` | 68 375 | 90 160 | 68 463 | 1.00 | <= 1.3 ✔ |
<!-- fin std.vec · Gracemont -->

<!-- std.mem · Golden Cove -->
### std.mem · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `copy_u8` | 5 427 | 43 507 | 5 237 | 1.04 | <= 1.25 ✔ |
| `fill_bytes` | 4 572 | 5 391 | 4 553 | 1.00 | <= 1.25 ✔ |
<!-- fin std.mem · Golden Cove -->

<!-- std.mem · Gracemont -->
### std.mem · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `copy_u8` | 7 019 | 67 392 | 7 050 | 1.00 | <= 1.25 ✔ |
| `fill_bytes` | 6 362 | 6 393 | 5 734 | 1.11 | <= 1.25 ✔ |
<!-- fin std.mem · Gracemont -->

<!-- std.str · Golden Cove -->
### std.str · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : a.len=65536, b.len=65536, s.len=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `str_eq` | 6 336 | 65 211 | 6 966 | 0.91 | <= 1.25 ✔ |
| `str_hash` | 260 908 | 260 928 | 260 869 | 1.00 | <= 1.1 ✔ |
| `str_find` | 3 854 | 65 230 | 4 470 | 0.86 | <= 1.25 ✔ |
<!-- fin std.str · Golden Cove -->

<!-- std.str · Gracemont -->
### std.str · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : a.len=65536, b.len=65536, s.len=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `str_eq` | 6 241 | 85 898 | 6 681 | 0.93 | <= 1.25 ✔ |
| `str_hash` | 391 786 | 391 783 | 391 819 | 1.00 | <= 1.1 ✔ |
| `str_find` | 5 153 | 78 230 | 4 866 | 1.06 | <= 1.25 ✔ |
<!-- fin std.str · Gracemont -->

<!-- std.alloc · Golden Cove -->
### std.alloc · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `heap_churn` | 9 902 | 21 893 | 21 837 | 0.45 | <= 0.75 ✔ |
<!-- fin std.alloc · Golden Cove -->

<!-- std.alloc · Gracemont -->
### std.alloc · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `heap_churn` | 13 054 | 23 876 | 23 872 | 0.55 | <= 0.75 ✔ |
<!-- fin std.alloc · Gracemont -->

<!-- mem_glibc · Golden Cove -->
### mem_glibc · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `copy_16` | 11 414 | 14 044 | 14 083 | 0.81 | <= 1.2 ✔ |
| `fill_16` | 16 026 | 14 666 | 14 652 | 1.09 | <= 1.5 ✔ |
| `compare_16` | 26 509 | 22 430 | 22 403 | 1.18 | <= 1.9 ✔ |
| `find_16` | 32 564 | 24 436 | 24 432 | 1.33 | <= 2.1 ✔ |
| `copy_256` | 8 513 | 8 572 | 8 575 | 0.99 | <= 1.4 ✔ |
| `fill_256` | 8 495 | 7 960 | 7 360 | 1.15 | <= 1.5 ✔ |
| `compare_256` | 17 089 | 14 696 | 14 691 | 1.16 | <= 1.9 ✔ |
| `find_256` | 17 096 | 16 716 | 16 678 | 1.03 | <= 1.7 ✔ |
| `copy_4k` | 13 670 | 12 281 | 12 266 | 1.11 | <= 1.5 ✔ |
| `fill_4k` | 11 442 | 10 780 | 10 782 | 1.06 | <= 1.6 ✔ |
| `compare_4k` | 24 160 | 26 077 | 22 206 | 1.09 | <= 1.5 ✔ |
| `find_4k` | 20 715 | 20 698 | 20 649 | 1.00 | <= 1.5 ✔ |
| `copy_1m` | 148 080 | 149 090 | 149 192 | 0.99 | <= 1.3 ✔ |
| `fill_1m` | 76 113 | 73 247 | 72 621 | 1.05 | <= 1.3 ✔ |
| `compare_1m` | 103 413 | 103 272 | 102 943 | 1.00 | <= 1.3 ✔ |
| `find_1m` | 46 630 | 45 853 | 45 799 | 1.02 | <= 1.3 ✔ |
<!-- fin mem_glibc · Golden Cove -->

<!-- mem_glibc · Gracemont -->
### mem_glibc · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `copy_16` | 20 385 | 40 761 | 44 848 | 0.50 | <= 0.8 ✔ |
| `fill_16` | 24 463 | 44 837 | 44 853 | 0.55 | <= 0.9 ✔ |
| `compare_16` | 40 790 | 44 846 | 40 764 | 1.00 | <= 1.9 ✔ |
| `find_16` | 44 870 | 44 842 | 44 848 | 1.00 | <= 2.1 ✔ |
| `copy_256` | 12 244 | 12 248 | 13 250 | 1.00 | <= 1.4 ✔ |
| `fill_256` | 10 207 | 12 218 | 12 228 | 0.84 | <= 1.3 ✔ |
| `compare_256` | 25 495 | 17 347 | 17 349 | 1.47 | <= 1.9 ✔ |
| `find_256` | 24 476 | 18 403 | 18 408 | 1.33 | <= 1.7 ✔ |
| `copy_4k` | 19 122 | 38 875 | 38 882 | 0.49 | <= 1.5 ✔ |
| `fill_4k` | 16 449 | 38 698 | 38 710 | 0.43 | <= 1.6 ✔ |
| `compare_4k` | 36 947 | 32 751 | 32 762 | 1.13 | <= 1.5 ✔ |
| `find_4k` | 26 003 | 23 318 | 23 316 | 1.12 | <= 1.5 ✔ |
| `copy_1m` | 139 593 | 140 739 | 141 240 | 0.99 | <= 1.3 ✔ |
| `fill_1m` | 117 366 | 117 661 | 117 340 | 1.00 | <= 1.3 ✔ |
| `compare_1m` | 109 263 | 110 102 | 109 890 | 0.99 | <= 1.3 ✔ |
| `find_1m` | 49 940 | 48 147 | 48 219 | 1.04 | <= 1.3 ✔ |
<!-- fin mem_glibc · Gracemont -->

<!-- vec_closures · Golden Cove -->
### vec_closures · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `zip_add_f32` | 28 523 | 69 045 | 24 044 | 1.19 | <= 1.3 ✔ |
| `zip_add_f64` | 80 656 | 95 821 | 80 459 | 1.00 | <= 1.3 ✔ |
| `zip_xor_u32` | 27 465 | 69 511 | 24 738 | 1.11 | <= 1.3 ✔ |
| `map_scale_f32` | 18 374 | 65 064 | 18 861 | 0.97 | <= 1.3 ✔ |
| `scan_add_u64` | 66 758 | 67 079 | 66 043 | 1.01 | <= 1.3 ✔ |
| `scan_add_f32` | 130 099 | 129 970 | 129 962 | 1.00 | <= 1.3 ✔ |
<!-- fin vec_closures · Golden Cove -->

<!-- vec_closures · Gracemont -->
### vec_closures · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `zip_add_f32` | 33 428 | 78 998 | 33 352 | 1.00 | <= 1.3 ✔ |
| `zip_add_f64` | 72 374 | 91 191 | 72 950 | 0.99 | <= 1.3 ✔ |
| `zip_xor_u32` | 33 498 | 103 463 | 33 358 | 1.00 | <= 1.3 ✔ |
| `map_scale_f32` | 26 267 | 79 259 | 28 253 | 0.93 | <= 1.3 ✔ |
| `scan_add_u64` | 89 415 | 89 506 | 89 382 | 1.00 | <= 1.3 ✔ |
| `scan_add_f32` | 195 860 | 195 881 | 195 960 | 1.00 | <= 1.3 ✔ |
<!-- fin vec_closures · Gracemont -->

<!-- sort · Golden Cove -->
### sort · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `sort_random_u32` | 375 348 | 2 641 638 | 2 647 929 | 0.14 | <= 0.5 ✔ |
| `sort_random_u64` | 649 808 | 2 636 067 | 2 602 984 | 0.25 | <= 0.6 ✔ |
| `sort_random_f32` | 405 808 | 2 839 706 | 2 827 783 | 0.14 | <= 0.5 ✔ |
| `sort_sorted_u32` | 25 313 | 283 750 | 310 081 | 0.09 | <= 0.6 ✔ |
| `sort_by_random_u32` | 1 075 753 | 2 650 899 | 2 633 754 | 0.41 | <= 0.8 ✔ |
| `sort_by_few_u32` | 167 602 | 655 289 | 648 459 | 0.26 | <= 0.6 ✔ |
| `sort_by_sorted_u32` | 25 367 | 292 808 | 283 606 | 0.09 | <= 0.6 ✔ |
| `stable_random_u32` | 1 260 352 | 3 028 650 | 2 960 863 | 0.43 | <= 1 ✔ |
| `stable_sorted_u32` | 25 082 | 282 566 | 275 954 | 0.09 | <= 0.6 ✔ |
| `qsort_random_u32` | 1 086 788 | 4 536 265 | 4 530 853 | 0.24 | <= 0.6 ✔ |
<!-- fin sort · Golden Cove -->

<!-- sort · Gracemont -->
### sort · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `sort_random_u32` | 420 755 | 2 533 252 | 2 531 019 | 0.17 | <= 0.5 ✔ |
| `sort_random_u64` | 654 417 | 2 579 896 | 2 590 261 | 0.25 | <= 0.6 ✔ |
| `sort_random_f32` | 428 987 | 3 000 756 | 2 987 957 | 0.14 | <= 0.5 ✔ |
| `sort_sorted_u32` | 34 470 | 405 155 | 404 952 | 0.09 | <= 0.6 ✔ |
| `sort_by_random_u32` | 1 121 039 | 2 532 897 | 2 532 481 | 0.44 | <= 0.8 ✔ |
| `sort_by_few_u32` | 184 498 | 726 650 | 723 387 | 0.26 | <= 0.6 ✔ |
| `sort_by_sorted_u32` | 34 469 | 405 241 | 404 743 | 0.09 | <= 0.6 ✔ |
| `stable_random_u32` | 1 246 703 | 3 124 004 | 3 081 671 | 0.40 | <= 1 ✔ |
| `stable_sorted_u32` | 34 452 | 381 084 | 379 012 | 0.09 | <= 0.6 ✔ |
| `qsort_random_u32` | 1 110 444 | 5 006 697 | 5 024 031 | 0.22 | <= 0.6 ✔ |
<!-- fin sort · Gracemont -->

<!-- search · Golden Cove -->
### search · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `search_1k` | 990 811 | 5 894 916 | 6 088 658 | 0.17 | <= 0.8 ✔ |
| `search_64k` | 3 203 313 | 10 819 604 | 11 329 661 | 0.30 | <= 0.8 ✔ |
| `search_4m` | 3 746 660 | 7 316 845 | 7 482 420 | 0.51 | <= 0.9 ✔ |
| `partition_u32` | 46 094 | 215 592 | 173 538 | 0.27 | <= 0.8 ✔ |
| `unique_u32` | 40 842 | 59 672 | 26 793 | 1.52 | <= 1.9 ✔ |
| `unique_random_u32` | 40 797 | 260 011 | 155 051 | 0.26 | <= 0.8 ✔ |
| `reverse_u32` | 9 825 | 26 010 | 9 074 | 1.08 | <= 1.3 ✔ |
| `rotate_u32` | 10 879 | 46 062 | 11 901 | 0.91 | <= 1.3 ✔ |
<!-- fin search · Golden Cove -->

<!-- search · Gracemont -->
### search · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `search_1k` | 1 261 060 | 5 670 477 | 5 720 669 | 0.22 | <= 0.8 ✔ |
| `search_64k` | 4 812 924 | 11 808 381 | 11 874 665 | 0.41 | <= 0.8 ✔ |
| `search_4m` | 5 627 315 | 8 557 598 | 8 531 241 | 0.66 | <= 0.9 ✔ |
| `partition_u32` | 49 667 | 175 363 | 191 934 | 0.28 | <= 0.8 ✔ |
| `unique_u32` | 43 589 | 49 559 | 33 910 | 1.29 | <= 1.9 ✔ |
| `unique_random_u32` | 43 670 | 183 124 | 161 608 | 0.27 | <= 0.8 ✔ |
| `reverse_u32` | 12 893 | 24 694 | 12 646 | 1.02 | <= 1.3 ✔ |
| `rotate_u32` | 17 482 | 41 461 | 17 313 | 1.01 | <= 1.3 ✔ |
<!-- fin search · Gracemont -->

<!-- array · Golden Cove -->
### array · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `push_u64` | 8 671 | 16 682 | 8 110 | 1.07 | <= 1.4 ✔ |
| `push_f32` | 7 347 | 6 564 | 6 540 | 1.12 | <= 1.4 ✔ |
| `reserved_u64` | 3 866 | 9 820 | 4 450 | 0.87 | <= 1.7 ✔ |
| `grow_u64` | 23 638 | 25 262 | 15 399 | 1.54 | <= 1.9 ✔ |
| `extend_u64` | 9 152 | 7 970 | 6 010 | 1.52 | <= 2.4 ✔ |
| `pop_u64` | 15 192 | 20 823 | 9 252 | 1.64 | <= 2.1 ✔ |
<!-- fin array · Golden Cove -->

<!-- array · Gracemont -->
### array · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `push_u64` | 10 828 | 13 065 | 10 755 | 1.01 | <= 1.4 ✔ |
| `push_f32` | 8 876 | 8 472 | 8 495 | 1.05 | <= 1.4 ✔ |
| `reserved_u64` | 8 895 | 8 897 | 6 665 | 1.33 | <= 1.7 ✔ |
| `grow_u64` | 37 790 | 50 034 | 41 794 | 0.90 | <= 1.9 ✔ |
| `extend_u64` | 10 260 | 10 154 | 7 803 | 1.31 | <= 1.9 ✔ |
| `pop_u64` | 19 475 | 18 987 | 13 562 | 1.44 | <= 1.9 ✔ |
<!-- fin array · Gracemont -->

<!-- map · Golden Cove -->
### map · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `hit_small` | 162 494 | 187 204 | 186 218 | 0.87 | <= 1.1 ✔ |
| `miss_small` | 155 064 | 207 385 | 205 935 | 0.75 | <= 1.1 ✔ |
| `miss_fresh` | 1 849 182 | 4 389 516 | 4 373 306 | 0.42 | <= 0.8 ✔ |
| `miss_half` | 153 214 | 150 788 | 150 913 | 1.02 | <= 1.15 ✔ |
| `hit_large` | 248 828 | 479 294 | 470 526 | 0.53 | <= 0.8 ✔ |
| `miss_large` | 207 334 | 703 798 | 702 492 | 0.30 | <= 0.8 ✔ |
| `fill_u64` | 89 777 | 289 463 | 271 112 | 0.33 | <= 0.6 ✔ |
| `churn_u64` | 251 153 | 698 591 | 680 020 | 0.37 | <= 0.6 ✔ |
<!-- fin map · Golden Cove -->

<!-- map · Gracemont -->
### map · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `hit_small` | 226 622 | 328 937 | 331 490 | 0.69 | <= 0.9 ✔ |
| `miss_small` | 258 618 | 348 911 | 346 656 | 0.75 | <= 0.95 ✔ |
| `miss_fresh` | 2 482 504 | 6 666 940 | 6 736 466 | 0.37 | <= 0.8 ✔ |
| `miss_half` | 205 361 | 257 370 | 261 275 | 0.80 | <= 1 ✔ |
| `hit_large` | 362 284 | 933 689 | 926 437 | 0.39 | <= 0.8 ✔ |
| `miss_large` | 287 659 | 1 003 684 | 1 010 612 | 0.29 | <= 0.8 ✔ |
| `fill_u64` | 124 673 | 438 982 | 443 025 | 0.28 | <= 0.6 ✔ |
| `churn_u64` | 349 185 | 1 141 858 | 1 127 867 | 0.31 | <= 0.6 ✔ |
<!-- fin map · Gracemont -->

<!-- std.hash · Golden Cove -->
### std.hash · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `hash_bytes` | 9 408 | 9 128 | 9 369 | 1.03 | <= 1.2 ✔ |
<!-- fin std.hash · Golden Cove -->

<!-- std.hash · Gracemont -->
### std.hash · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `hash_bytes` | 12 955 | 13 441 | 11 935 | 1.09 | <= 1.2 ✔ |
<!-- fin std.hash · Gracemont -->

<!-- hash · Golden Cove -->
### hash · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `hash_8` | 44 111 | 33 411 | 33 505 | 1.32 | <= 1.6 ✔ |
| `hash_16` | 44 129 | 33 438 | 33 384 | 1.32 | <= 1.6 ✔ |
| `hash_32` | 49 083 | 29 184 | 29 148 | 1.68 | <= 2 ✔ |
| `hash_mixed` | 67 670 | 46 671 | 45 031 | 1.50 | <= 1.9 ✔ |
| `str_hit` | 518 678 | 562 777 | 486 601 | 1.07 | <= 1.3 ✔ |
| `str_miss` | 270 781 | 355 777 | 532 390 | 0.76 | <= 1 ✔ |
<!-- fin hash · Golden Cove -->

<!-- hash · Gracemont -->
### hash · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `hash_8` | 50 404 | 39 141 | 39 166 | 1.29 | <= 1.5 ✔ |
| `hash_16` | 50 506 | 39 239 | 39 241 | 1.29 | <= 1.5 ✔ |
| `hash_32` | 57 483 | 41 307 | 41 334 | 1.39 | <= 1.6 ✔ |
| `hash_mixed` | 136 066 | 72 388 | 73 924 | 1.88 | <= 2.1 ✔ |
| `str_hit` | 902 242 | 1 248 010 | 1 253 400 | 0.72 | <= 0.9 ✔ |
| `str_miss` | 452 930 | 1 084 763 | 1 080 677 | 0.42 | <= 0.6 ✔ |
<!-- fin hash · Gracemont -->

<!-- string · Golden Cove -->
### string · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `string_words` | 141 805 | 52 944 | 53 113 | 2.68 | <= 3.2 ✔ |
| `string_names` | 142 119 | 210 740 | 210 780 | 0.67 | <= 0.75 ✔ |
| `string_lines` | 145 353 | 241 201 | 236 645 | 0.61 | <= 0.85 ✔ |
| `string_pushes` | 54 857 | 50 578 | 50 211 | 1.09 | <= 1.3 ✔ |
| `string_concat` | 115 618 | 87 880 | 73 649 | 1.57 | <= 2 ✔ |
| `string_read` | 11 952 | 8 647 | 8 688 | 1.38 | <= 1.7 ✔ |
| `small_words` | 45 385 | 54 640 | 53 778 | 0.84 | <= 1.1 ✔ |
| `small_names` | 38 962 | 212 778 | 210 981 | 0.18 | <= 0.25 ✔ |
| `small_lines` | 163 836 | 239 309 | 246 213 | 0.68 | <= 0.95 ✔ |
| `small_pushes` | 91 066 | 51 918 | 51 341 | 1.77 | <= 2.2 ✔ |
| `small_concat` | 115 368 | 76 188 | 78 677 | 1.51 | <= 2 ✔ |
| `small_read` | 9 592 | 8 663 | 7 598 | 1.26 | <= 1.6 ✔ |
<!-- fin string · Golden Cove -->

<!-- string · Gracemont -->
### string · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `string_words` | 141 299 | 55 174 | 55 291 | 2.56 | <= 3 ✔ |
| `string_names` | 131 766 | 266 329 | 266 324 | 0.49 | <= 0.65 ✔ |
| `string_lines` | 146 114 | 319 305 | 313 272 | 0.47 | <= 0.65 ✔ |
| `string_pushes` | 60 500 | 57 302 | 57 297 | 1.06 | <= 1.3 ✔ |
| `string_concat` | 129 273 | 97 430 | 95 697 | 1.35 | <= 1.8 ✔ |
| `string_read` | 14 140 | 10 805 | 10 784 | 1.31 | <= 1.6 ✔ |
| `small_words` | 70 250 | 55 187 | 55 280 | 1.27 | <= 1.6 ✔ |
| `small_names` | 71 830 | 266 353 | 266 400 | 0.27 | <= 0.4 ✔ |
| `small_lines` | 166 466 | 321 812 | 318 890 | 0.52 | <= 0.75 ✔ |
| `small_pushes` | 132 442 | 57 321 | 57 308 | 2.31 | <= 2.8 ✔ |
| `small_concat` | 129 800 | 94 940 | 95 230 | 1.37 | <= 1.8 ✔ |
| `small_read` | 13 619 | 10 795 | 10 807 | 1.26 | <= 1.6 ✔ |
<!-- fin string · Gracemont -->

<!-- num · Golden Cove -->
### num · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `write_short` | 29 170 | 40 789 | 30 010 | 0.97 | <= 1.2 ✔ |
| `write_eight` | 29 067 | 56 062 | 43 906 | 0.66 | <= 0.85 ✔ |
| `write_mixed` | 48 234 | 67 248 | 54 925 | 0.88 | <= 1.1 ✔ |
| `write_long` | 80 877 | 126 710 | 113 187 | 0.71 | <= 0.9 ✔ |
| `read_short` | 36 235 | 34 026 | 35 620 | 1.06 | <= 1.35 ✔ |
| `read_eight` | 26 655 | 45 800 | 44 123 | 0.60 | <= 0.8 ✔ |
| `read_mixed` | 55 470 | 90 559 | 93 809 | 0.61 | <= 0.95 ✔ |
| `read_long` | 91 467 | 115 912 | 99 171 | 0.92 | <= 1 ✔ |
<!-- fin num · Golden Cove -->

<!-- num · Gracemont -->
### num · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `write_short` | 45 600 | 51 546 | 45 914 | 0.99 | <= 1.2 ✔ |
| `write_eight` | 45 649 | 75 573 | 61 312 | 0.74 | <= 0.95 ✔ |
| `write_mixed` | 76 155 | 97 945 | 83 877 | 0.91 | <= 1.15 ✔ |
| `write_long` | 124 735 | 159 343 | 146 424 | 0.85 | <= 1.05 ✔ |
| `read_short` | 45 409 | 35 346 | 35 272 | 1.29 | <= 1.5 ✔ |
| `read_eight` | 30 693 | 48 054 | 48 038 | 0.64 | <= 1.35 ✔ |
| `read_mixed` | 80 308 | 89 875 | 82 163 | 0.98 | <= 1.25 ✔ |
| `read_long` | 119 394 | 118 152 | 119 583 | 1.01 | <= 1.25 ✔ |
<!-- fin num · Gracemont -->

<!-- float · Golden Cove -->
### float · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `money` | 219 246 | 347 461 | 339 266 | 0.65 | <= 0.85 ✔ |
| `unit` | 487 530 | 458 530 | 457 365 | 1.07 | <= 1.2 ✔ |
| `wide` | 526 820 | 594 204 | 587 142 | 0.90 | <= 1.05 ✔ |
| `many` | 608 579 | 973 612 | 971 212 | 0.63 | <= 0.85 ✔ |
| `money_f32` | 266 882 | 347 497 | 354 340 | 0.77 | <= 0.95 ✔ |
| `unit_f32` | 541 800 | 458 412 | 457 618 | 1.18 | <= 1.35 ✔ |
| `money_strtod` | 218 993 | 1 513 137 | 1 521 758 | 0.14 | <= 0.35 ✔ |
| `unit_strtod` | 487 797 | 2 497 363 | 2 507 773 | 0.20 | <= 0.35 ✔ |
| `wide_strtod` | 526 498 | 4 953 076 | 4 943 872 | 0.11 | <= 0.35 ✔ |
| `many_strtod` | 609 617 | 2 895 392 | 2 893 624 | 0.21 | <= 0.35 ✔ |
| `write_money` | 613 178 | 1 308 159 | 1 294 181 | 0.47 | <= 0.6 ✔ |
| `write_money_printf` | 150 400 | 1 812 445 | 1 748 140 | 0.09 | <= 0.2 ✔ |
| `write_unit` | 550 710 | 1 087 316 | 1 082 949 | 0.51 | <= 0.65 ✔ |
| `write_unit_printf` | 135 542 | 1 027 125 | 1 029 026 | 0.13 | <= 0.2 ✔ |
| `write_wide` | 715 264 | 1 184 156 | 1 182 373 | 0.60 | <= 0.75 ✔ |
| `write_wide_printf` | 174 999 | 3 007 949 | 3 010 979 | 0.06 | <= 0.2 ✔ |
| `write_whole` | 151 713 | 517 130 | 516 754 | 0.29 | <= 0.45 ✔ |
| `write_whole_printf` | 37 848 | 1 221 105 | 1 218 866 | 0.03 | <= 0.2 ✔ |
| `write_money_f32` | 504 663 | 882 156 | 883 483 | 0.57 | <= 0.66 ✔ |
| `write_unit_f32` | 454 555 | 932 242 | 949 547 | 0.49 | <= 0.56 ✔ |
| `write_wide_f32` | 580 631 | 1 034 278 | 1 037 289 | 0.56 | <= 0.64 ✔ |
<!-- fin float · Golden Cove -->

<!-- float · Gracemont -->
### float · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `money` | 323 879 | 429 710 | 438 494 | 0.75 | <= 0.85 ✔ |
| `unit` | 640 323 | 636 542 | 643 274 | 1.01 | <= 1.12 ✔ |
| `wide` | 791 043 | 828 879 | 832 918 | 0.95 | <= 1.08 ✔ |
| `many` | 887 166 | 1 145 906 | 1 149 862 | 0.77 | <= 0.88 ✔ |
| `money_f32` | 407 249 | 421 257 | 429 151 | 0.97 | <= 1.12 ✔ |
| `unit_f32` | 726 566 | 604 017 | 608 715 | 1.20 | <= 1.35 ✔ |
| `money_strtod` | 323 852 | 2 138 117 | 2 139 304 | 0.15 | <= 0.35 ✔ |
| `unit_strtod` | 640 267 | 3 246 366 | 3 245 144 | 0.20 | <= 0.35 ✔ |
| `wide_strtod` | 791 209 | 6 368 641 | 6 375 992 | 0.12 | <= 0.35 ✔ |
| `many_strtod` | 887 309 | 3 746 425 | 3 741 828 | 0.24 | <= 0.35 ✔ |
| `write_money` | 1 036 702 | 1 943 603 | 1 906 035 | 0.54 | <= 0.68 ✔ |
| `write_money_printf` | 259 090 | 2 179 298 | 2 119 669 | 0.12 | <= 0.25 ✔ |
| `write_unit` | 932 768 | 1 504 337 | 1 494 772 | 0.62 | <= 0.76 ✔ |
| `write_unit_printf` | 232 615 | 1 376 626 | 1 380 190 | 0.17 | <= 0.25 ✔ |
| `write_wide` | 1 126 415 | 1 680 687 | 1 677 605 | 0.67 | <= 0.82 ✔ |
| `write_wide_printf` | 281 139 | 4 340 253 | 4 363 582 | 0.06 | <= 0.25 ✔ |
| `write_whole` | 255 268 | 697 145 | 698 094 | 0.37 | <= 0.47 ✔ |
| `write_whole_printf` | 63 805 | 1 402 180 | 1 402 111 | 0.05 | <= 0.25 ✔ |
| `write_money_f32` | 814 609 | 1 155 223 | 1 157 990 | 0.71 | <= 0.8 ✔ |
| `write_unit_f32` | 754 534 | 1 185 050 | 1 181 804 | 0.64 | <= 0.74 ✔ |
| `write_wide_f32` | 979 699 | 1 349 866 | 1 348 460 | 0.73 | <= 0.84 ✔ |
<!-- fin float · Gracemont -->

<!-- io · Golden Cove -->
### io · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `ints_fwrite` | 551 851 | 1 091 615 | 1 105 127 | 0.51 | <= 0.8 ✔ |
| `ints_printf` | 545 948 | 3 619 668 | 3 597 825 | 0.15 | <= 0.35 ✔ |
| `floats_printf` | 1 600 532 | 18 743 079 | 18 238 398 | 0.09 | <= 0.25 ✔ |
| `lines_getline` | 873 073 | 1 493 448 | 1 506 674 | 0.58 | <= 0.85 ✔ |
<!-- fin io · Golden Cove -->

<!-- io · Gracemont -->
### io · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `ints_fwrite` | 1 033 806 | 1 863 569 | 1 868 049 | 0.55 | <= 0.8 ✔ |
| `ints_printf` | 1 063 102 | 4 709 126 | 4 688 889 | 0.23 | <= 0.35 ✔ |
| `floats_printf` | 2 765 218 | 22 103 922 | 21 956 262 | 0.13 | <= 0.25 ✔ |
| `lines_getline` | 1 018 695 | 1 767 861 | 1 765 112 | 0.58 | <= 0.85 ✔ |
<!-- fin io · Gracemont -->
