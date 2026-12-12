"""Per-user settings storage and its Tkinter editor."""
import json
import os
import re
from pathlib import Path
from tkinter import StringVar, Toplevel
from tkinter import ttk
from urllib.parse import urlparse

from dotenv import load_dotenv

from frontend.translation.languages import Language


load_dotenv(Path(__file__).resolve().parents[2] / ".env")


# Add new application settings here. Existing user files are merged with these
# defaults, so adding a setting later does not invalidate older files.
DEFAULT_SETTINGS = {
    "language": Language.DEFAULT_CODE,
    "theme": "light",
    "server_url": os.getenv("MESSENGER_SERVER_URL", "ws://localhost:8765").strip(),
    # Explicitly added contacts are local preferences. Conversations discovered
    # from server history are merged into this list when the app starts.
    "contacts": [],
    # None means use the operating system's current default device.
    "audio_input_device": None,
    "audio_output_device": None,
}


def available_audio_devices(direction):
    """Return display-label/device-index pairs for available audio devices."""
    choices = [("System default", None)]
    try:
        import sounddevice as sd
        capability = "max_input_channels" if direction == "input" else "max_output_channels"
        for index, device in enumerate(sd.query_devices()):
            if device[capability] > 0:
                choices.append((f"{index}: {device['name']}", index))
    except Exception:
        # The default option is still valid; recording will explain a missing
        # audio backend or device when the user attempts to use it.
        pass
    return choices


class UserSettings:
    """Load and save a user's settings in ``settings/<username>.json``."""

    DIRECTORY = Path(__file__).resolve().parents[2] / "settings"

    def __init__(self, username):
        self.username = username
        self.path = self.DIRECTORY / f"{self._safe_filename(username)}.json"
        self.data = self.load()

    @staticmethod
    def _safe_filename(username):
        """Keep user-controlled names inside the settings directory."""
        filename = re.sub(r"[^A-Za-z0-9_.-]", "_", str(username)).strip(".")
        return filename or "user"

    def load(self):
        settings = DEFAULT_SETTINGS.copy()
        try:
            with self.path.open(encoding="utf-8") as file:
                saved_settings = json.load(file)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            saved_settings = {}

        if isinstance(saved_settings, dict):
            # Preserve unknown keys so future versions can safely add options.
            settings.update(saved_settings)
        if settings.get("language") not in Language.AVAILABLE:
            settings["language"] = Language.DEFAULT_CODE
        if settings.get("theme") not in {"light", "dark"}:
            settings["theme"] = "light"
        if not isinstance(settings.get("contacts"), list):
            settings["contacts"] = []
        for name in ("audio_input_device", "audio_output_device"):
            if not isinstance(settings.get(name), int) or isinstance(settings.get(name), bool):
                settings[name] = None
        return settings

    def get(self, name, default=None):
        return self.data.get(name, default)

    def update(self, **values):
        self.data.update(values)

    def save(self):
        """Atomically write the complete settings dictionary to disk."""
        self.DIRECTORY.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(".tmp")
        with temporary_path.open("w", encoding="utf-8") as file:
            json.dump(self.data, file, ensure_ascii=False, indent=2)
            file.write("\n")
        temporary_path.replace(self.path)


