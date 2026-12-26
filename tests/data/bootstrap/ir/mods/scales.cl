// une générique d'un module importé : son instance porte module="mods.scales" ; celle que seule une
// fonction jamais atteinte appelle (never) n'est pas gardée

fn scale(comptime T: type, x: T, k: T) -> T {
    return x * k
}

fn scale_u64(x: u64) -> u64 {
    return scale(u64, x, 3)
}

fn never(x: u32) -> u32 {
    return scale(u32, x, 5)
}
