"""Integration checks using synthetic PDFs only in temporary directories."""
import hashlib
from contextlib import closing
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

import fitz
from PIL import Image, ImageChops, ImageStat
import pypdfium2 as pdfium

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pdf_usb_core import (Monitor, convert_pdf, ConversionCancelled, SourceChanged,
                          A4, PRINT_FOLDER, FORMAT_VERSION)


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
        self.assertEqual(Path(result["pdf"]).parent, self.folder / "USB_READY" / PRINT_FOLDER)
        self.assertNotIn("jpg_folder", result)
        self.assertFalse(list((self.folder / "USB_READY").rglob("*.jpg")))
        self.assertFalse(list((self.folder / "USB_READY").glob(".working-*")))
        with fitz.open(result["pdf"]) as out:
            for page in out:
                embedded = out.extract_image(page.get_images()[0][0])
                self.assertEqual(embedded["ext"], "jpeg")
                image = Image.open(io.BytesIO(embedded["image"]))
                self.assertEqual(image.mode, "RGB")
                self.assertEqual(image.size, (595, 842))
                self.assertEqual(image.info["dpi"], (72, 72))
                image.close()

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

    def test_pdf_only_output_does_not_trigger_reconversion(self):
        make_pdf(self.folder / "paper.pdf")
        self.monitor().run_once()
        self.assertFalse(list((self.folder / "USB_READY").rglob("*.jpg")))
        self.assertEqual(self.monitor().run_once()["converted"], 0)

    def test_version_one_record_and_outputs_remain_untouched(self):
        source = self.folder / "paper.pdf"
        make_pdf(source)
        old = self.folder / "USB_READY" / "paper" / "old_version"
        old.mkdir(parents=True)
        old_pdf = old / "paper_USB_print_300dpi.pdf"
        old_pdf.write_bytes(b"Preserve version one PDF")
        old_jpg = old / "JPG"
        old_jpg.mkdir()
        (old_jpg / "page_001.jpg").write_bytes(b"Preserve version one JPG")
        self.state.mkdir()
        record = {"source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                  "dpi": 72, "jpeg_quality": 85, "format_version": 1,
                  "pdf": str(old_pdf), "jpg_folder": str(old_jpg), "pages": 1}
        (self.state / "processed.json").write_text(json.dumps({"files": {str(source).casefold(): record}}))
        self.assertEqual(self.monitor().run_once()["converted"], 1)
        self.assertEqual(old_pdf.read_bytes(), b"Preserve version one PDF")
        self.assertEqual((old_jpg / "page_001.jpg").read_bytes(), b"Preserve version one JPG")
        self.assertEqual(len(list((self.folder / "USB_READY" / PRINT_FOLDER).glob("*.pdf"))), 1)

    def test_long_similar_names_and_force_do_not_overwrite(self):
        first = self.folder / (("x" * 100) + "a.pdf")
        second = self.folder / (("x" * 100) + "b.pdf")
        make_pdf(first, "First file")
        make_pdf(second, "Second file")
        a = convert_pdf(first, self.folder / "USB_READY", self.opts)
        original = Path(a["pdf"]).read_bytes()
        b = convert_pdf(second, self.folder / "USB_READY", self.opts)
        c = convert_pdf(first, self.folder / "USB_READY", self.opts)
        self.assertEqual(len({a["pdf"], b["pdf"], c["pdf"]}), 3)
        self.assertEqual(Path(a["pdf"]).read_bytes(), original)

    @unittest.skipUnless(Path("C:/Windows/Fonts/simkai.ttf").is_file(), "Requires Windows KaiTi")
    def test_unembedded_kaiti_uses_pdfium_not_mupdf_fallback(self):
        # A synthetic title mixes embedded and unembedded KaiTi, without invoices.
        source = self.folder / "font_regression.pdf"
        doc = fitz.open()
        page = doc.new_page(width=420, height=160)
        page.insert_font(fontname="EmbeddedKaiTi", fontfile="C:/Windows/Fonts/simkai.ttf")
        page.insert_text((20, 70), "电子发票（", fontsize=26, fontname="EmbeddedKaiTi")
        page.insert_text((228, 70), "发票）", fontsize=26, fontname="EmbeddedKaiTi")
        descriptor, cid, font = (doc.get_new_xref() for _ in range(3))
        doc.update_object(descriptor, "<< /Type /FontDescriptor /FontName /KaiTi /Flags 32 /FontBBox [-46 -183 1031 859] /Ascent 859 /Descent -140 /CapHeight 687 /StemV 0 /ItalicAngle 0 >>")
        doc.update_object(cid, f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /KaiTi /CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 2 >> /FontDescriptor {descriptor} 0 R /DW 1000 >>")
        doc.update_object(font, f"<< /Type /Font /Subtype /Type0 /BaseFont /KaiTi /Encoding /GBK-EUC-H /DescendantFonts [{cid} 0 R] >>")
        resources = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        doc.xref_set_key(resources, "Font/MissingKaiTi", f"{font} 0 R")
        stream = doc.get_new_xref()
        doc.update_object(stream, "<< >>")
        doc.update_stream(stream, b"BT /MissingKaiTi 26 Tf 1 0 0 1 176 90 Tm <C6D5CDA8> Tj ET")
        doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{x} 0 R" for x in page.get_contents() + [stream]) + "]")
        doc.save(source)
        doc.close()
        result = convert_pdf(source, self.folder / "USB_READY", {**self.opts, "dpi": 144, "jpeg_quality": 95})
        with fitz.open(result["pdf"]) as out:
            embedded = out.extract_image(out[0].get_images()[0][0])["image"]
        with Image.open(io.BytesIO(embedded)) as actual:
            w, h = actual.size
            scale = w / 420
            with pdfium.PdfDocument(str(source)) as original:
                with closing(original[0]) as original_page:
                    with closing(original_page.render(scale=scale)) as bitmap:
                        expected = bitmap.to_pil().convert("RGB")
            box = (round(175 * scale), round(43 * scale), round(230 * scale), round(73 * scale))
            actual_box = (box[0], box[1] + (h - expected.height) // 2,
                          box[2], box[3] + (h - expected.height) // 2)
            error = sum(ImageStat.Stat(ImageChops.difference(expected.crop(box), actual.crop(actual_box))).mean) / 3
            self.assertLess(error, 4, "Unembedded KaiTi must keep PDFium glyph shapes")
            expected.close()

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
