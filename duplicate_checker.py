from __future__ import annotations

import hashlib
import os
import threading
import tkinter as tk
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from send2trash import send2trash

CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class DuplicateGroup:
    kind: str
    keeper: Path
    duplicates: tuple[Path, ...]


@dataclass
class ScanResult:
    groups: list[DuplicateGroup]
    file_count: int
    unreadable: int


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scan_tree(root: Path, progress=None) -> ScanResult:
    """Find identical files and directories whose relative trees match."""
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Choose a folder, not a file.")

    entries: dict[Path, list[tuple[str, str, str]]] = defaultdict(list)
    children: dict[Path, list[Path]] = defaultdict(list)
    file_hashes: dict[str, list[Path]] = defaultdict(list)
    unreadable = 0
    file_count = 0

    def on_walk_error(_error: OSError) -> None:
        nonlocal unreadable
        unreadable += 1

    for directory, names, files in os.walk(root, topdown=True, followlinks=False, onerror=on_walk_error):
        parent = Path(directory)
        names[:] = [name for name in names if not (parent / name).is_symlink()]
        entries[parent]
        children[parent].extend(parent / name for name in names)
        for name in files:
            path = parent / name
            if path.is_symlink():
                continue
            try:
                digest = _hash_file(path)
                file_hashes[digest].append(path)
                entries[parent].append(("F", name.casefold(), digest))
                file_count += 1
            except OSError:
                unreadable += 1
        if progress:
            progress(file_count)

    directory_hashes: dict[Path, str] = {}
    directories_by_hash: dict[str, list[Path]] = defaultdict(list)
    for directory, _names, _files in os.walk(root, topdown=False, followlinks=False, onerror=on_walk_error):
        current = Path(directory)
        records = list(entries[current])
        for child in children[current]:
            child_hash = directory_hashes.get(child)
            if child_hash is not None:
                records.append(("D", child.name.casefold(), child_hash))
        digest = hashlib.sha256()
        for entry_type, name, value in sorted(records):
            digest.update(entry_type.encode("ascii") + b"\0")
            digest.update(name.encode("utf-8", errors="surrogatepass") + b"\0")
            digest.update(value.encode("ascii") + b"\n")
        tree_hash = digest.hexdigest()
        directory_hashes[current] = tree_hash
        if current != root:
            directories_by_hash[tree_hash].append(current)

    groups: list[DuplicateGroup] = []
    for paths in file_hashes.values():
        if len(paths) > 1:
            ordered = sorted(paths, key=lambda path: str(path).casefold())
            groups.append(DuplicateGroup("File", ordered[0], tuple(ordered[1:])))
    for paths in directories_by_hash.values():
        if len(paths) > 1:
            ordered = sorted(paths, key=lambda path: str(path).casefold())
            groups.append(DuplicateGroup("Folder", ordered[0], tuple(ordered[1:])))

    groups.sort(key=lambda group: (group.kind, str(group.keeper).casefold()))
    return ScanResult(groups, file_count, unreadable)


def plan_removals(groups: list[DuplicateGroup]) -> list[DuplicateGroup]:
    """Avoid duplicate move actions for nested folders and their contained files."""
    folder_groups = sorted(
        (group for group in groups if group.kind == "Folder"),
        key=lambda group: min(len(path.parts) for path in (group.keeper, *group.duplicates)),
    )
    folder_moves: list[Path] = []
    planned: list[DuplicateGroup] = []

    for group in folder_groups:
        candidates = sorted((group.keeper, *group.duplicates), key=lambda path: str(path).casefold())
        available = [
            path for path in candidates
            if not any(path == moved or moved in path.parents for moved in folder_moves)
        ]
        if len(available) < 2:
            continue
        keeper, *duplicates = available
        folder_moves.extend(duplicates)
        planned.append(DuplicateGroup("Folder", keeper, tuple(duplicates)))

    for group in (group for group in groups if group.kind == "File"):
        candidates = sorted((group.keeper, *group.duplicates), key=lambda path: str(path).casefold())
        available = [
            path for path in candidates
            if not any(path == moved or moved in path.parents for moved in folder_moves)
        ]
        if len(available) > 1:
            planned.append(DuplicateGroup("File", available[0], tuple(available[1:])))

    return planned


