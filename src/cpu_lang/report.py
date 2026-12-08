"""Terminal rendering (Rich)."""

from __future__ import annotations

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from cpu_lang.ir import Diagnostic, Level
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.pipeline import InstRecord

TIMELINE_LEGEND = "D renommage · = attente opérandes/port · e exécution · - attente retrait · R retrait"
HYPOTHESES = (
    "Hypothèses: loads toujours en L1, branchements toujours prédits, pas d'aliasing store→load, "
    "coûts approximatifs (à valider avec perf)."
)


def print_diagnostics(console: Console, diags: list[Diagnostic], path: str) -> None:
    for d in diags:
        style = "bold red" if d.level is Level.ERROR else "yellow"
        console.print(Text.assemble((f"{path}:{d.line}: ", "bold"), (f"{d.level}: ", style), d.message))


def _summary(r: LoopReport) -> Table:
    t = Table(box=None, show_header=False, padding=(0, 2))
    t.add_column(style="bold")
    t.add_column()
    sim = r.sim
    n_instrs = sum(len(li.instrs) for li in r.body)
    t.add_row("cycles / itération", Text(f"{sim.cycles_per_iter:.2f}", style="bold cyan"))
    t.add_row("IPC", f"{sim.ipc(n_instrs):.2f}  ({n_instrs} instructions)")
    t.add_row("uops / itération", f"{r.fused_uops} fusionnés (renommage) · {r.unfused_uops} exécutés (ports)")
    worst = r.bottleneck
    for b in r.bounds:
        mark = Text(" ◀ goulot", style="bold red") if b is worst and b.cycles > 0 else Text("")
        t.add_row(f"borne {b.kind}", Text.assemble(f"{b.cycles:.2f}  ", (b.detail, "dim"), mark))
    t.add_row("registres", f"{r.gpr_used}/16 gpr · {r.vec_used}/{r.uarch.vector_regs} vecteur")
    for e in r.expects:
        icon, style = ("✔", "green") if e.ok else ("✘", "bold red")
        t.add_row(
            Text(f"@expect {icon}", style=style),
            Text(f"{e.expect}   (obtenu {e.actual:.2f})", style=style),
        )
    return t


def _ports_table(r: LoopReport) -> Table:
    used = sorted(
        {p for usage in r.sim.port_usage for p in usage} | {p for li in r.body for u in li.uops for p in u.ports}
    )
    t = Table(
        box=box.SIMPLE_HEAD, padding=(0, 1), title="pression sur les ports (uops / itération)", title_style="bold"
    )
    t.add_column("ligne", justify="right", style="dim")
    t.add_column("instruction")
    for p in used:
        t.add_column(r.uarch.port_name(p), justify="right")
    t.add_column("notes", style="dim")

    def cell(v: float) -> Text:
        if v < 0.005:
            return Text("")
        style = "bold red" if v >= 0.95 else ("yellow" if v >= 0.5 else "")
        return Text(f"{v:.2f}", style=style)

    for idx, li in enumerate(r.body):
        crit = idx in r.chain
        text = Text(li.text, style="bold magenta" if crit else "")
        if crit:
            text.append(" ◆", style="magenta")
        t.add_row(
            str(li.line), text, *(cell(r.sim.port_usage[idx].get(p, 0.0)) for p in used), Text("; ".join(li.notes))
        )
    cpi = r.sim.cycles_per_iter or 1.0
    totals = [r.sim.port_totals.get(p, 0.0) for p in used]
    t.add_section()
    t.add_row("", Text("total", style="bold"), *(Text(f"{v:.2f}", style="bold") for v in totals), "")
    t.add_row(
        "",
        Text("occupation", style="bold"),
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


def print_loop(console: Console, r: LoopReport, *, timeline_iters: int = 2) -> None:
    title = Text.assemble(
        (r.function, "bold"),
        f" · boucle ligne {r.loop.line} · ",
        (r.uarch.name, "bold cyan"),
        f" ({r.uarch.description})",
    )
    parts: list[Table | Text] = [_summary(r), _ports_table(r)]
    if r.chain:
        chain = " → ".join(f"{r.body[i].text} (l.{r.body[i].line})" for i in r.chain)
        parts.append(Text.assemble(("chaîne critique: ", "bold magenta"), chain))
    parts.extend(Text.assemble(("→ ", "bold yellow"), h) for h in r.hints)
    if timeline_iters > 0:
        parts.append(_timeline(r, timeline_iters, max(console.width - 60, 30)))
        parts.append(Text(TIMELINE_LEGEND, style="dim"))
    parts.append(Text(HYPOTHESES, style="dim italic"))
    style = "red" if r.failed else "blue"
    console.print(Panel(Group(*parts), title=title, title_align="left", border_style=style))
