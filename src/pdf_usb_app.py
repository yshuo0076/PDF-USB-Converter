"""Portable Chinese desktop UI and command-line entry for PDF USB printing."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any

from pdf_usb_core import Monitor, PRINT_FOLDER


def application_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def load_config(app_root: Path) -> dict[str, Any]:
    try:
        result = json.loads((app_root / "config.json").read_text(encoding="utf-8-sig"))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def input_folder(app_root: Path, config: dict[str, Any], override: str | None) -> Path:
    configured = override or config.get("watch_folder") or "../print"
    result = Path(str(configured)).expanduser()
    return (result if result.is_absolute() else app_root / result).resolve()


def conversion_options(config: dict[str, Any]) -> dict[str, Any] | None:
    value = config.get("conversion")
    return value.copy() if isinstance(value, dict) else None


class ConverterWindow:
    def __init__(self, root: tk.Tk, app_root: Path, folder: Path, config: dict[str, Any]):
        self.root, self.app_root, self.folder, self.config = root, app_root, folder, config
        self.events: queue.Queue[dict[str, Any]] = queue.Queue()
        self.monitor: Monitor | None = None
        self.worker: threading.Thread | None = None
        self.stopping = False
        self.closing = False
        self.pending_folder: Path | None = None
        self.rows: dict[str, str] = {}
        self.row_outputs: dict[str, Path] = {}
        self.last_file_log: dict[str, tuple[str, str]] = {}
        self.last_status_message = ""
        self.folder_var = tk.StringVar(value=str(folder))
        self.status_var = tk.StringVar(value="准备启动自动检查…")
        self.progress_var = tk.StringVar(value="")
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self.drain_events)
        self.root.after(250, self.start)

    def _build_ui(self) -> None:
        root = self.root
        root.title("PDF 转图片 · USB 打印助手 · 版本2")
        root.geometry("940x650")
        root.minsize(800, 560)
        root.configure(background="#f4f6f8")
        root.option_add("*Font", ("Microsoft YaHei UI", 10))
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("TFrame", background="#f4f6f8")
        style.configure("TLabel", background="#f4f6f8", foreground="#24313d")
        style.configure("Card.TFrame", background="#ffffff")
        style.configure("Card.TLabel", background="#ffffff")
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 19, "bold"))
        style.configure("Subtle.TLabel", foreground="#637384")
        style.configure("TButton", padding=(11, 7))
        style.configure("Primary.TButton", background="#205d88", foreground="#ffffff")
        style.map("Primary.TButton", background=[("active", "#164b70"), ("disabled", "#a6b4c0")])
        style.configure("Treeview", rowheight=30, font=("Microsoft YaHei UI", 10), background="#ffffff", fieldbackground="#ffffff")
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 10, "bold"), padding=(7, 8))
        style.configure("Horizontal.TProgressbar", troughcolor="#dfe7ed", background="#2876a4")

        page = ttk.Frame(root, padding=(24, 20, 24, 16))
        page.pack(fill="both", expand=True)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(4, weight=1)

        header = ttk.Frame(page)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        ttk.Label(header, text="PDF 转图片 · 版本2", style="Title.TLabel").pack(anchor="w")
        ttk.Label(header, text="将 PDF 放入指定文件夹，程序打开时自动检查并生成 USB 打印文件。", style="Subtle.TLabel").pack(anchor="w", pady=(5, 0))

        card = ttk.Frame(page, style="Card.TFrame", padding=14)
        card.grid(row=1, column=0, sticky="ew")
        card.columnconfigure(1, weight=1)
        ttk.Label(card, text="检查文件夹", style="Card.TLabel").grid(row=0, column=0, padx=(0, 12), sticky="w")
        ttk.Entry(card, textvariable=self.folder_var, state="readonly").grid(row=0, column=1, sticky="ew")
        self.browse_button = ttk.Button(card, text="选择文件夹", command=self.choose_folder)
        self.browse_button.grid(row=0, column=2, padx=(10, 0))
        ttk.Label(card, text="A4 · 300 dpi · 改善字体显示 · 仅保留图片版 PDF；保留原文件。", style="Card.TLabel").grid(row=1, column=0, columnspan=3, sticky="w", pady=(10, 0))

        toolbar = ttk.Frame(page)
        toolbar.grid(row=2, column=0, sticky="ew", pady=(14, 12))
        self.toggle_button = ttk.Button(toolbar, text="开始自动检查", style="Primary.TButton", command=self.toggle)
        self.toggle_button.pack(side="left")
        self.scan_button = ttk.Button(toolbar, text="立即检查", command=self.scan_now, state="disabled")
        self.scan_button.pack(side="left", padx=8)
        ttk.Button(toolbar, text="打开待打印PDF", command=self.open_output).pack(side="left")
        ttk.Label(toolbar, text="已完成且未更新的 PDF 会自动跳过。", style="Subtle.TLabel").pack(side="right")

        activity = ttk.Frame(page)
        activity.grid(row=3, column=0, sticky="ew", pady=(0, 10))
        activity.columnconfigure(0, weight=1)
        ttk.Label(activity, textvariable=self.status_var, wraplength=820).grid(row=0, column=0, sticky="w")
        ttk.Label(activity, textvariable=self.progress_var, style="Subtle.TLabel").grid(row=0, column=1, padx=(10, 0))
        self.progress = ttk.Progressbar(activity, mode="determinate", maximum=100)
        self.progress.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(7, 0))

        files = ttk.Frame(page)
        files.grid(row=4, column=0, sticky="nsew")
        files.columnconfigure(0, weight=1)
        files.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(files, columns=("filename", "state", "progress"), show="headings", selectmode="browse")
        self.tree.heading("filename", text="PDF 文件")
        self.tree.heading("state", text="状态")
        self.tree.heading("progress", text="页数 / 进度")
        self.tree.column("filename", width=460, minwidth=200, stretch=True)
        self.tree.column("state", width=145, minwidth=100, stretch=False)
        self.tree.column("progress", width=125, minwidth=100, stretch=False, anchor="center")
        self.tree.tag_configure("error", foreground="#a02b2b")
        self.tree.tag_configure("success", foreground="#24663e")
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(files, orient="vertical", command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<Double-1>", lambda _event: self.open_output())

        ttk.Label(page, text="运行记录", style="Subtle.TLabel").grid(row=5, column=0, sticky="w", pady=(13, 5))
        self.log_widget = tk.Text(page, height=5, wrap="word", borderwidth=0, highlightthickness=1, highlightbackground="#dce3e9", background="#ffffff", foreground="#536170", font=("Microsoft YaHei UI", 9), padx=10, pady=7, state="disabled")
        self.log_widget.grid(row=6, column=0, sticky="ew")
        ttk.Label(page, text="PDF 集中保存到 USB_READY\\待打印PDF；转换用 JPG 自动清理。更新后的文件另存新版本。", style="Subtle.TLabel").grid(row=7, column=0, sticky="w", pady=(9, 0))

    def _log(self, message: str) -> None:
        if not message:
            return
        self.log_widget.configure(state="normal")
        self.log_widget.insert("end", f"{datetime.now():%H:%M:%S}  {message}\n")
        if int(self.log_widget.index("end-1c").split(".")[0]) > 250:
            self.log_widget.delete("1.0", "30.0")
        self.log_widget.see("end")
        self.log_widget.configure(state="disabled")

    def _save_config(self) -> None:
        try:
            self.config["watch_folder"] = os.path.relpath(self.folder, self.app_root)
        except ValueError:
            self.config["watch_folder"] = str(self.folder)
        try:
            temporary = self.app_root / "config.json.tmp"
            temporary.write_text(json.dumps(self.config, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(self.app_root / "config.json")
        except OSError as error:
            self._log(f"设置暂未保存：{error}")

    def _update_controls(self) -> None:
        running = self.worker is not None and self.worker.is_alive()
        if self.stopping or self.closing:
            self.toggle_button.configure(text="正在停止…", state="disabled")
            self.scan_button.configure(state="disabled")
        else:
            self.toggle_button.configure(text="停止自动检查" if running else "开始自动检查", state="normal")
            self.scan_button.configure(state="normal" if running else "disabled")
        self.browse_button.configure(state="disabled" if self.closing else "normal")

    def start(self) -> None:
        if self.closing or (self.worker is not None and self.worker.is_alive()):
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self.monitor = Monitor(self.folder, self.app_root / "state", emit=self.events.put, options=conversion_options(self.config))
        except Exception as error:
            self.status_var.set("无法开始检查")
            self._log(str(error))
            messagebox.showerror("无法开始检查", str(error), parent=self.root)
            return
        self.stopping = False
        self._save_config()
        self.status_var.set("自动检查已开启，正在检查文件…")
        monitor = self.monitor

        def run() -> None:
            error_text = ""
            try:
                monitor.run_forever()
            except Exception as error:
                error_text = str(error)
                self.events.put({"type": "status", "message": f"检查已停止：{error}"})
            finally:
                self.events.put({"type": "worker_finished", "error": error_text})

        self.worker = threading.Thread(target=run, name="PDF conversion monitor", daemon=False)
        self.worker.start()
        self._update_controls()

    def stop(self) -> None:
        if self.monitor is not None:
            self.stopping = True
            self.status_var.set("正在停止，当前页面处理结束后退出…")
            self.monitor.stop()
        self._update_controls()

    def toggle(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            self.stop()
        else:
            self.start()

    def scan_now(self) -> None:
        if self.monitor is not None and not self.stopping:
            self.monitor.request_scan()
            self.status_var.set("已请求立即检查。")

    def choose_folder(self) -> None:
        selected = filedialog.askdirectory(title="选择需要自动转换 PDF 的文件夹", initialdir=str(self.folder), parent=self.root)
        if not selected:
            return
        folder = Path(selected).resolve()
        if folder == self.folder:
            return
        if self.worker is not None and self.worker.is_alive():
            self.pending_folder = folder
            self.stop()
        else:
            self._apply_folder(folder)
            self.start()

    def _apply_folder(self, folder: Path) -> None:
        self.folder = folder
        self.folder_var.set(str(folder))
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        self.row_outputs.clear()
        self.last_file_log.clear()
        self.progress["value"] = 0
        self.progress_var.set("")

    def open_output(self) -> None:
        selected = self.tree.selection()
        target = self.row_outputs.get(selected[0]) if selected else None
        if target is not None and target.is_file():
            target = target.parent
        if target is None or not target.exists():
            target = self.folder / "USB_READY" / PRINT_FOLDER
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))
        except OSError as error:
            messagebox.showerror("无法打开目录", str(error), parent=self.root)

    def _file_event(self, event: dict[str, Any]) -> None:
        filename = str(event.get("filename", ""))
        if not filename:
            return
        key = filename.casefold()
        row = self.rows.get(key)
        if row is None:
            row = self.tree.insert("", "end", values=(filename, "", ""))
            self.rows[key] = row
        state = str(event.get("state", ""))
        progress = str(event.get("progress", ""))
        tag = "error" if any(x in state.lower() for x in ("失败", "错误", "error", "failed")) else "success" if any(x in state for x in ("完成", "成功")) else ""
        self.tree.item(row, values=(filename, state, progress), tags=(tag,) if tag else ())
        output = event.get("output")
        if output:
            self.row_outputs[row] = Path(str(output))
        self.tree.see(row)
        if "/" in progress:
            try:
                current, total = (float(value.strip()) for value in progress.split("/", 1))
                if total > 0:
                    self.progress["value"] = min(100, max(0, current * 100 / total))
                    self.progress_var.set(f"{filename}  {progress}")
            except ValueError:
                pass
        message = str(event.get("message", ""))
        log_key = (state, message)
        if self.last_file_log.get(key) != log_key:
            self._log(f"{filename}：{message or state}")
            self.last_file_log[key] = log_key

    def drain_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                kind = event.get("type")
                if kind == "file":
                    self._file_event(event)
                elif kind == "status":
                    message = str(event.get("message", ""))
                    if message:
                        self.status_var.set(message)
                        if message != self.last_status_message:
                            self._log(message)
                            self.last_status_message = message
                elif kind == "summary":
                    converted, errors = int(event.get("converted", 0)), int(event.get("errors", 0))
                    if converted or errors:
                        self._log(f"本次检查：已转换 {converted}，已跳过 {event.get('skipped', 0)}，失败 {errors}。")
                elif kind == "worker_finished":
                    self.worker = None
                    self.monitor = None
                    self.stopping = False
                    if self.closing:
                        self.root.destroy()
                        return
                    if self.pending_folder is not None:
                        folder, self.pending_folder = self.pending_folder, None
                        self._apply_folder(folder)
                        self.start()
                    else:
                        if not event.get("error"):
                            self.status_var.set("自动检查已停止。")
                        self._update_controls()
        except queue.Empty:
            pass
        if not self.closing or self.worker is not None:
            self.root.after(100, self.drain_events)

    def close(self) -> None:
        if self.closing:
            return
        self.closing = True
        self.pending_folder = None
        if self.worker is not None and self.worker.is_alive():
            self.stop()
        else:
            self.root.destroy()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="版本2：改善字体显示，生成 A4、300 dpi 图片版 PDF，集中保存且清理临时 JPG。")
    parser.add_argument("--input", help="需要检查的 PDF 文件夹，默认使用程序同级上层的 print")
    parser.add_argument("--once", action="store_true", help="检查并转换一次后退出")
    parser.add_argument("--headless", action="store_true", help="不显示窗口；与 --once 一起使用")
    parser.add_argument("--force", action="store_true", help="单次运行时重新转换已完成的文件")
    args = parser.parse_args(argv)
    if args.headless and not args.once:
        parser.error("--headless 请与 --once 一起使用")
    app_root = application_root()
    config = load_config(app_root)
    folder = input_folder(app_root, config, args.input)
    if args.once:
        def emit(event: dict[str, Any]) -> None:
            if sys.stdout is not None:
                print(json.dumps(event, ensure_ascii=False), flush=True)

        monitor = Monitor(folder, app_root / "state", emit=emit, options=conversion_options(config))
        try:
            summary = monitor.run_once(force=args.force, wait_for_stability=True)
            return 1 if summary.get("errors", 0) else 0
        except KeyboardInterrupt:
            monitor.stop()
            return 130
        except Exception as error:
            if sys.stderr is not None:
                print(str(error), file=sys.stderr)
            return 2
    root = tk.Tk()
    ConverterWindow(root, app_root, folder, config)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
