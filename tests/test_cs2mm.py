"""Tests for the CS2 Workshop Map Manager core.

These tests build a throw-away Steam library in a temporary directory.  They
never touch the real Steam installation or the user's workshop maps.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cs2mm import vdf
from cs2mm.config import APP_ID, load_config
from cs2mm.localmaps import classify_local_map, is_protected_local_map
from cs2mm.manager import Manager
from cs2mm.metadata import MetadataStore
from cs2mm.operations import (
    SafetyError,
    SteamRunningError,
    _validate_content_dir,
    cleanup_records,
    delete_items,
    delete_local_maps,
    is_within,
)
from cs2mm.steam import build_environment, scan_local_maps, scan_workshop


def _write_vdf(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(vdf.dumps(data), encoding="utf-8")


def _make_file(path: Path, size: int, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((text * max(1, size // len(text) + 1)).encode("utf-8")[:size])


class SteamFixture:
    """A miniature Steam installation with workshop maps."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.steamapps = root / "steamapps"
        self.workshop = self.steamapps / "workshop"
        self.content = self.workshop / "content" / str(APP_ID)
        self.maps = (
            self.steamapps
            / "common"
            / "Counter-Strike Global Offensive"
            / "game"
            / "csgo"
            / "maps"
        )
        self.userdata = root / "userdata"
        self.acf = self.workshop / f"appworkshop_{APP_ID}.acf"
        self.subs = self.userdata / "111" / "ugc" / f"{APP_ID}_subscriptions.vdf"
        self.backups = root / "backups"
        self.data = root / "data"
        self.build()

    def build(self) -> None:
        # Pin the fixture root so load_config() never auto-detects the real
        # Steam installation on the test machine.
        (self.root / "config.json").write_text(
            json.dumps(
                {
                    "steam_root": str(self.root),
                    "options": {"fetch_metadata": False},
                }
            ),
            encoding="utf-8",
        )

        # Account 111 is present locally; 999 is a "ghost" account that only
        # exists in the ACF subscribedby field.
        _write_vdf(
            self.root / "config" / "loginusers.vdf",
            {
                "users": {
                    "76561198071465816": {
                        "AccountName": "main",
                        "PersonaName": "MainAccount",
                        "MostRecent": "1",
                    }
                }
            },
        )

        _write_vdf(
            self.acf,
            {
                "AppWorkshop": {
                    "appid": str(APP_ID),
                    "SizeOnDisk": "6000",
                    "NeedsUpdate": "0",
                    "TimeLastUpdated": "1700000000",
                    "WorkshopItemsInstalled": {
                        "1001": {
                            "size": "2000",
                            "timeupdated": "1700000100",
                            "manifest": "111",
                        },
                        "1003": {
                            "size": "4000",
                            "timeupdated": "1700000300",
                            "manifest": "333",
                        },
                    },
                    "WorkshopItemDetails": {
                        "1001": {
                            "subscribedby": "111,999",
                            "timeupdated": "1700000100",
                        },
                        "1003": {
                            "subscribedby": "111",
                            "timeupdated": "1700000300",
                        },
                    },
                }
            },
        )

        # 1001: installed + ghost subscriber.
        _write_vdf(
            self.content / "1001" / "publish_data.txt",
            {
                "publish_data": {
                    "title": "Ghost Map",
                    "source_folder": "C:\\maps\\ghost",
                    "publish_time": "1700000000",
                }
            },
        )
        _make_file(self.content / "1001" / "ghost.vpk", 2000)

        # 1002: content with no ACF entry and no local subscription.
        _write_vdf(
            self.content / "1002" / "publish_data.txt",
            {"publish_data": {"title": "Orphan Map"}},
        )
        _make_file(self.content / "1002" / "orphan.bsp", 1500)

        # 1003 has an ACF entry but its content folder is missing.

        _write_vdf(
            self.subs,
            {
                "subscribedfiles": {
                    "appid": str(APP_ID),
                    "0": {
                        "publishedfileid": "1001",
                        "time_subscribed": "1700000000",
                    },
                    "time_last_updated": "1700000000",
                }
            },
        )

        _make_file(self.maps / "de_test.vpk", 700)
        _make_file(self.maps / "custom.bsp", 300)
        _make_file(self.maps / "de_dust2.vpk", 600)
        _make_file(self.maps / "1v1_test.vpk", 500)
        _make_file(self.maps / "workshop_preview_dust2.vpk", 100)
        _make_file(self.maps / "readme.txt", 20, text="not a map")

    def config(self) -> dict:
        return load_config(self.root / "config.json")

    def store(self) -> MetadataStore:
        return MetadataStore(self.data)


