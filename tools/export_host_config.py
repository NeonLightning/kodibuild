#!/usr/bin/env python3
"""Export portable Kodi host add-on settings without account credentials."""
import json
import re
import shutil
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
SOURCE = Path.home() / ".kodi" / "userdata" / "addon_data"
PREFERENCES = ROOT / "addons" / "script.terminal80.wizard" / "resources" / "preferences"
LOCK = ROOT / "addons" / "script.terminal80.wizard" / "resources" / "addons-lock.json"
LIVE_SERVICE = {
    "id": "service.terminal80.live",
    "version": "1.0.1",
    "origin": "repository.neonlightning",
    "url": "https://raw.githubusercontent.com/NeonLightning/neonlightning.github.io/main/repo/service.terminal80.live/service.terminal80.live-1.0.1.zip",
    "sha256": "91f82ad680a0ab14a6f06121a229e92f0387071f3347333d0e3097907ccd5a2c",
    "folder": "service.terminal80.live",
}
SECRET_WORDS = {
    "accesskey", "accountid", "apikey", "apisecret", "auth", "authorization",
    "clientid", "clientsecret", "email", "login", "loginhint", "loginstate",
    "oauth", "password", "passwd", "pin", "refreshtoken", "secret", "token",
    "userid", "username", "userkey", "isauthed", "accountstatus",
}
TRANSIENT_SETTING_IDS = {"script.simkl": {"import_status", "import_missing"}}
SENSITIVE_URL_OR_PATH = re.compile(r"(^|[._-])(url|baseurl|path|filepath|folderpath)([._-]|$)", re.I)


def setting_value(node):
    if "value" in node.attrib:
        return node.get("value", "")
    value = node.find("value")
    return (value.text or "") if value is not None else (node.text or "")


def is_sensitive(node):
    setting_id = node.get("id", "")
    normalized = re.sub(r"[^a-z0-9]+", "_", setting_id.lower()).strip("_")
    compact = normalized.replace("_", "")
    words = set(normalized.split("_"))
    if compact == "allowpasswordsaving":
        return False
    if words & SECRET_WORDS or any(word in compact for word in ("password", "passwd", "token", "secret", "apikey", "clientid", "clientsecret", "username", "email")):
        return True
    if SENSITIVE_URL_OR_PATH.search(normalized):
        return True
    if compact in {"server", "serveraddress", "servername", "serverhost", "serverurl", "proxyserver", "serverspeedcheckdata"}:
        return True
    value = setting_value(node).strip()
    if re.search(r"(?i)https?://[^/\s:@]+:[^/\s@]+@", value):
        return True
    if re.search(r"(?i)([?&](token|key|secret|password|auth)=)", value):
        return True
    if re.fullmatch(r"eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}", value):
        return True
    if len(value) > 180 and re.fullmatch(r"[A-Za-z0-9_./+=:-]+", value):
        return True
    return False


def sanitize_settings(path, addon_id):
    tree = ET.parse(path)
    root = tree.getroot()
    parents = {child: parent for parent in root.iter() for child in list(parent)}
    removed = []
    for node in list(root.iter("setting")):
        if is_sensitive(node) or node.get("id", "") in TRANSIENT_SETTING_IDS.get(addon_id, set()):
            removed.append(node.get("id", "(unknown)"))
            parent = parents.get(node)
            if parent is not None:
                parent.remove(node)
    ET.indent(tree, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True), removed


def main():
    if not SOURCE.is_dir():
        raise SystemExit(f"Kodi host profile not found: {SOURCE}")
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    skin_settings = SOURCE / "skin.terminal80" / "settings.xml"
    live_enabled = False
    if skin_settings.is_file():
        try:
            settings_root = ET.parse(skin_settings).getroot()
            setting = next(
                (node for node in settings_root.iter("setting")
                 if node.get("id") == "terminallive"),
                None,
            )
            if setting is not None:
                live_enabled = setting_value(setting).strip().lower() == "true"
        except ET.ParseError as error:
            raise SystemExit(f"Cannot safely read Terminal 80 settings: {error}")
    lock = [item for item in lock if item["id"] != LIVE_SERVICE["id"]]
    if live_enabled:
        lock.append(LIVE_SERVICE)
    LOCK.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    selected = {item["id"] for item in lock}
    PREFERENCES.mkdir(parents=True, exist_ok=True)
    for directory in list(PREFERENCES.iterdir()):
        if directory.is_dir():
            shutil.rmtree(directory)
        else:
            directory.unlink()

    menu_source = SOURCE / "script.skinshortcuts"
    menu_destination = PREFERENCES / "script.skinshortcuts"
    copied_menu = 0
    if menu_source.is_dir():
        for source in sorted(menu_source.iterdir()):
            if source.is_file() and source.suffix.lower() in {".xml", ".properties", ".hash"}:
                menu_destination.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, menu_destination / source.name)
                copied_menu += 1

    exported = 0
    removed_total = 0
    for addon_id in sorted(selected):
        source = SOURCE/ addon_id/"settings.xml"
        if not source.is_file():
            continue
        try:
            sanitized, removed = sanitize_settings(source, addon_id)
        except ET.ParseError as error:
            raise SystemExit(f"Cannot safely export {addon_id}/settings.xml: {error}")
        target = PREFERENCES / addon_id / "settings.xml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(sanitized)
        print(f"Exported {addon_id}/settings.xml; removed {len(removed)} sensitive/transient fields")
        if removed:
            print("  filtered setting IDs: " + ", ".join(removed))
        exported += 1
        removed_total += len(removed)
    print(f"Exported {exported} add-on settings files and {copied_menu} Home-menu files; filtered {removed_total} sensitive/transient fields.")


if __name__ == "__main__":
    main()
