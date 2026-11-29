"""Build and persist isolated, last-good Quarto preview generations."""

import glob
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import yaml

from atlas.cms_store import Store, digest

_BASE = ".atlas/cms/live-preview"
_PROFILE = "preview"
_SCHEMA = 3
_OUTPUT = "_site-preview"
_REVISION = re.compile(r"[0-9a-f]{32}")
_CHECKSUM = re.compile(r"sha256:[0-9a-f]{64}")
_DOCUMENT = {".qmd", ".ipynb"}
_METADATA = {"_metadata.yml", "_metadata.yaml"}
_GLOBAL = {".bib", ".csl", ".lua", ".sass", ".scss"}
_SIDECAR = {
    ".avif",
    ".css",
    ".csv",
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".js",
    ".json",
    ".mjs",
    ".mp3",
    ".mp4",
    ".ogg",
    ".otf",
    ".pdf",
    ".png",
    ".svg",
    ".tsv",
    ".ttf",
    ".txt",
    ".wasm",
    ".webm",
    ".webp",
    ".woff",
    ".woff2",
    ".zip",
}


@dataclass(frozen=True)
class Generation:
    root: Path
    revision: str
    manifest: dict


def _safe_path(value: str) -> bool:
    path = PurePosixPath(value)
    return (
        bool(path.parts)
        and not path.is_absolute()
        and ".." not in path.parts
        and "\\" not in value
        and "\0" not in value
        and value == path.as_posix()
    )


def _ignored(name: str) -> bool:
    return (
        (name.startswith(".") and name != ".gitignore")
        or name.lower().startswith("_site")
        or name in {"_cache", "_freeze", "__pycache__", "site_libs"}
        or name.endswith((".quarto_ipynb", ".knit.md", ".utf8.md", "~", ".bak"))
    )


def _raise(error: OSError) -> None:
    raise error


def _files(root: Path, *, project: bool = False) -> Iterator[Path]:
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Not a regular preview directory: {root}")
    for directory, subdirs, files in root.walk(on_error=_raise):
        if project:
            subdirs[:] = [name for name in subdirs if not _ignored(name)]
            files = [name for name in files if not _ignored(name)]
        for name in subdirs + files:
            path = directory / name
            if not _safe_path(path.relative_to(root).as_posix()):
                raise ValueError(f"Invalid preview path: {path}")
            mode = path.lstat().st_mode
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise ValueError(f"Symlink or special file in preview: {path}")
            if stat.S_ISREG(mode):
                yield path


def _file_digest(path: Path) -> str:
    with path.open("rb") as handle:
        return f"sha256:{hashlib.file_digest(handle, 'sha256').hexdigest()}"


def _yaml(path: Path) -> dict:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"Expected a YAML mapping: {path}")
    return value


def _globs(files: set[str], value: object) -> set[str]:
    patterns = [value] if isinstance(value, str) else value
    if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
        raise ValueError("Expected Quarto path patterns to be a string or list.")
    includes: set[str] = set()
    excludes: set[str] = set()
    for pattern in patterns:
        exclude = pattern.startswith("!")
        pattern = pattern.removeprefix("!")
        anchored = pattern.startswith("/")
        pattern = pattern.lstrip("/").removeprefix("./").rstrip("/")
        if not _safe_path(pattern):
            raise ValueError(f"Invalid Quarto path pattern: {pattern!r}")
        # Quarto uses project-relative literal paths and recursive unanchored
        # globs. Files inside an explicitly named directory are also selected.
        magic = glob.has_magic(pattern)
        if magic or exclude:
            match = re.compile(
                glob.translate(
                    pattern if anchored else f"**/{pattern}",
                    recursive=True,
                    include_hidden=True,
                )
            ).fullmatch
        else:
            match = None
        selected = {
            path
            for path in files
            if path == pattern
            or path.startswith(pattern + "/")
            or (
                match
                and (
                    match(path)
                    or (
                        not magic
                        and any(
                            match(parent.as_posix())
                            for parent in PurePosixPath(path).parents
                        )
                    )
                )
            )
        }
        (excludes if exclude else includes).update(selected)
    return includes - excludes


def _includes(config: dict) -> set[str]:
    paths = set()
    for key, value in config.items():
        if key in {"include-in-header", "include-before-body", "include-after-body"}:
            for item in value if isinstance(value, list) else [value]:
                path = item.get("file") if isinstance(item, dict) else item
                if isinstance(path, str):
                    path = path.removeprefix("./")
                    if _safe_path(path):
                        paths.add(path)
        elif isinstance(value, dict):
            paths.update(_includes(value))
    return paths


