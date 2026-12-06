import os
import re
import glob
import shutil
import time
from typing import List, Dict, Any, Optional, Set, Tuple

IGNORED_FOLDER_PATTERNS = {
    "steam controller configs",
    "steam controller configurations",
    "steamcontrollerconfigs",
}

def is_ignored_folder(name: str) -> bool:
    """
    Check if a folder should be ignored from orphan detection across all drives.
    Specifically ignores Steam Controller Configs folders created by Steam.
    """
    nl = name.strip().lower()
    if nl in IGNORED_FOLDER_PATTERNS:
        return True
    if nl.startswith("steam controller config"):
        return True
    return False

def parse_acf(filepath: str) -> Dict[str, str]:
    """
    Parse a Steam appmanifest_<appid>.acf file and extract key-value pairs.
    Handles Valve KeyValues format safely.
    """
    data: Dict[str, str] = {}
    try:
        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()

        # Match "key" followed by whitespace and "value"
        pattern = r'"([^"\n\r]+)"\s+"([^"\n\r]*)"'
        matches = re.findall(pattern, content)
        for k, v in matches:
            kl = k.lower().strip()
            # Only record the first occurrence of each key
            if kl not in data:
                data[kl] = v.strip()
    except Exception as e:
        print(f"Error reading ACF file {filepath}: {e}")
    return data

def _tokenize_vdf(content: str) -> List[str]:
    """
    Tokenize Valve KeyValues (VDF) text into quoted strings, '{', and '}'.
    Ignores // line comments outside quotes.
    """
    tokens: List[str] = []
    i = 0
    n = len(content)
    while i < n:
        ch = content[i]
        if ch in ' \t\r\n':
            i += 1
        elif ch == '/' and i + 1 < n and content[i + 1] == '/':
            newline = content.find('\n', i)
            if newline == -1:
                break
            i = newline + 1
        elif ch in '{}':
            tokens.append(ch)
            i += 1
        elif ch == '"':
            i += 1
            buf: List[str] = []
            while i < n:
                c = content[i]
                if c == '\\' and i + 1 < n:
                    nxt = content[i + 1]
                    if nxt in ('"', '\\'):
                        buf.append(nxt)
                        i += 2
                        continue
                if c == '"':
                    i += 1
                    break
                buf.append(c)
                i += 1
            tokens.append(''.join(buf))
        else:
            start = i
            while i < n and content[i] not in ' \t\r\n{}"':
                i += 1
            tokens.append(content[start:i])
    return tokens


def _parse_vdf_dict(tokens: List[str], pos: int = 0) -> Tuple[Dict[str, Any], int]:
    """
    Recursively parse a tokenized VDF block into a nested dict (lowercased keys).
    """
    result: Dict[str, Any] = {}
    n = len(tokens)
    while pos < n:
        tok = tokens[pos]
        if tok == '}':
            return result, pos + 1
        if tok == '{':
            pos += 1
            continue
        key = tok
        pos += 1
        if pos >= n:
            break
        if tokens[pos] == '{':
            val, pos = _parse_vdf_dict(tokens, pos + 1)
            result[key.lower()] = val
        elif tokens[pos] == '}':
            return result, pos + 1
        else:
            result[key.lower()] = tokens[pos]
            pos += 1
    return result, pos


