"""Terminal rendering (Rich)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from cpu_lang.bench import BenchResult, MpmdResult, WholeResult
from cpu_lang.explore import best
from cpu_lang.ir import Diagnostic, Level, Program
from cpu_lang.mca import McaResult

if TYPE_CHECKING:
    from pathlib import Path

    from cpu_lang.advise import Advice
    from cpu_lang.against import Against
    from cpu_lang.calibrate import Estimate
    from cpu_lang.equivalence import Compared
    from cpu_lang.explore import Point
    from cpu_lang.exploreopt import Explored
    from cpu_lang.profile import Profile
    from cpu_lang.uarch.model import Uarch
from cpu_lang.sim.analysis import USEFUL_HINT, LoopReport
from cpu_lang.sim.frontend import Source
from cpu_lang.sim.mpmd import MpmdReport, ThreadRun
from cpu_lang.sim.pipeline import InstRecord

TIMELINE_LEGEND = "D renommage · = attente opérandes/port · e exécution · - attente retrait · R retrait"
HYPOTHESES = (
    "Hypothèses: loads toujours en L1, branchements toujours prédits, "
    "pas d'aliasing store→load (sauf pile: rsp ± k). "
    "Coûts: mesures uops.info (CC BY 3.0) sinon table manuelle ; certaines latences sont des bornes sup."
)


def print_diagnostics(console: Console, diags: list[Diagnostic], path: str) -> None:
    for d in diags:
        style = "bold red" if d.level is Level.ERROR else "yellow"
        console.print(Text.assemble((f"{d.file or path}:{d.line}: ", "bold"), (f"{d.level}: ", style), d.message))


def _summary(r: LoopReport) -> Table:
    t = Table(box=None, show_header=False, padding=(0, 2))
    t.add_column(style="bold")
    t.add_column()
    sim = r.sim
    n_instrs = r.instructions
    in_code = sum(len(li.instrs) for li in r.body)
    cpi = Text(f"{r.cycles_per_iter:.2f}", style="bold cyan")
    if r.bandwidth_limited:
        cpi.append(f"  limité par la bande passante mémoire (pipeline seul: {sim.cycles_per_iter:.2f})", style="")
    elif r.smt_limited:
        cpi.append(f"  limité par l'autre thread du cœur (pipeline seul: {sim.cycles_per_iter:.2f})", style="")
    t.add_row("cycles / itération", cpi)
    shown = f"{n_instrs:.3g} exécutées / itération" + (
        f" sur {in_code} dans le code" if round(n_instrs) != in_code else ""
    )
    t.add_row("IPC", f"{n_instrs / r.cycles_per_iter if r.cycles_per_iter else 0:.2f}  ({shown})")
    t.add_row("uops / itération", f"{r.fused_uops:.3g} fusionnés (renommage) · {r.unfused_uops:.3g} exécutés (ports)")
    worst = r.bottleneck
    for b in r.bounds:
        mark = Text(" ◀ goulot", style="bold red") if b is worst and b.cycles > 0 else Text("")
        t.add_row(f"borne {b.kind}", Text.assemble(f"{b.cycles:.2f}  ", (b.detail, "dim"), mark))
    t.add_row("front-end", _frontend_text(r))
    if r.footprint is not None:
        t.add_row("code", _code_text(r))
    gprs = 31 if r.uarch.isa == "aarch64" else 16  # x0-x30 / rax-r15
    t.add_row("registres", f"{r.gpr_used}/{gprs} gpr · {r.vec_used}/{r.uarch.vector_regs} vecteur")
    if r.vector is not None and (r.vector.packed or r.vector.scalar):
        v = r.vector
        width = f"{v.bits} bits" if v.bits else "aucune opération vectorielle"
        text = f"{width} · {v.packed} op. vectorielle(s), {v.scalar} flottante(s) scalaire(s) / itér."
        t.add_row("vectorisation", Text(text, style="" if v.bits else "yellow"))
    if r.allocation:
        t.add_row("allocation", Text(", ".join(f"{v} → {reg}" for v, reg in r.allocation.items())))
    if r.checks:
        t.add_row("vérifications", Text("\n".join(r.checks)))  # bornes (slices.py), débordement (ranged.py)
    if r.copies:
        t.add_row("copies", Text("\n".join(r.copies)))
    if r.costs:  # each construction: with it, then without it
        lines = [f"{kind} ({n} instr.) : {cycles:.2f} c/itér." for kind, n, cycles in r.costs]
        t.add_row("coût par construction", Text("\n".join(lines)))
    measured = sum(1 for li in r.body if li.measured)
    style = "green" if measured == len(r.body) else "yellow"
    if r.uarch.isa == "aarch64":
        modeled = sum(1 for li in r.body if li.modeled)
        style = "green" if modeled == len(r.body) else "yellow"
        t.add_row("coûts", Text.assemble((f"{modeled}/{len(r.body)}", style), " instructions du modèle LLVM du N2"))
    else:
        t.add_row(
            "coûts",
            Text.assemble(
                (f"{measured}/{len(r.body)}", style), " instructions mesurées (uops.info), le reste: table manuelle"
            ),
        )
    for e in r.expects:
        icon, style = ("✔", "green") if e.ok else ("✘", "bold red")
        t.add_row(
            Text(f"@expect {icon}", style=style),
            Text(f"{e.expect}   (obtenu {e.text})", style=style),
        )
    return t


def _sizes(r: LoopReport) -> list[int]:
    """Encoded size in bytes of each body entry (a macro-fused pair counts both instructions)."""
    if r.layout is None:
        return []
    instrs = r.code.instrs if r.code is not None else r.loop.instrs()
    at = {id(i): k for k, i in enumerate(instrs)}
    return [sum(r.layout.lengths[at[id(i)]] for i in li.instrs) for li in r.body]


def _code_text(r: LoopReport) -> Text:
    f, ua = r.footprint, r.uarch
    assert f is not None
    fns = f" ({f.functions} fonctions)" if f.functions > 1 else ""
    out = Text(f"{f.lines} ligne(s) de 64 o{fns}")

    def fit(ok: bool, what: str) -> None:
        out.append(" · ")
        out.append(f"{'tient' if ok else 'déborde'} {what}", style="green" if ok else "bold red")

    if ua.l1i is not None:
        fit(f.fits_l1i, f"du L1i ({_bytes(ua.l1i.size)})" if not f.fits_l1i else f"dans le L1i ({_bytes(ua.l1i.size)})")
    if ua.dsb_uops:
        fit(f.fits_dsb, f"{'dans' if f.fits_dsb else 'de'} l'uop cache ({f.uops}/{ua.dsb_uops} uops)")
    if r.decoded_windows:
        out.append(
            f" · {r.decoded_windows} fenêtre(s) de 64 o en partie hors de l'uop cache (plus de {ua.dsb_window_ways} "
            f"voies : une voie finit à un saut toujours pris, à {ua.dsb_way_uops} uops) : décodeurs, "
            f"~{ua.dsb_switch_penalty} cycles par bascule",
            style="bold red",
        )
    if ua.btb_entries:
        fit(f.fits_btb, f"{'dans le' if f.fits_btb else 'du'} BTB ({f.branch_sites}/{ua.btb_entries} sauts)")
    if r.l1i_misses_per_iter:
        out.append(f" · {r.l1i_misses_per_iter:.2f} miss L1i/itér.", style="bold red")
    if r.cold is not None and r.cold.lines:
        out.append(f" · 1er passage à froid: {r.cold.lines} ligne(s), ≈{r.cold.cycles} cycles une fois", style="dim")
    return out


def _frontend_text(r: LoopReport) -> Text:
    ua = r.uarch
    if r.source is Source.LSD:
        src = f"LSD: boucle rejouée depuis l'IDQ (≤ {ua.lsd_uops} uops), ni uop cache ni décodeurs"
    elif r.source is Source.MITE and ua.decode_clusters > 1:
        src = f"décodeurs: {ua.decode_clusters} grappes × {ua.decode_width} instr./cycle (pas d'uop cache)"
    elif r.source is Source.MITE:
        src = f"décodeurs legacy (MITE): {ua.fetch_bytes} o alignés, {ua.decode_width} instr./cycle"
    else:
        src = f"uop cache (DSB): {ua.dsb_width} uops/cycle"
    out = Text(src)
    if r.layout is not None:
        lay = r.layout
        out.append(
            f" · {lay.size} o sur {lay.lines()} ligne(s) de 64 o, début à +{lay.start % 64}",
            style="dim",
        )
    elif r.layout_error:
        out.append(f" · disposition inconnue ({r.layout_error})", style="dim")
    out.append(f" · {r.taken_per_iter:.2g} saut(s) pris/itér.", style="dim")
    return out


def _ports_table(r: LoopReport) -> Table:
    used = sorted(
        {p for usage in r.sim.port_usage for p in usage} | {p for li in r.body for u in li.uops for p in u.ports}
    )
    t = Table(
        box=box.SIMPLE_HEAD, padding=(0, 1), title="pression sur les ports (uops / itération)", title_style="bold"
    )
    t.add_column("ligne", justify="right", style="dim")
    t.add_column("instruction")
    sizes = _sizes(r)
    if sizes:
        t.add_column("o", justify="right", style="dim")
    for p in used:
        t.add_column(r.uarch.port_name(p), justify="right")
    t.add_column("notes", style="dim")

    def cell(v: float) -> Text:
        if v < 0.005:
            return Text("")
        style = "bold red" if v >= 0.95 else ("yellow" if v >= 0.5 else "")
        return Text(f"{v:.2f}", style=style)

    origin: tuple[str | None, int] = (None, 0)
    for idx, li in enumerate(r.body):
        first = li.instrs[0]
        if first.origin is not None and (first.origin, first.line) != origin:
            filler = [""] * ((1 if sizes else 0) + len(used) + 1)
            t.add_row(str(li.line), Text(first.origin, style="italic green"), *filler)
        origin = (first.origin, first.line)
        crit = idx in r.chain
        owner = r.owner(idx)
        text = Text(f"↳ {owner}: " if owner != r.function else "", style="cyan")
        text.append(li.text, style="bold magenta" if crit else "")
        if crit:
            text.append(" ◆", style="magenta")
        size = [str(sizes[idx])] if sizes else []
        t.add_row(
            str(li.line),
            text,
            *size,
            *(cell(r.sim.port_usage[idx].get(p, 0.0)) for p in used),
            Text("; ".join(li.notes)),
        )
    cpi = r.sim.cycles_per_iter or 1.0  # port occupancy of the pipeline run
    totals = [r.sim.port_totals.get(p, 0.0) for p in used]
    t.add_section()
    pad = [""] if sizes else []
    t.add_row("", Text("total", style="bold"), *pad, *(Text(f"{v:.2f}", style="bold") for v in totals), "")
    t.add_row(
        "",
        Text("occupation", style="bold"),
        *pad,
        *(Text(f"{v / cpi:.0%}", style="bold red" if v / cpi >= 0.95 else "") for v in totals),
        "",
    )
    return t


def _timeline_row(rec: InstRecord, width: int) -> Text:
    row = Text()
    for c in range(width):
        if c == rec.rename:
            row.append("D", "cyan")
        elif c == rec.retire:
            row.append("R", "green")
        elif rec.dispatch is not None and rec.dispatch <= c < rec.complete:
            row.append("e", "bold yellow")
        elif rec.rename < c < (rec.dispatch if rec.dispatch is not None else rec.complete):
            row.append("=", "dim")
        elif rec.rename < c < rec.retire:
            row.append("-", "dim")
        else:
            row.append(".", "grey30")
    return row


def _timeline(r: LoopReport, iterations: int, max_width: int) -> Table:
    recs = [x for x in r.sim.records if x.it < iterations]
    width = min(max((x.retire for x in recs), default=0) + 1, max_width)
    t = Table(
        box=box.SIMPLE_HEAD,
        padding=(0, 1),
        title="timeline (cycles)",
        title_style="bold",
    )
    t.add_column("[it,i]", style="dim")
    tens = "".join(str(c // 10 % 10) if c % 10 == 0 else " " for c in range(width))
    t.add_column(Text(tens + "\n" + "".join(str(c % 10) for c in range(width))), no_wrap=True)
    t.add_column("instruction", no_wrap=True)
    for x in recs:
        if x.rename >= width:
            break
        t.add_row(Text(f"[{x.it},{x.idx}]"), _timeline_row(x, width), Text(r.body[x.idx].text))
    return t


def _branch_section(r: LoopReport) -> list[Table | Text]:
    t = Table(
        box=box.SIMPLE_HEAD,
        padding=(0, 1),
        title=f"branchements (prédicteur {r.predictor})",
        title_style="bold",
    )
    t.add_column("ligne", justify="right", style="dim")
    t.add_column("branchement")
    t.add_column("issues", style="dim")
    t.add_column("condition vraie", justify="right")
    t.add_column("mal prédit", justify="right")
    t.add_column("coût c/itér.", justify="right")
    cost = r.uarch.mispredict_penalty + 2
    for b in r.branches:
        rate = b.mispredict_rate
        style = "green" if rate < 0.02 else ("yellow" if rate < 0.10 else "bold red")
        t.add_row(
            str(b.line),
            Text(b.text),
            b.source,
            f"{b.condition_true:.0%}",
            Text(f"{rate:.1%}", style=style),
            Text(f"{b.mispredicts_per_iter * cost:.2f}", style=style),
        )
    note = Text(
        f"Une mauvaise prédiction bloque le renommage jusqu'à la résolution du branchement, "
        f"puis ~{r.uarch.mispredict_penalty} cycles de redirection (approximation).",
        style="dim italic",
    )
    return [t, note]


def _memory_section(r: LoopReport) -> list[Table | Text]:
    prof = r.memory
    assert prof is not None
    data = ", ".join(f"{k}={v}" for k, v in prof.data.items())
    mode = "appels répétés (données déjà en cache si elles tiennent)" if prof.warm else "cache froid"
    head = Text.assemble(
        ("mémoire: ", "bold"),
        f"{data} · empreinte {_bytes(prof.footprint)} · {prof.iterations} itérations · {mode} · "
        f"prefetch {'actif' if prof.prefetch else 'désactivé'}",
    )
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), title="niveau qui sert chaque load", title_style="bold")
    t.add_column("ligne", justify="right", style="dim")
    t.add_column("instruction")
    for name in prof.level_names:
        t.add_column(name, justify="right")
    styles = ["green", "yellow", "dark_orange", "bold red"]
    instrs = r.code.instrs if r.code is not None else r.loop.instrs()
    owners = r.code.owner if r.code is not None else [r.function] * len(instrs)
    for idx, counts in sorted(prof.per_instr.items()):
        total = sum(counts.values()) or 1
        cells = []
        for lvl in range(len(prof.level_names)):
            share = counts.get(lvl, 0) / total
            cells.append(Text(f"{share:.0%}" if share else "", style=styles[min(lvl, 3)] if share >= 0.05 else ""))
        where = f"↳ {owners[idx]}: " if owners[idx] != r.function else ""
        t.add_row(str(instrs[idx].line), Text(where + instrs[idx].source), *cells)
    traffic = " · ".join(
        f"{prof.level_names[k + 1]}→{prof.level_names[k]} {v:.0f} o" for k, v in enumerate(prof.traffic) if v
    )
    foot = Text.assemble(
        ("trafic par itération (avec prefetch): ", "bold"),
        traffic or "aucun (tout reste en L1)",
        f" · miss L1 par itération: {prof.l1_misses_per_iter():.2f}",
        f" · TLB (pages de {_bytes(prof.page)}, {prof.pages} touchées): {prof.dtlb_misses_per_iter:.2f} défauts DTLB, "
        f"{prof.page_walks_per_iter:.2f} parcours de table / itér.",
        f" · store → load par la mémoire: {prof.forwarded_per_iter:.2f} transférés"
        + (f", {prof.forward_fails_per_iter:.2f} bloqués" if prof.forward_fails else "")
        + " / itér."
        + (
            f" · {prof.threads} cœurs: {prof.sharing_per_iter:.2f} lignes reprises à un autre cœur / itér."
            f" (faux partage {prof.false_sharing_per_iter:.2f})"
            if prof.threads > 1
            else ""
        ),
        " · octets utiles: ",
        (f"{prof.useful_ratio:.0%}", "bold red" if prof.useful_ratio < USEFUL_HINT else ""),
        " des lignes touchées",
    )
    return [head, t, foot]


def _bytes(n: int) -> str:
    for unit, size in (("Mo", 1 << 20), ("Ko", 1 << 10)):
        if n >= size:
            return f"{n / size:.1f} {unit}"
    return f"{n} o"


def _mca_section(r: LoopReport, mca: McaResult) -> list[Table | Text]:
    ours = r.sim.cycles_per_iter
    gap = mca.error_of(ours)
    style = "green" if abs(gap) <= 0.10 else ("yellow" if abs(gap) <= 0.25 else "bold red")
    head = Text.assemble(
        (f"comparaison avec {mca.tool} (-mcpu={mca.cpu}): ", "bold"),
        f"cpu-lang {ours:.2f} c/itér. · {mca.tool} {mca.cycles_per_iter:.2f} c/itér. · écart ",
        (f"{gap:+.0%}", style),
    )
    out: list[Table | Text] = [head]
    diffs = mca.disagreements
    if not diffs:
        out.append(Text("  latences et nombres d'uops identiques pour toutes les instructions", style="green"))
        return out
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), title="désaccords entre les deux modèles", title_style="bold")
    t.add_column("ligne", justify="right", style="dim")
    t.add_column("instruction")
    t.add_column("latence cpu-lang / llvm", justify="right")
    t.add_column("uops cpu-lang / llvm", justify="right")

    def pair(a: int | None, b: int) -> Text:
        return Text(f"{a} / {b}", style="bold yellow" if a != b else "dim")

    for d in diffs:
        t.add_row(str(d.line), Text(d.text), pair(d.ours_latency, d.mca_latency), pair(d.ours_uops, d.mca_uops))
    out.append(t)
    out.append(
        Text(
            "Un désaccord signale une entrée suspecte dans l'un des deux modèles. Seule la mesure "
            "(cpu-lang bench) tranche.",
            style="dim italic",
        )
    )
    return out


def print_loop(console: Console, r: LoopReport, *, timeline_iters: int = 2, mca: McaResult | None = None) -> None:
    hypotheses = HYPOTHESES
    if r.memory is not None:
        hypotheses = hypotheses.replace("loads toujours en L1", "caches simulés (LRU, prefetch simplifié)")
    if r.branches:
        hypotheses = hypotheses.replace("branchements toujours prédits", f"prédicteur {r.predictor}")
    if r.uarch.isa == "aarch64":
        hypotheses = hypotheses.replace("rsp ± k", "[x29, #k]").replace(
            "mesures uops.info (CC BY 3.0) sinon table manuelle", "modèle d'ordonnancement LLVM du Neoverse N2"
        )
    title = Text.assemble(
        (r.function, "bold"),
        f" · {r.loop.title} · ",
        (r.uarch.name, "bold cyan"),
        f" ({r.uarch.description})",
    )
    parts: list[Table | Text] = [_summary(r), _ports_table(r)]
    if r.chain:
        chain = " → ".join(f"{r.body[i].text} (l.{r.body[i].line})" for i in r.chain)
        parts.append(Text.assemble(("chaîne critique: ", "bold magenta"), chain))
    parts.extend(Text.assemble(("→ ", "bold yellow"), h) for h in r.hints)
    if r.branches:
        parts.extend(_branch_section(r))
    if r.memory is not None:
        parts.extend(_memory_section(r))
    if mca is not None:
        parts.extend(_mca_section(r, mca))
    if timeline_iters > 0:
        parts.append(_timeline(r, timeline_iters, max(console.width - 60, 30)))
        parts.append(Text(TIMELINE_LEGEND, style="dim"))
    parts.append(Text(hypotheses, style="dim italic"))
    style = "red" if r.failed else "blue"
    console.print(Panel(Group(*parts), title=title, title_align="left", border_style=style))


def _fmt(value: float | None, digits: int = 2) -> str:
    return "n/d" if value is None else f"{value:.{digits}f}"


def print_bench(console: Console, results: list[BenchResult]) -> None:
    if not results:
        return
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), title="simulé vs mesuré (cycles / itération)", title_style="bold")
    for col, just in [
        ("fonction", "left"),
        ("simulé", "right"),
        ("mesuré", "right"),
        ("écart", "right"),
        ("IPC sim / mes.", "right"),
        ("itérations", "right"),
        ("miss branch. / appel", "right"),
        ("miss L1D / itér.", "right"),
    ]:
        t.add_column(col, justify=just)  # type: ignore[arg-type]
    for r in results:
        err = r.error
        style = "green" if abs(err) <= 0.10 else ("yellow" if abs(err) <= 0.25 else "bold red")
        n_instrs = r.report.instructions
        t.add_row(
            Text(r.function, style="bold"),
            f"{r.report.cycles_per_iter:.2f}",
            Text(f"{r.cycles_per_iter:.2f}", style="bold cyan"),
            Text(f"{err:+.0%}", style=style),
            f"{r.report.sim.ipc(n_instrs):.2f} / {r.ipc:.2f}",
            f"{r.iterations:.0f}",
            _fmt(r.per_call("branch_misses")),
            _fmt(r.per_iter("l1d_misses"), 3),
        )
    lo, hi = results[0].sizes
    console.print(t)
    console.print(
        Text(
            f"Mesure: compteurs PMU utilisateur (perf_event_open) sur le CPU {results[0].cpu} "
            f"({'E-core' if results[0].report.uarch.pmu_device == 'cpu_atom' else 'P-core'}), "
            f"différence entre taille {lo} et {hi}, meilleur de plusieurs essais. "
            "Les cycles sont des cycles cœur, indépendants de la fréquence (turbo).",
            style="dim italic",
        )
    )
    for r in results:
        for msg in bench_findings(r):
            console.print(Text.assemble(("→ ", "bold yellow"), (f"{r.function}: ", "bold"), msg))


SIBLING_BUSY = 0.10  # above: the other hyperthread of the core shared it enough to inflate the cycles


SPAN_CHARS = {
    "run": ("█", "green"),
    "line": ("▓", "yellow"),
    "join": ("·", "dim"),
    "os": ("▒", "magenta"),
    "sleep": ("~", "blue"),
}


def _lane(run: ThreadRun, total: float, width: int) -> Text:
    """One thread's time, in `width` columns over [0, total]: in each, what it did most."""
    out = Text()
    for col in range(width):
        lo, hi = total * col / width, total * (col + 1) / width
        share: dict[str, float] = {}
        for a, b, what in run.spans:
            if b > lo and a < hi:
                share[what] = share.get(what, 0.0) + min(b, hi) - max(a, lo)
        if not share:
            out.append(" ")
            continue
        char, style = SPAN_CHARS[max(share, key=lambda k: share[k])]
        out.append(char, style=style)
    return out


