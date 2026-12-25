// an enum of an imported module: its constants Color.Red..., its type u16 in every kind
enum Color: u16 { Red, Green = 10, Blue }

fn shade(c: Color) -> u64 {
    return u64(c) * 2
}
