import os
import shutil
import tempfile
import sys

repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(repo_root, "py_modules"))
from orphan_scanner import OrphanScanner, format_size

def test_cross_drive_detection():
    # Setup two mock drives: Internal SSD and MicroSD
    base_dir = tempfile.mkdtemp(prefix="test_multidrive_")
    try:
        drive_internal = os.path.join(base_dir, "internal")
        drive_sdcard = os.path.join(base_dir, "sdcard")

        sa_internal = os.path.join(drive_internal, "steamapps")
        common_internal = os.path.join(sa_internal, "common")
        os.makedirs(common_internal, exist_ok=True)

        sa_sdcard = os.path.join(drive_sdcard, "steamapps")
        common_sdcard = os.path.join(sa_sdcard, "common")
        os.makedirs(common_sdcard, exist_ok=True)

        # 1. Drive Internal: Game "Portal 2" is actively installed
        manifest_p2 = """
"AppState"
{
    "appid"     "620"
    "name"      "Portal 2"
    "installdir" "Portal 2"
    "SizeOnDisk" "12000000000"
}
"""
        with open(os.path.join(sa_internal, "appmanifest_620.acf"), "w") as f:
            f.write(manifest_p2)

        # Folder on Internal: Active game files (12 GB)
        p2_internal = os.path.join(common_internal, "Portal 2")
        os.makedirs(p2_internal, exist_ok=True)
        with open(os.path.join(p2_internal, "portal2.exe"), "w") as f:
            f.write("active game binary")

        # 2. Drive SDCard: Leftover "Portal 2" folder (e.g. from when user moved game to internal SSD!)
        # SD Card has NO manifest for Portal 2
        p2_sdcard = os.path.join(common_sdcard, "Portal 2")
        os.makedirs(p2_sdcard, exist_ok=True)
        with open(os.path.join(p2_sdcard, "leftover_logs.txt"), "w") as f:
            f.write("old residues")

        # SD Card also has a completely deleted/orphaned game
        orphan_old = os.path.join(common_sdcard, "Old Abandoned Game")
        os.makedirs(orphan_old, exist_ok=True)
        with open(os.path.join(orphan_old, "old.pak"), "w") as f:
            f.write("uninstalled content")

        # Run scanner across both drives
        scanner = OrphanScanner(custom_steam_paths=[drive_internal, drive_sdcard])
        result = scanner.scan()

        print("Multi-drive scan results:")
        print(f"Total orphans found: {result['total_orphan_count']}")
        for o in result["orphans"]:
            print(f"  - {o['name']} on {o['library_root']}")
            print(f"    installed_on_other_drive: {o['installed_on_other_drive']}")
            if o['installed_on_other_drive']:
                print(f"    Active install location: {o['other_drive_info']}")

        # Verification:
        # Portal 2 on Internal is NOT an orphan!
        # Portal 2 on SDCard IS an orphan!
        orphans_by_path = {o["path"]: o for o in result["orphans"]}
        assert p2_internal not in orphans_by_path, "Internal Portal 2 must NOT be flagged as orphan!"
        assert p2_sdcard in orphans_by_path, "SDCard Portal 2 MUST be detected as orphan!"

        sd_portal = orphans_by_path[p2_sdcard]
        assert sd_portal["installed_on_other_drive"] is True, "Must detect that Portal 2 is installed on a different drive!"
        assert sd_portal["other_drive_info"]["name"] == "Portal 2"

        sd_old = orphans_by_path[orphan_old]
        assert sd_old["installed_on_other_drive"] is False, "Old game is not installed on any drive"

        print("Cross-drive detection test passed 100%!")

    finally:
        shutil.rmtree(base_dir, ignore_errors=True)


