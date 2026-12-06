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


if __name__ == "__main__":
    test_cross_drive_detection()
    test_two_sd_cards_duplicate_manifest_with_vdf()
    test_two_sd_cards_duplicate_manifest_without_vdf_and_uninstalled_flags()
