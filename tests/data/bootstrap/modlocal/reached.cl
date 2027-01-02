// #1025 : mods/whole.cl, sans erreur, tout atteint : compilé comme Python
import mods.whole

fn f(x: u64) -> u64 {
    return thrice(x) + once(x)
}
