"""
EPUB builder for E-Grabber.
Creates EPUB files from downloaded chapter content.
"""
import os
import re
import io
import uuid
import random
import requests
from pathlib import Path
from typing import Optional

from ebooklib import epub
from PIL import Image

from app.extensions.base import ChapterContent, NovelInfo


class EpubBuilder:
    """Builds EPUB files from novel/manga chapter data."""

    def __init__(self, output_dir: str):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def build_novel_epub(
        self,
        novel_info: NovelInfo,
        chapters: list[tuple[str, ChapterContent]],
        cover_image_data: Optional[bytes] = None,
        cover_content_type: str = "image/jpeg",
        progress_callback=None,
        filename: Optional[str] = None,
    ) -> str:
        """
        Build an EPUB file for a novel (text-based).

        Args:
            novel_info: Novel metadata.
            chapters: List of (chapter_title, ChapterContent) tuples.
            cover_image_data: Raw bytes of cover image (optional).
            cover_content_type: MIME type of cover image.
            progress_callback: Callable(current, total, message) for progress.

        Returns:
            Path to the generated EPUB file.
        """
        book = epub.EpubBook()

        # Metadata
        book_id = str(uuid.uuid4())
        book.set_identifier(book_id)
        book.set_title(novel_info.title)
        book.set_language("vi")
        book.add_author(novel_info.author)

        if novel_info.description:
            book.add_metadata("DC", "description", novel_info.description)

        for genre in novel_info.genres:
            book.add_metadata("DC", "subject", genre)

        # CSS
        style = self._get_novel_css()
        css_item = epub.EpubItem(
            uid="style",
            file_name="style/default.css",
            media_type="text/css",
            content=style.encode("utf-8"),
        )
        book.add_item(css_item)

        # Cover image
        if cover_image_data:
            ext = "jpg" if "jpeg" in cover_content_type else "png"
            cover_file = f"images/cover.{ext}"
            book.set_cover(cover_file, cover_image_data)

        # Description page
        desc_chapter = None
        if novel_info.description:
            desc_html = f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Giới thiệu</title>