def print_mpmd(console: Console, report: MpmdReport, width: int = 64) -> None:
    """The threads of a call simulated together (#193): one line and one timeline per core."""
    total = max(report.cycles, 1.0)
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1))
    for col, just in [
        ("cœur", "right"),
        ("fonction", "left"),
        ("modèle", "left"),
        ("de", "right"),
        ("à", "right"),
        ("instructions", "right"),
        ("lignes reçues", "right"),
        ("attente lignes", "right"),
        ("verrouillées", "right"),
        ("futex", "right"),
        ("dort", "right"),
    ]:
        t.add_column(col, justify=just)  # type: ignore[arg-type]
    for k, r in enumerate(report.threads):
        t.add_row(
            str(k),
            Text(r.function, style="bold"),
            r.core,
            f"{r.start:,.0f}".replace(",", " "),
            f"{r.end:,.0f}".replace(",", " "),
            f"{r.instructions:,}".replace(",", " "),
            str(r.transfers),
            f"{r.waited / max(r.end - r.start, 1.0):.0%}",
            str(r.locked),
            str(r.futex),
            f"{r.slept / max(r.end - r.start, 1.0):.0%}",
        )
    lanes = Text()
    for k, r in enumerate(report.threads):
        lanes.append(f"{k:>3} ")
        lanes.append_text(_lane(r, total, width))
        lanes.append(f"  {r.function}\n")
    legend = Text(
        "█ calcule  ▓ attend une ligne d'un autre cœur  ▒ noyau (spawn, join, futex)  ~ dort (wait)  "
        "· attend ses threads",
        "dim",
    )
    title = f"{report.function} · {len(report.threads)} threads simulés ensemble · {report.cycles:,.0f} cycles".replace(
        ",", " "
    )
    console.print(Panel(Group(t, lanes, legend), title=title, title_align="left"))


