"""The romfs folder that reads the player's packages (tools/package_image.py) and when the setup's extract step takes them
in place (installer/steps.py). No game file and no package reader is needed."""
import json
import os
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tools')]
import package_image  # noqa: E402
from installer import steps  # noqa: E402


def nsp(name):
    """An NSP of one empty file."""
    strings = name.encode().ljust(0x20, b'\0')
    return b'PFS0' + struct.pack('<III', 1, len(strings), 0) + bytes(0x18) + strings


class PackagesFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.romfs = Path(self.tmp.name).resolve()

    def test_no_file_means_romfs_bin(self):
        self.assertIsNone(package_image.packages(self.romfs))
        (self.romfs / 'romfs.bin').write_bytes(b'image')
        self.assertEqual(package_image.image_size(self.romfs), 5)

    def test_paths_come_back(self):
        paths = {'game': self.romfs / 'a = é.xci', 'update': self.romfs / 'u.nsp', 'keys': self.romfs / 'prod.keys'}
        package_image.write_packages(self.romfs, paths)
        self.assertEqual(package_image.packages(self.romfs), {n: str(p) for n, p in paths.items()})

    def test_a_missing_line_is_an_error(self):
        (self.romfs / package_image.PACKAGES).write_text('game=/a.xci\n')
        with self.assertRaises(package_image.PackageError):
            package_image.packages(self.romfs)


class ExtractInPlaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        self.files = {'base': root / 'game.xci', 'update': root / 'update.nsp', 'keys': root / 'prod.keys'}
        for p in self.files.values():
            p.write_bytes(nsp('a.nca'))
        self.ctx = types.SimpleNamespace(options=types.SimpleNamespace(**self.files))

    def test_three_files_are_read_in_place(self):
        self.assertEqual(steps.chosen_packages(self.ctx),
                         {'game': self.files['base'], 'update': self.files['update'], 'keys': self.files['keys']})

    def test_a_missing_file_is_not(self):
        self.files['keys'].unlink()
        self.assertIsNone(steps.chosen_packages(self.ctx))
        self.ctx.options.keys = None
        self.assertIsNone(steps.chosen_packages(self.ctx))

    def test_a_compressed_package_is_not(self):
        self.files['base'].write_bytes(nsp('a.ncz'))
        self.assertIsNone(steps.chosen_packages(self.ctx))

    def test_a_changed_package_changes_its_stamp(self):
        chosen = steps.chosen_packages(self.ctx)
        before = json.loads(json.dumps(steps.package_stamps(chosen)))
        self.assertEqual(before, steps.package_stamps(chosen))
        os.utime(self.files['base'], ns=(1, 1))
        self.assertNotEqual(before, steps.package_stamps(chosen))


if __name__ == '__main__':
    unittest.main()
