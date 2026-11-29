import json
import os
import shutil
from pathlib import Path

import pytest

from atlas.cms_preview import PreviewBuilder
from atlas.cms_secrets import verify_workspace
from atlas.cms_store import Store, digest

_COMMAND_OPTIONS = [
    "--no-execute",
    "--profile",
    "preview",
    "--output-dir",
    "_site-preview",
    "--no-clean",
]


def write(root, name, value):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return path


def load(path, name):
    index = path / name
    return json.loads(index.read_text()) if index.exists() else []


class FakeQuarto:
    def __init__(self, root):
        self.executable = str(write(root, "fake-quarto", "#!/bin/sh\n"))
        Path(self.executable).chmod(0o700)
        self.calls = []
        self.before_render = lambda output: None
        self.after_render = lambda output: None
        self.workspace = root
        self.builder = self.start()

    def start(self, **kwargs):
        return PreviewBuilder(
            Store(self.workspace), self.executable, self.run, **kwargs
        )

    def run(self, command, cwd):
        assert command[:2] == [self.executable, "render"]
        assert command[-len(_COMMAND_OPTIONS) :] == _COMMAND_OPTIONS
        assert cwd == self.workspace / ".atlas/cms/live-preview/project"
        output = cwd / "_site-preview"
        targets = command[2 : -len(_COMMAND_OPTIONS)]
        self.calls.append(targets)
        write(cwd, ".quarto/cache", "cached")
        self.before_render(output)
        if targets == ["."]:
            targets = sorted(
                path.relative_to(cwd).as_posix()
                for path in cwd.rglob("*")
                if path.suffix in {".qmd", ".ipynb"}
                and not any(
                    part.startswith(("_", ".")) for part in path.relative_to(cwd).parts
                )
                and path.name != "omit.qmd"
            )
        index = {row["href"]: row for row in load(output, "search.json")}
        listings = {row["listing"]: row for row in load(output, "listings.json")}
        for target in targets:
            path = cwd / target
            rendered = Path(target).with_suffix(".html").as_posix()
            text = path.read_text()
            if target in {"posts.qmd", "collections.qmd"} and "listing:" in text:
                items = [
                    "/" + child.relative_to(cwd).with_suffix(".html").as_posix()
                    for child in sorted((cwd / path.stem).glob("*"))
                    if child.suffix in {".qmd", ".ipynb"} and child.is_file()
                ]
                text = "".join(f'<a href="{item}">Item</a>' for item in items)
                listings["/" + rendered] = {"listing": "/" + rendered, "items": items}
            write(output, rendered, text)
            for href in [rendered, rendered + "#" + path.read_text().splitlines()[-1]]:
                index[href] = {"href": href}
        write(output, "search.json", json.dumps(list(index.values())))
        write(output, "listings.json", json.dumps(list(listings.values())))
        self.after_render(output)


@pytest.fixture
def workspace(tmp_path):
    frontend = tmp_path / "frontend"
    write(
        frontend,
        "_quarto.yml",
        """\
project:
  type: website
  render: ["*.qmd", "posts/**/*.ipynb", "!omit.qmd"]
  resources: [assets/, "extras/payload.bin"]
""",
    )
    write(frontend, "_quarto-preview.yml", "project:\n  output-dir: _site-preview\n")
    write(frontend, ".gitignore", "/.quarto/\n")
    write(frontend, "index.qmd", "index")
    for page in ("posts", "collections"):
        write(
            frontend,
            f"{page}.qmd",
            f'---\nlisting:\n  contents: "{page}/*"\n---\nlisting',
        )
    write(frontend, "collections/guide.qmd", "old-guide")
    write(frontend, "collections/vanishing.qmd", "removed")
    write(frontend, "posts/article.ipynb", "article")
    write(frontend, "posts/article/source/index.qmd", "unchanged-source")
    write(frontend, "posts/retired/source/index.qmd", "deleted-source")
    write(frontend, "posts/_metadata.yml", "toc: true\n")
    write(frontend, "posts/figure.svg", "<svg/>")
    write(frontend, "assets/styles.css", "body {}")
    write(frontend, "assets/contact.js", "console.log(1)")
    write(frontend, "assets/resume.pdf", "fake-pdf")
    write(frontend, "extras/payload.bin", "declared-resource")
    write(frontend, "_cms/preview-reload.html", "a header")
    write(frontend, "_cms/collections.qmd", "template")
    write(frontend, "omit.qmd", "excluded by render glob")
    write(frontend, "junk.html", "stray root HTML")
    write(frontend, "_site-preview/index.html", "legacy partial output")
    write(frontend, "_site-public/output.html", "unrelated output")
    write(frontend, "site_libs/output.js", "generated JS")
    write(frontend, ".quarto/sentinel", "main cache")
    write(frontend, ".ipynb_checkpoints/hidden.qmd", "hidden editor file")
    write(frontend, "posts/article_files/figure.svg", "generated figure")
    return frontend, FakeQuarto(tmp_path)