<link rel="stylesheet" type="text/css" href="style/default.css"/></head>
<body>
<h1>Giới thiệu</h1>
<div class="info">
<p><strong>Tác giả:</strong> {novel_info.author}</p>
{f'<p><strong>Thể loại:</strong> {", ".join(novel_info.genres)}</p>' if novel_info.genres else ''}
{f'<p><strong>Tình trạng:</strong> {novel_info.status}</p>' if novel_info.status else ''}
</div>
<div class="description">{novel_info.description}</div>
</body></html>"""
            desc_chapter = epub.EpubHtml(
                title="Giới thiệu",
                file_name="intro.xhtml",
                lang="vi",
                content=desc_html.encode("utf-8"),
            )
            desc_chapter.add_item(css_item)
            book.add_item(desc_chapter)

        # Chapters
        epub_chapters = []
        total = len(chapters)
        for i, (ch_title, ch_content) in enumerate(chapters):
            if progress_callback:
                progress_callback(i + 1, total, f"Đang tạo EPUB: {ch_title}")

            safe_title = self._sanitize_html(ch_title)
            content_html = ch_content.content_html if ch_content.content_html else "<p>Không có nội dung</p>"

            chapter_html = f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>{safe_title}</title>
<link rel="stylesheet" type="text/css" href="style/default.css"/></head>
<body>
<h1>{safe_title}</h1>
<div class="chapter-content">{content_html}</div>
</body></html>"""

            ch_item = epub.EpubHtml(
                title=ch_title,
                file_name=f"chapter_{i + 1:04d}.xhtml",
                lang="vi",
                content=chapter_html.encode("utf-8"),
            )
            ch_item.add_item(css_item)
            book.add_item(ch_item)
            epub_chapters.append(ch_item)

        # Table of contents
        toc_items = []
        if desc_chapter:
            toc_items.append(desc_chapter)
        toc_items.extend(epub_chapters)
        book.toc = toc_items

        # Spine
        spine_items = ["nav"]
        if desc_chapter:
            spine_items.append(desc_chapter)
        spine_items.extend(epub_chapters)
        book.spine = spine_items

        # Navigation
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())

        # Write file
        safe_filename = self._sanitize_filename(filename or novel_info.title)
        epub_path = self.output_dir / f"{safe_filename}.epub"

        # Avoid overwriting
        # (existing file with the same name is overwritten = updated)

        epub.write_epub(str(epub_path), book)
        return str(epub_path)

    def build_manga_epub(
        self,
        novel_info: NovelInfo,
        chapters: list[tuple[str, list[bytes]]],
        cover_image_data: Optional[bytes] = None,
        progress_callback=None,
        filename: Optional[str] = None,
    ) -> str:
        """
        Build an EPUB file for manga (image-based).

        Args:
            novel_info: Manga metadata.
            chapters: List of (chapter_title, [image_bytes]) tuples.
            cover_image_data: Raw bytes of cover image.
            progress_callback: Progress callback.

        Returns:
            Path to the generated EPUB file.
        """
        book = epub.EpubBook()

        book_id = str(uuid.uuid4())
        book.set_identifier(book_id)
        book.set_title(novel_info.title)
        book.set_language("vi")
        book.add_author(novel_info.author)

        # CSS for manga
        style = self._get_manga_css()
        css_item = epub.EpubItem(
            uid="style",
            file_name="style/default.css",
            media_type="text/css",
            content=style.encode("utf-8"),
        )
        book.add_item(css_item)

        # Cover
        if cover_image_data:
            book.set_cover("images/cover.jpg", cover_image_data)

        # Chapters with images
        epub_chapters = []
        total = len(chapters)
        img_counter = 0

        for ch_idx, (ch_title, images) in enumerate(chapters):
            if progress_callback:
                progress_callback(ch_idx + 1, total, f"Đang tạo EPUB: {ch_title}")

            img_tags = []
            for img_idx, img_data in enumerate(images):
                img_counter += 1
                img_filename = f"images/ch{ch_idx + 1:04d}_img{img_idx + 1:04d}.jpg"

                # Determine image type
                content_type = "image/jpeg"
                if img_data[:8] == b'\x89PNG\r\n\x1a\n':
                    content_type = "image/png"
                    img_filename = img_filename.replace(".jpg", ".png")
                elif img_data[:4] == b'RIFF' and img_data[8:12] == b'WEBP':
                    # Convert WebP to JPEG
                    try:
                        img = Image.open(io.BytesIO(img_data))
                        buf = io.BytesIO()
                        img.convert("RGB").save(buf, format="JPEG", quality=90)
                        img_data = buf.getvalue()
                    except Exception:
                        pass

                img_item = epub.EpubItem(
                    uid=f"img_{img_counter}",
                    file_name=img_filename,
                    media_type=content_type,
                    content=img_data,
                )
                book.add_item(img_item)
                img_tags.append(f'<div class="manga-page"><img src="{img_filename}" alt="Page {img_idx + 1}"/></div>')

            safe_title = self._sanitize_html(ch_title)
            chapter_html = f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>{safe_title}</title>
