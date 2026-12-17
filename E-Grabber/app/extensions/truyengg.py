"""
Extension for TruyenGG (truyenggvn.com and mirror domains) - Vietnamese manga site.

Structure (verified 2026-11-28):
  Story page:   https://truyenggvn.com/truyen-tranh/{slug}-{id}
  Chapter page: https://truyenggvn.com/truyen-tranh/{slug}-{id}-chap-{n}.html
                (fractional chapters use hyphens, e.g. -chap-370-1.html for 370.1)
  Title:        h1[itemprop=name]
  Cover:        .book_avatar img, img[itemprop=image]  (src / data-original / data-src / data-fb)
  Author:       .book-counts li (.book-counts__label "Tác giả" -> .book-counts__value)
                fallback: li.author a, or "Tác giả (nguyên tác): ..." in .story-detail-info
  Genres:       .book-genres a, ul.list01 a
  Status:       .book-counts li (.book-counts__label "Tình trạng" -> .book-counts__value)
                fallback: li.status p.col-xs-9
  Summary:      .story-detail-info.detail-content, .story-detail-info
  Chapters:     .works-chapter-list .works-chapter-item a  (newest first, all on one page)
  Images:       .page-chapter img  (data-original / data-src / src, backup: data-cdn)
                excludes placeholder spinners such as stress.gif; CDN requires Referer header.
"""
import html as html_lib
import re
import requests
from urllib.parse import urlparse, urljoin
from bs4 import BeautifulSoup
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent, parse_chapter_sort_key

PLACEHOLDER_AUTHORS = {
    "truyengg",
    "truyenggvn",
    "truyenqq",
    "đang cập nhật",
    "dang cap nhat",
    "updating",
    "không rõ",
    "khong ro",
    "unknown",
    "",
}

CDN_HOSTS = ("hinhhinh", "truyenvua")
CHAP_SUFFIX_RE = re.compile(r"-chap-\d[\d.\-_]*$", re.IGNORECASE)


