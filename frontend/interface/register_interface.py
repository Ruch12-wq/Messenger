"""Registration dialog for the desktop client."""

import re
from tkinter import Toplevel, ttk

from frontend.Connection.login_and_register.register import UserLoginRegister
from frontend.Connection.server_client import MessengerServerClient
from frontend.interface.background import run_background
from frontend.interface.colors import brand
from frontend.translation.languages import Language


class RegisterInterface:
    def __init__(self, parent, on_finished=None, server_url=None, code="eng"):
        self.text = Language.load_language(code)
        self.server_url = server_url
        self.busy = False
        self.on_finished = on_finished
        self.window = Toplevel(parent)
        self.window.title(self.text["register_window_title"])
        self.window.minsize(460, 0)
        self.window.resizable(False, False)
        self.window.transient(parent)
        self.window.protocol("WM_DELETE_WINDOW", self.close)

        form = ttk.Frame(self.window, padding=32)
        form.pack(expand=True, fill="both")

        brand(form)
        ttk.Label(form, text=self.text["register_heading"], style="Heading.TLabel").pack(pady=(0, 20))
        ttk.Label(form, text=self.text["username_label"]).pack(anchor="w")
        self.username_entry = ttk.Entry(form, width=38)
        self.username_entry.pack(fill="x", pady=(4, 2))
        ttk.Label(form, text=self.text["name_hint"], style="Muted.TLabel").pack(anchor="w", pady=(0, 10))

        ttk.Label(form, text=self.text["password_minimum_label"]).pack(anchor="w")
        self.password_entry = ttk.Entry(form, width=38, show="*")
        self.password_entry.pack(fill="x", pady=(4, 12))

        ttk.Label(form, text=self.text["confirm_password_label"]).pack(anchor="w")
        self.confirm_password_entry = ttk.Entry(form, width=38, show="*")
        self.confirm_password_entry.pack(fill="x", pady=(4, 18))

        self.register_button = ttk.Button(
            form, style="Primary.TButton", text=self.text["register_button"], command=self.register
        )
        self.register_button.pack(fill="x")
        self.status = ttk.Label(form, text="", wraplength=340)
        self.status.pack(pady=(12, 0))
        self.registration = None
        self.window.grab_set()
        self.window.bind("<Return>", lambda _: self.register())
        self.window.bind("<Escape>", lambda _: self.close())
        self.username_entry.focus_set()

    def close(self):
        if self.busy:
            return
        if self.registration is not None:
            self.registration.server_client.close()
        self.window.destroy()
        if self.on_finished is not None:
            self.on_finished("")

    def register(self):
        if self.busy:
            return
        username = self.username_entry.get().strip()
        password = self.password_entry.get()
        confirmation = self.confirm_password_entry.get()
        if not username or not password:
            self.status.configure(text=self.text["register_missing_credentials"])
            return
        if not re.fullmatch(r"[a-z0-9_]{3,20}", username.lower()):
            self.status.configure(text=self.text["name_hint"])
            return
        if not 16 <= len(password) <= 256:
            self.status.configure(text=self.text["password_too_short"])
            return
        if password != confirmation:
            self.status.configure(text=self.text["passwords_do_not_match"])
            return

        if self.registration is None:
            self.registration = UserLoginRegister(MessengerServerClient(self.server_url))
        self.busy = True
        self.register_button.configure(state="disabled")
        self.status.configure(text=self.text["registering_status"])
        run_background(
            self.window,
            lambda: self.registration.register_user(username, password),
            self._registration_finished,
        )

    def _registration_finished(self, result, error):
        self.busy = False
        self.register_button.configure(state="normal")
        if error is not None:
            self.registration.server_client.close()
            self.status.configure(text=str(error))
            return

        if result[1]:
            self.registration.server_client.close()
            self.registration = None
            self.window.destroy()
            if self.on_finished is not None:
                self.on_finished(self.text["registration_success_suffix"].strip())
        else:
            self.status.configure(text=result[0])
