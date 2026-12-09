"""Available microarchitecture models."""

from cpu_lang.uarch import costs, uops_info
from cpu_lang.uarch.golden_cove import GOLDEN_COVE
from cpu_lang.uarch.gracemont import GRACEMONT
from cpu_lang.uarch.model import Cost, Uarch
from cpu_lang.uarch.neoverse_n2 import NEOVERSE_N2

UARCHS: dict[str, Uarch] = {u.key: u for u in (GOLDEN_COVE, GRACEMONT, NEOVERSE_N2)}
DEFAULT = GOLDEN_COVE.key
DEFAULTS = {"x86_64": GOLDEN_COVE.key, "aarch64": NEOVERSE_N2.key}  # the core simulated for each target


def for_target(target: str) -> list[Uarch]:
    """The cores that run this instruction set."""
    return [u for u in UARCHS.values() if u.isa == target]


__all__ = [
    "DEFAULT", "DEFAULTS", "GOLDEN_COVE", "GRACEMONT", "NEOVERSE_N2", "UARCHS", "Cost", "Uarch", "costs",
    "for_target", "uops_info",
]  # fmt: skip