def test_two_sd_cards_duplicate_manifest_with_vdf():
    """
    Simulates a Steam Machine with 2 SD cards where a game is actively installed on
    SD Card 2 (per config/libraryfolders.vdf), but SD Card 1 still has leftover game
    files AND a stale appmanifest_<appid>.acf.
    """
    base_dir = tempfile.mkdtemp(prefix="test_two_sd_vdf_")
    try:
        internal = os.path.join(base_dir, "internal")
        sd1 = os.path.join(base_dir, "SDCard1")
        sd2 = os.path.join(base_dir, "SDCard2")

        for root in (internal, sd1, sd2):
            os.makedirs(os.path.join(root, "steamapps", "common"), exist_ok=True)
        os.makedirs(os.path.join(internal, "config"), exist_ok=True)

        # config/libraryfolders.vdf lists all 3 libraries, and assigns app 1091500 ONLY to SDCard2
        vdf_content = f'''
"libraryfolders"
{{
    "0"
    {{
        "path"      "{internal}"
        "label"     ""
        "apps"
        {{
        }}
    }}
    "1"
    {{
        "path"      "{sd1}"
        "label"     "SD Card A"
        "apps"
        {{
        }}
    }}
    "2"
    {{
        "path"      "{sd2}"
        "label"     "SD Card B"
        "apps"
        {{
            "1091500"       "70000000000"
        }}
    }}
}}
'''
        with open(os.path.join(internal, "config", "libraryfolders.vdf"), "w") as f:
            f.write(vdf_content)

        # BOTH SD1 and SD2 have appmanifest_1091500.acf and common/Cyberpunk 2077
        manifest_sd1 = '''
"AppState"
{
    "appid"         "1091500"
    "name"          "Cyberpunk 2077"
    "installdir"    "Cyberpunk 2077"
    "StateFlags"    "4"
    "LastUpdated"   "1700000000"
    "SizeOnDisk"    "65000000000"
}
'''
        manifest_sd2 = '''
"AppState"
{
    "appid"         "1091500"
    "name"          "Cyberpunk 2077"
    "installdir"    "Cyberpunk 2077"
    "StateFlags"    "4"
    "LastUpdated"   "1710000000"
    "SizeOnDisk"    "70000000000"
}
'''
        mf_sd1 = os.path.join(sd1, "steamapps", "appmanifest_1091500.acf")
        mf_sd2 = os.path.join(sd2, "steamapps", "appmanifest_1091500.acf")
        with open(mf_sd1, "w") as f:
            f.write(manifest_sd1)
        with open(mf_sd2, "w") as f:
            f.write(manifest_sd2)

        cp_sd1 = os.path.join(sd1, "steamapps", "common", "Cyberpunk 2077")
        cp_sd2 = os.path.join(sd2, "steamapps", "common", "Cyberpunk 2077")
        os.makedirs(cp_sd1, exist_ok=True)
        os.makedirs(cp_sd2, exist_ok=True)
        with open(os.path.join(cp_sd1, "leftover.archive"), "w") as f:
            f.write("old files")
        with open(os.path.join(cp_sd2, "active.archive"), "w") as f:
            f.write("active files")

        # Note: Only pass `internal` as custom path! SD1 & SD2 must be discovered via config/libraryfolders.vdf!
        scanner = OrphanScanner(custom_steam_paths=[internal])
        result = scanner.scan()

        orphans_by_path = {o["path"]: o for o in result["orphans"]}
        assert cp_sd1 in orphans_by_path, "Leftover Cyberpunk 2077 on SDCard1 MUST be detected as orphan!"
        assert cp_sd2 not in orphans_by_path, "Active Cyberpunk 2077 on SDCard2 MUST NOT be flagged as orphan!"

        o1 = orphans_by_path[cp_sd1]
        assert o1["installed_on_other_drive"] is True
        assert o1["drive_label"] == "SD Card A"
        assert o1["other_drive_info"]["drive_label"] == "SD Card B"
        assert mf_sd1 in o1["stale_manifest_paths"]

        # Deleting the orphan on SDCard1 must remove both the leftover folder AND the stale manifest,
        # while leaving SDCard2 untouched.
        del_res = scanner.delete_orphan(cp_sd1)
        assert del_res["success"] is True, f"Delete failed: {del_res}"
        assert not os.path.exists(cp_sd1), "Orphan folder on SDCard1 should be deleted"
        assert not os.path.exists(mf_sd1), "Stale appmanifest on SDCard1 should also be removed"
        assert os.path.exists(cp_sd2), "Active game folder on SDCard2 must remain intact"
        assert os.path.exists(mf_sd2), "Active manifest on SDCard2 must remain intact"

        # Trying to delete the active copy on SDCard2 must be blocked!
        del_active = scanner.delete_orphan(cp_sd2)
        assert del_active["success"] is False, "Deleting active install on SDCard2 MUST be blocked!"
        assert os.path.exists(cp_sd2)

        print("Two SD cards duplicate manifest (with VDF) test passed 100%!")
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)


