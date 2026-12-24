// des imports : chaque module lu depuis le dossier de celui qui l'importe, ses fonctions et ses
// globales fusionnées après celles du fichier, puis seules gardées celles qu'il atteint
import mods.left
import mods.right

fn both(a: u64, p: ptr<u32>) -> u64 {
    var s: u64 = from_left(a) + from_right(a, p)
    while (s < STEP * 100) {
        s += hit(s)
    }
    return s + HITS
}
