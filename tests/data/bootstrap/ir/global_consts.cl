// un tableau global lu et écrit à des indices constants : x86 le lit à [rip + G + k] sans son
// pointeur (views.globals_at) ; aarch64, par son pointeur comme ailleurs
global T: [u32; 4]

fn f(x: u64) -> u64 {
    T[3] = 7
    T[1] += 2
    return u64(T[2]) + u64(T[1])
}
