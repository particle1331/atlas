import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import flet as ft
from flet_web.fastapi.flet_app import FletApp

from document_upload import MAX_FILE_BYTES, MAX_FILES, UploadDocuments
from lab import LabError


class DocumentUploadTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.add = Mock(side_effect=lambda documents: documents)
        self.success = Mock()
        self.error = Mock()

    def uploader(self, *, http=False):
        # An HTTP client can claim to be native; server transport still controls reads.
        connection = object.__new__(FletApp) if http else object()
        page = SimpleNamespace(
            web=False, session=SimpleNamespace(connection=connection),
            get_upload_url=Mock(side_effect=lambda name, _: name),
        )
        return UploadDocuments(
            page, self.add, self.success, self.error, upload_dir=self.directory
        )

    def local_file(self, name, data, *, size=None, id=1):
        path = self.directory / name
        path.write_bytes(data)
        return ft.FilePickerFile(id=id, name=name, size=size or len(data), path=str(path))

    async def test_native_picker_imports_multiple_files_in_order(self):
        uploader = self.uploader()
        files = [
            self.local_file("First.MD", b"\xef\xbb\xbf# Original\r\n"),
            self.local_file("Second.txt", "A transcript: café\n".encode(), id=2),
        ]
        picker = AsyncMock(return_value=files)
        with patch.object(ft.FilePicker, "pick_files", picker):
            await uploader.pick()

        options = picker.await_args.kwargs
        self.assertTrue(options["allow_multiple"])
        self.assertEqual(options["allowed_extensions"], ["txt", "md"])
        expected = [
            {"title": "First", "text": "# Original\r\n"},
            {"title": "Second", "text": "A transcript: café\n"},
        ]
        self.add.assert_called_once_with(expected)
        self.success.assert_called_once_with(expected)
        self.error.assert_not_called()

    async def test_cancel_and_rejected_batches_do_not_import_any_files(self):
        uploader = self.uploader()
        valid = self.local_file("Good.txt", b"complete")
        cases = [
            ([], None),
            ([valid] * (MAX_FILES + 1), "up to 20 files"),
            ([valid, ft.FilePickerFile(2, "../bad.txt", 1)], "invalid name"),
            ([valid, ft.FilePickerFile(2, "archive.zip", 1)], "choose a .txt or .md"),
            ([valid, ft.FilePickerFile(2, "big.md", MAX_FILE_BYTES + 1)], "256 KiB"),
            ([valid, self.local_file("actual.md", b"x" * (MAX_FILE_BYTES + 1), size=1)], "256 KiB"),
            ([valid, self.local_file("broken.txt", b"\xff")], "UTF-8"),
            ([valid, self.local_file("spaces.txt", b"\r\n \t")], "contains no text"),
        ]
        for files, error in cases:
            with self.subTest(error=error), patch.object(
                ft.FilePicker, "pick_files", AsyncMock(return_value=files)
            ):
                self.error.reset_mock()
                await uploader.pick()
                if error:
                    self.assertIn(error, self.error.call_args.args[0])
                else:
                    self.error.assert_not_called()
        self.add.assert_not_called()
        self.success.assert_not_called()

    async def test_browser_waits_for_all_uploads_uses_unique_paths_and_cleans_up(self):
        uploader = self.uploader(http=True)
        files = [
            ft.FilePickerFile(9, "Same.txt", 5, path="/not/read/from/browser"),
            ft.FilePickerFile(6, "Same.txt", 6, path="/not/read/from/browser"),
        ]
        requested = asyncio.Future()

        async def upload(_, requests):
            requested.set_result(requests)

        with patch.object(ft.FilePicker, "upload", upload):
            task = asyncio.create_task(uploader._on_result(SimpleNamespace(files=files)))
            requests = await asyncio.wait_for(requested, 1)
            self.assertEqual([request.id for request in requests], [9, 6])
            first, second = [self.directory / request.upload_url for request in requests]
            self.assertNotEqual(first, second)
            self.assertEqual(first.parent, second.parent)
            self.assertNotIn("Same.txt", first.parts)
            first.write_bytes(b"first")
            await uploader._on_upload(SimpleNamespace(file_name="Same.txt", progress=1, error=None))
            await asyncio.sleep(0)
            self.add.assert_not_called()
            second.write_bytes(b"second")
            await uploader._on_upload(SimpleNamespace(file_name="Same.txt", progress=1, error=None))
            await asyncio.wait_for(task, 1)

        self.add.assert_called_once_with([
            {"title": "Same", "text": "first"},
            {"title": "Same", "text": "second"},
        ])
        self.success.assert_called_once()
        self.error.assert_not_called()
        self.assertEqual(list(self.directory.iterdir()), [])

    async def test_browser_transfer_failure_does_not_import_and_cleans_up(self):
        uploader = self.uploader(http=True)
        files = [ft.FilePickerFile(1, "Report.md", 6)]

        async def upload(_, requests):
            (self.directory / requests[0].upload_url).write_bytes(b"partial")
            await uploader._on_upload(SimpleNamespace(
                file_name="Report.md", progress=None, error="Internal transfer error"
            ))

        with patch.object(ft.FilePicker, "upload", upload):
            await uploader._on_result(SimpleNamespace(files=files))
        self.error.assert_called_once_with("Report.md: upload failed; select the files again.")
        self.add.assert_not_called()
        self.assertEqual(list(self.directory.iterdir()), [])

    async def test_browser_timeout_cleans_up_and_allows_retry(self):
        uploader = self.uploader(http=True)
        files = [ft.FilePickerFile(1, "Report.md", 6)]

        with patch("document_upload.UPLOAD_SECONDS", 0.01), patch.object(
            ft.FilePicker, "upload", AsyncMock()
        ):
            await uploader._on_result(SimpleNamespace(files=files))
            await uploader._on_result(SimpleNamespace(files=files))
        self.assertEqual(self.error.call_count, 2)
        self.assertIn("timed out", self.error.call_args.args[0])
        self.add.assert_not_called()
        self.assertEqual(list(self.directory.iterdir()), [])

    async def test_backend_denial_is_reported_without_success_callback(self):
        uploader = self.uploader()
        self.add.side_effect = LabError("This action is available only to editors.")
        with patch.object(
            ft.FilePicker, "pick_files",
            AsyncMock(return_value=[self.local_file("Report.md", b"report")]),
        ):
            await uploader.pick()
        self.error.assert_called_once_with("This action is available only to editors.")
        self.success.assert_not_called()
