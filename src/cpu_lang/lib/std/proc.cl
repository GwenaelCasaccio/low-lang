// std.proc : lancer un programme et attendre sa fin, sans la libc (#947).
//
//   import std.proc
//   var h: Heap
//   heap_init(&h, 1 << 30)
//   var c: Cmd
//   cmd_init(&c, envp)                         // l'environnement de main(argc, argv, envp) ; 0 : vide
//   cmd_arg(&c, &h, "sh")                      // le premier : le programme, cherché dans PATH sans '/'
//   cmd_arg(&c, &h, "-c")
//   cmd_arg(&c, &h, "echo salut; exit 3")
//   var out: Vec<u8>
//   var err: Vec<u8>
//   vec_init(u8, &out)
//   vec_init(u8, &err)
//   var code: i64 = proc_run(&c, "", &out, &err, &h)   // 3, out = "salut\n"
//   cmd_free(&c, &h)
//
// proc_run est subprocess.run(capture_output=True) de Python : l'entrée écrite puis fermée, la
// sortie et les erreurs lues ensemble (ppoll : un tube plein ne bloque pas l'enfant), et le code
// comme returncode : le code de sortie, ou -signal (-9 : tué par SIGKILL). proc_spawn et
// proc_wait séparent les deux moitiés ; un tube n'est créé que pour ce que io demande.
//
// Un négatif qui n'est pas un code : l'erreur du noyau avant le lancement (-12 : ENOMEM, -24 :
// EMFILE). Un programme introuvable ou pas exécutable : l'enfant sort avec 127, comme un shell.
//
// Sûreté : les chaînes C (le programme et chaque chemin essayé, argv, envp) sont construites avant
// clone ; entre clone et execve, l'enfant ne fait que dup3, execve et exit_group (pas de tas, pas
// d'allocation). Les tubes sont ouverts avec O_CLOEXEC : ils ne fuient pas dans un autre enfant ;
// dup3 sur 0, 1, 2 ôte le drapeau. Un EINTR est refait. proc_run avec une entrée ignore SIGPIPE
// (comme Python au démarrage) : un enfant qui ferme son entrée tôt n'arrête pas le parent.
@safety(ptr)
import std.alloc
import std.array
import std.sys

const PROC_PIPE_IN = 1
const PROC_PIPE_OUT = 2
const PROC_PIPE_ERR = 4
// os.defpath de Python, sans PATH dans l'environnement : "/bin:/usr/bin"

struct Cmd {
    text: Vec<u8>          // les arguments, chacun fini par 0
    ends: Vec<u64>         // la fin de chacun (après son 0)
    envp: ?ptr<ptr<u8>>    // l'environnement passé tel quel, fini par 0 ; 0 : vide
}

struct Proc {
    pid: i64
    fd_in: i64             // l'entrée de l'enfant, à écrire ; -1 sans tube
    fd_out: i64            // sa sortie, à lire ; -1 sans tube
    fd_err: i64            // ses erreurs, à lire ; -1 sans tube
}

fn cmd_init(c: ptr<Cmd>, envp: ?ptr<ptr<u8>>) {
    vec_init(u8, &c[0].text)
    vec_init(u64, &c[0].ends)
    c[0].envp = envp
}

fn cmd_free(c: ptr<Cmd>, h: ptr<Heap>) {
    vec_free(u8, &c[0].text, h)
    vec_free(u64, &c[0].ends, h)
}

// un argument de plus (un 0 dedans le couperait : refusé) ; 0 : le tas refuse
fn cmd_arg(c: ptr<Cmd>, h: ptr<Heap>, s: slice<u8>) -> bool {
    for (var j: u64 = 0; j < s.len; j += 1) {
        if (s[j] == 0) {
            return 0
        }
    }
    if (!vec_extend(u8, &c[0].text, h, s) || !vec_push(u8, &c[0].text, h, 0)) {
        return 0
    }
    return vec_push(u64, &c[0].ends, h, c[0].text.len)
}

