import json
import shutil
import threading
from contextlib import contextmanager
from html.parser import HTMLParser
from http.client import HTTPConnection
from urllib.parse import urlsplit

import pytest

from atlas import cms_preview_server as preview

STATUS = "/_atlas/preview/status"
EVENTS = "/_atlas/preview/events"
CLIENT = "/_atlas/preview/client.js"


@contextmanager
def connect(server):
    address = urlsplit(server.url)
    connection = HTTPConnection(address.hostname, address.port, timeout=3)
    try:
        yield connection
    finally:
        connection.close()


def request(connection, path, method="GET"):
    connection.request(method, path)
    with connection.getresponse() as response:
        return response.status, response.headers, response.read()


def read_status(connection):
    status, headers, body = request(connection, STATUS)
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert headers["Content-Type"] == "application/json"
    return json.loads(body)


def open_events(connection):
    connection.request("GET", EVENTS)
    response = connection.getresponse()
    assert response.status == 200
    assert response.headers["Content-Type"].startswith("text/event-stream")
    assert response.headers["Cache-Control"] == "no-store"
    return response


def read_event(response):
    assert response.readline() == b"event: status\n"
    line = response.readline()
    assert line.startswith(b"data: ")
    assert response.readline() == b"\n"
    return json.loads(line.removeprefix(b"data: "))


def snapshot(root, text):
    root.mkdir()
    (root / "index.html").write_text(f"<!doctype html><body>{text}</body>")
    return root


