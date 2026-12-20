#!/usr/bin/env python3
"""Update pinned Neovim plugin sources in nix/nvim/sources.json."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

TrackKind = Literal["tag", "branch"]
UpdateMode = Literal["routine", "major", "all"]

SEMVER_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)(?:\.(\d+))?$")
TAG_REF_PREFIX = "refs/tags/"
DEFAULT_SOURCES_PATH = Path("nix/nvim/sources.json")


@dataclass(frozen=True, slots=True)
class SemVer:
    major: int
    minor: int
    patch: int

    def as_tuple(self) -> tuple[int, int, int]:
        return (self.major, self.minor, self.patch)


@dataclass(frozen=True, slots=True)
class TagRef:
    name: str
    object_sha: str
    object_type: str


@dataclass(frozen=True, slots=True)
class PluginSpec:
    name: str
    owner: str
    repo: str
    package_name: str
    track: TrackKind
    rev: str
    hash: str
    ref: str | None = None

    def __post_init__(self) -> None:
        if self.track == "tag" and not self.ref:
            raise ValueError(f"{self.name}: track='tag' requires a non-empty ref")
        if self.track == "branch" and self.ref is not None:
            raise ValueError(f"{self.name}: track='branch' must not set ref")

    def to_json_dict(self) -> dict[str, str]:
        out: dict[str, str] = {
            "owner": self.owner,
            "repo": self.repo,
            "packageName": self.package_name,
            "track": self.track,
        }
        if self.ref is not None:
            out["ref"] = self.ref
        out["rev"] = self.rev
        out["hash"] = self.hash
        return out


@dataclass(frozen=True, slots=True)
class PluginUpdate:
    before: PluginSpec
    after: PluginSpec
    kind: Literal["branch", "minor", "major"]


class GitHubClient(Protocol):
    def get_default_head(self, owner: str, repo: str) -> str: ...

    def list_tag_refs(self, owner: str, repo: str) -> Sequence[TagRef]: ...

    def resolve_tag_commit(self, owner: str, repo: str, tag: TagRef) -> str: ...


class Hasher(Protocol):
    def prefetch_github(self, owner: str, repo: str, rev: str) -> str: ...


class UrllibGitHubClient:
    def __init__(self, token: str | None = None, timeout: int = 30) -> None:
        self._token = token
        self._timeout = timeout

    def _get_json(self, path: str) -> object:
        url = f"https://api.github.com{path}"
        if not url.startswith("https://"):
            raise ValueError(f"Refusing non-HTTPS URL: {url!r}")
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "eevee-plugin-updater",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(  # noqa: S310
                request, timeout=self._timeout
            ) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            body = err.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                f"GitHub API {path} failed with HTTP {err.code}: {body}"
            ) from err

    def get_default_head(self, owner: str, repo: str) -> str:
        payload = self._get_json(f"/repos/{owner}/{repo}/commits/HEAD")
        if not isinstance(payload, dict):
            raise TypeError(f"{owner}/{repo}: unexpected commits/HEAD response")
        sha = payload.get("sha")
        if not isinstance(sha, str) or not sha:
            raise RuntimeError(f"{owner}/{repo}: unexpected commits/HEAD response")
        return sha

    def list_tag_refs(self, owner: str, repo: str) -> list[TagRef]:
        payload = self._get_json(f"/repos/{owner}/{repo}/git/matching-refs/tags")
        if not isinstance(payload, list):
            raise TypeError(f"{owner}/{repo}: unexpected matching-refs/tags response")
        refs: list[TagRef] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            raw_ref = item.get("ref")
            obj = item.get("object")
            if not isinstance(raw_ref, str) or not raw_ref.startswith(TAG_REF_PREFIX):
                continue
            if not isinstance(obj, dict):
                continue
            sha = obj.get("sha")
            obj_type = obj.get("type")
            if isinstance(sha, str) and isinstance(obj_type, str):
                refs.append(
                    TagRef(
                        name=raw_ref.removeprefix(TAG_REF_PREFIX),
                        object_sha=sha,
                        object_type=obj_type,
                    )
                )
        return refs

    def resolve_tag_commit(self, owner: str, repo: str, tag: TagRef) -> str:
        sha = tag.object_sha
        obj_type = tag.object_type
        for _ in range(5):
            if obj_type == "commit":
                return sha
            if obj_type != "tag":
                raise RuntimeError(
                    f"{owner}/{repo} tag {tag.name}: "
                    f"unexpected git object type {obj_type!r}"
                )
            payload = self._get_json(f"/repos/{owner}/{repo}/git/tags/{sha}")
            if not isinstance(payload, dict):
                raise TypeError(
                    f"{owner}/{repo} tag {tag.name}: malformed tag object {sha}"
                )
            nested = payload.get("object")
            if not isinstance(nested, dict):
                raise TypeError(
                    f"{owner}/{repo} tag {tag.name}: malformed tag object {sha}"
                )
            next_sha = nested.get("sha")
            next_type = nested.get("type")
            if not isinstance(next_sha, str) or not isinstance(next_type, str):
                raise TypeError(
                    f"{owner}/{repo} tag {tag.name}: malformed nested object {sha}"
                )
            sha, obj_type = next_sha, next_type
        raise RuntimeError(
            f"{owner}/{repo} tag {tag.name}: annotated tag chain exceeded depth limit"
        )


class NixStoreHasher:
    def prefetch_github(self, owner: str, repo: str, rev: str) -> str:
        url = f"https://github.com/{owner}/{repo}/archive/{rev}.tar.gz"
        result = subprocess.run(
            ["nix", "store", "prefetch-file", "--unpack", "--json", url],
            check=True,
            capture_output=True,
            text=True,
        )
        payload = json.loads(result.stdout)
        digest = payload.get("hash")
        if not isinstance(digest, str) or not digest.startswith("sha256-"):
            raise RuntimeError(
                f"nix store prefetch-file returned invalid hash for {url}: {payload!r}"
            )
        return digest


def parse_semver_tag(tag: str) -> SemVer | None:
    match = SEMVER_TAG_RE.match(tag)
    if match is None:
        return None
    major, minor, patch = match.groups()
    return SemVer(int(major), int(minor), int(patch) if patch is not None else 0)


def select_target_tag(
    current_ref: str,
    tags: Sequence[TagRef],
    mode: UpdateMode,
) -> tuple[TagRef, Literal["minor", "major"]] | None:
    current_ver = parse_semver_tag(current_ref)
    if current_ver is None:
        raise ValueError(
            f"Current tag ref {current_ref!r} is not a supported semver tag"
        )

    prefer_v_prefix = current_ref.startswith("v")
    candidates: list[tuple[SemVer, int, TagRef]] = []
    for tag in tags:
        parsed = parse_semver_tag(tag.name)
        if parsed is None:
            continue
        if parsed.as_tuple() <= current_ver.as_tuple():
            continue
        is_major = parsed.major > current_ver.major
        if mode == "routine" and is_major:
            continue
        if mode == "major" and not is_major:
            continue
        prefix_match = 1 if (tag.name.startswith("v") == prefer_v_prefix) else 0
        candidates.append((parsed, prefix_match, tag))

    if not candidates:
        return None

    best_ver, _, best_tag = max(
        candidates, key=lambda item: (item[0].as_tuple(), item[1], item[2].name)
    )
    kind: Literal["minor", "major"] = (
        "major" if best_ver.major > current_ver.major else "minor"
    )
    return best_tag, kind


def load_sources(path: Path) -> dict[str, PluginSpec]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TypeError(f"{path}: expected JSON object")
    specs: dict[str, PluginSpec] = {}
    for name, entry in sorted(raw.items()):
        if not isinstance(entry, dict):
            raise TypeError(f"{path}: plugin {name!r} must be a JSON object")
        track = entry.get("track")
        if track not in ("tag", "branch"):
            raise ValueError(f"{path}: plugin {name!r} has invalid track {track!r}")
        ref = entry.get("ref")
        if ref is not None and not isinstance(ref, str):
            raise ValueError(f"{path}: plugin {name!r} ref must be a string")
        specs[name] = PluginSpec(
            name=name,
            owner=str(entry["owner"]),
            repo=str(entry["repo"]),
            package_name=str(entry["packageName"]),
            track=track,
            ref=ref,
            rev=str(entry["rev"]),
            hash=str(entry["hash"]),
        )
    return specs


def save_sources(path: Path, specs: Mapping[str, PluginSpec]) -> None:
    ordered = {name: specs[name].to_json_dict() for name in sorted(specs)}
    serialized = json.dumps(ordered, indent=2) + "\n"
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(serialized, encoding="utf-8")
    tmp_path.replace(path)


def check_plugin(
    spec: PluginSpec,
    mode: UpdateMode,
    github: GitHubClient,
    hasher: Hasher,
    *,
    dry_run: bool,
) -> PluginUpdate | None:
    if spec.track == "branch":
        if mode == "major":
            return None
        new_rev = github.get_default_head(spec.owner, spec.repo)
        if new_rev == spec.rev:
            return None
        new_hash = (
            spec.hash
            if dry_run
            else hasher.prefetch_github(spec.owner, spec.repo, new_rev)
        )
        updated = PluginSpec(
            name=spec.name,
            owner=spec.owner,
            repo=spec.repo,
            package_name=spec.package_name,
            track="branch",
            rev=new_rev,
            hash=new_hash,
        )
        return PluginUpdate(before=spec, after=updated, kind="branch")

    assert spec.ref is not None
    tags = github.list_tag_refs(spec.owner, spec.repo)
    selected = select_target_tag(spec.ref, tags, mode)
    if selected is None:
        return None
    target_tag, kind = selected
    new_rev = github.resolve_tag_commit(spec.owner, spec.repo, target_tag)
    if new_rev == spec.rev and target_tag.name == spec.ref:
        return None
    new_hash = (
        spec.hash if dry_run else hasher.prefetch_github(spec.owner, spec.repo, new_rev)
    )
    updated = PluginSpec(
        name=spec.name,
        owner=spec.owner,
        repo=spec.repo,
        package_name=spec.package_name,
        track="tag",
        ref=target_tag.name,
        rev=new_rev,
        hash=new_hash,
    )
    return PluginUpdate(before=spec, after=updated, kind=kind)


def update_all(
    specs: Mapping[str, PluginSpec],
    mode: UpdateMode,
    github: GitHubClient,
    hasher: Hasher,
    *,
    dry_run: bool = False,
    workers: int = 8,
) -> tuple[dict[str, PluginSpec], list[PluginUpdate]]:
    updated_specs = dict(specs)
    updates: list[PluginUpdate] = []
    max_workers = max(1, min(workers, len(specs))) if specs else 1

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {
            pool.submit(check_plugin, spec, mode, github, hasher, dry_run=dry_run): name
            for name, spec in specs.items()
        }
        for future in concurrent.futures.as_completed(future_map):
            result = future.result()
            if result is not None:
                updated_specs[result.after.name] = result.after
                updates.append(result)

    updates.sort(key=lambda u: u.after.name)
    return updated_specs, updates


def format_pr_title(mode: UpdateMode, updates: Sequence[PluginUpdate]) -> str:
    prefix = "chore(plugins)!" if mode == "major" else "chore(plugins)"
    if len(updates) == 1:
        upd = updates[0]
        before = upd.before.ref or upd.before.rev[:7]
        after = upd.after.ref or upd.after.rev[:7]
        return f"{prefix}: bump {upd.after.package_name} from {before} to {after}"
    if mode == "major":
        return f"{prefix}: update {len(updates)} major plugins"
    return f"{prefix}: update {len(updates)} plugins"


def format_summary_markdown(mode: UpdateMode, updates: Sequence[PluginUpdate]) -> str:
    heading = (
        "Major Neovim plugin updates (manual review required):"
        if mode == "major"
        else "Automated Neovim plugin updates:"
    )
    lines = [
        heading,
        "",
        "| Plugin | Repository | Change | Diff |",
        "| --- | --- | --- | --- |",
    ]
    for upd in updates:
        repo_slug = f"{upd.after.owner}/{upd.after.repo}"
        before_label = upd.before.ref or f"`{upd.before.rev[:7]}`"
        after_label = upd.after.ref or f"`{upd.after.rev[:7]}`"
        repo_url = f"https://github.com/{repo_slug}"
        compare_url = f"{repo_url}/compare/{upd.before.rev[:7]}...{upd.after.rev[:7]}"
        lines.append(
            f"| `{upd.after.package_name}` | [{repo_slug}]({repo_url}) "
            f"| {before_label} -> {after_label} | [compare]({compare_url}) |"
        )
    return "\n".join(lines) + "\n"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sources",
        type=Path,
        default=DEFAULT_SOURCES_PATH,
        help="Path to sources.json (default: nix/nvim/sources.json)",
    )
    parser.add_argument(
        "--mode",
        choices=("routine", "major", "all"),
        default="routine",
        help=(
            "Update class: routine (branch HEAD + minor/patch tags), "
            "major (major tags), or all"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Check for updates without prefetching hashes or writing sources.json",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=None,
        help="Write a Markdown summary table to this path when updates are found",
    )
    parser.add_argument(
        "--github-output",
        type=Path,
        default=None,
        help="Write GitHub Actions outputs (changed, count, title) to this path",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=8,
        help="Concurrent GitHub API / prefetch worker threads (default: 8)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    specs = load_sources(args.sources)
    updated_specs, updates = update_all(
        specs,
        args.mode,
        UrllibGitHubClient(token=token),
        NixStoreHasher(),
        dry_run=args.dry_run,
        workers=args.workers,
    )

    if updates and not args.dry_run:
        save_sources(args.sources, updated_specs)

    title = format_pr_title(args.mode, updates) if updates else ""
    if updates and args.summary is not None:
        args.summary.write_text(
            format_summary_markdown(args.mode, updates), encoding="utf-8"
        )

    if args.github_output is not None:
        with args.github_output.open("a", encoding="utf-8") as fh:
            fh.write(f"changed={'true' if updates else 'false'}\n")
            fh.write(f"count={len(updates)}\n")
            fh.write(f"title={title}\n")

    if not updates:
        print(f"No {args.mode} plugin updates available.")
        return 0

    for upd in updates:
        before = upd.before.ref or upd.before.rev[:7]
        after = upd.after.ref or upd.after.rev[:7]
        print(f"{upd.after.name} ({upd.kind}): {before} -> {after}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
