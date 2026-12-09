"""Ketab OCR 98 — a small local dashboard for ketab-ocr.

Run:  ..\\.venv\\Scripts\\python.exe server.py      (or double-click start_dashboard.bat)
Then open http://127.0.0.1:8098 — the page opens by itself.

Only the Python standard library plus ketab-ocr (already in the project's .venv) is used.
Everything stays on this computer: uploads and results are kept in the "jobs" folder next to this file.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import mimetypes
import queue
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
import webbrowser
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

HERE = Path(__file__).resolve().parent
JOBS = HERE / "jobs"
INDEX = HERE / "index.html"

# Use the installed package; fall back to the repo's source folder next to the dashboard.
try:
    import ketab_ocr  # noqa: F401
except ImportError:
    for candidate in (HERE.parent / "ketab-ocr" / "src", HERE.parent / "src"):
        if (candidate / "ketab_ocr").is_dir():
            sys.path.insert(0, str(candidate))
            break

PDF_SUFFIX = ".pdf"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
MAX_UPLOAD = 1024 * 1024 * 1024  # 1 GB per file
JOB_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")

log = logging.getLogger("dashboard")


# ----------------------------------------------------------------------------------------------- jobs


class Cancelled(Exception):
    pass


class Job:
    FIELDS = (
        "id", "status", "mode", "title", "pages", "version", "english", "files", "created", "started",
        "finished", "done_pages", "total_pages", "message", "error", "outputs", "chars",
    )

    def __init__(self, **kw):
        self.id = kw.get("id") or f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        self.status = kw.get("status", "new")  # new, queued, running, done, error, cancelled
        self.mode = kw.get("mode", "auto")  # auto (PDF -> book, image -> page), merge (images -> one book), line
        self.title = kw.get("title") or ""
        self.pages = kw.get("pages") or ""
        self.version = kw.get("version") or "v8"
        self.english = bool(kw.get("english", True))
        self.files = list(kw.get("files", []))
        self.created = kw.get("created") or time.time()
        self.started = kw.get("started")
        self.finished = kw.get("finished")
        self.done_pages = kw.get("done_pages", 0)
        self.total_pages = kw.get("total_pages", 0)
        self.message = kw.get("message", "")
        self.error = kw.get("error", "")
        self.outputs = list(kw.get("outputs", []))
        self.chars = kw.get("chars", 0)
        self.log: list[str] = []
        self.log_total = 0
        self.cancel = threading.Event()

    @property
    def dir(self) -> Path:
        return JOBS / self.id

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.FIELDS}

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / "job.json.tmp"
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.dir / "job.json")

    def say(self, text: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log.append(f"[{stamp}] {text}")
        self.log_total += 1
        del self.log[:-300]


class Store:
    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.queue: queue.Queue[str] = queue.Queue()
        self.current: Job | None = None
        JOBS.mkdir(exist_ok=True)
        for f in sorted(JOBS.glob("*/job.json")):
            try:
                job = Job(**json.loads(f.read_text(encoding="utf-8")))
            except Exception:
                continue
            if job.status in ("queued", "running"):
                job.status, job.message = "error", "سرور وسط کار بسته شد؛ دوباره اجرا کنید"
                job.save()
            self.jobs[job.id] = job

    def get(self, job_id: str) -> Job | None:
        with self.lock:
            return self.jobs.get(job_id)

    def add(self, job: Job) -> None:
        with self.lock:
            self.jobs[job.id] = job
        job.save()

    def remove(self, job_id: str) -> bool:
        with self.lock:
            job = self.jobs.get(job_id)
            if not job or job.status in ("queued", "running"):
                return False
            del self.jobs[job_id]
        shutil.rmtree(job.dir, ignore_errors=True)
        return True

    def listing(self) -> list[dict]:
        with self.lock:
            jobs = sorted(self.jobs.values(), key=lambda j: j.created, reverse=True)
        return [j.to_dict() for j in jobs]


STORE: Store
MODELS: dict[tuple[str, bool], object] = {}


def get_models(job: Job):
    from ketab_ocr.book import load_models

    key = (job.version, job.english)
    if key not in MODELS:
        job.message = "در حال بارگذاری مدل‌ها… (بار اول ممکن است دانلود شود)"
        job.say(job.message)
        MODELS.clear()  # keep only one set in memory
        MODELS[key] = load_models_cached_first(load_models, job)
        job.say("مدل‌ها آماده‌اند")
    return MODELS[key]


def load_models_cached_first(load_models, job: Job):
    """Use the models already on disk without asking the internet; download only when something is missing."""
    try:
        import huggingface_hub.constants as hf_constants
    except ImportError:
        return load_models(version=job.version, english=job.english)
    saved = hf_constants.HF_HUB_OFFLINE
    hf_constants.HF_HUB_OFFLINE = True
    try:
        return load_models(version=job.version, english=job.english)
    except Exception:  # noqa: BLE001
        job.say("مدل‌ها روی دیسک کامل نیستند؛ در حال دانلود از Hugging Face…")
    finally:
        hf_constants.HF_HUB_OFFLINE = saved
    return load_models(version=job.version, english=job.english)


class JobLogHandler(logging.Handler):
    """Copies log lines from ketab-ocr into the running job's log."""

    def emit(self, record: logging.LogRecord) -> None:
        job = STORE.current
        if job is not None and record.name.startswith("ketab_ocr"):
            job.say(record.getMessage())


