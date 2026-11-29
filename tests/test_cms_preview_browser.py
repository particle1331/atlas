"""Opt-in end-to-end preview test with a paused real Quarto renderer."""

import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

import pytest
from test_cms import store, workspace  # noqa: F401

from atlas import cms_notebooks as nb


@pytest.mark.skipif(
    os.environ.get("ATLAS_BROWSER_TESTS") != "1",
    reason="Set ATLAS_BROWSER_TESTS=1 for the Quarto/Chromium preview test.",
)
def test_collection_deletion_keeps_preview_online_and_reloads_the_same_tab(store):
    playwright = pytest.importorskip("playwright.sync_api")
    quarto = shutil.which(os.environ.get("QUARTO", "quarto"))
    if quarto is None:
        pytest.skip("Quarto is required.")

    asset = store.path("frontend/assets/probe.txt")
    asset.parent.mkdir(exist_ok=True)
    asset.write_text("original asset")
    gate = store.root / "pause-render"
    started = store.root / "render-started"
    wrapper = store.root / "quarto-wrapper"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"if [ -f {shlex.quote(str(gate))} ] && "
        '[ "$PWD" = '
        f"{shlex.quote(str(store.root / '.atlas/cms/live-preview/project'))} ]; then\n"
        f"  touch {shlex.quote(str(started))}\n"
        f"  while [ -f {shlex.quote(str(gate))} ]; do sleep 0.1; done\n"
        "fi\n"
        f'exec {shlex.quote(quarto)} "$@"\n'
    )
    wrapper.chmod(0o755)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    command = [
        sys.executable,
        "-c",
        "from atlas.cli import main; main()",
        "cms",
        "--root",
        str(store.root),
    ]
    log = store.root / "preview.log"

    def get(path):
        with urlopen(origin + path, timeout=3) as response:
            return response.read().decode()

    def status():
        return json.loads(get("/_atlas/preview/status"))

    def wait_for(condition):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            assert process.poll() is None, log.read_text()
            try:
                if condition():
                    return
            except URLError:
                pass
            time.sleep(0.1)
        pytest.fail(log.read_text())

    with log.open("w") as output:
        process = subprocess.Popen(
            [*command, "preview", "--port", str(port), "--no-browser"],
            env={**os.environ, "QUARTO": str(wrapper)},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for(lambda: status()["revision"])
            original = status()["revision"]
            with playwright.sync_playwright() as runtime:
                browser = runtime.chromium.launch(
                    executable_path=os.environ.get("ATLAS_CHROMIUM"),
                    args=["--no-sandbox"],
                )
                page = browser.new_page()
                url = origin + "/collections.html?preview=1#listing"
                page.goto(url)
                page.locator('a[href$="guide.html"]').first.wait_for()

                gate.touch()
                subprocess.run(
                    [*command, "collection", "rm", "collection/guide", "--yes"],
                    check=True,
                    capture_output=True,
                )
                wait_for(started.exists)
                assert status()["building"]
                for _ in range(5):
                    assert "Guide" in get("/collections/guide.html")
                    assert "guide.html" in get("/collections.html")
                    assert get("/assets/probe.txt") == "original asset"
                    assert status()["revision"] == original
                    time.sleep(0.1)

                # A second save made while the first render is blocked must
                # also publish, without losing the collection deletion.
                store.path("content/posts/example.ipynb").write_bytes(
                    nb.dump(nb.notebook("Saved during render"))
                )
                gate.unlink()
                page.locator('a[href$="guide.html"]').first.wait_for(
                    state="detached", timeout=90000
                )
                assert page.url == url
                with pytest.raises(URLError) as error:
                    get("/collections/guide.html")
                assert error.value.code == 404
                wait_for(lambda: "Saved during render" in get("/posts/example.html"))
                assert "guide.html" not in get("/collections.html")
                assert "guide.html" not in get("/search.json")

                revision = status()["revision"]
                # Damage an existing projected source instead of adding
                # an orphan record the CMS would correctly ignore.
                notebook = store.path("content/posts/example.ipynb")
                saved = notebook.read_bytes()
                notebook.write_text("{not a notebook")
                wait_for(lambda: status()["error"])
                assert status()["revision"] == revision
                assert "Saved during render" in get("/posts/example.html")
                notebook.write_bytes(saved)
                wait_for(lambda: not status()["error"] and not status()["building"])
                browser.close()
        finally:
            gate.unlink(missing_ok=True)
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
                process.wait(timeout=20)
