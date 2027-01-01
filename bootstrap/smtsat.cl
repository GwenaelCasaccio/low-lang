// bootstrap/smtsat.cl : le solveur CDCL du prouveur de --validate, en cpu-lang 0 (#931, P3).
//
// Le portage ligne à ligne de src/cpu_lang/smtsat.py : deux littéraux surveillés par clause, la
// clause du premier UIP apprise à chaque conflit, le retour au niveau de son second littéral, les
// variables choisies par activité (VSIDS, des entiers : +1/16 à chaque conflit au lieu d'une
// décroissance) dans la polarité qu'elles avaient (fausse d'abord), un redémarrage tous les
// Luby(k) * ST_RESTART conflits. Les mêmes choix que Python, donc les mêmes conflits : le tas
// rend la plus petite entrée (-activité, variable), et ses entrées périmées sont les mêmes.
//
// Un littéral est 2 * variable + 1 quand il est négatif ; la variable 1 est vraie (ST_TRUE = 2,
// ST_FALSE = 3). Un seul solveur à la fois : st_init le recommence.

const ST_SAT = 1
const ST_UNSAT = 2
const ST_UNKNOWN = 3
const ST_TRUE = 2
const ST_FALSE = 3
const ST_RESTART = 64
const ST_BUMP = 1048576                  // 1 << 20
const ST_RESCALE = 1152921504606846976   // 1 << 60
const ST_SHIFT = 40
const ST_NONE = 0xFFFFFFFFFFFFFFFF      // -1 : pas de raison

const ST_NV = 1048576                    // variables
const ST_NL = 2097152                    // littéraux
const ST_NCL = 2097152                   // clauses
const ST_NPOOL = 8388608                // leurs littéraux
const ST_NWP = 8388608                  // les listes de surveillance
const ST_NHEAP = 1048576                 // autant que de variables : plein, il est refait

global ST_N: u64 = 0
global ST_VAL: [u64; ST_NL]              // par littéral : 0 pas encore, 1 vrai, 2 faux
global ST_WS: [u64; ST_NL]               // sa liste de surveillance : début, longueur, place
global ST_WN: [u64; ST_NL]
global ST_WC: [u64; ST_NL]
global ST_WP: [u64; ST_NWP]
global ST_WTOP: u64 = 0
global ST_LEVEL: [u64; ST_NV]
global ST_REASON: [u64; ST_NV]
global ST_ACT: [u64; ST_NV]
global ST_PHASE: [u64; ST_NV]
global ST_QUEUED: [u64; ST_NV]
global ST_SEEN: [u64; ST_NV]             // analyze : vue à la génération ST_SGEN
global ST_SGEN: u64 = 0
global ST_CS: [u64; ST_NCL]              // une clause : ses littéraux ST_CL[ST_CS[c]..ST_CS[c] + ST_CN[c]]
global ST_CN: [u64; ST_NCL]
global ST_NC: u64 = 0
global ST_CL: [u64; ST_NPOOL]
global ST_CTOP: u64 = 0
global ST_TRAIL: [u64; ST_NV]
global ST_TN: u64 = 0
global ST_LIM: [u64; ST_NV]              // où chaque niveau de décision commence dans la traînée
global ST_LN: u64 = 0
global ST_UNITS: [u64; ST_NV]
global ST_UN: u64 = 0
global ST_EMPTY: u64 = 0
global ST_HA: [u64; ST_NHEAP]            // le tas : (activité, variable)
global ST_HV: [u64; ST_NHEAP]
global ST_HN: u64 = 0
global ST_BUMPV: u64 = 0
global ST_CONFLICTS: u64 = 0
global ST_SETTLED: u64 = 0
global ST_LRN: [u64; ST_NV]              // la clause apprise
global ST_LRNN: u64 = 0
global ST_FULL: u64 = 0                  // 1 : une table a débordé (le solveur répond unknown)

fn st_luby(k0: u64) -> u64 {
    var k: u64 = k0
    var size: u64 = 1
    var seq: u64 = 0
    while (size < k + 1) {
        seq += 1
        size = 2 * size + 1
    }
    while (size - 1 != k) {
        size = (size - 1) >> 1
        seq -= 1
        var rest: u64 = k % size
        k = rest
    }
    return 1 << seq
}

