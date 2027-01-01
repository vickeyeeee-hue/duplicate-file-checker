# Duplicate File Checker

A local Windows desktop app for finding byte-identical duplicate files and duplicate folders with identical relative trees. The first path in alphabetical order is suggested as the keeper. Before anything moves, the app shows every keeper and proposed removal for your approval. Approved duplicates go to the Windows Recycle Bin, not permanent deletion.

## Run

Open PowerShell in this folder and run:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe duplicate_checker.py
```

To install Desktop and Start menu shortcuts, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_windows_shortcuts.ps1
```

After installation, open **Duplicate Checker** from the Windows Start menu or Desktop.

Paste a folder path or choose **Browse**. The scan includes subfolders and hashes every readable file in chunks, including large files. It does not follow symbolic links or upload data. File contents and relative names determine matches; modification times are ignored.

## Test

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s . -v
```
