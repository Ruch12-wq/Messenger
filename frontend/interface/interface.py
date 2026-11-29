"""The main messenger window shown after a successful login."""
import os
import time
from queue import Empty
from tkinter import END, Text, Toplevel
from tkinter import filedialog, simpledialog, ttk

from frontend.Connection.message_comm.worker import MessageWorker
from frontend.interface.settings import UserSettings
from frontend.translation.languages import Language


class MessengerInterface:
    def __init__(self, login_root, login):
        self.login_root = login_root
        self.login = login
        self.settings_store = UserSettings(login.username)
        self.text = Language.load_language(self.settings_store.get("language"))
        self.window = Toplevel(login_root)
        self.window.geometry("680x500")
        self.window.minsize(500, 360)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.login_root.withdraw()

        outer = ttk.Frame(self.window, padding=16)
        outer.pack(expand=True, fill="both")

        # Keep the navigation area separate from the active conversation so
        # contacts can be added to it without changing the chat layout.
        sidebar = ttk.Frame(outer, width=220)
        sidebar.pack(side="left", fill="y", padx=(0, 16))
        sidebar.pack_propagate(False)

        self.contacts_frame = ttk.Frame(sidebar)
        self.contacts_frame.pack(expand=True, fill="both")

        chat_frame = ttk.Frame(outer)
        chat_frame.pack(side="left", expand=True, fill="both")

        header = ttk.Frame(chat_frame)
        header.pack(fill="x")
        self.logged_in_label = ttk.Label(header, font=("Arial", 12, "bold"))
        self.logged_in_label.pack(side="left")
        self.recipient_label = ttk.Label(header)
        self.recipient_label.pack(side="left", padx=(24, 4))
        self.recipient_entry = ttk.Entry(header, width=24)
        self.recipient_entry.pack(side="left")

        tools = ttk.Frame(chat_frame)
        tools.pack(fill="x", pady=(8, 0))
        self.export_button = ttk.Button(tools, command=self.export_key)
        self.export_button.pack(side="left")
        self.import_button = ttk.Button(tools, command=self.import_key)
        self.import_button.pack(side="left", padx=8)

        self.rows = {}
        self.read_requested = set()

        self.history = Text(chat_frame, height=18, state="disabled", wrap="word")
        self.history.pack(expand=True, fill="both", pady=12)

        composer = ttk.Frame(chat_frame)
        composer.pack(fill="x")
        self.message_entry = ttk.Entry(composer)
        self.message_entry.pack(side="left", expand=True, fill="x")
        self.message_entry.bind("<Return>", self.send)
        self.send_button = ttk.Button(composer, command=self.send)
        self.send_button.pack(side="left", padx=(8, 0))
        self.status = ttk.Label(chat_frame, text="")
        self.status.pack(anchor="w", pady=(8, 0))

        self.setting_button = ttk.Button(sidebar, command=self.settings)
        self.setting_button.pack(fill="x", pady=(8, 0))

        self.sending = False
        self.worker = MessageWorker(login)
        self.apply_settings(self.settings_store.data)
        if login.private_key is None:
            self.status.configure(text=self._("private_key_unavailable"))
        self.message_entry.focus_set()
        self.poll_messages()

    def _(self, key, **values):
        return self.text[key].format(**values)

    def apply_settings(self, settings):
        """Apply settings that can take effect while the messenger is open."""
        self.settings_store.data.update(settings)
        self.text = Language.load_language(self.settings_store.get("language"))
        server_url = self.settings_store.get("server_url")
        if server_url:
            # Keep defaults for subsequently created clients in sync, and ask
            # the active worker to reconnect using the new address.
            os.environ["MESSENGER_SERVER_URL"] = server_url
            if hasattr(self, "worker"):
                self.worker.set_server_url(server_url)
        self.window.title(self._("messenger_window_title", username=self.login.username))
        self.logged_in_label.configure(text=self._("logged_in_as", username=self.login.username))
        self.recipient_label.configure(text=self._("recipient_label"))
        self.export_button.configure(text=self._("export_key_button"))
        self.import_button.configure(text=self._("import_key_button"))
        self.send_button.configure(text=self._("send_button"))
        self.setting_button.configure(text=self._("settings_heading"))

    def append(self, text):
        self.history.configure(state="normal")
        self.history.insert(END, text + "\n")
        self.history.see(END)
        self.history.configure(state="disabled")

    def send(self, _event=None):
        recipient = self.recipient_entry.get().strip()
        message = self.message_entry.get().strip()
        if not recipient or not message:
            self.status.configure(text=self._("recipient_and_message_required"))
            return "break"
        if self.login.private_key is None:
            self.status.configure(text=self._("device_private_key_unavailable"))
            return "break"
        if self.sending:
            return "break"
        self.sending = True
        self.send_button.configure(state="disabled")
        self.status.configure(text=self._("sending_status"))
        message_id = self.worker.send(recipient, message)
        self.rows[message_id] = dict(
            id=message_id, peer=recipient, text=message, outgoing=True,
            time=time.time(), status=self._("message_sending_status"),
        )
        self.render_history()
        return "break"

    def poll_messages(self):
        dirty = False
        while True:
            try:
                event = self.worker.events.get_nowait()
            except Empty:
                break
            if event[0] == "sent":
                _, message_id, _recipient, message, result = event
                self.sending = False
                self.send_button.configure(state="normal")
                self.rows[message_id]["status"] = (
                    self._("message_sent_status") if result[1]
                    else self._("message_send_error_status")
                )
                dirty = True
                if result[1] and self.message_entry.get().strip() == message:
                    self.message_entry.delete(0, END)
                self.status.configure(text=result[0])
            elif event[0] == "message":
                self.rows[event[1]["id"]] = event[1]
                dirty = True
            elif event[0] == "notice":
                self.status.configure(text=event[1])
            elif event[0] == "received":
                result = event[1]
                if result[-1]:
                    self.append(f"{result[0]}: {result[1]}")
                else:
                    self.status.configure(text=result[0])
            else:
                self.sending = False
                self.send_button.configure(state="disabled")
                self.status.configure(text=event[1])
        if dirty:
            self.render_history()
        if self.window.focus_displayof() is not None and self.window.state() == "normal":
            unread = [
                row["id"] for row in self.rows.values()
                if not row["outgoing"] and row["status"] != self._("message_read_status")
                and row["id"] not in self.read_requested
            ]
            if unread:
                self.read_requested.update(unread)
                self.worker.read(unread)
        self.poll_id = self.window.after(50, self.poll_messages)

    def render_history(self):
        position = self.history.yview()
        self.history.configure(state="normal")
        self.history.delete("1.0", END)
        for row in sorted(self.rows.values(), key=lambda item: (item["time"], item["id"])):
            who = self._("outgoing_message_prefix", peer=row["peer"]) if row["outgoing"] else row["peer"]
            stamp = time.strftime("%d.%m %H:%M", time.localtime(row["time"]))
            status = f" [{row['status']}]" if row["outgoing"] else ""
            self.history.insert(END, f"{stamp} {who}: {row['text']}{status}\n")
        self.history.configure(state="disabled")
        if position[1] >= 0.99:
            self.history.see(END)
        else:
            self.history.yview_moveto(position[0])

    def export_key(self):
        if self.login.private_key is None:
            self.status.configure(text=self._("export_key_private_key_required"))
            return
        destination = filedialog.asksaveasfilename(
            parent=self.window, defaultextension=".mkey",
            filetypes=[(self._("encrypted_key_filetype"), "*.mkey")],
        )
        if not destination:
            return
        password = simpledialog.askstring(
            self._("export_key_dialog_title"), self._("transfer_password_prompt"),
            show="*", parent=self.window,
        )
        if not password:
            return
        confirmation = simpledialog.askstring(
            self._("export_key_dialog_title"), self._("transfer_password_confirmation_prompt"),
            show="*", parent=self.window,
        )
        if password != confirmation or len(password) < 6:
            self.status.configure(text=self._("transfer_password_invalid"))
            return
        self.worker.commands.put(("export", destination, password))

    def import_key(self):
        source = filedialog.askopenfilename(
            parent=self.window, filetypes=[(self._("encrypted_key_filetype"), "*.mkey")]
        )
        if not source:
            return
        password = simpledialog.askstring(
            self._("import_key_dialog_title"), self._("import_transfer_password_prompt"),
            show="*", parent=self.window,
        )
        if not password:
            return
        account_password = simpledialog.askstring(
            self._("import_key_dialog_title"), self._("account_password_prompt"),
            show="*", parent=self.window,
        )
        if account_password:
            self.worker.commands.put(("import", source, password, account_password))

    def settings(self):
        from frontend.interface.settings import SettingInterface
        self.setting_window = SettingInterface(self.window, self.login, self.apply_settings)

    def close(self):
        self.window.after_cancel(self.poll_id)
        self.worker.close()
        self.window.destroy()
        self.login_root.deiconify()
