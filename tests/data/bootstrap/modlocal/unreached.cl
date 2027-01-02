// #1025 : mods/half.cl a une fonction que rien n'atteint, avec une erreur de sema ; Python l'analyse
// seul (modules.resolve) et écrit « import mods.half : … » ; ir.cl refuse (code 3)
import mods.half

fn f(x: u64) -> u64 {
    return twice(x)
}
