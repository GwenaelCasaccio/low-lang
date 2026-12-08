"""Static bounds on a loop's throughput, and the full loop report."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from cpu_lang.ir import IrFunction, IrLoop, RegOp
from cpu_lang.registers import RegClass
from cpu_lang.sim import memory
from cpu_lang.sim.interp import InterpError
from cpu_lang.sim.lower import LoweredInstr, lower_body
from cpu_lang.sim.pipeline import LoadLatency, SimResult, simulate
from cpu_lang.syntax import Expect
from cpu_lang.uarch.model import Uarch

_EPS = 1e-9


@dataclass(frozen=True)
class Bound:
    kind: str  # "ports" | "front-end" | "dépendances"
    cycles: float
    detail: str


def port_bound(body: list[LoweredInstr]) -> tuple[float, frozenset[int]]:
    """Exact lower bound from port pressure: max over port sets S of |uops restricted to S| / |S|."""
    sets = [u.ports for li in body for u in li.uops if u.ports]
    used = sorted(set().union(*sets)) if sets else []
    best, best_set = 0.0, frozenset[int]()
    for mask in range(1, 1 << len(used)):
        subset = frozenset(p for i, p in enumerate(used) if mask >> i & 1)
        value = sum(1 for s in sets if s <= subset) / len(subset)
        if value > best + _EPS or (abs(value - best) < _EPS and value > 0 and len(subset) < len(best_set)):
            best, best_set = value, subset
    return best, best_set


def frontend_bound(body: list[LoweredInstr], ua: Uarch) -> float:
    return sum(max(1, li.fused_uops) for li in body) / ua.issue_width


def dependency_bound(body: list[LoweredInstr], iterations: int = 64) -> tuple[float, list[int]]:
    """Loop-carried latency bound with infinite resources, and the critical recurrence.

    Returns cycles per iteration and the body indices of the instructions on the critical chain.
    """
    type Key = tuple[int, int]
    ready: dict[str, tuple[int, Key]] = {}
    finish: dict[Key, int] = {}
    pred: dict[Key, Key | None] = {}
    for it in range(iterations):
        for idx, li in enumerate(body):
            done: list[tuple[int, Key | None]] = []
            for u in li.uops:
                start, src = 0, None
                for r in u.reg_srcs:
                    if r in ready and ready[r][0] > start:
                        start, src = ready[r]
                for j in u.uop_srcs:
                    if done[j][0] > start or (done[j][0] == start and src is None):
                        start, src = done[j]
                done.append((start + u.latency, src))
                for w in u.writes:
                    ready[w] = (start + u.latency, (it, idx))
            end, src = max(done, default=(0, None), key=lambda d: d[0])
            finish[(it, idx)] = end
            pred[(it, idx)] = src

    hi, lo = iterations - 1, iterations // 2
    slopes = [(finish[(hi, i)] - finish[(lo, i)]) / (hi - lo) for i in range(len(body))]
    bound = max(slopes, default=0.0)
    if bound < _EPS:
        return 0.0, []
    head = max(range(len(body)), key=lambda i: (slopes[i], finish[(hi, i)]))
    chain: set[int] = set()
    node: Key | None = (hi, head)
    while node is not None and node[0] >= hi - 3:
        if node[0] == hi - 2:
            chain.add(node[1])
        node = pred[node]
    return bound, sorted(chain)


@dataclass
class ExpectResult:
    expect: Expect
    actual: float
    ok: bool


@dataclass
class LoopReport:
    function: str
    loop: IrLoop
    uarch: Uarch
    body: list[LoweredInstr]
    bounds: list[Bound]
    chain: list[int]
    sim: SimResult
    expects: list[ExpectResult] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    memory: memory.MemoryProfile | None = None
    memory_error: str | None = None
    gpr_used: int = 0
    vec_used: int = 0

    @property
    def fused_uops(self) -> int:
        return sum(max(1, li.fused_uops) for li in self.body)

    @property
    def unfused_uops(self) -> int:
        return sum(1 for li in self.body for u in li.uops if u.ports)

    @property
    def memory_bound(self) -> float:
        return next((b.cycles for b in self.bounds if b.kind == "mémoire"), 0.0)

    @property
    def cycles_per_iter(self) -> float:
        """Pipeline result, unless moving the data takes longer (the pipeline does not model bandwidth)."""
        return max(self.sim.cycles_per_iter, self.memory_bound)

    @property
    def bandwidth_limited(self) -> bool:
        return self.memory_bound > self.sim.cycles_per_iter + _EPS

    @property
    def bottleneck(self) -> Bound:
        return max(self.bounds, key=lambda b: b.cycles)

    @property
    def failed(self) -> bool:
        return any(not e.ok for e in self.expects)


def _check(value: float, op: str, target: float) -> bool:
    return {
        "<": value < target - _EPS,
        "<=": value <= target + _EPS,
        ">": value > target + _EPS,
        ">=": value >= target - _EPS,
        "==": abs(value - target) < 0.05,
        "!=": abs(value - target) >= 0.05,
    }[op]


def _ports_label(ua: Uarch, ports: frozenset[int]) -> str:
    return "+".join(ua.port_name(p) for p in sorted(ports))


def _load_latency(body: list[LoweredInstr], loop: IrLoop, ua: Uarch, prof: memory.MemoryProfile) -> LoadLatency:
    """Map each dynamic load of the pipeline to the latency of the level that served it."""
    position = {id(instr): k for k, instr in enumerate(loop.instrs())}
    first_instr = [position[id(li.instrs[0])] for li in body]
    vector = [any(isinstance(o, RegOp) and o.info.cls is RegClass.VEC for o in li.instrs[0].operands) for li in body]

    def latency(it: int, idx: int) -> int:
        return memory.load_latency(ua, prof.level_of(it, first_instr[idx]), vector[idx])

    return latency


def analyze_loop(
    fn: IrFunction,
    loop: IrLoop,
    ua: Uarch,
    iterations: int = 200,
    *,
    data: dict[str, int] | None = None,
    warm: bool = True,
    prefetch: bool = True,
) -> LoopReport:
    body = lower_body(loop.instrs(), ua)
    prof: memory.MemoryProfile | None = None
    memory_error: str | None = None
    values = {**fn.data, **(data or {})}
    if values and ua.caches:
        try:
            prof = memory.profile(fn, loop, ua, values, warm=warm, prefetch=prefetch)
        except InterpError as exc:
            memory_error = str(exc)
    pb, pset = port_bound(body)
    fb = frontend_bound(body, ua)
    db, chain = dependency_bound(body)
    unfused = sum(1 for li in body for u in li.uops if u.ports if u.ports <= pset)
    fused = sum(max(1, li.fused_uops) for li in body)
    bounds = [
        Bound("ports", pb, f"{unfused} uops sur {_ports_label(ua, pset)}" if pset else "aucun uop"),
        Bound("front-end", fb, f"{fused} uops fusionnés / {ua.issue_width} par cycle"),
        Bound("dépendances", db, "chaîne portée par la boucle" if chain else "aucune chaîne portée"),
    ]
    if prof is not None:
        mb, label = memory.bandwidth_bound(ua, prof)
        bounds.append(Bound("mémoire", mb, label or "tout tient en L1"))
    latency = _load_latency(body, loop, ua, prof) if prof is not None else None
    sim = simulate(body, ua, iterations, latency)
    report = LoopReport(fn.name, loop, ua, body, bounds, chain, sim, memory=prof, memory_error=memory_error)

    metrics = {"cycles_per_iter": report.cycles_per_iter, "uops_per_iter": float(report.fused_uops)}
    if prof is not None:
        metrics["l1_misses_per_iter"] = prof.l1_misses_per_iter()
    missing: list[str] = []
    for e in loop.expects:
        if e.metric in metrics:
            actual = metrics[e.metric]
            report.expects.append(ExpectResult(e, actual, _check(actual, e.op, e.value)))
        else:
            missing.append(e.metric)

    regs = {o.info.canonical: o.info.cls for i in loop.instrs() for o in i.operands if isinstance(o, RegOp)}
    report.gpr_used = sum(1 for c in regs.values() if c is RegClass.GPR)
    report.vec_used = sum(1 for c in regs.values() if c is RegClass.VEC)
    report.hints = _hints(report, pb, pset, fb, db)
    report.hints += [f"@expect({m} ...) ignoré: il faut des tailles de données (@data ou --data)." for m in missing]
    return report


def _hints(r: LoopReport, pb: float, pset: frozenset[int], fb: float, db: float) -> list[str]:
    ua = r.uarch
    hints: list[str] = []
    others = max(pb, fb)
    if db > others + _EPS and others > 0:
        lines = ", ".join(str(r.body[i].line) for i in r.chain)
        k = math.ceil(db / others)
        hints.append(
            f"La chaîne de dépendances (ligne {lines}) impose {db:g} c/itér. alors que ports et front-end "
            f"permettraient {others:.2f}: multiplie par ≈{k} le nombre de chaînes indépendantes (accumulateurs)."
        )
    elif pb >= fb and pb > 0 and pset:
        kind = "de load " if pset <= ua.load_ports else ""
        hints.append(
            f"Ports {kind}{_ports_label(ua, pset)} saturés: réduis les uops qui ne peuvent aller que là, "
            "ou déplace-les vers d'autres ports par un autre choix d'instruction."
        )
    elif fb > pb:
        hints.append(
            f"Limite front-end: {r.fused_uops} uops fusionnés pour {ua.issue_width}/cycle. "
            "Réduis le nombre d'instructions (fusions, adressage, déroulage)."
        )
    if not r.bandwidth_limited and r.sim.cycles_per_iter > r.bottleneck.cycles * 1.15 + 0.05:
        hints.append(
            "Le simulateur trouve plus lent que les bornes: conflits d'ordonnancement entre ports "
            "ou chaînes qui se gênent. Regarde la timeline."
        )
    unlaminated = [li for li in r.body if any("dé-lamination" in n for n in li.notes)]
    if unlaminated:
        extra = sum(li.fused_uops - 1 for li in unlaminated)
        hints.append(
            f"{len(unlaminated)} instruction(s) avec adressage indexé sont dé-laminées (+{extra} slots au renommage): "
            "un pointeur incrémenté ([p + 32] au lieu de [p + i*4 + 32]) garde la micro-fusion."
        )
    if r.memory_error:
        hints.append(f"Simulation des caches impossible: {r.memory_error}.")
    if r.memory is not None:
        mb = r.memory_bound
        if mb > others + _EPS and mb >= db:
            hints.append(
                "Boucle limitée par la mémoire: le calcul attend les données. Réduire les octets par itération "
                "(types plus petits, blocking pour réutiliser ce qui est en cache) aide plus que d'optimiser les uops."
            )
        if r.memory.truncated:
            hints.append(
                f"Simulation des caches tronquée à {r.memory.iterations} itérations: résultats d'un régime établi, "
                "sans réutilisation entre appels."
            )
    if r.vec_used >= ua.vector_regs:
        hints.append(f"Tous les registres vecteur ({ua.vector_regs}) sont utilisés: plus de marge pour dérouler.")
    unmodeled = sorted({li.instrs[0].mnemonic for li in r.body if not li.modeled})
    if unmodeled:
        hints.append(f"Coût inconnu du modèle pour: {', '.join(unmodeled)} (valeurs par défaut utilisées).")
    return hints
