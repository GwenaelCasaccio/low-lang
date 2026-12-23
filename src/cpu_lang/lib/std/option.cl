// std.option : Option et Result, des unions génériques (generics.py).
//
// Option<T> : une valeur, ou rien. Result<T, E> : une valeur, ou une erreur. Chaque type écrit
// crée son instance (Option<u64> : Option__u64), que `cpu-lang layout` montre.
@safety(ptr)
union Option(comptime T: type) {
    None
    Some: T
}

union Result(comptime T: type, comptime E: type) {
    Ok: T
    Err: E
}
