// struct : des champs à des décalages fixes, disposés comme en C.
//
// struct Particle { x, y, vx, vy: f32 } fait 16 octets : x en 0, y en 4, vx en 8, vy en 12.
// p[i].y est [p + i*16 + 4]. Mais x86 n'a que les échelles 1, 2, 4 et 8 : i*16 se calcule à
// part (`lea t, [i*2]` puis [p + t*8 + 4]), un lea par accès indexé... sauf si l'on avance un
// pointeur (`p += 1` : add p, 16), et alors chaque champ est [p + 4], sans index.
//
// Tableau de structures (AoS) contre structure de tableaux (SoA) : pour ne lire que x, l'AoS
// charge des lignes entières dont il n'utilise que 4 octets sur 16.
//
//   cpu-lang sim examples/structs.cl -t 0

struct Particle {
    x: f32
    y: f32
    vx: f32
    vy: f32
}

struct Item { id: u32, weight: u8, price: f64 }  // 4 + 1 + 3 (alignement) + 8 = 16 octets

// avance chaque particule : indices i*16 recalculés (lea) à chaque accès
@data(n = 1024)
fn step_indexed(p: ptr<Particle>, n: u64, dt: f32) {
    var i: u64 = 0
    do {
        p[i].x = p[i].x + p[i].vx * dt
        p[i].y = p[i].y + p[i].vy * dt
        i += 1
    } while (i < n)
}

// la même chose avec un pointeur qui avance de 16 octets : aucun index
@data(n = 1024)
fn step_pointer(p: ptr<Particle>, n: u64, dt: f32) {
    var i: u64 = 0
    do {
        p[0].x = p[0].x + p[0].vx * dt
        p[0].y = p[0].y + p[0].vy * dt
        p += 1
        i += 1
    } while (i < n)
}

// somme des x : en AoS une ligne de 64 octets ne contient que 4 x utiles
@data(n = 65536)
fn sum_x_aos(p: ptr<Particle>, n: u64) -> f32 {
    var s: f32 = 0
    var i: u64 = 0
    @expect(useful_bytes_ratio <= 0.3)    // x : 4 octets utiles sur 16
    do {
        s += p[i].x
        i += 1
    } while (i < n)
    return s
}

// les mêmes x rangés à part (SoA) : 16 x utiles par ligne
@data(n = 65536)
fn sum_x_soa(x: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0
    var i: u64 = 0
    @expect(useful_bytes_ratio >= 0.99)   // chaque octet chargé sert
    do {
        s += x[i]
        i += 1
    } while (i < n)
    return s
}

// champs de tailles différentes : movzx pour l'u8, mov r32 pour l'u32
fn heavy(items: ptr<Item>, n: u64, limit: u8) -> u64 {
    var count: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (items[i].weight > limit) {
            count += items[i].id
        }
        i += 1
    }
    return count
}