def publish(builder):
    candidate = builder.build()
    assert candidate is not None
    assert builder.commit(candidate) is candidate
    return candidate


def replace_manifest(builder, revision, manifest):
    raw = json.dumps(manifest).encode()
    (builder.manifests / f"{revision}.json").write_bytes(raw)
    builder.record.write_text(
        json.dumps({"revision": revision, "manifest": digest(raw)})
    )


def test_cold_build_commit_and_restart_never_use_legacy_output(workspace):
    frontend, fake = workspace
    builder = fake.builder
    assert builder.current is None
    candidate = builder.build()
    assert candidate is not None
    assert builder.current is None
    assert not builder.record.exists()
    assert not list(builder.manifests.iterdir())
    assert fake.calls == [["."]]
    assert (candidate.root / "index.html").read_text() == "index"
    assert (candidate.root / "extras/payload.bin").read_text() == "declared-resource"
    assert (candidate.root / "posts/article.html").is_file()
    assert (candidate.root / "posts/article/source/index.html").is_file()
    assert (builder.project / "_cms/collections.qmd").is_file()
    assert (builder.project / ".gitignore").is_file()
    assert (
        candidate.root / "posts/article_files/figure.svg"
    ).read_text() == "generated figure"
    assert not (candidate.root / "omit.html").exists()
    for name in (
        "junk.html",
        "_site-public",
        "_site-preview",
        "site_libs",
        ".ipynb_checkpoints",
    ):
        assert not (builder.project / name).exists()
    assert not (candidate.root / "current.json").exists()
    assert (
        frontend / "_site-preview/index.html"
    ).read_text() == "legacy partial output"
    assert (frontend / ".quarto/sentinel").read_text() == "main cache"
    assert builder.commit(candidate) is candidate
    raw = (builder.manifests / f"{candidate.revision}.json").read_bytes()
    manifest = json.loads(raw)
    assert manifest["schema"] == 3
    checksum = f"sha256:{digest(b'index')}"
    assert manifest["inputs"]["index.qmd"] == checksum
    assert manifest["artifact"]["index.html"] == checksum
    assert load(builder.base, "current.json")["manifest"] == digest(raw)
    assert builder.current == candidate
    assert not builder.retire(candidate.root)
    assert not builder.retire(frontend)
    assert fake.start().current == candidate
    assert fake.start().build() is None
    assert fake.calls == [["."]]


@pytest.mark.skipif(
    shutil.which("gitleaks") is None, reason="Gitleaks is not installed"
)
def test_preview_manifest_checksums_pass_workspace_secret_scan(workspace):
    frontend, fake = workspace
    write(frontend, "api-key.qmd", "---\naliases: [/old-key.html]\n---\nExample\n")
    write(frontend, "assets/session-token.css", "body { color: blue; }")
    publish(fake.builder)

    verify_workspace(fake.workspace)


def test_schema_two_cache_is_kept_until_a_replacement_is_committed(workspace):
    frontend, fake = workspace
    write(frontend, "guide.qmd", "---\naliases: [/old-guide.html]\n---\nExample\n")
    builder = fake.builder
    first = publish(builder)
    legacy = first.manifest | {"schema": 2}
    for field in ("inputs", "artifact", "aliases"):
        legacy[field] = {
            path: value.removeprefix("sha256:") for path, value in legacy[field].items()
        }
    replace_manifest(builder, first.revision, legacy)
    old_manifest = builder.manifests / f"{first.revision}.json"
    old_record = builder.record.read_bytes()

    restarted = fake.start()
    assert restarted.current is None
    candidate = restarted.build()
    assert candidate is not None
    assert fake.calls == [["."], ["."]]
    assert builder.record.read_bytes() == old_record
    assert json.loads(old_manifest.read_bytes()) == legacy
    assert (first.root / "index.html").read_text() == "index"

    restarted.commit(candidate)
    assert fake.start().current == candidate
    assert not old_manifest.exists()
    assert not first.root.exists()


