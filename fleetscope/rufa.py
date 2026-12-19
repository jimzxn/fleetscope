"""Preview a local Rufa source, then merge only explicitly selected fields."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field, replace

from .profiles import Fit, RufaLink, mapping, name, value
from .rufa_client import Client, RufaError, issue_text, local_file

FIELD_LABELS = {
    "name": "配装名",
    "hull": "船体",
    "ammo": "弹药或无人机",
    "ship_dps": "整船 DPS",
    "weapon_dps": "主武器 DPS",
    "drone_dps": "无人机 DPS",
    "volley": "齐射 HP",
    "capacity": "最大电容 GJ",
    "armor_hp_s": "对外甲修 HP/s",
    "shield_hp_s": "对外盾修 HP/s",
}
SIZE_LIMIT = 262144
HEADER = re.compile(r"^\[([^,\]\n]+),\s*([^\]\n]+)\]$")
NUMBER = r"(\d+(?:,\d{3})*(?:\.\d+)?[kKmM]?)"
REPAIR_HULLS = {11985, 645, 49713, 602}


@dataclass(frozen=True, slots=True)
class Source:
    path: str = ""
    text: str = ""
    exe: str = ""
    db: str = ""
    level: int = 5
    reload: bool = False

    def read(self) -> bytes:
        if self.path:
            path = local_file(self.path)
            if path.suffix.casefold() not in (".txt", ".eft", ".json"):
                raise RufaError("请选择 .eft、.txt 或 .json 配装文件。")
            with path.open("rb") as f:
                raw = f.read(SIZE_LIMIT + 1)
        else:
            raw = self.text.encode("utf-8")
        if len(raw) > SIZE_LIMIT:
            raise RufaError("配装内容超过 256 KB。请一次选择一套配装。")
        if not raw.strip():
            raise RufaError("请选择本机文件或粘贴一套配装。")
        return raw


@dataclass(slots=True)
class Preview:
    source: Source
    digest: str
    kind: str
    fields: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    context: str = ""

    def merge(self, base: Fit, keys: list[str]) -> Fit:
        if not keys or any(k not in self.fields or k not in FIELD_LABELS for k in keys):
            raise RufaError("请勾选需要同步的字段。")
        if self.source.path and hashlib.sha256(self.source.read()).hexdigest() != self.digest:
            raise RufaError("源文件在预览后已更改。请重新读取再应用。")
        data = asdict(base)
        data.update({k: self.fields[k] for k in keys})
        fit = Fit.load(data)
        if self.source.path:
            s = self.source
            fit.rufa = RufaLink(s.path, self.digest, s.exe, s.db, s.level, s.reload, keys.copy())
        return fit


def _stat_value(raw: str) -> float:
    base = raw.replace(",", "")
    multiplier = {"k": 1000, "m": 1_000_000}.get(base[-1].casefold(), 1)
    return value(float(base[:-1] if multiplier != 1 else base) * multiplier)


def stats_fields(text: str) -> dict:
    """The Stats renderer abbreviates numbers. Do not invent precision or infer cap drain."""
    lines = text.strip().splitlines()
    head = re.fullmatch(r"(.+?)\s+\((.+)\)", lines[0].strip()) if lines else None
    dps = next((line.strip() for line in lines if re.match(r"^\s*DPS\s*[:：]", line, re.I)), "")
    total = re.match(r"DPS\s*[:：]\s*" + NUMBER + r"(?=\s|$|\()", dps, re.I)
    if not head or not total:
        raise RufaError("未识别 Rufa Stats。请粘贴含配装名、船体和 DPS 的完整统计，或选用 EFT。")
    fields = {"name": name(head[1], limit=42), "hull": name(head[2]), "ship_dps": _stat_value(total[1])}
    for key, title in (
        ("weapon_dps", "武器|weapons?"),
        ("drone_dps", "无人机|drones?"),
        ("volley", "单轮伤害|volley(?: damage)?|alpha"),
    ):
        if m := re.search(r"(?:" + title + r")\s*[:：]\s*" + NUMBER + r"(?=\s|,|\)|$)", dps, re.I):
            fields[key] = _stat_value(m[1])
    if m := re.search(r"^\s*(?:电容|capacitor|cap)\s*[:：]\s*" + NUMBER + r"\s*GJ\b", text, re.M | re.I):
        fields["capacity"] = _stat_value(m[1])
    return fields


def _pilot(data, level):
    pilot = mapping(data) if data is not None else {"default_skill_level": level, "skill_levels": {}}
    skills = mapping(pilot.get("skill_levels"))
    if (
        set(pilot) != {"default_skill_level", "skill_levels"}
        or any(
            type(n) is not int or not 0 <= n <= 5 for n in [pilot["default_skill_level"], *skills.values()]
        )
        or not all(re.fullmatch(r"\d+", k) for k in skills)
    ):
        raise RufaError("驾驶员技能须使用 Rufa 的 0 至 5 级数字和技能 ID。")
    return pilot


def _candidate(data: dict, level: int):
    if "fit" in data:
        if set(data) - {"fit", "pilot", "title", "name"}:
            raise RufaError("单套配装只接受 fit、pilot 和标题。请移除额外的运行参数后再预览。")
        fit = mapping(data["fit"])
        pilot = _pilot(data.get("pilot"), level)
    else:
        fit = {k: v for k, v in data.items() if k not in ("title", "name")}
        pilot = _pilot(None, level)
    if type(fit.get("ship_type_id")) is not int or not isinstance(fit.get("modules", []), list):
        raise RufaError("需要 Rufa 原生单套 fit 的 ship_type_id 和 modules，或 Stats 导出。")
    return {"fit": fit, "pilot": pilot}


def _metric(client, cand, metric, reload):
    result = client.call("evaluate_local_fits", candidates=[cand], metrics=metric, factor_reload=reload)
    variants = result.get("variants", [])
    if len(variants) != 1:
        raise RufaError("未收到唯一的配装结果。")
    row = variants[0]
    if row.get("outcome") != "complete":
        raise RufaError(issue_text(row.get("issue") or row.get("diagnostics")))
    if "workspace" in cand and row.get("source") != {k: cand[k] for k in ("workspace", "revision")}:
        raise RufaError("配装版本与请求不一致。")
    settings = result.get("settings", {})
    if (
        row.get("pilot") != cand["pilot"]
        or settings.get("factor_reload") is not reload
        or settings.get("implant_source") != "fit"
    ):
        raise RufaError("Rufa 返回的技能、装填或植入体条件与请求不一致。")
    return mapping(row.get("metrics"))


def _combat_fields(metrics: dict, preview: Preview):
    if issues := metrics.get("fitting_issues"):
        preview.notes.append("装配警告  " + str(issues)[:340])
    if missing := metrics.get("missing_skills"):
        preview.notes.append("缺少技能  " + str(missing)[:340])
    for metric, field_name in (("paper_dps", "ship_dps"), ("paper_volley_hp", "volley")):
        if isinstance(metrics.get(metric), dict) and metrics[metric].get("total") is not None:
            preview.fields[field_name] = value(metrics[metric]["total"])
    if remote := metrics.get("remote_outgoing_per_s"):
        for k in ("armor", "shield"):
            if remote.get(k) is not None:
                preview.fields[k + "_hp_s"] = value(remote[k])
        if remote.get("capacitor"):
            preview.notes.append(f"对外传电 {remote['capacitor']:g} GJ/s，不计作自身耗电。")
        if spool := metrics.get("armor_spool"):
            preview.notes.append(
                f"甲修预热 {spool.get('effective_cycles')} / {spool.get('maximum_cycles')} 周期。"
            )


def _evaluate(client, preview: Preview, candidate, ship_id: int, requested=None):
    p, reload = candidate["pilot"], preview.source.reload
    level = p["default_skill_level"]
    preview.context = f"默认技能 {level} 级" + (
        f" · {len(p['skill_levels'])} 项覆盖" if p["skill_levels"] else ""
    )
    preview.context += " · " + ("含装填" if reload else "不含装填") + " · 配装植入体"
    errors = []
    for metric, title in (("fitting", "火力"), ("outgoing_repairs", "遥修")):
        if requested and requested != metric:
            continue
        if not requested and metric == "outgoing_repairs" and ship_id not in REPAIR_HULLS:
            continue
        try:
            metrics = _metric(client, candidate, metric, reload)
        except RufaError as exc:
            errors.append(f"{title}未计算  {exc}")
            continue
        if metric == "outgoing_repairs" and not any(
            metrics.get("remote_outgoing_per_s", {}).get(k) for k in ("armor", "shield")
        ):
            if "ship_dps" in preview.fields:
                continue
        _combat_fields(metrics, preview)
    if not {"ship_dps", "armor_hp_s", "shield_hp_s", "volley"}.intersection(preview.fields):
        raise RufaError("\n".join(errors) or "当前配置没有可用的火力或遥修结果。")
    preview.notes.extend(errors)
    # The Stats exporter has different coverage and no independent reload switch.
    if "workspace" in candidate and not reload and level in (0, 5) and not p["skill_levels"]:
        try:
            stats = client.call(
                "export_fit",
                workspace=candidate["workspace"],
                revision=candidate["revision"],
                format="stats",
                pilot=f"all_{level}",
            )
            extra = stats_fields(stats.get("text", ""))
            for k in ("capacity", "weapon_dps", "drone_dps"):
                if k in extra:
                    preview.fields[k] = extra[k]
            if extra.get("drone_dps") == 0 and "ship_dps" in preview.fields and "weapon_dps" in extra:
                if abs(extra["weapon_dps"] - preview.fields["ship_dps"]) < 0.051:
                    preview.fields["weapon_dps"] = preview.fields["ship_dps"]
            preview.notes.append("电容与分项采用 Stats 的显示精度。")
        except RufaError as exc:
            preview.notes.append(f"Stats 未补充  {exc}")


def _eft(client, text, preview: Preview):
    if not (head := HEADER.fullmatch(text.splitlines()[0].strip())):
        raise RufaError("EFT 首行需要 [船体, 配装名]。")
    imported = client.call("derive_fit", operation="import", inputs=[text])
    workspace = imported.get("workspace")
    try:
        inputs = imported.get("inputs", [])
        if len(inputs) != 1 or inputs[0].get("outcome") != "accepted":
            raise RufaError(issue_text(inputs[0].get("issue") if inputs else "EFT 导入失败"))
        revision = inputs[0]["revision"]
        if workspace is None:
            raise RufaError("Rufa 未提供可计算的工作区。")
        preview.fields.update(name=name(revision.get("title") or head[2], limit=42), hull=name(head[1]))
        candidate = {
            "workspace": workspace,
            "revision": revision["id"],
            "pilot": _pilot(None, preview.source.level),
        }
        _evaluate(client, preview, candidate, revision["ship_type_id"])
        high = revision.get("racks", {}).get("high", [])
        charges = sorted({m["charge_type_id"] for m in high if m and m.get("charge_type_id")})
        if charges:
            try:
                preview.fields["ammo"] = name(" / ".join(_item_name(client, i) for i in charges))
            except RufaError as exc:
                preview.notes.append(f"弹药名称未读取  {exc}")
    finally:
        if workspace is not None and not client.cancelled():
            client.call("release_workspace", workspace=workspace)


def _item_name(client, item_id):
    item = client.call("inspect_catalog_item", type_id=item_id)
    return name(item.get("localized_names", {}).get("zh") or item.get("name") or str(item_id))


def preview_source(source: Source, cancelled=lambda: False) -> Preview:
    raw = source.read()
    try:
        text = raw.decode("utf-8-sig").strip()
    except UnicodeError as exc:
        raise RufaError("请将配装另存为 UTF-8 文本。") from exc
    if not text or "\x00" in text:
        raise RufaError("未识别有效的文本配装。")
    result = Preview(source, hashlib.sha256(raw).hexdigest(), "Stats")
    data = None
    if text.startswith("{"):
        try:
            data = mapping(json.loads(text))
        except (ValueError, RecursionError) as exc:
            raise RufaError("Rufa JSON 格式错误。") from exc
        if data.get("format") == "stats" and isinstance(data.get("text"), str):
            text = data["text"]
            data = None
    if data is None and not text.startswith("["):
        result.fields = stats_fields(text)
        result.context = "读取已导出的数值 · 技能与装填沿用来源"
        result.notes.append("按 Stats 显示精度同步。未从电容稳定比例推算耗电。")
        return result
    if data is not None and "variants" in data:
        variants = data["variants"]
        if not isinstance(variants, list) or len(variants) != 1:
            raise RufaError("请选择只含一项结果的 Rufa JSON。")
        row = mapping(variants[0])
        if row.get("outcome") != "complete":
            raise RufaError(issue_text(row.get("issue")))
        _combat_fields(mapping(row.get("metrics")), result)
        if not result.fields:
            raise RufaError("这份计算结果中没有火力或遥修字段。")
        result.kind = "计算结果 JSON"
        result.context = "沿用导出的计算条件"
        if isinstance(data.get("settings"), dict) and type(data["settings"].get("factor_reload")) is bool:
            result.context += " · " + ("含装填" if data["settings"]["factor_reload"] else "不含装填")
        if isinstance(row.get("pilot"), dict):
            p = _pilot(row["pilot"], 5)
            result.context += f" · 默认技能 {p['default_skill_level']} 级，覆盖 {len(p['skill_levels'])} 项"
        return result
    if source.level not in (0, 5):
        raise RufaError("仅支持全 V 与全 0 预设。")
    requested = None
    if data is not None and "candidates" in data:
        items = data["candidates"]
        if not isinstance(items, list) or len(items) != 1:
            raise RufaError("请一次同步一套 Rufa 候选配装。")
        if set(data) - {"candidates", "metrics", "factor_reload"}:
            raise RufaError("本次请求包含无法保留的试算选项，请在 Rufa 中导出单项结果。")
        requested = data.get("metrics", "fitting")
        if requested not in ("fitting", "outgoing_repairs"):
            raise RufaError("可同步 fitting 或 outgoing_repairs 指标。")
        if type(data.get("factor_reload", False)) is not bool:
            raise RufaError("factor_reload 必须为布尔值。")
        result.source = replace(source, reload=data.get("factor_reload", False))
        data = mapping(items[0])
    candidate = _candidate(data, source.level) if data is not None else None
    with Client(source.exe, source.db, cancelled) as client:
        if candidate:
            result.kind = "原生配置 JSON"
            sid = candidate["fit"]["ship_type_id"]
            result.fields["hull"] = _item_name(client, sid)
            if title := data.get("title") or data.get("name"):
                result.fields["name"] = name(title, limit=42)
            _evaluate(client, result, candidate, sid, requested)
        else:
            result.kind = "EFT"
            _eft(client, text, result)
    return result
