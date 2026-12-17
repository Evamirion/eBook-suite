"""
Per-novel chapter cache for E-Grabber.

Every downloaded chapter is stored on disk so that:
  - re-downloads / updates only fetch chapters that are missing,
  - the full EPUB can be rebuilt at any time.

Layout:  {novel_dir}/.cache/{key}.json            (novel: title + html)
         {novel_dir}/.cache/{key}/meta.json        (manga: title + image files)
         {novel_dir}/.cache/{key}/000.jpg ...
"""
import hashlib
import json
from pathlib import Path

from app.extensions.base import ChapterContent


class ChapterCache:
    def __init__(self, novel_dir: str):
        self.dir = Path(novel_dir) / ".cache"
        self.dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def key(url: str) -> str:
        return hashlib.md5(url.encode("utf-8")).hexdigest()[:16]

    def has(self, url: str) -> bool:
        k = self.key(url)
        return (self.dir / f"{k}.json").exists() or (self.dir / k / "meta.json").exists()

    def cached_urls(self, urls) -> set:
        return {u for u in urls if self.has(u)}

    # ---- novel ----
    def save_text(self, url: str, content: ChapterContent):
        data = {"url": url, "title": content.title, "content_html": content.content_html}
        (self.dir / f"{self.key(url)}.json").write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8")

    # ---- manga ----
    def save_images(self, url: str, title: str, images: list[bytes]):
        d = self.dir / self.key(url)
        d.mkdir(parents=True, exist_ok=True)
        names = []
        for i, data in enumerate(images):
            ext = "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else (
                "webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else "jpg")
            name = f"{i:03d}.{ext}"
            (d / name).write_bytes(data)
            names.append(name)
        (d / "meta.json").write_text(
            json.dumps({"url": url, "title": title, "images": names}, ensure_ascii=False),
            encoding="utf-8")

    def load(self, url: str):
        """Returns ('text', ChapterContent) | ('images', title, [bytes]) | None."""
        k = self.key(url)
        f = self.dir / f"{k}.json"
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            return "text", ChapterContent(title=d.get("title", ""), content_html=d.get("content_html", ""))
        meta = self.dir / k / "meta.json"
        if meta.exists():
            d = json.loads(meta.read_text(encoding="utf-8"))
            imgs = [(self.dir / k / n).read_bytes() for n in d.get("images", [])
                    if (self.dir / k / n).exists()]
            return "images", d.get("title", ""), imgs
        return None
