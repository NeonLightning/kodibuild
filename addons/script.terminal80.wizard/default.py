"""Install the Terminal 80 build through Kodi's Program add-ons menu."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import copy
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import stat
import shlex
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

TITLE = "Terminal 80 Build Wizard"
SKIN = "skin.terminal80"
WIZARD_ID = "script.terminal80.wizard"
HERE = Path(xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo("path")))
RESOURCES = HERE / "resources"


def stop_first_run_services():
    was_enabled = {}
    current = installed()
    for addon_id in ("plugin.video.jellycon", "plugin.video.jellyfin"):
        if current.get(addon_id, {}).get("enabled"):
            try:
                rpc("Addons.SetAddonEnabled", addonid=addon_id, enabled=False)
                was_enabled[addon_id] = True
            except RuntimeError as error:
                xbmc.log(f"{TITLE}: Could not pause {addon_id}: {error}", xbmc.LOGDEBUG)
        xbmc.executebuiltin(f"StopScript({addon_id})")
    xbmc.sleep(350)
    xbmc.executebuiltin("Dialog.Close(all,true)")
    return was_enabled


def restore_first_run_services(was_enabled):
    for addon_id in was_enabled:
        try:
            rpc("Addons.SetAddonEnabled", addonid=addon_id, enabled=True)
        except RuntimeError as error:
            xbmc.log(f"{TITLE}: Could not restore {addon_id}: {error}", xbmc.LOGDEBUG)


WIPE_OPTIONS = [
    ("addons", "Installed add-ons (keeps wizard and build repositories)"),
    ("addon_data", "Add-on settings/data (including sign-ins and caches)"),
    ("kodi_settings", "Kodi settings/personal data (sources, favorites, profiles, keymaps, playlists)"),
]


def select_wipe_options(dialog):
    # Kodi's native multi-select renders independent checkboxes and handles
    # remote-control focus/navigation using the active skin and resolution.
    selected = dialog.multiselect(
        "Choose what to wipe",
        [label for _key, label in WIPE_OPTIONS],
        preselect=list(range(len(WIPE_OPTIONS))),
    )
    if selected is None:
        return None
    chosen = set(selected)
    return {key: index in chosen
            for index, (key, _label) in enumerate(WIPE_OPTIONS)}


def rpc(method, **params):
    response = json.loads(xbmc.executeJSONRPC(json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
    })))
    if "error" in response:
        raise RuntimeError(f"{method}: {response['error'].get('message', 'Kodi error')}")
    return response["result"]


def installed():
    result = rpc("Addons.GetAddons", installed=True, enabled="all",
                 properties=["version", "enabled", "path"])
    return {addon["addonid"]: addon for addon in result.get("addons", [])}


def version_key(version):
    return tuple((0, int(part)) if part.isdigit() else (1, part)
                 for part in re.findall(r"\d+|[^\d]+", version or ""))


def addon_directory_version(addon_dir, addon_id):
    manifest = addon_dir / addon_id / "addon.xml"
    if not manifest.is_file():
        return ""
    try:
        return ET.parse(manifest).getroot().get("version", "")
    except ET.ParseError:
        return ""


def kodi_platform():
    # Check Android first: some Android Kodi builds also identify as Linux.
    for name in ("Android", "Linux", "Windows", "OSX", "iOS", "ATV2",
                 "FreeBSD", "WebOS", "UWP", "Xbox"):
        if xbmc.getCondVisibility("System.Platform." + name):
            return name.lower()
    return "unknown"


def filter_packages_for_platform(lock, platform):
    selected = []
    disabled = set()
    for package in lock:
        platforms = package.get("platforms")
        if platforms and platform not in platforms:
            disabled.add(package["id"])
        else:
            selected.append(package)
    return selected, disabled


def strip_unavailable_actions(data, filename, unavailable):
    ids = tuple(unavailable)
    if filename.endswith(".properties"):
        try:
            entries = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            entries = None
        if isinstance(entries, list):
            cleaned = [
                entry for entry in entries
                if isinstance(entry, list) and len(entry) >= 4
                and not any(
                    addon_id in json.dumps(entry, ensure_ascii=False)
                    for addon_id in ids
                )
            ]
            if len(cleaned) != len(entries):
                xbmc.log(
                    f"{TITLE}: Removed {len(entries) - len(cleaned)} malformed or unavailable "
                    "Skin Shortcuts property entries",
                    xbmc.LOGINFO,
                )
            return (json.dumps(cleaned, ensure_ascii=False, indent=4) + "\n").encode("utf-8")
        if not unavailable or not any(addon_id.encode("utf-8") in data for addon_id in unavailable):
            return data
        lines = data.decode("utf-8", errors="replace").splitlines()
        lines = [line for line in lines if not any(addon_id in line for addon_id in ids)]
        return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8") or None
    if not unavailable or not any(addon_id.encode("utf-8") in data for addon_id in unavailable):
        return data
    if filename.endswith(".xml"):
        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            return None if any(addon_id.encode("utf-8") in data for addon_id in ids) else data
        parents = {child: parent for parent in root.iter() for child in list(parent)}
        for node in list(root.iter()):
            if node.tag.lower() not in ("shortcut", "setting", "property"):
                continue
            contents = ET.tostring(node, encoding="unicode")
            if any(addon_id in contents for addon_id in ids):
                parent = parents.get(node)
                if parent is not None:
                    parent.remove(node)
        cleaned = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        if any(addon_id.encode("utf-8") in cleaned for addon_id in ids):
            return None
        if root.tag == "shortcuts" and not list(root):
            return None
        return cleaned
    return None if any(addon_id.encode("utf-8") in data for addon_id in ids) else data


def missing_external_programs(platform, profile):
    if platform != "linux":
        return []
    missing = []
    for command in ("ani-cli", "bash", "curl"):
        if not shutil.which(command):
            missing.append(("AniCli Couch", command))
    if not vacuumtube_available(profile):
        missing.append(("VacuumTube Launcher", "the VacuumTube desktop application"))
    return missing


def vacuumtube_available(profile):
    if shutil.which("startvacuumtube") or shutil.which("vacuumtube"):
        return True
    flatpak = shutil.which("flatpak")
    if flatpak:
        try:
            result = subprocess.run(
                [flatpak, "info", "rocks.shy.VacuumTube"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=8, check=False,
            )
            if result.returncode == 0:
                return True
        except (OSError, subprocess.TimeoutExpired):
            pass
    home = Path.home()
    for directory in (home / "Applications", home / ".local" / "bin"):
        for pattern in ("VacuumTube*.AppImage", "VacuumTube*.appimage"):
            if any(path.is_file() and os.access(path, os.X_OK) for path in directory.glob(pattern)):
                return True
    settings = profile / "script.program.vacuumtube.launcher" / "settings.xml"
    try:
        settings_root = ET.parse(settings).getroot()
        configured = next(
            (node.text or "").strip()
            for node in settings_root.iter()
            if node.get("id") == "command"
        )
        command = shlex.split(configured)
        if command and (shutil.which(command[0]) or
                        (os.path.isfile(command[0]) and os.access(command[0], os.X_OK))):
            return True
    except (OSError, ET.ParseError, ValueError, StopIteration):
        pass
    return False


def stage_package(package, work):
    addon_id = package["id"]
    folder = package["folder"]
    archive_path = work / (addon_id + ".zip")
    if (not re.fullmatch(r"[a-zA-Z0-9_.-]+", addon_id)
            or not re.fullmatch(r"[a-zA-Z0-9_.-]+", folder)
            or folder in {".", ".."} or urlsplit(package["url"]).scheme != "https"):
        raise ValueError(f"Invalid package entry: {addon_id}")
    request = Request(package["url"], headers={"User-Agent": "Terminal80-Kodi-Wizard/1"})
    digest = hashlib.sha256()
    with urlopen(request, timeout=25) as response, archive_path.open("wb") as destination:
        if urlsplit(response.geturl()).scheme != "https":
            raise ValueError(f"Insecure download redirect for {addon_id}")
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            destination.write(chunk)
    expected_sha256 = package.get("sha256")
    if expected_sha256 and digest.hexdigest() != expected_sha256:
        raise ValueError(f"Downloaded package checksum changed for {addon_id}")
    target = work / addon_id
    target.mkdir()
    with ZipFile(archive_path) as archive:
        manifest = ET.fromstring(archive.read(folder + "/addon.xml").lstrip())
        if (manifest.get("id"), manifest.get("version")) != (addon_id, package["version"]):
            raise ValueError(f"Unexpected manifest for {addon_id}")
        for entry in archive.infolist():
            path = PurePosixPath(entry.filename)
            mode = entry.external_attr >> 16
            if (not path.parts or path.parts[0] != folder or ".." in path.parts
                    or chr(92) in entry.filename or stat.S_ISLNK(mode)):
                raise ValueError(f"Unexpected package path for {addon_id}")
            if len(path.parts) == 1 and not entry.is_dir():
                raise ValueError(f"Invalid top-level entry for {addon_id}")
            output = target.joinpath(*path.parts[1:])
            if entry.is_dir():
                output.mkdir(parents=True, exist_ok=True)
            else:
                output.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, output.open("xb") as destination:
                    shutil.copyfileobj(source, destination)
                if mode & 0o111:
                    output.chmod(output.stat().st_mode | 0o111)
    archive_path.unlink()
    return target


def prepare_preferences(profile, unavailable, selected):
    resources = RESOURCES / "preferences"
    selected = set(selected) | {"script.skinshortcuts"}
    staged = []
    for source in sorted(resources.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(resources)
        if not relative.parts or relative.parts[0] not in selected:
            continue
        target = profile / relative
        content = strip_unavailable_actions(source.read_bytes(), source.name, unavailable)
        if content is None:
            staged.append((relative, target, None))
            continue
        staged.append((relative, target, content))
    return staged

def remove_path(path):
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def register_installed_addons(addon_ids, enabled=True):
    database_dir = Path(xbmcvfs.translatePath("special://profile/Database"))
    databases = sorted(database_dir.glob("Addons*.db"))
    if not databases:
        raise RuntimeError("Kodi's add-on database is missing.")
    database = max(
        databases,
        key=lambda path: int(re.search(r"Addons(\d+)\.db$", path.name).group(1))
        if re.search(r"Addons(\d+)\.db$", path.name) else 0,
    )
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(str(database), timeout=15) as connection:
        for addon_id in addon_ids:
            connection.execute(
                "INSERT OR IGNORE INTO installed (addonID, enabled, installDate) VALUES (?, ?, ?)",
                (addon_id, int(enabled), timestamp),
            )
            connection.execute(
                "UPDATE installed SET enabled = ? WHERE addonID = ?",
                (int(enabled), addon_id),
            )


def reset_profile(profile, addon_dir, repositories, wipe, progress):
    user_data = profile.parent
    progress.update(3, "Resetting selected Kodi profile data")

    settings_file = user_data / "guisettings.xml"
    if wipe["kodi_settings"] and settings_file.is_file():
        try:
            settings_root = ET.parse(settings_file).getroot()
            setting_ids = {node.get("id") for node in settings_root.iter("setting") if node.get("id")}
        except ET.ParseError:
            setting_ids = set()
        for setting_id in sorted(setting_ids):
            try:
                rpc("Settings.ResetSettingValue", setting=setting_id)
            except RuntimeError as error:
                xbmc.log(f"{TITLE}: Could not reset Kodi setting {setting_id}: {error}", xbmc.LOGDEBUG)

    keep_addons = {WIZARD_ID, "repository.xbmc.org"} | {item["id"] for item in repositories}
    if wipe["addons"]:
        for addon_id in installed():
            if addon_id in keep_addons:
                continue
            try:
                rpc("Addons.SetAddonEnabled", addonid=addon_id, enabled=False)
            except RuntimeError as error:
                xbmc.log(f"{TITLE}: Could not stop {addon_id} before cleanup: {error}", xbmc.LOGDEBUG)
        for addon_path in list(addon_dir.iterdir()):
            if addon_path.name not in keep_addons:
                remove_path(addon_path)

    if wipe["addon_data"] and profile.is_dir():
        for addon_path in list(profile.iterdir()):
            if addon_path.name != WIZARD_ID:
                remove_path(addon_path)

    if wipe["kodi_settings"]:
        # Keep the active SQLite directory intact while Kodi is running. Reset
        # GUI settings through JSON-RPC and remove the selected user-level files.
        files = ("sources.xml", "mediasources.xml", "passwords.xml",
                 "advancedsettings.xml", "favourites.xml", "RssFeeds.xml")
        folders = ("keymaps", "playlists", "profiles", "peripheral_data")
        for name in files + folders:
            remove_path(user_data / name)
    profile.mkdir(parents=True, exist_ok=True)
    xbmc.executebuiltin("UpdateLocalAddons", True)


def merge_settings(existing_bytes, incoming_bytes):
    existing_root = ET.fromstring(existing_bytes)
    incoming_root = ET.fromstring(incoming_bytes)
    parents = {child: parent for parent in existing_root.iter() for child in list(parent)}
    existing = {
        node.get("id"): node for node in existing_root.iter("setting")
        if node.get("id")
    }
    for incoming in incoming_root.iter("setting"):
        setting_id = incoming.get("id")
        if not setting_id:
            continue
        previous = existing.get(setting_id)
        replacement = copy.deepcopy(incoming)
        if previous is None:
            existing_root.append(replacement)
        else:
            parent = parents.get(previous)
            if parent is None:
                continue
            position = list(parent).index(previous)
            parent.remove(previous)
            parent.insert(position, replacement)
            parents[replacement] = parent
        existing[setting_id] = replacement
    ET.indent(existing_root, space="  ")
    return ET.tostring(existing_root, encoding="utf-8", xml_declaration=True)


def apply_preferences(staged, profile, wipe_addon_data):
    managed_roots = sorted({item[0].parts[0] for item in staged})
    if wipe_addon_data:
        for root in managed_roots:
            remove_path(profile / root)
    applied = 0
    for _, target, replacement in staged:
        if replacement is None:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        content = replacement
        if target.name == "settings.xml" and target.is_file() and not wipe_addon_data:
            try:
                content = merge_settings(target.read_bytes(), replacement)
            except ET.ParseError as error:
                xbmc.log(
                    f"{TITLE}: Could not merge {target}; replacing malformed settings: {error}",
                    xbmc.LOGWARNING,
                )
        temporary = target.with_name(target.name + ".terminal80-tmp")
        temporary.write_bytes(content)
        os.replace(temporary, target)
        applied += 1
    xbmc.log(f"{TITLE}: Applied {applied} host preference and Home-menu files", xbmc.LOGINFO)
    return applied

def enable_packages(lock, monitor, keep_disabled=(), refresh=True):
    expected = {item["id"] for item in lock}
    keep_disabled = set(keep_disabled)
    if refresh:
        xbmc.executebuiltin("UpdateLocalAddons", True)
    for _ in range(60):
        found = installed()
        outdated = [
            f"{item['id']} ({found[item['id']]['version']} < {item['version']})"
            for item in lock
            if item["id"] in found
            and version_key(found[item["id"]].get("version", "")) < version_key(item.get("version", ""))
        ]
        if expected <= found.keys() and not outdated:
            break
        if monitor.waitForAbort(0.5):
            raise InterruptedError("Kodi is shutting down")
    else:
        missing = sorted(expected - found.keys())
        if missing:
            raise RuntimeError("Kodi did not discover: " + ", ".join(missing))
        raise RuntimeError("Kodi did not load updated packages: " + ", ".join(outdated))
    for addon_id in sorted(expected & keep_disabled):
        if found[addon_id]["enabled"]:
            try:
                rpc("Addons.SetAddonEnabled", addonid=addon_id, enabled=False)
            except RuntimeError as error:
                xbmc.log(f"{TITLE}: Could not keep {addon_id} disabled: {error}", xbmc.LOGDEBUG)
    pending = [
        aid for aid in sorted(expected)
        if aid not in keep_disabled and not found[aid]["enabled"]
    ]
    while pending:
        for aid in pending:
            try:
                rpc("Addons.SetAddonEnabled", addonid=aid, enabled=True)
            except RuntimeError:
                pass
        enabled = installed()
        retry = [aid for aid in pending if not enabled.get(aid, {}).get("enabled")]
        if retry == pending:
            raise RuntimeError("Kodi could not enable: " + ", ".join(retry))
        pending = retry


def available_addons(requested):
    result = rpc("Addons.GetAddons", installed=False, properties=["version", "path"])
    available = {}
    for addon in result.get("addons", []):
        addon_id = addon["addonid"]
        current = available.get(addon_id)
        if current is None or version_key(addon.get("version", "")) > version_key(current.get("version", "")):
            available[addon_id] = addon

    # Kodi can expose only one of several same-ID repository entries through
    # JSON-RPC. Read its active repository index database read-only so the
    # selected build can use the newer version from its configured origin.
    database_dir = Path(xbmcvfs.translatePath("special://profile/Database"))
    database = next(iter(sorted(database_dir.glob("Addons*.db"))), None)
    if database and requested:
        try:
            uri = "file:" + str(database) + "?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=3) as connection:
                rows = connection.execute(
                    "SELECT a.addonID, a.version, a.metadata, r.addonID "
                    "FROM addons AS a "
                    "JOIN addonlinkrepo AS link ON link.idAddon = a.id "
                    "JOIN repo AS r ON r.id = link.idRepo"
                ).fetchall()
            origins = {item["id"]: item.get("origin") for item in requested}
            for addon_id, version, metadata, origin in rows:
                if origins.get(addon_id) and origins[addon_id] != origin:
                    continue
                try:
                    path = json.loads(metadata or "{}").get("path", "")
                except (TypeError, ValueError):
                    path = ""
                try:
                    dependency_data = json.loads(metadata or "{}")
                except (TypeError, ValueError):
                    dependency_data = {}
                candidate = {
                    "addonid": addon_id,
                    "version": version,
                    "path": path,
                    "dependencies": dependency_data.get("dependencies", []),
                    "origin": origin,
                }
                current = available.get(addon_id)
                pinned_origin = origins.get(addon_id)
                # For locked add-ons, the selected repository is authoritative,
                # even if JSON-RPC reported a newer copy from another feed.
                if pinned_origin and origin == pinned_origin:
                    if (current is None or current.get("origin") != pinned_origin
                            or version_key(version) >= version_key(current.get("version", ""))):
                        available[addon_id] = candidate
                elif not pinned_origin:
                    if (current is None or not current.get("_catalog_database")
                            or version_key(version) >= version_key(current.get("version", ""))):
                        candidate["_catalog_database"] = True
                        available[addon_id] = candidate
        except (OSError, sqlite3.Error) as error:
            xbmc.log(f"{TITLE}: Could not read Kodi's repository catalog database: {error}", xbmc.LOGDEBUG)
    return available


def dependency_order(requested, catalog, present):
    packages = {item["id"]: item for item in requested}
    ordered = []
    visiting = set()
    visited = set()

    def visit(addon_id):
        if addon_id in visited or addon_id in visiting:
            return
        current = present.get(addon_id, {}).get("version", "")
        required = packages.get(addon_id)
        if present.get(addon_id, {}).get("enabled") and (
                required is None
                or version_key(current) >= version_key(required.get("version", ""))):
            visited.add(addon_id)
            return
        visiting.add(addon_id)
        metadata = catalog.get(addon_id, {})
        for dependency in metadata.get("dependencies", []):
            if dependency.get("optional"):
                continue
            dependency_id = dependency.get("addonId", dependency.get("addonid", ""))
            if not dependency_id or dependency_id.startswith(("xbmc.", "kodi.")):
                continue
            installed_dependency = present.get(dependency_id, {})
            minimum = dependency.get("version", dependency.get("minversion", ""))
            if (installed_dependency.get("enabled") and
                    version_key(installed_dependency.get("version", "")) >= version_key(minimum)):
                continue
            if dependency_id not in packages:
                candidate = catalog.get(dependency_id)
                if not candidate or not candidate.get("version") or not candidate.get("path"):
                    raise RuntimeError(
                        f"Required dependency {dependency_id} for {addon_id} is unavailable. "
                        "Refresh the repositories and retry before wiping the profile."
                    )
                if version_key(candidate["version"]) < version_key(minimum):
                    raise RuntimeError(
                        f"Required dependency {dependency_id} for {addon_id} needs {minimum}; "
                        f"the repository lists {candidate['version']}."
                    )
                packages[dependency_id] = {
                    "id": dependency_id,
                    "version": candidate["version"],
                    "origin": candidate.get("origin", ""),
                    "dependency": True,
                }
            visit(dependency_id)
        visiting.remove(addon_id)
        visited.add(addon_id)
        if addon_id in packages:
            ordered.append(packages[addon_id])

    def priority(item):
        addon_id = item["id"]
        if addon_id.startswith(("script.module.", "resource.", "inputstream.")):
            return 0
        if addon_id in {"plugin.video.jellyfin", "plugin.video.jellycon"}:
            return 2
        if addon_id == SKIN:
            return 3
        return 1

    for package in sorted(requested, key=priority):
        visit(package["id"])
    return ordered

def wait_for_repository_catalog(requested, present, progress, monitor):
    expected = [
        item for item in requested
        if not present.get(item["id"], {}).get("enabled")
        or version_key(present[item["id"]].get("version", "")) < version_key(item["version"])
    ]
    if not expected:
        return {}
    deadline = time.monotonic() + 90
    last = {}
    while time.monotonic() < deadline:
        if monitor.abortRequested():
            raise InterruptedError("Kodi is shutting down.")
        last = available_addons(expected)
        ready = True
        for package in expected:
            addon = last.get(package["id"])
            if not addon or version_key(addon.get("version", "")) < version_key(package["version"]):
                ready = False
                break
            required_path = package.get("path_contains")
            if required_path and required_path not in addon.get("path", ""):
                ready = False
                break
        if ready:
            return last
        progress.update(40, "Waiting for Kodi to refresh add-on repositories...")
        if monitor.waitForAbort(3):
            raise InterruptedError("Kodi is shutting down.")
    stale = []
    for package in expected:
        addon = last.get(package["id"])
        if not addon:
            stale.append(f"{package['id']} is not listed by its repository")
        elif version_key(addon.get("version", "")) < version_key(package["version"]):
            stale.append(f"{package['id']} is at {addon.get('version')}, expected {package['version']}")
        elif package.get("path_contains") and package["path_contains"] not in addon.get("path", ""):
            stale.append(f"{package['id']} is still using the old package path")
    raise RuntimeError("Kodi's repository catalog is not ready: " + "; ".join(stale))


def install_splash():
    source = RESOURCES / "splash.png"
    if not source.is_file():
        raise RuntimeError("The Terminal 80 PCjr startup image is missing from the wizard package.")
    home = Path(xbmcvfs.translatePath("special://home"))
    target = home / "media" / "splash.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".terminal80-tmp")
    shutil.copyfile(source, temporary)
    os.replace(temporary, target)
    xbmc.log(f"{TITLE}: Installed the Terminal 80 PCjr startup splash", xbmc.LOGINFO)


def install(progress, wipe):
    platform = kodi_platform()
    all_packages = json.loads((RESOURCES / "addons-lock.json").read_text(encoding="utf-8"))
    lock, unavailable = filter_packages_for_platform(all_packages, platform)
    repositories = [item for item in lock if item["id"].startswith("repository.")]
    requested = [item for item in lock if not item["id"].startswith("repository.")]
    profile = Path(xbmcvfs.translatePath("special://profile/addon_data"))
    addon_dir = Path(xbmcvfs.translatePath("special://home/addons"))
    monitor = xbmc.Monitor()
    staged = prepare_preferences(profile, unavailable, {item["id"] for item in lock})
    present = installed()
    stale_repositories = [
        item for item in repositories
        if version_key(present.get(item["id"], {}).get("version", "")) < version_key(item["version"])
        and version_key(addon_directory_version(addon_dir, item["id"])) < version_key(item["version"])
    ]

    # Stage repositories serially to reduce transient memory use on Android TV.
    with TemporaryDirectory(prefix=".terminal80-", dir=addon_dir.parent) as temporary:
        work = Path(temporary)
        paths = []
        for count, package in enumerate(stale_repositories, 1):
            path = stage_package(package, work)
            paths.append(path)
            progress.update(
                int(count * 35 / max(1, len(stale_repositories))),
                f"Preparing repository {path.name}",
            )
            if progress.iscanceled() or monitor.abortRequested():
                raise InterruptedError("Installation cancelled before applying changes.")
        if progress.iscanceled() or monitor.abortRequested():
            raise InterruptedError("Installation cancelled before applying changes.")
        for path in paths:
            destination = addon_dir / path.name
            if destination.exists():
                remove_path(destination)
            path.rename(destination)
        register_installed_addons([path.name for path in paths])

    progress.update(35, "Installing and enabling build repositories first")
    enable_packages(repositories, monitor)
    xbmc.executebuiltin("UpdateAddonRepos")

    # Keep repositories live while packages are resolved and staged. The selected
    # profile wipe happens only after every required package has downloaded and
    # passed ZIP/addon.xml validation.
    all_present = installed()
    system_roots = tuple(
        Path(xbmcvfs.translatePath(root)).resolve()
        for root in ("special://xbmc/addons", "special://xbmcbinaddons")
    )
    system_present = {
        addon_id: details for addon_id, details in all_present.items()
        if details.get("path") and any(
            Path(details["path"]).resolve().is_relative_to(root) for root in system_roots
        )
    }
    present = {
        addon_id: details for addon_id, details in all_present.items()
        if (addon_dir / addon_id / "addon.xml").is_file()
    }
    catalog_present = system_present if wipe["addons"] else {**present, **system_present}
    catalog = wait_for_repository_catalog(requested, catalog_present, progress, monitor)
    requested = dependency_order(requested, catalog, catalog_present)

    staged_packages = []
    with TemporaryDirectory(prefix=".terminal80-build-", dir=addon_dir.parent) as temporary:
        work = Path(temporary)
        for count, package in enumerate(requested, 1):
            addon_id = package["id"]
            desired = package["version"]
            current = present.get(addon_id, {}).get("version", "")
            if (not wipe["addons"] and current
                    and present[addon_id].get("enabled")
                    and version_key(current) >= version_key(desired)
                    and (addon_dir / addon_id / "addon.xml").is_file()):
                continue
            origin = package.get("origin", "")
            if origin and origin != "repository.xbmc.org" and origin not in present:
                raise RuntimeError(f"Required repository is not installed: {origin}")
            available = catalog.get(addon_id, {})
            package_origin = available.get("origin", "")
            package_url = available.get("path", "")
            package_version = available.get("version", "")
            if version_key(package_version) < version_key(desired):
                raise RuntimeError(
                    f"{addon_id} catalog entry is {package_version or 'missing'}, expected at least {desired}."
                )
            if origin and package_origin and origin != package_origin:
                raise RuntimeError(
                    f"{addon_id} was resolved from {package_origin}; the build requires {origin}."
                )
            if package.get("path_contains") and package.get("path_contains") not in package_url:
                raise RuntimeError(f"{addon_id} is listed with an obsolete package URL.")
            if not package_url or urlsplit(package_url).scheme != "https":
                raise RuntimeError(f"{addon_id} has no secure package URL in its repository catalog.")

            progress.update(
                40 + int(count * 42 / max(1, len(requested))),
                f"Preparing {addon_id} {package_version} from {package_origin or origin}",
            )
            staged_dir = stage_package({
                "id": addon_id,
                "version": package_version,
                "url": package_url,
                "folder": addon_id,
                "sha256": "",
            }, work)
            staged_packages.append((addon_id, staged_dir))
            if progress.iscanceled() or monitor.abortRequested():
                raise InterruptedError("Installation cancelled while preparing add-ons.")

        if progress.iscanceled() or monitor.abortRequested():
            raise InterruptedError("Installation cancelled before applying the build.")

        reset_profile(profile, addon_dir, repositories, wipe, progress)
        for count, (addon_id, staged_dir) in enumerate(staged_packages, 1):
            current_details = installed().get(addon_id, {})
            if current_details.get("enabled"):
                try:
                    rpc("Addons.SetAddonEnabled", addonid=addon_id, enabled=False)
                except RuntimeError as error:
                    xbmc.log(f"{TITLE}: Could not stop {addon_id} before build restore: {error}", xbmc.LOGDEBUG)
                xbmc.executebuiltin(f"StopScript({addon_id})")
            destination = addon_dir / addon_id
            if destination.exists():
                remove_path(destination)
            staged_dir.rename(destination)
            progress.update(
                82 + int(count * 8 / max(1, len(staged_packages))),
                f"Restoring {addon_id}",
            )

        # 8nime's build restore marks bundled add-ons installed before Kodi exits;
        # Kodi then rescans their new addon.xml versions on the next launch.
        enabled_ids = {item["id"] for item in lock}
        enabled_ids.update(addon_id for addon_id, _ in staged_packages)
        register_installed_addons(sorted(enabled_ids), enabled=True)
        register_installed_addons(["plugin.video.jellycon"], enabled=False)

    progress.update(92, "Applying host settings and Home menu")
    apply_preferences(staged, profile, wipe["addon_data"])
    install_splash()
    activate_terminal_skin()
    pending_dir = profile / WIZARD_ID
    pending_dir.mkdir(parents=True, exist_ok=True)
    pending_file = pending_dir / "postinstall.json"
    ordered_ids = list(dict.fromkeys(
        [item["id"] for item in repositories + requested]
    ))
    ordered_ids = [addon_id for addon_id in ordered_ids if addon_id != "plugin.video.jellycon"]
    temporary = pending_file.with_suffix(".tmp")
    temporary.write_text(json.dumps({"enabled": ordered_ids}), encoding="utf-8")
    os.replace(temporary, pending_file)
    xbmc.executebuiltin("Dialog.Close(all,true)")
    xbmc.log(f"{TITLE}: Build files restored; Kodi will close for a clean add-on and skin scan", xbmc.LOGINFO)
    progress.update(100, "Build files restored; Kodi will close")
    return platform, unavailable


def activate_terminal_skin():
    user_data = Path(xbmcvfs.translatePath("special://profile"))
    settings_file = user_data / "guisettings.xml"
    if settings_file.is_file():
        try:
            root = ET.parse(settings_file).getroot()
        except ET.ParseError as error:
            raise RuntimeError(f"Kodi's guisettings.xml is invalid: {error}")
    else:
        root = ET.Element("settings", version="2")
    palette = (RESOURCES / "palette.txt").read_text(encoding="utf-8").strip()
    values = {"lookandfeel.skin": SKIN}
    if palette and palette != "SKINDEFAULT":
        values["lookandfeel.skincolors"] = palette
    for setting_id, value in values.items():
        node = next(
            (item for item in root.iter("setting") if item.get("id") == setting_id),
            None,
        )
        if node is None:
            node = ET.SubElement(root, "setting", {"id": setting_id})
        node.attrib.pop("default", None)
        node.text = value
    ET.indent(root, space="  ")
    temporary = settings_file.with_name(settings_file.name + ".terminal80-tmp")
    temporary.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
    os.replace(temporary, settings_file)
    xbmc.log(f"{TITLE}: Terminal 80 skin and color scheme saved for Kodi restart", xbmc.LOGINFO)

def main():
    dialog = xbmcgui.Dialog()
    if xbmc.getInfoLabel("System.BuildVersion").split(".", 1)[0] != "21":
        dialog.ok(TITLE, "This build targets Kodi 21 (Omega).")
        return
    # Existing Jellyfin clients can leave first-run setup windows above the
    # wizard. Pause those services while the user chooses the reset scope.
    was_enabled = stop_first_run_services()
    wipe = select_wipe_options(dialog)
    if wipe is None:
        restore_first_run_services(was_enabled)
        return
    wipe_names = {
        "addons": "installed add-ons",
        "addon_data": "add-on settings and sign-ins",
        "kodi_settings": "Kodi settings and personal data",
    }
    selected_wipes = ", ".join(wipe_names[key] for key, _ in WIPE_OPTIONS if wipe[key])
    if not dialog.yesno(
        TITLE,
        "Install the Terminal 80 build, apply the host's shared settings and Home menu, and set the PCjr startup splash?\n\n"
        f"This run will wipe: {selected_wipes or 'nothing'}.\n\n"
        "The wizard and required build repositories are kept. Kodi's active SQLite databases are kept while Kodi is running. "
        "Host login details, tokens, API keys and local source paths are not included.",
        yeslabel="Install build", nolabel="Cancel",
    ):
        restore_first_run_services(was_enabled)
        return
    progress = xbmcgui.DialogProgress()
    progress.create(TITLE, "Preparing the build…")
    try:
        platform, _disabled = install(progress, wipe)
    except InterruptedError as error:
        progress.close()
        dialog.ok(TITLE, str(error))
        return
    except Exception as error:
        progress.close()
        xbmc.log(f"{TITLE}: {error}", xbmc.LOGERROR)
        dialog.ok(TITLE, f"Setup could not finish. {error}")
        return
    progress.close()
    missing = missing_external_programs(platform, Path(xbmcvfs.translatePath("special://profile/addon_data")))
    if platform == "linux" and missing:
        lines = [f"{name}: {program}" for name, program in missing]
        dialog.ok(
            TITLE,
            "These Linux options are installed but need external programs before they can run:\n\n"
            + "\n".join(lines)
            + "\n\nInstall the listed programs, then the Home menu options will work.",
        )
    dialog.ok(
        TITLE,
        "The build files, add-ons, settings, Home menu, and PCjr startup splash are in place. Kodi will close now; "
        "reopen Kodi to load Terminal 80 and finish building the Home menu. "
        "Jellyfin will ask for a personal sign-in on a clean profile; no login or token is stored in this build.",
    )
    # Match established build wizards: exit without Kodi flushing its old
    # in-memory settings/add-on registry over the just-restored profile files.
    os._exit(1)


if __name__ == "__main__":
    main()