// --- le tas : la plus petite entrée est la plus grande activité, puis la plus petite variable

fn st_less(i: u64, j: u64) -> u64 {
    if (ST_HA[i] != ST_HA[j]) {
        if (ST_HA[i] > ST_HA[j]) {
            return 1
        }
        return 0
    }
    if (ST_HV[i] < ST_HV[j]) {
        return 1
    }
    return 0
}

fn st_swap(i: u64, j: u64) {
    var a: u64 = ST_HA[i]
    var v: u64 = ST_HV[i]
    ST_HA[i] = ST_HA[j]
    ST_HV[i] = ST_HV[j]
    ST_HA[j] = a
    ST_HV[j] = v
}

fn st_down(i0: u64) {
    var i: u64 = i0
    while (2 * i + 1 < ST_HN) {
        var c: u64 = 2 * i + 1
        if (c + 1 < ST_HN && st_less(c + 1, c) == 1) {
            c += 1
        }
        if (st_less(c, i) == 0) {
            return
        }
        st_swap(c, i)
        i = c
    }
}

fn st_push_heap(a: u64, v: u64) {
    if (ST_HN >= ST_NHEAP) {                    // plein : les entrées périmées ôtées (jamais rendues)
        st_rebuild_heap()                       // celle de v y est déjà
        return
    }
    var i: u64 = ST_HN
    ST_HA[i] = a
    ST_HV[i] = v
    ST_HN += 1
    while (i > 0) {
        var p: u64 = (i - 1) >> 1
        if (st_less(i, p) == 0) {
            return
        }
        st_swap(i, p)
        i = p
    }
}

// le tas refait des variables en attente, chacune avec son activité
fn st_rebuild_heap() {
    ST_HN = 0
    for (var k: u64 = 1; k <= ST_N; k += 1) {
        if (ST_QUEUED[k] == 1) {
            ST_HA[ST_HN] = ST_ACT[k]
            ST_HV[ST_HN] = k
            ST_HN += 1
        }
    }
    st_heapify()
}

fn st_heapify() {
    var i: u64 = ST_HN >> 1
    while (i > 0) {
        i -= 1
        st_down(i)
    }
}

// --- les listes de surveillance

fn st_watch(lit: u64, c: u64) {
    if (ST_WN[lit] == ST_WC[lit]) {              // pleine : ailleurs, deux fois plus grande
        var cap: u64 = 2 * ST_WC[lit]
        if (cap < 4) {
            cap = 4
        }
        if (ST_WTOP + cap > ST_NWP) {
            ST_FULL = 1
            return
        }
        var from: u64 = ST_WS[lit]
        for (var k: u64 = 0; k < ST_WN[lit]; k += 1) {
            ST_WP[ST_WTOP + k] = ST_WP[from + k]
        }
        ST_WS[lit] = ST_WTOP
        ST_WC[lit] = cap
        ST_WTOP += cap
    }
    ST_WP[ST_WS[lit] + ST_WN[lit]] = c
    ST_WN[lit] += 1
}

// une clause de plus (ses littéraux dans ST_LRN[0..n] ou déjà à ST_CL[at..at + n]) : son numéro
fn st_clause_at(at: u64, n: u64) -> u64 {
    if (ST_NC >= ST_NCL) {
        ST_FULL = 1
        return 0
    }
    var c: u64 = ST_NC
    ST_NC += 1
    ST_CS[c] = at
    ST_CN[c] = n
    st_watch(ST_CL[at], c)
    st_watch(ST_CL[at + 1], c)
    return c
}

fn st_put(lit: u64) {
    if (ST_CTOP >= ST_NPOOL) {
        ST_FULL = 1
        return
    }
    ST_CL[ST_CTOP] = lit
    ST_CTOP += 1
}

// --- les variables

fn st_vars(count: u64) {
    if (ST_N + count + 1 >= ST_NV || 2 * (ST_N + count + 1) >= ST_NL) {
        ST_FULL = 1
        return
    }
    for (var k: u64 = 0; k < count; k += 1) {
        ST_N += 1
        var v: u64 = ST_N
        ST_VAL[2 * v] = 0
        ST_VAL[2 * v + 1] = 0
        ST_WN[2 * v] = 0
        ST_WC[2 * v] = 0
        ST_WN[2 * v + 1] = 0
        ST_WC[2 * v + 1] = 0
        ST_LEVEL[v] = 0
        ST_REASON[v] = ST_NONE
        ST_ACT[v] = 0
        ST_PHASE[v] = 1
        ST_QUEUED[v] = 0
        ST_SEEN[v] = 0
    }
}

