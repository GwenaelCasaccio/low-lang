// return tail f(...) vers f elle-même, hors des boucles : le corps dans une boucle (tailcall.py) ;
// les paramètres affectés comme d'un coup, un cycle par une variable f.tail.N.p ; un @expect
// avant fn devient celui de la boucle ; dans une boucle, un saut à l'entrée (exprs._tail_jump)
@expect(cycles_per_iter <= 2.0)
fn sum_to(n: u64, acc: u64) -> u64 {
    if (n == 0) {
        return acc
    }
    return tail sum_to(n - 1, acc + n)
}

fn gcd(a: u64, b: u64) -> u64 {
    if (b == 0) {
        return a
    }
    return tail gcd(b, a % b)
}

fn fib(n: u64, a: u64, b: u64) -> u64 {
    if (n == 0) {
        return a
    }
    return tail fib(n - 1, b, a + b)
}

fn fill(p: ptr<u64>, n: u64, v: u64) {
    if (n == 0) {
        return
    }
    p[n - 1] = v
    return tail fill(p, n - 1, v)
}

fn walk(p: ptr<u64>, i: u64, n: u64) -> u64 {
    if (i >= n) {
        return i
    } else if (p[i] == 0) {
        return tail walk(p, i + 2, n)
    }
    return tail walk(p, i + 1, n)
}

fn rot(a: u64, b: u64, c: u64, n: u64) -> u64 {
    if (n == 0) {
        return a + b + c
    }
    return tail rot(b, c, a, n - 1)
}

// dans une boucle de la fonction : un saut à sa propre entrée, après l'épilogue
fn scan(p: ptr<u64>, n: u64) -> u64 {
    for (var i: u64 = 0; i < n; i += 1) {
        if (p[i] == 0) {
            return tail scan(p, i)
        }
    }
    return n
}