def parse_library_folders_vdf_full(vdf_path: str) -> Dict[str, Any]:
    """
    Parse libraryfolders.vdf to extract library paths, drive labels, and per-library
    installed app ID mappings ("apps" blocks).
    """
    result: Dict[str, Any] = {
        'paths': [],
        'labels': {},
        'apps_by_library': {},
        'library_by_app': {},
    }
    if not os.path.exists(vdf_path):
        return result
    try:
        with open(vdf_path, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()

        tokens = _tokenize_vdf(content)
        parsed, _ = _parse_vdf_dict(tokens, 0)
        root_block = parsed.get('libraryfolders')
        if not isinstance(root_block, dict):
            # Fallback to regex extraction if VDF structure is unexpected
            for p in re.findall(r'"path"\s+"([^"\n\r]+)"', content, re.IGNORECASE):
                p = p.strip()
                if p and p not in result['paths']:
                    result['paths'].append(p)
            return result

        for key, entry in root_block.items():
            lib_path = ''
            label = ''
            app_ids: Set[str] = set()

            if isinstance(entry, dict):
                lib_path = str(entry.get('path', '')).strip()
                label = str(entry.get('label', '')).strip()
                apps_block = entry.get('apps')
                if isinstance(apps_block, dict):
                    for aid in apps_block.keys():
                        aid_s = str(aid).strip()
                        if aid_s.isdigit():
                            app_ids.add(aid_s)
            elif isinstance(entry, str) and key.isdigit():
                val = entry.strip()
                if val.startswith('/'):
                    lib_path = val

            if not lib_path:
                continue

            if lib_path not in result['paths']:
                result['paths'].append(lib_path)

            canon_root = os.path.realpath(lib_path) if os.path.exists(lib_path) else os.path.normpath(lib_path)
            if label:
                result['labels'][canon_root] = label

            if app_ids:
                existing_apps = result['apps_by_library'].setdefault(canon_root, set())
                existing_apps.update(app_ids)
                for aid in app_ids:
                    result['library_by_app'].setdefault(aid, set()).add(canon_root)
    except Exception as e:
        print(f"Error reading libraryfolders.vdf at {vdf_path}: {e}")
    return result


def parse_library_folders_vdf(vdf_path: str) -> List[str]:
    """
    Parse libraryfolders.vdf to extract library directory paths.
    """
    return parse_library_folders_vdf_full(vdf_path)['paths']


def get_storage_type(path: str) -> str:
    """
    Determine if a path is on Internal Storage or Removable / SD Card.
    """
    norm = os.path.realpath(path)
    if norm.startswith('/run/media') or '/media/' in norm or '/mnt/' in norm:
        return 'SD Card / Removable'
    elif norm.startswith('/home/deck') or norm.startswith('/home/'):
        return 'Internal Storage'
    return 'External / Custom'


def get_drive_label(lib_root: str, storage_type: str, vdf_label: str = '') -> str:
    """
    Build a human-friendly drive label to clearly distinguish multiple SD cards
    or removable drives (e.g. 'SDCard1' vs 'SDCard2').
    """
    if vdf_label and vdf_label.strip():
        return vdf_label.strip()
    if storage_type == 'Internal Storage':
        return 'Internal Storage'

    norm = os.path.realpath(lib_root)
    base = os.path.basename(norm)
    if base.lower() in ('steamlibrary', 'steam'):
        parent = os.path.basename(os.path.dirname(norm))
        if parent and parent.lower() not in ('media', 'mnt', 'deck', 'run'):
            return parent
    if base:
        return base
    return storage_type

def format_size(bytes_size: int) -> str:
    """
    Format bytes to human readable string (e.g., 14.50 GB).
    """
    if bytes_size <= 0:
        return '0 B'
    units = ['B', 'KB', 'MB', 'GB', 'TB']
    size = float(bytes_size)
    unit_idx = 0
    while size >= 1024.0 and unit_idx < len(units) - 1:
        size /= 1024.0
        unit_idx += 1
    if unit_idx == 0:
        return f'{int(size)} {units[unit_idx]}'
    return f'{size:.2f} {units[unit_idx]}'

def get_directory_stats(dir_path: str) -> Dict[str, Any]:
    """
    Calculate total size, file count, and latest modified time for a directory.
    Safe against broken symlinks and permission issues.
    """
    total_size = 0
    file_count = 0
    latest_mtime = 0.0
    sample_files: List[str] = []

    try:
        dir_stat = os.stat(dir_path)
        latest_mtime = dir_stat.st_mtime
    except Exception:
        pass

    try:
        for root, dirs, files in os.walk(dir_path, followlinks=False):
            for file in files:
                file_count += 1
                fp = os.path.join(root, file)
                try:
                    st = os.lstat(fp)
                    total_size += st.st_size
                    if st.st_mtime > latest_mtime:
                        latest_mtime = st.st_mtime
                except Exception:
                    pass
                if len(sample_files) < 4:
                    rel_path = os.path.relpath(fp, dir_path)
                    sample_files.append(rel_path)
    except Exception as e:
        print(f"Error scanning directory {dir_path}: {e}")

    mtime_str = ''
    if latest_mtime > 0:
        try:
            mtime_str = time.strftime('%Y-%m-%d %H:%M', time.localtime(latest_mtime))
        except Exception:
            mtime_str = ''

    return {
        'size_bytes': total_size,
        'size_formatted': format_size(total_size),
        'file_count': file_count,
        'latest_mtime': latest_mtime,
        'modified_formatted': mtime_str,
        'sample_files': sample_files,
    }

class OrphanScanner:
    def __init__(self, custom_steam_paths: Optional[List[str]] = None):
        self.custom_steam_paths = custom_steam_paths or []
        self._steam_active_apps: Dict[str, Set[str]] = {}
        self._steam_folder_labels: Dict[str, str] = {}

    @staticmethod
    def _canonicalize_lib_root(path: str) -> str:
        """
        Normalize a Steam library root path (stripping trailing /steamapps if present)
        and resolve symlinks when the path exists on disk.
        """
        p = str(path).strip().rstrip('/\\')
        if not p:
            return ''
        if os.path.basename(p).lower() == 'steamapps':
            p = os.path.dirname(p)
        return os.path.realpath(p) if os.path.exists(p) else os.path.normpath(p)

    def _normalize_steam_active_apps(
        self, raw: Optional[Dict[str, Any]]
    ) -> Dict[str, Set[str]]:
        """
        Normalize appid -> folder path(s) reported by Steam's live
        SteamClient.InstallFolder.GetInstallFolders() API.
        """
        normalized: Dict[str, Set[str]] = {}
        if not isinstance(raw, dict):
            return normalized
        for appid, paths in raw.items():
            aid = str(appid).strip()
            if not aid:
                continue
            path_list = paths if isinstance(paths, list) else [paths]
            roots: Set[str] = set()
            for p in path_list:
                canon = self._canonicalize_lib_root(str(p))
                if canon:
                    roots.add(canon)
            if roots:
                normalized[aid] = roots
        return normalized

    def _normalize_steam_folder_labels(
        self, raw: Optional[Dict[str, str]]
    ) -> Dict[str, str]:
        normalized: Dict[str, str] = {}
        if not isinstance(raw, dict):
            return normalized
        for path, label in raw.items():
            canon = self._canonicalize_lib_root(str(path))
            lbl = str(label).strip()
            if canon and lbl:
                normalized[canon] = lbl
        return normalized

    def _find_vdf_files(self, steamapps_dirs: List[str]) -> List[str]:
        """
        Locate unique libraryfolders.vdf files from steamapps/ and config/ directories,
        ordered newest-first by mtime.
        """
        seen_real: Set[str] = set()
        found: List[Tuple[float, str]] = []
        for sa in steamapps_dirs:
            lib_root = os.path.dirname(os.path.realpath(sa))
            candidates = [
                os.path.join(lib_root, 'config', 'libraryfolders.vdf'),
                os.path.join(sa, 'libraryfolders.vdf'),
            ]
            for vf in candidates:
                if os.path.isfile(vf):
                    real_vf = os.path.realpath(vf)
                    if real_vf not in seen_real:
                        seen_real.add(real_vf)
                        try:
                            mtime = os.path.getmtime(real_vf)
                        except Exception:
                            mtime = 0.0
                        found.append((mtime, real_vf))
        found.sort(key=lambda x: x[0], reverse=True)
        return [p for _, p in found]

    def _collect_vdf_metadata(self, libraries: List[Dict[str, str]]) -> Dict[str, Any]:
        """
        Collect authoritative VDF metadata (drive labels and app-to-library ownership)
        across all discovered libraryfolders.vdf files.
        """
        steamapps_dirs = [lib['steamapps_dir'] for lib in libraries]
        vdf_files = self._find_vdf_files(steamapps_dirs)

        labels: Dict[str, str] = {}
        apps_by_library: Dict[str, Set[str]] = {}
        library_by_app: Dict[str, Set[str]] = {}

        for vf in vdf_files:
            parsed = parse_library_folders_vdf_full(vf)
            for root, lbl in parsed['labels'].items():
                if root not in labels and lbl:
                    labels[root] = lbl
            # Use the newest VDF that contains app mappings as authoritative
            if not library_by_app and parsed['library_by_app']:
                apps_by_library = parsed['apps_by_library']
                library_by_app = parsed['library_by_app']

        return {
            'labels': labels,
            'apps_by_library': apps_by_library,
            'library_by_app': library_by_app,
        }

    def discover_libraries(self) -> List[Dict[str, str]]:
        """
        Discover all Steam libraries on the system.
        Returns a list of library dicts:
          - library_root: e.g. /home/deck/.local/share/Steam
          - steamapps_dir: /path/to/steamapps
          - common_dir: /path/to/steamapps/common
          - storage_type: Internal Storage | SD Card / Removable | External / Custom
          - drive_label: Human-friendly drive/mount label (e.g. 'SDCard1', 'Internal Storage')
        """
        candidate_steamapps: List[str] = []

        if self.custom_steam_paths:
            # Isolated/custom scan mode (used by tests or explicit custom paths):
            # only seed from custom_steam_paths (+ any libraries in their libraryfolders.vdf).
            for p in self.custom_steam_paths:
                if os.path.isdir(p):
                    if p.rstrip(os.sep).endswith('steamapps'):
                        candidate_steamapps.append(p)
                    else:
                        sp = os.path.join(p, 'steamapps')
                        if os.path.isdir(sp):
                            candidate_steamapps.append(sp)
        else:
            # 1. Standard SteamOS / Linux internal paths
            # Decky Loader runs as root, so also check DECKY_USER_HOME and /home/*
            home_dirs: List[str] = []
            decky_user_home = os.environ.get('DECKY_USER_HOME', '').strip()
            if decky_user_home:
                home_dirs.append(decky_user_home)
            home_dirs.append('/home/deck')
            home_dirs.append(os.path.expanduser('~'))
            for h in glob.glob('/home/*'):
                if os.path.isdir(h) and h not in home_dirs:
                    home_dirs.append(h)

            seen_homes: Set[str] = set()
            for home in home_dirs:
                if not home or home in seen_homes or not os.path.isdir(home):
                    continue
                seen_homes.add(home)
                for rel in (
                    '.local/share/Steam/steamapps',
                    '.steam/steam/steamapps',
                    '.steam/root/steamapps',
                    '.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps',
                ):
                    p = os.path.join(home, rel)
                    if os.path.isdir(p):
                        candidate_steamapps.append(p)

            # 2. SD Cards, external drives, and removable storage mounts
            # Enumerate mount roots cleanly without deep wildcards (avoids slow traversal on large/network mounts)
            mount_roots: List[str] = []
            for mount_glob in (
                '/run/media/*',
                '/run/media/*/*',
                '/media/*',
                '/media/*/*',
                '/mnt/*',
            ):
                for m in glob.glob(mount_glob):
                    if os.path.isdir(m):
                        mount_roots.append(m)

            for mroot in mount_roots:
                for rel in ('steamapps', 'SteamLibrary/steamapps', 'Steam/steamapps'):
                    candidate = os.path.join(mroot, rel)
                    if os.path.isdir(candidate):
                        candidate_steamapps.append(candidate)

            # 3. Also seed any library roots reported live by SteamClient
            for root in self._steam_folder_labels.keys():
                sp = os.path.join(root, 'steamapps')
                if os.path.isdir(sp):
                    candidate_steamapps.append(sp)
            for roots in self._steam_active_apps.values():
                for root in roots:
                    sp = os.path.join(root, 'steamapps')
                    if os.path.isdir(sp):
                        candidate_steamapps.append(sp)

        # 5. Check libraryfolders.vdf (both config/ and steamapps/) in all found candidates
        vdf_labels: Dict[str, str] = {}
        vdf_files = self._find_vdf_files(candidate_steamapps)
        for vf in vdf_files:
            parsed = parse_library_folders_vdf_full(vf)
            for root, lbl in parsed['labels'].items():
                if root not in vdf_labels and lbl:
                    vdf_labels[root] = lbl
            for root in parsed['paths']:
                discovered_sa = os.path.join(root, 'steamapps')
                if os.path.isdir(discovered_sa):
                    candidate_steamapps.append(discovered_sa)

        # Deduplicate candidates using canonical paths
        unique_libraries: List[Dict[str, str]] = []
        seen_real_steamapps: Set[str] = set()

        for sa in candidate_steamapps:
            try:
                real_sa = os.path.realpath(sa)
                if real_sa in seen_real_steamapps:
                    continue
                seen_real_steamapps.add(real_sa)

                common_dir = os.path.join(real_sa, 'common')
                lib_root = os.path.dirname(real_sa)
                storage_type = get_storage_type(real_sa)
                preferred_label = self._steam_folder_labels.get(lib_root, '') or vdf_labels.get(lib_root, '')
                drive_label = get_drive_label(lib_root, storage_type, preferred_label)

                unique_libraries.append({
                    'library_root': lib_root,
                    'steamapps_dir': real_sa,
                    'common_dir': common_dir,
                    'storage_type': storage_type,
                    'drive_label': drive_label,
                })
            except Exception as e:
                print(f"Error processing library path {sa}: {e}")

        return unique_libraries

    def get_installed_games_by_library(self, libraries: List[Dict[str, str]]) -> Dict[str, Any]:
        """
        Scan each library individually and map actively installed games per library.
        Resolves duplicate/stale appmanifest_*.acf files across multiple drives using
        libraryfolders.vdf app ownership, StateFlags, folder existence, and timestamps.
        Also builds a global catalog to detect if an orphan is installed on a DIFFERENT drive.
        """
        vdf_meta = self._collect_vdf_metadata(libraries)
        vdf_library_by_app: Dict[str, Set[str]] = vdf_meta['library_by_app']

        apps: List[Dict[str, Any]] = []
        library_maps: Dict[str, Dict[str, Any]] = {}
        global_apps_by_name: Dict[str, Dict[str, Any]] = {}

        for lib in libraries:
            library_maps[lib['library_root']] = {
                'installed_dirs': set(),
                'installed_dirs_lower': {},
                'stale_manifests_by_dir': {},
            }

        # Pass 1: Collect all manifest candidates grouped by appid
        candidates_by_appid: Dict[str, List[Dict[str, Any]]] = {}

        for lib in libraries:
            sa_dir = lib['steamapps_dir']
            lib_root = lib['library_root']
            common_dir = lib['common_dir']
            manifest_pattern = os.path.join(sa_dir, 'appmanifest_*.acf')
            manifest_files = glob.glob(manifest_pattern)

            for mf in manifest_files:
                data = parse_acf(mf)
                appid = data.get('appid', '').strip()
                name = data.get('name', '').strip()
                installdir = data.get('installdir', '').strip().strip('/\\')
                size_str = data.get('sizeondisk', '0')
                size_on_disk = int(size_str) if size_str.isdigit() else 0
                state_flags = data.get('stateflags', '').strip()
                state_flags_int = int(state_flags) if state_flags.isdigit() else None
                last_updated_str = data.get('lastupdated', '0')
                last_updated = int(last_updated_str) if last_updated_str.isdigit() else 0
                last_played_str = data.get('lastplayed', '0')
                last_played = int(last_played_str) if last_played_str.isdigit() else 0

                if not appid or not installdir:
                    continue

                try:
                    manifest_mtime = os.path.getmtime(mf)
                except Exception:
                    manifest_mtime = 0.0

                folder_exists = os.path.isdir(os.path.join(common_dir, installdir))

                game_info = {
                    'appid': appid,
                    'name': name or installdir,
                    'installdir': installdir,
                    'size_bytes': size_on_disk,
                    'size_formatted': format_size(size_on_disk),
                    'state_flags': state_flags,
                    'state_flags_int': state_flags_int,
                    'last_updated': last_updated,
                    'last_played': last_played,
                    'manifest_mtime': manifest_mtime,
                    'folder_exists': folder_exists,
                    'common_dir': common_dir,
                    'library_root': lib_root,
                    'manifest_path': mf,
                    'storage_type': lib['storage_type'],
                    'drive_label': lib.get('drive_label', lib['storage_type']),
                }

                candidates_by_appid.setdefault(appid, []).append(game_info)

        # Pass 2: Resolve active vs stale/duplicate manifests per appid
        for appid, candidates in candidates_by_appid.items():
            # Any manifest explicitly marked Invalid (0) or Uninstalled (1) is stale
            active_candidates: List[Dict[str, Any]] = []
            stale_candidates: List[Dict[str, Any]] = []

            for cand in candidates:
                if cand['state_flags_int'] in (0, 1):
                    stale_candidates.append(cand)
                else:
                    active_candidates.append(cand)

            vdf_owners = vdf_library_by_app.get(appid, set())

            winner: Optional[Dict[str, Any]] = None
            if len(active_candidates) == 1:
                winner = active_candidates[0]
            elif len(active_candidates) > 1:
                # Duplicate appid across multiple drives! Steam only keeps one active install.
                # Measure actual on-disk folder sizes so a full installation always beats
                # leftover residue even if the old drive has a stale manifest or older LastPlayed.
                for c in active_candidates:
                    c_path = os.path.join(c['common_dir'], c['installdir'])
                    if os.path.isdir(c_path):
                        c['actual_size_bytes'] = get_directory_stats(c_path)['size_bytes']
                    else:
                        c['actual_size_bytes'] = 0

                max_actual_size = max((c['actual_size_bytes'] for c in active_candidates), default=0)
                steam_owners = self._steam_active_apps.get(appid, set())
                steam_matching = [c for c in active_candidates if c['library_root'] in steam_owners]
                steam_is_unique = (len(steam_matching) == 1)
                vdf_matching = [c for c in active_candidates if c['library_root'] in vdf_owners]
                vdf_is_unique = (len(vdf_matching) == 1)
                downloading_mask = 256 | 512 | 1024 | 524288 | 1048576 | 2097152

                def _candidate_rank(c: Dict[str, Any]) -> Tuple[int, int, int, int, float, int, int, int, int]:
                    # 0. Highest authority: live SteamClient.InstallFolder.GetInstallFolders() ownership
                    in_steam_unique = 1 if (steam_is_unique and c['library_root'] in steam_owners) else 0
                    is_downloading = (
                        c['state_flags_int'] is not None
                        and bool(c['state_flags_int'] & downloading_mask)
                    )
                    has_substantial_files = 1 if (
                        is_downloading
                        or (max_actual_size > 0 and c['actual_size_bytes'] >= max_actual_size * 0.5)
                    ) else 0
                    in_vdf_unique = 1 if (vdf_is_unique and c['library_root'] in vdf_owners) else 0
                    fully_installed = 1 if (c['state_flags_int'] is not None and (c['state_flags_int'] & 4)) else 0
                    return (
                        in_steam_unique,
                        has_substantial_files,
                        in_vdf_unique,
                        c['last_updated'],
                        c['manifest_mtime'],
                        c['last_played'],
                        fully_installed,
                        c['actual_size_bytes'],
                        c['size_bytes'],
                    )

                ranked = sorted(active_candidates, key=_candidate_rank, reverse=True)
                winner = ranked[0]
                stale_candidates.extend(ranked[1:])

            if winner is not None:
                w_root = winner['library_root']
                apps.append(winner)
                library_maps[w_root]['installed_dirs'].add(winner['installdir'])
                library_maps[w_root]['installed_dirs_lower'][winner['installdir'].lower()] = winner
                global_apps_by_name[winner['installdir'].lower()] = winner

            for stale in stale_candidates:
                s_root = stale['library_root']
                library_maps[s_root]['stale_manifests_by_dir'].setdefault(
                    stale['installdir'].lower(), []
                ).append(stale)

        return {
            'apps': apps,
            'library_maps': library_maps,
            'global_apps_by_name': global_apps_by_name,
        }

    def scan(
        self,
        steam_active_apps: Optional[Dict[str, Any]] = None,
        steam_folder_labels: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Perform a full scan across all discovered Steam libraries.
        Accurately identifies orphaned folders per-library, AND detects whether
        the game is installed on a DIFFERENT drive (e.g. moved between Internal & SD).
        When steam_active_apps is supplied from SteamClient.InstallFolder.GetInstallFolders(),
        it is used as the authoritative source of truth for which drive holds the active install.
        """
        if steam_active_apps is not None:
            self._steam_active_apps = self._normalize_steam_active_apps(steam_active_apps)
        if steam_folder_labels is not None:
            self._steam_folder_labels = self._normalize_steam_folder_labels(steam_folder_labels)

        libraries = self.discover_libraries()
        installed_data = self.get_installed_games_by_library(libraries)

        apps = installed_data['apps']
        library_maps = installed_data['library_maps']
        global_apps_by_name = installed_data['global_apps_by_name']

        orphaned_folders: List[Dict[str, Any]] = []
        total_orphaned_bytes = 0

        for lib in libraries:
            common_dir = lib['common_dir']
            lib_root = lib['library_root']
            if not os.path.isdir(common_dir):
                continue

            lib_data = library_maps.get(
                lib_root,
                {'installed_dirs': set(), 'installed_dirs_lower': {}, 'stale_manifests_by_dir': {}},
            )
            lib_installed_dirs = lib_data['installed_dirs']
            lib_installed_dirs_lower = lib_data['installed_dirs_lower']
            lib_stale_manifests = lib_data.get('stale_manifests_by_dir', {})

            try:
                entries = sorted(os.listdir(common_dir))
            except Exception as e:
                print(f"Could not list directory {common_dir}: {e}")
                continue

            for entry in entries:
                # 1. Skip hidden files/directories (.DS_Store, .tmp, etc.)
                if entry.startswith('.'):
                    continue

                # 2. Skip Steam Controller Configs on all drives
                if is_ignored_folder(entry):
                    continue

                entry_path = os.path.join(common_dir, entry)

                if not os.path.isdir(entry_path):
                    continue

                # Check if it corresponds to an active installed game IN THIS LIBRARY
                is_installed_here = (entry in lib_installed_dirs) or (entry.lower() in lib_installed_dirs_lower)

                if not is_installed_here:
                    stats = get_directory_stats(entry_path)
                    total_orphaned_bytes += stats['size_bytes']

                    # Check if the game is installed on a DIFFERENT drive
                    other_game = global_apps_by_name.get(entry.lower())
                    installed_on_other_drive = False
                    other_drive_info = None

                    if other_game and other_game['library_root'] != lib_root:
                        installed_on_other_drive = True
                        other_drive_info = {
                            'name': other_game['name'],
                            'storage_type': other_game['storage_type'],
                            'drive_label': other_game.get('drive_label', other_game['storage_type']),
                            'size_formatted': other_game['size_formatted'],
                            'library_root': other_game['library_root'],
                        }

                    stale_for_entry = lib_stale_manifests.get(entry.lower(), [])
                    stale_manifest_paths = [s['manifest_path'] for s in stale_for_entry]

                    orphaned_folders.append({
                        'name': entry,
                        'path': entry_path,
                        'library_root': lib_root,
                        'common_dir': common_dir,
                        'storage_type': lib['storage_type'],
                        'drive_label': lib.get('drive_label', lib['storage_type']),
                        'size_bytes': stats['size_bytes'],
                        'size_formatted': stats['size_formatted'],
                        'file_count': stats['file_count'],
                        'latest_mtime': stats['latest_mtime'],
                        'modified_formatted': stats['modified_formatted'],
                        'sample_files': stats['sample_files'],
                        'installed_on_other_drive': installed_on_other_drive,
                        'other_drive_info': other_drive_info,
                        'stale_manifest_paths': stale_manifest_paths,
                    })

        # Sort orphans by size descending (largest first)
        orphaned_folders.sort(key=lambda x: x['size_bytes'], reverse=True)

        return {
            'success': True,
            'orphans': orphaned_folders,
            'total_orphan_count': len(orphaned_folders),
            'total_orphaned_bytes': total_orphaned_bytes,
            'total_orphaned_formatted': format_size(total_orphaned_bytes),
            'installed_game_count': len(apps),
            'installed_games': [
                {
                    'appid': a['appid'],
                    'name': a['name'],
                    'installdir': a['installdir'],
                    'storage_type': a['storage_type'],
                    'drive_label': a.get('drive_label', a['storage_type']),
                    'library_root': a['library_root'],
                    'size_formatted': a['size_formatted'],
                }
                for a in sorted(apps, key=lambda x: x['name'].lower())
            ],
            'libraries': [
                {
                    'library_root': l['library_root'],
                    'common_dir': l['common_dir'],
                    'storage_type': l['storage_type'],
                    'drive_label': l.get('drive_label', l['storage_type']),
                    'exists': os.path.isdir(l['common_dir']),
                }
                for l in libraries
            ],
            'timestamp': time.time(),
            'timestamp_formatted': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime()),
        }

    def delete_orphan(self, target_path: str) -> Dict[str, Any]:
        """
        Safely delete an orphaned folder.
        Includes extensive security and validity checks before deletion.
        """
        try:
            norm_target = os.path.realpath(target_path)

            if not os.path.exists(norm_target):
                return {'success': False, 'error': f'Path does not exist: {target_path}'}

            if not os.path.isdir(norm_target):
                return {'success': False, 'error': f'Target is not a directory: {target_path}'}

            folder_name = os.path.basename(norm_target)

            # Never allow deleting ignored folders like Steam Controller Configs
            if is_ignored_folder(folder_name):
                return {'success': False, 'error': f'Cannot delete protected folder: {folder_name}'}

            # Discover current libraries to verify target is strictly inside a recognized steamapps/common folder
            libraries = self.discover_libraries()
            target_lib = None
            for lib in libraries:
                norm_common = os.path.realpath(lib['common_dir'])
                # Must be a direct child or subdirectory within common/
                if norm_target.startswith(norm_common + os.sep) and norm_target != norm_common:
                    target_lib = lib
                    break

            if not target_lib:
                return {
                    'success': False,
                    'error': 'Security rejection: Folder is not inside a recognized Steam common directory!'
                }

            # Guard against deleting system paths or root
            if norm_target in ['/', '/home', '/home/deck', '/run', '/run/media']:
                return {'success': False, 'error': 'Refusing to delete critical system directory.'}

            # Re-verify that this folder is NOT currently an installed game in THIS library!
            installed_data = self.get_installed_games_by_library(libraries)
            target_lib_data = installed_data['library_maps'].get(target_lib['library_root'], {})
            target_lib_dirs = target_lib_data.get('installed_dirs', set())
            target_lib_dirs_lower = target_lib_data.get('installed_dirs_lower', {})

            if folder_name in target_lib_dirs or folder_name.lower() in target_lib_dirs_lower:
                return {
                    'success': False,
                    'error': f'Aborted: \'{folder_name}\' is currently registered to an active installed game in this library!'
                }

            # Get size before deletion
            stats = get_directory_stats(norm_target)
            freed_bytes = stats['size_bytes']
            freed_formatted = stats['size_formatted']

            # Perform deletion
            shutil.rmtree(norm_target)

            # Also clean up any stale/duplicate appmanifest_*.acf in this library for this folder
            removed_manifests: List[str] = []
            norm_steamapps = os.path.realpath(target_lib['steamapps_dir'])
            stale_entries = target_lib_data.get('stale_manifests_by_dir', {}).get(folder_name.lower(), [])
            for stale in stale_entries:
                mf_path = stale.get('manifest_path', '')
                if not mf_path:
                    continue
                try:
                    real_mf = os.path.realpath(mf_path)
                    mf_base = os.path.basename(real_mf)
                    if (
                        os.path.dirname(real_mf) == norm_steamapps
                        and mf_base.startswith('appmanifest_')
                        and mf_base.endswith('.acf')
                        and os.path.isfile(real_mf)
                    ):
                        os.remove(real_mf)
                        removed_manifests.append(real_mf)
                except Exception as e:
                    print(f"Warning: could not remove stale manifest {mf_path}: {e}")

            return {
                'success': True,
                'message': f'Successfully deleted {folder_name}',
                'freed_bytes': freed_bytes,
                'freed_formatted': freed_formatted,
                'deleted_path': target_path,
                'removed_manifests': removed_manifests,
            }
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def delete_orphans(self, target_paths: List[str]) -> Dict[str, Any]:
        """
        Safely delete multiple orphaned folders in batch.
        """
        deleted_paths = []
        failed = []
        total_freed_bytes = 0

        for path in target_paths:
            res = self.delete_orphan(path)
            if res.get('success'):
                deleted_paths.append(path)
                total_freed_bytes += res.get('freed_bytes', 0)
            else:
                failed.append({'path': path, 'error': res.get('error', 'Unknown error')})

        return {
            'success': len(failed) == 0,
            'deleted_count': len(deleted_paths),
            'total_freed_bytes': total_freed_bytes,
            'total_freed_formatted': format_size(total_freed_bytes),
            'deleted_paths': deleted_paths,
            'failed': failed,
        }
