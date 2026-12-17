"""Small text helpers."""
import unicodedata


def fold_text(text: str) -> str:
    """Lower-case, accent-insensitive form for searching ('Đấu La' -> 'dau la')."""
    t = (text or "").replace("đ", "d").replace("Đ", "D")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.casefold().split())