def test_two_sd_cards_duplicate_manifest_without_vdf_and_uninstalled_flags():
    """
    Tests duplicate manifest resolution when libraryfolders.vdf is absent (falls back to
    StateFlags / LastUpdated), and also tests StateFlags=1 (uninstalled) manifest.
    """
    base_dir = tempfile.mkdtemp(prefix="test_two_sd_novdf_")
    try:
        sd1 = os.path.join(base_dir, "SDCard1")
        sd2 = os.path.join(base_dir, "SDCard2")
        for root in (sd1, sd2):
            os.makedirs(os.path.join(root, "steamapps", "common"), exist_ok=True)

        # Duplicate app 4000 (Garry's Mod): SD2 has newer LastUpdated
        with open(os.path.join(sd1, "steamapps", "appmanifest_4000.acf"), "w") as f:
            f.write('"AppState" { "appid" "4000" "name" "Garrys Mod" "installdir" "GarrysMod" "StateFlags" "4" "LastUpdated" "1600000000" "SizeOnDisk" "5000" }')
        with open(os.path.join(sd2, "steamapps", "appmanifest_4000.acf"), "w") as f:
            f.write('"AppState" { "appid" "4000" "name" "Garrys Mod" "installdir" "GarrysMod" "StateFlags" "4" "LastUpdated" "1750000000" "SizeOnDisk" "5000" }')

        # Uninstalled app 9999 on SD1 (StateFlags = 1)
        with open(os.path.join(sd1, "steamapps", "appmanifest_9999.acf"), "w") as f:
            f.write('"AppState" { "appid" "9999" "name" "Removed Game" "installdir" "RemovedGame" "StateFlags" "1" "SizeOnDisk" "1000" }')

        gm_sd1 = os.path.join(sd1, "steamapps", "common", "GarrysMod")
        gm_sd2 = os.path.join(sd2, "steamapps", "common", "GarrysMod")
        rem_sd1 = os.path.join(sd1, "steamapps", "common", "RemovedGame")
        for d in (gm_sd1, gm_sd2, rem_sd1):
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "data.bin"), "w") as f:
                f.write("content")

        scanner = OrphanScanner(custom_steam_paths=[sd1, sd2])
        result = scanner.scan()
        orphans_by_path = {o["path"]: o for o in result["orphans"]}

        assert gm_sd1 in orphans_by_path, "Older duplicate GarrysMod on SD1 MUST be detected as orphan!"
        assert gm_sd2 not in orphans_by_path, "Newer active GarrysMod on SD2 MUST NOT be flagged!"
        assert rem_sd1 in orphans_by_path, "StateFlags=1 RemovedGame on SD1 MUST be detected as orphan!"

        print("Two SD cards duplicate manifest (without VDF) & StateFlags test passed 100%!")
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)


def test_old_sd_leftover_with_lastplayed_does_not_beat_active_sd():
    """
    Regression test for backwards active-game detection:
    Old SD Card has leftover small files + stale manifest with LastPlayed > 0 (and same LastUpdated),
    while New SD Card has the full active game files and LastPlayed = 0 (fresh install/move),
    and libraryfolders.vdf lists the app on both SD cards.
    New SD Card MUST win as active and Old SD Card MUST be flagged as the orphan.
    """
    base_dir = tempfile.mkdtemp(prefix="test_two_sd_backwards_")
    try:
        internal = os.path.join(base_dir, "internal")
        old_sd = os.path.join(base_dir, "OldSD")
        new_sd = os.path.join(base_dir, "NewSD")
        for root in (internal, old_sd, new_sd):
            os.makedirs(os.path.join(root, "steamapps", "common"), exist_ok=True)
        os.makedirs(os.path.join(internal, "config"), exist_ok=True)

        # VDF lists appid 292030 under BOTH SD cards
        vdf = f'''
"libraryfolders"
{{
    "0" {{ "path" "{internal}" "apps" {{ }} }}
    "1" {{ "path" "{old_sd}" "label" "Old SD" "apps" {{ "292030" "50000000000" }} }}
    "2" {{ "path" "{new_sd}" "label" "New SD" "apps" {{ "292030" "50000000000" }} }}
}}
'''
        with open(os.path.join(internal, "config", "libraryfolders.vdf"), "w") as f:
            f.write(vdf)

        # Old SD has LastPlayed > 0 and same LastUpdated, but only tiny leftover files
        with open(os.path.join(old_sd, "steamapps", "appmanifest_292030.acf"), "w") as f:
            f.write('"AppState" { "appid" "292030" "name" "The Witcher 3" "installdir" "The Witcher 3" "StateFlags" "4" "LastUpdated" "1700000000" "LastPlayed" "1715000000" "SizeOnDisk" "50000000000" }')

        # New SD has LastPlayed = 0 (not played yet since moving), same LastUpdated, and the real game files
        with open(os.path.join(new_sd, "steamapps", "appmanifest_292030.acf"), "w") as f:
            f.write('"AppState" { "appid" "292030" "name" "The Witcher 3" "installdir" "The Witcher 3" "StateFlags" "4" "LastUpdated" "1700000000" "LastPlayed" "0" "SizeOnDisk" "50000000000" }')

        w3_old = os.path.join(old_sd, "steamapps", "common", "The Witcher 3")
        w3_new = os.path.join(new_sd, "steamapps", "common", "The Witcher 3")
        os.makedirs(w3_old, exist_ok=True)
        os.makedirs(w3_new, exist_ok=True)
        with open(os.path.join(w3_old, "leftover.log"), "w") as f:
            f.write("tiny leftover")
        with open(os.path.join(w3_new, "game.pak"), "wb") as f:
            f.write(b"\0" * 100000)

        scanner = OrphanScanner(custom_steam_paths=[internal])
        result = scanner.scan()
        orphans_by_path = {o["path"]: o for o in result["orphans"]}

        assert w3_old in orphans_by_path, "Old SD leftover MUST be flagged as orphan!"
        assert w3_new not in orphans_by_path, "New SD active install MUST NOT be flagged as orphan!"
        assert orphans_by_path[w3_old]["drive_label"] == "Old SD"
        assert orphans_by_path[w3_old]["other_drive_info"]["drive_label"] == "New SD"

        print("Old SD leftover vs active SD regression test passed 100%!")
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)


