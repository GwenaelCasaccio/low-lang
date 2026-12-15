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
| `sum_f32` | 12 233 | 129 329 | 22 696 | 0.54 | <= 0.75 ✔ |
| `sum_f64` | 20 889 | 129 271 | 32 345 | 0.65 | <= 0.75 ✔ |
| `sum_u64` | 21 227 | 66 331 | 24 621 | 0.86 | <= 1.2 ✔ |
| `dot_f32` | 17 821 | 129 319 | 21 796 | 0.82 | <= 1.25 ✔ |
| `max_f32` | 12 386 | 257 122 | 32 240 | 0.38 | <= 0.5 ✔ |
| `min_f32` | 11 330 | 256 366 | 32 287 | 0.35 | <= 0.5 ✔ |
<!-- fin std.reduce · Golden Cove -->

<!-- std.reduce · Gracemont -->
### std.reduce · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `sum_f32` | 11 385 | 195 903 | 24 516 | 0.46 | <= 0.75 ✔ |
| `sum_f64` | 22 248 | 195 890 | 48 991 | 0.45 | <= 0.75 ✔ |
| `sum_u64` | 22 630 | 89 056 | 27 924 | 0.81 | <= 1.2 ✔ |
| `dot_f32` | 22 608 | 195 919 | 24 533 | 0.92 | <= 1.25 ✔ |
| `max_f32` | 10 279 | 195 920 | 25 664 | 0.40 | <= 0.5 ✔ |
| `min_f32` | 10 230 | 195 866 | 25 664 | 0.40 | <= 0.5 ✔ |
<!-- fin std.reduce · Gracemont -->

<!-- std.vec · Golden Cove -->
### std.vec · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `add_f32` | 22 991 | 125 968 | 25 511 | 0.90 | <= 1.3 ✔ |
| `mul_f32` | 24 512 | 113 523 | 23 849 | 1.03 | <= 1.3 ✔ |
| `fma_f32` | 25 130 | 169 384 | 25 779 | 0.97 | <= 1.3 ✔ |
| `copy_f32` | 18 409 | 86 281 | 18 435 | 1.00 | <= 1.3 ✔ |
| `add_f64` | 77 918 | 126 523 | 78 717 | 0.99 | <= 1.3 ✔ |
<!-- fin std.vec · Golden Cove -->

<!-- std.vec · Gracemont -->
### std.vec · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `add_f32` | 33 449 | 78 563 | 33 423 | 1.00 | <= 1.3 ✔ |
| `mul_f32` | 33 504 | 79 141 | 33 424 | 1.00 | <= 1.3 ✔ |
| `fma_f32` | 35 735 | 102 539 | 35 876 | 1.00 | <= 1.3 ✔ |
| `copy_f32` | 28 634 | 73 466 | 28 617 | 1.00 | <= 1.3 ✔ |
| `add_f64` | 72 024 | 91 636 | 72 457 | 0.99 | <= 1.3 ✔ |
<!-- fin std.vec · Gracemont -->

<!-- std.mem · Golden Cove -->
### std.mem · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `copy_u8` | 5 402 | 96 232 | 5 424 | 1.00 | <= 1.25 ✔ |
| `fill_bytes` | 4 465 | 5 567 | 4 545 | 0.98 | <= 1.25 ✔ |
<!-- fin std.mem · Golden Cove -->

<!-- std.mem · Gracemont -->
### std.mem · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `copy_u8` | 7 024 | 67 381 | 7 029 | 1.00 | <= 1.25 ✔ |
| `fill_bytes` | 6 327 | 6 434 | 5 762 | 1.10 | <= 1.25 ✔ |
<!-- fin std.mem · Gracemont -->

<!-- std.str · Golden Cove -->
### std.str · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : a.len=65536, b.len=65536, s.len=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `str_eq` | 6 352 | 65 268 | 6 935 | 0.92 | <= 1.25 ✔ |
| `str_hash` | 260 945 | 260 805 | 260 969 | 1.00 | <= 1.1 ✔ |
| `str_find` | 3 832 | 65 231 | 4 393 | 0.87 | <= 1.25 ✔ |
<!-- fin std.str · Golden Cove -->

<!-- std.str · Gracemont -->
### std.str · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : a.len=65536, b.len=65536, s.len=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `str_eq` | 6 243 | 85 976 | 6 675 | 0.94 | <= 1.25 ✔ |
| `str_hash` | 391 703 | 391 812 | 391 879 | 1.00 | <= 1.1 ✔ |
| `str_find` | 5 154 | 78 299 | 4 893 | 1.05 | <= 1.25 ✔ |
<!-- fin std.str · Gracemont -->

