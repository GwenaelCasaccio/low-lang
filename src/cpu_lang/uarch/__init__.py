"""Available microarchitecture models."""

from cpu_lang.uarch import costs, uops_info
from cpu_lang.uarch.golden_cove import GOLDEN_COVE
from cpu_lang.uarch.gracemont import GRACEMONT
from cpu_lang.uarch.model import Cost, Uarch

UARCHS: dict[str, Uarch] = {u.key: u for u in (GOLDEN_COVE, GRACEMONT)}
DEFAULT = GOLDEN_COVE.key

__all__ = ["DEFAULT", "GOLDEN_COVE", "GRACEMONT", "UARCHS", "Cost", "Uarch", "costs", "uops_info"]
