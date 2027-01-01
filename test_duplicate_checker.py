import tempfile
import unittest
from pathlib import Path

from duplicate_checker import copy_sources, plan_removals, removal_rows, scan_tree, verify_tree


class DuplicateCheckerTests(unittest.TestCase):
    def test_finds_exact_duplicate_files_with_different_names(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "one.bin").write_bytes(b"same bytes")
            (root / "renamed.bin").write_bytes(b"same bytes")

            result = scan_tree(root)
            plan = plan_removals(result.groups)

            self.assertEqual(result.file_count, 2)
            self.assertEqual(len(plan), 1)
            self.assertEqual(plan[0].kind, "File")
            self.assertEqual(plan[0].keeper.name, "one.bin")
            self.assertEqual([path.name for path in plan[0].duplicates], ["renamed.bin"])

            rows = removal_rows(plan)
            self.assertEqual(rows, [("File", root / "renamed.bin", root / "one.bin")])

    def test_duplicate_folders_do_not_queue_nested_files_for_removal_twice(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for folder in (root / "alpha", root / "beta"):
                nested = folder / "nested"
                nested.mkdir(parents=True)
                (nested / "photo.dat").write_bytes(b"same contents")

            result = scan_tree(root)
            plan = plan_removals(result.groups)

            folder_moves = [path for group in plan if group.kind == "Folder" for path in group.duplicates]
            file_moves = [path for group in plan if group.kind == "File" for path in group.duplicates]
            self.assertEqual(folder_moves, [root / "beta"])
            self.assertEqual(file_moves, [])

    def test_different_contents_are_not_duplicates(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "first.txt").write_text("first", encoding="utf-8")
            (root / "second.txt").write_text("second", encoding="utf-8")

            self.assertEqual(plan_removals(scan_tree(root).groups), [])

    def test_folders_with_different_relative_filenames_are_not_duplicates(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "first" / "nested"
            second = root / "second" / "nested"
            first.mkdir(parents=True)
            second.mkdir(parents=True)
            (first / "one.txt").write_bytes(b"same contents")
            (second / "two.txt").write_bytes(b"same contents")

            result = scan_tree(root)

            self.assertFalse(any(group.kind == "Folder" for group in result.groups))

    def test_copy_verifies_file_and_detects_destination_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.txt"
            destination = root / "destination"
            source.write_bytes(b"verified content")

            results = copy_sources([source], destination)

            copied = destination / "source.txt"
            self.assertTrue(results[0]["verified"])
            self.assertTrue(verify_tree(source, copied))
            copied.write_bytes(b"changed at destination")
            self.assertFalse(verify_tree(source, copied))

    def test_copy_can_verify_a_folder_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "pictures"
            destination = root / "destination"
            source.mkdir()
            (source / "one.jpg").write_bytes(b"image one")
            (source / "two.jpg").write_bytes(b"image two")

            results = copy_sources([source], destination)

            copied = destination / "pictures"
            self.assertTrue(results[0]["verified"])
            self.assertTrue(verify_tree(source, copied))


if __name__ == "__main__":
    unittest.main()