def worker() -> None:
    while True:
        job_id = STORE.queue.get()
        job = STORE.get(job_id)
        if job is None or job.status != "queued":
            continue
        STORE.current = job
        job.status, job.started, job.message = "running", time.time(), "در حال آماده‌سازی…"
        job.save()
        try:
            run_job(job)
            job.status, job.message = "done", "تمام شد ✔"
        except Cancelled:
            job.status, job.message = "cancelled", "لغو شد"
        except Exception as e:  # noqa: BLE001
            job.status, job.error = "error", f"{type(e).__name__}: {e}"
            job.message = "خطا!"
            job.say(traceback.format_exc())
            log.exception("job %s failed", job.id)
        job.finished = time.time()
        job.say(job.message)
        job.save()
        STORE.current = None


def count_pages(job: Job, inputs: list[Path]) -> int:
    total = 0
    for p in inputs:
        if p.suffix.lower() == PDF_SUFFIX:
            if job.pages:
                from ketab_ocr.book.source import parse_page_range

                total += len(parse_page_range(job.pages))
            else:
                import pypdfium2 as pdfium

                pdf = pdfium.PdfDocument(p)
                total += len(pdf)
                pdf.close()
        else:
            total += 1
    return total


def run_job(job: Job) -> None:
    inputs = [job.dir / "input" / name for name in job.files]
    out_root = job.dir / "out"
    shutil.rmtree(out_root, ignore_errors=True)
    out_root.mkdir(parents=True)
    job.outputs, job.done_pages, job.chars = [], 0, 0
    if job.pages:
        from ketab_ocr.book.source import parse_page_range

        parse_page_range(job.pages)  # fail early on a bad range
    job.total_pages = count_pages(job, inputs)
    models = get_models(job)
    job.message = f"در حال خواندن صفحهٔ ۱ از {job.total_pages}…"

    if job.mode == "line":
        job.message = "در حال خواندن سطرها…"
        texts = []
        for k, p in enumerate(inputs):
            if job.cancel.is_set():
                raise Cancelled
            texts.append(models.reader.read(str(p)))
            job.done_pages = k + 1
        text = "\n".join(texts) + "\n"
        (out_root / "text.txt").write_text(text, encoding="utf-8-sig")
        job.chars = len(text.strip())
        job.outputs = collect_outputs(out_root)
        return

    # one book per PDF/image, or all files together as one book
    groups = [inputs] if job.mode == "merge" or len(inputs) == 1 else [[p] for p in inputs]
    from ketab_ocr.book import convert

    def progress(_k, page) -> None:
        job.done_pages += 1
        job.say(f"صفحه {job.done_pages} از {job.total_pages} انجام شد: {page.name}")
        job.message = f"در حال خواندن صفحهٔ {min(job.done_pages + 1, job.total_pages)} از {job.total_pages}…"
        if job.cancel.is_set():
            raise Cancelled

    work = job.dir / "work"
    shutil.rmtree(work, ignore_errors=True)
    for group in groups:
        has_pdf = any(p.suffix.lower() == PDF_SUFFIX for p in group)
        if job.pages and has_pdf and len(group) > 1 and not all(p.suffix.lower() == PDF_SUFFIX for p in group):
            raise ValueError("بازهٔ صفحات را فقط وقتی می‌شود داد که همهٔ فایل‌های یک سند PDF باشند")
        sources = images_as_pdfs(group, work)
        stem = safe_name(group[0].stem)[:60] or "book"
        out = out_root if len(groups) == 1 else out_root / stem
        title = job.title or group[0].stem
        pages = None
        if job.pages and has_pdf:
            from ketab_ocr.book.source import parse_page_range

            pages = parse_page_range(job.pages)
        job.say(f"شروع: {', '.join(p.name for p in group)}")
        result = convert(sources, out, pages=pages, title=title, models=models, progress=progress)
        text = html_to_text((out / "book.html").read_text(encoding="utf-8"))
        (out / "book.txt").write_text(text, encoding="utf-8-sig")  # BOM: Notepad/Word open it as UTF-8
        job.chars += len(text.strip())
        write_tables_csv(result.pages, out / "tables.csv")
    job.outputs = collect_outputs(out_root)


