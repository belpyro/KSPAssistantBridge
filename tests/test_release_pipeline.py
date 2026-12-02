"""Exercise release boundaries without contacting GitHub or starting KSP."""

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from scripts import ci
from scripts import package as packager


class ReleasePipelineTests(unittest.TestCase):
    def test_publication_requires_matching_remote_asset_digests(self):
        manifest = packager.load_manifest()
        tag = "v" + manifest["version"]
        environment = {
            "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "push",
            "GITHUB_REF": "refs/tags/" + tag,
            "GITHUB_REPOSITORY": "belpyro/" + manifest["identifier"],
        }
        assets = [{"name": path.name, "size": path.stat().st_size,
                   "digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()}
                  for path in ci.release_assets(manifest)]
        for scenario in ("new_draft", "existing_draft", "published"):
            for corrupted in (True, False):
                with self.subTest(scenario=scenario, corrupted=corrupted):
                    remote = json.loads(json.dumps(assets))
                    if corrupted:
                        remote[0]["digest"] = "sha256:" + "0" * 64
                    remote_release = {"id": 42, "tag_name": tag, "draft": scenario != "published", "assets": remote}
                    commands = []
                    created = False
                    draft_reads = 0

                    def fake_execute(arguments, **settings):
                        nonlocal created, draft_reads
                        command = [str(argument) for argument in arguments]
                        commands.append(command)
                        body = ""
                        if command[:2] == ["gh", "api"]:
                            endpoint = command[-1]
                            if endpoint.endswith("/releases?per_page=100"):
                                if created:
                                    draft_reads += 1
                                visible = scenario != "new_draft" or (created and draft_reads >= 3)
                                body = json.dumps([[remote_release] if visible else []])
                            elif endpoint.endswith("/releases/42"):
                                body = json.dumps(remote_release)
                            else:
                                raise AssertionError("Unexpected release API endpoint: " + endpoint)
                        elif command[:3] == ["gh", "release", "create"]:
                            created = True
                        return subprocess.CompletedProcess(command, 0, stdout=body, stderr="")

                    with mock.patch.dict(ci.os.environ, environment), mock.patch.object(ci, "prepare_dependencies", return_value={}), \
                            mock.patch.object(ci, "verify_assets"), mock.patch.object(ci, "execute", side_effect=fake_execute), \
                            mock.patch.object(ci.time, "sleep") as wait:
                        if corrupted:
                            with self.assertRaisesRegex(ValueError, "Uploaded release asset verification failed"):
                                ci.publish_release(tag)
                        else:
                            ci.publish_release(tag)
                    self.assertEqual([mock.call(1), mock.call(2)] if scenario == "new_draft" else [], wait.call_args_list)
                    self.assertEqual(scenario == "new_draft", any(
                        command[:3] == ["gh", "release", "create"] and "--draft" in command for command in commands))
                    self.assertEqual(scenario == "existing_draft", any(
                        command[:3] == ["gh", "release", "upload"] for command in commands))
                    self.assertEqual(not corrupted and scenario != "published", any(
                        "--draft=false" in command for command in commands))

    def test_draft_lookup_includes_later_pages(self):
        draft = {"id": 42, "tag_name": "v1.0.0", "draft": True}
        pages = [[{"id": 41, "tag_name": "v2.0.0", "draft": False}], [draft]]
        outcome = subprocess.CompletedProcess([], 0, stdout=json.dumps(pages), stderr="")
        with mock.patch.object(ci, "execute", return_value=outcome):
            self.assertEqual(draft, ci.find_release("belpyro/example", "v1.0.0"))
            self.assertIsNone(ci.find_release("belpyro/example", "v3.0.0"))

    def test_release_requires_matching_tag_and_trusted_push(self):
        manifest = packager.load_manifest()
        tag = "v" + manifest["version"]
        environment = {
            "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "push",
            "GITHUB_REF": "refs/tags/" + tag,
            "GITHUB_REPOSITORY": "belpyro/" + manifest["identifier"],
        }
        ci.validate_publish_context(manifest, tag, environment)
        for field, value in (("GITHUB_ACTIONS", "false"), ("GITHUB_EVENT_NAME", "pull_request"),
                             ("GITHUB_EVENT_NAME", "workflow_dispatch"), ("GITHUB_REF", "refs/heads/main"),
                             ("GITHUB_REPOSITORY", "another-owner/" + manifest["identifier"])):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                ci.validate_publish_context(manifest, tag, {**environment, field: value})
        with self.assertRaises(ValueError):
            ci.validate_publish_context(manifest, "v999.0.0", environment)

    def test_package_excludes_unlisted_data_and_is_reproducible(self):
        manifest = packager.load_manifest()
        with tempfile.TemporaryDirectory(prefix="release-regression-") as temporary:
            fixture = self.copy_fixture(Path(temporary), manifest)
            plugin_directory = fixture / "dist/GameData" / manifest["identifier"] / "Plugins"
            (plugin_directory / "Unrelated.dll").write_bytes(b"not a release dependency")
            settings = fixture / "GameData" / manifest["identifier"] / "PluginData/settings.cfg"
            settings.parent.mkdir(parents=True, exist_ok=True)
            settings.write_text("fixture-only-private-settings", encoding="utf-8")
            with mock.patch.object(packager, "ROOT", fixture):
                archive_path = packager.create_package()
                original = archive_path.read_bytes()
                packager.create_package()
                self.assertEqual(original, archive_path.read_bytes())
                with zipfile.ZipFile(archive_path) as archive:
                    self.assertFalse(any(name.endswith(("/settings.cfg", "/Unrelated.dll")) for name in archive.namelist()))
                plugin = plugin_directory / manifest["plugins"][0]
                plugin.unlink()
                with self.assertRaisesRegex(ValueError, "Build the plugin before packaging"):
                    packager.create_package()
                self.assertEqual(original, archive_path.read_bytes())

    def test_metadata_drift_is_rejected_before_replacing_a_release(self):
        manifest = packager.load_manifest()
        with tempfile.TemporaryDirectory(prefix="metadata-regression-") as temporary:
            fixture = self.copy_fixture(Path(temporary), manifest)
            with mock.patch.object(packager, "ROOT", fixture):
                archive_path = packager.create_package()
                original = archive_path.read_bytes()
                path = fixture / "GameData" / manifest["identifier"] / (manifest["identifier"] + ".version")
                version = json.loads(path.read_text(encoding="utf-8"))
                version["VERSION"]["PATCH"] += 1
                path.write_text(json.dumps(version), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Version metadata does not match"):
                    packager.create_package()
                self.assertEqual(original, archive_path.read_bytes())

    def test_release_paths_cannot_escape_their_root(self):
        for path in ("../outside.cfg", "/outside.cfg", "GameData/../../outside.cfg", "GameData\\outside.cfg"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                packager.checked_relative_path(path)

    @staticmethod
    def copy_fixture(directory, manifest):
        fixture = directory / manifest["identifier"]
        shutil.copytree(packager.ROOT, fixture, ignore=shutil.ignore_patterns(
            ".git", ".venv", ".ci-cache", "dist", "__pycache__", ".pytest_cache", "*.egg-info", "install-backups"))
        shutil.copytree(packager.ROOT / "dist/GameData" / manifest["identifier"] / "Plugins",
                        fixture / "dist/GameData" / manifest["identifier"] / "Plugins")
        return fixture


if __name__ == "__main__":
    unittest.main()
