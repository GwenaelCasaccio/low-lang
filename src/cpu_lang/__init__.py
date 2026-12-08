"""cpu-lang: a low-level language that makes the microarchitecture explicit."""

__version__ = "0.1.0"


def main() -> None:
    from cpu_lang.cli import app  # noqa: PLC0415 - keep `import cpu_lang` light

    app()
