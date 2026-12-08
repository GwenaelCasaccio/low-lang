// Boucles imbriquées : y = A · x, A de m lignes de n floats (contiguës), x réutilisé à chaque
// ligne. La boucle externe est simulée en entier : la boucle interne y est aplatie (son saut
// de retour devient un branchement ordinaire, prédit ou non), les caches voient toute la
// traversée de A (flux depuis le L2) et la réutilisation de x (L1).
//
// Une ligne de A (4 Kio ou plus) passe par toutes les positions d'une page : quelques loads
// de la ligne suivante retrouvent les 12 bits bas du store y[r], encore en vol (aliasing 4K,
// signalé : ~3 loads sur 256 par ligne, un coût faible ici). Le rapport de la boucle externe
// montre aussi la sortie de la boucle interne : 32 itérations, le prédicteur (TAGE) l'apprend,
// ~0,08 erreur par ligne.
@data(m = 64, n = 1024)
fn matvec(a: ptr<f32>, x: ptr<f32>, y: ptr<f32>, m: u64, n: u64) {
    var r: u64 = 0
    var s: f32
    @expect(aliasing_4k_per_iter <= 4)
    do {
        s = sum(i in 0..n, unroll = 4, tail = none) a[i] * x[i]   // n multiple de 32
        y[r] = s
        a += n                                     // ligne suivante : lea a, [a + n*4]
        r += 1
    } while (r < m)
    vzeroupper
    ret
}
