"""Main conversation window with searchable conversations."""

import ctypes
import os
import re
import time
from io import BytesIO
from queue import Empty
from tkinter import (
    END,
    StringVar,
    Text,
    Toplevel,
    filedialog,
    messagebox,
    simpledialog,
    ttk,
)

from PIL import Image, ImageTk, UnidentifiedImageError
from invitation import ROOM

from frontend.Connection.message_comm.audio_player import CANCELLED, play_audio
from frontend.Connection.message_comm.audio_recorder import AudioRecorder
from frontend.Connection.message_comm.image_payload import load_image
from frontend.Connection.message_comm.worker import MessageWorker
from frontend.interface.colors import theme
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
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(colour), ctypes.sizeof(colour))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 36, ctypes.byref(text_colour), ctypes.sizeof(text_colour)
        )
    except (AttributeError, OSError):
        pass


class MessengerInterface:
    def __init__(self, login_root, login, language=None):
        self.login_root, self.login = login_root, login
        self.settings_store = UserSettings(login, language)
        self.text = Language.load_language(self.settings_store.get("language"))
        self.rows, self.drafts, self.history_images = {}, {}, []
        self.recording_peer = None
        self.disconnected = False
        self.checking_contact = None
        self.deleting = None
        self.history_audio_buttons = []
        self.invited = getattr(getattr(login, "server_client", None), "invited", False)
        self.contacts = set(self.settings_store.get("contacts", []))
        self.room_members = []
        if self.invited:
            self.contacts.add(ROOM)
        self.selected_contact, self.sending = None, False
        self.audio_playbacks = []
        self.recorder = AudioRecorder()
        self.setting_window = None
        self.window = Toplevel(login_root)
        self.window.geometry("980x640")
        self.window.minsize(790, 480)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.login_root.withdraw()
        sidebar = ttk.Frame(self.window, padding=(16, 20), width=252)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        ttk.Label(sidebar, text="Telegraph", style="Brand.TLabel").pack(anchor="w")
        self.logged_in_label = ttk.Label(sidebar, style="Muted.TLabel")
        self.logged_in_label.pack(anchor="w", pady=(0, 22))
        self.search_label = ttk.Label(sidebar, style="Muted.TLabel")
        self.search_label.pack(anchor="w", pady=(0, 5))
        search = ttk.Frame(sidebar)
        search.pack(fill="x")
        self.query = StringVar(self.window)
        self.add_contact_button = ttk.Button(
            search, text="+", style="Primary.TButton", command=self.add_contact
        )
        self.add_contact_button.pack(side="right", padx=(6, 0))
        self.recipient_entry = ttk.Entry(search, textvariable=self.query, width=1)
        self.recipient_entry.pack(fill="x", expand=True)
        self.recipient_entry.bind("<Return>", self.add_contact)
        self.recipient_entry.bind("<Escape>", lambda _: self.query.set(""))
        self.window.bind("<Control-f>", lambda _: self.recipient_entry.focus_set())
        if self.invited:
            self.invite_button = ttk.Button(sidebar, command=self.copy_invitation)
            self.invite_button.pack(side="bottom", fill="x", pady=(8, 0))
        self.setting_button = ttk.Button(sidebar, command=self.settings)
        self.setting_button.pack(side="bottom", fill="x", pady=(12, 0))
        self.list_heading = ttk.Label(sidebar, font=("Segoe UI", 10, "bold"))
        self.list_heading.pack(anchor="w", pady=(18, 4))
        self.contacts_view = ttk.Treeview(sidebar, show="tree", selectmode="browse")
        self.contacts_view.column("#0", width=180, minwidth=1)
        self.contacts_view.pack(expand=True, fill="both")
        self.contacts_view.bind("<<TreeviewSelect>>", self.on_select)
        self.query.trace_add("write", lambda *_: self.render_contacts())

        chat = ttk.Frame(self.window, style="Page.TFrame", padding=(1, 0, 0, 0))
        chat.pack(side="right", expand=True, fill="both")
        header = ttk.Frame(chat, padding=(20, 15))
        header.pack(fill="x")
        self.delete_chat_button = ttk.Button(
            header, style="Danger.TButton", command=self.delete_chat, state="disabled"
        )
        self.delete_chat_button.pack(side="right")
        if self.invited:
            self.member_label = ttk.Label(header, style="Muted.TLabel", wraplength=235, justify="right")
        self.conversation_label = ttk.Label(header, style="Heading.TLabel")
        self.conversation_label.pack(side="left")
        footer = ttk.Frame(chat, padding=(14, 12))
        footer.pack(side="bottom", fill="x")
        composer = ttk.Frame(footer)
        composer.pack(fill="x")
        self.send_button = ttk.Button(composer, style="Primary.TButton", command=self.send)
        self.audio_button = ttk.Button(composer, command=self.record_audio)
        self.image_button = ttk.Button(composer, command=self.send_image)
        for button in (self.send_button, self.audio_button, self.image_button):
            button.pack(side="right", padx=(6, 0))
        self.message_entry = ttk.Entry(composer, width=1)
        self.message_entry.pack(fill="x", expand=True)
        self.message_entry.bind("<Return>", self.send)
        self.window.bind("<Escape>", self.cancel_recording, add="+")
        self.status = ttk.Label(footer, style="Muted.TLabel", wraplength=475)
        self.status.pack(anchor="w", pady=(6, 0))
        self.history = Text(
            chat,
            width=1,
            height=1,
            state="disabled",
            wrap="word",
            relief="flat",
            highlightthickness=0,
            padx=24,
            pady=18,
            font=("Segoe UI", 12),
            cursor="arrow",
        )
        scroll = ttk.Scrollbar(chat, command=self.history.yview)
        self.history.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.history.pack(expand=True, fill="both")
        self.worker = MessageWorker(login)
        self.apply_settings(self.settings_store.data)
        if self.invited:
            self.select_contact(ROOM)
        if login.private_key is None:
            self.status.configure(text=self._("private_key_unavailable"))
        if not self.invited:
            self.recipient_entry.focus_set()
        self.poll_messages()

    def _(self, key, **values):
        return self.text[key].format(**values)

    def copy_invitation(self):
        self.window.clipboard_clear()
        self.window.clipboard_append(self.login.server_client.url)
        self.status.configure(text=self._("invite_copied"))

    def contact_title(self, name):
        return self._("shared_room") if name == ROOM else name

    def apply_settings(self, settings):
        self.settings_store.data.update(settings)
        self.text = Language.load_language(self.settings_store.get("language"))
        self.recorder.input_device = self.settings_store.get("audio_input_device")
        dark = self.settings_store.get("theme") == "dark"
        c = theme(self.window, dark)
        set_dark_title_bar(self.window, dark)
        self.history.configure(background=c["bg"], foreground=c["ink"])
        self.history.tag_configure("hint", justify="center", foreground=c["muted"], spacing1=60)
        for direction, align, shade in (("in", "left", "panel"), ("out", "right", "tint")):
            self.history.tag_configure(
                direction, justify=align, background=c[shade], spacing1=5, spacing3=5, spacing2=3
            )
            self.history.tag_configure(
                direction + "meta",
                justify=align,
                foreground=c["muted"],
                font=("Segoe UI", 9),
                spacing1=14,
                spacing3=3,
            )
        self.window.title("Telegraph · @" + self.login.username)
        self.logged_in_label.configure(text="@" + self.login.username)
        self.search_label.configure(text=self._("search"))
        self.conversation_label.configure(text=self.contact_title(self.selected_contact) or self._("select_contact"))
        if self.invited:
            self.invite_button.configure(text=self._("copy_invite"))
        self.send_button.configure(text=self._("send_button"))
        self.image_button.configure(text=self._("image"))
        self.audio_button.configure(text=self._("stop" if self.recording_peer else "record"))
        self.delete_chat_button.configure(text=self._("delete_chat_button"))
        self.setting_button.configure(text=self._("settings_heading"))
        self.render_contacts()
        self.render_history()
        self.refresh_actions()

    def refresh_actions(self):
        ready = (
            self.selected_contact and not self.sending and not self.disconnected and not self.deleting
        )
        enabled = "normal" if ready and not self.recording_peer else "disabled"
        self.send_button.configure(state=enabled)
        self.image_button.configure(state=enabled)
        self.audio_button.configure(state="normal" if ready else "disabled")
        if self.invited:
            if self.selected_contact == ROOM:
                self.delete_chat_button.pack_forget()
                self.member_label.configure(
                    text=", ".join("@" + peer for peer in self.room_members) or self._("waiting_members")
                )
                self.member_label.pack(side="right")
            else:
                self.member_label.pack_forget()
                self.delete_chat_button.pack(side="right")
        self.delete_chat_button.configure(state="disabled" if self.selected_contact == ROOM else enabled)

    def cancel_recording(self, _event=None):
        if not self.recording_peer:
            return
        self.recording_peer = None
        try:
            self.recorder.stop()
        except ValueError:
            pass
        self.audio_button.configure(text=self._("record"))
        self.status.configure(text="")
        self.refresh_actions()

    def _save_contacts(self):
        contacts = sorted(self.contacts - {ROOM})
        if self.settings_store.get("contacts") == contacts:
            return
        previous = self.settings_store.get("contacts")
        self.settings_store.update(contacts=contacts)
        try:
            self.settings_store.save()
        except OSError:
            self.settings_store.update(contacts=previous)
            self.status.configure(text=self._("settings_save_error_status"))

    def add_contact(self, _event=None):
        name = self.query.get().strip().lower().removeprefix("@")
        if not self.query.get().strip():
            name = simpledialog.askstring(
                self._("add_contact_title"), self._("add_contact_prompt"), parent=self.window
            )
            if not name:
                return "break"
            name = name.strip().lower().removeprefix("@")
        if not re.fullmatch(r"[a-z0-9_]{3,20}", name) or name == self.login.username:
            self.status.configure(text=self._("invalid_contact"))
            return "break"
        if name in self.contacts:
            self.select_contact(name)
        elif not self.disconnected and name != self.checking_contact:
            self.query.set(name)
            self.checking_contact = name
            self.status.configure(text=self._("checking_contact", peer=name))
            self.worker.check_contact(name)
        return "break"

    def on_select(self, _event):
        selection = self.contacts_view.selection()
        if selection and selection[0] != self.selected_contact:
            self.select_contact(selection[0])

    def select_contact(self, name):
        if self.recording_peer:
            self.status.configure(text=self._("recording", peer=self.recording_peer))
            self.render_contacts()
            return
        if self.selected_contact:
            self.drafts[self.selected_contact] = self.message_entry.get()
            self.message_entry.delete(0, END)
            self.message_entry.insert(0, self.drafts.get(name, ""))
        self.checking_contact = None
        self.selected_contact = name
        self.query.set("")
        self.contacts_view.see(name)
        self.status.configure(text="")
        self.conversation_label.configure(text=self.contact_title(name))
        self.refresh_actions()
        self.render_history()
        self.history.see(END)
        self.message_entry.focus_set()

    def delete_chat(self):
        """Confirm and permanently erase the selected conversation's records."""
        peer = self.selected_contact
        if not peer or peer == ROOM:
            self.status.configure(text=self._("delete_chat_select_contact"))
            return
        if not messagebox.askyesno(
            self._("delete_chat_title"),
            self._("delete_chat_confirmation", peer=peer),
            icon="warning",
            parent=self.window,
        ):
            return
        self.deleting = peer
        self.refresh_actions()
        self.status.configure(text=self._("delete_chat_deleting"))
        self.worker.delete_conversation(peer)

    def render_contacts(self):
        view = self.contacts_view
        query = self.query.get().strip().lower().removeprefix("@")
        if self.checking_contact and query != self.checking_contact:
            self.checking_contact = None
            self.status.configure(text="")
        matches = sorted(name for name in self.contacts if query in self.contact_title(name).lower())
        title = self._("no_matches") if query and not matches else self._("chats")
        self.list_heading.configure(text=f"{title}  ·  {len(matches)}")
        if tuple(matches) != view.get_children():
            view.delete(*view.get_children())
            for name in matches:
                view.insert("", END, iid=name, text="@" + name)
        if ROOM in matches:
            view.item(ROOM, text=self.contact_title(ROOM))
        if self.selected_contact in matches and view.selection() != (self.selected_contact,):
            view.selection_set(self.selected_contact)

    def _recipient(self):
        # Don't send to the old chat while a different handle is being checked.
        if self.query.get().strip():
            self.status.configure(text=self._("confirm_recipient"))
            self.recipient_entry.focus_set()
            return None
        if not self.selected_contact:
            self.status.configure(text=self._("select_contact"))
            return None
        if self.login.private_key is None:
            self.status.configure(text=self._("device_private_key_unavailable"))
            return None
        if self.disconnected or self.deleting or self.sending or self.recording_peer:
            return None
        return self.selected_contact

    def send(self, _event=None):
        recipient = self._recipient()
        if not recipient:
            return "break"
        message = self.message_entry.get().strip()
        if not message:
            self.status.configure(text=self._("recipient_and_message_required"))
            return "break"
        self.sending = True
        self.refresh_actions()
        self.status.configure(text=self._("sending_status"))
        message_id = self.worker.send(recipient, message)
        self.rows[message_id] = {
            "id": message_id,
            "peer": recipient,
            "text": message,
            "outgoing": True,
            "time": time.time(),
            "status": "message_sending_status",
        }
        self.render_history()
        return "break"

    def send_image(self):
        recipient = self._recipient()
        if not recipient:
            return
        image_path = filedialog.askopenfilename(
            parent=self.window,
            title=self._("image"),
            filetypes=[
                ("Images", "*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tif *.tiff"),
                ("All files", "*.*"),
            ],
        )
        if not image_path:
            return
        try:
            image_bytes, image_name = load_image(image_path)
        except ValueError as exc:
            self.status.configure(text=str(exc))
            return
        self.sending = True
        self.refresh_actions()
        self.status.configure(text=self._("sending_status"))
        message_id = self.worker.send_image(recipient, image_path)
        self.rows[message_id] = {
            "id": message_id,
            "peer": recipient,
            "text": f"[Image: {image_name}]",
            "image_bytes": image_bytes,
            "image_name": image_name,
            "outgoing": True,
            "time": time.time(),
            "status": "message_sending_status",
        }
        self.render_history()

    def record_audio(self):
        """Start recording, or finish the current voice clip and send it."""
        if self.recording_peer:
            recipient = self.recording_peer
            self.recording_peer = None
            self.audio_button.configure(text=self._("record"))
            self.refresh_actions()
            try:
                audio_bytes = self.recorder.stop()
            except ValueError as exc:
                self.status.configure(text=str(exc))
                return
            self._send_audio(recipient, audio_bytes)
            return
        recipient = self._recipient()
        if not recipient:
            return
        self.recording_peer = recipient
        self.refresh_actions()
        self.recorder.start()
        self.audio_button.configure(text=self._("stop"))
        self.status.configure(text=self._("recording", peer=recipient))

    def _send_audio(self, recipient, audio_bytes):
        if not recipient:
            return
        self.sending = True
        self.refresh_actions()
        self.status.configure(text=self._("sending_status"))
        message_id = self.worker.send_audio(recipient, audio_bytes)
        self.rows[message_id] = {
            "id": message_id,
            "peer": recipient,
            "text": "[Voice message]",
            "audio_bytes": audio_bytes,
            "outgoing": True,
            "time": time.time(),
            "status": "message_sending_status",
        }
        self.render_history()

    def _send_error(self, peer, reason):
        if reason == "No such user.":
            return self._("unknown_recipient", peer=peer)
        return reason

    def poll_messages(self):
        self._poll_audio_playback()
        if self.recording_peer and not self.recorder.recording and self.recorder.error:
            self.record_audio()
        dirty = False
        while True:
            try:
                event = self.worker.events.get_nowait()
            except Empty:
                break
            if event[0] == "members":
                self.contacts.update(event[1])
                self.room_members = event[1]
                self.refresh_actions()
                dirty = True
            elif event[0] == "contact_checked":
                _, peer, error = event
                if peer != self.checking_contact:
                    continue
                self.checking_contact = None
                if error:
                    self.status.configure(text=self._send_error(peer, error))
                    self.recipient_entry.selection_range(0, END)
                else:
                    self.contacts.add(peer)
                    self.select_contact(peer)
                    self._save_contacts()
            elif event[0] == "sent":
                _, message_id, peer, message, result = event
                self.sending = False
                self.refresh_actions()
                row = self.rows.get(message_id)
                if row and not result[1]:
                    row["error"] = self._send_error(peer, result[0])
                if row:
                    row["status"] = "message_sent_status" if result[1] else "message_send_error_status"
                if result[1] and row and not (row.get("image_bytes") or row.get("audio_bytes")):
                    if self.drafts.get(peer, "").strip() == message:
                        self.drafts.pop(peer, None)
                    if peer == self.selected_contact and self.message_entry.get().strip() == message:
                        self.message_entry.delete(0, END)
                if not result[1] or peer == self.selected_contact:
                    self.status.configure(text="" if result[1] else self._send_error(peer, result[0]))
                dirty = True
            elif event[0] == "message":
                row = event[1]
                self.rows[row["id"]] = row
                self.contacts.add(row["peer"])
                dirty = True
            elif event[0] == "contact":
                self.contacts.add(event[1])
                dirty = True
            elif event[0] == "conversation_deleted":
                self.deleting = None
                _, peer, _deleted = event
                self.rows = {
                    message_id: row for message_id, row in self.rows.items() if row["peer"] != peer
                }
                self.contacts.discard(peer)
                self.drafts.pop(peer, None)
                if self.selected_contact == peer:
                    self.selected_contact = None
                    self.message_entry.delete(0, END)
                    self.conversation_label.configure(text=self._("select_contact"))
                self.refresh_actions()
                self.status.configure(text=self._("delete_chat_success"))
                dirty = True
            elif event[0] == "conversation_delete_failed":
                self.deleting = None
                self.refresh_actions()
                self.status.configure(text=event[1])
            elif event[0] == "notice":
                self.status.configure(text=event[1])
            elif event[0] == "received":
                result = event[1]
                if result[-1]:
                    peer, body, _ = result
                    key = str(time.time_ns())
                    self.contacts.add(peer)
                    self.rows[key] = {
                        "id": key,
                        "peer": peer,
                        "text": body,
                        "outgoing": False,
                        "time": time.time(),
                    }
                    dirty = True
                else:
                    self.status.configure(text=result[0])
            else:
                self.disconnected = True
                self.sending = False
                self.cancel_recording()
                self.refresh_actions()
                self.status.configure(text=event[1])
        if dirty:
            self._save_contacts()
            self.render_contacts()
            self.render_history()
        self.poll_id = self.window.after(50, self.poll_messages)

    def render_history(self):
        position = self.history.yview()
        self.history.configure(state="normal")
        for button in self.history_audio_buttons:
            button.destroy()
        self.history_audio_buttons = []
        self.history.delete("1.0", END)
        self.history_images = []
        rows = sorted(
            (r for r in self.rows.values() if r["peer"] == self.selected_contact),
            key=lambda r: (r["time"], r["id"]),
        )
        if not rows:
            self.history.insert(END, self._("first" if self.selected_contact else "empty"), "hint")
        for row in rows:
            direction = "out" if row["outgoing"] else "in"
            who = self._("you") if row["outgoing"] else row.get("author", row["peer"])
            stamp = time.strftime("%d.%m  %H:%M", time.localtime(row["time"]))
            status = "   ·   " + self._(row["status"]) if row["outgoing"] else ""
            self.history.insert(END, f"{who}   ·   {stamp}{status}\n", direction + "meta")
            if not row.get("audio_bytes"):
                body = row.get("image_name") or row["text"]
                self.history.insert(END, f"  {body}  \n", direction)
            if row.get("error"):
                self.history.insert(END, row["error"] + "\n", direction + "meta")
            if row.get("image_bytes"):
                photo = self._history_image(row["image_bytes"])
                if photo is not None:
                    self.history.image_create(END, image=photo)
                    self.history.insert(END, "\n", direction)
            if row.get("audio_bytes"):
                # An actual widget is more reliable than a Text tag: Text
                # tags do not consistently receive mouse events while the
                # history control is disabled on all Tk builds.
                button = ttk.Button(
                    self.history,
                    text="▶  " + self._("play"),
                    command=lambda data=row["audio_bytes"]: self._play_audio(data),
                )
                self.history_audio_buttons.append(button)
                self.history.window_create(END, window=button)
                self.history.insert(END, "\n", direction)
        self.history.configure(state="disabled")
        if position[1] >= 0.99:
            self.history.see(END)
        else:
            self.history.yview_moveto(position[0])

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
        self.audio_playbacks.append(
            play_audio(audio_bytes, self.settings_store.get("audio_output_device"))
        )
        self.status.configure(text=self._("playing"))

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
                self.status.configure(text=error or "")
        self.audio_playbacks = active

    def export_key(self):
        if self.login.private_key is None:
            self.status.configure(text=self._("export_key_private_key_required"))
            return
        destination = filedialog.asksaveasfilename(
            parent=self.window,
            defaultextension=".mkey",
            filetypes=[(self._("encrypted_key_filetype"), "*.mkey")],
        )
        if not destination:
            return
        password = simpledialog.askstring(
            self._("export_key_dialog_title"),
            self._("transfer_password_prompt"),
            show="*",
            parent=self.window,
        )
        if not password:
            return
        confirm = simpledialog.askstring(
            self._("export_key_dialog_title"),
            self._("transfer_password_confirmation_prompt"),
            show="*",
            parent=self.window,
        )
        if not password or password != confirm or len(password) < 6:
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
            self._("import_key_dialog_title"),
            self._("import_transfer_password_prompt"),
            show="*",
            parent=self.window,
        )
        if not password:
            return
        account = simpledialog.askstring(
            self._("import_key_dialog_title"),
            self._("account_password_prompt"),
            show="*",
            parent=self.window,
        )
        if password and account:
            self.worker.commands.put(("import", source, password, account))

    def settings(self):
        from frontend.interface.settings import SettingInterface

        if self.setting_window is not None and self.setting_window.window.winfo_exists():
            self.setting_window.window.lift()
            self.setting_window.window.focus_set()
            return
        self.setting_window = SettingInterface(
            self.window,
            self.login,
            self.apply_settings,
            on_closed=self._settings_closed,
            store=self.settings_store,
            key_actions=(self.export_key, self.import_key),
        )
        set_dark_title_bar(self.setting_window.window, self.settings_store.get("theme") == "dark")

    def _settings_closed(self):
        self.setting_window = None

    def close(self):
        if self.recorder.recording:
            try:
                self.recorder.stop()
            except ValueError:
                pass
        self.settings_store.close()
        self.window.after_cancel(self.poll_id)
        self.worker.close()
        self.window.destroy()
        theme(self.login_root)
        self.login_root.deiconify()
