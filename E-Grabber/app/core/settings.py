"""
Settings manager for E-Grabber.
Handles application configuration persistence in setting.ini inside the app directory.
"""
import configparser
import json
from pathlib import Path

DEFAULT_SETTINGS = {
    "download_dir": "",  # Empty means app directory/downloads
    "default_delay_ms": 500,
    "theme": "dark",
    "language": "vi",
    "max_retries": 3,
    "timeout_seconds": 30,
    "max_concurrent_same_site": 1,
    "max_concurrent_total": 3,
    "library_sort": "updated",
    "library_sort_desc": False,
    "translate_enabled": False,   # show translated metadata in the app (never in EPUB)
    "translate_target": "vi",
    "translate_provider": "google",
    "deepl_api_key": "",
    "auto_title_selectors": "h1, h2.chapter-title, .chapter-title, .chap-title, #chapter-title",
    "auto_content_selectors": "div#chapter-c, #chapter-content, .chapter-content, .chapter-c, #content, .txt, article",
    "auto_toc_selectors": "#list, .listmain, #chapterlist, .chapter-list, #chapter-list, ul.chapter, .list-chapter, dl.chapterlist, .mulu, #mulu",
    "accent_color": "Blue",
    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

_INT_KEYS = {"default_delay_ms", "max_retries", "timeout_seconds", "max_concurrent_same_site", "max_concurrent_total"}
_BOOL_KEYS = {"translate_enabled", "library_sort_desc"}
_TRANSLATE_KEYS = {"translate_enabled", "translate_target", "translate_provider", "deepl_api_key"}


class Settings:
    def __init__(self, app_dir: str):
        self.app_dir = Path(app_dir)
        self.data_dir = self.app_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.ini_file = self.app_dir / "setting.ini"
        self.legacy_json_file = self.data_dir / "settings.json"
        self._settings = dict(DEFAULT_SETTINGS)
        if not self._settings["download_dir"]:
            self._settings["download_dir"] = str(self.app_dir / "downloads")
        self.load()

    def load(self):
        """Load settings from setting.ini (migrating from data/settings.json if needed)."""
        if self.ini_file.exists():
            cp = configparser.ConfigParser(interpolation=None)
            try:
                cp.read(self.ini_file, encoding="utf-8")
                for section in ("General", "Translate"):
                    if not cp.has_section(section):
                        continue
                    for key in cp.options(section):
                        if key not in DEFAULT_SETTINGS:
                            continue
                        if key in _INT_KEYS:
                            try:
                                self._settings[key] = cp.getint(section, key)
                            except ValueError:
                                pass
                        elif key in _BOOL_KEYS:
                            try:
                                self._settings[key] = cp.getboolean(section, key)
                            except ValueError:
                                pass
                        else:
                            val = cp.get(section, key).strip()
                            if val or key != "download_dir":
                                self._settings[key] = val
            except (configparser.Error, OSError):
                pass
        else:
            # Migrate from legacy data/settings.json if present
            if self.legacy_json_file.exists():
                try:
                    with open(self.legacy_json_file, "r", encoding="utf-8") as f:
                        saved = json.load(f)
                    if isinstance(saved, dict):
                        for k, v in saved.items():
                            if k in DEFAULT_SETTINGS:
                                self._settings[k] = v
                except (json.JSONDecodeError, OSError):
                    pass
            # Always create setting.ini on first run
            self.save()

        if not self._settings.get("download_dir"):
            self._settings["download_dir"] = str(self.app_dir / "downloads")
        Path(self._settings["download_dir"]).mkdir(parents=True, exist_ok=True)

    def save(self):
        """Save settings to setting.ini in the app directory."""
        cp = configparser.ConfigParser(interpolation=None)
        cp["General"] = {}
        cp["Translate"] = {}
        for key, val in self._settings.items():
            section = "Translate" if key in _TRANSLATE_KEYS else "General"
            cp[section][key] = str(val)
        with open(self.ini_file, "w", encoding="utf-8") as f:
            cp.write(f)

    def get(self, key: str, default=None):
        return self._settings.get(key, default)

    def set(self, key: str, value):
        self._settings[key] = value
        self.save()

    @property
    def download_dir(self) -> str:
        return self._settings["download_dir"]

    @download_dir.setter
    def download_dir(self, value: str):
        self._settings["download_dir"] = value
        Path(value).mkdir(parents=True, exist_ok=True)
        self.save()

    @property
    def default_delay_ms(self) -> int:
        return self._settings["default_delay_ms"]

    @default_delay_ms.setter
    def default_delay_ms(self, value: int):
        self._settings["default_delay_ms"] = max(0, int(value))
        self.save()

    @property
    def user_agent(self) -> str:
        return self._settings["user_agent"]

    @property
    def timeout(self) -> int:
        return self._settings["timeout_seconds"]

    @property
    def max_retries(self) -> int:
        return self._settings["max_retries"]

    def to_dict(self) -> dict:
        return dict(self._settings)