// Sat() : un solveur neuf, la variable 1 vraie
fn st_init() {
    ST_N = 0
    ST_WTOP = 0
    ST_NC = 0
    ST_CTOP = 0
    ST_TN = 0
    ST_LN = 0
    ST_UN = 0
    ST_EMPTY = 0
    ST_HN = 0
    ST_BUMPV = ST_BUMP
    ST_CONFLICTS = 0
    ST_SETTLED = 0
    ST_FULL = 0
    ST_SGEN = 1
    ST_QUEUED[0] = 0
    ST_ACT[0] = 0
    st_vars(1)
    ST_LRN[0] = ST_TRUE
    st_add(1)
}

fn st_true(lit: u64) -> u64 {
    if (ST_VAL[lit] == 1) {
        return 1
    }
    return 0
}

// load : une clause de littéraux distincts, ST_LRN[0..n], avant le premier solve
fn st_load(n: u64) {
    if (n == 1) {
        ST_UNITS[ST_UN] = ST_LRN[0]
        ST_UN += 1
        return
    }
    var at: u64 = ST_CTOP
    for (var k: u64 = 0; k < n; k += 1) {
        st_put(ST_LRN[k])
    }
    st_clause_at(at, n)
}

// add : une clause ST_LRN[0..n], avant de résoudre ou entre deux solve (ce que sait le niveau 0)
fn st_add(n: u64) {
    st_cancel(0)
    var kept: u64 = 0                               // gardés au début de ST_LRN
    for (var k: u64 = 0; k < n; k += 1) {
        var lit: u64 = ST_LRN[k]
        var again: u64 = 0
        for (var j: u64 = 0; j < kept; j += 1) {
            if (ST_LRN[j] == (lit ^ 1)) {
                return                              // toujours vraie
            }
            if (ST_LRN[j] == lit) {
                again = 1
            }
        }
        if (ST_VAL[lit] == 1) {
            return
        }
        if (again == 0 && ST_VAL[lit] == 0) {
            ST_LRN[kept] = lit
            kept += 1
        }
    }
    if (kept == 0) {
        ST_EMPTY = 1
    } else if (kept == 1) {
        ST_UNITS[ST_UN] = ST_LRN[0]
        ST_UN += 1
    } else {
        var at: u64 = ST_CTOP
        for (var k: u64 = 0; k < kept; k += 1) {
            st_put(ST_LRN[k])
        }
        st_clause_at(at, kept)
    }
}

// --- la recherche

fn st_assign(lit: u64, reason: u64) {
    var v: u64 = lit >> 1
    ST_VAL[lit] = 1
    ST_VAL[lit ^ 1] = 2
    ST_LEVEL[v] = ST_LN
    ST_REASON[v] = reason
    ST_TRAIL[ST_TN] = lit
    ST_TN += 1
}

// depuis ST_TRAIL[head] : la clause en conflit (ST_NONE aucune) ; ST_HEAD : où la traînée est lue
global ST_HEAD: u64 = 0