def print_mpmd_bench(console: Console, results: list[MpmdResult]) -> None:
    """Whole calls of functions that spawn threads, against their co-simulation."""
    if not results:
        return
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), title="simulé vs mesuré (cycles par appel, threads compris)")
    for col, just in [("fonction", "left"), ("cœurs", "left"), ("simulé", "right"), ("mesuré", "right"),
                      ("écart", "right"), ("horloge", "right")]:  # fmt: skip
        t.add_column(col, justify=just)  # type: ignore[arg-type]
    for r in results:
        err = r.error
        style = "green" if abs(err) <= 0.10 else ("yellow" if abs(err) <= 0.25 else "bold red")
        t.add_row(
            Text(r.function, style="bold"),
            f"CPU {', '.join(map(str, r.team))}",
            f"{r.report.cycles:,.0f}".replace(",", " "),
            Text(f"{r.cycles_per_call:,.0f}".replace(",", " "), style="bold cyan"),
            Text(f"{err:+.0%}", style=style),
            f"{r.ghz:.2f} GHz",
        )
    console.print(t)
    if any(r.emulated for r in results):
        console.print(Text("⚠ exécuté sous émulation (qemu) : ces temps sont ceux de l'émulateur", style="yellow"))
    _print_scope_lines(console, results)


def _print_scope_lines(console: Console, results: list[MpmdResult]) -> None:
    """#596: the contracts before the scopes, simulated, next to the HITM loads perf counted (all
    the scopes of the call together; for comparison, never a failure)."""
    for r in results:
        if r.fn is None or not r.fn.scopes:
            continue
        for end, e in r.fn.scopes:
            by = (int(e.per) if e.per.isdigit() else r.fn.data.get(e.per, 0)) if e.per else 1
            received = r.report.scopes.get(end)
            simulated = (
                "jamais atteint" if received is None or not by else f"{received / by:.3f}".rstrip("0").rstrip(".")
            )
            measured = "non compté" if r.hitm is None or not by else f"{r.hitm / by:.3f}".rstrip("0").rstrip(".")
            console.print(Text.assemble(
                (f"{r.function}", "bold"), f", ligne {e.line} : {e.metric}  simulé {simulated}  ·  mesuré ",
                (measured, "bold cyan"), (" (perf, chargements HITM ; tous les scopes de l'appel)", "dim"),
            ))  # fmt: skip


