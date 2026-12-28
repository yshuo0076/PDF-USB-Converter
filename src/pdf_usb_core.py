"""Local, non-destructive PDF raster conversion and folder monitoring."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone, timedelta
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import shutil
import threading
import time
import uuid

import fitz
import pypdfium2 as pdfium
from PIL import Image
from reportlab import rl_config
from reportlab.pdfgen import canvas

DEFAULT_OPTIONS = {
    "dpi": 300,
    "jpeg_quality": 95,
    "stable_seconds": 3.0,
    "poll_seconds": 2.0,
}
A4 = (595.2755905511812, 841.8897637795277)
GENERATED_NAME = re.compile(r"_USB_print_\d+dpi(?:_\d+)?$", re.I)
FORMAT_VERSION = 2
RENDERER = "pdfium"
PRINT_FOLDER = "待打印PDF"


class ConversionCancelled(Exception):
    pass


class SourceChanged(Exception):
    pass


def _signature(path: Path) -> tuple[int, int]:
    st = path.stat()
    return st.st_size, st.st_mtime_ns


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def _safe_remove_stage(path: Path, output_root: Path) -> None:
    """Only our unique work directory directly under the verified output root."""
    resolved, base = path.resolve(), output_root.resolve()
    if resolved.parent != base or not resolved.name.startswith(".working-"):
        raise RuntimeError("拒绝清理输出目录以外的路径")
    if resolved.exists():
        shutil.rmtree(resolved)


def _check_stop(stop_event: threading.Event | None) -> None:
    if stop_event is not None and stop_event.is_set():
        raise ConversionCancelled("已停止转换；原文件和已完成结果保持不变")


def convert_pdf(source: Path, output_root: Path, options: dict | None = None,
                emit=None, stop_event: threading.Event | None = None) -> dict:
    """Convert a stable snapshot, publish a new version only after validation."""
    source, output_root = Path(source).resolve(), Path(output_root).resolve()
    opts = {**DEFAULT_OPTIONS, **(options or {})}
    dpi, quality = int(opts["dpi"]), int(opts["jpeg_quality"])
    if not 72 <= dpi <= 600 or not 50 <= quality <= 100:
        raise ValueError("分辨率须为72–600 dpi，JPEG质量须为50–100")
    sig = _signature(source)
    if sig[0] == 0:
        raise ValueError("PDF文件为空")
    original = source.read_bytes()
    if _signature(source) != sig:
        raise SourceChanged("PDF仍在写入，稍后自动重试")
    digest = hashlib.sha256(original).hexdigest()
    _check_stop(stop_event)
    output_root.mkdir(parents=True, exist_ok=True)
    stage = output_root / (".working-" + uuid.uuid4().hex)
    stage.mkdir()
    safe_stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", source.stem).rstrip(" .")[:100] or "document"
    if safe_stem.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        safe_stem = "document_" + safe_stem
    pdf_name = f"{safe_stem}_USB_print_{dpi}dpi.pdf"
    jpgs = stage / "JPG"
    jpgs.mkdir()
    width, height = round(A4[0] / 72 * dpi), round(A4[1] / 72 * dpi)
    report = {"source": str(source), "source_sha256": digest, "dpi": dpi,
              "jpeg_quality": quality, "format_version": FORMAT_VERSION,
              "renderer": RENDERER}
    try:
        with fitz.open(stream=original, filetype="pdf") as metadata:
            if metadata.needs_pass:
                raise ValueError("PDF需要密码，请先另存为无需密码的版本")
            if not len(metadata):
                raise ValueError("PDF没有页面")
        with pdfium.PdfDocument(original) as doc:
            doc.init_forms()
            # Direct JPEG streams reduce size; no ASCII85 wrapper or live fonts.
            rl_config.useA85 = 0
            out = canvas.Canvas(str(stage / pdf_name), pagesize=A4,
                                pageCompression=1, pdfVersion=(1, 4))
            out.setTitle(source.stem + " - USB image print edition")
            out.setAuthor("")
            for i in range(len(doc)):
                _check_stop(stop_event)
                # PDFium resolves unembedded Windows CJK fonts, including KaiTi.
                # Render the original page as a whole; never OCR or re-typeset it.
                with closing(doc[i]) as page:
                    pw, ph = page.get_size()
                    if pw <= 0 or ph <= 0:
                        raise ValueError("PDF页面尺寸无效")
                    render_scale = min(width / pw, height / ph)
                    with closing(page.render(scale=render_scale, draw_annots=True,
                                             fill_color=(255, 255, 255, 255))) as bitmap:
                        with bitmap.to_pil() as rendered:
                            im = rendered.convert("RGB")
                try:
                    factor = min(width / im.width, height / im.height)
                    target = (max(1, round(im.width * factor)), max(1, round(im.height * factor)))
                    if im.size != target:
                        resized = im.resize(target, Image.Resampling.LANCZOS)
                        im.close()
                        im = resized
                    with Image.new("RGB", (width, height), "white") as sheet:
                        sheet.paste(im, ((width - target[0]) // 2, (height - target[1]) // 2))
                        jpg = jpgs / f"page_{i + 1:03d}.jpg"
                        sheet.save(jpg, "JPEG", quality=quality, subsampling=0, dpi=(dpi, dpi))
                finally:
                    im.close()
                out.drawImage(str(jpg), 0, 0, width=A4[0], height=A4[1])
                out.showPage()
                if emit:
                    emit({"type": "file", "filename": source.name, "state": "转换中",
                          "progress": f"{i + 1}/{len(doc)}", "message": ""})
            _check_stop(stop_event)
            out.save()
            pages = len(doc)
        with fitz.open(stage / pdf_name) as check:
            if len(check) != pages or len(list(jpgs.glob("page_*.jpg"))) != pages:
                raise RuntimeError("页数校验失败，未发布结果")
            for page in check:
                if page.get_text().strip() or len(page.get_images()) != 1:
                    raise RuntimeError("图片版PDF校验失败，未发布结果")
                if abs(page.rect.width - A4[0]) > .02 or abs(page.rect.height - A4[1]) > .02:
                    raise RuntimeError("A4页面尺寸校验失败")
        if _signature(source) != sig or hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise SourceChanged("转换期间原PDF发生变化，稍后自动转换新版本")
        _check_stop(stop_event)
        stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
        parent = output_root / PRINT_FOLDER
        parent.mkdir(exist_ok=True)
        final = parent / pdf_name
        version_name = f"{safe_stem}_{stamp}_USB_print_{dpi}dpi"
        suffix = 2
        while final.exists():
            final = parent / f"{version_name}_{suffix}.pdf"
            suffix += 1
        # Publish only the verified PDF; all temporary JPGs stay in our stage.
        if stage.resolve().parent != output_root or not final.resolve().is_relative_to(output_root):
            raise RuntimeError("输出路径校验失败")
        (stage / pdf_name).rename(final)
        report.update({"pages": pages, "pdf": str(final), "created": stamp})
        return report
    finally:
        _safe_remove_stage(stage, output_root)


class Monitor:
    def __init__(self, folder: Path, state_dir: Path, emit=None, options: dict | None = None):
        self.folder, self.state_dir = Path(folder).resolve(), Path(state_dir).resolve()
        self.options = {**DEFAULT_OPTIONS, **(options or {})}
        self.emit = emit or (lambda event: None)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.state_dir / "processed.json"
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.records = state.get("files", {})
            if not isinstance(self.records, dict): self.records = {}
        except (OSError, ValueError, AttributeError):
            self.records = {}
        self.stop_event = threading.Event()
        self._wake = threading.Event()
        self._request_lock = threading.Lock()
        self._force_next = False
        self._pending, self._checked = {}, {}
        self._logger = logging.getLogger("pdf_usb." + uuid.uuid4().hex)
        self._logger.setLevel(logging.INFO)
        handler = RotatingFileHandler(self.state_dir / "converter.log", maxBytes=2_000_000,
                                      backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        self._logger.addHandler(handler)
        self._handler = handler

    @property
    def output_root(self):
        return self.folder / "USB_READY"

    @property
    def print_folder(self):
        return self.output_root / PRINT_FOLDER

    def _send(self, event):
        if event.get("message"): self._logger.info(event["message"])
        self.emit(event)

    @contextmanager
    def _exclusive(self):
        import msvcrt
        lock = (self.state_dir / "monitor.lock").open("a+b")
        acquired = False
        try:
            lock.seek(0, 2)
            if lock.tell() == 0:
                lock.write(b"0"); lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                acquired = True
            except OSError as exc:
                raise RuntimeError("已有一个转换程序正在运行，请使用已打开的窗口") from exc
            yield
        finally:
            if acquired:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            lock.close()

    def stop(self):
        self.stop_event.set()
        self._wake.set()

    def request_scan(self, force=False):
        with self._request_lock:
            self._force_next = self._force_next or force
            self._checked.clear()
        self._wake.set()

    def _inputs(self):
        if not self.folder.is_dir():
            raise FileNotFoundError("找不到待转换目录：" + str(self.folder))
        return sorted((p for p in self.folder.iterdir() if p.is_file() and
                       p.suffix.lower() == ".pdf" and not GENERATED_NAME.search(p.stem)),
                      key=lambda p: p.name.casefold())

    def _saved_exists(self, record):
        if (record.get("format_version") != FORMAT_VERSION or
                record.get("renderer") != RENDERER or not record.get("pdf")):
            return False
        saved = Path(record["pdf"])
        return bool(saved.is_file() and saved.stat().st_size > 0 and
                    saved.resolve().parent == self.print_folder.resolve())

    def _cycle(self, force=False):
        summary = {"converted": 0, "skipped": 0, "errors": 0, "pending": 0}
        settings = {"dpi": int(self.options["dpi"]), "jpeg_quality": int(self.options["jpeg_quality"]),
                    "format_version": FORMAT_VERSION, "renderer": RENDERER}
        inputs = self._inputs()
        for path in inputs:
            _check_stop(self.stop_event)
            key = str(path).casefold()
            try:
                sig = _signature(path)
                now = time.monotonic()
                prev = self._pending.get(key)
                if prev is None or prev[0] != sig:
                    self._pending[key] = (sig, now)
                    self._send({"type": "file", "filename": path.name, "state": "等待文件写入完成",
                                "progress": "", "message": ""})
                    summary["pending"] += 1
                    continue
                if now - prev[1] < float(self.options["stable_seconds"]):
                    summary["pending"] += 1
                    continue
                cached = self._checked.get(key)
                if not force and cached and cached["sig"] == sig:
                    if (cached["failed"] and now < cached.get("retry_after", float("inf"))) or (
                            not cached["failed"] and self._saved_exists(self.records.get(key, {}))):
                        summary["skipped"] += 1
                        continue
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                if _signature(path) != sig:
                    self._pending.pop(key, None)
                    continue
                record = self.records.get(key, {})
                if not force and record.get("source_sha256") == digest and all(record.get(k) == v for k, v in settings.items()) and self._saved_exists(record):
                    self._checked[key] = {"sig": sig, "failed": False}
                    self._send({"type": "file", "filename": path.name, "state": "已跳过（内容未变化）",
                                "progress": f"{record.get('pages', '')}页", "output": record["pdf"], "message": ""})
                    summary["skipped"] += 1
                    continue
                self._send({"type": "file", "filename": path.name, "state": "转换中",
                            "progress": "读取PDF", "message": "开始转换：" + path.name})
                report = convert_pdf(path, self.output_root, self.options, self._send, self.stop_event)
                self.records[key] = report
                _atomic_json(self.state_path, {"version": FORMAT_VERSION, "files": self.records})
                self._checked[key] = {"sig": sig, "failed": False}
                self._send({"type": "file", "filename": path.name, "state": "已完成",
                            "progress": f"{report['pages']}页", "output": report["pdf"],
                            "message": "已完成：" + report["pdf"]})
                summary["converted"] += 1
            except SourceChanged as exc:
                self._pending.pop(key, None)
                self._send({"type": "file", "filename": path.name, "state": "等待新版本写入完成",
                            "progress": "", "message": str(exc)})
                summary["pending"] += 1
            except ConversionCancelled:
                self._send({"type": "file", "filename": path.name, "state": "已停止",
                            "progress": "", "message": "已停止当前转换；原文件保持不变"})
                raise
            except Exception as exc:
                try:
                    failed_sig = _signature(path)
                except OSError:
                    failed_sig = None
                transient = isinstance(exc, OSError)
                self._checked[key] = {"sig": failed_sig, "failed": True,
                                      "retry_after": time.monotonic() + 15 if transient else float("inf")}
                self._send({"type": "file", "filename": path.name, "state": "失败",
                            "progress": "", "message": path.name + "：" + str(exc)
                            + ("（15秒后自动重试）" if transient else "")})
                self._logger.exception("转换失败")
                summary["errors"] += 1
        return summary

    def run_once(self, force=False, wait_for_stability=True):
        try:
            with self._exclusive():
                summary = self._cycle(force=force)
                if wait_for_stability and summary["pending"]:
                    if self.stop_event.wait(float(self.options["stable_seconds"]) + .05):
                        raise ConversionCancelled()
                    second = self._cycle(force=force)
                    summary = {k: summary[k] + second[k] for k in ("converted", "skipped", "errors")}
                    summary["pending"] = second["pending"]
                self._send({"type": "summary", **summary})
                return summary
        finally:
            self._handler.close()
            self._logger.removeHandler(self._handler)

    def run_forever(self):
        try:
            with self._exclusive():
                self._send({"type": "status", "message": "正在自动检查：" + str(self.folder)})
                while not self.stop_event.is_set():
                    self._wake.clear()
                    with self._request_lock:
                        force, self._force_next = self._force_next, False
                    summary = self._cycle(force=force)
                    if summary["converted"] or summary["errors"]:
                        self._send({"type": "summary", **summary})
                    self._wake.wait(float(self.options["poll_seconds"]))
        except ConversionCancelled:
            pass
        except Exception as exc:
            self._send({"type": "status", "message": "监听已停止：" + str(exc)})
        finally:
            self._send({"type": "status", "message": "已停止监听"})
            self._handler.close()
            self._logger.removeHandler(self._handler)