def test_canonical_sidecars_update_and_delete_without_stale_bytes(workspace):
    frontend, fake = workspace
    sidecar = write(frontend, "posts/data/sample.parquet", "first data")
    write(frontend, "posts/article/source/data_files/part.qmd", "source page")
    first = publish(fake.builder)
    assert (first.root / "posts/data/sample.parquet").read_text() == "first data"
    assert (first.root / "posts/article/source/data_files/part.html").is_file()
    count = len(fake.calls)
    sidecar.write_text("second data")
    second = publish(fake.builder)
    assert len(fake.calls) == count
    assert (second.root / "posts/data/sample.parquet").read_text() == "second data"
    assert (first.root / "posts/data/sample.parquet").read_text() == "first data"
    sidecar.unlink()
    third = publish(fake.builder)
    assert not (third.root / "posts/data/sample.parquet").exists()
    assert len(fake.calls) == count


def test_authored_page_changes_invalidate_root_and_nested_listings(workspace):
    frontend, fake = workspace
    page = write(frontend, "guide.qmd", "authored guide")
    write(frontend, "groups/list.qmd", "---\nlisting: true\n---\nNested listing")
    publish(fake.builder)
    page.unlink()
    next_generation = publish(fake.builder)
    assert set(fake.calls[-1]) >= {"posts.qmd", "collections.qmd", "groups/list.qmd"}
    assert not (next_generation.root / "guide.html").exists()


def test_alias_changes_force_clean_candidate_without_old_redirect(workspace):
    frontend, fake = workspace
    posts = frontend / "posts.qmd"
    original = posts.read_text()
    posts.write_text(original.replace("---\n", "---\naliases: [/old/index.html]\n", 1))

    def aliases(output):
        if "aliases:" in posts.read_text():
            write(output, "old/index.html", "old redirect")

    fake.after_render = aliases
    first = publish(fake.builder)
    assert (first.root / "old/index.html").is_file()
    posts.write_text(original)
    second = publish(fake.builder)
    assert fake.calls[-1] == ["."]
    assert not (second.root / "old/index.html").exists()


def test_incremental_delete_and_edit_rebuild_listings_and_remove_old_search_anchors(
    workspace,
):
    frontend, fake = workspace
    first = publish(fake.builder)
    builder = fake.start()
    assert builder.current == first
    unchanged = "posts/article/source/index.html"
    old_html = first.root / unchanged
    worker_input = builder.project / "posts/article/source/index.qmd"
    old_worker_stamp = worker_input.stat().st_mtime_ns
    os.utime(first.root / unchanged, ns=(1_500_000_000, 1_500_000_000))
    old_html_stamp = old_html.stat().st_mtime_ns
    os.utime(frontend / "posts/article/source/index.qmd", None)

    write(frontend, "collections/guide.qmd", "new-guide")
    (frontend / "collections/vanishing.qmd").unlink()
    (frontend / "posts/retired/source/index.qmd").unlink()
    deleted = {"collections/vanishing.html", "posts/retired/source/index.html"}

    def check_before(output):
        for page in deleted:
            assert not (output / page).exists()
        hrefs = {row["href"] for row in load(output, "search.json")}
        assert not (
            {"collections/guide.html#old-guide", "collections/guide.html"} & hrefs
        )
        assert not any(href.split("#")[0] in deleted for href in hrefs)
        assert unchanged in hrefs
        assert (output / unchanged).stat().st_ino != old_html.stat().st_ino

    fake.before_render = check_before
    fake.after_render = lambda output: write(
        output, "posts/retired/source/index.qmd", "raw"
    )
    second = builder.build()
    assert second is not None
    assert set(fake.calls[-1]) == {
        "collections/guide.qmd",
        "posts.qmd",
        "collections.qmd",
    }
    assert builder.current == first
    assert (first.root / "collections/vanishing.html").is_file()
    assert "collections/guide.html#new-guide" in {
        row["href"] for row in load(second.root, "search.json")
    }
    assert not any((second.root / path).exists() for path in deleted)
    assert not list(second.root.rglob("*.qmd"))
    assert not list(second.root.rglob("*.ipynb"))
    assert "vanishing.html" not in (second.root / "collections.html").read_text()
    assert "vanishing.html" not in (second.root / "listings.json").read_text()
    assert (second.root / unchanged).read_bytes() == old_html.read_bytes()
    assert (second.root / unchanged).stat().st_mtime_ns == old_html_stamp
    assert worker_input.stat().st_mtime_ns == old_worker_stamp
    builder.commit(second)
    assert builder.retire(first.root)
    assert not first.root.exists()
    assert not (builder.manifests / f"{first.revision}.json").exists()
    assert second.root.exists()
    assert not builder.retire(second.root)


