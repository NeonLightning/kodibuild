#!/usr/bin/env python3
"""Build the compatibility repository bootstrap and publish the wizard in /repo."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "docs"
CATALOG = ROOT.parent / "neonlightning.github.io" / "repo"
HOST_PROFILE = Path("/home/neonlightning/.kodi/userdata/addon_data")
if HOST_PROFILE.is_dir():
    subprocess.run([sys.executable, str(ROOT / "tools" / "export_host_config.py")], check=True)
REPO_ID = "repository.terminal80.build"
WIZARD_ID = "script.terminal80.wizard"
JELLYFIN_REPO_ID = "repository.jellyfin.kodi"
index = ET.Element("addons")
for source in sorted((ROOT / "addons").iterdir()):
    if not source.is_dir():
        continue
    manifest = ET.parse(source / "addon.xml").getroot()
    addon_id, version = manifest.get("id"), manifest.get("version")
    if addon_id != source.name or not version:
        raise ValueError(f"Invalid manifest for {source.name}")
    if addon_id == REPO_ID:
        index.append(manifest)
        output = PUBLIC / addon_id
    elif addon_id == WIZARD_ID:
        output = CATALOG / addon_id
    elif addon_id == JELLYFIN_REPO_ID:
        output = CATALOG / addon_id
    else:
        continue
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / "icon.png", output / "icon.png")
    if addon_id in (WIZARD_ID, JELLYFIN_REPO_ID):
        shutil.copyfile(source / "addon.xml", output / "addon.xml")
    package = output / f"{addon_id}-{version}.zip"
    with ZipFile(package, "w", compression=ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            relative = path.relative_to(source)
            if path.is_file() and not any(p.startswith(".") or p == "__pycache__" for p in relative.parts):
                entry = ZipInfo(f"{addon_id}/{relative.as_posix()}", (1980, 1, 1, 0, 0, 0))
                entry.compress_type = ZIP_DEFLATED
                entry.external_attr = 0o644 << 16
                archive.writestr(entry, path.read_bytes())
    with ZipFile(package) as archive:
        if archive.testzip() or f"{addon_id}/addon.xml" not in archive.namelist():
            raise ValueError(f"Invalid ZIP: {package}")
    if addon_id == REPO_ID:
        shutil.copyfile(package, PUBLIC / package.name)
    print(package)
shutil.rmtree(PUBLIC / WIZARD_ID, ignore_errors=True)
ET.indent(index, space="    ")
data = ET.tostring(index, encoding="utf-8", xml_declaration=True)
(PUBLIC / "addons.xml").write_bytes(data)
(PUBLIC / "addons.xml.md5").write_text(hashlib.md5(data).hexdigest(), encoding="ascii")
if (CATALOG / "build_catalog.py").is_file():
    subprocess.run([sys.executable, str(CATALOG / "build_catalog.py")], check=True)
