// un tableau global lu et écrit à des indices constants : sur aarch64, son pointeur comme ailleurs
// (views.globals_at, [rip + G + k], n'existe que sur x86)
global T: [u32; 4]

fn f(x: u64) -> u64 {
    T[3] = 7
    T[1] += 2
    return u64(T[2]) + u64(T[1])
}