def print_whole(console: Console, results: list[WholeResult]) -> None:
    """Whole calls timed by the TSC, against the simulated main loop."""
    if not results:
        return
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), title="simulé vs mesuré (cycles / itération)", title_style="bold")
    for col, just in [
        ("fonction", "left"),
        ("cœur", "left"),
        ("simulé", "right"),
        ("mesuré", "right"),
        ("écart", "right"),
        ("itérations", "right"),
        ("simulées", "right"),
        ("horloge", "right"),
        ("appel", "right"),
    ]:
        t.add_column(col, justify=just)  # type: ignore[arg-type]
    for r in results:
        err = r.error
        style = "green" if abs(err) <= 0.10 else ("yellow" if abs(err) <= 0.25 else "bold red")
        t.add_row(
            Text(r.function, style="bold"),
            f"{r.report.uarch.name} (CPU {r.cpu}{_with_cpus(r)})",
            f"{r.report.cycles_per_iter:.2f}",
            Text(f"{r.cycles_per_iter:.2f}", style="bold cyan"),
            Text(f"{err:+.0%}", style=style),
            f"{r.iterations}" + (f" (+{r.others})" if r.others else ""),
            f"{r.simulated}",
            f"{r.ghz:.2f} GHz",
            f"{r.cycles_per_call:,.0f} c".replace(",", " "),
        )
    console.print(t)
    _print_counted(console, results)
    timer = "cntvct_el0" if results[0].report.uarch.isa == "aarch64" else "le TSC"
    if any(r.emulated for r in results):
        console.print(
            Text(
                "⚠ exécuté sous émulation (qemu) : ces temps sont ceux de l'émulateur, pas du cœur ; "
                "la mesure vaut sur une machine de la cible (la CI arm64 pour aarch64).",
                style="yellow",
            )
        )
    console.print(
        Text(
            f"Mesure : l'appel entier avec les valeurs de @data, chronométré par {timer} (sans droits), converti en "
            "cycles cœur par une chaîne de add dépendants (1 cycle chacun) mesurée avant et après ; état initial "
            "restauré avant chaque appel ; par essai l'appel le plus rapide, puis la médiane des essais. "
            "Itérations : la boucle principale, comptée par l'interpréteur sur les mêmes données "
            "(+ celles des autres boucles, comprises dans l'appel). "
            "Simulées : la fenêtre de l'estimation (les prédicteurs apprennent : trop courte, elle surestime).",
            style="dim italic",
        )
    )
    for r in results:
        if r.redone:
            console.print(
                Text(
                    f"{r.function} (CPU {r.cpu}) : {r.redone} essai(s) refait(s), la fréquence du cœur ayant changé "
                    "pendant (les deux étalonnages d'un essai doivent concorder à 2 %).",
                    style="dim",
                )
            )
        if r.sibling_busy is not None and r.sibling_busy > SIBLING_BUSY:
            console.print(
                Text(
                    f"⚠ {r.function} : l'autre hyperthread du cœur de CPU {r.cpu} a travaillé {r.sibling_busy:.0%} du "
                    "temps de la mesure ; il partage les ports, les caches et les tampons du cœur : les cycles mesurés "
                    "sont gonflés. À refaire sur une machine au calme, ou avec --cpu sur un autre cœur.",
                    style="yellow",
                )
            )


