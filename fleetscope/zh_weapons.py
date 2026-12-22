"""Map Chinese weapon fields to the existing classification rules, never to display text."""

from __future__ import annotations

import re

# Do not duplicate damage ratios here. Sizes and drone variants matter to the
# English rules, even when the rest of the localized name is interchangeable.
_CHARGES = {
    "射频晶体": "radio",
    "微波晶体": "microwave",
    "红外晶体": "infrared",
    "标准晶体": "standard",
    "紫外晶体": "ultraviolet",
    "X射线晶体": "xray",
    "伽玛晶体": "gamma",
    "多频晶体": "multifrequency",
    "微光": "gleam",
    "极光": "aurora",
    "灼烧": "scorch",
    "爆燃": "conflagration",
    "铁质轨道弹": "iron charge",
    "钨质轨道弹": "tungsten charge",
    "铱质轨道弹": "iridium charge",
    "铅质轨道弹": "lead charge",
    "钍质轨道弹": "thorium charge",
    "铀质轨道弹": "uranium charge",
    "钸质轨道弹": "plutonium charge",
    "反物质轨道弹": "antimatter charge",
    "涅槃": "void",
    "虚空": "null",
    "钉刺": "spike",
    "标枪": "javelin",
    "定相等离子弹": "phased plasma",
    "碳铅弹": "carbonized lead",
    "核芯弹": "nuclear",
    "钛合金萨博弹": "titanium sabot",
    "聚变弹": "fusion",
    "质子弹": "proton",
    "电磁脉冲弹": "emp",
    "贫铀弹": "depleted uranium",
    "地震": "quake",
    "战栗": "tremor",
    "雷暴": "barrage",
    "冰雹": "hail",
    "四重子异种等离子弹": "tetryon exotic plasma",
    "重子异种等离子弹": "baryon exotic plasma",
    "介子异种等离子弹": "meson exotic plasma",
    "神秘": "occult",
    "奥秘": "mystic",
    "超级狙击": "strikesnipe ultra",
    "超级电击": "electropunch ultra",
    "加瓦波电容包": "galvasurge condenser pack",
    "梅斯流电容包": "mesmerflux condenser pack",
    "爆发电容包": "blastshot condenser pack",
    "瞬闪电容包": "slambolt condenser pack",
}
_DRONES = {
    "武士": "warrior",
    "瓦尔基里": "valkyrie",
    "狂战士": "berserker",
    "保镖": "bouncer",
    "侍僧": "acolyte",
    "渗透者": "infiltrator",
    "执政官": "praetor",
    "监护官": "curator",
    "地精灵": "hobgoblin",
    "战锤": "hammerhead",
    "蛮妖": "ogre",
    "卫兵": "garde",
    "大黄蜂": "hornet",
    "金星": "vespa",
    "胡蜂": "wasp",
    "典狱官": "warden",
    "壁虎": "gecko",
    "打捞无人机": "salvage drone",
    "圣殿骑士": "templar",
    "骑士": "equite",
    "阿米特": "ametat",
    "槌骨": "malleus",
    "掷矛手": "firbolg",
    "萨梯": "satyr",
    "安泰": "antaeus",
    "独眼巨人": "cyclops",
    "蜻蜓": "dragonfly",
    "蚱蜢": "locust",
    "螳螂": "mantis",
    "白蚁": "termite",
    "因赫吉": "einherji",
    "格拉墨": "gram",
    "长枪": "gungnir",
    "斩裂剑": "tyrfing",
}
_HYBRID_DRONES = {
    "圆网蛛": "orbweaver",
    "猎人蛛": "huntsman",
    "阿贝拉": "arabellata",
    "蜱式": "tick",
    "蚊式": "mosquito",
    "虻式": "tabanida",
    "近海": "inshore",
    "浅滩": "nertic",
    "洪堡": "humboldt",
    "掠水者": "skimmer",
    "飞镖手": "darter",
    "巨脉蜓": "meganeura",
    "斯蒂梅拉": "stigmella",
    "月之女神": "luna",
    "阿特拉斯": "atlas",
    "星芒": "stellate",
    "洁净": "immaculate",
    "河豚": "torafugu",
}
_FIXED = {
    "民用加特林自动加农炮": "civilian gatling autocannon",
    "民用自动加农炮炮弹": "civilian autocannon ammo",
    "民用加特林脉冲激光炮": "civilian gatling pulse laser",
    "民用脉冲晶体": "civilian pulse crystal",
    "民用加特林磁轨炮": "civilian gatling railgun",
    "民用磁轨炮弹药": "civilian railgun charge",
    "民用轻型电子疾速炮": "civilian light electron blaster",
    "民用疾速炮弹药": "civilian blaster charge",
    "民用地精灵无人机": "civilian hobgoblin",
    "翼灵": "aralez",
    '"颠覆"JVN-UC49': "subverted jvn-uc49",
    "小型突破者座舱发射器": "small breacher pod launcher",
    "中型突破者座舱发射器": "medium breacher pod launcher",
    "电子炸弹": "electron bomb",
    "灼烧炸弹": "scorch bomb",
    "震荡炸弹": "concussion bomb",
    "榴霰炸弹": "shrapnel bomb",
    "锁断者炸弹": "lockbreaker bomb",
    "涅槃炸弹": "void bomb",
    "聚焦涅槃炸弹": "focused void bomb",
    "反弹道导弹 I": "defender missile i",
    "玻色力场发生器": "bosonic field generator",
    "屹立防空弹药 I": "standup flak round i",
    "屹立电弧弦投射器 I": "standup arcing vorton projector i",
    "屹立定点防御炮塔 I": "standup point defense battery i",
    "屹立定点防御炮塔 II": "standup point defense battery ii",
    "阿莱克托氏改良型中型多谱式立体炸弹": "allectos modified medium multispectrum smartbomb",
    "微型基础震荡离子炸弹 I": "micro rudimentary concussion bomb i",
    "盛怒微型激波电荷炸弹 I": "micro vehemence shockwave charge",
    "南风微型爆弹 I": "micro notos explosive charge i",
    "微型衰震离子炸弹 I": "micro degenerative concussion bomb i",
    "微型YF-12a立体炸弹": "micro yf-12a smartbomb",
}
_FACTION = re.compile(
    r"^(?:共和舰队|帝国海军|联邦海军|加达里海军|大天使|主天使|暗影|卫士|(?:恐惧)?古斯塔斯|萨沙(?:爱国者)?|"
    r"(?:黑暗)?血袭者|莫德团|民用) ?"
)
_SIZE = re.compile(r"(.+?) ?(S|M|L|XL)")
_DRONE = re.compile(r"(加强型|集成型)?(.+?)(?: II?)?")
_MISSILE = re.compile(
    r"(雷神|炼狱|鞭挞|星爆)(?:愤怒|精准|标枪|狂乱|自动锁定)?(?:超大型)?"
    r"(?:(?:轻型|重型|重型攻击|巡航)?导弹|火箭|鱼雷)(?: I)?"
)
_WARHEAD = {"雷神": "mjolnir", "炼狱": "inferno", "鞭挞": "scourge", "星爆": "nova"}
_SMART = re.compile(r"(EMP|等离子|引力子|质子)立体炸弹(?: II?)?$")
_PULSE = {"EMP": "emp", "等离子": "plasma", "引力子": "graviton", "质子": "proton"}
_SUPER = re.compile(r"(电磁|热能|动能|爆炸)(末日武器|收割者|(?:干扰)?长枪)$")
_ELEMENT = {"电磁": "electromagnetic", "热能": "thermal", "动能": "kinetic", "爆炸": "explosive"}
_FAMILIES = (
    (re.compile(r"激光器|激光炮|能量光束|粒子束"), "laser"),
    (
        re.compile(r"疾速(?:加农)?炮|磁轨炮|高斯炮|飞速加农炮|线圈炮|[电离中]子(?:加速器|(?:相位)?加农炮)"),
        "blaster",
    ),
    (re.compile(r"加农炮|榴弹炮|机关炮|火炮"), "autocannon"),
    (re.compile(r"熵能分解[者炮]"), "entropic disintegrator"),
    (re.compile(r"电弧弦?投射器"), "vorton projector"),
    (re.compile(r"导弹|鱼雷|火箭"), "missile"),
    (re.compile(r"立体炸弹"), "smartbomb"),
    (re.compile(r"末日武器"), "doomsday"),
)


