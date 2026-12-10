"""Install the Terminal 80 build through Kodi's Program add-ons menu."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import stat
import shlex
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


def rpc(method, **params):
    response = json.loads(xbmc.executeJSONRPC(json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
    })))
    if "error" in response:
        raise RuntimeError(f"{method}: {response['error'].get('message', 'Kodi error')}")
    return response["result"]


def installed():
    result = rpc("Addons.GetAddons", installed=True, enabled="all",
                 properties=["version", "enabled"])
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
    if not unavailable or not any(addon_id.encode("utf-8") in data for addon_id in unavailable):
        return data
    ids = tuple(unavailable)
    if filename.endswith(".properties"):
        lines = data.decode("utf-8", errors="replace").splitlines()
        lines = [line for line in lines if not any(addon_id in line for addon_id in ids)]
        return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8") or None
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
    if digest.hexdigest() != package["sha256"]:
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


def reset_profile(profile, addon_dir, repositories, progress):
    user_data = profile.parent
    progress.update(3, "Resetting Kodi to a clean build profile")

    settings_file = user_data / "guisettings.xml"
    if settings_file.is_file():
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
    for addon_path in list(addon_dir.iterdir()):
        if addon_path.name not in keep_addons:
            remove_path(addon_path)

    # Kodi keeps these SQLite files open while the wizard runs. Leave that
    # directory intact; Kodi's settings, sources, caches and every add-on's
    # data are removed. The build writes its clean settings back below.
    for path in list(user_data.iterdir()):
        if path.name == "Database":
            continue
        remove_path(path)
    profile.mkdir(parents=True, exist_ok=True)
    xbmc.executebuiltin("UpdateLocalAddons", True)


def apply_preferences(staged, profile):
    managed_roots = sorted({item[0].parts[0] for item in staged})
    for root in managed_roots:
        remove_path(profile / root)
    for _, target, replacement in staged:
        if replacement is None:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".terminal80-tmp")
        temporary.write_bytes(replacement)
        os.replace(temporary, target)

def enable_packages(lock, monitor):
    expected = {item["id"] for item in lock}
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
    pending = [aid for aid in sorted(expected) if not found[aid]["enabled"]]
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


def available_addons():
    result = rpc("Addons.GetAddons", installed=False, properties=["version", "path"])
    return {addon["addonid"]: addon for addon in result.get("addons", [])}


def wait_for_repository_catalog(requested, present, progress, monitor):
    expected = [
        item for item in requested
        if item["id"] not in present
    ]
    if not expected:
        return {}
    deadline = time.monotonic() + 90
    last = {}
    while time.monotonic() < deadline:
        if monitor.abortRequested():
            raise InterruptedError("Kodi is shutting down.")
        last = available_addons()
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


def install(progress):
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
        reset_profile(profile, addon_dir, repositories, progress)
        for path in paths:
            destination = addon_dir / path.name
            if destination.exists():
                remove_path(destination)
            path.rename(destination)

    progress.update(38, "Registering add-on repositories")
    enable_packages(repositories, monitor)
    xbmc.executebuiltin("UpdateAddonRepos")

    # Apply build-owned settings before optional upstream installs so a failed
    # repository cannot leave the old skin/Home layout active.
    progress.update(39, "Applying the shared Home menu and skin settings")
    apply_preferences(staged, profile)
    present = installed()
    present = {
        addon_id: details for addon_id, details in present.items()
        if (addon_dir / addon_id / "addon.xml").is_file()
    }
    catalog = wait_for_repository_catalog(requested, present, progress, monitor)

    present = installed()
    for count, package in enumerate(requested, 1):
        addon_id = package["id"]
        desired = package["version"]
        current = present.get(addon_id, {}).get("version", "")
        if (current and version_key(current) >= version_key(desired)
                and (addon_dir / addon_id / "addon.xml").is_file()):
            continue
        origin = package.get("origin", "")
        if origin != "repository.xbmc.org" and origin not in present:
            raise RuntimeError(f"Required repository is not installed: {origin}")
        available = catalog.get(addon_id)
        if available and package.get("path_contains") and package["path_contains"] not in available.get("path", ""):
            raise RuntimeError(f"{addon_id} is listed with an obsolete package URL.")
        progress.update(
            40 + int(count * 42 / max(1, len(requested))),
            f"Installing {addon_id} from {origin}",
        )
        xbmc.executebuiltin(f"InstallAddon({addon_id})")
        deadline = time.monotonic() + 180
        started = time.monotonic()
        last_update = -4.0
        while time.monotonic() < deadline:
            if progress.iscanceled():
                raise InterruptedError("Installation cancelled.")
            if monitor.abortRequested():
                raise InterruptedError("Kodi is shutting down.")
            present = installed()
            current = present.get(addon_id, {}).get("version", "")
            if current and version_key(current) >= version_key(desired):
                break
            elapsed = time.monotonic() - started
            if elapsed - last_update >= 4:
                progress.update(
                    40 + int(count * 42 / max(1, len(requested))),
                    f"Waiting for Kodi to install {addon_id} ({elapsed:.0f}s)",
                )
                last_update = elapsed
            monitor.waitForAbort(0.5)
        else:
            raise RuntimeError(
                f"Kodi did not install {addon_id} {desired} from {origin} within 3 minutes. "
                "Check Kodi's confirmation prompt and the repository connection, then retry."
            )

    progress.update(92, "Enabling add-ons in Kodi")
    enable_packages(lock, monitor)
    progress.update(100, "Build installed")
    return platform, unavailable

def main():
    dialog = xbmcgui.Dialog()
    if xbmc.getInfoLabel("System.BuildVersion").split(".", 1)[0] != "21":
        dialog.ok(TITLE, "This build targets Kodi 21 (Omega).")
        return
    if not dialog.yesno(
        TITLE,
        "Start clean and install the Terminal 80 build, its required repositories and add-ons, and the host's shared settings and Home menu? "
        "This removes existing add-ons, their settings and sign-in data, Kodi preferences, file sources and caches. "
        "Only this wizard and the repositories required for the build remain during setup. "
        "Host login details, tokens, API keys and local source paths are not included and must be entered again later.",
        yeslabel="Clean install", nolabel="Cancel",
    ):
        return
    progress = xbmcgui.DialogProgress()
    progress.create(TITLE, "Preparing the build…")
    try:
        platform, _disabled = install(progress)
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
    if dialog.yesno(TITLE, "The build is installed. Switch to Terminal 80 now?",
                    yeslabel="Use Terminal 80", nolabel="Keep current skin"):
        try:
            palette = (RESOURCES / "palette.txt").read_text(encoding="utf-8").strip()
            if not rpc("Settings.SetSettingValue", setting="lookandfeel.skin", value=SKIN):
                raise RuntimeError("Kodi rejected the skin change")
            xbmc.sleep(1200)
            active = rpc("GUI.GetProperties", properties=["skin"])["skin"]["id"]
            if active != SKIN:
                if not dialog.yesno(
                    TITLE,
                    "Kodi may have reloaded while building the Home menu. Try switching to Terminal 80 again?",
                    yeslabel="Switch skin", nolabel="Keep current skin",
                ):
                    return
                if not rpc("Settings.SetSettingValue", setting="lookandfeel.skin", value=SKIN):
                    raise RuntimeError("Kodi rejected the skin change")
            if palette != "SKINDEFAULT":
                rpc("Settings.SetSettingValue", setting="lookandfeel.skincolors", value=palette)
        except RuntimeError as error:
            xbmc.log(f"{TITLE}: {error}", xbmc.LOGWARNING)
            dialog.ok(TITLE, "Choose Terminal 80 in Settings → Interface → Skin.")
    xbmc.executebuiltin("UpdateAddonRepos")


if __name__ == "__main__":
    main()
