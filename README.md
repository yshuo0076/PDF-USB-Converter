# PDF 转图片 · USB 打印助手

把每份 PDF 转成适合放到 U 盘里的 A4 图片版 PDF。原件保留不变，转换结果集中放在 `USB_READY\待打印PDF`，方便一次复制到 U 盘。程序在 Windows 本机运行，无需上传文件。

**[下载 Windows x64 便携版 v2.0.0](https://github.com/yshuo0076/PDF-USB-Converter/releases/download/v2.0.0/PDF_USB_Converter_v2.0.0_windows_x64.zip)** · [发行说明与 SHA-256 校验文件](https://github.com/yshuo0076/PDF-USB-Converter/releases/tag/v2.0.0) · [使用说明](使用说明.md)

## 第一次使用

1. 完整解压 ZIP 到有写入权限的文件夹，保留 EXE 旁的 `_internal` 文件夹。无需安装 Python。
2. 双击 `PDF_USB_Converter.exe`，点击“选择文件夹”，选中存放原始 PDF 的目录。
3. 等待状态变成“已完成”，点击“打开待打印PDF”，将需要打印的文件复制到 U 盘。

程序打开后自动检查所选目录的第一层。最小化后仍会检查，关闭窗口后停止。相同内容已有完整结果时会跳过，修改原件或强制转换会另存一份。

## 选择版本

| 版本 | 输出 | 适用场景 |
| --- | --- | --- |
| [v2.0.0](https://github.com/yshuo0076/PDF-USB-Converter/releases/tag/v2.0.0) | 每份原件对应一份图片版 PDF，集中保存，转换后清理临时 JPG | 批量复制到 U 盘打印 |
| [v1.0.0](https://github.com/yshuo0076/PDF-USB-Converter/releases/tag/v1.0.0) | 按原文件和时间分目录保存图片版 PDF 和逐页 JPG | 需要单独使用每页图片 |

第二版改用 PDFium 渲染，改善部分未嵌入中文字体的显示。建议将第二版解压到独立文件夹。首次处理旧目录时，会为原件生成第二版结果，保留第一版文件。

## 输出与限制

默认使用竖向 A4、300 dpi、RGB 彩色、JPEG 质量 95 和 PDF 1.4。页面等比例缩放、居中补白。每页只有一张图片，没有可检索的文字层。请保留原始 PDF 以便检索和编辑。

未嵌入的字体仍受本机可用字体影响。请先预览转换结果，并确认打印机支持从 U 盘读取 PDF。程序只处理 PDF，无法直接转换 Word、OFD 或 JPG。

## 从源码运行和测试

在 Windows 上使用 Python 3.13，在仓库根目录打开 PowerShell。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe src\pdf_usb_app.py
```

可将 `config.example.json` 复制为 `config.json`。未指定目录时，默认检查程序所在文件夹的上一级目录下的 `print` 文件夹。

## 构建 Windows 便携版

```powershell
.\.venv\Scripts\python.exe -m pip install PyInstaller==6.22.3
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm src\PDF_USB_Converter.spec
```

构建产物位于 `dist/PDF_USB_Converter/`。保留整个目录，分发时带上源码、依赖清单、[第三方组件说明](THIRD_PARTY_NOTICES.md) 和 [许可文件](licenses/)。
