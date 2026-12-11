# One-time verification after Kodi restarts from a build restore.
import json
from pathlib import Path
import time

import xbmc
import xbmcgui
import xbmcvfs

TITLE = "Terminal 80 Build Wizard"
PENDING = Path(xbmcvfs.translatePath(
    "special://profile/addon_data/script.terminal80.wizard/postinstall.json"
))
SKIN_MENU = Path(xbmcvfs.translatePath(
    "special://home/addons/skin.terminal80/16x9/script-skinshortcuts-includes.xml"
))


def addons():
    request = {"jsonrpc": "2.0", "id": 1, "method": "Addons.GetAddons",
               "params": {"installed": True, "enabled": "all", "properties": ["enabled"]}}
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if "error" in response:
        raise RuntimeError(response["error"].get("message", "Kodi add-on query failed"))
    return {item["addonid"]: item for item in response.get("result", {}).get("addons", [])}


def enable(addon_id):
    request = {"jsonrpc": "2.0", "id": 1, "method": "Addons.SetAddonEnabled",
               "params": {"addonid": addon_id, "enabled": True}}
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if "error" in response:
        raise RuntimeError(response["error"].get("message", "Kodi could not enable add-on"))


def verify():
    if not PENDING.is_file():
        return
    expected = json.loads(PENDING.read_text(encoding="utf-8")).get("enabled", [])
    if not expected or not all(isinstance(aid, str) for aid in expected):
        raise RuntimeError("Invalid post-install add-on list")
    monitor = xbmc.Monitor()
    deadline = time.monotonic() + 75
    disabled = expected
    while time.monotonic() < deadline and not monitor.abortRequested():
        current = addons()
        disabled = [aid for aid in expected if not current.get(aid, {}).get("enabled")]
        if not disabled:
            break
        for addon_id in disabled:
            if addon_id in current:
                try:
                    enable(addon_id)
                except RuntimeError as error:
                    xbmc.log(f"{TITLE}: Waiting to enable {addon_id}: {error}", xbmc.LOGDEBUG)
        monitor.waitForAbort(2)
    if disabled:
        raise RuntimeError("Add-ons still disabled or missing: " + ", ".join(disabled))
    for _ in range(45):
        if SKIN_MENU.is_file() and SKIN_MENU.stat().st_size > 100:
            PENDING.unlink(missing_ok=True)
            xbmc.log(f"{TITLE}: Post-install add-ons and Home menu verified", xbmc.LOGINFO)
            return
        if monitor.waitForAbort(1):
            return
    xbmc.executebuiltin("RunScript(script.skinshortcuts)")
    for _ in range(30):
        if SKIN_MENU.is_file() and SKIN_MENU.stat().st_size > 100:
            PENDING.unlink(missing_ok=True)
            xbmc.log(f"{TITLE}: Home menu generated and verified", xbmc.LOGINFO)
            return
        if monitor.waitForAbort(1):
            return
    raise RuntimeError("The Home menu did not generate after Kodi restarted")


if __name__ == "__main__":
    try:
        verify()
    except Exception as error:
        xbmc.log(f"{TITLE}: Post-install check failed: {error}", xbmc.LOGERROR)
        xbmcgui.Dialog().notification(TITLE, "Build needs attention; check the Kodi log", xbmcgui.NOTIFICATION_ERROR, 8000)