class VdfTests(unittest.TestCase):
    def test_round_trip_nested_and_escapes(self) -> None:
        text = """
        // comment
        "root"
        {
            "plain" "value"
            "nested"
            {
                "quote" "a \\"quoted\\" value"
                "path" "C:\\\\Program Files\\\\Steam"
                "newline" "line1\\nline2"
            }
            "number" 730
        }
        """
        data = vdf.loads(text)
        self.assertEqual(data["root"]["nested"]["quote"], 'a "quoted" value')
        self.assertEqual(data["root"]["nested"]["path"], r"C:\Program Files\Steam")
        self.assertEqual(data["root"]["number"], "730")

        again = vdf.loads(vdf.dumps(data))
        self.assertEqual(again, data)

    def test_save_backs_up_old_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.acf"
            path.write_text(vdf.dumps({"AppWorkshop": {"appid": "730"}}), encoding="utf-8")
            backup_dir = Path(tmp) / "backups"
            backup = vdf.save(
                path,
                {"AppWorkshop": {"appid": "730", "SizeOnDisk": "0"}},
                backup_dir=backup_dir,
            )
            self.assertIsNotNone(backup)
            self.assertTrue(backup.exists())
            self.assertIn('"appid"', backup.read_text(encoding="utf-8"))
            self.assertIn('"SizeOnDisk"', path.read_text(encoding="utf-8"))


class LocalMapClassifierTests(unittest.TestCase):
    def test_official_and_system_are_protected(self) -> None:
        for name in (
            "de_dust2.vpk",
            "de_mirage.bsp",
            "cs_office.vpk",
            "de_debris.vpk",
            "de_eldorado.vpk",
            "de_poseidon.vpk",
            "rush_001.vpk",
            "ar_shoots_night.vpk",
            "de_ancient_night.vpk",
            "de_mirage_night.vpk",
        ):
            info = classify_local_map(name)
            self.assertEqual(info["category"], "official", name)
            self.assertTrue(info["protected"], name)
            self.assertEqual(info["recommendation"], "protected", name)
            self.assertTrue(is_protected_local_map(name), name)

        for name in ("workshop_preview_dust2.vpk", "lobby_mapveto.vpk", "graphics_settings.vpk"):
            info = classify_local_map(name)
            self.assertEqual(info["category"], "system", name)
            self.assertTrue(info["protected"], name)

        # Community re-releases of official maps stay deletable.
        self.assertFalse(classify_local_map("de_dust2_classic.vpk")["protected"])
        self.assertFalse(classify_local_map("de_community_night.vpk")["protected"])

    def test_main_menu_background_is_protected(self) -> None:
        for name in (
            "de_dust2_vanity.vpk",
            "de_mirage_vanity.vpk",
            "ar_baggage_vanity.vpk",
            "de_ancient_night_vanity.vpk",
            "warehouse_vanity.vpk",
        ):
            info = classify_local_map(name)
            self.assertEqual(info["category"], "background", name)
            self.assertEqual(info["category_label"], "主页背景（游戏本体）", name)
            self.assertTrue(info["protected"], name)
            self.assertEqual(info["recommendation"], "protected", name)
            self.assertIn("主页背景", info["protected_reason"], name)

    def test_one_v_one_and_platform(self) -> None:
        info = classify_local_map("5e_1v1_dust2.vpk")
        self.assertEqual(info["category"], "one_v_one")
        self.assertEqual(info["recommendation"], "review")
        self.assertEqual(info["platform"], "5E")
        self.assertFalse(info["protected"])

        self.assertEqual(classify_local_map("1v1_blacklyte.bsp")["platform"], "Blacklyte")
        self.assertEqual(classify_local_map("duel_arena.vpk")["category"], "one_v_one")

    def test_other_categories(self) -> None:
        cases = {
            "aim_botz.vpk": "training",
            "yprac_prefire.vpk": "training",
            "awp_lego.vpk": "awp",
            "kz_bhop_test.vpk": "movement",
            "surf_utopia.vpk": "movement",
            "de_community.vpk": "community",
            "de_community_night.vpk": "community",
            "de_dust2_classic.vpk": "classic",
            "dust1.vpk": "classic",
            "fy_iceworld.vpk": "fun",
            "cs2_bloodstrike.vpk": "fun",
            "first_bluelines.vpk": "unknown",
        }
        for name, expected in cases.items():
            info = classify_local_map(name)
            self.assertEqual(info["category"], expected, name)
            self.assertFalse(info["protected"], name)
            self.assertEqual(info["recommendation"], "unknown" if expected == "unknown" else "keep", name)

    def test_classification_is_case_insensitive(self) -> None:
        self.assertEqual(classify_local_map("DE_DUST2.VPK")["category"], "official")
        self.assertEqual(classify_local_map("1V1_TEST.BSP")["category"], "one_v_one")


class ScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.fixture = SteamFixture(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_environment(self) -> None:
        env = build_environment(self.fixture.config())
        self.assertEqual(env["steam_root"], str(self.fixture.root))
        self.assertEqual(env["userdata"], str(self.fixture.userdata))
        self.assertEqual(len(env["acf_paths"]), 1)
        self.assertEqual(len(env["content_roots"]), 1)
        self.assertEqual(len(env["cs2_maps_dirs"]), 1)

    def test_scan_flags_and_stats(self) -> None:
        result = scan_workshop(
            self.fixture.config(), self.fixture.store(), fetch_metadata=False
        )
        by_id = {item["id"]: item for item in result["items"]}
        self.assertEqual(set(by_id), {"1001", "1002", "1003"})

        self.assertTrue(by_id["1001"]["ghost"])
        self.assertTrue(by_id["1001"]["subscribed_locally"])
        self.assertTrue(by_id["1001"]["needs_cleanup"])
        self.assertEqual(by_id["1001"]["title"], "Ghost Map")
        self.assertEqual(by_id["1001"]["ghost_subscribers"], [999])
        self.assertGreaterEqual(by_id["1001"]["size"], 2000)
        self.assertEqual(by_id["1001"]["file_count"], 2)

        self.assertTrue(by_id["1002"]["orphan"])
        self.assertTrue(by_id["1002"]["unmanaged"])
        self.assertGreaterEqual(by_id["1002"]["size"], 1500)

        self.assertTrue(by_id["1003"]["missing_content"])
        self.assertFalse(by_id["1003"]["has_content"])

        stats = result["stats"]
        self.assertEqual(stats["count"], 2)
        self.assertEqual(stats["record_count"], 3)
        self.assertEqual(stats["cleanup_count"], 3)
        self.assertEqual(stats["ghost_count"], 1)
        self.assertEqual(stats["orphan_count"], 1)
        self.assertEqual(stats["unmanaged_count"], 1)
        self.assertEqual(stats["missing_count"], 1)
        self.assertEqual(stats["subscribed_count"], 2)

        # userdata/0 must never be reported as an account.
        self.assertEqual([a["account_id"] for a in result["accounts"]], [111])

    def test_scan_local_maps(self) -> None:
        result = scan_local_maps(self.fixture.config())
        by_name = {item["name"]: item for item in result["maps"]}
        self.assertEqual(
            set(by_name),
            {
                "de_test.vpk",
                "custom.bsp",
                "de_dust2.vpk",
                "1v1_test.vpk",
                "workshop_preview_dust2.vpk",
            },
        )
        self.assertEqual(by_name["de_dust2.vpk"]["category"], "official")
        self.assertTrue(by_name["de_dust2.vpk"]["protected"])
        self.assertEqual(by_name["workshop_preview_dust2.vpk"]["category"], "system")
        self.assertEqual(by_name["1v1_test.vpk"]["recommendation"], "review")
        self.assertEqual(by_name["de_test.vpk"]["category"], "community")
        self.assertEqual(by_name["custom.bsp"]["category"], "unknown")

        stats = result["stats"]
        self.assertEqual(stats["count"], 5)
        self.assertEqual(stats["protected_count"], 2)
        self.assertEqual(stats["candidate_count"], 1)
        self.assertEqual(stats["categories"]["official"]["count"], 1)
        self.assertEqual(stats["categories"]["system"]["count"], 1)
        self.assertEqual(stats["categories"]["one_v_one"]["count"], 1)
        self.assertEqual(stats["categories"]["community"]["count"], 1)
        self.assertEqual(stats["categories"]["unknown"]["count"], 1)
        self.assertGreater(stats["protected_size"], 0)
        self.assertGreater(stats["candidate_size"], 0)


class DeleteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.fixture = SteamFixture(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_delete_items_permanent_updates_acf_and_subscriptions(self) -> None:
        result = delete_items(
            self.fixture.config(),
            self.fixture.backups,
            ["1001"],
            mode="permanent",
            clean_subscriptions=True,
            force=True,
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["deleted"], ["1001"])
        self.assertFalse((self.fixture.content / "1001").exists())
        self.assertTrue((self.fixture.content / "1002").exists())

        acf = vdf.load(self.fixture.acf)
        app = acf["AppWorkshop"]
        self.assertNotIn("1001", app["WorkshopItemsInstalled"])
        self.assertNotIn("1001", app["WorkshopItemDetails"])
        self.assertIn("1003", app["WorkshopItemsInstalled"])
        self.assertEqual(app["SizeOnDisk"], "4000")

        subs = vdf.load(self.fixture.subs)
        root = subs["subscribedfiles"]
        self.assertNotIn("1001", json.dumps(root))
        self.assertIn("time_last_updated", root)

        self.assertTrue(result["backups"])
        for backup in result["backups"]:
            self.assertTrue(Path(backup).exists())
        self.assertTrue(Path(result["manifest"]).exists())
        manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(manifest["ids"], ["1001"])
        self.assertEqual(manifest["mode"], "permanent")

    def test_delete_keeps_subscription_when_requested(self) -> None:
        result = delete_items(
            self.fixture.config(),
            self.fixture.backups,
            ["1001"],
            mode="permanent",
            clean_subscriptions=False,
            force=True,
        )
        self.assertTrue(result["ok"], result)
        subs = vdf.load(self.fixture.subs)
        self.assertIn("1001", json.dumps(subs["subscribedfiles"]))

    def test_recycle_mode_dispatch(self) -> None:
        def fake_recycle(path: str | os.PathLike[str]) -> None:
            target = Path(path)
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()

        with mock.patch("cs2mm.operations.recycle_path", side_effect=fake_recycle) as recycled:
            result = delete_items(
                self.fixture.config(),
                self.fixture.backups,
                ["1001"],
                mode="recycle",
                force=True,
            )
        self.assertTrue(result["ok"], result)
        recycled.assert_called()
        self.assertFalse((self.fixture.content / "1001").exists())

    def test_running_steam_requires_force(self) -> None:
        with mock.patch(
            "cs2mm.operations.is_steam_running",
            return_value={"running": True, "processes": ["steam.exe"]},
        ):
            with self.assertRaises(SteamRunningError):
                delete_items(
                    self.fixture.config(),
                    self.fixture.backups,
                    ["1001"],
                    mode="permanent",
                    force=False,
                )
        self.assertTrue((self.fixture.content / "1001").exists())

    def test_cleanup_records_removes_missing_content(self) -> None:
        result = cleanup_records(self.fixture.config(), self.fixture.backups, force=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["removed"], ["1003"])

        acf = vdf.load(self.fixture.acf)
        app = acf["AppWorkshop"]
        self.assertNotIn("1003", app["WorkshopItemsInstalled"])
        self.assertNotIn("1003", app["WorkshopItemDetails"])
        self.assertIn("1001", app["WorkshopItemsInstalled"])
        self.assertTrue(result["backups"])

    def test_invalid_id_and_mode(self) -> None:
        with self.assertRaises(ValueError):
            delete_items(self.fixture.config(), self.fixture.backups, ["../../etc"], force=True)
        with self.assertRaises(ValueError):
            delete_items(self.fixture.config(), self.fixture.backups, ["1001"], mode="shred", force=True)
        with self.assertRaises(ValueError):
            delete_items(self.fixture.config(), self.fixture.backups, [], force=True)

    def test_delete_local_maps(self) -> None:
        target = self.fixture.maps / "de_test.vpk"
        result = delete_local_maps(
            self.fixture.config(), self.fixture.backups, [str(target)], mode="permanent", force=True
        )
        self.assertTrue(result["ok"], result)
        self.assertFalse(target.exists())
        self.assertTrue((self.fixture.maps / "readme.txt").exists())

        outside = Path(self.tmp.name) / "outside.vpk"
        outside.write_bytes(b"x")
        result = delete_local_maps(
            self.fixture.config(), self.fixture.backups, [str(outside)], mode="permanent", force=True
        )
        self.assertFalse(result["ok"])
        self.assertTrue(outside.exists())

        text_file = self.fixture.maps / "readme.txt"
        result = delete_local_maps(
            self.fixture.config(), self.fixture.backups, [str(text_file)], mode="permanent", force=True
        )
        self.assertFalse(result["ok"])
        self.assertTrue(text_file.exists())

    def test_delete_refuses_protected_local_maps(self) -> None:
        vanity = self.fixture.maps / "de_mirage_vanity.vpk"
        new_official = self.fixture.maps / "de_poseidon.vpk"
        _make_file(vanity, 120)
        _make_file(new_official, 130)
        protected = [
            self.fixture.maps / "de_dust2.vpk",
            self.fixture.maps / "workshop_preview_dust2.vpk",
            vanity,
            new_official,
        ]
        result = delete_local_maps(
            self.fixture.config(),
            self.fixture.backups,
            [str(path) for path in protected],
            mode="permanent",
            force=True,
        )
        self.assertFalse(result["ok"])
        for path in protected:
            self.assertTrue(path.exists(), path)
        errors = " ".join(error for item in result["results"] for error in item.get("errors", []))
        self.assertIn("受保护", errors)
        self.assertIn("主页背景", errors)

    def test_content_path_validation(self) -> None:
        root = self.fixture.content
        valid = root / "1001"
        self.assertEqual(_validate_content_dir(valid, "1001", [str(root)]), "")

        wrong_name = root / "1002"
        self.assertIn("不一致", _validate_content_dir(wrong_name, "1001", [str(root)]))

        outside = Path(self.tmp.name) / "1001"
        outside.mkdir()
        self.assertIn("不在", _validate_content_dir(outside, "1001", [str(root)]))

        self.assertTrue(is_within(valid / "file.vpk", root))
        self.assertFalse(is_within(outside, root))

    @unittest.skipUnless(os.name == "nt", "junction test is Windows-only")
    def test_reparse_point_is_refused(self) -> None:
        target = self.fixture.content / "1001"
        junction = self.fixture.content / "1004"
        made = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction), str(target)],
            capture_output=True,
            text=True,
        )
        if made.returncode != 0:
            self.skipTest("could not create a junction: " + (made.stderr or made.stdout))
        try:
            reason = _validate_content_dir(junction, "1004", [str(self.fixture.content)])
            self.assertIn("符号链接", reason)
        finally:
            os.rmdir(junction)


