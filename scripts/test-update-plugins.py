#!/usr/bin/env python3
"""Unit tests for scripts/update-plugins.py."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Protocol, override


class TagRefLike(Protocol):
    @property
    def object_sha(self) -> str: ...

    @property
    def object_type(self) -> str: ...


def _load_updater_module() -> ModuleType:
    script_path = Path(__file__).with_name("update-plugins.py")
    spec = importlib.util.spec_from_file_location("update_plugins", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


updater = _load_updater_module()


class FakeGitHub:
    def __init__(
        self,
        heads: dict[tuple[str, str], str] | None = None,
        tags: dict[tuple[str, str], list[TagRefLike]] | None = None,
        resolved_tags: dict[tuple[str, str, str], str] | None = None,
    ) -> None:
        self._heads = heads or {}
        self._tags = tags or {}
        self._resolved = resolved_tags or {}

    def get_default_head(self, owner: str, repo: str) -> str:
        return self._heads[owner, repo]

    def list_tag_refs(self, owner: str, repo: str) -> Sequence[TagRefLike]:
        return self._tags.get((owner, repo), [])

    def resolve_tag_commit(self, owner: str, repo: str, tag: TagRefLike) -> str:
        if tag.object_type == "commit":
            return tag.object_sha
        return self._resolved[owner, repo, tag.object_sha]


class FakeHasher:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def prefetch_github(self, owner: str, repo: str, rev: str) -> str:
        self.calls.append((owner, repo, rev))
        return f"sha256-hash-{rev[:8]}"


class ParseSemVerTests(unittest.TestCase):
    def test_parses_three_part_two_part_and_optional_v_prefix(self) -> None:
        self.assertEqual(updater.parse_semver_tag("v4.12.0"), updater.SemVer(4, 12, 0))
        self.assertEqual(updater.parse_semver_tag("3.41.0"), updater.SemVer(3, 41, 0))
        self.assertEqual(updater.parse_semver_tag("v0.100"), updater.SemVer(0, 100, 0))
        self.assertEqual(updater.parse_semver_tag("5.0"), updater.SemVer(5, 0, 0))

    def test_ignores_prereleases_and_non_semver_tags(self) -> None:
        for raw in (
            "v2.0.0-alpha.1",
            "v1.0.0-rc1",
            "nightly",
            "stable",
            "v1",
            "v1.2.3.4",
        ):
            self.assertIsNone(updater.parse_semver_tag(raw), raw)


class SelectTargetTagTests(unittest.TestCase):
    def test_routine_picks_highest_same_major_and_ignores_major_jump(self) -> None:
        tags = [
            updater.TagRef("v2.11.0", "sha0", "commit"),
            updater.TagRef("v2.11.2", "sha1", "commit"),
            updater.TagRef("v2.12.0", "sha2", "commit"),
            updater.TagRef("v3.0.0", "sha3", "commit"),
            updater.TagRef("v2.13.0-rc1", "sha4", "commit"),
        ]
        selected = updater.select_target_tag("v2.11.0", tags, "routine")
        assert selected is not None
        tag, kind = selected
        self.assertEqual(tag.name, "v2.12.0")
        self.assertEqual(kind, "minor")

    def test_major_picks_highest_new_major_and_ignores_same_major_minor(self) -> None:
        tags = [
            updater.TagRef("v2.11.0", "sha0", "commit"),
            updater.TagRef("v2.12.0", "sha1", "commit"),
            updater.TagRef("v3.0.0", "sha2", "commit"),
            updater.TagRef("v4.1.0", "sha3", "commit"),
        ]
        selected = updater.select_target_tag("v2.11.0", tags, "major")
        assert selected is not None
        tag, kind = selected
        self.assertEqual(tag.name, "v4.1.0")
        self.assertEqual(kind, "major")

    def test_zero_major_minor_bump_is_routine_and_one_zero_is_major(self) -> None:
        tags = [
            updater.TagRef("v0.18.0", "sha0", "commit"),
            updater.TagRef("v0.19.0", "sha1", "commit"),
            updater.TagRef("v1.0.0", "sha2", "commit"),
        ]
        routine = updater.select_target_tag("v0.18.0", tags, "routine")
        major = updater.select_target_tag("v0.18.0", tags, "major")
        assert routine is not None and major is not None
        self.assertEqual(routine[0].name, "v0.19.0")
        self.assertEqual(routine[1], "minor")
        self.assertEqual(major[0].name, "v1.0.0")
        self.assertEqual(major[1], "major")

    def test_prefers_matching_v_prefix_on_equal_version_tie(self) -> None:
        tags = [
            updater.TagRef("3.42.0", "sha-plain", "commit"),
            updater.TagRef("v3.42.0", "sha-v", "commit"),
        ]
        selected = updater.select_target_tag("3.41.0", tags, "routine")
        assert selected is not None
        self.assertEqual(selected[0].name, "3.42.0")


class UpdateFlowTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.specs = {
            "branchPlugin": updater.PluginSpec(
                name="branchPlugin",
                owner="acme",
                repo="branch.nvim",
                package_name="branch.nvim",
                track="branch",
                rev="1111111111111111111111111111111111111111",
                hash="sha256-oldbranch",
            ),
            "unchangedBranch": updater.PluginSpec(
                name="unchangedBranch",
                owner="acme",
                repo="same.nvim",
                package_name="same.nvim",
                track="branch",
                rev="2222222222222222222222222222222222222222",
                hash="sha256-same",
            ),
            "tagPlugin": updater.PluginSpec(
                name="tagPlugin",
                owner="acme",
                repo="tag.nvim",
                package_name="tag.nvim",
                track="tag",
                ref="v1.2.0",
                rev="3333333333333333333333333333333333333333",
                hash="sha256-oldtag",
            ),
        }
        self.github = FakeGitHub(
            heads={
                ("acme", "branch.nvim"): "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                ("acme", "same.nvim"): "2222222222222222222222222222222222222222",
            },
            tags={
                ("acme", "tag.nvim"): [
                    updater.TagRef(
                        "v1.2.0", "3333333333333333333333333333333333333333", "commit"
                    ),
                    updater.TagRef("v1.3.0", "tagobj130", "tag"),
                    updater.TagRef("v2.0.0", "tagobj200", "tag"),
                ]
            },
            resolved_tags={
                (
                    "acme",
                    "tag.nvim",
                    "tagobj130",
                ): "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                (
                    "acme",
                    "tag.nvim",
                    "tagobj200",
                ): "cccccccccccccccccccccccccccccccccccccccc",
            },
        )

    def test_routine_updates_branch_and_minor_tag_and_skips_unchanged_hash(
        self,
    ) -> None:
        hasher = FakeHasher()
        new_specs, updates = updater.update_all(
            self.specs, "routine", self.github, hasher, workers=2
        )
        self.assertEqual([u.after.name for u in updates], ["branchPlugin", "tagPlugin"])
        self.assertEqual(
            new_specs["branchPlugin"].rev, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        )
        self.assertEqual(new_specs["tagPlugin"].ref, "v1.3.0")
        self.assertEqual(
            new_specs["tagPlugin"].rev, "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        )
        self.assertEqual(new_specs["unchangedBranch"].hash, "sha256-same")
        self.assertEqual(len(hasher.calls), 2)

    def test_major_updates_only_major_tag_and_leaves_branch_untouched(self) -> None:
        hasher = FakeHasher()
        new_specs, updates = updater.update_all(
            self.specs, "major", self.github, hasher, workers=2
        )
        self.assertEqual([u.after.name for u in updates], ["tagPlugin"])
        self.assertEqual(new_specs["tagPlugin"].ref, "v2.0.0")
        self.assertEqual(
            new_specs["tagPlugin"].rev, "cccccccccccccccccccccccccccccccccccccccc"
        )
        self.assertEqual(new_specs["branchPlugin"].rev, self.specs["branchPlugin"].rev)
        self.assertEqual(len(hasher.calls), 1)

    def test_dry_run_never_invokes_hasher(self) -> None:
        hasher = FakeHasher()
        _, updates = updater.update_all(
            self.specs, "routine", self.github, hasher, dry_run=True, workers=2
        )
        self.assertEqual(len(updates), 2)
        self.assertEqual(hasher.calls, [])

    def test_save_and_load_preserves_canonical_field_order_and_round_trips(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "sources.json"
            updater.save_sources(path, self.specs)
            raw_text = path.read_text(encoding="utf-8")
            self.assertTrue(raw_text.endswith("\n"))
            parsed = json.loads(raw_text)
            self.assertEqual(
                list(parsed.keys()), ["branchPlugin", "tagPlugin", "unchangedBranch"]
            )
            self.assertEqual(
                list(parsed["tagPlugin"].keys()),
                ["owner", "repo", "packageName", "track", "ref", "rev", "hash"],
            )
            self.assertEqual(
                list(parsed["branchPlugin"].keys()),
                ["owner", "repo", "packageName", "track", "rev", "hash"],
            )
            self.assertEqual(updater.load_sources(path), self.specs)

    def test_format_title_and_summary_cover_single_and_multi_updates(self) -> None:
        hasher = FakeHasher()
        _, major_updates = updater.update_all(
            self.specs, "major", self.github, hasher, workers=1
        )
        self.assertEqual(
            updater.format_pr_title("major", major_updates),
            "chore(plugins)!: bump tag.nvim from v1.2.0 to v2.0.0",
        )
        _, routine_updates = updater.update_all(
            self.specs, "routine", self.github, hasher, workers=1
        )
        self.assertEqual(
            updater.format_pr_title("routine", routine_updates),
            "chore(plugins): update 2 plugins",
        )
        summary = updater.format_summary_markdown("major", major_updates)
        self.assertIn(
            "https://github.com/acme/tag.nvim/compare/3333333...ccccccc", summary
        )
        self.assertIn("v1.2.0 -> v2.0.0", summary)


if __name__ == "__main__":
    unittest.main()