// le texte de l'argument k, sans son 0
fn cmd_arg_text(c: ptr<Cmd>, k: u64) -> slice<u8> {
    var t: slice<u8> = vec_slice(u8, &c[0].text)
    var e: slice<u64> = vec_slice(u64, &c[0].ends)
    var start: u64 = 0
    if (k > 0) {
        start = e[k - 1]
    }
    return t[start..e[k] - 1]
}

// la valeur de NAME= dans envp, ou def
fn _proc_env(envp: ?ptr<ptr<u8>>, name: slice<u8>, def: slice<u8>) -> slice<u8> {
    if (envp == 0) {
        return def
    }
    unsafe { var e: ptr<ptr<u8>> = envp }
    var k: u64 = 0
    while (1) {
        unsafe { var s: u64 = u64(e[k]) }
        if (s == 0) {
            return def
        }
        unsafe { var p: ptr<u8> = e[k] }
        var n: u64 = 0
        unsafe {
            while (p[n] != 0) {
                n += 1
            }
        }
        unsafe { var t: slice<u8> = slice(p, n) }
        if (n > name.len && t[name.len] == '=') {
            var same: u64 = 1
            for (var j: u64 = 0; j < name.len; j += 1) {
                if (t[j] != name[j]) {
                    same = 0
                }
            }
            if (same != 0) {
                return t[name.len + 1..n]
            }
        }
        k += 1
    }
    return def
}

// les chemins à essayer pour le programme, chacun fini par 0, dans paths ; 0 : le tas refuse
fn _proc_paths(c: ptr<Cmd>, h: ptr<Heap>, paths: ptr<Vec<u8>>) -> bool {
    var name: slice<u8> = cmd_arg_text(c, 0)
    for (var j: u64 = 0; j < name.len; j += 1) {
        if (name[j] == '/') {
            return vec_extend(u8, paths, h, name) && vec_push(u8, paths, h, 0)
        }
    }
    var dirs: slice<u8> = _proc_env(c[0].envp, "PATH", "/bin:/usr/bin")
    var start: u64 = 0
    for (var i: u64 = 0; i <= dirs.len; i += 1) {
        if (i == dirs.len || dirs[i] == ':') {
            var ok: bool = 1
            if (i == start) {
                ok = vec_push(u8, paths, h, '.')                 // un élément vide : le répertoire courant
            } else {
                ok = vec_extend(u8, paths, h, dirs[start..i])
            }
            if (!ok || !vec_push(u8, paths, h, '/') || !vec_extend(u8, paths, h, name) || !vec_push(u8, paths, h, 0)) {
                return 0
            }
            start = i + 1
        }
    }
    return 1
}

fn _proc_close(fd: i64) {
    if (fd >= 0) {
        sys_close(i32(fd))
    }
}

// un tube O_CLOEXEC : (lecture, écriture), ou (erreur, -1)
fn _proc_pipe() -> (i64, i64) {
    var fds: [i32; 2]
    var r: i64 = sys_pipe2(&fds[0], O_CLOEXEC)
    if (r < 0) {
        return (r, -1)
    }
    return (i64(fds[0]), i64(fds[1]))
}

// l'enfant, après clone : dup3, execve, exit_group, rien d'autre
fn _proc_child(ends: ptr<i64>, paths: slice<u8>, argv: ptr<u64>, envp: ptr<u64>) {
    for (var k: u64 = 0; k < 3; k += 1) {
        unsafe { var fd: i64 = ends[k] }
        if (fd >= 0 && sys_dup3(i32(fd), i32(k), 0) < 0) {
            sys_exit_group(127)
        }
    }
    var start: u64 = 0
    for (var i: u64 = 0; i < paths.len; i += 1) {
        if (paths[i] == 0) {
            sys_execve(&paths[start], argv, envp)
            start = i + 1
        }
    }
    sys_exit_group(127)
}

