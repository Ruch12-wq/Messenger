import sys
from pathlib import Path
from tkinter import BooleanVar, TclError, Tk, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from frontend.Connection.login_and_register.login import UserLogin
from frontend.Connection.server_client import MessengerServerClient
from frontend.interface.background import run_background
from frontend.interface.colors import brand, theme
from frontend.interface.register_interface import RegisterInterface
from frontend.translation.languages import Language
from invitation import parse_code


class LoginInterface:
    def __init__(self, internet_dir=None):
        self.internet_dir = internet_dir
        self.host = None
        self.host_code = None
        self.root = Tk()
        theme(self.root)
        self.root.minsize(480, 0)
        self.root.resizable(False, False)
        self.code = "ukr"
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        form = ttk.Frame(self.root, padding=(32, 16 if internet_dir else 28))
        form.pack(fill="both", expand=True, padx=18, pady=18)
        brand(form)
        self.language = ttk.Button(form, command=self.toggle_language)
        self.language.place(relx=1, y=2, anchor="ne")
        self.heading = ttk.Label(form, style="Heading.TLabel")
        self.heading.pack(anchor="w", pady=(0, 14))
        self.labels = {}
        order = (
            ("connection", "username", "password")
            if internet_dir
            else ("username", "password", "connection")
        )
        for name in order:
            label = ttk.Label(form)
            label.pack(anchor="w")
            self.labels[name] = label
            entry = ttk.Entry(form, width=40, show="•" if name == "password" else "")
            entry.pack(fill="x", pady=(4, 10))
            if name == "username":
                self.username_entry = entry
            elif name == "password":
                self.password_entry = entry
                self.visible = BooleanVar(self.root)
                self.show = ttk.Checkbutton(
                    form,
                    variable=self.visible,
                    command=lambda: self.password_entry.configure(
                        show="" if self.visible.get() else "•"
                    ),
                )
                self.show.pack(anchor="w", pady=(0, 12))
            else:
                self.server_entry = entry
                if internet_dir:
                    entry.configure(show="•")
                    buttons = ttk.Frame(form)
                    buttons.pack(fill="x", pady=(0, 6))
                    self.host_button = ttk.Button(buttons, command=self.start_host)
                    self.host_button.pack(side="left", expand=True, fill="x", padx=(0, 4))
                    self.paste_button = ttk.Button(buttons, command=self.paste_code)
                    self.paste_button.pack(side="right", expand=True, fill="x", padx=(4, 0))
                    self.hint = ttk.Label(form, style="Muted.TLabel", wraplength=370)
                    self.hint.pack(anchor="w", pady=(0, 10))
                else:
                    entry.insert(0, MessengerServerClient().url)

        actions = ttk.Frame(form)
        actions.pack(fill="x")
        actions.columnconfigure(0, weight=1, uniform="login-actions")
        actions.columnconfigure(1, weight=1, uniform="login-actions")

        self.login_button = ttk.Button(actions, style="Primary.TButton", command=self.log_in)
        self.login_button.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.register_button = ttk.Button(
            actions,
            text="Register",
            command=self.open_register_window,
        )
        self.register_button.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        self.busy = False
        self.status = ttk.Label(form, style="Muted.TLabel", wraplength=370)
        self.status.pack(pady=(12, 0))
        self.translate()
        self.root.bind("<Return>", lambda _: self.log_in())
        (self.server_entry if internet_dir else self.username_entry).focus_set()
        self.login = None
        self.register_window = None

    def close(self):
        if self.host:
            self.host.close()
        self.root.destroy()

    def paste_code(self):
        if self.host_code:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.host_code)
            self.status.configure(text=self.text["invite_copied"])
            return
        try:
            code = self.root.clipboard_get().strip()
            parse_code(code)
        except (ValueError, TclError):
            self.status.configure(text=self.text["invalid_code"])
            return
        self.server_entry.delete(0, "end")
        self.server_entry.insert(0, code)
        self.username_entry.focus_set()
        self.status.configure(text="")

    def start_host(self):
        if self.busy:
            return
        if self.host:
            self.stop_host()
            return
        if not messagebox.askokcancel("Telegraph", self.text["host_confirm"], parent=self.root):
            return
        from backend.internet import InternetHost

        self.host = InternetHost(self.internet_dir)
        self.set_busy(True)
        self.status.configure(text=self.text["host_starting"])
        run_background(self.root, self.host.start, self.host_started)

    def stop_host(self):
        self.host.close()
        self.host = self.host_code = None
        self.server_entry.configure(state="normal")
        self.server_entry.delete(0, "end")
        self.translate()

    def host_started(self, code, error):
        if error:
            stage = self.host.stage
            self.stop_host()
            self.set_busy(False)
            self.status.configure(text=self.text["host_failed"] + " (" + stage + ")")
            return
        self.host_code = code
        self.server_entry.configure(state="normal")
        self.server_entry.delete(0, "end")
        self.server_entry.insert(0, code)
        self.set_busy(False)
        self.translate()
        self.username_entry.focus_set()
        self.root.after(2000, self.watch_host, self.host)

    def watch_host(self, host):
        if self.host is not host:
            return
        if host.stopped.is_set():
            self.stop_host()
            self.status.configure(text=self.text["host_failed"])
        else:
            self.root.after(2000, self.watch_host, host)

    def set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        for button in (self.login_button, self.register_button, self.language):
            button.configure(state=state)
        if self.internet_dir:
            self.host_button.configure(state=state)
            self.paste_button.configure(state=state)
            self.server_entry.configure(state="disabled" if busy or self.host_code else "normal")

    def valid_connection(self):
        if not self.internet_dir:
            return True
        try:
            _, room_id, _ = parse_code(self.server_entry.get().strip())
        except ValueError:
            self.status.configure(text=self.text["invalid_code"])
            return False
        from frontend.Connection.login_and_register.key_generator import GenerateKey
        from frontend.interface.settings import UserSettings

        # Each host has its own accounts. A reused username must not replace
        # keys belonging to the local app or another invitation.
        folder = self.internet_dir / room_id.hex()
        GenerateKey.KEY_DIRECTORY = folder / "keys"
        UserSettings.DIRECTORY = folder / "settings"
        return True

    def toggle_language(self):
        self.code = "eng" if self.code == "ukr" else "ukr"
        self.translate()

    def translate(self):
        self.text = Language.load_language(self.code)
        self.root.title("Telegraph · " + self.text["login_window_title"])
        self.language.configure(text="EN" if self.code == "ukr" else "UA")
        self.heading.configure(text=self.text["login_heading"])
        self.show.configure(text=self.text["show"])
        for name, label in self.labels.items():
            label.configure(text=self.text[name + "_label"])
        self.login_button.configure(text=self.text["login_button"])
        self.register_button.configure(text=self.text["register_button"])
        if self.internet_dir:
            self.root.title("Telegraph · Internet")
            self.heading.configure(text=self.text["internet_heading"])
            self.labels["connection"].configure(text=self.text["invite_label"])
            self.host_button.configure(text=self.text["end_host" if self.host_code else "start_host"])
            self.paste_button.configure(
                text=self.text["copy_invite" if self.host_code else "paste_invite"]
            )
            self.hint.configure(text=self.text["host_ready" if self.host_code else "internet_hint"])
        self.status.configure(text="")

    def open_register_window(self):
        if self.busy or not self.valid_connection():
            return
        if self.register_window is not None and self.register_window.window.winfo_exists():
            self.register_window.window.lift()
            self.register_window.window.focus_set()
            return
        self.register_window = RegisterInterface(
            self.root, self._registration_finished, self.server_entry.get().strip(), self.code
        )

    def _registration_finished(self, message):
        self.status.configure(text=message)
        self.register_window = None

    def log_in(self):
        if self.busy or not self.valid_connection():
            return
        username = self.username_entry.get().strip()
        password = self.password_entry.get()
        if not username or not password:
            self.status.configure(text=self.text["login_missing_credentials"])
            return
        self.set_busy(True)
        self.status.configure(text=self.text["connecting_status"])
        # A fresh connection also allows retrying after the server was restarted.
        if self.login is not None:
            self.login.server_client.close()
        self.login = UserLogin(MessengerServerClient(self.server_entry.get().strip()))
        run_background(
            self.root, lambda: self.login.login_user(username, password), self._login_finished
        )

    def _login_finished(self, usercheck, error):
        self.set_busy(False)
        if error is not None:
            self.login.server_client.close()
            self.status.configure(text=str(error))
            return

        if usercheck[1]:
            self.status.configure(text="")
            self.password_entry.delete(0, "end")
            self.visible.set(False)
            self.password_entry.configure(show="•")
            from frontend.interface.interface import MessengerInterface

            MessengerInterface(self.root, self.login, self.code)
        else:
            self.status.configure(text=usercheck[0])


if __name__ == "__main__":
    app = LoginInterface()
    app.root.mainloop()
