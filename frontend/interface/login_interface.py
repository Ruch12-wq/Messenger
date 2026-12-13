import sys
from pathlib import Path
from tkinter import BooleanVar, Tk, ttk

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from frontend.Connection.login_and_register.login import UserLogin
from frontend.Connection.server_client import MessengerServerClient
from frontend.interface.background import run_background
from frontend.interface.colors import brand, theme
from frontend.interface.register_interface import RegisterInterface
from frontend.translation.languages import Language


class LoginInterface:
    def __init__(self):
        self.root = Tk()
        theme(self.root)
        self.root.minsize(480, 0)
        self.root.resizable(False, False)
        self.code = "ukr"
        form = ttk.Frame(self.root, padding=(36, 28))
        form.pack(fill="both", expand=True, padx=18, pady=18)
        brand(form)
        self.language = ttk.Button(form, command=self.toggle_language)
        self.language.place(relx=1, y=2, anchor="ne")
        self.heading = ttk.Label(form, style="Heading.TLabel")
        self.heading.pack(anchor="w", pady=(0, 14))
        self.labels = {}
        for name in ("username", "password", "connection"):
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
        self.username_entry.focus_set()
        self.login = None
        self.register_window = None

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
        self.status.configure(text="")

    def open_register_window(self):
        if self.busy:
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
        if self.busy:
            return
        username = self.username_entry.get().strip()
        password = self.password_entry.get()
        if not username or not password:
            self.status.configure(text=self.text["login_missing_credentials"])
            return
        self.busy = True
        self.register_button.configure(state="disabled")
        self.login_button.configure(state="disabled")
        self.status.configure(text=self.text["connecting_status"])
        # A fresh connection also allows retrying after the server was restarted.
        if self.login is not None:
            self.login.server_client.close()
        self.login = UserLogin(MessengerServerClient(self.server_entry.get().strip()))
        run_background(
            self.root, lambda: self.login.login_user(username, password), self._login_finished
        )

    def _login_finished(self, usercheck, error):
        self.busy = False
        self.register_button.configure(state="normal")
        self.login_button.configure(state="normal")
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