// lance c ; 0 : lancé, p rempli ; un négatif : l'erreur du noyau (rien ne reste ouvert)
fn proc_spawn(p: ptr<Proc>, c: ptr<Cmd>, io: u64, h: ptr<Heap>) -> i64 {
    if (c[0].ends.len == 0) {
        return -22                                               // EINVAL : pas de programme
    }
    var paths: Vec<u8>
    var av: Vec<u64>
    var ev: Vec<u64>
    vec_init(u8, &paths)
    vec_init(u64, &av)
    vec_init(u64, &ev)
    var r: i64 = _proc_vectors(c, h, &paths, &av, &ev)
    if (r == 0) {
        r = _proc_fork(p, io, vec_slice(u8, &paths), &av, &ev)
    }
    vec_free(u8, &paths, h)
    vec_free(u64, &av, h)
    vec_free(u64, &ev, h)
    return r
}

// argv et envp en tableaux de pointeurs finis par 0, les chemins à essayer ; -12 : le tas refuse
fn _proc_vectors(c: ptr<Cmd>, h: ptr<Heap>, paths: ptr<Vec<u8>>, av: ptr<Vec<u64>>, ev: ptr<Vec<u64>>) -> i64 {
    if (!_proc_paths(c, h, paths)) {
        return -12
    }
    var t: slice<u8> = vec_slice(u8, &c[0].text)
    var e: slice<u64> = vec_slice(u64, &c[0].ends)
    var start: u64 = 0
    for (var k: u64 = 0; k < e.len; k += 1) {
        if (!vec_push(u64, av, h, u64(&t[start]))) {
            return -12
        }
        start = e[k]
    }
    if (!vec_push(u64, av, h, 0)) {
        return -12
    }
    var given: ?ptr<ptr<u8>> = c[0].envp
    if (given != 0) {
        var envp: ptr<ptr<u8>> = given
        var k: u64 = 0
        unsafe {
            while (u64(envp[k]) != 0) {
                if (!vec_push(u64, ev, h, u64(envp[k]))) {
                    return -12
                }
                k += 1
            }
        }
    }
    if (!vec_push(u64, ev, h, 0)) {
        return -12
    }
    return 0
}

// les tubes, clone, et dans le parent les bouts de l'enfant fermés
fn _proc_fork(p: ptr<Proc>, io: u64, paths: slice<u8>, av: ptr<Vec<u64>>, ev: ptr<Vec<u64>>) -> i64 {
    var mine: [i64; 3]                                           // les bouts du parent
    var theirs: [i64; 3]                                         // ceux de l'enfant (0, 1, 2)
    var err: i64 = 0
    for (var k: u64 = 0; k < 3; k += 1) {
        mine[k] = -1
        theirs[k] = -1
        if ((io & (1 << k)) != 0 && err == 0) {
            var (rd: i64, wr: i64) = _proc_pipe()
            if (wr < 0) {
                err = rd
            } else if (k == 0) {
                theirs[0] = rd
                mine[0] = wr
            } else {
                theirs[k] = wr
                mine[k] = rd
            }
        }
    }
    var pid: i64 = err
    if (err == 0) {
        pid = sys_fork()
    }
    if (pid == 0) {
        _proc_child(&theirs[0], paths, _proc_data(av), _proc_data(ev))
    }
    for (var k: u64 = 0; k < 3; k += 1) {
        _proc_close(theirs[k])
        if (pid < 0) {
            _proc_close(mine[k])
        }
    }
    if (pid < 0) {
        return pid
    }
    p[0].pid = pid
    p[0].fd_in = mine[0]
    p[0].fd_out = mine[1]
    p[0].fd_err = mine[2]
    return 0
}

fn _proc_data(v: ptr<Vec<u64>>) -> ptr<u64> {
    var s: slice<u64> = vec_slice(u64, v)
    return &s[0]
}

