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
        main.columnconfigure(0, weight=1, minsize=270)
        main.columnconfigure(1, weight=2, minsize=440)
        main.rowconfigure(0, weight=1)

        left = self._panel(main, "Duplicate groups", 0)
        self.group_list = tk.Listbox(left, relief="flat", bg="white", fg=self.INK, font=("Segoe UI", 9), selectbackground="#dce9df", activestyle="none")
        self.group_list.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.group_list.bind("<<ListboxSelect>>", self.show_group)

        right = self._panel(main, "Removal preview", 1)
        self.summary = tk.Label(right, text="No scan results", bg="white", fg=self.INK, font=("Segoe UI", 13, "bold"), anchor="w")
        self.summary.pack(fill="x", padx=12)
        self.detail = tk.Label(right, text="Choose a group to see its keeper and proposed removals.", bg="white", fg=self.MUTED, font=("Segoe UI", 9), anchor="w", justify="left", wraplength=640)
        self.detail.pack(fill="x", padx=12, pady=(4, 8))
        self.table = ttk.Treeview(right, columns=("action", "path"), show="headings")
        self.table.heading("action", text="ACTION")
        self.table.heading("path", text="FULL PATH")
        self.table.column("action", width=125, stretch=False)
        self.table.column("path", width=500)
        scroll = ttk.Scrollbar(right, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=(0, 10))
        scroll.pack(side="right", fill="y", padx=(0, 10), pady=(0, 10))

        footer = tk.Frame(self.root, bg=self.BG, padx=20, pady=10)
        footer.pack(fill="x")
        tk.Label(footer, textvariable=self.status, bg=self.BG, fg=self.MUTED, font=("Segoe UI", 9)).pack(side="left")
        self._button(footer, "Review all and move duplicates", self.confirm_removal).pack(side="right")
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
        self.group_list.delete(0, tk.END)
        moves = sum(len(group.duplicates) for group in plan)
        for group in plan:
            self.group_list.insert(tk.END, f"{group.kind}  ·  {len(group.duplicates)} to move")
        self.summary.configure(text=f"{result.file_count:,} files scanned  ·  {len(plan):,} groups  ·  {moves:,} removals proposed")
        skipped = f"  ·  {result.unreadable:,} items unreadable" if result.unreadable else ""
        self.status.set(f"Scan complete. One sorted-path copy per group will stay; nothing has been moved.{skipped}")
        self.table.delete(*self.table.get_children())
        self.detail.configure(text="Select a group to inspect the proposed keeper and removals.")

    def show_group(self, _event=None) -> None:
        selection = self.group_list.curselection()
        if not selection:
            return
        group = self.plan[selection[0]]
        self.table.delete(*self.table.get_children())
        self.table.insert("", "end", values=("KEEP", str(group.keeper)))
        for path in group.duplicates:
            self.table.insert("", "end", values=("MOVE TO BIN", str(path)))
        self.detail.configure(text=f"{group.kind}: exact file contents, or identical relative folder names and contents. The keeper is the first path alphabetically. Review before applying.")

    def confirm_removal(self) -> None:
        removals = [(group, path) for group in self.plan for path in group.duplicates]
        if not removals:
            messagebox.showinfo("Nothing to remove", "No duplicate files or folders were found in the last scan.")
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("Confirm duplicate removal")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.geometry("760x540")
        dialog.configure(bg=self.BG)
        tk.Label(dialog, text=f"Move {len(removals)} duplicates to the Recycle Bin?", bg=self.BG, fg=self.INK, font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=18, pady=(16, 4))
        tk.Label(dialog, text="Review every keeper and removal below. Nothing is permanently deleted.", bg=self.BG, fg=self.MUTED, font=("Segoe UI", 9)).pack(anchor="w", padx=18, pady=(0, 10))
        preview = ttk.Treeview(dialog, columns=("action", "path"), show="headings")
        preview.heading("action", text="ACTION")
        preview.heading("path", text="FULL PATH")
        preview.column("action", width=115, stretch=False)
        preview.column("path", width=580)
        for group in self.plan:
            preview.insert("", "end", values=("KEEP", str(group.keeper)))
            for path in group.duplicates:
                preview.insert("", "end", values=("MOVE TO BIN", str(path)))
        scroll = ttk.Scrollbar(dialog, orient="vertical", command=preview.yview)
        preview.configure(yscrollcommand=scroll.set)
        preview.pack(side="left", fill="both", expand=True, padx=(18, 0), pady=8)
        scroll.pack(side="left", fill="y", pady=8)
        actions = tk.Frame(dialog, bg=self.BG)
        actions.pack(side="bottom", fill="x", padx=18, pady=14)
        self._button(actions, "Cancel", dialog.destroy).pack(side="right")
        self._button(actions, "Move duplicates to Recycle Bin", lambda: self._remove(removals, dialog), primary=True).pack(side="right", padx=8)

    def _remove(self, removals, dialog) -> None:
        moved = 0
        errors: list[str] = []
        for _group, path in removals:
            try:
                send2trash(str(path))
                moved += 1
            except Exception as error:
                errors.append(f"{path}: {error}")
        dialog.destroy()
        self.status.set(f"Moved {moved:,} duplicate items to the Recycle Bin.")
        message = f"Moved {moved:,} duplicate items to the Recycle Bin."
        if errors:
            message += f"\n\n{len(errors)} items could not be moved:\n" + "\n".join(errors[:8])
        messagebox.showinfo("Removal complete", message)
        self.plan = []
        self.group_list.delete(0, tk.END)
        self.table.delete(*self.table.get_children())
        self.summary.configure(text="Run another scan to verify the remaining files.")


def main() -> None:
    root = tk.Tk()
    DuplicateChecker(root)
    root.mainloop()


if __name__ == "__main__":
    main()