def test_failure_keeps_published_baseline_and_retries_even_when_mirror_is_unchanged(
    workspace,
):
    frontend, fake = workspace
    builder = fake.builder
    first = publish(builder)
    record = builder.record.read_bytes()
    manifest = (builder.manifests / f"{first.revision}.json").read_bytes()
    write(frontend, "index.qmd", "updated")

    def fail(output):
        write(output, "index.html", "partial")
        raise RuntimeError("fake Quarto failure")

    fake.after_render = fail
    with pytest.raises(RuntimeError, match="fake Quarto failure"):
        builder.build()
    assert builder.current is first
    assert builder.record.read_bytes() == record
    assert (builder.manifests / f"{first.revision}.json").read_bytes() == manifest
    assert (first.root / "index.html").read_text() == "index"
    assert not builder.output.exists()
    assert not (builder.project / ".quarto").exists()
    assert (builder.project / "index.qmd").read_text() == "updated"

    fake.after_render = lambda output: None
    second = publish(builder)
    assert fake.calls == [
        ["."],
        ["index.qmd", "collections.qmd", "posts.qmd"],
        ["index.qmd", "collections.qmd", "posts.qmd"],
    ]
    assert (second.root / "index.html").read_text() == "updated"
    assert fake.start().current == second


def test_resource_only_add_update_and_delete_keep_html_untouched(workspace):
    frontend, fake = workspace
    builder = fake.builder
    first = publish(builder)
    before = (first.root / "index.html").stat()
    write(frontend, "assets/styles.css", "body { color: red; }")
    write(frontend, "assets/contact.js", "console.log(2)")
    write(frontend, "assets/resume.pdf", "ready-pdf")
    write(frontend, "posts/diagram.png", "new-png")
    (frontend / "posts/figure.svg").unlink()
    (frontend / "extras/payload.bin").unlink()

    second = publish(builder)
    assert fake.calls == [["."]]
    assert (second.root / "assets/styles.css").read_text() == "body { color: red; }"
    assert (second.root / "assets/contact.js").read_text() == "console.log(2)"
    assert (second.root / "assets/resume.pdf").read_text() == "ready-pdf"
    assert (second.root / "posts/diagram.png").read_text() == "new-png"
    assert not (second.root / "posts/figure.svg").exists()
    assert not (second.root / "extras/payload.bin").exists()
    assert not (builder.project / "posts/figure.svg").exists()
    assert not (builder.project / "extras/payload.bin").exists()
    assert (first.root / "posts/figure.svg").is_file()
    assert (second.root / "index.html").stat().st_mtime_ns == before.st_mtime_ns
    assert (second.root / "index.html").stat().st_ino != before.st_ino
    assert builder.build() is None


def test_global_invalidation_and_nested_metadata_scope(workspace):
    frontend, fake = workspace
    builder = fake.builder
    publish(builder)
    write(frontend, "posts/article/source/_metadata.yml", "toc: false\n")
    publish(builder)
    assert fake.calls[-1] == [
        "posts/article/source/index.qmd",
        "collections.qmd",
        "posts.qmd",
    ]
    write(frontend, "_cms/collections.qmd", "template edited")
    previous_calls = len(fake.calls)
    publish(builder)
    assert len(fake.calls) == previous_calls
    assert len(fake.calls) == 2
    write(frontend, "_cms/preview-reload.html", "changed header")
    publish(builder)
    write(frontend, "_quarto-preview.yml", "website:\n  title: changed\n")
    publish(builder)
    write(frontend, "assets/references.bib", "bibliography")
    previous = publish(builder)
    assert fake.calls[2:] == [["."]] * 3

    builder = fake.start(source_browser=False)
    assert builder.current == previous
    next_generation = publish(builder)
    assert next_generation.manifest["source_browser"] is False
    original = Path(fake.executable).stat()
    os.utime(fake.executable, ns=(original.st_atime_ns, original.st_mtime_ns + 10**9))
    assert publish(builder).manifest["renderer"] != next_generation.manifest["renderer"]
    assert fake.calls[-2:] == [["."], ["."]]


