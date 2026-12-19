"""Separate incoming and outgoing estimates, only for confirmed neutralizer events."""

from dataclasses import dataclass
from typing import ClassVar

from .efficiency import ModulePeaks, ModuleUse

NEUT_HINT = "效率按实际量除以基准量估算。同角色、同会话、同名模块取截至区间末的单次峰值，乘以含零量的次数。"
IN_NEUT_HINT = "按同会话中各来源、舰型和模块分别取单次峰值，零量计次。只统计明确收到的中和，净电容只扣一次。"


@dataclass(frozen=True, slots=True)
class NeutUse(ModuleUse):
    action: ClassVar[str] = "对外能量中和"
    metric: ClassVar[str] = "毁电效率"

    @property
    def description(self) -> str:
        if not self.attempts:
            return f"这段时间没有{self.action}记录"
        counts = f"{self.action} {self.attempts:,} 次，含 {self.zeros:,} 次零量"
        if self.uncalibrated:
            return f"{counts}，共 {self.actual:,.1f} GJ。其中 {self.uncalibrated:,} 次缺少模块名或有效基准，效率待标定。"
        return f"{counts}。{self.actual:,.1f} / {self.possible:,.1f} GJ，估计{self.metric} {self.label(2)}"


class IncomingNeutUse(NeutUse):
    __slots__ = ()
    action = "被毁电"
    metric = "对方毁电效率"


class NeutPeaks(ModulePeaks):
    kinds = frozenset({"neut_out"})
    use_type = NeutUse
    require_module = True


class IncomingNeutPeaks(NeutPeaks):
    kinds = frozenset({"neut_in"})
    use_type = IncomingNeutUse