<link rel="stylesheet" type="text/css" href="style/default.css"/></head>
<body>
<h1>{safe_title}</h1>
{"".join(img_tags)}
</body></html>"""

            ch_item = epub.EpubHtml(
                title=ch_title,
                file_name=f"chapter_{ch_idx + 1:04d}.xhtml",
                lang="vi",
                content=chapter_html.encode("utf-8"),
            )
            ch_item.add_item(css_item)
            book.add_item(ch_item)
            epub_chapters.append(ch_item)

        book.toc = epub_chapters
        book.spine = ["nav"] + epub_chapters
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())

        safe_filename = self._sanitize_filename(filename or novel_info.title)
        epub_path = self.output_dir / f"{safe_filename}.epub"
        # (existing file with the same name is overwritten = updated)

        epub.write_epub(str(epub_path), book)
        return str(epub_path)

    @staticmethod
    def download_image(url: str, session=None, timeout: int = 30,
                       headers: Optional[dict] = None) -> Optional[bytes]:
        """Download an image and return its bytes."""
        try:
            s = session or requests
            h = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                "Referer": url,
            }
            if headers:
                h.update(headers)
            resp = s.get(url, headers=h, timeout=timeout)
            ctype = resp.headers.get("content-type", "")
            if resp.status_code == 200 and resp.content and "html" not in ctype:
                return resp.content
        except Exception:
            pass
        return None

    @staticmethod
    def get_fallback_cover(app_dir: Optional[Path] = None) -> Optional[bytes]:
        """Pick a random image from the Cover directory, or generate a placeholder."""
        if app_dir is not None:
            root = Path(app_dir)
            for folder_name in ("Cover", "cover"):
                cover_dir = root / folder_name
                if cover_dir.is_dir():
                    exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
                    candidates = [
                        p for p in cover_dir.iterdir()
                        if p.is_file() and p.suffix.lower() in exts and p.stat().st_size > 100
                    ]
                    random.shuffle(candidates)
                    for pick in candidates:
                        try:
                            img = Image.open(pick)
                            buf = io.BytesIO()
                            img.convert("RGB").save(buf, format="JPEG", quality=90)
                            return buf.getvalue()
                        except Exception:
                            continue
                    break
        return EpubBuilder._generate_placeholder_cover()

    @staticmethod
    def _generate_placeholder_cover() -> Optional[bytes]:
        """Generate a simple placeholder cover image."""
        try:
            from PIL import ImageDraw
            img = Image.new("RGB", (300, 420), color=(45, 55, 72))
            draw = ImageDraw.Draw(img)
            draw.rectangle([80, 100, 220, 320], fill=(55, 70, 90), outline=(100, 120, 150), width=2)
            draw.rectangle([90, 110, 210, 310], fill=(65, 80, 100))
            for y in range(140, 280, 20):
                w = random.randint(60, 110)
                draw.rectangle([105, y, 105 + w, y + 6], fill=(120, 140, 160))
            draw.text((150, 350), "No Cover", fill=(150, 160, 180), anchor="mm")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            return buf.getvalue()
        except Exception:
            return None

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        """Remove invalid characters from filename."""
        name = re.sub(r'[<>:"/\\|?*]', '', name)
        name = name.strip('. ')
        return name[:200] if name else "untitled"

    @staticmethod
    def _sanitize_html(text: str) -> str:
        """Escape HTML special characters."""
        return (
            text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
        )

    @staticmethod
    def _get_novel_css() -> str:
        return """
body {
    font-family: "Segoe UI", "Noto Sans", "Arial", sans-serif;
    line-height: 1.8;
    margin: 1em;
    color: #333;
}
h1 {
    font-size: 1.4em;
    color: #2c3e50;
    margin-bottom: 0.8em;
    border-bottom: 2px solid #3498db;
    padding-bottom: 0.3em;
}
.info {
    background: #f8f9fa;
    padding: 1em;
    border-radius: 5px;
    margin-bottom: 1em;
}
.description {
    font-style: italic;
    margin: 1em 0;
    padding: 0.5em;
    border-left: 3px solid #3498db;
}
.chapter-content {
    text-align: justify;
}
.chapter-content p {
    margin: 0.5em 0;
    text-indent: 1.5em;
}
"""

    @staticmethod
    def _get_manga_css() -> str:
        return """
body {
    margin: 0;
    padding: 0;
    background: #000;
}
h1 {
    color: #fff;
    font-size: 1.2em;
    text-align: center;
    padding: 0.5em;
}
.manga-page {
    text-align: center;
    margin: 0;
    padding: 0;
}
.manga-page img {
    max-width: 100%;
    height: auto;
    display: block;
    margin: 0 auto;
}
"""
