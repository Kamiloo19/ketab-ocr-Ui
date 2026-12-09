# 💾 Ketab OCR 98 — کتاب OCR ۹۸

A retro, 90s-style web dashboard for [ketab-ocr](https://github.com/iw4p/ketab-ocr), the open-source Persian OCR for printed
books and scanned documents. Drop in a scanned PDF or image, get back plain text, HTML, a searchable PDF, EPUB and the
tables as CSV. Everything runs on your own computer; no file is uploaded to the internet.

داشبوردی با حال‌وهوای سایت‌های دههٔ ۹۰ برای [ketab-ocr](https://github.com/iw4p/ketab-ocr). فایل PDF یا عکس اسکن‌شده را
بکشید و رها کنید و متن، HTML، PDF قابل جستجو، EPUB و جدول‌ها را به‌صورت CSV تحویل بگیرید. همه‌چیز روی کامپیوتر
خودتان اجرا می‌شود.

![screenshot](docs/screenshot.png)

## Quick start (Windows)

1. Install [Python 3.10+](https://www.python.org/downloads/) (tick *Add python.exe to PATH*).
2. Download or clone this repository.
3. Double-click **`start.bat`**. The first run creates `.venv` and installs `ketab-ocr`; the models
   are downloaded once from Hugging Face. Your browser opens at <http://127.0.0.1:8098>.

Other systems:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python server.py            # --port 9000, --no-browser
```

## What it does

- Drag and drop PDFs or images (PNG, JPG, TIFF, BMP, WEBP), one or many at a time
- Modes: each file as its own document, several page images merged into one document, or single text lines
- Options: page range (`1-5,8`), document title, reader model `v8` or `v3`, English-line reader on/off
- Live progress bar and log, cancel button, a *ta-da!* when it is finished
- Text preview with copy button and downloads:

| file | |
|---|---|
| `book.txt` | plain text; table cells separated by tabs, so tables paste straight into Excel |
| `book.html` | formatted text with headings, tables and pictures |
| `searchable.pdf` | the original scan with an invisible text layer (also made for image uploads) |
| `book.epub` | e-book |
| `tables.csv` | every table, UTF-8 with BOM so Excel shows Persian correctly |
| `all.zip` | everything above |

- Job history with re-download, retry and delete. Uploads and results are kept in `jobs/` (ignored by git).

## How it works

`server.py` is a single-file server built only on the Python standard library. It calls `ketab_ocr.book.convert`
in one background worker, so the models are loaded once and jobs run one after another. `index.html` is the whole UI:
plain HTML, CSS and JavaScript with no external requests. The server only listens on `127.0.0.1`.

## Credits

OCR engine: [ketab-ocr](https://github.com/iw4p/ketab-ocr) by iw4p (Apache-2.0). Printed text only; handwriting is not
supported.