def _print_counted(console: Console, results: list[WholeResult]) -> None:
    """The core's counters around the same calls (perf allowed): what the simulator assumed, checked."""
    counted = [r for r in results if r.counted is not None]
    if not counted:
        return
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), title="compteurs du cœur (par itération)", title_style="bold")
    for col, just in [
        ("fonction", "left"),
        ("cœur", "left"),
        ("cycles", "right"),
        ("instructions : simulé", "right"),
        ("mesuré", "right"),
        ("mal prédits : simulé", "right"),
        ("mesuré", "right"),
    ]:
        t.add_column(col, justify=just)  # type: ignore[arg-type]
    for r in counted:
        c = r.counted
        assert c is not None
        n = r.iterations
        instr, miss = c.instructions / n, c.branch_misses / n
        sim_instr, sim_miss = r.report.instructions, r.report.mispredicts_per_iter
        far = abs(instr - sim_instr) > 0.10 * max(sim_instr, 1e-9)
        wrong = abs(miss - sim_miss) > max(0.02, 0.5 * sim_miss)
        t.add_row(
            Text(r.function, style="bold"),
            f"{r.report.uarch.name} (CPU {r.cpu})",
            f"{c.cycles / n:.2f}",
            f"{sim_instr:.2f}",
            Text(f"{instr:.2f}", style="yellow" if far else "cyan"),
            f"{sim_miss:.3f}",
            Text(f"{miss:.3f}", style="yellow" if wrong else "cyan"),
        )
    console.print(t)
    for r in counted:
        _print_ports(console, r)
    for r in counted:
        _print_sources(console, r)
    console.print(
        Text(
            "Compteurs : perf_event_open (espace utilisateur) autour de chaque appel, hors de la fenêtre du TSC, "
            "moyennés sur tous les appels, moins ceux d'un appel vide ; divisés par les itérations de la boucle "
            "principale (les autres boucles et le prologue y sont compris). Cycles : ceux du cœur, sans conversion. "
            "Un écart d'instructions : l'appel fait autre chose que la boucle simulée ; de mauvaises prédictions : "
            "le prédicteur du modèle.",
            style="dim italic",
        )
    )


SLOW_PASS = 1.3  # counted cycles per call against the fastest timed call: another regime


def _print_sources(console: Console, r: WholeResult) -> None:
    """Where the uops came from in a counted pass, and a pass that ran in another regime than the
    timed calls (measured on Golden Cove: frontend.cl jumps_over_unrolled, whole passes of calls
    on the legacy decoders, 3.4 times slower, 6 passes in 8 in one process, none in another)."""
    c = r.counted
    if c is None:
        return
    n = r.iterations
    share = c.decoded_share
    if share is not None:
        mite, dsb, lsd = c.sources[1:]
        total = mite + dsb + lsd
        console.print(
            Text(
                f"{r.function} : uops livrées (une passe comptée à part, {c.sources[0] / n:.2f} cycles/itér.) : "
                f"décodeurs {mite / total:.0%}, uop cache {dsb / total:.0%}, LSD {lsd / total:.0%} ; "
                f"simulé : {r.report.source.value}",
                style="dim",
            )
        )
        if share > 0.5 and r.report.source is not Source.MITE:
            console.print(
                Text(
                    f"⚠ {r.function} : pendant cette passe, {share:.0%} des uops sont venues des décodeurs legacy, "
                    f"le simulateur les suppose dans {r.report.source.value}. Le régime du front-end peut changer "
                    "d'une passe à l'autre pour le même binaire (cause non identifiée : selon l'adresse de la boucle, "
                    "et d'un processus à l'autre) : les compteurs de cette passe ne décrivent pas les appels "
                    "chronométrés.",
                    style="yellow",
                )
            )
    slow = [
        (what, cycles)
        for what, cycles in (("compteurs généraux", c.cycles), ("source des uops", c.sources[0] if c.sources else 0.0))
        if cycles > SLOW_PASS * r.cycles_per_call
    ]
    if slow:
        passes = ", ".join(f"{what} {cycles / n:.2f}" for what, cycles in slow)
        console.print(
            Text(
                f"⚠ {r.function} : une passe comptée est bien plus lente que le meilleur appel chronométré "
                f"({passes} cycles/itér., contre {r.cycles_per_iter:.2f}) : ses appels ont tourné dans un autre "
                "régime (front-end aux décodeurs, cache froid) ; ses moyennes ne valent pas pour les appels rapides.",
                style="yellow",
            )
        )


