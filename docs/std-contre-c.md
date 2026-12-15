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
| `sum_f32` | 9 334 | 130 334 | 23 063 | 0.40 | <= 0.75 ✔ |
| `sum_f64` | 18 810 | 130 361 | 32 613 | 0.58 | <= 0.75 ✔ |
| `sum_u64` | 19 603 | 65 090 | 23 483 | 0.83 | <= 1.2 ✔ |
| `dot_f32` | 16 874 | 130 915 | 20 514 | 0.82 | <= 1.25 ✔ |
| `max_f32` | 9 332 | 260 925 | 32 659 | 0.29 | <= 0.5 ✔ |
| `min_f32` | 9 362 | 260 875 | 32 746 | 0.29 | <= 0.5 ✔ |
<!-- fin std.reduce · Golden Cove -->

<!-- std.reduce · Gracemont -->
### std.reduce · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `sum_f32` | 11 402 | 195 939 | 24 522 | 0.46 | <= 0.75 ✔ |
| `sum_f64` | 22 634 | 195 939 | 48 980 | 0.46 | <= 0.75 ✔ |
| `sum_u64` | 22 675 | 89 021 | 27 921 | 0.81 | <= 1.2 ✔ |
| `dot_f32` | 22 679 | 195 963 | 24 524 | 0.92 | <= 1.25 ✔ |
| `max_f32` | 10 332 | 195 927 | 25 668 | 0.40 | <= 0.5 ✔ |
| `min_f32` | 10 292 | 195 948 | 25 664 | 0.40 | <= 0.5 ✔ |
<!-- fin std.reduce · Gracemont -->

<!-- std.vec · Golden Cove -->
### std.vec · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `add_f32` | 26 346 | 68 334 | 24 560 | 1.07 | <= 1.3 ✔ |
| `mul_f32` | 22 571 | 71 837 | 24 902 | 0.91 | <= 1.3 ✔ |
| `fma_f32` | 26 684 | 91 798 | 26 045 | 1.02 | <= 1.3 ✔ |
| `copy_f32` | 21 551 | 48 045 | 22 926 | 0.94 | <= 1.3 ✔ |
| `add_f64` | 80 022 | 94 623 | 78 890 | 1.01 | <= 1.3 ✔ |
<!-- fin std.vec · Golden Cove -->

<!-- std.vec · Gracemont -->
### std.vec · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `add_f32` | 33 485 | 78 844 | 33 382 | 1.00 | <= 1.3 ✔ |
| `mul_f32` | 33 521 | 78 777 | 33 358 | 1.00 | <= 1.3 ✔ |
| `fma_f32` | 35 686 | 102 605 | 35 876 | 0.99 | <= 1.3 ✔ |
| `copy_f32` | 28 682 | 73 489 | 28 612 | 1.00 | <= 1.3 ✔ |
| `add_f64` | 67 257 | 90 643 | 71 301 | 0.94 | <= 1.3 ✔ |
<!-- fin std.vec · Gracemont -->

<!-- std.mem · Golden Cove -->
### std.mem · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `copy_u8` | 5 505 | 43 340 | 5 508 | 1.00 | <= 1.25 ✔ |
| `fill_bytes` | 4 380 | 7 604 | 4 701 | 0.93 | <= 1.25 ✔ |
<!-- fin std.mem · Golden Cove -->

<!-- std.mem · Gracemont -->
### std.mem · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : n=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `copy_u8` | 7 081 | 67 307 | 7 042 | 1.01 | <= 1.25 ✔ |
| `fill_bytes` | 6 363 | 6 380 | 5 756 | 1.11 | <= 1.25 ✔ |
<!-- fin std.mem · Gracemont -->

<!-- std.str · Golden Cove -->
### std.str · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : a.len=65536, b.len=65536, s.len=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `str_eq` | 6 653 | 65 091 | 7 030 | 0.95 | <= 1.25 ✔ |
| `str_hash` | 260 629 | 260 886 | 260 158 | 1.00 | <= 1.1 ✔ |
| `str_find` | 3 845 | 65 112 | 4 880 | 0.79 | <= 1.25 ✔ |
<!-- fin std.str · Golden Cove -->

<!-- std.str · Gracemont -->
### std.str · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : a.len=65536, b.len=65536, s.len=65536.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `str_eq` | 6 237 | 85 873 | 6 687 | 0.93 | <= 1.25 ✔ |
| `str_hash` | 391 815 | 391 871 | 391 796 | 1.00 | <= 1.1 ✔ |
| `str_find` | 5 143 | 77 594 | 4 892 | 1.05 | <= 1.25 ✔ |
<!-- fin std.str · Gracemont -->

<!-- std.alloc · Golden Cove -->
### std.alloc · Golden Cove

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `heap_churn` | 9 517 | 21 622 | 21 301 | 0.45 | <= 0.75 ✔ |
<!-- fin std.alloc · Golden Cove -->

<!-- std.alloc · Gracemont -->
### std.alloc · Gracemont

cc (Ubuntu 15.2.0-16ubuntu1) 15.2.0 ; tailles : les @data du source.

| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |
|---|---:|---:|---:|---:|---|
| `heap_churn` | 13 046 | 23 860 | 23 879 | 0.55 | <= 0.75 ✔ |
<!-- fin std.alloc · Gracemont -->