// la fin de p : le code de sortie, ou -signal (subprocess.returncode) ; les tubes restent à fermer
fn proc_wait(p: ptr<Proc>) -> i64 {
    var st: [i32; 1]
    st[0] = 0
    var r: i64 = sys_wait4(p[0].pid, &st[0], 0)
    while (r == EINTR) {
        r = sys_wait4(p[0].pid, &st[0], 0)
    }
    if (r < 0) {
        return r - 1000                                          // pas un enfant : sous tout code
    }
    var s: u64 = u64(st[0]) & 65535
    if ((s & 127) == 0) {
        return i64(s >> 8)
    }
    return 0 - i64(s & 127)
}

// les tubes de p fermés
fn proc_close(p: ptr<Proc>) {
    _proc_close(p[0].fd_in)
    _proc_close(p[0].fd_out)
    _proc_close(p[0].fd_err)
    p[0].fd_in = -1
    p[0].fd_out = -1
    p[0].fd_err = -1
}

// subprocess.run(capture_output=True, input=input) : le code (proc_wait), out et err complétés ;
// un négatif sous -1000 ou l'erreur du lancement : voir proc_spawn
fn proc_run(c: ptr<Cmd>, input: slice<u8>, out: ptr<Vec<u8>>, err: ptr<Vec<u8>>, h: ptr<Heap>) -> i64 {
    if (input.len > 0) {
        var ign: [u64; 4]
        ign[0] = 1                                               // SIG_IGN
        ign[1] = 0
        ign[2] = 0
        ign[3] = 0
        var none: ?ptr<u64> = 0
        sys_rt_sigaction(SIGPIPE, &ign[0], none)
    }
    var p: Proc
    var r: i64 = proc_spawn(&p, c, PROC_PIPE_IN | PROC_PIPE_OUT | PROC_PIPE_ERR, h)
    if (r < 0) {
        return r
    }
    var sent: u64 = 0
    if (input.len == 0) {
        _proc_close(p.fd_in)
        p.fd_in = -1
    }
    var ok: bool = 1
    while (ok && (p.fd_in >= 0 || p.fd_out >= 0 || p.fd_err >= 0)) {
        var fds: [u64; 3]
        fds[0] = _proc_pollfd(p.fd_in, POLLOUT)
        fds[1] = _proc_pollfd(p.fd_out, POLLIN)
        fds[2] = _proc_pollfd(p.fd_err, POLLIN)
        var n: i64 = sys_ppoll(&fds[0], 3)
        if (n == EINTR) {
            continue
        }
        if (n < 0) {
            break
        }
        if (p.fd_in >= 0 && (fds[0] >> 48) != 0) {
            var w: i64 = sys_write(i32(p.fd_in), &input[sent], input.len - sent)
            if (w > 0) {
                sent += u64(w)
            }
            if ((w < 0 && w != EINTR) || sent == input.len) {    // fini, ou l'enfant ne lit plus (EPIPE)
                _proc_close(p.fd_in)
                p.fd_in = -1
            }
        }
        if (p.fd_out >= 0 && (fds[1] >> 48) != 0) {
            if (!_proc_drain(&p.fd_out, out, h)) {
                ok = 0
            }
        }
        if (p.fd_err >= 0 && (fds[2] >> 48) != 0) {
            if (!_proc_drain(&p.fd_err, err, h)) {
                ok = 0
            }
        }
    }
    proc_close(&p)
    var code: i64 = proc_wait(&p)
    if (!ok) {
        return -12
    }
    return code
}

// struct pollfd en un mot : fd, events ; un fd négatif est ignoré par le noyau
fn _proc_pollfd(fd: i64, events: u64) -> u64 {
    return (u64(fd) & 4294967295) | (events << 32)
}

// ce qui est prêt sur *fd ajouté à v ; fermé à la fin ; 0 : le tas refuse
fn _proc_drain(fd: ptr<i64>, v: ptr<Vec<u8>>, h: ptr<Heap>) -> bool {
    var buf: [u8; 4096]
    var n: i64 = sys_read(i32(fd[0]), &buf[0], 4096)
    if (n == EINTR) {
        return 1
    }
    if (n <= 0) {
        _proc_close(fd[0])
        fd[0] = -1
        return 1
    }
    return vec_extend(u8, v, h, buf[0..u64(n)])
}