def images_as_pdfs(group: list[Path], work: Path) -> list[Path]:
    """Scanned images are wrapped in a PDF (one page per image, at 200 dpi) so ketab-ocr also writes a
    searchable PDF for them. Consecutive images become one PDF, so paragraphs can run across their pages."""
    from PIL import Image

    out: list[Path] = []
    run: list[Path] = []

    def flush() -> None:
        if not run:
            return
        work.mkdir(parents=True, exist_ok=True)
        target = work / (safe_name(run[0].stem)[:60] + (" +" if len(run) > 1 else "") + ".pdf")
        frames = []
        for p in run:
            with Image.open(p) as im:
                frames.append(im.convert("RGB") if im.mode not in ("L", "RGB") else im.copy())
        frames[0].save(target, "PDF", resolution=200.0, save_all=True, append_images=frames[1:])
        out.append(target)
        run.clear()

    for p in group:
        if p.suffix.lower() == PDF_SUFFIX:
            flush()
            out.append(p)
        else:
            run.append(p)
    flush()
    return out


def collect_outputs(root: Path) -> list[dict]:
    order = {"book.txt": 0, "text.txt": 0, "book.html": 1, "searchable.pdf": 2, "book.epub": 3, "tables.csv": 4}
    files = [
        p for p in root.rglob("*")
        if p.is_file() and p.parent.name not in ("pages", "assets")
    ]
    files.sort(key=lambda p: (str(p.parent.relative_to(root)), order.get(p.name, 9), p.name))
    return [{"path": p.relative_to(root).as_posix(), "size": p.stat().st_size} for p in files]


def safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name or "file"


# ----------------------------------------------------------------------------------------- text export


