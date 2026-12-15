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
| `hit_small` | 152 978 | 194 949 | 189 844 | 0.81 | <= 1.1 ✔ |
| `miss_small` | 160 337 | 199 302 | 201 441 | 0.80 | <= 1.1 ✔ |
| `miss_fresh` | 2 048 362 | 4 386 276 | 4 375 114 | 0.47 | <= 0.8 ✔ |
| `miss_half` | 147 674 | 152 411 | 153 652 | 0.97 | <= 1.3 ✔ |
| `hit_large` | 207 032 | 444 448 | 470 926 | 0.47 | <= 0.8 ✔ |
| `miss_large` | 203 174 | 691 062 | 703 835 | 0.29 | <= 0.8 ✔ |
| `fill_u64` | 90 959 | 294 925 | 282 719 | 0.32 | <= 0.6 ✔ |
| `churn_u64` | 254 484 | 689 744 | 677 706 | 0.38 | <= 0.6 ✔ |
<!-- fin map · Golden Cove -->

<!-- map · Gracemont -->
### map · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `hit_small` | 201 553 | 329 977 | 333 035 | 0.61 | <= 0.9 ✔ |
| `miss_small` | 240 884 | 346 649 | 345 478 | 0.70 | <= 0.95 ✔ |
| `miss_fresh` | 2 593 012 | 6 679 069 | 6 736 669 | 0.39 | <= 0.8 ✔ |
| `miss_half` | 191 066 | 258 272 | 258 938 | 0.74 | <= 1 ✔ |
| `hit_large` | 339 853 | 929 044 | 940 138 | 0.37 | <= 0.8 ✔ |
| `miss_large` | 269 669 | 996 165 | 1 020 018 | 0.27 | <= 0.8 ✔ |
| `fill_u64` | 121 753 | 435 670 | 443 794 | 0.28 | <= 0.6 ✔ |
| `churn_u64` | 353 304 | 1 138 939 | 1 124 154 | 0.31 | <= 0.6 ✔ |
<!-- fin map · Gracemont -->