class ManagerSettingsTests(unittest.TestCase):
    def test_update_settings_saves_and_rescans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixture = SteamFixture(Path(tmp))
            manager = Manager(
                fixture.root,
                fixture.root / "config.json",
                fixture.data,
                fixture.backups,
            )
            state = manager.update_settings(
                {
                    "steam_root": str(fixture.root),
                    "extra_libraries": [],
                    "options": {"fetch_metadata": False, "open_browser": False},
                }
            )
            self.assertTrue(state["ok"], state)
            self.assertEqual(state["stats"]["record_count"], 3)
            saved = json.loads((fixture.root / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["steam_root"], str(fixture.root))
            self.assertFalse(saved["options"]["fetch_metadata"])
            self.assertFalse(saved["options"]["open_browser"])


class FlaskGuardTests(unittest.TestCase):
    def test_local_page_and_csrf(self) -> None:
        import app as webapp

        client = webapp.app.test_client()
        page = client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("CS2 工坊地图管理器", page.get_data(as_text=True))
        self.assertIn("favicon.svg", page.get_data(as_text=True))

        health = client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.get_json()["ok"])

        blocked = client.post("/api/scan", json={})
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("CSRF", blocked.get_json()["error"])

        bad_host = client.get("/api/health", base_url="http://evil.example")
        self.assertEqual(bad_host.status_code, 403)

    def test_delete_reports_running_steam_with_409(self) -> None:
        import app as webapp

        client = webapp.app.test_client()
        headers = {"X-CSRF-Token": webapp.CSRF_TOKEN}
        with mock.patch.object(
            webapp.MANAGER,
            "delete",
            side_effect=SteamRunningError(["steam.exe"]),
        ):
            response = client.post("/api/delete", json={"ids": ["1001"]}, headers=headers)
        self.assertEqual(response.status_code, 409)
        payload = response.get_json()
        self.assertTrue(payload["need_force"])
        self.assertEqual(payload["steam_running"]["processes"], ["steam.exe"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
