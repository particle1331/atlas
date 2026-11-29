import signal
from types import SimpleNamespace

import pytest
from test_cms import invoke, store, workspace  # noqa: F401

from atlas import cms


def test_live_preview_debounces_edits_and_keeps_last_good_on_failure(
    store, monkeypatch
):
    watched = store.path("content/resume.yaml")
    tick = 0
    published = []
    errors = []
    prepared = []

    class Server:
        url = "http://127.0.0.1:9999"

        def __init__(self, port, *, on_retire):
            assert port == 9999

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def publish(self, root, revision):
            published.append(revision)

        def set_building(self, building, error=None):
            if error:
                errors.append(error)

    class Builder:
        current = SimpleNamespace(root=store.root, revision="cached")

        def __init__(self, actual, executable, runner, *, source_browser):
            assert actual.root == store.root
            assert not source_browser
            assert runner is cms.run_preview_render

        def build(self):
            if len(prepared) == 1:
                raise OSError("render failed")
            if len(prepared) == 2:
                watched.write_text("save during render")
            return SimpleNamespace(root=store.root, revision=str(len(prepared)))

        def commit(self, candidate):
            self.current = candidate
            return candidate

        def retire(self, path):
            pass

    def prepare(
        actual, executable, preview, *, watch_snapshot, source_browser, pdf_runner
    ):
        assert preview and not source_browser
        assert pdf_runner is cms.run_preview_render
        prepared.append((tick, watched.read_text()))

    def sleep(_):
        nonlocal tick
        tick += 1
        if tick in (1, 2):
            watched.write_text(f"save {tick}")
        if tick == 10:
            raise KeyboardInterrupt

    monkeypatch.setattr(cms, "PreviewServer", Server)
    monkeypatch.setattr(cms, "PreviewBuilder", Builder)
    monkeypatch.setattr(cms, "prepare_site", prepare)
    monkeypatch.setattr(cms.time, "sleep", sleep)
    monkeypatch.setattr(cms.time, "monotonic", lambda: tick * 0.25)
    monkeypatch.setattr(cms, "quarto_executable", lambda: "/bin/quarto")
    invoke(
        store,
        "preview",
        "--port",
        "9999",
        "--no-browser",
        "--no-source-browser",
        code=130,
    )

    assert errors == ["render failed"]
    assert published == ["cached", "2", "3"]
    assert prepared[1:] == [(4, "save 2"), (7, "save during render")]


@pytest.mark.parametrize("termination", [signal.SIGTERM, signal.SIGHUP])
@pytest.mark.parametrize("phase", ["spawn", "wait"])
def test_signal_during_render_stops_worker_and_restores_handler(
    store, monkeypatch, termination, phase
):
    original = signal.getsignal(termination)
    stopped = []

    class Process:
        def wait(self):
            if phase == "wait":
                signal.getsignal(termination)(termination, None)
            return 0

    process = Process()

    def spawn(*args, **kwargs):
        if phase == "spawn":
            signal.getsignal(termination)(termination, None)
        return process

    monkeypatch.setattr(cms.subprocess, "Popen", spawn)
    monkeypatch.setattr(cms, "stop_preview", stopped.append)
    with pytest.raises(SystemExit) as error, cms.preview_signals():
        cms.run_preview_render(["quarto", "render"], store.root)
    assert error.value.code == 128 + termination
    assert stopped == [process]
    assert signal.getsignal(termination) == original