def _print_ports(console: Console, r: WholeResult) -> None:
    """Uops dispatched per port (group of ports), simulated against the PMU's per-port counters."""
    c, ua = r.counted, r.report.uarch
    if c is None or not c.ports:
        return
    t = Table(
        box=box.SIMPLE_HEAD,
        padding=(0, 1),
        title=f"{r.function} : uops par port (par itération)",
        title_style="bold",
    )
    for col, just in [("ports", "left"), ("simulé", "right"), ("mesuré", "right"), ("écart", "right")]:
        t.add_column(col, justify=just)  # type: ignore[arg-type]
    totals = r.report.sim.port_uops  # uops, as the counters count them (a divider's: one, busy 4 cycles)
    for (label, _, ports), measured in zip(ua.pmu_port_events, c.ports, strict=True):
        sim = sum(totals.get(p, 0.0) for p in ports)
        got = measured / r.iterations
        gap = got - sim
        far = abs(gap) > max(0.1, 0.15 * max(sim, got))
        t.add_row(label, f"{sim:.2f}", Text(f"{got:.2f}", style="yellow" if far else "cyan"), f"{gap:+.2f}")
    console.print(t)


def print_same_as(console: Console, rows: list[Compared]) -> None:
    """@same_as: each cost of a function beside the same cost of its hand-written reference."""
    if not rows:
        return
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), title="@same_as : même coût que la référence", title_style="bold")
    for col, just in [
        ("fonction", "left"),
        ("référence", "left"),
        ("cœur", "left"),
        ("coût", "left"),
        ("cycles", "right"),
        ("réf.", "right"),
        ("écart", "right"),
        ("", "left"),
    ]:
        t.add_column(col, justify=just)  # type: ignore[arg-type]
    for r in rows:
        unit = "c / appel" if r.what == "appel" else "c / itér."
        gap = r.gap
        t.add_row(
            Text(r.function, style="bold"),
            r.ref,
            r.core,
            r.what,
            f"{r.cycles:.2f}" if r.cycles is not None else "absente",
            f"{r.ref_cycles:.2f}" if r.ref_cycles is not None else "absente",
            f"{gap:+.1%}" if gap is not None else "",
            Text("✔", style="green") if r.ok else Text(f"✘ ({unit}, tolérance {r.tolerance:.0%})", style="bold red"),
        )
    console.print(t)


def print_against(console: Console, rows: list[Against]) -> None:
    """bench --against: each whole call beside its C reference, and its vs_c contracts."""
    if not rows:
        return
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), title="contre C : cycles par appel", title_style="bold")
    for col, just in [("fonction", "left"), ("cœur", "left"), ("cpu-lang", "right"), ("C -O2", "right"),
                      ("C -O3 -ffast-math", "right"), ("rapport", "right"), ("contrat", "left")]:  # fmt: skip
        t.add_column(col, justify=just)  # type: ignore[arg-type]
    for r in rows:
        marks = [Text(f"vs_c {e.op} {e.value:g} ", style="green" if r.holds(e) else "bold red") for e in r.contracts]
        t.add_row(
            Text(r.function, style="bold"),
            r.core,
            f"{r.cycles:,.0f}",
            f"{r.c_cycles:,.0f}",
            f"{r.fast_cycles:,.0f}",
            Text(f"{r.ratio:.2f}", style="green" if r.ratio <= 1 else ""),
            Text.assemble(*marks, ("✔" if r.ok else "✘", "green" if r.ok else "bold red")) if marks else "",
        )
    console.print(t)


def bench_findings(r: BenchResult) -> list[str]:
    """Check the simulator's hypotheses against the counters."""
    out: list[str] = []
    if abs(r.error) > 0.10:
        sens = "optimiste" if r.error < 0 else "pessimiste"
        out.append(
            f"le modèle est {sens} de {abs(r.error):.0%}: une latence, un port ou un effet front-end "
            "du modèle ne correspond pas à la machine."
        )
    l1d = r.per_iter("l1d_misses")
    if l1d is not None and l1d > 0.05:
        out.append(f"{l1d:.2f} miss L1D par itération: l'hypothèse « loads toujours en L1 » ne tient pas.")
    br = r.per_call("branch_misses")
    if br is not None and br > 3:
        out.append(f"{br:.1f} mauvaises prédictions par appel: l'hypothèse « branchements prédits » ne tient pas.")
    return out


def explore_table(function: str, points: list[Point], ua: Uarch) -> Table:
    """One row per schedule: cost, bottleneck, registers; the cheapest is marked."""
    per = any(p.per for p in points)
    t = Table(box=box.SIMPLE_HEAD, title=f"planifications de {function} · {ua.name}", title_style="bold")
    names = list(points[0].values) if points else []
    for n in names:
        t.add_column(n, justify="right", style="bold")
    t.add_column("c/itér.", justify="right")
    if per:
        t.add_column("élém./itér.", justify="right", style="dim")
        t.add_column("c/élément", justify="right")
    t.add_column("goulot")
    t.add_column("uops/itér.", justify="right", style="dim")
    t.add_column("registres", justify="right", style="dim")
    t.add_column("")

    cheapest = best(points)
    for p in points:
        values = [str(v) for v in p.values.values()]
        r = p.report
        if r is None:
            filler = ["—"] * (1 + (2 if per else 0) + 3)
            t.add_row(*values, *filler, Text(p.error or "", style="red"))
            continue
        b = r.bottleneck
        row = [*values, f"{r.cycles_per_iter:.2f}"]
        if per:
            row += [f"{p.per:g}" if p.per else "", f"{p.cycles_per_element:.3f}" if p.cycles_per_element else ""]
        row += [f"{b.kind} ({b.cycles:.2f})", f"{r.fused_uops:.3g}", f"{r.gpr_used} gpr · {r.vec_used} vec"]
        mark = Text("◀ meilleur", style="bold green") if p is cheapest else Text("")
        t.add_row(*row, mark, style="green" if p is cheapest else "")
    return t


def passes_table(function: str, e: Explored, ua: Uarch, rows: int = 6) -> Table:
    """The cheapest plans of one loop, beside the loop as written."""
    title = f"passes de {function}, boucle ligne {e.loop} · {ua.name}"
    t = Table(box=box.SIMPLE_HEAD, title=title, title_style="bold")
    t.add_column("plan")
    t.add_column("c/tour", justify="right")
    t.add_column("")
    t.add_row("sans passe", f"{e.written:.2f}", "" if e.best else Text("◀ rien de mieux", style="bold green"))
    for p in e.plans[:rows]:
        chosen = p is e.best
        mark = Text("◀ meilleur", style="bold green") if chosen else ""
        t.add_row(Text(str(p)), f"{p.cycles:.2f}", mark, style="green" if chosen else "")
    return t


def calibration_table(estimates: list[Estimate], ua: Uarch) -> Table:
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), title=f"calibration · {ua.name}", title_style="bold")
    for col, just in [
        ("sonde", "left"),
        ("paramètre", "left"),
        ("modèle", "right"),
        ("simulé", "right"),
        ("mesuré", "right"),
        ("estimé", "right"),
        ("ce que mesure la sonde", "left"),
    ]:
        t.add_column(col, justify=just)  # type: ignore[arg-type]
    for e in estimates:
        p = e.probe
        if p.parameter is None:
            estimate = Text("vérification", style="dim")
        elif e.value is None:
            lo, hi = p.candidates[0], p.candidates[-1]
            estimate = Text(f"hors [{lo}, {hi}]", style="bold red")
        else:
            text = f"{e.value:.1f}" if isinstance(e.value, float) else str(e.value)
            same = e.value == e.current or (isinstance(e.value, float) and abs(e.value - float(e.current or 0)) < 0.5)
            estimate = Text(text, style="green" if same else "bold yellow")
        err = e.error
        style = "green" if abs(err) <= 0.10 else ("yellow" if abs(err) <= 0.25 else "bold red")
        t.add_row(
            Text(p.name, style="bold"),
            p.parameter or "—",
            "—" if e.current is None else str(e.current),
            Text(f"{e.simulated:.2f}", style=style),
            Text(f"{e.measured:.2f}", style="bold cyan"),
            estimate,
            Text(p.what, style="dim"),
        )
    return t


