"""Repair efficiency, tracked separately by layer and module within one session."""

from dataclasses import dataclass

from .efficiency import ModuleIndex as RepairIndex
from .efficiency import ModulePeaks, ModuleUse
from .efficiency import module_key as repair_type
from .events import REPAIRS_OUT

__all__ = ["RepairIndex", "RepairPeaks", "RepairUse", "repair_type"]


@dataclass(frozen=True, slots=True)
class RepairUse(ModuleUse):
    @property
    def description(self):
        if not self.attempts:
            return "这段时间没有给修记录"
        counts = f"{self.attempts} 次给修，含 {self.zeros} 次零修"
        if self.uncalibrated:
            return f"{counts}。其中 {self.uncalibrated} 次尚无同类正修量作为基准。"
        return f"{counts}。{self.actual:,.1f} / {self.possible:,.1f} HP，估计有效率 {self.label(2)}"


class RepairPeaks(ModulePeaks):
    kinds = frozenset(REPAIRS_OUT)
    use_type = RepairUse
