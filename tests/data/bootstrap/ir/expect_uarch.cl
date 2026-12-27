// @expect(golden_cove: vs_c <= x) : pour against.py, absent du texte de l'IR
@expect(golden_cove: vs_c <= 1.4)
@expect(gracemont: vs_c <= 1.4)
@expect(neoverse_n2: vs_c <= 1.9)
fn add(a: u64, b: u64) -> u64 {
    return a + b
}

@expect(vs_c <= 1.2)
fn sub(a: u64, b: u64) -> u64 {
    return a - b
}