def weapon_key(module: str) -> str:
    """Use only the weapon, never a pilot, a hull, or a tooltip, to infer damage."""
    if module.isascii() or len(module) > 160:
        return module
    if module in _FIXED:
        return _FIXED[module]
    name = _FACTION.sub("", module)
    if (m := _SIZE.fullmatch(name)) and m[1] in _CHARGES:
        return f"{_CHARGES[m[1]]} {m[2]}"
    if (m := _DRONE.fullmatch(name)) and m[2] in _DRONES:
        variant = {"加强型": "augmented ", "集成型": "integrated "}.get(m[1], "")
        return variant + _DRONES[m[2]]
    drone, space, code = name.partition(" ")
    if space and drone in _HYBRID_DRONES:
        return f"{_HYBRID_DRONES[drone]} {code}"
    if m := _MISSILE.fullmatch(name):
        return _WARHEAD[m[1]] + " missile"
    if m := _SMART.search(name):
        return _PULSE[m[1]] + " smartbomb"
    if m := _SUPER.search(name):
        return _ELEMENT[m[1]] + (" doomsday" if m[2] == "末日武器" else " lance")
    if name.startswith("屹立") and name.endswith(("导弹", "鱼雷", "制导炸弹")):
        return "standup guided bomb" if name.endswith("制导炸弹") else "standup missile"
    for pattern, family in _FAMILIES:
        if pattern.search(name):
            return family
    return module
