import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from PIL import Image, ImageOps
import zxingcpp as zx
from deluxe_label import (
    Media,
    Design,
    prepare,
    export,
    load,
    save,
    records,
    render,
    dispatch,
)

READY = b"\x02030,0,0,0314,000,0,0,0,000,0,0,0\x03\r\n\x02000,0,0,0,0,2,3,0,00000000,1,000\x03\r\n\x021234,0\x03\r\n"


class Labels(unittest.TestCase):
    def test_layout(self):
        for mode in ("best", "header", "uniform", "wrap", "custom"):
            for rotation in (0, 90, 180, 270):
                m = Media()
                proof, job = prepare(
                    m, Design(text="Hello\nLab", mode=mode, rotation=rotation), [{}], 2
                )[0]
                self.assertEqual(proof.image.size, (456, 253))
                self.assertEqual(proof.image.mode, "1")
                x, y, r, b = ImageOps.invert(proof.image.convert("L")).getbbox()
                self.assertTrue(x >= 8 and y >= 8 and r <= 448 and b <= 245)
                self.assertIn(b"^LT68^MN", job)
                self.assertIn(b"^PQ2", job)

    def test_saved_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stock.json"
            for top in (40, 64, 75):
                path.write_text(json.dumps({"media": {"top": top}}))
                self.assertEqual(load(path)[0].top, 68 if top in (40, 64) else top)
            path.write_text(json.dumps({"media": {"width": 400, "top": 40}}))
            self.assertEqual(load(path)[0].top, 40)
            save(path, Media(), Design())
            self.assertNotIn("top", json.loads(path.read_text())["media"])
            self.assertEqual(load(path)[0], Media())
            save(path, Media(top=40), Design())
            self.assertEqual(load(path)[0].top, 40)

    def test_size(self):
        self.assertEqual(Media.measured("2x1", 300), Media(600, 300, 300, top=0))
        self.assertEqual(Media.measured("25.4x25.4mm").height, 203)
        with self.assertRaisesRegex(ValueError, "overflows"):
            render(Media(), Design(text="x" * 200))
        self.assertTrue(render(Media(), Design(text="Hi", font="missing.ttf")).warning)

    def test_codes(self):
        for code in ("128", "native128", "qr", "matrix"):
            proof, job = prepare(
                Media(), Design(text="Lot", code=code, data="AB1234"), [{}]
            )[0]
            self.assertEqual(zx.read_barcode(proof.image.convert("L")).text, "AB1234")
            self.assertEqual(b"^BCN" in job, code == "native128")
        with self.assertRaises(ValueError):
            render(Media(), Design(code="native128", data="^XZ"))

    def test_bitmap_roundtrip(self):
        for width in (455, 456):
            proof, job = prepare(
                Media(width=width),
                Design(text="Hello", border="rounded", icon="cake"),
                [{}],
            )[0]
            stride = (width + 7) // 8
            data = job.split(b"^GFA,")[1].split(b"^FS")[0].split(b",", 3)[3]
            rows = []
            while data:
                if data[:1] in (b",", b":"):
                    rows.append(rows[-1] if data[:1] == b":" else bytes(stride))
                    data = data[1:]
                else:
                    rows.append(bytes.fromhex(data[: stride * 2].decode()))
                    data = data[stride * 2 :]
            self.assertEqual(len(rows), 253)
            self.assertEqual(
                ImageOps.invert(
                    Image.frombytes("1", (width, 253), b"".join(rows))
                ).tobytes(),
                proof.image.tobytes(),
            )

    @patch("socket.create_connection", side_effect=AssertionError)
    def test_files(self, connect):
        import openpyxl

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "rows.csv").write_text("Item\nA\nB\n")
            book = openpyxl.Workbook()
            for item in ["Item", "A", "B"]:
                book.active.append([item])
            book.save(p / "rows.xlsx")
            rows = records(p / "rows.csv")
            self.assertEqual(rows, records(p / "rows.xlsx"))
            save(
                p / "nested" / "test.json",
                Media(),
                Design(
                    text="{Item} {DATE}\n{TIME}",
                    code="native128",
                    data="{Item}{SEQ:009}",
                ),
            )
            batch = prepare(*load(p / "nested" / "test.json"), rows)
            export(batch, p / "job")
            self.assertTrue((p / "job-002.png").exists())
            self.assertIn(b"^FDB010", (p / "job.zpl").read_bytes())
            (p / "art.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12"><circle cx="6" cy="6" r="5"/></svg>'
            )
            for name in ("art.svg", "job-002.png"):
                self.assertEqual(
                    render(
                        Media(), Design(icon=str(p / name), dither=True)
                    ).image.getextrema(),
                    (0, 255),
                )
            connect.assert_not_called()

    def test_editor(self):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from labels.editor import QApplication, Window

        app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        args = (
            Media(),
            Design(text="Hello"),
            argparse.Namespace(ip="localhost", copies=1, timeout=3, dry_run=True),
            [{}],
            Path(tmp.name) / "local" / "studio.ini",
        )
        win = Window(*args)
        self.assertTrue(win.output.isEnabled())
        self.assertFalse(win.send.isEnabled())
        win.text.setPlainText("W" * 200)
        win.preview()
        self.assertFalse(win.output.isEnabled())
        win.fields["top"].setValue(79)
        win.populate(Media(width=400, top=10))
        win.fields["top"].setValue(12)
        win.close()
        reopened = Window(*args)
        self.assertEqual(reopened.fields["top"].value(), 79)
        self.assertIn(b"^LT79^MN", reopened.batch[0][1])
        reopened.close()


@patch("labels.zebra.time.sleep")
@patch("socket.create_connection")
class Printer(unittest.TestCase):
    def test_block(self, connect, sleep):
        sock = connect.return_value.__enter__.return_value
        for old, new in [
            (b"030,0,0", b"030,1,0"),
            (b"030,0,0", b"030,0,1"),
            (b"000,0,0,0,0,2", b"000,0,1,0,0,2"),
            (b"000,0,0,0,0,2", b"000,0,0,1,1,2"),
        ]:
            sock.recv.return_value = READY.replace(old, new)
            with self.assertRaises(ValueError):
                dispatch([b"test"])
            sock.send.assert_not_called()

    def test_retry(self, connect, sleep):
        first, second = MagicMock(), MagicMock()
        connect.side_effect = [TimeoutError(), first, second]
        for c in (first, second):
            c.__enter__.return_value.recv.side_effect = [READY[:12], READY[12:]]
        first.__enter__.return_value.send.side_effect = [1, OSError()]
        second.__enter__.return_value.send.return_value = 1
        dispatch([b"a", b"b"])
        second.__enter__.return_value.send.assert_called_once_with(b"b")

    def test_partial(self, connect, sleep):
        sock = connect.return_value.__enter__.return_value
        sock.recv.return_value = READY
        sock.send.return_value = 1
        sock.sendall.side_effect = [None, TimeoutError()]
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            dispatch([b"ab"])
        self.assertEqual(connect.call_count, 1)