fn st_propagate(head0: u64) -> u64 {
    var head: u64 = head0
    while (head < ST_TN) {
        var fl: u64 = ST_TRAIL[head] ^ 1
        head += 1
        var ws: u64 = ST_WS[fl]
        var i: u64 = 0
        var j: u64 = 0
        while (i < ST_WN[fl]) {
            var ci: u64 = ST_WP[ws + i]
            i += 1
            var c: u64 = ST_CS[ci]
            if (ST_CL[c] == fl) {
                ST_CL[c] = ST_CL[c + 1]
                ST_CL[c + 1] = fl
            }
            if (ST_VAL[ST_CL[c]] == 1) {
                ST_WP[ws + j] = ci
                j += 1
            } else {
                var moved: u64 = 0
                var n: u64 = ST_CN[ci]
                for (var k: u64 = 2; k < n && moved == 0; k += 1) {
                    if (ST_VAL[ST_CL[c + k]] != 2) {
                        var other: u64 = ST_CL[c + k]
                        ST_CL[c + k] = ST_CL[c + 1]
                        ST_CL[c + 1] = other
                        st_watch(other, ci)
                        moved = 1
                    }
                }
                if (moved == 0) {
                    ST_WP[ws + j] = ci
                    j += 1
                    if (ST_VAL[ST_CL[c]] == 2) {
                        while (i < ST_WN[fl]) {
                            ST_WP[ws + j] = ST_WP[ws + i]
                            j += 1
                            i += 1
                        }
                        ST_WN[fl] = j
                        ST_HEAD = ST_TN
                        return ci
                    }
                    st_assign(ST_CL[c], ci)
                }
            }
        }
        ST_WN[fl] = j
    }
    ST_HEAD = head
    return ST_NONE
}

fn st_bumped(v: u64) {
    ST_ACT[v] += ST_BUMPV
    if (ST_ACT[v] > ST_RESCALE) {
        for (var k: u64 = 0; k <= ST_N; k += 1) {
            ST_ACT[k] = ST_ACT[k] >> ST_SHIFT
        }
        ST_BUMPV = ST_BUMPV >> ST_SHIFT
        if (ST_BUMPV < 1) {
            ST_BUMPV = 1
        }
        st_rebuild_heap()
    }
    if (ST_QUEUED[v] == 1) {                        // son entrée est périmée : une nouvelle
        st_push_heap(ST_ACT[v], v)
    }
}

// analyze : la clause du premier UIP dans ST_LRN[0..ST_LRNN], son littéral affirmé d'abord ;
// le niveau où revenir rendu
fn st_analyze(conflict: u64) -> u64 {
    ST_SGEN += 1
    ST_LRN[0] = 0
    ST_LRNN = 1
    var paths: u64 = 0
    var lit: u64 = ST_NONE
    var index: u64 = ST_TN - 1
    var c: u64 = conflict
    var here: u64 = ST_LN
    while (1 == 1) {
        var from: u64 = 1
        if (lit == ST_NONE) {
            from = 0
        }
        var at: u64 = ST_CS[c]
        for (var k: u64 = from; k < ST_CN[c]; k += 1) {
            var q: u64 = ST_CL[at + k]
            var v: u64 = q >> 1
            if (ST_SEEN[v] != ST_SGEN && ST_LEVEL[v] > 0) {
                ST_SEEN[v] = ST_SGEN
                st_bumped(v)
                if (ST_LEVEL[v] >= here) {
                    paths += 1
                } else {
                    ST_LRN[ST_LRNN] = q
                    ST_LRNN += 1
                }
            }
        }
        while (ST_SEEN[ST_TRAIL[index] >> 1] != ST_SGEN) {
            index -= 1
        }
        lit = ST_TRAIL[index]
        index -= 1
        c = ST_REASON[lit >> 1]
        ST_SEEN[lit >> 1] = 0
        paths -= 1
        if (paths == 0) {
            break
        }
    }
    ST_LRN[0] = lit ^ 1
    var back: u64 = 0
    if (ST_LRNN > 1) {
        var best: u64 = 1
        for (var k: u64 = 2; k < ST_LRNN; k += 1) {
            if (ST_LEVEL[ST_LRN[k] >> 1] > ST_LEVEL[ST_LRN[best] >> 1]) {
                best = k
            }
        }
        var b: u64 = ST_LRN[best]
        ST_LRN[best] = ST_LRN[1]
        ST_LRN[1] = b
        back = ST_LEVEL[b >> 1]
    }
    return back
}

fn st_cancel(level: u64) {
    if (ST_LN <= level) {
        return
    }
    var start: u64 = ST_LIM[level]
    var k: u64 = ST_TN
    while (k > start) {
        k -= 1
        var lit: u64 = ST_TRAIL[k]
        var v: u64 = lit >> 1
        ST_VAL[lit] = 0
        ST_VAL[lit ^ 1] = 0
        ST_PHASE[v] = lit & 1
        if (ST_QUEUED[v] == 0) {
            ST_QUEUED[v] = 1
            st_push_heap(ST_ACT[v], v)
        }
    }
    ST_TN = start
    ST_LN = level
}

