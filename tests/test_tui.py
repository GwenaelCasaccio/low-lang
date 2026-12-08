from __future__ import annotations

import asyncio
import io
from pathlib import Path

from rich.console import Console
from textual.widgets import ListView, Static

from cpu_lang.tui import CpuLangApp


def _text(widget: Static) -> str:
    console = Console(width=200, record=True, file=io.StringIO())
    console.print(widget.content)
    return console.export_text()


async def _wait_report(app: CpuLangApp, pilot: object, previous: object = None) -> None:
    for _ in range(600):
        if app.last is not None and app.last is not previous:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("pas de rapport")


def test_browse_loops_and_switch_predictor(examples: Path) -> None:
    async def scenario() -> None:
        app = CpuLangApp(examples / "branch.cl")
        async with app.run_test(size=(160, 50)) as pilot:
            await _wait_report(app, pilot)
            assert len(app.query_one("#loops", ListView).children) == 4
            first = app.last
            assert first is not None and first.function == "count_random"
            assert first.predictor == "tage"

            await pilot.press("down")
            await _wait_report(app, pilot, first)
            assert app.last is not None and app.last.function == "count_sorted"

            current = app.last
            await pilot.press("p")
            await _wait_report(app, pilot, current)
            assert app.last is not None and app.last.predictor == "gshare"

            current = app.last
            await pilot.press("u")
            await _wait_report(app, pilot, current)
            assert app.uarch_key == "gracemont"
            await pilot.pause()
            ports = app.query_one("#view-ports", Static)
            assert "alu0" in _text(ports)

    asyncio.run(scenario())


def test_parse_error_is_shown(tmp_path: Path) -> None:
    bad = tmp_path / "bad.cl"
    bad.write_text("fn f( {\n")

    async def scenario() -> None:
        app = CpuLangApp(bad)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert "bad.cl" in _text(app.query_one("#view-summary", Static))

    asyncio.run(scenario())