# --- memory layout (cpu-lang layout) ----------------------------------------------------------


def print_layout(console: Console, program: Program) -> None:
    """Where every piece of data lives: structs (fields, holes), globals (section, alignment,
    cache lines), and each function's stack (pushes, frame, spills, local arrays)."""
    from cpu_lang import codegen  # noqa: PLC0415 (codegen imports exprs, like this module's callers)
    from cpu_lang.exprs import (  # noqa: PLC0415
        ELEM_SIZE,
        FRAMES,
        NICHES,
        SHOWN,
        STRUCT_ALIGN,
        STRUCTS,
        UNIONS,
        global_alignment,
        struct_holes,
        struct_padding,
    )

    for name, fields in STRUCTS.items():
        size, pad = ELEM_SIZE[name], struct_padding(name)
        t = Table(box=box.SIMPLE_HEAD, padding=(0, 1))
        t.add_column("décalage", justify="right")
        t.add_column("champ")
        t.add_column("type")
        t.add_column("octets", justify="right")
        frame = FRAMES.get(name)
        if frame is not None:
            t.add_column("pourquoi dans la frame")
        extra = [""] if frame is not None else []
        holes = dict(struct_holes(name))
        for fname, (kind, offset) in fields.items():
            if holes.get(fname):
                t.add_row(str(offset - holes[fname]), Text("(trou)", style="bold red"), "", str(holes[fname]), *extra)
            why = [frame[1].get(fname, "")] if frame is not None else []
            t.add_row(str(offset), fname, Text(kind), str(ELEM_SIZE.get(kind, 8)), *why)
        if holes.get(None):
            t.add_row(str(size - holes[None]), Text("(fin, alignement)", style="bold red"), "", str(holes[None]),
                      *extra)  # fmt: skip
        per_line = 64 / size
        niche = f"niche : {NICHES[name][0]} = {NICHES[name][1]}, pas d'étiquette · " if name in NICHES else ""
        title = (
            f"{'union' if name in UNIONS or name in NICHES else 'struct'} {SHOWN.get(name, name)} · {size} o · "
            f"alignement {STRUCT_ALIGN[name]} · {niche}{f'{frame[0]} · ' if frame is not None else ''}"
            f"bourrage {pad} o ({pad / size:.0%}) · "
            f"{per_line:g} par ligne de 64 o"
        )
        console.print(Panel(t, title=title, title_align="left"))

    if program.globals:
        t = Table(box=box.SIMPLE_HEAD, padding=(0, 1))
        for col, just in (("section", "left"), ("décalage", "right"), ("nom", "left"), ("type", "left"),
                          ("octets", "right"), ("aligné sur", "right"), ("lignes", "right")):  # fmt: skip
            t.add_column(col, justify=just)  # type: ignore[arg-type]
        for section in (".rodata", ".data", ".bss"):
            offset = 0
            for g in (g for g in program.globals if g.symbol and codegen.section_of(g) == section):
                align = global_alignment(g)
                offset = -(-offset // align) * align
                size = ELEM_SIZE[g.kind] * (g.count or 1)
                lines = (offset + size - 1) // 64 - offset // 64 + 1
                kind = f"[{g.kind}; {g.count}]" if g.count is not None else g.kind
                t.add_row(section, str(offset), g.name, Text(kind), str(size), str(align), str(lines))
                offset += size
        console.print(Panel(t, title="globales (décalage dans la section, comme l'assembleur les place)",
                            title_align="left"))  # fmt: skip

    for f in program.functions:
        st = f.stack
        if st is None or (not st.slots and not st.saved):
            continue
        where = f"cadre : sub rsp, {st.frame}" if st.frame else "zone rouge (128 o sous rsp, sans sub rsp)"
        base = "rbp" if st.dynamic else "rsp"  # #373: rsp moves under the frame
        if st.dynamic:
            where = (f"cadre : sub rsp, {st.frame} · " if st.frame else "") + (
                f"rbp pris par le cadre dynamique ({st.dynamic} o de tableaux sur la pile au plus, sous rsp ;"
                " pas de zone rouge)"
            )
        pushes = f"push {', '.join(st.saved)} · " if st.saved else ""
        t = Table(box=box.SIMPLE_HEAD, padding=(0, 1))
        for col in ("adresse", "nom", "rôle", "type", "octets", "aligné sur"):
            t.add_column(col, justify="right" if col in ("octets", "aligné sur") else "left")
        for sl in st.slots:
            align = st.alignment(sl.disp)
            sign = "+" if sl.disp >= 0 else "-"
            role = "variable évincée" if sl.kind == "spill" else "tableau local"
            vector = sl.kind == "array" and sl.type.startswith("[f") and sl.size >= 32 and align < 32
            t.add_row(Text(f"[{base} {sign} {abs(sl.disp)}]"), sl.name, role, Text(sl.type), str(sl.size),
                      Text(str(align), style="yellow" if vector else ""))  # fmt: skip
        console.print(Panel(t, title=f"{f.name} · pile : {pushes}{where}", title_align="left"))
        weak = [
            sl
            for sl in st.slots
            if sl.kind == "array" and sl.type.startswith("[f") and sl.size >= 32 and st.alignment(sl.disp) < 32
        ]  # float arrays: read 32 bytes at a time by ymm loads
        if weak:
            guaranteed = min(st.alignment(sl.disp) for sl in weak)
            console.print(
                Text(
                    f"  → {', '.join(sl.name for sl in weak)} : aligné sur {guaranteed} seulement (rsp vaut 8 mod 16 à "
                    "l'entrée ; un cadre l'aligne sur 16, pas sur 32). Un load ymm de 32 o peut couper une ligne : "
                    "line_splits_per_iter le mesure.",
                    style="yellow",
                )
            )


def _with_cpus(r: object) -> str:
    """@data(threads = N): the CPUs of the other threads, after the measured one."""
    others = getattr(r, "with_cpus", ())
    return " + " + ", ".join(map(str, others)) if others else ""


def print_profile(console: Console, prof: Profile, source: Path, *, top: int = 6, hints: int = 3) -> None:
    """Where the measured cycles went, loop by loop, beside what the model says of each loop."""
    ua = prof.uarch
    ipc = prof.instructions / prof.cycles if prof.cycles else 0.0
    inside = prof.cycles - prof.outside
    head = (
        f"{ua.name} (CPU {prof.cpu}) : {prof.cycles / 1e6:.0f} M cycles mesurés, IPC {ipc:.2f}, "
        f"{prof.samples} échantillons, {prof.elapsed:.2f} s"
    )
    console.print(Text(head, style="bold"))
    if not inside:
        console.print("[yellow]aucun échantillon dans le code du programme : s'est-il exécuté ?[/]")
        return
    if prof.outside:
        console.print(
            Text(
                f"{prof.outside / prof.cycles:.0%} hors du programme (libc, chargeur, harnais) ; "
                "les parts ci-dessous sont celles de son code",
                style="dim",
            )
        )
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1))
    t.add_column("part", justify="right", style="bold")
    t.add_column("boucle", no_wrap=True)
    t.add_column("lignes chaudes", style="dim")
    t.add_column("IPC", justify="right")
    t.add_column("c/itér. simulé", justify="right")
    t.add_column("c/itér. mesuré*", justify="right")
    t.add_column("goulot simulé")
    ranked = prof.ranked()
    root = str(source.resolve())

    def line_name(path: str, line: int) -> str:
        return str(line) if path == root else f"{Path(path).name}:{line}"

    for spot in ranked[:top]:
        lines = ", ".join(
            f"{line_name(path, n)} ({count / spot.own:.0%})" for (path, n), count in spot.lines.most_common(3)
        )
        bound: str | Text = ""
        sim = measured = ""
        if spot.report is not None:
            b = spot.report.bottleneck
            sim, bound = f"{spot.report.cycles_per_iter:.2f}", f"{b.kind} ({b.detail})" if b.detail else b.kind
            if (m := spot.measured_per_iter) is not None:
                gap = m / spot.report.cycles_per_iter - 1 if spot.report.cycles_per_iter else 0.0
                measured = f"{m:.2f} ({gap:+.0%})"
        elif spot.error is not None:
            sim, bound = "—", Text(spot.error[:60], style="red")
        ipc_text = f"{spot.ipc:.2f}" if spot.ipc is not None else ""
        t.add_row(f"{spot.own / inside:.0%}", spot.where, lines, ipc_text, sim, measured, bound)
    rest = sum(s.own for s in ranked[top:])
    if rest:
        t.add_row(f"{rest / inside:.0%}", Text(f"{len(ranked) - top} autres", style="dim"), "", "", "", "", "")
    console.print(t)
    counted = any(s.counted for s in prof.spots)
    console.print(
        Text(
            (
                "* cycles de la boucle ÷ ses sauts en arrière comptés (sauts pris échantillonnés), sans ceux des "
                "fonctions qu'elle appelle"
                if counted
                else "* instructions par itération simulées ÷ IPC mesuré (les itérations ne sont pas comptées) ; "
                "rien si la boucle appelle une fonction"
            ),
            style="dim",
        )
    )
    for spot in ranked[:top]:
        if spot.resumed and spot.snapshot is not None:
            mb = sum(len(raw) for _, raw in spot.snapshot.regions) / 1e6
            spread = ", ".join(f"{c:.2f}" for c in spot.spread)
            console.print(
                Text(
                    f"{spot.where} simulée pendant le programme : {len(spot.spread)} instantané(s) (registres, "
                    f"{mb:.0f} Mo de mémoire), {spread} cycles par itération, le médian retenu",
                    style="dim",
                )
            )
        elif spot.inputs is not None and spot.report is not None:
            console.print(
                Text(
                    f"{spot.where} simulée sur les entrées du programme (1er appel : {spot.inputs[:160]})", style="dim"
                )
            )
            run, real = spot.report.executed, spot.iterations
            if run and real > 100 * run:  # the start of the program only: its phases may not be the rest
                console.print(
                    Text(
                        f"  → ses {run} premières itérations seulement, sur {real / 1e6:.1f} M comptées : le début du "
                        "programme, pas forcément son régime",
                        style="yellow",
                    )
                )
        elif spot.fallback is not None:
            console.print(Text(f"{spot.where} simulée sur ses @data : les entrées du programme mènent à « "
                               f"{spot.fallback[:120]} »", style="dim"))  # fmt: skip
    shown = 0
    for spot in ranked[:top]:
        if spot.report is None or not spot.report.hints or shown >= hints:
            continue
        shown += 1
        console.print(Text(f"{spot.where} ({spot.own / inside:.0%} des cycles du programme)", style="bold"))
        for h in spot.report.hints:
            console.print(Text.assemble(("  → ", "bold yellow"), h))


