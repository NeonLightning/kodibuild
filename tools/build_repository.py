#!/usr/bin/env python3
"""Build the Kodi add-on ZIPs and GitHub Pages repository index."""

import hashlib
from pathlib import Path
import shutil
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "docs"
REPO_ID = "repository.terminal80.build"

index = ET.Element("addons")
for source in sorted((ROOT / "addons").iterdir()):
    if not source.is_dir():
        continue
    manifest = ET.parse(source / "addon.xml").getroot()
    addon_id, version = manifest.get("id"), manifest.get("version")
    if addon_id != source.name or not version:
        raise ValueError(f"Invalid manifest for {source.name}")
    index.append(manifest)
    output = PUBLIC / addon_id
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / "icon.png", output / "icon.png")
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
    print(package.relative_to(ROOT))

ET.indent(index, space="    ")
data = ET.tostring(index, encoding="utf-8", xml_declaration=True)
(PUBLIC / "addons.xml").write_bytes(data)
(PUBLIC / "addons.xml.md5").write_text(hashlib.md5(data).hexdigest(), encoding="ascii")
