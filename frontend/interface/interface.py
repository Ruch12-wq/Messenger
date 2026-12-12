"""Main conversation window with Telegram-style contacts on the right."""
import os
import re
import time
import ctypes
from io import BytesIO
from queue import Empty
from tkinter import END, Text, Toplevel, filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageTk, UnidentifiedImageError

from frontend.Connection.message_comm.worker import MessageWorker
from frontend.Connection.message_comm.image_payload import load_image
from frontend.Connection.message_comm.audio_player import CANCELLED, play_audio
from frontend.Connection.message_comm.audio_recorder import AudioRecorder
from frontend.interface.colors import Colors
from frontend.interface.settings import UserSettings
from frontend.translation.languages import Language


def set_dark_title_bar(window, enabled):
    """Match the native Windows title bar to the selected application theme."""
    if os.name != "nt":
        return
    try:
        value = ctypes.c_int(1 if enabled else 0)
        hwnd = window.winfo_id()
        # Windows 10 build variants use either 20 or 19 for this attribute.
        for attribute in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
        # Windows 11 supports explicit caption/text colours.  This produces a
        # black VS Code-style title bar; older builds simply keep the dark
        # title-bar setting above.
        colour = ctypes.c_uint(0x000000 if enabled else 0xFFFFFFFF)
        text_colour = ctypes.c_uint(0x00FFFFFF if enabled else 0xFFFFFFFF)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 35, ctypes.byref(colour), ctypes.sizeof(colour)
        )
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 36, ctypes.byref(text_colour), ctypes.sizeof(text_colour)
        )
    except (AttributeError, OSError):
        pass