def test_full_duplicate_copy_resolved_by_steam_client_api():
    """
    Simulates a Steam move that left ALL original files in place on the old SD card
    (so both SD cards have identical full game files and timestamps), while Steam's
    live SteamClient.InstallFolder.GetInstallFolders() reports the game on NewSD.
    """
    base_dir = tempfile.mkdtemp(prefix="test_steamclient_truth_")
    try:
        old_sd = os.path.join(base_dir, "OldSD")
        new_sd = os.path.join(base_dir, "NewSD")
        for root in (old_sd, new_sd):
            os.makedirs(os.path.join(root, "steamapps", "common"), exist_ok=True)

        # Even if OldSD has higher LastUpdated/LastPlayed and identical file size,
        # SteamClient's live install folder mapping MUST win as the authoritative source of truth.
        mf_old = os.path.join(old_sd, "steamapps", "appmanifest_1245620.acf")
        mf_new = os.path.join(new_sd, "steamapps", "appmanifest_1245620.acf")
        with open(mf_old, "w") as f:
            f.write('"AppState" { "appid" "1245620" "name" "ELDEN RING" "installdir" "ELDEN RING" "StateFlags" "4" "LastUpdated" "1720000000" "LastPlayed" "1720000000" "SizeOnDisk" "60000000000" }')
        with open(mf_new, "w") as f:
            f.write('"AppState" { "appid" "1245620" "name" "ELDEN RING" "installdir" "ELDEN RING" "StateFlags" "4" "LastUpdated" "1700000000" "LastPlayed" "0" "SizeOnDisk" "60000000000" }')

        er_old = os.path.join(old_sd, "steamapps", "common", "ELDEN RING")
        er_new = os.path.join(new_sd, "steamapps", "common", "ELDEN RING")
        for d in (er_old, er_new):
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "Data0.bdt"), "wb") as f:
                f.write(b"\0" * 50000)

        scanner = OrphanScanner(custom_steam_paths=[old_sd, new_sd])
        result = scanner.scan(
            steam_active_apps={"1245620": [new_sd]},
            steam_folder_labels={old_sd: "Old SD Card", new_sd: "New SD Card"},
        )

        orphans_by_path = {o["path"]: o for o in result["orphans"]}
        assert er_old in orphans_by_path, "OldSD full duplicate MUST be flagged as orphan when Steam reports NewSD!"
        assert er_new not in orphans_by_path, "NewSD active install MUST NOT be flagged!"
        assert orphans_by_path[er_old]["drive_label"] == "Old SD Card"
        assert orphans_by_path[er_old]["other_drive_info"]["drive_label"] == "New SD Card"

        # Deletion must allow deleting OldSD and block deleting NewSD
        del_active = scanner.delete_orphan(er_new)
        assert del_active["success"] is False, "Deleting Steam-active NewSD install MUST be blocked!"

        del_old = scanner.delete_orphan(er_old)
        assert del_old["success"] is True, f"Deleting OldSD duplicate failed: {del_old}"
        assert not os.path.exists(er_old)
        assert not os.path.exists(mf_old)
        assert os.path.exists(er_new)
        assert os.path.exists(mf_new)

        print("SteamClient live ownership truth test passed 100%!")
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)


if __name__ == "__main__":
    test_cross_drive_detection()
    test_two_sd_cards_duplicate_manifest_with_vdf()
    test_two_sd_cards_duplicate_manifest_without_vdf_and_uninstalled_flags()
    test_old_sd_leftover_with_lastplayed_does_not_beat_active_sd()
    test_full_duplicate_copy_resolved_by_steam_client_api()