class _TextFromHTML(HTMLParser):
    BLOCK = {"p", "h1", "h2", "h3", "h4", "div", "figure", "figcaption", "aside", "caption", "table", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.pre = 0
        self.cells: list[str] | None = None
        self.cell: list[str] | None = None
        self.beyt: list[str] | None = None
        self.span: list[str] | None = None

    def nl(self, n: int = 1) -> None:
        text = "".join(self.parts)
        have = len(text) - len(text.rstrip("\n"))
        if text and have < n:
            self.parts.append("\n" * (n - have))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("style", "script", "title", "head"):
            self.skip += 1
        elif tag == "hr":
            self.nl(2)
            self.parts.append("──────────── ✂ ────────────")
            self.nl(2)
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "tr":
            self.cells = []
        elif tag == "td" or tag == "th":
            self.cell = []
        elif tag == "div" and "beyt" in (a.get("class") or ""):
            self.nl(1)
            self.beyt = []
        elif tag == "span" and self.beyt is not None:
            self.span = []
        elif tag in self.BLOCK:
            self.nl(2 if tag in ("h3", "table", "figure") else 1)
            if tag == "pre":
                self.pre += 1
            if tag == "figure":
                self.parts.append("[تصویر] ")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "title", "head"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th") and self.cell is not None and self.cells is not None:
            self.cells.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.cells is not None:
            self.parts.append("\t".join(self.cells) + "\n")
            self.cells = None
        elif tag == "span" and self.span is not None and self.beyt is not None:
            self.beyt.append("".join(self.span).strip())
            self.span = None
        elif tag == "div" and self.beyt is not None:
            self.parts.append("        ".join(self.beyt) + "\n")
            self.beyt = None
        elif tag in self.BLOCK:
            if tag == "pre":
                self.pre = max(0, self.pre - 1)
            self.nl(2 if tag in ("h3", "table", "figure") else 1)

    def handle_data(self, data):
        if self.skip:
            return
        for target in (self.cell, self.span):
            if target is not None:
                target.append(data)
                return
        self.parts.append(data if self.pre else re.sub(r"\s+", " ", data))

    def text(self) -> str:
        lines = [line.rstrip() for line in "".join(self.parts).split("\n")]
        out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        return out + "\n"


def html_to_text(html: str) -> str:
    parser = _TextFromHTML()
    parser.feed(html)
    parser.close()
    return parser.text()


def write_tables_csv(pages, path: Path) -> None:
    rows: list[list[str]] = []
    n = 0
    for page in pages:
        for asset in page.assets:
            if asset.label == "table" and asset.cells:
                n += 1
                if rows:
                    rows.append([])
                rows.append([f"جدول {n}", f"صفحه: {page.name}"])
                rows.extend(asset.cells)
    if not rows:
        return
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8-sig")  # BOM so Excel shows Persian correctly


# --------------------------------------------------------------------------------------------- http


class Handler(BaseHTTPRequestHandler):
    server_version = "KetabOCR98/1.0"

    def log_message(self, fmt, *args):  # quiet console
        pass

    # -- helpers
    def send_json(self, data, status=HTTPStatus.OK):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def fail(self, status, message):
        self.send_json({"error": message}, status)

    def read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def send_file(self, path: Path, download_name: str | None = None, inline=False):
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/json",):
            ctype += "; charset=utf-8"
        size = path.stat().st_size
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        name = download_name or path.name
        kind = "inline" if inline else "attachment"
        ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
        self.send_header("Content-Disposition", f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}")
        self.end_headers()
        with path.open("rb") as f:
            shutil.copyfileobj(f, self.wfile, 1024 * 256)

    def job_or_404(self, job_id: str) -> Job | None:
        job = STORE.get(job_id) if JOB_ID.match(job_id) else None
        if job is None:
            self.fail(HTTPStatus.NOT_FOUND, "کار پیدا نشد")
        return job

    def local_only(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            self.fail(HTTPStatus.FORBIDDEN, "only localhost")
            return False
        return True

    # -- routes
    def do_GET(self):
        if not self.local_only():
            return
        url = urlparse(self.path)
        parts = [unquote(p) for p in url.path.strip("/").split("/") if p]
        if not parts:
            return self.send_file(INDEX, inline=True)
        if parts == ["api", "jobs"]:
            return self.send_json({"jobs": STORE.listing(), "busy": STORE.current.id if STORE.current else None})
        if len(parts) == 3 and parts[:2] == ["api", "jobs"]:
            job = self.job_or_404(parts[2])
            if job:
                d = job.to_dict()
                d["log"] = job.log[-60:]
                d["log_total"] = job.log_total
                d["preview"] = preview_text(job)
                self.send_json(d)
            return
        if parts == ["api", "ping"]:
            return self.send_json({"ok": True, "models_loaded": bool(MODELS)})
        if len(parts) >= 3 and parts[0] in ("dl", "view"):
            job = self.job_or_404(parts[1])
            if not job:
                return
            if parts[0] == "dl" and parts[2:] == ["all.zip"]:
                return self.send_zip(job)
            root = (job.dir / "out").resolve()
            target = (root / "/".join(parts[2:])).resolve()
            if root not in target.parents or not target.is_file():
                return self.fail(HTTPStatus.NOT_FOUND, "فایل پیدا نشد")
            base = safe_name(Path(job.files[0]).stem if job.files else job.id)
            name = target.name if parts[0] == "view" else f"{base} - {target.name}"
            return self.send_file(target, name, inline=parts[0] == "view")
        self.fail(HTTPStatus.NOT_FOUND, "not found")

    def do_POST(self):
        if not self.local_only():
            return
        parts = [unquote(p) for p in urlparse(self.path).path.strip("/").split("/") if p]
        if parts == ["api", "jobs"]:
            opts = self.read_json()
            mode = opts.get("mode") if opts.get("mode") in ("auto", "merge", "line") else "auto"
            pages = re.sub(r"\s+", "", str(opts.get("pages") or ""))
            if pages and not re.fullmatch(r"[0-9,\-]+", pages):
                return self.fail(HTTPStatus.BAD_REQUEST, "بازهٔ صفحات نامعتبر است (مثال: 1-5,8)")
            version = opts.get("version") if opts.get("version") in ("v8", "v3") else "v8"
            job = Job(mode=mode, pages=pages, title=str(opts.get("title") or "")[:200], version=version,
                      english=bool(opts.get("english", True)))
            (job.dir / "input").mkdir(parents=True, exist_ok=True)
            STORE.add(job)
            return self.send_json({"id": job.id})
        if len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[3] in ("start", "cancel"):
            job = self.job_or_404(parts[2])
            if not job:
                return
            if parts[3] == "cancel":
                job.cancel.set()
                if job.status == "queued":
                    job.status, job.message = "cancelled", "لغو شد"
                    job.save()
                return self.send_json(job.to_dict())
            if job.status in ("queued", "running"):
                return self.fail(HTTPStatus.CONFLICT, "این کار در حال اجراست")
            if not job.files:
                return self.fail(HTTPStatus.BAD_REQUEST, "فایلی آپلود نشده")
            job.cancel.clear()
            job.status, job.message, job.error = "queued", "در صف انتظار…", ""
            job.save()
            STORE.queue.put(job.id)
            return self.send_json(job.to_dict())
        self.fail(HTTPStatus.NOT_FOUND, "not found")

    def do_PUT(self):
        if not self.local_only():
            return
        url = urlparse(self.path)
        parts = [unquote(p) for p in url.path.strip("/").split("/") if p]
        if len(parts) != 5 or parts[:2] != ["api", "jobs"] or parts[3] != "file":
            return self.fail(HTTPStatus.NOT_FOUND, "not found")
        job = self.job_or_404(parts[2])
        if not job:
            return
        if job.status not in ("new",):
            return self.fail(HTTPStatus.CONFLICT, "این کار قبلاً شروع شده")
        name = safe_name(parts[4])
        suffix = Path(name).suffix.lower()
        if suffix != PDF_SUFFIX and suffix not in IMAGE_SUFFIXES:
            return self.fail(HTTPStatus.BAD_REQUEST, f"نوع فایل پشتیبانی نمی‌شود: {suffix or name}")
        size = int(self.headers.get("Content-Length") or 0)
        if size <= 0 or size > MAX_UPLOAD:
            return self.fail(HTTPStatus.BAD_REQUEST, "اندازهٔ فایل نامعتبر است")
        target = job.dir / "input" / name
        stem, k = target.stem, 1
        while target.exists():
            k += 1
            target = target.with_name(f"{stem} ({k}){suffix}")
        left = size
        with target.open("wb") as f:
            while left:
                chunk = self.rfile.read(min(left, 1024 * 1024))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        job.files.append(target.name)
        job.save()
        self.send_json({"ok": True, "name": target.name})

    def do_DELETE(self):
        if not self.local_only():
            return
        parts = [unquote(p) for p in urlparse(self.path).path.strip("/").split("/") if p]
        if len(parts) == 3 and parts[:2] == ["api", "jobs"]:
            if not JOB_ID.match(parts[2]):
                return self.fail(HTTPStatus.NOT_FOUND, "کار پیدا نشد")
            if STORE.remove(parts[2]):
                return self.send_json({"ok": True})
            return self.fail(HTTPStatus.CONFLICT, "کار در حال اجراست یا وجود ندارد")
        self.fail(HTTPStatus.NOT_FOUND, "not found")

    def send_zip(self, job: Job):
        root = job.dir / "out"
        if not root.is_dir():
            return self.fail(HTTPStatus.NOT_FOUND, "هنوز خروجی‌ای ساخته نشده")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(root.rglob("*")):
                if p.is_file() and not (p.parent.name == "pages" and p.suffix == ".jpg"):
                    z.write(p, p.relative_to(root).as_posix())
        data = buf.getvalue()
        base = safe_name(Path(job.files[0]).stem if job.files else job.id)
        name = f"{base} - OCR.zip"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f"attachment; filename=\"ocr.zip\"; filename*=UTF-8''{quote(name)}")
        self.end_headers()
        self.wfile.write(data)


def preview_text(job: Job, limit: int = 60000) -> str:
    if job.status != "done":
        return ""
    root = job.dir / "out"
    for name in ("book.txt", "text.txt"):
        files = sorted(root.rglob(name))
        if files:
            chunks = []
            for f in files:
                head = f"===== {f.parent.name} =====\n" if len(files) > 1 else ""
                chunks.append(head + f.read_text(encoding="utf-8-sig"))
            text = "\n".join(chunks)
            return text if len(text) <= limit else text[:limit] + "\n\n… (ادامه در فایل دانلودی)"
    return ""


# --------------------------------------------------------------------------------------------- main


def main() -> None:
    global STORE
    parser = argparse.ArgumentParser(description="Ketab OCR 98 dashboard")
    parser.add_argument("--port", type=int, default=8098)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger().addHandler(JobLogHandler())
    STORE = Store()
    threading.Thread(target=worker, daemon=True).start()

    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError:
        print(f"Port {args.port} is busy — maybe the dashboard is already running. Opening it…")
        if not args.no_browser:
            webbrowser.open(f"http://127.0.0.1:{args.port}/")
        return
    url = f"http://127.0.0.1:{args.port}/"
    print("=" * 56)
    print("  KETAB OCR 98 dashboard is running")
    print(f"  {url}")
    print("  Close this window (or press Ctrl+C) to stop it.")
    print("=" * 56)
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
