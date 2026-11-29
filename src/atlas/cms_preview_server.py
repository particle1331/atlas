"""Serve immutable Atlas preview snapshots without restarting the listener."""

import json
import logging
import mimetypes
import os
import shutil
import socket
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote
from uuid import uuid4

_STATUS = "/_atlas/preview/status"
_EVENTS = "/_atlas/preview/events"
_CLIENT = "/_atlas/preview/client.js"
_HTML = "text/html; charset=utf-8"
_HEARTBEAT_SECONDS = 15
LOGGER = logging.getLogger(__name__)

_CLIENT_JS = f"""(() => {{
  const baseline = document.currentScript.dataset.revision;
  let events;
  function disconnect() {{
    events?.close();
    events = undefined;
  }}
  function connect() {{
    if (events) return;
    events = new EventSource("{_EVENTS}");
    events.addEventListener("status", event => {{
      if (event.target !== events) return;
      const {{revision}} = JSON.parse(event.data);
      if (revision && revision !== baseline) {{
        disconnect();
        window.location.reload();
      }}
    }});
  }}
  window.addEventListener("pagehide", disconnect);
  window.addEventListener("pageshow", event => {{
    if (event.persisted) connect();
  }});
  connect();
}})();
""".encode()


@dataclass(frozen=True)
class _Snapshot:
    root: Path
    revision: str


class PreviewServer:
    """Listen immediately and publish completed, immutable directories.

    Closing the server leaves the current directory to its owner. An optional
    retirement callback can run on the publishing thread or on the last
    request worker using a directory that has been replaced.
    """

    def __init__(
        self,
        port: int,
        *,
        host: str = "127.0.0.1",
        on_retire: Callable[[Path], None] | None = None,
    ):
        self._changed = threading.Condition()
        self._snapshot: _Snapshot | None = None
        self._readers: Counter[Path] = Counter()
        self._retiring: set[Path] = set()
        self._on_retire = on_retire
        self._building = True
        self._error: str | None = None
        self._closed = False
        self._http = _HTTPServer(host, port, self)
        url_host = f"[{host}]" if ":" in host else host
        self.url = f"http://{url_host}:{self._http.server_port}"
        self._thread = threading.Thread(
            target=self._http.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="atlas-preview",
            daemon=True,
        )
        self._thread.start()

    @property
    def root(self) -> Path | None:
        with self._changed:
            return self._snapshot.root if self._snapshot else None

    @property
    def revision(self) -> str | None:
        with self._changed:
            return self._snapshot.revision if self._snapshot else None

    def publish(self, root: Path, revision: str | None = None) -> str:
        """Publish a complete directory and clear any build status or error."""
        root = root.resolve(strict=True)
        if not root.is_dir():
            raise NotADirectoryError(root)
        snapshot = _Snapshot(root, revision or uuid4().hex)
        retired = None
        with self._changed:
            if self._closed:
                raise RuntimeError("Preview server is closed.")
            if root in self._retiring:
                raise ValueError(f"Preview snapshot is being retired: {root}")
            previous = self._snapshot
            self._snapshot = snapshot
            self._building = False
            self._error = None
            if self._on_retire and previous and previous.root != root:
                self._retiring.add(previous.root)
                if not self._readers[previous.root]:
                    retired = previous.root
            self._changed.notify_all()
        if retired is not None:
            self._retire(retired)
        return snapshot.revision

    def set_building(self, building: bool, error: str | None = None) -> None:
        with self._changed:
            self._building = building
            self._error = error
            self._changed.notify_all()

    def close(self) -> None:
        with self._changed:
            if self._closed:
                return
            self._closed = True
            self._changed.notify_all()
        self._http.shutdown()
        self._thread.join()
        self._http.server_close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @contextmanager
    def _capture(self) -> Iterator[_Snapshot | None]:
        with self._changed:
            snapshot = self._snapshot
            if snapshot:
                self._readers[snapshot.root] += 1
        try:
            yield snapshot
        finally:
            if snapshot:
                root = snapshot.root
                retired = False
                with self._changed:
                    self._readers[root] -= 1
                    if not self._readers[root]:
                        del self._readers[root]
                        retired = root in self._retiring
                if retired:
                    self._retire(root)

    def _retire(self, root: Path) -> None:
        try:
            if self._on_retire is not None:
                self._on_retire(root)
        except Exception:
            LOGGER.exception("Could not retire preview snapshot %s", root)
        finally:
            with self._changed:
                self._retiring.remove(root)

    def _status(self) -> dict:
        return {
            "revision": self._snapshot.revision if self._snapshot else None,
            "building": self._building,
            "error": self._error,
        }

    def _events(self) -> Iterator[bytes]:
        previous = None
        while True:
            with self._changed:
                self._changed.wait_for(
                    lambda: self._closed or self._status() != previous,
                    timeout=_HEARTBEAT_SECONDS,
                )
                if self._closed:
                    return
                status = self._status()
            if status == previous:
                yield b": heartbeat\n\n"
            else:
                previous = status
                yield b"event: status\ndata: " + json.dumps(status).encode() + b"\n\n"