class SettingInterface:
    """A focused settings dialog that can grow with ``DEFAULT_SETTINGS``."""

    LANGUAGE_OPTIONS = (
        ("eng", "language_english_option"),
        ("ukr", "language_ukrainian_option"),
    )
    THEME_OPTIONS = (
        ("light", "theme_light_option"),
        ("dark", "theme_dark_option"),
    )

    style = ttk.Style()
    style.theme_use("clam")

    style.configure(
        "My.TCombobox",
        fieldbackground="#2b2b2b",   # фон поля
        background="#444444",        # фон кнопки зі стрілкою
        foreground="#000000",          # колір тексту
        arrowcolor="#ffffff",          # колір стрілки
        bordercolor="#555555",
    )

    # колір у різних станах (readonly, активний тощо)
    style.map(
        "My.TCombobox",
        fieldbackground=[("readonly", "#2b2b2b")],
        foreground=[("readonly", "#000000")],
        selectbackground=[("readonly", "#2b2b2b")],
        selectforeground=[("readonly", "#000000")],
    )

    def __init__(self, parent, login, on_saved=None, on_closed=None):
        self.login = login
        self.on_saved = on_saved
        self.on_closed = on_closed
        self._closed = False
        self.settings = UserSettings(login.username)
        self.text = Language.load_language(self.settings.get("language"))
        self.window = Toplevel(parent)
        self.window.title(self._("settings_window_title"))
        self.window.geometry("420x475")
        self.window.resizable(False, False)
        self.window.transient(parent)
        self.window.protocol("WM_DELETE_WINDOW", self.close)

        form = ttk.Frame(self.window, padding=24)
        form.pack(expand=True, fill="both")
        ttk.Label(form, text=self._("settings_heading"), font=("Arial", 16, "bold")).pack(
            anchor="w", pady=(0, 18)
        )

        ttk.Label(form, text=self._("language_label")).pack(anchor="w")
        self.language_by_label = {
            self._(translation_key): code for code, translation_key in self.LANGUAGE_OPTIONS
        }
        self.label_by_language = {
            code: label for label, code in self.language_by_label.items()
        }
        self.language_value = StringVar(
            value=self.label_by_language[self.settings.get("language")]
        )
        ttk.Combobox(
            form,
            textvariable=self.language_value,
            values=tuple(self.language_by_label),
            style="My.TCombobox",
            state="readonly",
        ).pack(fill="x", pady=(4, 14))

        ttk.Label(form, text=self._("theme_label")).pack(anchor="w")
        self.theme_by_label = {
            self._(translation_key): code for code, translation_key in self.THEME_OPTIONS
        }
        self.label_by_theme = {code: label for label, code in self.theme_by_label.items()}
        self.theme_value = StringVar(value=self.label_by_theme[self.settings.get("theme")])
        ttk.Combobox(
            form,
            textvariable=self.theme_value,
            values=tuple(self.theme_by_label),
            style="My.TCombobox",
            state="readonly",
        ).pack(fill="x", pady=(4, 14))

        ttk.Label(form, text=self._("server_url")).pack(anchor="w")
        self.server_url_value = StringVar(value=self.settings.get("server_url"))
        ttk.Entry(form, textvariable=self.server_url_value).pack(fill="x", pady=(4, 14))

        self.input_device_by_label = dict(available_audio_devices("input"))
        self.output_device_by_label = dict(available_audio_devices("output"))
        self.input_label_by_device = {device: label for label, device in self.input_device_by_label.items()}
        self.output_label_by_device = {device: label for label, device in self.output_device_by_label.items()}

        ttk.Label(form, text=self._("audio_input_label")).pack(anchor="w")
        self.input_device_value = StringVar(value=self.input_label_by_device.get(
            self.settings.get("audio_input_device"), self.input_label_by_device[None]
        ))
        ttk.Combobox(form, textvariable=self.input_device_value,
                     values=tuple(self.input_device_by_label), state="readonly",
                     style="My.TCombobox").pack(fill="x", pady=(4, 14))

        ttk.Label(form, text=self._("audio_output_label")).pack(anchor="w")
        self.output_device_value = StringVar(value=self.output_label_by_device.get(
            self.settings.get("audio_output_device"), self.output_label_by_device[None]
        ))
        ttk.Combobox(form, textvariable=self.output_device_value,
                     values=tuple(self.output_device_by_label), state="readonly",
                     style="My.TCombobox").pack(fill="x", pady=(4, 14))

        actions = ttk.Frame(form)
        actions.pack(fill="x")
        ttk.Button(actions, text=self._("cancel_button"), command=self.close).pack(side="right")
        ttk.Button(actions, text=self._("settings_apply_button"), command=self.save).pack(
            side="right", padx=(0, 8)
        )
        self.status = ttk.Label(form, text="", wraplength=300)
        self.status.pack(anchor="w", pady=(14, 0))

    def _(self, key, **values):
        return self.text[key].format(**values)

    def save(self):
        language_code = self.language_by_label[self.language_value.get()]
        theme_code = self.theme_by_label[self.theme_value.get()]
        server_url = self.server_url_value.get().strip()
        input_device = self.input_device_by_label[self.input_device_value.get()]
        output_device = self.output_device_by_label[self.output_device_value.get()]
        parsed_url = urlparse(server_url)
        if parsed_url.scheme not in {"ws", "wss"} or not parsed_url.netloc:
            self.status.configure(text=self._("server_url_invalid"))
            return
        self.settings.update(
            language=language_code, theme=theme_code, server_url=server_url,
            audio_input_device=input_device, audio_output_device=output_device,
        )
        try:
            self.settings.save()
        except OSError:
            self.status.configure(text=self._("settings_save_error_status"))
            return
        if self.on_saved is not None:
            self.on_saved(self.settings.data)
        self.status.configure(text=Language.load_language(language_code)["settings_saved_status"])

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.window.destroy()
        if self.on_closed is not None:
            self.on_closed()
