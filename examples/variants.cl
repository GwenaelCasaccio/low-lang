// Variantes : une fonction écrite autrement selon le jeu d'instructions ou le cœur.
//
// `fn f(...) for x86_64 { }` n'est compilée que pour x86-64 ; la définition sans `for` sert
// ailleurs. `schedule g = f(U = 6) for golden_cove` règle le même calcul pour un cœur. La
// définition pour le cœur l'emporte sur celle pour le jeu d'instructions, qui l'emporte sur
// celle sans `for`. Les variantes d'une fonction ont la même signature (vérifié).
//
//   cpu-lang sim examples/variants.cl -u all           # chaque cœur avec sa variante
//   cpu-lang asm examples/variants.cl --target aarch64 # ones : la boucle, pas popcnt
//   cpu-lang test examples/variants.cl --target aarch64
//
// Golden Cove et Gracemont forment un même processeur (Alder Lake) : un binaire compilé pour
// l'un tourne aussi sur l'autre si le programme n'est pas épinglé (taskset). Le compilateur
// le rappelle quand il retient une variante faite pour l'un des deux.

// Une instruction sur x86-64 ; ailleurs, la boucle de Kernighan (un tour par bit à 1).
fn ones(x: u64) -> u64 for x86_64 {
    var r: u64
    popcnt r, x
    return r
}

fn ones(x: u64) -> u64 {
    var r: u64 = 0
    while (x != 0) {
        x = x & (x - 1)
        r += 1
    }
    return r
}

test "ones" {
    assert(ones(0) == 0)
    assert(ones(255) == 8)
    assert(ones(0x8000000000000001) == 2)
}

// Produit scalaire : U accumulateurs de 8 floats (ymm : x86-64 seulement ; sur aarch64, dot
// et dot_tuned n'existent pas, les appeler serait une erreur). Sur Golden Cove, 6 masquent la
// latence des FMA (3 loads par cycle) ; sur Gracemont, 4 suffisent (cpu-lang explore).
@data(n = 4096)
fn dot(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 for x86_64 {
    comptime U = 1
    var s: f32
    s = sum(i in 0..n, unroll = U) a[i] * b[i]
    return s
}

@expect(golden_cove: cycles_per_element <= 0.09)   // 48 éléments en 4 cycles : les loads limitent
schedule dot_tuned = dot(U = 6) for golden_cove
@expect(gracemont: cycles_per_element <= 0.26)     // 32 en 8 : les 2 ports FMA limitent
schedule dot_tuned = dot(U = 4) for gracemont