class TruyenGGExtension(BaseExtension):

    @property
    def name(self) -> str:
        return "TruyenGG"

    @property
    def site_url(self) -> str:
        return "https://truyenggvn.com"

    @property
    def supported_domains(self) -> list[str]:
        # Matches truyenggvn.com and potential TruyenGG mirror domains
        return ["truyenggvn.com", "truyengg"]

    @property
    def is_manga(self) -> bool:
        return True

    @property
    def icon(self) -> str:
        return "🐉"

    # ───────────────────────── helpers ─────────────────────────

    def _base(self, url: str) -> str:
        p = urlparse(url or "")
        if p.netloc and not any(cdn in p.netloc.lower() for cdn in CDN_HOSTS):
            return f"{p.scheme or 'https'}://{p.netloc}"
        return self.site_url

    @staticmethod
    def _is_chapter_url(url: str) -> bool:
        clean = (url or "").split("#")[0].split("?")[0].rstrip("/")
        clean = re.sub(r"\.html$", "", clean, flags=re.IGNORECASE)
        return bool(CHAP_SUFFIX_RE.search(clean))

    @staticmethod
    def _book_url(url: str) -> str:
        """Accept a story URL or a chapter URL and return the story URL."""
        clean = (url or "").split("#")[0].split("?")[0].rstrip("/")
        clean = re.sub(r"\.html$", "", clean, flags=re.IGNORECASE)
        return CHAP_SUFFIX_RE.sub("", clean)

    @staticmethod
    def _normalize_url(raw: str, base_url: str) -> str:
        raw = (raw or "").strip()
        if not raw or raw.startswith("data:"):
            return ""
        if raw.startswith("//"):
            return "https:" + raw
        if raw.startswith("/"):
            return urljoin(base_url, raw)
        return raw

    @staticmethod
    def _is_valid_img(url: str) -> bool:
        if not url or url.startswith("data:"):
            return False
        low = url.lower().split("?")[0]
        if "stress.gif" in low or low.endswith((".gif", ".svg")):
            return False
        return True

    def _soup(self, url: str, session=None, referer: str = None) -> BeautifulSoup:
        s = session or requests.Session()
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
        }
        if referer:
            headers["Referer"] = referer
        resp = s.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        resp.encoding = "utf-8"
        return BeautifulSoup(resp.text, "lxml")

    def _book_soup(self, url: str, session=None) -> tuple[str, BeautifulSoup]:
        """Fetch the story page; if input was a chapter URL with an older slug, resolve via breadcrumb."""
        book = self._book_url(url)
        is_chap = self._is_chapter_url(url)
        try:
            soup = self._soup(book, session)
            if soup.select_one("h1[itemprop=name], .works-chapter-list, .story-detail-info"):
                return book, soup
        except requests.HTTPError:
            if not is_chap:
                raise

        if is_chap:
            chap_soup = self._soup(url, session, referer=self._base(url) + "/")
            for a in chap_soup.select("a[href*='/truyen-tranh/']"):
                href = self._normalize_url(a.get("href", ""), url)
                if href and not self._is_chapter_url(href):
                    resolved = self._book_url(href)
                    return resolved, self._soup(resolved, session, referer=url)

        return book, self._soup(book, session)

    def get_image_headers(self, page_url: str) -> dict:
        return {"Referer": self._base(page_url) + "/"}

    @staticmethod
    def _count_value(soup: BeautifulSoup, keywords: tuple[str, ...]) -> str:
        for li in soup.select(".book-counts li"):
            label_el = li.select_one(".book-counts__label")
            value_el = li.select_one(".book-counts__value")
            label = (label_el.get_text(" ", strip=True) if label_el else li.get_text(" ", strip=True)).lower()
            if any(k in label for k in keywords):
                if value_el:
                    return value_el.get_text(" ", strip=True)
                txt = li.get_text(" ", strip=True)
                for k in keywords:
                    txt = re.sub(rf"(?i)^{re.escape(k)}\s*[:：]?\s*", "", txt).strip()
                return txt
        return ""

    # ───────────────────────── novel info ─────────────────────────

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        book, soup = self._book_soup(url, session)

        title_el = (
            soup.select_one("h1[itemprop=name]")
            or soup.select_one(".book_other h1, .book_info h1, h1")
        )
        title = title_el.get_text(" ", strip=True) if title_el else "Không rõ"

        detail = (
            soup.select_one(".story-detail-info.detail-content")
            or soup.select_one(".story-detail-info")
            or soup.select_one(".detail-content")
        )

        # Author
        author = self._count_value(soup, ("tác giả",))
        if not author:
            a = soup.select_one("li.author a, li.author p.col-xs-9")
            if a:
                author = a.get_text(" ", strip=True)
        if author.strip().lower() in PLACEHOLDER_AUTHORS and detail:
            m = re.search(
                r"Tác giả(?:\s+nguyên tác)?\s*[:：]\s*([^\n]+)",
                detail.get_text("\n", strip=True),
                flags=re.IGNORECASE,
            )
            if m:
                author = m.group(1).strip().rstrip(".")
        if author.strip().lower() in PLACEHOLDER_AUTHORS:
            author = "Không rõ"

        # Cover image
        cover_url = ""
        img = soup.select_one(".book_avatar img, img[itemprop=image]")
        if img:
            for attr in ("src", "data-original", "data-src", "data-fb"):
                candidate = self._normalize_url(img.get(attr, ""), book)
                if self._is_valid_img(candidate):
                    cover_url = candidate
                    break

        # Genres (deduplicated, preserving order)
        genres = []
        for g in soup.select(".book-genres a, ul.list01 a, .list01 a"):
            txt = g.get_text(" ", strip=True)
            if txt and txt not in genres:
                genres.append(txt)

        # Status
        status = self._count_value(soup, ("tình trạng", "trạng thái"))
        if not status:
            st = soup.select_one("li.status p.col-xs-9, li.status, .fx-status")
            if st:
                status = re.sub(
                    r"(?i)^(tình trạng|trạng thái)\s*[:：]?\s*",
                    "",
                    st.get_text(" ", strip=True),
                ).strip()

        # Description
        description = ""
        if detail:
            detail_clone = BeautifulSoup(str(detail), "lxml")
            root = detail_clone.select_one("div") or detail_clone
            for junk in root.select("script, style, button, a[href*='the-loai'], .morelink"):
                junk.decompose()
            for a in root.find_all("a"):
                if a.get_text(" ", strip=True).lower() in ("xem thêm", "thu gọn", "xem them", "thu gon"):
                    a.decompose()

            paras = [
                p.get_text(" ", strip=True)
                for p in root.find_all("p")
                if p.get_text(" ", strip=True)
            ]
            if not paras:
                lines = [
                    ln.strip()
                    for ln in root.get_text("\n", strip=True).splitlines()
                    if ln.strip() and ln.strip().lower() not in ("xem thêm", "thu gọn")
                ]
                paras = lines
            description = "".join(f"<p>{html_lib.escape(p)}</p>" for p in paras)

        return NovelInfo(
            title=title,
            author=author,
            cover_url=cover_url,
            description=description,
            genres=genres,
            status=status,
            url=book,
        )

    # ───────────────────────── chapter list ─────────────────────────

    @staticmethod
    def _chap_number(href: str, title: str) -> float:
        m_title = re.search(
            r"(?:chương|chuong|chap(?:ter)?)\s*(\d+(?:\.\d+)?)",
            title or "",
            flags=re.IGNORECASE,
        )
        clean_href = (href or "").split("#")[0].split("?")[0]
        m_href = re.search(
            r"-chap-(\d+(?:[.-]\d+)?)(?:\.html)?$",
            clean_href,
            flags=re.IGNORECASE,
        )
        if m_href:
            raw_num = m_href.group(1).replace("-", ".")
            try:
                href_val = float(raw_num)
                if m_title:
                    title_val = float(m_title.group(1))
                    return href_val if int(href_val) == int(title_val) else title_val
                return href_val
            except ValueError:
                pass
        if m_title:
            try:
                return float(m_title.group(1))
            except ValueError:
                pass
        return 0.0

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        book, soup = self._book_soup(url, session)

        links = (
            soup.select(".works-chapter-list .works-chapter-item a")
            or soup.select(".works-chapter-list .name-chap a")
            or soup.select(".works-chapter-list a[href*='-chap-']")
            or soup.select(".list_chapter a[href*='-chap-']")
        )

        seen, items = set(), []
        for a in links:
            href = self._normalize_url(a.get("href", ""), book)
            if not self._is_chapter_url(href) or href in seen:
                continue
            seen.add(href)

            a_clone = BeautifulSoup(str(a), "lxml")
            for tm in a_clone.select(".time-chap"):
                tm.decompose()
            chap_title = a_clone.get_text(" ", strip=True)
            items.append((href, chap_title))

        # Site lists newest first -> reverse first so equal numbers keep chronological order, then sort
        items.reverse()
        items.sort(key=lambda it: parse_chapter_sort_key(it[0], it[1]))

        result = []
        for i, (href, chap_title) in enumerate(items):
            _, parts = parse_chapter_sort_key(href, chap_title)
            label = chap_title or (f"Chương {'.'.join(str(p) for p in parts)}" if parts else f"Chương {i + 1}")
            result.append(ChapterInfo(index=i + 1, title=label, url=href))
        return result

    # ───────────────────────── chapter content ─────────────────────────

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        soup = self._soup(chapter_url, session, referer=self._book_url(chapter_url))

        title = ""
        h1 = soup.select_one("h1")
        if h1:
            title = re.sub(r"\s+", " ", h1.get_text(" ", strip=True))
            # "Đại Quản Gia Là Ma Hoàng - Chapter 941" -> "Chapter 941"
            if " - " in title:
                title = title.rsplit(" - ", 1)[-1].strip()

        images, fallbacks = [], []
        imgs = (
            soup.select(".page-chapter img")
            or soup.select(".chapter_content img")
            or soup.select(".content_detail img")
        )

        for img in imgs:
            candidates = []
            for attr in ("data-original", "data-src", "src", "data-cdn"):
                val = self._normalize_url(img.get(attr, ""), chapter_url)
                if self._is_valid_img(val) and val not in candidates:
                    candidates.append(val)

            if not candidates:
                continue

            primary = candidates[0]
            if primary in images:
                continue

            cdn = self._normalize_url(img.get("data-cdn", ""), chapter_url)
            fallback = cdn if (self._is_valid_img(cdn) and cdn != primary) else (
                candidates[1] if len(candidates) > 1 else ""
            )

            images.append(primary)
            fallbacks.append(fallback)

        return ChapterContent(
            title=title,
            images=images,
            image_fallbacks=fallbacks,
            is_manga=True,
        )

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        chap_str = str(chapter_num).replace(".", "-")
        return f"{self._book_url(base_url)}-chap-{chap_str}.html"