def print_advice(console: Console, found: list[Advice], source: Path, ua: Uarch) -> None:
    """The rewrites, best simulated gain first, then the diff of each one worth it."""
    if not found:
        console.print("aucune réécriture à proposer")
        return
    t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), title=f"réécritures · {ua.name}", title_style="bold")
    t.add_column("n°", justify="right", style="bold")
    t.add_column("réécriture")
    t.add_column("boucle", no_wrap=True)
    t.add_column("c/itér.", justify="right", no_wrap=True)
    t.add_column("gain", justify="right")
    t.add_column("vérifiée")
    t.add_column("niveau", no_wrap=True)
    levels = {"sûre": "green", "hypothèse": "yellow", "explication": "dim"}
    for k, a in enumerate(found, start=1):
        level = Text(a.rewrite.level, style=levels[a.rewrite.level])
        if a.rewrite.explanation:
            t.add_row(str(k), Text(a.rewrite.title, style="dim"), "", "", "", "", level)
            continue
        if a.error is not None:
            t.add_row(
                str(k), Text(a.rewrite.title), "", "", "", Text(f"ne compile pas : {a.error}", style="red"), level
            )
            continue
        where = f"{a.before.function}:{a.before.line}" if a.before else ""
        cost = f"{a.before.cycles:.2f} → {a.after:.2f}" if a.before and a.after is not None else ""
        gain = Text(f"{a.gain:+.0%}" if a.before else "", style="green" if a.gain > 0.005 else "dim")
        if a.before is None and a.created is not None:  # a recursion become a loop: nothing to compare with
            where, cost = f"{a.created.function}:{a.created.line}", f"→ {a.created.cycles:.2f}"
            gain = Text("boucle", style="green")
        style = "red" if a.ok is False else ("green" if a.ok else "yellow")
        t.add_row(str(k), Text(a.rewrite.title), where, cost, gain, Text(a.checked, style=style), level)
    console.print(t)
    from cpu_lang.advise import diff  # noqa: PLC0415

    for k, a in enumerate(found, start=1):
        if (
            a.rewrite.explanation
            or a.error is not None
            or a.ok is False
            or (a.gain <= 0.005 and a.rewrite.kind != "tail")
        ):
            continue  # a tail call: worth it without a simulated gain (no stack growing, no call)
        console.print(Text(f"{k}. {a.rewrite.title}", style="bold"))
        for line in diff(source, a)[2:]:
            style = (
                "green"
                if line.startswith("+")
                else "red"
                if line.startswith("-")
                else "cyan"
                if line.startswith("@@")
                else ""
            )
            console.print(Text(line, style=style))
        if a.rewrite.diagnostic is not None:
            console.print(Text(f"  → diagnostic, {a.rewrite.diagnostic}", style="yellow"))
    console.print(
        Text(
            "cpu-lang advise FICHIER --apply N : applique la réécriture N (une hypothèse : confirmée, ou --oui)",
            style="dim",
        )
    )