class MessengerInterface:
    def __init__(self, login_root, login):
        self.login_root, self.login = login_root, login
        self.settings_store = UserSettings(login)
        self.text = Language.load_language(self.settings_store.get("language"))
        self.rows, self.read_requested, self.history_images = {}, set(), []
        self.history_audio_buttons = []
        self.contacts = set(self.settings_store.get("contacts", []))
        self.selected_contact, self.sending = None, False
        self.audio_playbacks = []
        self.recorder = AudioRecorder()
        self.setting_window = None
        self.window = Toplevel(login_root)
        self.window.geometry("780x520"); self.window.minsize(580, 380)
        self.window.protocol("WM_DELETE_WINDOW", self.close); self.login_root.withdraw()
        outer = ttk.Frame(self.window, padding=16); outer.pack(expand=True, fill="both")
        chat = ttk.Frame(outer); chat.pack(side="left", expand=True, fill="both", padx=(0, 16))
        header = ttk.Frame(chat); header.pack(fill="x")
        self.conversation_label = ttk.Label(header, font=("Arial", 12, "bold")); self.conversation_label.pack(side="left")
        self.recipient_entry = ttk.Entry(header, width=24); self.recipient_entry.pack(side="right")
        self.recipient_entry.bind("<Return>", self._select_from_entry)
        self.delete_chat_button = ttk.Button(header, command=self.delete_chat); self.delete_chat_button.pack(side="right", padx=(0, 8))
        tools = ttk.Frame(chat); tools.pack(fill="x", pady=(8, 0))
        self.export_button = ttk.Button(tools, command=self.export_key); self.export_button.pack(side="left")
        self.import_button = ttk.Button(tools, command=self.import_key); self.import_button.pack(side="left", padx=8)
        self.history = Text(chat, height=18, state="disabled", wrap="word"); self.history.pack(expand=True, fill="both", pady=12)
        composer = ttk.Frame(chat); composer.pack(fill="x")
        self.message_entry = ttk.Entry(composer); self.message_entry.pack(side="left", expand=True, fill="x")
        self.message_entry.bind("<Return>", self.send)
        self.image_button = ttk.Button(composer, text="Image", command=self.send_image); self.image_button.pack(side="left", padx=(8, 0))
        self.audio_button = ttk.Button(composer, text="Record", command=self.record_audio); self.audio_button.pack(side="left", padx=(8, 0))
        self.send_button = ttk.Button(composer, command=self.send); self.send_button.pack(side="left", padx=(8, 0))
        self.status = ttk.Label(chat, text=""); self.status.pack(anchor="w", pady=(8, 0))
        sidebar = ttk.Frame(outer, width=190); sidebar.pack(side="right", fill="y"); sidebar.pack_propagate(False)
        self.add_contact_button = ttk.Button(sidebar, command=self.add_contact); self.add_contact_button.pack(fill="x", pady=(0, 8))
        self.contacts_frame = ttk.Frame(sidebar); self.contacts_frame.pack(expand=True, fill="both")
        self.setting_button = ttk.Button(sidebar, command=self.settings); self.setting_button.pack(fill="x", pady=(8, 4))
        self.logged_in_label = ttk.Label(sidebar, anchor="center"); self.logged_in_label.pack(fill="x", side="bottom")
        self.worker = MessageWorker(login); self.apply_settings(self.settings_store.data)
        if login.private_key is None: self.status.configure(text=self._("private_key_unavailable"))
        self.message_entry.focus_set(); self.poll_messages()

    def _(self, key, **values): return self.text[key].format(**values)

    def apply_settings(self, settings):
        self.settings_store.data.update(settings); self.text = Language.load_language(self.settings_store.get("language"))
        self.recorder.input_device = self.settings_store.get("audio_input_device")
        self.apply_theme(self.settings_store.get("theme"))
        server_url = self.settings_store.get("server_url")
        if server_url:
            os.environ["MESSENGER_SERVER_URL"] = server_url
            if hasattr(self, "worker"): self.worker.set_server_url(server_url)
        self.window.title(self._("messenger_window_title", username=self.login.username))
        self.logged_in_label.configure(text=self._("your_username", username=self.login.username))
        self.conversation_label.configure(text=self._("select_contact"))
        self.add_contact_button.configure(text=self._("add_contact_button")); self.export_button.configure(text=self._("export_key_button"))
        self.import_button.configure(text=self._("import_key_button")); self.send_button.configure(text=self._("send_button"))
        self.delete_chat_button.configure(text=self._("delete_chat_button"))
        self.setting_button.configure(text=self._("settings_heading")); self.render_contacts()

    def apply_theme(self, theme):
        """Apply a consistent palette to ttk controls and the message Text box."""
        palette = Colors.Dark if theme == "dark" else Colors.Light
        background, foreground = palette["BACKGROUND"], palette["TEXT"]
        accent = palette["BUTTON"]
        combobox_foreground = "black" if theme == "light" else foreground
        style = ttk.Style(self.window)
        # ``clam`` honours colour options on Windows more consistently than
        # the native theme, while retaining standard Tk behaviour.
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure(".", background=background, foreground=foreground)
        style.configure("TFrame", background=background)
        style.configure(
            "My.TCombobox",
            fieldbackground=background,
            background=background,
            foreground=combobox_foreground,
            arrowcolor=combobox_foreground,
            bordercolor=foreground,
        )
        style.configure("TButton", background=accent, foreground=foreground, padding=6)
        style.map(
            "My.TCombobox",
        fieldbackground=[
            ("readonly", background),
            ("disabled", background),
        ],
        foreground=[
            ("readonly", combobox_foreground),
            ("disabled", combobox_foreground),
        ],
        background=[("active", palette["BUTTON_HOVER"])],
        selectbackground=[("readonly", background)],
        selectforeground=[
            ("readonly", combobox_foreground),
            ("disabled", combobox_foreground),
        ],
        )
        style.configure("TEntry", fieldbackground=background, foreground=foreground, insertcolor=foreground)
        style.configure("TCombobox", fieldbackground=background, background=background, foreground=foreground)
        self.window.configure(background=background)
        self.history.configure(background=background, foreground=foreground, insertbackground=foreground)
        set_dark_title_bar(self.window, theme == "dark")
        if self.setting_window is not None:
            try:
                self.setting_window.window.configure(background=background)
                set_dark_title_bar(self.setting_window.window, theme == "dark")
            except Exception:
                pass

    def _save_contacts(self):
        self.settings_store.update(contacts=sorted(self.contacts))
        try: self.settings_store.save()
        except OSError: self.status.configure(text=self._("settings_save_error_status"))

    def add_contact(self):
        name = simpledialog.askstring(self._("add_contact_title"), self._("add_contact_prompt"), parent=self.window)
        if name is None: return
        name = name.strip().lower()
        if not re.fullmatch(r"[a-z0-9_]{3,20}", name) or name == self.login.username:
            self.status.configure(text=self._("invalid_contact")); return
        self.contacts.add(name); self._save_contacts(); self.select_contact(name)

    def select_contact(self, name):
        self.selected_contact = name; self.recipient_entry.delete(0, END); self.recipient_entry.insert(0, name)
        self.conversation_label.configure(text=name); self.render_contacts(); self.render_history(); self.message_entry.focus_set()

    def _select_from_entry(self, _event=None):
        name = self.recipient_entry.get().strip().lower()
        if name: self.contacts.add(name); self._save_contacts(); self.select_contact(name)
        return "break"

    def delete_chat(self):
        """Confirm and permanently erase the selected conversation's records."""
        peer = self.selected_contact
        if not peer:
            self.status.configure(text=self._("delete_chat_select_contact"))
            return
        if not messagebox.askyesno(
            self._("delete_chat_title"),
            self._("delete_chat_confirmation", peer=peer),
            icon="warning", parent=self.window,
        ):
            return
        self.delete_chat_button.configure(state="disabled")
        self.status.configure(text=self._("delete_chat_deleting"))
        self.worker.delete_conversation(peer)

    def render_contacts(self):
        for child in self.contacts_frame.winfo_children(): child.destroy()
        for name in sorted(self.contacts):
            ttk.Button(self.contacts_frame, text=(f"• {name}" if name == self.selected_contact else name), command=lambda n=name: self.select_contact(n)).pack(fill="x", pady=1)

    def send(self, _event=None):
        recipient = self.selected_contact or self.recipient_entry.get().strip().lower(); message = self.message_entry.get().strip()
        if not recipient or not message: self.status.configure(text=self._("recipient_and_message_required")); return "break"
        if self.login.private_key is None: self.status.configure(text=self._("device_private_key_unavailable")); return "break"
        if self.sending: return "break"
        self.contacts.add(recipient); self._save_contacts()
        if self.selected_contact != recipient: self.select_contact(recipient)
        self.sending = True; self.send_button.configure(state="disabled"); self.status.configure(text=self._("sending_status"))
        message_id = self.worker.send(recipient, message)
        self.rows[message_id] = dict(id=message_id, peer=recipient, text=message, outgoing=True, time=time.time(), status=self._("message_sending_status"))
        self.render_history(); return "break"

    def send_image(self):
        recipient = self.selected_contact or self.recipient_entry.get().strip().lower()
        if not recipient:
            self.status.configure(text="Choose a recipient before sending an image.")
            return
        if self.login.private_key is None:
            self.status.configure(text=self._("device_private_key_unavailable"))
            return
        if self.sending:
            return
        image_path = filedialog.askopenfilename(
            parent=self.window, title="Send image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tif *.tiff"), ("All files", "*.*")],
        )
        if not image_path:
            return
        try:
            image_bytes, image_name = load_image(image_path)
        except ValueError as exc:
            self.status.configure(text=str(exc))
            return
        self.contacts.add(recipient); self._save_contacts()
        if self.selected_contact != recipient:
            self.select_contact(recipient)
        self.sending = True
        self.send_button.configure(state="disabled"); self.image_button.configure(state="disabled")
        self.status.configure(text="Sending image…")
        message_id = self.worker.send_image(recipient, image_path)
        self.rows[message_id] = dict(
            id=message_id, peer=recipient, text=f"[Image: {image_name}]", image_bytes=image_bytes,
            image_name=image_name, outgoing=True, time=time.time(), status=self._("message_sending_status"),
        )
        self.render_history()

    def record_audio(self):
        """Start recording, or finish the current voice clip and send it."""
        if self.recorder.recording:
            try:
                audio_bytes = self.recorder.stop()
            except ValueError as exc:
                self.audio_button.configure(text="Record")
                self.status.configure(text=str(exc))
                return
            self.audio_button.configure(text="Record")
            self._send_audio(audio_bytes)
            return
        recipient = self.selected_contact or self.recipient_entry.get().strip().lower()
        if not recipient:
            self.status.configure(text="Choose a recipient before recording a voice message.")
            return
        if self.login.private_key is None:
            self.status.configure(text=self._("device_private_key_unavailable"))
            return
        if self.sending:
            return
        self.recorder.start()
        self.audio_button.configure(text="Stop")
        self.status.configure(text="Recording voice message… press Stop to send.")

    def _send_audio(self, audio_bytes):
        recipient = self.selected_contact or self.recipient_entry.get().strip().lower()
        if not recipient:
            return
        self.contacts.add(recipient); self._save_contacts()
        if self.selected_contact != recipient:
            self.select_contact(recipient)
        self.sending = True
        self.send_button.configure(state="disabled")
        self.image_button.configure(state="disabled")
        self.audio_button.configure(state="disabled")
        self.status.configure(text="Sending voice message…")
        message_id = self.worker.send_audio(recipient, audio_bytes)
        self.rows[message_id] = dict(
            id=message_id, peer=recipient, text="[Voice message]", audio_bytes=audio_bytes,
            outgoing=True, time=time.time(), status=self._("message_sending_status"),
        )
        self.render_history()

    def poll_messages(self):
        self._poll_audio_playback()
        dirty = False
        while True:
            try: event = self.worker.events.get_nowait()
            except Empty: break
            if event[0] == "sent":
                _, message_id, _, message, result = event; self.sending = False; self.send_button.configure(state="normal"); self.image_button.configure(state="normal"); self.audio_button.configure(state="normal")
                if message_id in self.rows: self.rows[message_id]["status"] = self._("message_sent_status") if result[1] else self._("message_send_error_status")
                if result[1] and self.message_entry.get().strip() == message: self.message_entry.delete(0, END)
                self.status.configure(text=result[0]); dirty = True
            elif event[0] == "message":
                row = event[1]; self.rows[row["id"]] = row; self.contacts.add(row["peer"]); dirty = True
            elif event[0] == "contact":
                self.contacts.add(event[1]); dirty = True
            elif event[0] == "conversation_deleted":
                _, peer, _deleted = event
                self.rows = {message_id: row for message_id, row in self.rows.items()
                             if row["peer"] != peer}
                self.contacts.discard(peer)
                if self.selected_contact == peer:
                    self.selected_contact = None
                    self.recipient_entry.delete(0, END)
                    self.conversation_label.configure(text=self._("select_contact"))
                self.delete_chat_button.configure(state="normal")
                self.status.configure(text=self._("delete_chat_success"))
                dirty = True
            elif event[0] == "conversation_delete_failed":
                self.delete_chat_button.configure(state="normal")
                self.status.configure(text=event[1])
            elif event[0] == "notice": self.status.configure(text=event[1])
            elif event[0] == "received":
                result = event[1]; self.status.configure(text=result[0])
            else:
                self.sending = False; self.send_button.configure(state="disabled"); self.image_button.configure(state="disabled"); self.audio_button.configure(state="disabled"); self.delete_chat_button.configure(state="normal"); self.status.configure(text=event[1])
        if dirty: self._save_contacts(); self.render_contacts(); self.render_history()
        self.poll_id = self.window.after(50, self.poll_messages)

    def render_history(self):
        position = self.history.yview(); self.history.configure(state="normal")
        for button in self.history_audio_buttons:
            try:
                button.destroy()
            except Exception:
                pass
        self.history_audio_buttons = []
        self.history.delete("1.0", END); self.history_images = []
        if self.selected_contact:
            for row in sorted((r for r in self.rows.values() if r["peer"] == self.selected_contact), key=lambda r: (r["time"], r["id"])):
                who = self._("outgoing_message_prefix", peer=row["peer"]) if row["outgoing"] else row["peer"]
                stamp = time.strftime("%d.%m %H:%M", time.localtime(row["time"])); status = f" [{row['status']}]" if row["outgoing"] else ""
                self.history.insert(END, f"{stamp} {who}: {row['text']}{status}\n")
                if row.get("image_bytes"):
                    photo = self._history_image(row["image_bytes"])
                    if photo is not None:
                        self.history.image_create(END, image=photo)
                        self.history.insert(END, "\n")
                if row.get("audio_bytes"):
                    # An actual widget is more reliable than a Text tag: Text
                    # tags do not consistently receive mouse events while the
                    # history control is disabled on all Tk builds.
                    button = ttk.Button(
                        self.history, text="▶ Play voice message",
                        command=lambda data=row["audio_bytes"]: self._play_audio(data),
                    )
                    self.history_audio_buttons.append(button)
                    self.history.window_create(END, window=button)
                    self.history.insert(END, "\n")
        self.history.configure(state="disabled")
        if position[1] >= .99: self.history.see(END)
        else: self.history.yview_moveto(position[0])

    def _history_image(self, image_bytes):
        """Create a bounded Pillow preview and retain Tk's image reference."""
        try:
            with Image.open(BytesIO(image_bytes)) as image:
                preview = image.copy()
            preview.thumbnail((360, 260), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(preview)
            self.history_images.append(photo)
            return photo
        except (OSError, UnidentifiedImageError):
            return None

    def _play_audio(self, audio_bytes):
        self.audio_playbacks.append(play_audio(
            audio_bytes, self.settings_store.get("audio_output_device")
        ))
        self.status.configure(text="Playing voice message…")

    def _poll_audio_playback(self):
        """Surface background playback failures safely on Tk's UI thread."""
        active = []
        for results in self.audio_playbacks:
            try:
                error = results.get_nowait()
            except Empty:
                active.append(results)
                continue
            if error is not CANCELLED:
                self.status.configure(text=error or "Voice message finished.")
        self.audio_playbacks = active

    def export_key(self):
        if self.login.private_key is None: self.status.configure(text=self._("export_key_private_key_required")); return
        destination = filedialog.asksaveasfilename(parent=self.window, defaultextension=".mkey", filetypes=[(self._("encrypted_key_filetype"), "*.mkey")])
        if not destination: return
        password = simpledialog.askstring(self._("export_key_dialog_title"), self._("transfer_password_prompt"), show="*", parent=self.window)
        confirm = simpledialog.askstring(self._("export_key_dialog_title"), self._("transfer_password_confirmation_prompt"), show="*", parent=self.window)
        if not password or password != confirm or len(password) < 6: self.status.configure(text=self._("transfer_password_invalid")); return
        self.worker.commands.put(("export", destination, password))

    def import_key(self):
        source = filedialog.askopenfilename(parent=self.window, filetypes=[(self._("encrypted_key_filetype"), "*.mkey")])
        if not source: return
        password = simpledialog.askstring(self._("import_key_dialog_title"), self._("import_transfer_password_prompt"), show="*", parent=self.window)
        account = simpledialog.askstring(self._("import_key_dialog_title"), self._("account_password_prompt"), show="*", parent=self.window)
        if password and account: self.worker.commands.put(("import", source, password, account))

    def settings(self):
        from frontend.interface.settings import SettingInterface
        if self.setting_window is not None:
            try:
                if self.setting_window.window.winfo_exists():
                    self.setting_window.window.lift()
                    self.setting_window.window.focus_set()
                    return
            except Exception:
                # A window can be destroyed outside its WM_DELETE handler.
                pass
        self.setting_window = SettingInterface(
            self.window, self.login, self.apply_settings,
            on_closed=self._settings_closed,
        )
        self.apply_theme(self.settings_store.get("theme"))

    def _settings_closed(self):
        self.setting_window = None

    def close(self):
        if self.recorder.recording:
            try: self.recorder.stop()
            except ValueError: pass
        self.window.after_cancel(self.poll_id); self.worker.close(); self.window.destroy(); self.login_root.deiconify()
