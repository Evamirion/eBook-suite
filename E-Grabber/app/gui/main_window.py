"""
Main window for E-Grabber application.
"""
import customtkinter as ctk

from app.core.settings import Settings
from app.core.library import Library
from app.core.downloader import Downloader
from app.core.download_queue import DownloadQueue
from app.core.translator import Translator
from app.extensions.base import ExtensionManager

from app.gui.auto_tab import AutoTab
from app.gui.manual_tab import ManualTab
from app.gui.downloads_tab import DownloadsTab
from app.gui.library_tab import LibraryTab
from app.gui.settings_tab import SettingsTab
from app.gui import theme


class BigTabview(ctk.CTkTabview):
    """CTkTabview with taller tab buttons."""
    _button_height = 42


class MainWindow(ctk.CTk):
    """Main application window with tabbed interface."""

    def __init__(self, app_dir: str):
        super().__init__()
        self.app_dir = app_dir

        # Initialize core components
        self.settings = Settings(app_dir)
        self.library = Library(str(self.settings.data_dir))
        self.ext_manager = ExtensionManager(
            extensions_dir=str(self.settings.data_dir / "user_extensions")
        )
        self.downloader = Downloader(self.settings, self.library, self.ext_manager)
        self.download_queue = DownloadQueue(self.downloader, data_dir=str(self.settings.data_dir))
        self.translator = Translator(self.settings, str(self.settings.data_dir))
        self.downloader.translator = self.translator

        # Window setup
        self.title("📖 E-Grabber - Novel & Manga Downloader v1.0")
        self.geometry("1200x800")
        self.minsize(1000, 680)

        # Set theme
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        theme.apply_accent(self.settings.get("accent_color", "Blue"))

        self._setup_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self):
        self.download_queue.stop_all()
        self.download_queue.save()
        self.destroy()

    def _setup_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # ===== Header =====
        header = ctk.CTkFrame(self, height=50, corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        title_label = ctk.CTkLabel(
            header,
            text="📖 E-Grabber",
            font=("", 20, "bold"),
        )
        title_label.grid(row=0, column=0, padx=15, pady=10, sticky="w")

        subtitle = ctk.CTkLabel(
            header,
            text="Novel & Manga Downloader → EPUB",
            text_color="gray",
            font=("", 11),
        )
        subtitle.grid(row=0, column=1, padx=5, pady=10, sticky="w")

        # Extensions count
        ext_count = len(self.ext_manager.get_all_extensions())
        ext_label = ctk.CTkLabel(
            header,
            text=f"🧩 {ext_count} extension(s)",
            font=("", 11),
        )
        ext_label.grid(row=0, column=2, padx=15, pady=10, sticky="e")

        # ===== Tabview =====
        self.tabview = BigTabview(
            self, segmented_button_font=ctk.CTkFont(size=16, weight="bold")
        )
        self.tabview.grid(row=1, column=0, padx=10, pady=(5, 10), sticky="nsew")

        # Create tabs (extra spaces make the buttons wider)
        self._tab_auto_name = "   🤖 Tự động   "
        self._tab_manual_name = "   ✏️ Thủ công   "
        self._tab_downloads_name = "   ⬇️ Tiến trình tải   "
        self._tab_library_name = "   📚 Thư viện   "
        self._tab_settings_name = "   ⚙️ Cài đặt   "

        tab_auto = self.tabview.add(self._tab_auto_name)
        tab_manual = self.tabview.add(self._tab_manual_name)
        tab_downloads = self.tabview.add(self._tab_downloads_name)
        tab_library = self.tabview.add(self._tab_library_name)
        tab_settings = self.tabview.add(self._tab_settings_name)

        # Setup tab layouts
        for t in (tab_auto, tab_manual, tab_downloads, tab_library, tab_settings):
            t.grid_columnconfigure(0, weight=1)
            t.grid_rowconfigure(0, weight=1)

        def open_downloads():
            self.tabview.set(self._tab_downloads_name)

        # Initialize tabs
        self.auto_tab = AutoTab(
            tab_auto, self.downloader, self.settings,
            download_queue=self.download_queue, open_downloads=open_downloads,
        )
        self.auto_tab.grid(row=0, column=0, sticky="nsew")

        self.manual_tab = ManualTab(
            tab_manual, self.downloader, self.settings,
            download_queue=self.download_queue, open_downloads=open_downloads,
        )
        self.manual_tab.grid(row=0, column=0, sticky="nsew")

        self.downloads_tab = DownloadsTab(tab_downloads, self.download_queue, self.settings)
        self.downloads_tab.grid(row=0, column=0, sticky="nsew")

        self.library_tab = LibraryTab(
            tab_library, self.library, self.downloader,
            self.settings, self.ext_manager
        )
        self.library_tab.grid(row=0, column=0, sticky="nsew")

        # Cross-tab wiring
        self.download_queue.on_change = self.downloads_tab.handle_queue_event
        self.download_queue.on_library_changed = lambda: self.after(0, self.library_tab.refresh_list)
        self.auto_tab.on_library_changed = self.library_tab.refresh_list

        def open_in_auto(url):
            self.tabview.set(self._tab_auto_name)
            self.auto_tab.load_url(url)

        self.library_tab.open_in_auto = open_in_auto

        # Display-only translation
        self.auto_tab.translator = self.translator
        self.manual_tab.translator = self.translator
        self.library_tab.translator = self.translator

        def on_translate_changed():
            self.auto_tab._tr_requested = set()
            self.library_tab._tr_requested = set()
            self.auto_tab.render_info()
            self.library_tab.refresh_list()

        self.settings_tab = SettingsTab(tab_settings, self.settings, self.ext_manager,
                                        translator=self.translator)
        self.settings_tab.grid(row=0, column=0, sticky="nsew")
        self.settings_tab.on_translate_changed = on_translate_changed

        # ===== Status Bar =====
        status_bar = ctk.CTkFrame(self, height=25, corner_radius=0)
        status_bar.grid(row=2, column=0, sticky="ew")

        ctk.CTkLabel(
            status_bar,
            text=f"📂 Thư mục tải: {self.settings.download_dir}",
            font=("", 10),
            text_color="gray",
        ).pack(side="left", padx=10, pady=3)

        ctk.CTkLabel(
            status_bar,
            text="E-Grabber v1.0.0",
            font=("", 10),
            text_color="gray",
        ).pack(side="right", padx=10, pady=3)