def client_revision(body):
    revisions = []

    class Scripts(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "script" and attrs.get("src") == CLIENT:
                revisions.append(attrs["data-revision"])

    Scripts().feed(body.decode())
    (revision,) = revisions
    return revision


def test_listener_serves_last_successful_snapshot_during_staging(tmp_path):
    with preview.PreviewServer(0) as server, connect(server) as connection:
        assert server.root is server.revision is None
        for path in ("/", "/posts/draft.html?show=draft", "/posts/draft"):
            status, headers, body = request(connection, path)
            assert status == 200
            assert headers["Cache-Control"] == "no-store"
            assert b"Building the Atlas preview" in body
            assert client_revision(body) == ""
        assert request(connection, "/missing.css")[0] == 404
        assert read_status(connection) == {
            "revision": None,
            "building": True,
            "error": None,
        }
        status, _, body = request(connection, "/atlas-preview-generation.json")
        assert status == 200 and json.loads(body) == {"generation": "building"}

        first = snapshot(tmp_path / "first", "First render")
        assert server.publish(first, "first") == "first"
        assert server.root == first.resolve()
        status, _, body = request(connection, "/")
        assert status == 200 and b"First render" in body
        assert client_revision(body) == "first"
        status, _, body = request(connection, "/atlas-preview-generation.json")
        assert status == 200 and json.loads(body) == {"generation": "first"}

        server.set_building(True)
        second = snapshot(tmp_path / "second", "Partial staging output")
        (second / "new.html").write_text("New page")
        for _ in range(3):
            assert b"First render" in request(connection, "/")[2]
            # A new connection can also reach the same listener during a build.
            with connect(server) as fresh:
                assert request(fresh, "/new.html")[0] == 404
                assert read_status(fresh)["building"]
        (second / "index.html").write_text("<body>Finished second render</body>")
        revision = server.publish(second)
        assert server.revision == revision != "first"
        assert server.root == second.resolve()
        status, _, body = request(connection, "/")
        assert status == 200 and b"Finished second render" in body
        assert client_revision(body) == revision
        assert request(connection, "/new.html")[0] == 200
        assert read_status(connection) == {
            "revision": revision,
            "building": False,
            "error": None,
        }
    assert first.is_dir() and second.is_dir()
    assert CLIENT not in (second / "index.html").read_text()


def test_retirement_waits_for_inflight_request_but_not_sse(tmp_path, monkeypatch):
    first = snapshot(tmp_path / "first", "Old response")
    second = snapshot(tmp_path / "second", "New response")
    entered = threading.Event()
    release = threading.Event()
    retired = threading.Event()
    retired_roots = []
    find_file = preview._find_file

    def pause_before_open(root, parts, trailing_slash):
        if root == first and parts == ["paused.html"]:
            entered.set()
            assert release.wait(3)
            parts = ["index.html"]
        return find_file(root, parts, trailing_slash)

    def retire(root):
        retired_roots.append(root)
        shutil.rmtree(root)
        retired.set()

    monkeypatch.setattr(preview, "_find_file", pause_before_open)
    with preview.PreviewServer(0, on_retire=retire) as server:
        with connect(server) as paused, connect(server) as streaming:
            server.publish(first, "old")
            with open_events(streaming) as events:
                assert read_event(events)["revision"] == "old"
                paused.request("GET", "/paused.html")
                try:
                    assert entered.wait(3)
                    server.publish(second, "new")
                    assert first.exists()
                    assert not retired.is_set()
                    with connect(server) as fresh:
                        assert b"New response" in request(fresh, "/")[2]
                    assert read_event(events)["revision"] == "new"
                finally:
                    release.set()
                with paused.getresponse() as response:
                    assert response.status == 200
                    body = response.read()
                    assert b"Old response" in body
                    assert client_revision(body) == "old"
                assert retired.wait(3)
                assert not first.exists()
                assert b"New response" in request(paused, "/")[2]
    assert retired_roots == [first]
    assert second.exists()


def test_idle_snapshot_retires_after_publication_is_visible(tmp_path):
    first = snapshot(tmp_path / "first", "First render")
    second = snapshot(tmp_path / "second", "Second render")
    retired = []

    def retire(root):
        with connect(server) as connection:
            retired.append((root, read_status(connection)["revision"]))

    with preview.PreviewServer(0, on_retire=retire) as server:
        server.publish(first, "old")
        server.publish(first, "same-root")
        assert retired == []
        server.publish(second, "new")
        assert retired == [(first, "new")]
    assert retired == [(first, "new")]
    assert second.is_dir()


def test_events_report_building_failure_and_publication(tmp_path):
    first = snapshot(tmp_path / "first", "Visible page")
    second = snapshot(tmp_path / "second", "Updated page")
    with preview.PreviewServer(0) as server:
        with connect(server) as streaming, connect(server) as connection:
            with open_events(streaming) as events:
                assert read_event(events) == read_status(connection)
                server.publish(first, "first")
                assert read_event(events) == {
                    "revision": "first",
                    "building": False,
                    "error": None,
                }
                server.set_building(True)
                assert read_event(events) == {
                    "revision": "first",
                    "building": True,
                    "error": None,
                }
                server.set_building(False, "Render failed\nTry again")
                assert read_event(events) == {
                    "revision": "first",
                    "building": False,
                    "error": "Render failed\nTry again",
                }
                assert b"Visible page" in request(connection, "/")[2]
                server.publish(second, "second")
                state = read_status(connection)
                assert read_event(events) == state
                assert state == {
                    "revision": "second",
                    "building": False,
                    "error": None,
                }


def test_missing_html_and_late_connection_use_document_revision(tmp_path):
    first = snapshot(tmp_path / "first", "First render")
    second = snapshot(tmp_path / "second", "Second render")
    (first / "posts").mkdir()
    (first / "posts" / "removed.html").write_text("About to be removed")
    (second / "collections.html").write_text("Collections still here")
    with preview.PreviewServer(0) as server, connect(server) as connection:
        server.publish(first, 'old"&')
        url = "/posts/removed.html?mode=draft#heading"
        status, _, body = request(connection, url)
        assert status == 200 and b"About to be removed" in body
        assert client_revision(body) == 'old"&'

        server.publish(second, "new")
        with connect(server) as streaming, open_events(streaming) as events:
            assert read_event(events)["revision"] != client_revision(body)
        status, headers, body = request(connection, url)
        assert status == 404
        assert headers["Cache-Control"] == "no-store"
        assert b'<a href="/collections.html">' in body
        assert client_revision(body) == "new"
        assert request(connection, "/collections.html")[0] == 200
        assert request(connection, "/")[0] == 200

        status, headers, script = request(connection, CLIENT)
        assert status == 200 and headers["Cache-Control"] == "no-store"
        assert headers["Content-Type"].startswith("text/javascript")
        assert b"document.currentScript.dataset.revision" in script
        assert b"window.location.reload()" in script
        assert b"pagehide" in script and b"event.persisted" in script
        for old_transport in (b"WebSocket", b"sessionStorage", b"fetch("):
            assert old_transport not in script


def test_static_files_directory_index_mime_and_head(tmp_path):
    root = snapshot(tmp_path / "root", "Home")
    snapshot(root / "nested", "Nested index")
    (root / "without-index").mkdir()
    (root / "without-index" / "not-listed.txt").write_text("Private listing")
    (root / "standalone.html").write_text("Extensionless URL")
    (root / "paper.pdf").write_bytes(b"%PDF-1.7\n")
    with preview.PreviewServer(0) as server, connect(server) as connection:
        server.publish(root)
        assert b"Nested index" in request(connection, "/nested/")[2]
        assert b"Extensionless URL" in request(connection, "/standalone")[2]
        status, _, body = request(connection, "/without-index/")
        assert status == 404 and b"not-listed.txt" not in body

        for path, mime in (
            ("/nested/", "text/html"),
            ("/paper.pdf", "application/pdf"),
            (STATUS, "application/json"),
            (CLIENT, "text/javascript"),
            ("/missing.html", "text/html"),
        ):
            expected, _, content = request(connection, path)
            status, headers, body = request(connection, path, "HEAD")
            assert status == expected and not body
            assert headers["Content-Type"].startswith(mime)
            assert int(headers["Content-Length"]) == len(content)

        status, headers, body = request(connection, EVENTS, "HEAD")
        assert status == 200 and not body
        assert headers["Content-Type"].startswith("text/event-stream")


@pytest.mark.parametrize(
    "path",
    [
        "/../outside.html",
        "/%2e%2e/outside.html",
        "/nested%2f..%2f..%2foutside.html",
        r"/nested%5c..%5coutside.html",
        "/.hidden.html",
        "/%2ehidden/index.html",
        "/escaped.html",
        "/escaped-dir/outside.html",
        "/hidden-alias.html",
        "/empty%00.html",
    ],
)
def test_unsafe_static_paths_are_denied(tmp_path, path):
    root = snapshot(tmp_path / "root", "Home")
    outside = tmp_path / "outside.html"
    outside.write_text("Must not be served")
    hidden = root / ".hidden.html"
    hidden.write_text("Must not be served")
    snapshot(root / ".hidden", "Must not be served")
    (root / "nested").mkdir()
    (root / "escaped.html").symlink_to(outside)
    (root / "escaped-dir").symlink_to(tmp_path, target_is_directory=True)
    (root / "hidden-alias.html").symlink_to(hidden)
    with preview.PreviewServer(0) as server, connect(server) as connection:
        server.publish(root, "safe")
        status, _, body = request(connection, path)
        assert status == 404 and b"Must not be served" not in body
        assert client_revision(body) == "safe"


def test_events_send_heartbeat(monkeypatch):
    monkeypatch.setattr(preview, "_HEARTBEAT_SECONDS", 0.05)
    with preview.PreviewServer(0) as server, connect(server) as streaming:
        with open_events(streaming) as events:
            assert read_event(events)["revision"] is None
            assert events.readline() == b": heartbeat\n"
            assert events.readline() == b"\n"


def test_close_ends_event_stream_and_idle_connections_and_releases_port(tmp_path):
    root = snapshot(tmp_path / "root", "Home")
    retired = []
    with preview.PreviewServer(0, on_retire=retired.append) as server:
        server.publish(root)
        with connect(server) as streaming, connect(server) as idle:
            with open_events(streaming) as events:
                assert read_event(events)["revision"] == server.revision
                assert request(idle, "/")[0] == 200
                server.close()
                assert events.read() == b""
                with pytest.raises(OSError):
                    request(idle, "/")
    assert retired == [] and root.exists()
    with preview.PreviewServer(urlsplit(server.url).port) as rebound:
        assert rebound.url == server.url
