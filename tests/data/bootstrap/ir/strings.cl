// comptime._literals : chaque "texte" des fonctions du fichier et de ses imports devient un tableau
// const .LstrN (ses octets puis 0), un par texte, même dans une fonction jamais atteinte
import mods.texts

fn f(x: u64) -> u64 {
    return plus_two(x)
}
