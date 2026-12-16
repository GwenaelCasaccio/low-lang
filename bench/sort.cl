// std.sort (#279) contre std::sort et std::stable_sort (libstdc++), et qsort (glibc) :
//
//   cpu-lang bench bench/sort.cl --against --uarch all
//
// Chaque appel copie src dans a, puis trie a : sinon le deuxième appel trierait un tableau trié.
// La référence est en C++ (ref/sort.cc) et fait la même copie. qsort_* : sort_by contre qsort.

import std.mem
import std.sort

@data(n = 16384, src = uniform(0, 4294967295), tmp.compare = 0)
@expect(vs_c <= 0.5)
fn sort_random_u32(src: ptr<u32>, a: ptr<u32>, tmp: ptr<u32>, n: u64) {
    copy(u32, a, src, n)
    sort(u32, a, n, tmp)
}

@data(n = 16384, src = uniform(0, 1000000000000), tmp.compare = 0)
@expect(vs_c <= 0.6)
fn sort_random_u64(src: ptr<u64>, a: ptr<u64>, tmp: ptr<u64>, n: u64) {
    copy(u64, a, src, n)
    sort(u64, a, n, tmp)
}

@data(n = 16384, src = uniform(-1000000, 1000000), tmp.compare = 0)
@expect(vs_c <= 0.5)
fn sort_random_f32(src: ptr<f32>, a: ptr<f32>, tmp: ptr<f32>, n: u64) {
    copy(f32, a, src, n)
    sort(f32, a, n, tmp)
}

@data(n = 16384, src = ramp(0, 1))
@expect(vs_c <= 0.6)
fn sort_sorted_u32(src: ptr<u32>, a: ptr<u32>, tmp: ptr<u32>, n: u64) {
    copy(u32, a, src, n)
    sort(u32, a, n, tmp)
}

@data(n = 16384, src = uniform(0, 4294967295))
@expect(vs_c <= 0.8)
fn sort_by_random_u32(src: ptr<u32>, a: ptr<u32>, tmp: ptr<u32>, n: u64) {
    copy(u32, a, src, n)
    sort_by(u32, a, n, |x, y| x < y)
}

@data(n = 16384, src = uniform(0, 3))
@expect(vs_c <= 0.6)
fn sort_by_few_u32(src: ptr<u32>, a: ptr<u32>, tmp: ptr<u32>, n: u64) {
    copy(u32, a, src, n)
    sort_by(u32, a, n, |x, y| x < y)
}

@data(n = 16384, src = ramp(0, 1))
@expect(vs_c <= 0.6)
fn sort_by_sorted_u32(src: ptr<u32>, a: ptr<u32>, tmp: ptr<u32>, n: u64) {
    copy(u32, a, src, n)
    sort_by(u32, a, n, |x, y| x < y)
}

@data(n = 16384, src = uniform(0, 4294967295), tmp.compare = 0)
@expect(vs_c <= 1.0)
fn stable_random_u32(src: ptr<u32>, a: ptr<u32>, tmp: ptr<u32>, n: u64) {
    copy(u32, a, src, n)
    stable_sort(u32, a, n, tmp, |x, y| x < y)
}

@data(n = 16384, src = ramp(0, 1))
@expect(vs_c <= 0.6)
fn stable_sorted_u32(src: ptr<u32>, a: ptr<u32>, tmp: ptr<u32>, n: u64) {
    copy(u32, a, src, n)
    stable_sort(u32, a, n, tmp, |x, y| x < y)
}

@data(n = 16384, src = uniform(0, 4294967295))
@expect(vs_c <= 0.6)
fn qsort_random_u32(src: ptr<u32>, a: ptr<u32>, tmp: ptr<u32>, n: u64) {
    copy(u32, a, src, n)
    sort_by(u32, a, n, |x, y| x < y)
}
