#!/usr/bin/env python3
"""Create a clean, reproducible CKAN release from this repository's manifest."""

import argparse
import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def release_metadata(manifest):
    identifier = manifest["identifier"]
    repository_url = "https://github.com/belpyro/" + identifier
    metadata = {key: manifest[key] for key in (
        "name", "author", "abstract", "description", "identifier", "license", "tags", "ksp_version")}
    metadata.update({
        "spec_version": "v1.26",
        "ksp_version_strict": True,
        "release_status": "stable",
        "resources": {
            "homepage": repository_url,
            "repository": repository_url,
            "bugtracker": repository_url + "/issues",
        },
        "install": [{"file": "GameData/" + identifier, "install_to": "GameData"}],
    })
    for relation in ("depends", "recommends", "suggests", "conflicts"):
        if manifest.get(relation):
            metadata[relation] = manifest[relation]
    return metadata


def version_metadata(manifest):
    version_parts = [int(component) for component in manifest["version"].split(".")]
    game_parts = [int(component) for component in manifest["ksp_version"].split(".")]
    repository_url = "https://github.com/belpyro/" + manifest["identifier"]
    return {
        "NAME": manifest["name"],
        "URL": repository_url + "/releases/latest/download/" + manifest["identifier"] + ".version",
        "DOWNLOAD": repository_url + "/releases/latest",
        "VERSION": dict(zip(("MAJOR", "MINOR", "PATCH"), version_parts)),
        "KSP_VERSION": dict(zip(("MAJOR", "MINOR", "PATCH"), game_parts)),
    }


def netkan_metadata(manifest):
    identifier = manifest["identifier"]
    metadata = release_metadata(manifest)
    metadata["$kref"] = "#/ckan/github/belpyro/" + identifier + "/asset_match/^" + identifier + r"-[0-9]+\.[0-9]+\.[0-9]+\.zip$"
    metadata["$vref"] = "#/ckan/ksp-avc"
    metadata["x_netkan_github"] = {"prereleases": False}
    return metadata


def checked_relative_path(value):
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value:
        raise ValueError("Release paths must stay inside the repository: " + value)
    return path


def load_manifest():
    manifest = json.loads((ROOT / "release.json").read_text(encoding="utf-8"))
    identifier = manifest["identifier"]
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", identifier):
        raise ValueError("Invalid CKAN identifier")
    for field in ("version", "ksp_version"):
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", manifest[field]):
            raise ValueError("Expected a three-component version: " + field)
    if not manifest["plugins"] or len(set(manifest["plugins"])) != len(manifest["plugins"]):
        raise ValueError("A release must declare its own unique plugin names")
    for plugin_name in manifest["plugins"]:
        if checked_relative_path(plugin_name).name != plugin_name or not plugin_name.endswith(".dll"):
            raise ValueError("Invalid release plugin name: " + plugin_name)
    return manifest


def synchronize_metadata():
    manifest = load_manifest()
    identifier = manifest["identifier"]
    write_json(ROOT / "GameData" / identifier / (identifier + ".version"), version_metadata(manifest))
    write_json(ROOT / "NetKAN" / (identifier + ".netkan"), netkan_metadata(manifest))
    print("Synchronized release metadata for " + identifier)


def create_package():
    manifest = load_manifest()
    identifier = manifest["identifier"]

    version_file = ROOT / "GameData" / identifier / (identifier + ".version")
    expected_version = version_metadata(manifest)
    if json.loads(version_file.read_text(encoding="utf-8")) != expected_version:
        raise ValueError("Version metadata does not match release.json: " + str(version_file))
    netkan_file = ROOT / "NetKAN" / (identifier + ".netkan")
    if json.loads(netkan_file.read_text(encoding="utf-8")) != netkan_metadata(manifest):
        raise ValueError("NetKAN metadata does not match release.json: " + str(netkan_file))

    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    archive_path = output / (identifier + "-" + manifest["version"] + ".zip")
    content_hashes = {}
    with tempfile.TemporaryDirectory(prefix="release-", dir=output) as temporary:
        stage = Path(temporary)
        mod_stage = stage / "GameData" / identifier
        for resource_name in manifest["resources"]:
            relative = checked_relative_path(resource_name)
            if relative.suffix not in (".cfg", ".version"):
                raise ValueError("Unexpected mod resource type: " + resource_name)
            source = ROOT / "GameData" / identifier / relative
            if source.is_symlink() or not source.is_file():
                raise ValueError("Missing or linked release resource: " + str(source))
            destination = mod_stage / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        for plugin_name in manifest["plugins"]:
            source = output / "GameData" / identifier / "Plugins" / plugin_name
            if source.is_symlink() or not source.is_file():
                raise ValueError("Build the plugin before packaging: " + str(source))
            destination = mod_stage / "Plugins" / plugin_name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        for document_name in manifest["documents"]:
            relative = checked_relative_path(document_name)
            if relative.name != document_name:
                raise ValueError("Release documents must be root files")
            shutil.copyfile(ROOT / relative, mod_stage / relative)
        for extra in manifest.get("extra_files", []):
            source = ROOT / checked_relative_path(extra["source"])
            destination = stage / checked_relative_path(extra["destination"])
            if source.is_symlink() or not source.is_file():
                raise ValueError("Missing or linked release extra: " + str(source))
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)

        staged_archive = stage / "release.zip"
        members = sorted(path for path in stage.rglob("*") if path.is_file())
        with zipfile.ZipFile(staged_archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in members:
                member_name = path.relative_to(stage).as_posix()
                payload = path.read_bytes()
                content_hashes[member_name] = hashlib.sha256(payload).hexdigest()
                info = zipfile.ZipInfo(member_name, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        staged_archive.replace(archive_path)
        prepared_mod = output / "GameData" / identifier
        shutil.rmtree(prepared_mod)
        shutil.copytree(mod_stage, prepared_mod)

    archive_hash = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    archive_path.with_suffix(".zip.sha256").write_text(archive_hash + "  " + archive_path.name + "\n", encoding="utf-8")
    shutil.copyfile(version_file, output / version_file.name)
    metadata = release_metadata(manifest)
    metadata.update({
        "version": manifest["version"],
        "download": "https://github.com/belpyro/" + identifier + "/releases/download/v" + manifest["version"] + "/" + archive_path.name,
        "download_size": archive_path.stat().st_size,
        "download_hash": {"sha256": archive_hash},
        "download_content_type": "application/zip",
    })
    write_json(output / (identifier + "-" + manifest["version"] + ".ckan"), metadata)
    write_json(output / "package-manifest.json", {
        "identifier": identifier, "version": manifest["version"],
        "archive": archive_path.name, "sha256": archive_hash, "files": content_hashes,
    })
    print("Packaged: " + str(archive_path))
    return archive_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sync-metadata", action="store_true", help="Update the source .version and .netkan files without building a package.")
    options = parser.parse_args()
    if options.sync_metadata:
        synchronize_metadata()
    else:
        create_package()