// la variable libre de plus grande activité (la plus petite à égalité), 0 s'il n'y en a plus
fn st_chosen() -> u64 {
    while (ST_HN > 0) {
        var a: u64 = ST_HA[0]
        var v: u64 = ST_HV[0]
        ST_HN -= 1
        if (ST_HN > 0) {
            ST_HA[0] = ST_HA[ST_HN]
            ST_HV[0] = ST_HV[ST_HN]
            st_down(0)
        }
        if (a == ST_ACT[v]) {                       // sinon une entrée laissée par un bump
            ST_QUEUED[v] = 0
            if (ST_VAL[2 * v] == 0) {
                return v
            }
        }
    }
    return 0
}

fn st_queue() {
    ST_HN = 0
    ST_QUEUED[0] = 1
    for (var v: u64 = 1; v <= ST_N; v += 1) {
        ST_HA[ST_HN] = ST_ACT[v]
        ST_HV[ST_HN] = v
        ST_HN += 1
        ST_QUEUED[v] = 1
    }
    st_heapify()
}

// solve : sat, unsat (sous les littéraux supposés ST_ASSUMED[0..n]) ou unknown après `budget`
// conflits de plus ; ce qui est appris reste
global ST_ASSUMED: [u64; 65536]

fn st_solve(budget: u64, n: u64) -> u64 {
    st_cancel(0)
    st_queue()
    if (ST_EMPTY == 1) {
        return ST_UNSAT
    }
    for (var k: u64 = 0; k < ST_UN; k += 1) {
        var lit: u64 = ST_UNITS[k]
        if (ST_VAL[lit] == 2) {
            ST_EMPTY = 1
            return ST_UNSAT
        }
        if (ST_VAL[lit] == 0) {
            st_assign(lit, ST_NONE)
        }
    }
    ST_UN = 0
    var head: u64 = ST_SETTLED
    if (ST_TN < head) {
        head = ST_TN
    }
    var last: u64 = ST_CONFLICTS + budget
    var restarts: u64 = 0
    var until: u64 = ST_RESTART * st_luby(0)
    while (1 == 1) {
        if (ST_FULL == 1) {
            return ST_UNKNOWN
        }
        var conflict: u64 = st_propagate(head)
        head = ST_HEAD
        if (conflict != ST_NONE) {
            ST_CONFLICTS += 1
            if (ST_LN == 0) {
                ST_EMPTY = 1
                return ST_UNSAT
            }
            var back: u64 = st_analyze(conflict)
            st_cancel(back)
            head = ST_TN
            if (ST_LRNN == 1) {
                st_assign(ST_LRN[0], ST_NONE)
            } else {
                var at: u64 = ST_CTOP
                for (var k: u64 = 0; k < ST_LRNN; k += 1) {
                    st_put(ST_LRN[k])
                }
                var c: u64 = st_clause_at(at, ST_LRNN)
                st_assign(ST_LRN[0], c)
            }
            ST_BUMPV += (ST_BUMPV >> 4) + 1
            if (ST_CONFLICTS > last) {
                return ST_UNKNOWN
            }
            until -= 1
            if (until == 0) {
                restarts += 1
                until = ST_RESTART * st_luby(restarts)
                st_cancel(0)
                head = ST_TN
            }
        } else {
            if (ST_LN == 0) {
                ST_SETTLED = ST_TN                  // le niveau 0 propagé : pas au prochain solve
            }
            if (ST_LN < n) {                        // les littéraux supposés, chacun à son niveau
                var lit: u64 = ST_ASSUMED[ST_LN]
                if (ST_VAL[lit] == 2) {
                    return ST_UNSAT
                }
                ST_LIM[ST_LN] = ST_TN
                ST_LN += 1
                if (ST_VAL[lit] == 0) {
                    st_assign(lit, ST_NONE)
                }
            } else {
                var v: u64 = st_chosen()
                if (v == 0) {
                    return ST_SAT
                }
                ST_LIM[ST_LN] = ST_TN
                ST_LN += 1
                st_assign(2 * v + ST_PHASE[v], ST_NONE)
            }
        }
    }
    return ST_UNKNOWN
}