def removal_rows(groups: list[DuplicateGroup]) -> list[tuple[str, Path, Path]]:
    return [
        (group.kind, duplicate, group.keeper)
        for group in groups
        for duplicate in group.duplicates
    ]


class DuplicateChecker:
    BG = "#f1f2ed"
    INK = "#182522"
    GREEN = "#20624d"
    MUTED = "#66736d"
    LINE = "#d9dfd9"

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        root.title("Stillroom | Duplicate file checker")
        root.geometry("1080x700")
        root.minsize(820, 540)
        root.configure(bg=self.BG)
        self.path_value = tk.StringVar()
        self.status = tk.StringVar(value="Paste a folder path or browse, then scan.")
        self.result: ScanResult | None = None
        self.plan: list[DuplicateGroup] = []
        self.scanning = False
        self._build()

    def _button(self, parent, text, command, primary=False):
        return tk.Button(
            parent, text=text, command=command, relief="flat", cursor="hand2",
            padx=12, pady=8, bg=self.GREEN if primary else "white",
            fg="white" if primary else self.INK,
            activebackground="#174b3b" if primary else "#e8ece7",
            activeforeground="white" if primary else self.INK,
            font=("Segoe UI", 9, "bold"),
        )

    def _build(self) -> None:
        header = tk.Frame(self.root, bg=self.INK, padx=24, pady=18)
        header.pack(fill="x")
        tk.Label(header, text="STILLROOM  /  FILE AUDIT", bg=self.INK, fg="#b8d5c4", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(header, text="Find exact copies. Keep one.", bg=self.INK, fg="#f5f5ee", font=("Segoe UI", 21, "bold")).pack(anchor="w", pady=(5, 0))

        controls = tk.Frame(self.root, bg=self.BG, padx=20, pady=14)
        controls.pack(fill="x")
        tk.Label(controls, text="Folder path", bg=self.BG, fg=self.MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        row = tk.Frame(controls, bg=self.BG)
        row.pack(fill="x", pady=(5, 8))
        self.path_entry = ttk.Entry(row, textvariable=self.path_value)
        self.path_entry.pack(side="left", fill="x", expand=True, ipady=6)
        self._button(row, "Browse...", self.browse).pack(side="left", padx=8)
        self.scan_button = self._button(row, "Scan folder", self.start_scan, primary=True)
        self.scan_button.pack(side="left")
        self.progress = ttk.Progressbar(controls, mode="indeterminate")
        self.progress.pack(fill="x", pady=(2, 0))

        main = tk.Frame(self.root, bg=self.BG, padx=20)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1, minsize=720)
        main.rowconfigure(0, weight=1)

        panel = self._panel(main, "Duplicate files and folders", 0)
        self.summary = tk.Label(panel, text="No scan results", bg="white", fg=self.INK, font=("Segoe UI", 13, "bold"), anchor="w")
        self.summary.pack(fill="x", padx=12)
        tk.Label(panel, text="Each row will move to Recycle Bin; its matching copy is kept.", bg="white", fg=self.MUTED, font=("Segoe UI", 9), anchor="w").pack(fill="x", padx=12, pady=(4, 8))
        table_area = tk.Frame(panel, bg="white")
        table_area.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.table = ttk.Treeview(table_area, columns=("kind", "duplicate", "keeper"), show="headings")
        self.table.heading("kind", text="TYPE")
        self.table.heading("duplicate", text="DUPLICATE TO MOVE")
        self.table.heading("keeper", text="COPY TO KEEP")
        self.table.column("kind", width=100, stretch=False)
        self.table.column("duplicate", width=390, minwidth=220)
        self.table.column("keeper", width=390, minwidth=220)
        vertical = ttk.Scrollbar(table_area, orient="vertical", command=self.table.yview)
        horizontal = ttk.Scrollbar(table_area, orient="horizontal", command=self.table.xview)
        self.table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.table.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        table_area.rowconfigure(0, weight=1)
        table_area.columnconfigure(0, weight=1)

        footer = tk.Frame(self.root, bg=self.BG, padx=20, pady=10)
        footer.pack(fill="x")
        tk.Label(footer, textvariable=self.status, bg=self.BG, fg=self.MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.remove_button = self._button(footer, "Confirm and move to Recycle Bin", self.confirm_removal, primary=True)
        self.remove_button.configure(state="disabled")
        self.remove_button.pack(side="right")
        tk.Label(footer, text="Exact content  ·  Local scan  ·  Recycle Bin", bg=self.BG, fg=self.MUTED, font=("Segoe UI", 8)).pack(side="right", padx=14)

    def _panel(self, parent, title, column):
        panel = tk.Frame(parent, bg="white", highlightbackground=self.LINE, highlightthickness=1)
        panel.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 10, 0))
        tk.Label(panel, text=title.upper(), bg="white", fg=self.MUTED, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x", padx=12, pady=(12, 10))
        return panel

    def browse(self) -> None:
        path = filedialog.askdirectory(title="Choose a folder to scan")
        if path:
            self.path_value.set(path)

    def start_scan(self) -> None:
        if self.scanning:
            return
        raw_path = self.path_value.get().strip().strip('"')
        if not raw_path:
            messagebox.showinfo("Choose a folder", "Paste a folder path or use Browse.")
            return
        path = Path(raw_path).expanduser()
        if not path.exists() or not path.is_dir():
            messagebox.showerror("Invalid folder", "That path is not an accessible folder.")
            return
        self.scanning = True
        self.scan_button.configure(state="disabled")
        self.path_entry.configure(state="disabled")
        self.remove_button.configure(state="disabled")
        self.plan = []
        self.table.delete(*self.table.get_children())
        self.summary.configure(text="Scanning...")
        self.progress.start(12)
        self.status.set("Scanning files and comparing folder trees...")
        threading.Thread(target=self._scan_worker, args=(path,), daemon=True).start()

    def _scan_worker(self, path: Path) -> None:
        try:
            result = scan_tree(path, lambda count: self.root.after(0, self.status.set, f"Hashed {count:,} files..."))
            plan = plan_removals(result.groups)
            self.root.after(0, self._scan_finished, result, plan, None)
        except Exception as error:
            self.root.after(0, self._scan_finished, None, [], str(error))

    def _scan_finished(self, result: ScanResult | None, plan: list[DuplicateGroup], error: str | None) -> None:
        self.scanning = False
        self.scan_button.configure(state="normal")
        self.path_entry.configure(state="normal")
        self.progress.stop()
        if error:
            self.status.set("Scan failed.")
            messagebox.showerror("Scan failed", error)
            return
        self.result = result
        self.plan = plan
        rows = removal_rows(plan)
        for kind, duplicate, keeper in rows:
            self.table.insert("", "end", values=(kind, str(duplicate), str(keeper)))
        self.summary.configure(text=f"{result.file_count:,} files scanned  ·  {len(rows):,} duplicates found")
        self.remove_button.configure(state="normal" if rows else "disabled")
        skipped = f"  ·  {result.unreadable:,} items unreadable" if result.unreadable else ""
        self.status.set(f"Scan complete. Press the button to move the listed duplicates; the first path alphabetically stays.{skipped}")

    def confirm_removal(self) -> None:
        removals = removal_rows(self.plan)
        if not removals:
            return
        self._remove(removals)

    def _remove(self, removals: list[tuple[str, Path, Path]]) -> None:
        moved = 0
        errors: list[str] = []
        for _kind, path, _keeper in removals:
            try:
                send2trash(str(path))
                moved += 1
            except Exception as error:
                errors.append(f"{path}: {error}")
        self.status.set(f"Moved {moved:,} duplicate items to the Recycle Bin.")
        message = f"Moved {moved:,} duplicate items to the Recycle Bin."
        if errors:
            message += f"\n\n{len(errors)} items could not be moved:\n" + "\n".join(errors[:8])
            messagebox.showwarning("Some items could not be moved", message)
        self.plan = []
        self.table.delete(*self.table.get_children())
        self.remove_button.configure(state="disabled")
        self.summary.configure(text=message.splitlines()[0])


def main() -> None:
    root = tk.Tk()
    DuplicateChecker(root)
    root.mainloop()


if __name__ == "__main__":
    main()
