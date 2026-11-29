"""Classify loose maps in ``game/csgo/maps``.

The classification is deliberately filename-based: it is a local helper for
organising the table, not a claim about what a map contains.  Official and
system maps are marked protected so the delete endpoint refuses them even if a
request is crafted by hand.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

CATEGORY_ORDER = (
    "background",
    "official",
    "system",
    "one_v_one",
    "training",
    "awp",
    "movement",
    "community",
    "classic",
    "fun",
    "unknown",
)

CATEGORY_LABELS = {
    "background": "主页背景（游戏本体）",
    "official": "官方地图",
    "system": "系统/预览",
    "one_v_one": "1v1/单挑",
    "training": "训练/练习",
    "awp": "狙击/对枪",
    "movement": "跳跃/娱乐",
    "community": "社区对战",
    "classic": "经典复刻",
    "fun": "娱乐/混战",
    "unknown": "其他/未知",
}

CATEGORY_DESCRIPTIONS = {
    "background": (
        "CS2 主菜单背景使用的游戏本体地图（如 *_vanity）。删除后主菜单背景会消失，"
        "只能通过 Steam“验证游戏文件完整性”重新下载。受保护，不能通过本工具删除。"
    ),
    "official": "CS2/CS:GO 官方地图或官方经典地图，受保护，不能通过本工具删除。",
    "system": "游戏或工坊界面使用的系统地图/预览地图，受保护，不能通过本工具删除。",
    "one_v_one": "文件名匹配 1v1、单挑或决斗，常见于社区服和 5E 单挑服；不再使用时可以清理。",
    "training": "瞄准、身法、投掷物、压枪等训练地图，通常建议保留。",
    "awp": "狙击/对枪练习地图，按需保留。",
    "movement": "KZ、Bhop、Surf、滑翔等跳跃/娱乐地图，按需保留。",
    "community": "社区制作的对战地图或官方地图改版，按需保留。",
    "classic": "旧版/经典复刻地图，例如 dust1、*_classic，按需保留。",
    "fun": "混战、趣味或小游戏地图，按需保留。",
    "unknown": "无法从文件名判断用途，建议先打开文件夹确认，不要批量删除。",
}

# Exact stems of Valve/game-owned maps.  ``_vanity`` maps are handled
# separately as main-menu backgrounds.  A suffix such as ``_classic`` is
# intentionally NOT protected because those are community re-releases.
OFFICIAL_STEMS = frozenset(
    {
        # Active / classic defusal maps
        "de_ancient",
        "de_anubis",
        "de_aztec",
        "de_cache",
        "de_cbble",
        "de_debris",
        "de_dust",
        "de_dust2",
        "de_eldorado",
        "de_inferno",
        "de_mirage",
        "de_nuke",
        "de_overpass",
        "de_poseidon",
        "de_train",
        "de_vertigo",
        "rush_001",
        # Hostage maps
        "cs_assault",
        "cs_italy",
        "cs_militia",
        "cs_office",
        # Arms race / wingman / demolition maps
        "ar_baggage",
        "ar_monastery",
        "ar_pool_day",
        "ar_shoots",
        "ar_shoots_night",
        "de_bank",
        "de_lake",
        "de_safehouse",
        "de_shortdust",
        "de_shortnuke",
        "de_stmarc",
        "de_sugarcane",
        # Night variants of official maps
        "de_ancient_night",
        # Danger Zone
        "dz_blacksite",
        "dz_sirocco",
    }
)

SYSTEM_STEMS = frozenset({"lobby_mapveto", "graphics_settings"})

_ONE_V_ONE_RE = re.compile(r"(?:^|[_\-.])1v1(?:[_\-.]|$)|(?:^|[_\-.])1vs1(?:[_\-.]|$)")
_TRAINING_WORDS = (
    "aim",
    "training",
    "practice",
    "prac",
    "prefire",
    "nade",
    "smoke",
    "flash",
    "recoil",
    "spray",
    "crosshair",
    "sensitivity",
    "viewmodel",
    "csgohub",
    "aimhub",
    "aimbotz",
    "yprac",
)
_AWP_WORDS = ("awp", "sniper", "scout", "ssg08")
_MOVEMENT_WORDS = (
    "kz_",
    "bhop",
    "surf",
    "deathrun",
    "ze_",
    "zombie",
    "jail",
    "mg_",
    "minigame",
    "course",
    "climb",
    "slide",
    "timer",
)
_FUN_WORDS = ("iceworld", "bloodstrike", "deathmatch", "ffa", "fun", "party")
_COMMUNITY_PREFIXES = ("de_", "cs_", "ar_", "warehouse", "rush_", "5e_")


def _stem(filename: str) -> str:
    return Path(str(filename)).stem.strip().lower()


def _platform(stem: str) -> str:
    if stem.startswith("5e_"):
        return "5E"
    if stem.endswith("_pwa") or "_pwa_" in stem:
        return "PWA"
    if "blacklyte" in stem:
        return "Blacklyte"
    return ""


def _result(category: str, platform: str = "") -> dict[str, Any]:
    protected = category in ("background", "official", "system")
    protected_reason = ""
    if category == "background":
        protected_reason = (
            "主页背景（游戏本体）受保护，不能删除。误删会导致 CS2 主菜单背景消失，"
            "需要 Steam 校验游戏文件完整性才能恢复。"
        )
    elif category == "official":
        protected_reason = "官方地图受保护，不能通过本工具删除。"
    elif category == "system":
        protected_reason = "系统/预览地图受保护，不能通过本工具删除。"
    if protected:
        recommendation, recommendation_label = "protected", "受保护"
    elif category == "one_v_one":
        recommendation, recommendation_label = "review", "可清理候选"
    elif category == "unknown":
        recommendation, recommendation_label = "unknown", "未识别"
    else:
        recommendation, recommendation_label = "keep", "按需保留"
    return {
        "category": category,
        "category_label": CATEGORY_LABELS[category],
        "category_desc": CATEGORY_DESCRIPTIONS[category],
        "protected": protected,
        "protected_reason": protected_reason,
        "recommendation": recommendation,
        "recommendation_label": recommendation_label,
        "platform": platform,
    }


def classify_local_map(filename: str) -> dict[str, Any]:
    """Return category metadata for a loose map filename."""

    stem = _stem(filename)
    platform = _platform(stem)

    if stem in SYSTEM_STEMS or stem.startswith("workshop_preview") or "mapveto" in stem:
        return _result("system", platform)

    # ``*_vanity`` VPKs are the scenes used by the CS2 main menu background.
    # Deleting them makes the main menu lose its background until Steam
    # verifies/repairs the game files, so they are always protected.
    if stem.endswith("_vanity"):
        return _result("background", platform)

    if stem in OFFICIAL_STEMS:
        return _result("official", platform)

    # Night variants of official maps (for example de_mirage_night) are game
    # content too.  Only protect them when the base map is a known official map
    # so community maps that merely contain "_night" stay deletable.
    if stem.endswith("_night") and stem[:-6] in OFFICIAL_STEMS:
        return _result("official", platform)

    if _ONE_V_ONE_RE.search(stem) or "duel" in stem or "arena" in stem:
        return _result("one_v_one", platform)

    # Community re-releases are checked before the generic de_/cs_ bucket.
    if "_classic" in stem or stem in ("dust1", "dust"):
        return _result("classic", platform)

    if any(word in stem for word in _AWP_WORDS):
        return _result("awp", platform)

    if stem.startswith("am_") or any(word in stem for word in _TRAINING_WORDS):
        return _result("training", platform)

    if any(word in stem for word in _MOVEMENT_WORDS):
        return _result("movement", platform)

    if stem.startswith(("fy_", "he_", "gg_", "dm_")) or any(
        word in stem for word in _FUN_WORDS
    ):
        return _result("fun", platform)

    if stem.startswith(_COMMUNITY_PREFIXES):
        return _result("community", platform)

    return _result("unknown", platform)


def is_protected_local_map(filename: str) -> bool:
    return bool(classify_local_map(filename)["protected"])
