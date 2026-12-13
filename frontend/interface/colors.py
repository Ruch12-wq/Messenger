"""Shared ttk styles for the desktop client."""

from tkinter import Canvas, ttk
from typing import ClassVar


class Colors:
    Light: ClassVar[dict] = {
        "bg": "#EFF3FA",
        "panel": "#FFFFFF",
        "ink": "#172849",
        "muted": "#546783",
        "line": "#D2DCEC",
        "accent": "#2854CF",
        "hover": "#2044AE",
        "tint": "#DFE9FF",
        "danger": "#B02C42",
    }
    Dark: ClassVar[dict] = {
        "bg": "#101827",
        "panel": "#1A263B",
        "ink": "#F1F5FF",
        "muted": "#B0C1DC",
        "line": "#394C68",
        "accent": "#345ED3",
        "hover": "#426DE0",
        "tint": "#263F6C",
        "danger": "#FF96A4",
    }


def theme(window, dark=False):
    c = Colors.Dark if dark else Colors.Light
    style = ttk.Style(window)
    if style.theme_use() != "clam":
        style.theme_use("clam")
    window.configure(bg=c["bg"])
    style.configure(".", background=c["panel"], foreground=c["ink"], font=("Segoe UI", 10))
    style.configure("Page.TFrame", background=c["bg"])
    style.configure("Muted.TLabel", foreground=c["muted"], font=("Segoe UI", 9))
    style.configure("Heading.TLabel", font=("Segoe UI", 15, "bold"))
    style.configure("Brand.TLabel", font=("Segoe UI", 17, "bold"))
    style.configure(
        "TButton",
        padding=(10, 7),
        width=0,
        background=c["panel"],
        bordercolor=c["line"],
        lightcolor=c["panel"],
        darkcolor=c["panel"],
    )
    style.map(
        "TButton",
        background=[("active", c["tint"])],
        foreground=[("disabled", c["muted"])],
        bordercolor=[("focus", c["accent"])],
    )
    style.configure("Danger.TButton", foreground=c["danger"])
    style.configure(
        "Primary.TButton",
        foreground="white",
        background=c["accent"],
        borderwidth=0,
        font=("Segoe UI", 10, "bold"),
        padding=(15, 9),
    )
    style.map(
        "Primary.TButton",
        background=[("disabled", c["line"]), ("active", c["hover"])],
        foreground=[("disabled", c["muted"]), ("!disabled", "white")],
    )
    style.map("TCheckbutton", background=[("active", c["panel"])])
    for name in ("TEntry", "My.TCombobox"):
        style.configure(
            name,
            padding=8,
            fieldbackground=c["panel"],
            insertcolor=c["ink"],
            arrowcolor=c["ink"],
            bordercolor=c["line"],
            lightcolor=c["panel"],
            darkcolor=c["panel"],
        )
        style.map(
            name,
            bordercolor=[("focus", c["accent"])],
            fieldbackground=[("readonly", c["panel"])],
            selectbackground=[("readonly", c["panel"])],
            selectforeground=[("readonly", c["ink"])],
        )
    style.configure(
        "Treeview",
        rowheight=40,
        borderwidth=0,
        fieldbackground=c["panel"],
        background=c["panel"],
        foreground=c["ink"],
    )
    style.map("Treeview", background=[("selected", c["tint"])], foreground=[("selected", c["ink"])])
    return c


def brand(parent):
    row = ttk.Frame(parent)
    row.pack(fill="x", pady=(0, 20))
    icon = Canvas(row, width=40, height=40, highlightthickness=0, bg=Colors.Light["panel"])
    icon.pack(side="left", padx=(0, 10))
    icon.create_oval(1, 1, 39, 39, fill=Colors.Light["accent"], outline="")
    icon.create_polygon(7, 19, 31, 10, 23, 31, 18, 23, 26, 15, 15, 22, fill="white")
    ttk.Label(row, text="Telegraph", style="Brand.TLabel").pack(side="left")