def test_uncommitted_candidates_and_worker_output_are_cleaned_without_touching_current(
    workspace,
):
    frontend, fake = workspace
    builder = fake.builder
    first = publish(builder)
    write(frontend, "index.qmd", "edited")
    abandoned = builder.build()
    assert abandoned is not None
    pending = builder.build()
    assert pending is not None
    assert not abandoned.root.exists()
    with pytest.raises(ValueError, match="latest completed"):
        builder.commit(abandoned)
    write(builder.output, "index.html", "unfinished")
    foreign = write(builder.generations, "do-not-delete/index.html", "foreign")
    restarted = fake.start()
    assert restarted.current == first
    assert first.root.exists()
    assert foreign.exists()
    assert not pending.root.exists()
    assert not restarted.output.exists()
    assert not (restarted.project / ".quarto").exists()


@pytest.mark.parametrize(
    "tamper",
    [
        "path",
        "manifest-path",
        "manifest-pointer",
        "input-checksum",
        "artifact-checksum",
        "alias-checksum",
        "alias-path",
        "artifact",
        "root-link",
        "record-link",
    ],
)
def test_tampered_current_is_not_adopted(workspace, tamper):
    frontend, fake = workspace
    first = publish(fake.builder)
    builder = fake.builder
    sentinel = frontend / "_site-preview/index.html"
    if tamper == "path":
        record = load(builder.base, "current.json") | {"revision": "../../frontend"}
        builder.record.write_text(json.dumps(record))
    elif tamper == "manifest-path":
        invalid = first.manifest | {
            "inputs": {"../../outside": f"sha256:{digest(b'outside')}"}
        }
        replace_manifest(builder, first.revision, invalid)
    elif tamper == "manifest-pointer":
        path = builder.manifests / f"{first.revision}.json"
        path.write_bytes(path.read_bytes() + b"\n")
    elif tamper == "input-checksum":
        invalid = first.manifest["inputs"] | {"index.qmd": digest(b"index")}
        replace_manifest(builder, first.revision, first.manifest | {"inputs": invalid})
    elif tamper == "artifact-checksum":
        invalid = first.manifest["artifact"] | {"index.html": digest(b"index")}
        replace_manifest(
            builder, first.revision, first.manifest | {"artifact": invalid}
        )
    elif tamper in {"alias-checksum", "alias-path"}:
        invalid = (
            {"index.qmd": digest(b"alias")}
            if tamper == "alias-checksum"
            else {"../../outside": f"sha256:{digest(b'alias')}"}
        )
        replace_manifest(builder, first.revision, first.manifest | {"aliases": invalid})
    elif tamper == "artifact":
        (first.root / "index.html").write_text("changed after commit")
    elif tamper == "root-link":
        target = first.root.with_name("other")
        first.root.rename(target)
        first.root.symlink_to(frontend / "_site-preview", target_is_directory=True)
    else:
        path = frontend.parent / "outside.json"
        builder.record.rename(path)
        builder.record.symlink_to(path)
    restarted = fake.start()
    assert restarted.current is None
    assert not restarted.retire(first.root)
    assert sentinel.read_text() == "legacy partial output"
    assert fake.calls == [["."]]


def test_symlink_input_and_symlink_output_are_rejected(workspace):
    frontend, fake = workspace
    builder = fake.builder
    first = publish(builder)
    outside = write(frontend.parent, "outside.css", "outside")
    link = frontend / "assets/linked.css"
    link.symlink_to(outside)
    with pytest.raises(ValueError, match="Symlink"):
        builder.build()
    link.unlink()
    write(frontend, "index.qmd", "edited")
    fake.after_render = lambda output: (output / "link.css").symlink_to(outside)
    with pytest.raises(ValueError, match="Symlink"):
        builder.build()
    assert builder.current is first
    assert not builder.output.exists()
    assert outside.read_text() == "outside"


@pytest.mark.parametrize("broken", ["missing-output", "stale-listing", "stale-search"])
def test_output_verification_keeps_last_good(workspace, broken):
    frontend, fake = workspace
    builder = fake.builder
    first = publish(builder)
    (frontend / "collections/vanishing.qmd").unlink()

    def break_output(output):
        if broken == "missing-output":
            (output / "collections.html").unlink()
        elif broken == "stale-listing":
            write(
                output,
                "collections.html",
                '<a href="collections/vanishing.html">old</a>',
            )
        else:
            write(output, "search.json", '[{"href":"/collections/vanishing.html#old"}]')

    fake.after_render = break_output
    with pytest.raises(ValueError, match="missing output|still references"):
        builder.build()
    assert builder.current is first
    assert not builder.output.exists()
    assert not (builder.project / ".quarto").exists()
