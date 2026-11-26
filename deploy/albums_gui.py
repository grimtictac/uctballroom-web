#!/usr/bin/env python3
"""A small window for building the albums.tsv that deploy/import_batch.py reads.

    python3 deploy/albums_gui.py

Paste folder paths (one per line, e.g. copied from Dolphin) and press "Add", fix the web name and title on each
row, then "Save TSV...".
"""
import re
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import unquote, urlparse

rows = []  # (folder, slug variable, title variable, frame)

root = tk.Tk()
root.title("Albums for import")
root.geometry("900x500")

head = ttk.Frame(root, padding=6)
head.pack(fill="x")
for text, width in (("Web name (slug)", 28), ("Title", 36), ("Folder", 30)):
    ttk.Label(head, text=text, width=width).pack(side="left")

body = ttk.Frame(root, padding=6)
body.pack(fill="both", expand=True)


def clean(line):
    """A path as pasted: plain, quoted, ~/..., or a file:// link."""
    line = line.strip().strip("'\"")
    if line.startswith("file://"):
        line = unquote(urlparse(line).path)
    return Path(line).expanduser()


def add_pasted():
    missing = []
    for line in paste.get("1.0", "end").splitlines():
        if not line.strip():
            continue
        folder = clean(line)
        if folder.is_dir():
            add_row(folder)
        else:
            missing.append(line.strip())
    paste.delete("1.0", "end")
    if missing:
        messagebox.showwarning("Not a folder", "Skipped (not a folder):\n" + "\n".join(missing))


def add_row(folder):
    slug = tk.StringVar(value=re.sub(r"[^a-z0-9]+", "-", folder.name.lower()).strip("-"))
    title = tk.StringVar(value=folder.name)
    frame = ttk.Frame(body)
    frame.pack(fill="x", pady=2)
    ttk.Entry(frame, textvariable=slug, width=30).pack(side="left", padx=2)
    ttk.Entry(frame, textvariable=title, width=38).pack(side="left", padx=2)
    ttk.Label(frame, text=str(folder), width=32).pack(side="left", padx=2)
    entry = (folder, slug, title, frame)
    ttk.Button(frame, text="Remove", command=lambda: remove(entry)).pack(side="left", padx=2)
    rows.append(entry)


def remove(entry):
    rows.remove(entry)
    entry[3].destroy()


def save():
    if not rows:
        messagebox.showinfo("Nothing to save", "Add at least one folder first.")
        return
    for folder, slug, title, _ in rows:
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug.get()):
            messagebox.showerror("Bad web name", f"'{slug.get()}' can only use lowercase letters, digits and hyphens.")
            return
        if not title.get().strip():
            messagebox.showerror("Missing title", f"Give {folder.name} a title.")
            return
    path = filedialog.asksaveasfilename(title="Save TSV", defaultextension=".tsv", initialfile="albums.tsv", initialdir="albums")
    if not path:
        return
    lines = [f'{slug.get()}\t"{title.get().strip()}"\t{folder}\n' for folder, slug, title, _ in rows]
    Path(path).write_text("".join(lines))
    messagebox.showinfo("Saved", f"Wrote {len(rows)} album(s) to {path}\n\nImport with:\nuv run python deploy/import_batch.py {path}")


box = ttk.Frame(root, padding=6)
box.pack(fill="x", before=head)
ttk.Label(box, text="Paste folder paths, one per line:").pack(anchor="w")
paste = tk.Text(box, height=4)
paste.pack(fill="x")
ttk.Button(box, text="Add", command=add_pasted).pack(anchor="e", pady=4)

buttons = ttk.Frame(root, padding=6)
buttons.pack(fill="x")
ttk.Button(buttons, text="Save TSV...", command=save).pack(side="right")

root.mainloop()