class _HTTPServer(ThreadingHTTPServer):
    # Join request workers on close, after interrupting idle keep-alive sockets
    # and any clients that aren't reading an in-progress response.
    daemon_threads = False

    def __init__(self, host: str, port: int, preview: PreviewServer):
        self.preview = preview
        self.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        self._connections: set[socket.socket] = set()
        self._connections_lock = threading.Lock()
        super().__init__((host, port), _Handler)

    def process_request(self, request, client_address):
        with self._connections_lock:
            self._connections.add(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self._connections_lock:
                self._connections.discard(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._connections_lock:
                self._connections.discard(request)

    def server_close(self):
        with self._connections_lock:
            for request in self._connections:
                with suppress(OSError):
                    request.shutdown(socket.SHUT_RDWR)
        super().server_close()


def _resolve(root: Path, target: Path) -> Path | None:
    try:
        target = target.resolve()
        parts = target.relative_to(root).parts
    except (OSError, RuntimeError, ValueError):
        return None
    return None if any(part.startswith(".") for part in parts) else target


def _find_file(root: Path, parts: list[str], trailing_slash: bool) -> Path | None:
    requested = root.joinpath(*parts)
    target = _resolve(root, requested)
    if target is None:
        return None
    if target.is_dir():
        target = _resolve(root, target / "index.html")
    elif trailing_slash:
        return None
    elif not target.is_file() and parts and not requested.suffix:
        target = _resolve(root, requested.with_suffix(".html"))
    return target if target is not None and target.is_file() else None


def _with_client(body: bytes, snapshot: _Snapshot | None) -> bytes:
    revision = escape(snapshot.revision if snapshot else "")
    script = f'<script src="{_CLIENT}" data-revision="{revision}"></script>'.encode()
    end = body.lower().rfind(b"</body>")
    return body + script if end == -1 else body[:end] + script + body[end:]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _HTTPServer

    def log_message(self, *_):
        pass

    def handle(self):
        with suppress(ConnectionError, TimeoutError):
            super().handle()

    def do_GET(self):
        self._serve()

    def do_HEAD(self):
        self._serve()

    def _headers(
        self, status: int, content_type: str, *, length: int, cache: str
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(length))
        self.end_headers()

    def _body(self, status: int, content_type: str, body: bytes) -> None:
        self._headers(status, content_type, length=len(body), cache="no-store")
        if self.command != "HEAD":
            self.wfile.write(body)

    def _stream_events(self) -> None:
        # Bound the unframed event stream by closing this connection at EOF.
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            for event in self.server.preview._events():
                self.wfile.write(event)
                self.wfile.flush()

    def _serve(self) -> None:
        path = unquote(self.path.partition("?")[0].partition("#")[0])
        preview = self.server.preview
        if path == _STATUS:
            with preview._changed:
                body = json.dumps(preview._status()).encode()
            self._body(200, "application/json", body)
        elif path == "/atlas-preview-generation.json":
            # Let tabs from the previous preview implementation reload into
            # the SSE client. No marker file or polling is used by new pages.
            with preview._changed:
                body = json.dumps(
                    {"generation": preview._status()["revision"] or "building"}
                ).encode()
            self._body(200, "application/json", body)
        elif path == _EVENTS:
            self._stream_events()
        elif path == _CLIENT:
            self._body(200, "text/javascript; charset=utf-8", _CLIENT_JS)
        else:
            with preview._capture() as snapshot:
                self._serve_static(path, snapshot)

    def _serve_static(self, path: str, snapshot: _Snapshot | None) -> None:
        parts = [part for part in path.split("/") if part]
        if (
            not path.startswith("/")
            or "\\" in path
            or "\0" in path
            or any(part.startswith(".") for part in parts)
        ):
            self._not_found(snapshot)
            return
        if snapshot is None:
            suffix = Path(parts[-1]).suffix.lower() if parts else ""
            if path.endswith("/") or suffix in {"", ".html", ".htm"}:
                body = (
                    b"<!doctype html><html lang=en><title>Atlas preview</title>"
                    b"<body><h1>Building the Atlas preview</h1>"
                    b"<p>This page will reload when the first build is ready.</p>"
                    b"</body></html>"
                )
                self._body(200, _HTML, _with_client(body, snapshot))
                return
        elif self._serve_file(path, parts, snapshot):
            return
        self._not_found(snapshot)

    def _serve_file(self, path: str, parts: list[str], snapshot: _Snapshot) -> bool:
        try:
            target = _find_file(snapshot.root, parts, path.endswith("/"))
            if target is None:
                return False
            source = target.open("rb")
        except OSError:
            return False
        with source:
            mime, encoding = mimetypes.guess_file_type(target)
            if encoding or mime is None:
                mime = "application/octet-stream"
            if mime == "text/html":
                self._body(200, _HTML, _with_client(source.read(), snapshot))
            else:
                self._headers(
                    200,
                    mime,
                    length=os.fstat(source.fileno()).st_size,
                    cache="no-cache",
                )
                if self.command != "HEAD":
                    shutil.copyfileobj(source, self.wfile)
        return True

    def _not_found(self, snapshot: _Snapshot | None) -> None:
        body = (
            b"<!doctype html><html lang=en><title>Page not found</title>"
            b"<body><h1>Page not found</h1><p>This page may have been moved or removed."
            b' <a href="/collections.html">Browse collections</a>.</p></body></html>'
        )
        self._body(404, _HTML, _with_client(body, snapshot))
