"""Interactive view (Textual): explore the loops of a program and their simulation.

    cpu-lang tui examples/branch.cl

The loops are listed on the left; the tabs show the report of the selected one.
Keys switch the microarchitecture, the branch predictor and the front-end source
without leaving, `r` reloads the file after an edit.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Footer, Header, ListItem, ListView, Static, TabbedContent, TabPane

from cpu_lang import parser, report, sema
from cpu_lang.ir import IrFunction, IrLoop, Level, Program
from cpu_lang.sim import analyze_loop, predictor
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.frontend import Source
from cpu_lang.uarch import DEFAULT, UARCHS

TABS = {  # widget id (ASCII only) -> tab label
    "summary": "résumé",
    "ports": "ports",
    "timeline": "timeline",
    "branches": "branchements",
    "memory": "mémoire",
    "code": "code",
}


@dataclass(frozen=True)
class Target:
    fn: IrFunction
    loop: IrLoop

    @property
    def label(self) -> str:
        return f"{self.fn.name} · l.{self.loop.line}" + (f" ({self.loop.role})" if self.loop.role else "")


def _cycle[T](values: tuple[T, ...] | list[T], current: T) -> T:
    return values[(values.index(current) + 1) % len(values)]


def code_table(r: LoopReport) -> Table:
    """Instructions of the loop and of its callees, with their address and encoded size."""
    t = Table(box=None, padding=(0, 1), title="code exécuté", title_style="bold")
    for col, justify in (("adresse", "right"), ("o", "right"), ("instruction", "left"), ("ligne", "right")):
        t.add_column(col, justify=justify, style="dim" if col != "instruction" else "")  # type: ignore[arg-type]
    code = r.code
    if code is None:
        return t
    for k, instr in enumerate(code.instrs):
        where = "" if code.owner[k] == r.function else f"↳ {code.owner[k]}: "
        if r.layout is not None:
            addr, size = f"{r.layout.offsets[k]:#06x}", str(r.layout.lengths[k])
        else:
            addr, size = "", ""
        t.add_row(addr, size, Text(where + instr.source), str(instr.line))
    return t


class CpuLangApp(App[None]):
    """Browse the loops of a cpu-lang file."""

    CSS = """
    #loops { width: 28; border-right: solid $primary-darken-2; }
    TabbedContent { width: 1fr; }
    .pane { padding: 0 1; }
    """
    TITLE = "cpu-lang"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("q", "quit", "quitter"),
        Binding("u", "next_uarch", "µarch"),
        Binding("p", "next_predictor", "prédicteur"),
        Binding("f", "next_frontend", "front-end"),
        Binding("plus,equals_sign", "more_iterations", "+timeline"),
        Binding("minus", "fewer_iterations", "-timeline"),
        Binding("r", "reload", "recharger"),
    ]

    def __init__(self, path: Path, uarch: str | None = None) -> None:
        super().__init__()
        self.path = path
        self.uarch_key = uarch
        self.predictor = predictor.DEFAULT
        self.source = Source.AUTO
        self.timeline_iters = 2
        self.program: Program | None = None
        self.targets: list[Target] = []
        self.selected = 0
        self.last: LoopReport | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            yield ListView(id="loops")
            with TabbedContent(id="tabs"):
                for name, label in TABS.items():
                    with TabPane(label, id=f"tab-{name}"), VerticalScroll(classes="pane"):
                        yield Static(id=f"view-{name}")
        yield Footer()

    def on_mount(self) -> None:
        self.load()

    # --- program -------------------------------------------------------------
    def load(self) -> None:
        try:
            module = parser.parse(self.path.read_text(), base=self.path.parent)
        except (OSError, parser.ParseError) as exc:
            self.show_error(f"{self.path}: {exc}")
            return
        key = self.uarch_key or module.uarch or DEFAULT
        self.uarch_key = key if key in UARCHS else DEFAULT
        program, diags = sema.analyze(module, avx512=UARCHS[self.uarch_key].avx512)
        errors = [d for d in diags if d.level is Level.ERROR]
        if errors:
            self.show_error("\n".join(f"{self.path}:{d.line}: {d.message}" for d in errors))
            return
        self.program = program
        self.targets = [Target(f, lp) for f in program.functions for lp in f.loops()]
        loops = self.query_one("#loops", ListView)
        loops.clear()
        for t in self.targets:
            loops.append(ListItem(Static(t.label)))
        if self.targets:
            self.selected = min(self.selected, len(self.targets) - 1)
            loops.index = self.selected
            self.analyze()
        else:
            self.show_error("aucune boucle à simuler")

    def show_error(self, message: str) -> None:
        for name in TABS:
            self.query_one(f"#view-{name}", Static).update(Text(message, style="bold red"))

    # --- simulation --------------------------------------------------------------
    def analyze(self) -> None:
        if not self.targets or self.program is None:
            return
        target = self.targets[self.selected]
        self.sub_title = f"{target.label} · {UARCHS[self.uarch_key or DEFAULT].name} · {self.predictor}"
        self.query_one("#view-summary", Static).update(Text("simulation…", style="dim italic"))
        self.run_analysis(target, self.program)

    @work(thread=True, exclusive=True)
    def run_analysis(self, target: Target, program: Program) -> None:
        ua = UARCHS[self.uarch_key or DEFAULT]
        r = analyze_loop(
            target.fn, target.loop, ua, predictor_kind=self.predictor, source=self.source, program=program, costs=True
        )
        self.call_from_thread(self.show, r)

    def show(self, r: LoopReport) -> None:
        self.last = r
        width = max(self.size.width - 40, 40)
        hints = [Text.assemble(("→ ", "bold yellow"), h) for h in r.hints]
        chain: list[RenderableType] = []
        if r.chain:
            chain = [Text.assemble(("chaîne critique: ", "bold magenta"), " → ".join(r.body[i].text for i in r.chain))]
        views: dict[str, RenderableType] = {
            "summary": Group(report._summary(r), *chain, *hints),
            "ports": report._ports_table(r),
            "timeline": Group(
                report._timeline(r, self.timeline_iters, width), Text(report.TIMELINE_LEGEND, style="dim")
            ),
            "branches": Group(*report._branch_section(r)) if r.branches else Text("aucun branchement simulé"),
            "memory": Group(*report._memory_section(r))
            if r.memory is not None
            else Text("pas de tailles de données (@data): loads supposés en L1", style="dim"),
            "code": code_table(r),
        }
        for name, renderable in views.items():
            self.query_one(f"#view-{name}", Static).update(renderable)

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        index = event.list_view.index
        if index is not None and index != self.selected and 0 <= index < len(self.targets):
            self.selected = index
            self.analyze()

    # --- actions -------------------------------------------------------------------
    def action_next_uarch(self) -> None:
        self.uarch_key = _cycle(list(UARCHS), self.uarch_key or DEFAULT)
        self.load()

    def action_next_predictor(self) -> None:
        self.predictor = _cycle(predictor.PREDICTORS, self.predictor)
        self.analyze()

    def action_next_frontend(self) -> None:
        self.source = _cycle(tuple(Source), self.source)
        self.notify(f"front-end: {self.source.value}")
        self.analyze()

    def action_more_iterations(self) -> None:
        self.timeline_iters = min(self.timeline_iters + 1, 16)
        if self.last is not None:
            self.show(self.last)

    def action_fewer_iterations(self) -> None:
        self.timeline_iters = max(self.timeline_iters - 1, 1)
        if self.last is not None:
            self.show(self.last)

    def action_reload(self) -> None:
        self.notify(f"rechargé: {self.path.name}")
        self.load()
