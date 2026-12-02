#!/usr/bin/env python3
"""Build with public KSP references, test, verify packages, and publish tagged releases."""

import argparse
import ast
import builtins
import hashlib
import json
import keyword
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

if __package__:
    from . import package as packager
else:
    import package as packager

ROOT = Path(__file__).resolve().parents[1]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def execute(arguments, environment=None, capture=False, timeout=180):
    return subprocess.run([str(argument) for argument in arguments], cwd=ROOT, env=environment,
                          check=True, text=True, capture_output=capture, timeout=timeout)


def check_identifiers():
    reserved = {name.casefold() for name in dir(builtins)} | {name.casefold() for name in keyword.kwlist}
    checked = 0
    for path in sorted(ROOT.rglob("*.py")):
        if any(part in (".git", ".venv", ".ci-cache", "dist", "__pycache__") for part in path.relative_to(ROOT).parts):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 12))
        checked += 1
        for node in ast.walk(tree):
            identifier = None
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                identifier = node.name
                if identifier.startswith("__") and identifier.endswith("__"):
                    continue
            elif isinstance(node, ast.arg):
                identifier = node.arg
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Param)):
                identifier = node.id
            elif isinstance(node, ast.alias):
                identifier = node.asname or node.name.split(".")[0]
            elif isinstance(node, ast.ExceptHandler):
                identifier = node.name
            if identifier and identifier.casefold() in reserved:
                raise ValueError(f"Reserved script identifier: {path}:{node.lineno}: {identifier}")
    print(f"Validated Python 3.12 syntax and case-insensitive identifiers in {checked} scripts.")