<!-- std.alloc · Golden Cove -->
### std.alloc · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `heap_churn` | 10 015 | 21 804 | 21 717 | 0.46 | <= 0.75 ✔ |
<!-- fin std.alloc · Golden Cove -->

<!-- std.alloc · Gracemont -->
### std.alloc · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `heap_churn` | 13 051 | 23 873 | 23 878 | 0.55 | <= 0.75 ✔ |
<!-- fin std.alloc · Gracemont -->

<!-- mem_glibc · Golden Cove -->
### mem_glibc · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `copy_16` | 18 875 | 14 045 | 14 103 | 1.34 | <= 1.7 ✔ |
| `fill_16` | 21 582 | 14 730 | 14 778 | 1.47 | <= 1.9 ✔ |
| `compare_16` | 28 498 | 24 665 | 26 872 | 1.16 | <= 1.9 ✔ |
| `find_16` | 32 625 | 24 464 | 24 389 | 1.34 | <= 2.1 ✔ |
| `copy_256` | 8 589 | 8 609 | 8 570 | 1.00 | <= 1.4 ✔ |
| `fill_256` | 8 519 | 7 955 | 7 377 | 1.15 | <= 1.5 ✔ |
| `compare_256` | 17 181 | 14 942 | 14 834 | 1.16 | <= 1.9 ✔ |
| `find_256` | 17 184 | 16 720 | 16 673 | 1.03 | <= 1.7 ✔ |
| `copy_4k` | 14 121 | 12 374 | 12 367 | 1.14 | <= 1.5 ✔ |
| `fill_4k` | 13 698 | 10 787 | 10 776 | 1.27 | <= 1.6 ✔ |
| `compare_4k` | 24 884 | 26 047 | 22 231 | 1.12 | <= 1.5 ✔ |
| `find_4k` | 20 876 | 17 627 | 20 677 | 1.18 | <= 1.5 ✔ |
| `copy_1m` | 145 575 | 148 552 | 145 192 | 1.00 | <= 1.3 ✔ |
| `fill_1m` | 76 983 | 74 153 | 74 275 | 1.04 | <= 1.3 ✔ |
| `compare_1m` | 104 404 | 103 994 | 104 396 | 1.00 | <= 1.3 ✔ |
| `find_1m` | 44 891 | 44 735 | 44 393 | 1.01 | <= 1.3 ✔ |
<!-- fin mem_glibc · Golden Cove -->

<!-- mem_glibc · Gracemont -->
### mem_glibc · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `copy_16` | 24 449 | 40 757 | 44 850 | 0.60 | <= 1.7 ✔ |
| `fill_16` | 28 538 | 44 834 | 44 851 | 0.64 | <= 1.9 ✔ |
| `compare_16` | 40 792 | 44 843 | 40 770 | 1.00 | <= 1.9 ✔ |
| `find_16` | 44 857 | 44 830 | 44 792 | 1.00 | <= 2.1 ✔ |
| `copy_256` | 13 263 | 12 249 | 13 244 | 1.08 | <= 1.4 ✔ |
| `fill_256` | 11 226 | 12 220 | 12 228 | 0.92 | <= 1.3 ✔ |
| `compare_256` | 25 496 | 17 347 | 17 349 | 1.47 | <= 1.9 ✔ |
| `find_256` | 24 476 | 18 406 | 18 407 | 1.33 | <= 1.7 ✔ |
| `copy_4k` | 19 375 | 38 872 | 38 885 | 0.50 | <= 1.5 ✔ |
| `fill_4k` | 17 201 | 38 681 | 38 702 | 0.44 | <= 1.6 ✔ |
| `compare_4k` | 36 943 | 32 756 | 32 764 | 1.13 | <= 1.5 ✔ |
| `find_4k` | 26 006 | 23 318 | 23 316 | 1.12 | <= 1.5 ✔ |
| `copy_1m` | 138 674 | 140 535 | 139 790 | 0.99 | <= 1.3 ✔ |
| `fill_1m` | 116 648 | 117 000 | 116 848 | 1.00 | <= 1.3 ✔ |
| `compare_1m` | 112 568 | 113 354 | 113 351 | 0.99 | <= 1.3 ✔ |
| `find_1m` | 49 946 | 48 074 | 48 099 | 1.04 | <= 1.3 ✔ |
<!-- fin mem_glibc · Gracemont -->
