// An imported module whose global arrays have literal sizes: the size is the number itself, not a
// node, so it is not read as one when the module's globals are merged (#886).
import mods.sized

fn main() -> i32 {
    return i32(u64(big_at(5)) + small_at(3))
}
