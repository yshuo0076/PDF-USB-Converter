# PDF 转图片 · USB 打印助手

Windows 桌面工具，将 PDF 逐页转换成图片，再生成适合尝试 U 盘直打的图片版 PDF，同时导出逐页 JPG。

当前公开版本：**版本1 / v1.0.0**。

## 下载与使用

1. 在 [Releases](https://github.com/yshuo0076/PDF-USB-Converter/releases/tag/v1.0.0) 下载 `PDF_USB_Converter_v1.0.0_windows_x64.zip`。
2. 解压整个 ZIP，保留 EXE 旁的 `_internal` 文件夹，不要只复制 EXE。无需安装 Python。
3. 双击 `PDF_USB_Converter.exe`，点击“选择文件夹”，选择原始 PDF 所在目录。
4. 将 PDF 放在所选目录的第一层；程序不会递归扫描子文件夹。
5. 等待“已完成”，选择文件并点击“打开输出目录”。

默认启动时会自动检查。最小化仍工作，关闭窗口停止；没有开机自启。

## 输出

```text
所选目录/
  原始文件.pdf
  USB_READY/
    原始文件/
      转换日期_时间/
        原始文件_USB_print_300dpi.pdf
        JPG/
          page_001.jpg
          page_002.jpg
          ...
```

每个原始 PDF 生成一份对应页数的图片版 PDF 和逐页 JPG。原件不被修改、移动或删除；内容未变化且输出完整时跳过，更新后另存新版本。

## 转换方式

- MuPDF 逐页渲染 → A4 白底画布 → JPG → 将 JPG 嵌入新 PDF。
- A4 竖向、300 DPI、RGB 彩色、JPEG 质量 95、PDF 1.4。
- 每页是一张图片；没有可提取的文字层，不做 OCR，不重新排版文字。
- 等比例缩放、居中、补白，不裁切或拉伸。横版原件也放入竖向 A4。
- 每隔约 2 秒检查，文件写入稳定约 3 秒后处理。

本工具不直接转换 Word、OFD 或 JPG。损坏、空白文件或需要密码的 PDF 会提示失败。是否支持 U 盘直打取决于打印机本身。

**版本1已知限制：**原 PDF 没有内嵌的字体可能被渲染引擎替换，导致个别文字字形或粗细与其他阅读器不同；提高 DPI 不能解决字体匹配问题。

## 源码运行与测试

使用 Windows 和 Python 3.13：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe src\pdf_usb_app.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

首次使用源码运行时，可以将 `config.example.json` 复制为 `config.json`。默认输入目录为程序目录旁的 `print`，也可通过界面选择。

## 构建 Windows 便携版

```powershell
.\.venv\Scripts\python.exe -m pip install PyInstaller==6.22.3
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm src\PDF_USB_Converter.spec
```

运行库和 EXE 位于 `dist/PDF_USB_Converter/`；需将该文件夹完整保留。可同时复制 `config.example.json` 为其中的 `config.json`。

## 命令行

```cmd
PDF_USB_Converter.exe --once --headless --input "D:\待打印PDF"
PDF_USB_Converter.exe --once --headless --input "D:\待打印PDF" --force
```

`--force` 另存新结果，不覆盖旧结果。GUI 版 EXE 的单次模式不显示控制台；日志写在程序自己的 `state` 文件夹。

## 发布内容

本仓库和发布包仅包含软件、源码、合成数据测试、构建信息和第三方许可；不包含真实发票、处理记录、运行日志、截图或本机临时文件。发布包的 EXE 与版本1备份相同，SHA-256 可通过发布页的校验文件核对。

第三方组件许可保留在 [licenses](licenses/)，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
