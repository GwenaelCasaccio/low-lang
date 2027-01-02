// une étiquette écrite à la main dans la portée, sans try : l'erreur de la passe
// (optscope.by_hand) écrit repr(Label)

fn l_label(n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(cse)
    for (var i: u64 = 0; i < n; i += 1) {
        t += k * 3 + i
    again:
        t += k * 3
    }
    return t
}
