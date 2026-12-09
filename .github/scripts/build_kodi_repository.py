#!/usr/bin/env python3

import argparse
import hashlib
from pathlib import Path
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile


ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_ADDON = ROOT / 'repository.jimmiepsj'
REPOSITORY_ID = 'repository.jimmiepsj'
EXCLUDED_PARTS = {
    '.git',
    '.github',
    '.pytest_cache',
    '.venv',
    '.vscode',
    '__pycache__',
    'repository.jimmiepsj',
    'tests',
}
EXCLUDED_FILES = {
    '.gitignore',
    '.travis.yml',
    'plugin.video.f1tv.zip',
}


def _read_addon_identity(manifest_path):
    root = ET.parse(manifest_path).getroot()
    addon_id = root.attrib.get('id')
    version = root.attrib.get('version')
    if not addon_id or not version:
        raise ValueError('Add-on manifest must define id and version.')
    return addon_id, version


def _should_package(path, addon_root):
    relative = path.relative_to(addon_root)
    if any(part in EXCLUDED_PARTS for part in relative.parts):
        return False
    if relative.name in EXCLUDED_FILES:
        return False
    if relative.suffix.lower() == '.har':
        return False
    return path.is_file()


def _add_addon_zip(output_path, addon_id, addon_root):
    manifest_path = addon_root / 'addon.xml'
    _, version = _read_addon_identity(manifest_path)
    zip_path = output_path / '{}-{}.zip'.format(addon_id, version)
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(addon_root.rglob('*')):
            if _should_package(path, addon_root):
                archive.write(path, Path(addon_id) / path.relative_to(addon_root))
    return zip_path


def _add_repository_zip(output_path, icon_path):
    _, version = _read_addon_identity(REPOSITORY_ADDON / 'addon.xml')
    zip_path = output_path / '{}-{}.zip'.format(REPOSITORY_ID, version)
    with tempfile.TemporaryDirectory() as temporary_directory:
        staging = Path(temporary_directory) / REPOSITORY_ID
        staging.mkdir()
        shutil.copy2(REPOSITORY_ADDON / 'addon.xml', staging / 'addon.xml')
        shutil.copy2(icon_path, staging / 'icon.png')
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(staging.rglob('*')):
                if path.is_file():
                    archive.write(path, path.relative_to(staging.parent))
    return zip_path


def _write_repository_index(output_path, addon_manifests):
    addons_root = ET.Element('addons')
    for manifest_path in addon_manifests:
        addons_root.append(ET.parse(manifest_path).getroot())
    xml_bytes = ET.tostring(
        addons_root,
        encoding='utf-8',
        xml_declaration=True
    )
    index_path = output_path / 'addons.xml'
    index_path.write_bytes(xml_bytes)
    checksum = hashlib.md5(xml_bytes).hexdigest()
    (output_path / 'addons.xml.md5').write_text(
        '{}  addons.xml\n'.format(checksum),
        encoding='ascii'
    )


def _write_download_index(output_path, addon_version, repository_version):
    links = (
        ('repository.jimmiepsj-{}.zip'.format(repository_version), 'Kodi repository'),
        ('plugin.video.f1tv-{}.zip'.format(addon_version), 'F1 TV Kodi add-on'),
        ('addons.xml', 'Add-on index'),
        ('addons.xml.md5', 'Add-on index checksum'),
    )
    link_items = '\n'.join(
        '        <li><a href="{}">{}</a></li>'.format(filename, label)
        for filename, label in links
    )
    page = """<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>jimmiepsj Kodi Repository</title>
</head>
<body>
    <h1>jimmiepsj Kodi Repository</h1>
    <p>Use this source in Kodi's file manager to install the repository ZIP.</p>
    <ul>
{}
    </ul>
</body>
</html>
""".format(link_items)
    (output_path / 'index.html').write_text(page, encoding='utf-8')


def build(output_path):
    output_path.mkdir(parents=True, exist_ok=True)
    addon_manifest = ROOT / 'addon.xml'
    addon_id, addon_version = _read_addon_identity(addon_manifest)
    icon_path = ROOT / 'resources' / 'F1TV_Logo.png'
    repository_manifest = REPOSITORY_ADDON / 'addon.xml'
    _, repository_version = _read_addon_identity(repository_manifest)

    _add_addon_zip(output_path, addon_id, ROOT)
    _add_repository_zip(output_path, icon_path)
    _write_repository_index(
        output_path,
        [addon_manifest, repository_manifest]
    )
    _write_download_index(output_path, addon_version, repository_version)
    return output_path / '{}-{}.zip'.format(REPOSITORY_ID, repository_version)


def main():
    parser = argparse.ArgumentParser(
        description='Build distributable Kodi add-on and repository files.'
    )
    parser.add_argument(
        '--output',
        type=Path,
        required=True,
        help='Directory where the repository site files will be written.'
    )
    args = parser.parse_args()
    repository_zip = build(args.output)
    print('Built Kodi repository bootstrap ZIP: {}'.format(repository_zip))


if __name__ == '__main__':
    main()
