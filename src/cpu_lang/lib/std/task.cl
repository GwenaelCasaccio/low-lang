// std.task : plusieurs async fn sans valeur, tour à tour, sur un seul thread (#206).
//
//   import std.task
//   var ts: Tasks
//   task_init(&ts)
//   var a: reader.frame = reader(&q[0])         // reader, writer : des async fn sans valeur
//   var b: writer.frame = writer(&q[0])
//   task_add(&ts, &a)                           // la frame, et reader__task pour la reprendre
//   task_add(&ts, &b)
//   var polls: u64 = task_run(&ts)              // chacune reprise à son tour, jusqu'à la fin de toutes
//
// Aucune allocation : les frames sont celles de l'appelant (leur taille est connue à la
// compilation), Tasks garde leurs adresses et, pour chacune, la fonction qui la reprend
// (X__task(frame: u64) -> bool, écrite par le compilateur : X__poll derrière un pointeur de
// fonction). Un tour coûte un appel indirect par tâche pas encore finie. task_add rend faux quand
// TASK_CAP tâches sont déjà là. Une tâche qui attend une autre l'attend par until(...) sur une
// cellule que l'autre écrit : elles ne tournent jamais en même temps (un seul thread), sans
// verrou ni atomique.
@safety(ptr)
const TASK_CAP = 16

struct Tasks {
    n: u64
    polls: [u64; 16]
    frames: [u64; 16]
}

fn task_init(ts: mut ptr<Tasks>) {
    ts[0].n = 0
}

/// une tâche de plus : la frame à l'adresse frame, reprise par poll ; faux si Tasks est plein.
/// Écris task_add(&ts, &t), t la frame d'un async fn : le compilateur donne poll et l'adresse.
fn task_add(ts: mut ptr<Tasks>, poll: fn(u64) -> bool, frame: u64) -> bool {
    var n: u64 = ts[0].n
    if (n >= TASK_CAP) {
        return 0
    }
    unsafe { var fs: ptr<fn(u64) -> bool> = ptr<fn(u64) -> bool>(u64(&ts[0].polls[0])) }
    unsafe { fs[n] = poll }
    ts[0].frames[n] = frame
    ts[0].n = n + 1
    return 1
}

/// chaque tâche pas encore finie reprise à son tour, jusqu'à la fin de toutes ; rend le nombre
/// de reprises (une tâche finit à sa dernière) ; copiée chez l'appelant : sa boucle s'y simule
@inline
fn task_run(ts: mut ptr<Tasks>) -> u64 {
    var n: u64 = ts[0].n
    unsafe { var fs: ptr<fn(u64) -> bool> = ptr<fn(u64) -> bool>(u64(&ts[0].polls[0])) }
    var left: u64 = (u64(1) << n) - 1
    var polls: u64 = 0
    while (left != 0) {
        for (var i: u64 = 0; i < n; i += 1) {
            if (((left >> i) & 1) != 0) {
                polls += 1
                unsafe { var f: fn(u64) -> bool = fs[i] }
                var done: bool = f(ts[0].frames[i])
                if (done) {
                    left = left ^ (u64(1) << i)
                }
            }
        }
    }
    return polls
}

// deux tâches qui se passent la main par une cellule : ping écrit 1, 3, 5 ; pong répond 2, 4, 6
async fn _task_ping(c: ptr<u64>, rounds: u64) {
    for (var k: u64 = 0; k < rounds; k += 1) {
        await until(c[0] == 2 * k)
        c[0] = 2 * k + 1
    }
}

async fn _task_pong(c: ptr<u64>, rounds: u64) {
    for (var k: u64 = 0; k < rounds; k += 1) {
        await until(c[0] == 2 * k + 1)
        c[0] = 2 * k + 2
        unsafe { c[1] += 1 }
    }
}

test "std.task : deux tâches se passent la main" {
    var c: [u64; 2]
    c[0] = 0
    c[1] = 0
    var ts: Tasks
    task_init(&ts)
    var a: _task_ping.frame = _task_ping(&c[0], 3)
    var b: _task_pong.frame = _task_pong(&c[0], 3)
    assert(task_add(&ts, &a))
    assert(task_add(&ts, &b))
    var polls: u64 = task_run(&ts)
    assert(c[0] == 6)
    assert(c[1] == 3)
    assert(polls == 6)
}
