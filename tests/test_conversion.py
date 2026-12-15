"""Integration checks using synthetic PDFs only; never touch E:/print inputs."""
import hashlib
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

import fitz
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pdf_usb_core import Monitor, convert_pdf, ConversionCancelled, SourceChanged, A4


def make_pdf(path, label="Test document", rotated=False):
    doc = fitz.open()
    p = doc.new_page(width=612, height=792)
    p.insert_text((25, 45), label, fontsize=22)
    p.draw_rect(fitz.Rect(15, 15, 597, 777), color=(0, .3, .8), width=2)
    p.insert_text((25, 760), "Bottom edge: preserve this text", fontsize=12)
    if rotated:
        p2 = doc.new_page(width=842, height=595)
        p2.insert_text((25, 35), "Landscape and rotated page", fontsize=18)
        p2.draw_rect(fitz.Rect(10, 10, 832, 585), color=(.8, .2, 0), width=3)
        p2.set_rotation(90)
    doc.save(path)
    doc.close()


class ConversionIntegration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pdf_usb_synthetic_test_")
        self.root = Path(self.temp.name).resolve()
        assert self.root.parent == Path(tempfile.gettempdir()).resolve()
        self.addCleanup(self.temp.cleanup)
        self.folder = self.root / "print"
        self.folder.mkdir()
        self.state = self.root / "state"
        self.opts = {"dpi": 72, "jpeg_quality": 85, "stable_seconds": .01, "poll_seconds": .01}

    def monitor(self, events=None):
        return Monitor(self.folder, self.state, (events or []).append, self.opts)

    def test_image_only_a4_and_original_preserved(self):
        source = self.folder / "中文文件.pdf"
        make_pdf(source, rotated=True)
        original = source.read_bytes()
        result = convert_pdf(source, self.folder / "USB_READY", self.opts)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(result["source_sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(result["pages"], 2)
        with fitz.open(result["pdf"]) as out:
            self.assertEqual(len(out), 2)
            for page in out:
                self.assertFalse(page.get_text().strip())
                self.assertEqual(len(page.get_images()), 1)
                self.assertAlmostEqual(page.rect.width, A4[0], places=2)
                self.assertAlmostEqual(page.rect.height, A4[1], places=2)
        self.assertEqual(Path(result["pdf"]).read_bytes()[:8], b"%PDF-1.4")
        for jpg in Path(result["jpg_folder"]).glob("*.jpg"):
            with Image.open(jpg) as image:
                self.assertEqual(image.mode, "RGB")
                self.assertEqual(image.size, (595, 842))
                self.assertEqual(image.info["dpi"], (72, 72))

    def test_monitor_skips_generated_and_is_idempotent(self):
        source = self.folder / "paper.pdf"
        make_pdf(source)
        make_pdf(self.folder / "paper_USB_print_300dpi.pdf")
        self.assertEqual(self.monitor().run_once()["converted"], 1)
        self.assertEqual(self.monitor().run_once()["converted"], 0)
        outputs = list((self.folder / "USB_READY").rglob("*.pdf"))
        self.assertEqual(len(outputs), 1)

    def test_updated_pdf_gets_new_version_and_keeps_previous(self):
        source = self.folder / "paper.pdf"
        make_pdf(source, "Version 1")
        self.monitor().run_once()
        old = next((self.folder / "USB_READY").rglob("*.pdf"))
        old_bytes = old.read_bytes()
        source.unlink()
        make_pdf(source, "A changed version 2")
        self.assertEqual(self.monitor().run_once()["converted"], 1)
        self.assertEqual(old.read_bytes(), old_bytes)
        self.assertEqual(len(list((self.folder / "USB_READY").rglob("*.pdf"))), 2)

    def test_missing_output_is_rebuilt(self):
        make_pdf(self.folder / "paper.pdf")
        self.monitor().run_once()
        old = next((self.folder / "USB_READY").rglob("*.pdf"))
        self.assertTrue(old.resolve().is_relative_to(self.root))
        old.unlink()
        self.assertEqual(self.monitor().run_once()["converted"], 1)

    def test_missing_jpg_is_rebuilt(self):
        make_pdf(self.folder / "paper.pdf")
        self.monitor().run_once()
        old = next((self.folder / "USB_READY").rglob("page_001.jpg"))
        self.assertTrue(old.resolve().is_relative_to(self.root))
        old.unlink()
        self.assertEqual(self.monitor().run_once()["converted"], 1)

    def test_bad_pdf_does_not_block_good_file(self):
        (self.folder / "bad.pdf").write_bytes(b"This is not a valid PDF")
        make_pdf(self.folder / "good.pdf")
        summary = self.monitor().run_once()
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(summary["converted"], 1)

    def test_cancel_removes_only_own_work_directory(self):
        source = self.folder / "paper.pdf"
        make_pdf(source, rotated=True)
        original = source.read_bytes()
        stop = threading.Event()
        def emit(event):
            stop.set()
        output = self.folder / "USB_READY"
        output.mkdir()
        marker = output / "do_not_remove.txt"
        marker.write_text("Keep", encoding="utf-8")
        with self.assertRaises(ConversionCancelled):
            convert_pdf(source, output, self.opts, emit, stop)
        self.assertEqual(source.read_bytes(), original)
        self.assertTrue(marker.exists())
        self.assertFalse(list(output.glob(".working-*")))
        self.assertFalse(list(output.rglob("*.pdf")))

    def test_source_updated_during_conversion_is_not_published(self):
        source = self.folder / "paper.pdf"
        make_pdf(source)
        def emit(event):
            source.write_bytes(source.read_bytes() + b"\n% source changed\n")
        output = self.folder / "USB_READY"
        with self.assertRaises(SourceChanged):
            convert_pdf(source, output, self.opts, emit)
        self.assertFalse(list(output.glob(".working-*")))
        self.assertFalse(list(output.rglob("*.pdf")))

    def test_simultaneous_monitor_is_rejected(self):
        first, second = self.monitor(), self.monitor()
        with first._exclusive():
            with self.assertRaises(RuntimeError):
                second.run_once()
        first._handler.close()

    def test_live_monitor_detects_new_and_updated_pdf(self):
        events = []
        monitor = Monitor(self.folder, self.state, events.append, self.opts)
        worker = threading.Thread(target=monitor.run_forever)
        worker.start()
        def wait_completed(count):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if sum(e.get("state") == "已完成" for e in events) >= count:
                    return
                time.sleep(.02)
            self.fail("Live monitor did not publish the expected update")
        try:
            source = self.folder / "live.pdf"
            make_pdf(source, "First arrival")
            wait_completed(1)
            source.write_bytes(source.read_bytes() + b"\n% a saved new version\n")
            wait_completed(2)
        finally:
            monitor.stop()
            worker.join(timeout=8)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(list((self.folder / "USB_READY").rglob("*.pdf"))), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