def _quarto_config(path: PurePosixPath) -> bool:
    return (
        len(path.parts) == 1
        and path.stem.startswith("_quarto")
        and path.suffix in {".yaml", ".yml"}
    )


def _project_inputs(
    frontend: Path,
) -> tuple[dict[str, str], set[str], set[str], set[str]]:
    paths = {
        path.relative_to(frontend).as_posix() for path in _files(frontend, project=True)
    }
    project: dict = {}
    includes: set[str] = set()
    for stem in ("_quarto", "_quarto-preview"):
        for suffix in (".yml", ".yaml"):
            name = stem + suffix
            if name not in paths:
                continue
            config = _yaml(frontend / name)
            includes.update(_includes(config))
            settings = config.get("project") or {}
            if not isinstance(settings, dict):
                raise ValueError(f"Expected a Quarto project mapping: {name}")
            project.update(settings)
            break
    if lib_dir := project.get("lib-dir"):
        if not isinstance(lib_dir, str) or not _safe_path(lib_dir.removeprefix("./")):
            raise ValueError(
                "Quarto project lib-dir must stay inside the preview project."
            )
    declared = _globs(paths, project["resources"]) if "resources" in project else set()
    paths = {
        path
        for path in paths
        if "/" in path
        or Path(path).suffix.lower() != ".html"
        or path in includes | declared
    }
    docs = {
        path
        for path in paths
        if Path(path).suffix.lower() in _DOCUMENT
        and not any(part.startswith("_") for part in PurePosixPath(path).parts)
    }
    if "render" in project:
        docs &= _globs(paths, project["render"])
    resources = {
        path
        for path in paths
        if not path.startswith(("_", "."))
        and not PurePosixPath(path).name.startswith(".")
        and Path(path).suffix.lower() not in _DOCUMENT
        and (
            path.startswith("assets/")
            or path.startswith(("posts/", "collections/"))
            or path in declared
            or Path(path).suffix.lower() in _SIDECAR
        )
        and PurePosixPath(path).name not in _METADATA
    }
    return (
        {path: _file_digest(frontend / path) for path in sorted(paths)},
        docs,
        resources,
        includes,
    )


def _html(source: str) -> str:
    return PurePosixPath(source).with_suffix(".html").as_posix()


def _listing(path: Path) -> bool:
    with path.open(encoding="utf-8") as stream:
        if stream.readline().rstrip() != "---":
            return False
        header = []
        for line in stream:
            if line.rstrip() in {"---", "..."}:
                metadata = yaml.safe_load("".join(header))
                return isinstance(metadata, dict) and metadata.get("listing") not in (
                    None,
                    False,
                )
            header.append(line)
    return False


def _aliases(path: Path) -> str:
    if path.suffix == ".ipynb":
        try:
            notebook = json.loads(path.read_bytes())
        except json.JSONDecodeError:
            return ""  # The renderer will report the malformed document.
        if not isinstance(notebook, dict):
            return ""
        cells = notebook.get("cells", [])
        if not isinstance(cells, list):
            return ""
        text = ""
        for cell in cells:
            if isinstance(cell, dict) and cell.get("cell_type") == "markdown":
                value = cell.get("source", "")
                if isinstance(value, list) and all(
                    isinstance(item, str) for item in value
                ):
                    text = "".join(value)
                elif isinstance(value, str):
                    text = value
                break
    else:
        text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    for end in range(1, len(lines)):
        if lines[end].strip() in {"---", "..."}:
            metadata = yaml.safe_load("\n".join(lines[1:end]))
            aliases = metadata.get("aliases") if isinstance(metadata, dict) else None
            return (
                f"sha256:{digest(yaml.safe_dump(aliases).encode())}" if aliases else ""
            )
    return ""


def _link_path(href: str, relative_to: str = "") -> str:
    url = urlsplit(href)
    if url.scheme or url.netloc or not url.path:
        return ""
    return posixpath.normpath(
        posixpath.join(posixpath.dirname(relative_to), unquote(url.path))
    ).lstrip("/")


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths: set[str] = set()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.paths.update(
                _link_path(value) for name, value in attrs if name == "href" and value
            )


def _index(path: Path, key: str) -> list[dict]:
    if not path.exists():
        return []
    value = json.loads(path.read_bytes())
    if not isinstance(value, list) or any(
        not isinstance(row, dict)
        or not isinstance(row.get(key), str)
        or (
            key == "listing"
            and (
                not isinstance(row.get("items"), list)
                or not all(isinstance(item, str) for item in row["items"])
            )
        )
        for row in value
    ):
        raise ValueError(f"Invalid preview index: {path.name}")
    return value