def prepare_dependencies(configuration, selected=None):
    cache = ROOT / ".ci-cache"
    cache.mkdir(exist_ok=True)
    paths = {}
    for dependency in configuration["downloads"]:
        name = dependency["name"]
        if selected is not None and name not in selected:
            continue
        expected = dependency["sha256"]
        if not re.fullmatch(r"[a-f0-9]{64}", expected) or not dependency["url"].startswith("https://"):
            raise ValueError("Dependencies require an HTTPS URL and SHA-256 pin")
        payload_path = cache / (expected + ".download")
        if not payload_path.is_file() or hashlib.sha256(payload_path.read_bytes()).hexdigest() != expected:
            request = urllib.request.Request(dependency["url"], headers={"User-Agent": "KSP-Mod-CI"})
            with urllib.request.urlopen(request, timeout=90) as response:
                payload = response.read()
            if hashlib.sha256(payload).hexdigest() != expected:
                raise ValueError("Dependency checksum mismatch: " + name)
            with tempfile.NamedTemporaryFile(dir=cache, delete=False) as temporary:
                temporary.write(payload)
                staging = Path(temporary.name)
            staging.replace(payload_path)
        if dependency["format"] == "file":
            paths[name] = payload_path
            continue
        extraction = cache / expected
        marker = extraction / ".complete"
        if not marker.exists():
            if extraction.exists():
                shutil.rmtree(extraction)
            extraction.mkdir()
            with zipfile.ZipFile(payload_path) as archive:
                for member in archive.infolist():
                    destination = extraction / packager.checked_relative_path(member.filename)
                    if (member.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("Linked dependency archive member is not allowed")
                    if member.is_dir():
                        destination.mkdir(parents=True, exist_ok=True)
                    else:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes(archive.read(member))
            marker.touch()
        paths[name] = extraction / packager.checked_relative_path(dependency.get("base", "."))
    return paths


def expand_sources(patterns):
    paths = []
    for pattern in patterns:
        matches = sorted(ROOT.glob(pattern))
        if not matches:
            raise ValueError("Source pattern matched no files: " + pattern)
        paths.extend(matches)
    return sorted(set(paths))


def resolve_reference(reference, paths, plugin_directory):
    namespace, name = reference.split(":", 1)
    if namespace == "framework":
        return name
    directory = plugin_directory if namespace == "built" else paths[namespace]
    target = directory / packager.checked_relative_path(name)
    if not target.is_file():
        raise ValueError("Required build reference not found: " + str(target))
    return str(target)


def compile_sources(sources, destination, references, options, paths, plugin_directory, executable=False):
    destination.parent.mkdir(parents=True, exist_ok=True)
    execute(["mcs", "-sdk:4.8", "-langversion:7.2", "-warnaserror", "-optimize+",
             "-target:exe" if executable else "-target:library", "-out:" + str(destination), *options,
             *("-r:" + resolve_reference(reference, paths, plugin_directory) for reference in references),
             *expand_sources(sources)])


def make_runtime(paths, plugin_directory):
    runtime = ROOT / "dist/ci/runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    for name, directory in paths.items():
        if not directory.is_dir():
            continue
        for assembly in directory.glob("*.dll"):
            if name == "ksp" and not assembly.name.startswith(("Assembly-CSharp", "UnityEngine", "KSP")):
                continue
            shutil.copyfile(assembly, runtime / assembly.name)
    for assembly in plugin_directory.glob("*.dll"):
        shutil.copyfile(assembly, runtime / assembly.name)
    return runtime


def validate_tag(manifest, tag):
    expected = "v" + manifest["version"]
    if tag != expected:
        raise ValueError(f"Release tag must match release.json exactly: expected {expected}")


def validate_publish_context(manifest, tag, environment):
    validate_tag(manifest, tag)
    expected_repository = "belpyro/" + manifest["identifier"]
    if environment.get("GITHUB_ACTIONS") != "true" or environment.get("GITHUB_EVENT_NAME") != "push":
        raise ValueError("Publication requires a GitHub Actions push event")
    if environment.get("GITHUB_REF") != "refs/tags/" + tag or environment.get("GITHUB_REPOSITORY") != expected_repository:
        raise ValueError("Publication requires the matching tag in the intended repository")


def release_assets(manifest):
    stem = manifest["identifier"] + "-" + manifest["version"]
    return [ROOT / "dist" / (stem + suffix) for suffix in (".zip", ".zip.sha256", ".ckan")] + [
        ROOT / "dist" / (manifest["identifier"] + ".version")]


def verify_assets(manifest, paths):
    from jsonschema import Draft4Validator, FormatChecker
    from referencing import Registry, Resource

    schemas = {name: read_json(paths[name]) for name in ("ckan_schema", "netkan_schema")}
    registry = Registry().with_resource("https://raw.githubusercontent.com/KSP-CKAN/CKAN/master/CKAN.schema",
                                        Resource.from_contents(schemas["ckan_schema"]))
    identifier = manifest["identifier"]
    assets = release_assets(manifest)
    metadata = read_json(assets[2])
    netkan = read_json(ROOT / "NetKAN" / (identifier + ".netkan"))
    for name, data in (("ckan_schema", metadata), ("netkan_schema", netkan)):
        Draft4Validator(schemas[name], registry=registry, format_checker=FormatChecker()).validate(data)
    if netkan != packager.netkan_metadata(manifest):
        raise ValueError("NetKAN metadata drifted from release.json")
    expected_metadata = packager.release_metadata(manifest)
    for field, value in expected_metadata.items():
        if metadata.get(field) != value:
            raise ValueError("Release metadata mismatch: " + field)
    expected_url = "https://github.com/belpyro/" + identifier + "/releases/download/v" + manifest["version"] + "/" + assets[0].name
    digest = hashlib.sha256(assets[0].read_bytes()).hexdigest()
    if (metadata["version"] != manifest["version"] or metadata["download"] != expected_url or
            metadata["download_hash"]["sha256"] != digest or metadata["download_size"] != assets[0].stat().st_size):
        raise ValueError("Release archive metadata or SHA-256 mismatch")
    if assets[1].read_text(encoding="utf-8").split() != [digest, assets[0].name]:
        raise ValueError("Release checksum file mismatch")
    version = packager.version_metadata(manifest)
    if read_json(assets[3]) != version:
        raise ValueError("Release update file mismatch")
    prefix = "GameData/" + identifier + "/"
    expected_members = {prefix + "Plugins/" + name for name in manifest["plugins"]}
    expected_members.update(prefix + name for name in manifest["resources"] + manifest["documents"])
    expected_members.update(extra["destination"] for extra in manifest.get("extra_files", []))
    with zipfile.ZipFile(assets[0]) as archive:
        names = archive.namelist()
        if set(names) != expected_members or len(names) != len(expected_members) or len({name.casefold() for name in names}) != len(names):
            raise ValueError("Release ZIP members do not match the explicit file list")
        if archive.testzip() is not None:
            raise ValueError("Release ZIP CRC check failed")
        if json.loads(archive.read(prefix + identifier + ".version")) != version:
            raise ValueError("Packaged version file mismatch")
        for name in names:
            packager.checked_relative_path(name)
            if name.endswith("/settings.cfg") or "presets.xml" in name or name.endswith((".sqlite3", ".pyc")):
                raise ValueError("Runtime user data must not be published")
        for name in manifest["documents"]:
            if archive.read(prefix + name) != (ROOT / name).read_bytes():
                raise ValueError("Packaged document mismatch: " + name)
        for name in manifest["resources"]:
            if archive.read(prefix + name) != (ROOT / "GameData" / identifier / name).read_bytes():
                raise ValueError("Packaged resource mismatch: " + name)
    return {"identifier": identifier, "version": manifest["version"], "sha256": digest,
            "archive_members": len(expected_members), "assets": [path.name for path in assets]}


def check_pipeline():
    manifest = packager.load_manifest()
    configuration = read_json(ROOT / "ci.json")
    if os.environ.get("GITHUB_REF_TYPE") == "tag":
        validate_tag(manifest, os.environ.get("GITHUB_REF_NAME", ""))
    check_identifiers()
    paths = prepare_dependencies(configuration)
    plugin_directory = ROOT / "dist/GameData" / manifest["identifier"] / "Plugins"
    if (ROOT / "dist").exists():
        shutil.rmtree(ROOT / "dist")
    for assembly in configuration["assemblies"]:
        compile_sources(assembly["sources"], plugin_directory / assembly["output"], assembly.get("references", []),
                        assembly.get("options", []), paths, plugin_directory)
        information = execute(["monodis", "--assembly", plugin_directory / assembly["output"]], capture=True).stdout
        expected = assembly.get("version", manifest["version"] + ".0")
        if re.search(r"^Version:\s*(\S+)", information, re.MULTILINE).group(1) != expected:
            raise ValueError("Compiled assembly version does not match the release")
    runtime = make_runtime(paths, plugin_directory)
    environment = {**os.environ, "MONO_PATH": str(runtime), "PYTHONPATH": str(ROOT / "mcp_server/src")}
    replacements = {"root": str(ROOT), "runtime": str(runtime), "python": sys.executable,
                    "plugin": str(plugin_directory / (manifest["identifier"] + ".dll"))}
    outcomes = []
    for check in configuration["checks"]:
        print("Running: " + check["name"], flush=True)
        if "sources" in check:
            destination = ROOT / packager.checked_relative_path(check["output"]) if "output" in check else runtime / (check["name"] + ".exe")
            compile_sources(check["sources"], destination, check.get("references", []), check.get("options", []),
                            paths, plugin_directory, executable=True)
            command = ["mono", str(destination), *(argument.format_map(replacements) for argument in check.get("arguments", []))]
        else:
            command = [argument.format_map(replacements) for argument in check["command"]]
        execute(command, environment=environment, timeout=check.get("timeout", 180))
        outcomes.append({"check": check["name"], "result": "passed"})
    packager.create_package()
    package_result = verify_assets(manifest, paths)
    execute([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_release_pipeline.py"], environment=environment)
    outcomes.append({"check": "release_pipeline_regressions", "result": "passed"})
    report = {"package": package_result, "checks": outcomes,
              "not_run": configuration["local_integration_checks"], "references": "Public stripped KSP 1.12.5 API assemblies"}
    packager.write_json(ROOT / "dist/ci-report.json", report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as stream:
            stream.write("## " + manifest["name"] + " " + manifest["version"] + "\n\n")
            stream.write("Build, cloud checks, release metadata and package verification passed.\n\n")
            stream.write("Local integration checks not run in this workflow:\n\n")
            stream.writelines("- " + reason + "\n" for reason in report["not_run"])
    print(json.dumps(report, indent=2))


def find_release(repository, tag, attempts=1):
    # The tag endpoint only returns published releases; drafts need the release list.
    for attempt in range(attempts):
        pages = json.loads(execute(["gh", "api", "--paginate", "--slurp",
                                   "repos/" + repository + "/releases?per_page=100"],
                                  capture=True, timeout=60).stdout)
        matching = [release for page in pages for release in page if release["tag_name"] == tag]
        if len(matching) > 1:
            raise ValueError("Multiple releases use the requested tag: " + tag)
        if matching:
            return matching[0]
        if attempt + 1 < attempts:
            time.sleep(min(2 ** attempt, 16))
    return None


def publish_release(tag):
    manifest = packager.load_manifest()
    validate_publish_context(manifest, tag, os.environ)
    paths = prepare_dependencies(read_json(ROOT / "ci.json"), {"ckan_schema", "netkan_schema"})
    verify_assets(manifest, paths)
    repository = "belpyro/" + manifest["identifier"]
    assets = release_assets(manifest)
    release = find_release(repository, tag)
    notes = manifest["description"] + "\n\nKSP: " + manifest["ksp_version"] + ". License: " + manifest["license"] + ".\n\n"
    notes += "Install the GameData folder from the ZIP. Dependencies are installed separately.\n"
    if manifest.get("depends"):
        notes += "\nRequired dependencies:\n" + "".join("- " + item["name"] + (" " + item["version"] if "version" in item else "") + "\n" for item in manifest["depends"])
    notes += "\nValidation: public KSP API compilation, cloud tests, metadata schemas and release ZIP checks. Interactive in-game behavior requires separate validation.\n"
    notes_path = ROOT / "dist/release-notes.md"
    notes_path.write_text(notes, encoding="utf-8")
    if release is None:
        execute(["gh", "release", "create", tag, *assets, "--repo", repository, "--verify-tag", "--draft",
                 "--title", manifest["name"] + " " + manifest["version"], "--notes-file", notes_path])
        # A newly created draft may take a few seconds to appear in the list API.
        release = find_release(repository, tag, attempts=6)
        if release is None:
            raise RuntimeError("Created draft release was not found: " + tag)
    elif release["draft"]:
        execute(["gh", "release", "upload", tag, *assets, "--repo", repository, "--clobber"])
        execute(["gh", "release", "edit", tag, "--repo", repository, "--notes-file", notes_path])
    metadata_command = ["gh", "api", "repos/" + repository + "/releases/" + str(release["id"])]
    uploaded = json.loads(execute(metadata_command, capture=True, timeout=60).stdout)
    remote_assets = {asset["name"]: asset for asset in uploaded["assets"]}
    if set(remote_assets) != {asset.name for asset in assets}:
        raise ValueError("Uploaded release asset set does not match the verified build")
    for asset in assets:
        expected = "sha256:" + hashlib.sha256(asset.read_bytes()).hexdigest()
        if remote_assets[asset.name].get("digest") != expected or remote_assets[asset.name]["size"] != asset.stat().st_size:
            raise ValueError("Uploaded release asset verification failed: " + asset.name)
    if uploaded["draft"]:
        execute(["gh", "release", "edit", tag, "--repo", repository, "--draft=false", "--latest"])
    print("Verified public release assets for " + repository + " " + tag)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "verify", "publish"))
    parser.add_argument("--tag")
    options = parser.parse_args()
    if options.command == "check":
        check_pipeline()
    elif options.command == "verify":
        manifest_data = packager.load_manifest()
        dependency_paths = prepare_dependencies(read_json(ROOT / "ci.json"), {"ckan_schema", "netkan_schema"})
        print(json.dumps(verify_assets(manifest_data, dependency_paths), indent=2))
    else:
        publish_release(options.tag)
