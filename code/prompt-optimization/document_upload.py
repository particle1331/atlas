"""Import small UTF-8 documents selected through Flet's file picker."""

from __future__ import annotations

import asyncio
import shutil
from collections import Counter
from pathlib import Path
from tempfile import mkdtemp
from uuid import uuid4

import flet as ft
from flet_web.fastapi.flet_app import FletApp

from lab import LabError


MAX_FILES = 20
MAX_FILE_BYTES = 256 * 1024
UPLOAD_SECONDS = 120
EXTENSIONS = ("txt", "md")
_PICK_OPTIONS = {
    "dialog_title": "Upload documents",
    "file_type": ft.FilePickerFileType.CUSTOM,
    "allowed_extensions": list(EXTENSIONS),
    "allow_multiple": True,
    "cancel_upload_on_window_blur": False,
}


def _validate_selection(files):
    if not isinstance(files, list):
        raise LabError("Could not read the selected file list.")
    if len(files) > MAX_FILES:
        raise LabError(f"Select up to {MAX_FILES} files at a time.")
    for file in files:
        if not isinstance(file, ft.FilePickerFile):
            raise LabError("Could not read the selected file list.")
        name = file.name
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= 255
            or any(c in "/\\" or not c.isprintable() for c in name)
            or not Path(name).stem.strip()
        ):
            raise LabError("A selected file has an invalid name.")
        if Path(name).suffix.lower().removeprefix(".") not in EXTENSIONS:
            raise LabError(f"{name}: choose a .txt or .md file.")
        if type(file.size) is not int or file.size < 1:
            raise LabError(f"{name}: the file is empty or its size is unavailable.")
        if file.size > MAX_FILE_BYTES:
            raise LabError(f"{name}: files must be at most {MAX_FILE_BYTES // 1024} KiB.")


def _read_document(file, path):
    try:
        if not path or not Path(path).is_file():
            raise OSError
        with Path(path).open("rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
    except (OSError, ValueError) as exc:
        raise LabError(f"{file.name}: could not read the file.") from exc
    if len(data) > MAX_FILE_BYTES:
        raise LabError(f"{file.name}: files must be at most {MAX_FILE_BYTES // 1024} KiB.")
    if len(data) != file.size:
        raise LabError(f"{file.name}: file size changed; select it again.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise LabError(f"{file.name}: save the file as UTF-8 text.") from exc
    if "\0" in text:
        raise LabError(f"{file.name}: choose a plain text file.")
    if not text.strip():
        raise LabError(f"{file.name}: the file contains no text.")
    return {"title": Path(file.name).stem.strip(), "text": text}


class UploadDocuments:
    """Per-editor-session picker; upload_dir is the private Flet server directory."""

    def __init__(self, page, add_documents, on_success, on_error, *, upload_dir=None):
        self.page = page
        self.add_documents = add_documents
        self.on_success = on_success
        self.on_error = on_error
        self.upload_dir = Path(upload_dir) if upload_dir is not None else None
        # Page.web comes from the client. Only a native connection may supply a path.
        self._web = page.web or isinstance(page.session.connection, FletApp)
        self._busy = False
        self._terminal = None
        self._picker = ft.FilePicker(on_result=self._on_result, on_upload=self._on_upload)
        self.pick_action = ft.PickFiles(self._picker, **_PICK_OPTIONS)

    async def pick(self):
        await self._import_selection()

    async def _on_result(self, event):
        if event.files:
            await self._import_selection(event.files)

    async def _import_selection(self, files=None):
        if self._busy:
            self.on_error("A document upload is already in progress.")
            return
        self._busy = True
        try:
            if files is None:
                try:
                    files = await self._picker.pick_files(**_PICK_OPTIONS)
                except (OSError, RuntimeError, TimeoutError) as exc:
                    raise LabError("Could not open the document file picker.") from exc
            if not files:
                return
            _validate_selection(files)
            if self._web:
                documents = await self._upload_files(files)
            else:
                documents = [_read_document(file, file.path) for file in files]
            added = self.add_documents(documents)
        except LabError as exc:
            self.on_error(str(exc))
        else:
            self.on_success(added)
        finally:
            self._busy = False

    async def _on_upload(self, event):
        queue = self._terminal
        if (
            queue is not None
            and not queue.full()
            and isinstance(event.file_name, str)
            and (event.error or event.progress == 1)
        ):
            queue.put_nowait(event)

    async def _upload_files(self, files):
        if self.upload_dir is None:
            raise LabError("Browser uploads are not configured.")
        ids = [file.id for file in files]
        if any(type(i) is not int for i in ids) or len(set(ids)) != len(ids):
            raise LabError("Could not identify the selected files; select them again.")

        directory = None
        try:
            directory = Path(mkdtemp(dir=self.upload_dir))
            paths = [directory / uuid4().hex for _ in files]
            requests = [
                ft.FilePickerUploadFile(
                    id=file.id,
                    name=file.name,
                    upload_url=self.page.get_upload_url(
                        f"{directory.name}/{path.name}", UPLOAD_SECONDS
                    ),
                )
                for file, path in zip(files, paths, strict=True)
            ]
            self._terminal = asyncio.Queue(maxsize=len(files))
            pending = Counter(file.name for file in files)
            failed = None
            async with asyncio.timeout(UPLOAD_SECONDS):
                await self._picker.upload(requests)
                while pending:
                    event = await self._terminal.get()
                    name = event.file_name
                    if not pending[name]:
                        continue
                    pending[name] -= 1
                    if not pending[name]:
                        del pending[name]
                    if event.error and failed is None:
                        failed = name
            if failed is not None:
                raise LabError(f"{failed}: upload failed; select the files again.")
            return [
                _read_document(file, path)
                for file, path in zip(files, paths, strict=True)
            ]
        except TimeoutError as exc:
            raise LabError("Document upload timed out; select the files again.") from exc
        except (OSError, RuntimeError) as exc:
            raise LabError("Could not upload the selected files.") from exc
        finally:
            self._terminal = None
            if directory is not None:
                shutil.rmtree(directory, ignore_errors=True)
                # A late PUT can recreate the directory until the signed URLs expire.
                asyncio.get_running_loop().call_later(
                    UPLOAD_SECONDS + 1, shutil.rmtree, directory, True
                )