def _write_index(path: Path, key: str, removed: set[str], *, full: bool) -> None:
    if full:
        path.unlink(missing_ok=True)
    elif removed:
        rows = _index(path, key)
        kept = [row for row in rows if _link_path(row[key]) not in removed]
        if kept != rows:
            path.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")


def _verify_indexes(root: Path, removed: set[str], listings: set[str]) -> None:
    if not removed:
        return
    for row in _index(root / "search.json", "href"):
        if _link_path(row["href"]) in removed:
            raise ValueError("Preview search still references a removed page.")
    for row in _index(root / "listings.json", "listing"):
        if _link_path(row["listing"]) in removed or any(
            _link_path(item) in removed for item in row["items"]
        ):
            raise ValueError("Preview listing index still references a removed page.")
    for listing in listings:
        links = _Links()
        links.feed((root / _html(listing)).read_text(encoding="utf-8"))
        if links.paths & removed:
            raise ValueError(
                f"Preview listing still references a removed page: {listing}"
            )


def _artifact(root: Path) -> dict[str, str]:
    result = {}
    for path in _files(root):
        if path.stat().st_nlink != 1 or path.suffix.lower() in _DOCUMENT:
            raise ValueError(
                f"Unexpected link or raw document in preview output: {path}"
            )
        result[path.relative_to(root).as_posix()] = _file_digest(path)
    return result


def _json(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True).encode()


