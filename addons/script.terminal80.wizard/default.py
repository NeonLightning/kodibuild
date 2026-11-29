"""Install the Terminal 80 build through Kodi's Program add-ons menu."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import stat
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


def merge_settings(source, target):
    fresh = ET.parse(source)
    if not target.exists():
        return source.read_bytes()
    current = ET.parse(target)
    if current.getroot().tag != "settings":
        raise ValueError(f"Unexpected settings format for {target.parent.name}")
    root = current.getroot()
    ids = {entry.get("id") for entry in fresh.getroot()}
    root[:] = [entry for entry in root if entry.get("id") not in ids]
    root.extend(fresh.getroot())
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def prepare_preferences(profile):
    resources = RESOURCES / "preferences"
    staged = []
    for source in sorted(resources.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(resources)
        target = profile / relative
        replacement = (merge_settings(source, target) if source.name == "settings.xml"
                       else source.read_bytes())
        staged.append((relative, target, replacement))
    return staged


def apply_preferences(staged, profile):
    existing = [item for item in staged if item[1].is_file()]
    if existing:
        backups = profile / "script.terminal80.wizard" / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        backup = backups / time.strftime("%Y%m%d-%H%M%S")
        backup.mkdir()
        for relative, target, _ in existing:
            saved = backup / relative
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, saved)
    for _, target, replacement in staged:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".terminal80-tmp")
        temporary.write_bytes(replacement)
        os.replace(temporary, target)


def enable_packages(lock, monitor):
    expected = {item["id"] for item in lock}
    xbmc.executebuiltin("UpdateLocalAddons", True)
    for _ in range(20):
        found = installed()
        if expected <= found.keys():
            break
        if monitor.waitForAbort(0.5):
            raise InterruptedError("Kodi is shutting down")
    else:
        missing = ", ".join(sorted(expected - found.keys()))
        raise RuntimeError("Kodi did not discover: " + missing)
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


def install(progress):
    lock = json.loads((RESOURCES / "addons-lock.json").read_text(encoding="utf-8"))
    profile = Path(xbmcvfs.translatePath("special://profile/addon_data"))
    addon_dir = Path(xbmcvfs.translatePath("special://home/addons"))
    unfinished = []
    present = installed()
    for package in lock:
        aid = package["id"]
        if aid in present or (addon_dir / aid / "addon.xml").is_file():
            continue
        if (addon_dir / aid).exists():
            raise RuntimeError(f"Existing incomplete add-on directory: {aid}")
        unfinished.append(package)
    monitor = xbmc.Monitor()
    staged = prepare_preferences(profile)
    with TemporaryDirectory(prefix=".terminal80-", dir=addon_dir.parent) as temporary:
        work = Path(temporary)
        with ThreadPoolExecutor(max_workers=4) as workers:
            installed_paths = []
            for count, path in enumerate(workers.map(lambda p: stage_package(p, work), unfinished), 1):
                installed_paths.append(path)
                progress.update(int(count * 85 / len(unfinished)), f"Verified {path.name}")
                if progress.iscanceled() or monitor.abortRequested():
                    raise InterruptedError("Installation cancelled before applying changes.")
        if progress.iscanceled() or monitor.abortRequested():
            raise InterruptedError("Installation cancelled before applying changes.")
        progress.update(87, "Applying the build's settings")
        apply_preferences(staged, profile)
        for path in installed_paths:
            destination = addon_dir / path.name
            if destination.exists():
                raise RuntimeError(f"Add-on appeared while staging: {path.name}. Run the wizard again.")
            path.rename(destination)
    progress.update(92, "Enabling add-ons in Kodi")
    enable_packages(lock, monitor)
    progress.update(100, "Build installed")


def main():
    dialog = xbmcgui.Dialog()
    if xbmc.getInfoLabel("System.BuildVersion").split(".", 1)[0] != "21":
        dialog.ok(TITLE, "This build targets Kodi 21 (Omega).")
        return
    if not dialog.yesno(
        TITLE,
        "Install Terminal 80, its repositories and add-ons, and apply the shared Home menu and preferences? "
        "This is intended for a fresh Kodi profile. Existing add-on files and accounts are preserved. "
        "The wizard backs up settings it replaces.",
        yeslabel="Install build", nolabel="Cancel",
    ):
        return
    progress = xbmcgui.DialogProgress()
    progress.create(TITLE, "Preparing the build…")
    try:
        install(progress)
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