def _atomic_write(path: Path, raw: bytes) -> None:
    fd, name = tempfile.mkstemp(prefix=".preview-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _renderer(executable: str) -> dict:
    location = shutil.which(executable)
    if location is None:
        return {"executable": executable, "path": None, "mtime_ns": None}
    path = Path(location).resolve()
    return {
        "executable": executable,
        "path": str(path),
        "mtime_ns": path.stat().st_mtime_ns,
    }


class PreviewBuilder:
    """Stage a private project and publish only explicitly committed renders.

    The caller holds the workspace's live-preview lock and prepares the
    canonical projections before build(). Only the server retires snapshots
    that have been published in this process.
    """

    def __init__(
        self,
        store: Store,
        executable: str,
        run: Callable[[list[str], Path], None],
        *,
        source_browser: bool = True,
    ):
        self.store = store
        self.executable = executable
        self.run = run
        self.source_browser = source_browser
        self.frontend = store.path("frontend")
        self.base = store.path(_BASE)
        self.project = store.path(f"{_BASE}/project")
        self.output = self.project / _OUTPUT
        self.generations = store.path(f"{_BASE}/generations")
        self.manifests = store.path(f"{_BASE}/manifests")
        self.record = self.base / "current.json"
        for directory in (self.project, self.generations, self.manifests):
            directory.mkdir(parents=True, exist_ok=True)
        self._candidate: Generation | None = None
        self._current = self._load_current()
        # Without a verified pointer avoid sweeping any possibly current root.
        orphaned = self.output.exists() or self.output.is_symlink()
        _remove(self.output)
        if self._current is not None or not (
            self.record.exists() or self.record.is_symlink()
        ):
            for path in self.generations.iterdir():
                if self.retire(path):
                    orphaned = True
            for path in self.manifests.glob("*.json"):
                if (
                    _REVISION.fullmatch(path.stem)
                    and path.is_file()
                    and not path.is_symlink()
                    and not (self.generations / path.stem).exists()
                ):
                    path.unlink()
        if orphaned or self._current is None:
            _remove(self.project / ".quarto")
        for directory in (self.base, self.manifests):
            for path in directory.glob(".preview-*"):
                if path.is_file() and not path.is_symlink():
                    path.unlink()

    @property
    def current(self) -> Generation | None:
        return self._current

    def _read_record(self, path: Path) -> bytes:
        safe = self.store.path(path.relative_to(self.store.root).as_posix())
        if not stat.S_ISREG(safe.lstat().st_mode):
            raise ValueError(f"Not a regular preview record: {path}")
        return safe.read_bytes()

    def _load_current(self) -> Generation | None:
        try:
            record = json.loads(self._read_record(self.record))
            revision = record["revision"]
            if set(record) != {"revision", "manifest"} or not _REVISION.fullmatch(
                revision
            ):
                return None
            raw = self._read_record(self.manifests / f"{revision}.json")
            if digest(raw) != record["manifest"]:
                return None
            manifest = json.loads(raw)
            if manifest["schema"] != _SCHEMA or manifest["profile"] != _PROFILE:
                return None
            if type(manifest["source_browser"]) is not bool or not isinstance(
                manifest["renderer"], dict
            ):
                return None
            inputs = manifest["inputs"]
            if not all(
                _safe_path(k) and _CHECKSUM.fullmatch(v) for k, v in inputs.items()
            ):
                return None
            docs, resources = manifest["documents"], manifest["resources"]
            if (
                not isinstance(docs, list)
                or not isinstance(resources, list)
                or not set(docs + resources) <= inputs.keys()
            ):
                return None
            if not all(
                name in docs and _CHECKSUM.fullmatch(value)
                for name, value in manifest["aliases"].items()
            ):
                return None
            root = self.generations / revision
            artifact = _artifact(root)
            if (
                artifact != manifest["artifact"]
                or not set(map(_html, docs)) | set(resources) <= artifact.keys()
            ):
                return None
            return Generation(root, revision, manifest)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return None

    def retire(self, path: Path) -> bool:
        """Remove an owned, noncurrent generation after its readers are done."""
        if (
            path.parent != self.generations
            or not _REVISION.fullmatch(path.name)
            or (self.current is not None and path == self.current.root)
        ):
            return False
        try:
            self.store.path(path.relative_to(self.store.root).as_posix())
            manifest = self.store.path(f"{_BASE}/manifests/{path.name}.json")
        except ValueError:
            return False
        if self.current is None and (self.record.exists() or self.record.is_symlink()):
            return False
        if not path.is_dir():
            return False
        shutil.rmtree(path)
        manifest.unlink(missing_ok=True)
        return True

    def _mirror(self, inputs: dict[str, str]) -> None:
        existing = {
            path.relative_to(self.project).as_posix(): path
            for path in _files(self.project, project=True)
        }
        for name in existing.keys() - inputs.keys():
            path = existing[name]
            path.unlink()
            while path.parent != self.project and not any(path.parent.iterdir()):
                path = path.parent
                path.rmdir()
        for name, expected in inputs.items():
            target = self.project / name
            if name in existing and _file_digest(target) == expected:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = self.store.path(f"frontend/{name}")
            shutil.copy2(source, target)
            if _file_digest(target) != expected:
                raise ValueError(f"Preview input changed while being copied: {name}")

    def build(self) -> Generation | None:
        """Build a candidate without changing the served or recorded generation."""
        if self._candidate is not None:
            self.retire(self._candidate.root)
            self._candidate = None
        try:
            return self._build()
        except BaseException:
            _remove(self.output)
            _remove(self.project / ".quarto")
            raise

    def _build(self) -> Generation | None:
        inputs, docs, resources, includes = _project_inputs(self.frontend)
        self._mirror(inputs)
        # Quarto 1.10 skips absolute paths containing a dot-directory during
        # implicit/glob discovery. The private worker lives under .atlas, so
        # give its project explicit file inputs instead of walking that root.
        # This changes only the staged configuration, never authored config.
        for name in (
            "_quarto.yml",
            "_quarto.yaml",
            "_quarto-preview.yml",
            "_quarto-preview.yaml",
        ):
            config_path = self.project / name
            if config_path.is_file():
                config = _yaml(config_path)
                settings = config.setdefault("project", {})
                if not isinstance(settings, dict):
                    raise ValueError(f"Expected a Quarto project mapping: {name}")
                settings["render"] = sorted(docs)
                config_path.write_text(
                    yaml.safe_dump(config, sort_keys=False), encoding="utf-8"
                )
        previous = self.current.manifest if self.current else {}
        renderer = _renderer(self.executable)
        manifest = {
            "schema": _SCHEMA,
            "profile": _PROFILE,
            "source_browser": self.source_browser,
            "renderer": renderer,
            "inputs": inputs,
            "documents": sorted(docs),
            "resources": sorted(resources),
            "aliases": {
                name: value for name in docs if (value := _aliases(self.project / name))
            },
        }
        previous_inputs = previous.get("inputs", {})
        changed = {
            key
            for key in previous_inputs.keys() | inputs.keys()
            if previous_inputs.get(key) != inputs.get(key)
        }
        old_docs = set(previous.get("documents", []))
        previous_resources = set(previous.get("resources", []))
        html = set(map(_html, docs))
        deleted = set(map(_html, old_docs)) - html
        if len(html) != len(docs) or html & resources:
            raise ValueError("Preview inputs produce conflicting output paths.")
        full = any(
            manifest[key] != previous.get(key)
            for key in ("renderer", "source_browser", "aliases")
        )
        targets = docs if full else set()
        for name in changed:
            path = PurePosixPath(name)
            if (
                _quarto_config(path)
                or path.suffix.lower() in _GLOBAL
                or name in includes
                or (
                    path.suffix.lower() == ".html"
                    and path.parts[0] in {"_cms", "_includes"}
                )
            ):
                full = True
                targets = docs
                break
            if path.name in _METADATA:
                targets.update(
                    doc for doc in docs if path.parent in PurePosixPath(doc).parents
                )
            if name in docs:
                targets.add(name)
        if self.current is not None:
            targets.update(
                doc for doc in docs if not (self.current.root / _html(doc)).is_file()
            )
            missing_resources = any(
                not (self.current.root / name).is_file() for name in resources
            )
            if not changed and not targets and not missing_resources and not full:
                return None
        listings = {
            doc for doc in docs if doc.endswith(".qmd") and _listing(self.project / doc)
        }
        if (old_docs ^ docs) | targets:
            targets.update(listings)

        _remove(self.output)
        if self.current is None:
            self.output.mkdir()
        else:
            if self.current.root.is_symlink():
                raise ValueError("Preview generation root cannot be a symlink.")
            shutil.copytree(
                self.current.root,
                self.output,
                symlinks=True,
                copy_function=shutil.copy2,
            )
            # Check cloned paths before writing to them; do not follow links.
            list(_files(self.output))
        rerendered = set(map(_html, targets))
        if full:
            # A complete rewrite must not carry old aliases, libraries, or
            # indexes from a different configuration into the new output.
            _remove(self.project / ".quarto")
            for path in list(_files(self.output)):
                if (
                    path.relative_to(self.output).as_posix()
                    not in previous_resources & resources
                ):
                    path.unlink()
        else:
            for page in deleted | rerendered:
                path = self.output / page
                path.unlink(missing_ok=True)
                _remove(path.with_name(path.stem + "_files"))
        for removed in previous_resources - resources - html:
            (self.output / removed).unlink(missing_ok=True)
        _write_index(
            self.output / "search.json", "href", deleted | rerendered, full=full
        )
        _write_index(
            self.output / "listings.json", "listing", deleted | rerendered, full=full
        )

        if full or targets:
            ordered = sorted(targets, key=lambda name: (name in listings, name))
            self.run(
                [
                    self.executable,
                    "render",
                    *(["."] if full else ordered),
                    "--no-execute",
                    "--profile",
                    _PROFILE,
                    "--output-dir",
                    _OUTPUT,
                    "--no-clean",
                ],
                self.project,
            )
        for path in list(_files(self.output)):
            if path.suffix.lower() in _DOCUMENT:
                path.unlink()
        for name in sorted(resources):
            target = self.output / name
            if not target.is_file() or _file_digest(target) != inputs[name]:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.project / name, target)

        artifact = _artifact(self.output)
        if self.current is not None and not full:
            for name in html - rerendered:
                old, new = self.current.root / name, self.output / name
                if (
                    artifact.get(name) != previous["artifact"][name]
                    or new.stat().st_mtime_ns != old.stat().st_mtime_ns
                ):
                    shutil.copy2(old, new)
                    artifact[name] = _file_digest(new)
        if missing := (html | resources) - artifact.keys():
            raise ValueError(f"Preview render is missing output: {min(missing)}")
        if deleted & artifact.keys():
            raise ValueError(
                f"Preview render recreated a removed page: {min(deleted & artifact.keys())}"
            )
        _verify_indexes(self.output, deleted, listings)
        revision = uuid4().hex
        root = self.generations / revision
        self.output.rename(root)
        self._candidate = Generation(root, revision, manifest | {"artifact": artifact})
        return self._candidate

    def commit(self, candidate: Generation) -> Generation:
        """Persist a completed candidate and make it the last-good baseline."""
        if (
            self._candidate is None
            or candidate is not self._candidate
            or not candidate.root.is_dir()
            or candidate.root.is_symlink()
        ):
            raise ValueError(
                "Only the latest completed preview candidate can be committed."
            )
        manifest = _json(candidate.manifest)
        path = self.store.path(f"{_BASE}/manifests/{candidate.revision}.json")
        _atomic_write(path, manifest)
        _atomic_write(
            self.record,
            _json({"revision": candidate.revision, "manifest": digest(manifest)}),
        )
        self._current = candidate
        self._candidate = None
        return candidate
