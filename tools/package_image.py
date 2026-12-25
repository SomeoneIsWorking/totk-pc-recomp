"""The game's RomFS image read in place from the player's XCI or NSP and the update's NSP, for the setup and its tools.

<romfs>/packages.txt names the packages and the key file ("game=", "update=", "keys=", one absolute path a line);
runtime/romfs_image.c reads the same file. The library beside it (runtime/third_party/switch-package-reader, compiled
by build_library on the player's machine) does the reading. A romfs folder without packages.txt holds an extracted
romfs.bin, which setups of compressed games (NSZ, XCZ) make; open_image and image_size take both.

No key is copied: packages.txt holds the path of the player's key file.
"""
import argparse
import ctypes
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

PACKAGES = 'packages.txt'
NAMES = ('game', 'update', 'keys')
LIBRARY = 'switch_package.dll' if os.name == 'nt' else 'libswitch_package.so'
SOURCES = ('switch_package.c', 'switch_aes.c')
APPLICATION = 0x0100F2C0115B6000
CHUNK = 8 << 20
FOLDER_ROOT = 0


class PackageError(ValueError):
    """A package or the key file cannot be read; the text names the file and says why."""


class _Paths(ctypes.Structure):
    _fields_ = [('game', ctypes.c_char_p), ('update', ctypes.c_char_p), ('keys', ctypes.c_char_p),
                ('application', ctypes.c_uint64), ('titles', ctypes.c_char_p)]


class _Entry(ctypes.Structure):
    _fields_ = [('offset', ctypes.c_uint64), ('size', ctypes.c_uint64), ('name', ctypes.c_void_p),
                ('name_length', ctypes.c_uint32), ('is_folder', ctypes.c_int), ('id', ctypes.c_uint32)]


class _Cursor(ctypes.Structure):
    _fields_ = [('next', ctypes.c_uint32), ('stage', ctypes.c_uint32)]


def build_library(clang, runtime, out, sysroot=None):
    """Compile the reader into the folder out and return its path."""
    src = Path(runtime) / 'third_party' / 'switch-package-reader' / 'src'
    out.mkdir(parents=True, exist_ok=True)
    part = out / (LIBRARY + '.part')
    command = [str(clang), '-std=c11', '-O2', '-shared', '-fuse-ld=lld', '-o', str(part), *(str(src / s) for s in SOURCES)]
    if os.name != 'nt':
        command.insert(1, '-fPIC')
        if sysroot:
            command[1:1] = ['--target=x86_64-linux-gnu', f'--sysroot={sysroot}']
    done = subprocess.run(command, capture_output=True, text=True, errors='replace')
    if done.returncode:
        raise PackageError(f'the package reader did not compile: {done.stderr.strip()[-800:]}')
    os.replace(part, out / LIBRARY)
    return out / LIBRARY


def load_library(path):
    lib = ctypes.CDLL(str(path))
    lib.switch_package_open.argtypes = [ctypes.POINTER(_Paths), ctypes.c_char_p, ctypes.c_size_t]
    lib.switch_package_open.restype = ctypes.c_void_p
    lib.switch_package_close.argtypes = [ctypes.c_void_p]
    lib.switch_package_close.restype = None
    lib.switch_package_size.argtypes = [ctypes.c_void_p]
    lib.switch_package_size.restype = ctypes.c_uint64
    lib.switch_package_read.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint64]
    lib.switch_package_read.restype = ctypes.c_int64
    lib.switch_package_list.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Cursor),
                                        ctypes.POINTER(_Entry)]
    lib.switch_package_list.restype = ctypes.c_int
    return lib


class PackageImage(io.RawIOBase):
    """The RomFS image of packages (a dict of NAMES to paths) as a read-only binary file."""

    def __init__(self, library, packages):
        super().__init__()
        self._handle = None
        self._lib = load_library(library)
        why = ctypes.create_string_buffer(512)
        paths = _Paths(*(os.fsencode(str(packages[n])) if os.name != 'nt' else str(packages[n]).encode()
                         for n in NAMES), APPLICATION)
        self._handle = self._lib.switch_package_open(ctypes.byref(paths), why, len(why))
        if not self._handle:
            raise PackageError(why.value.decode('utf-8', 'replace'))
        self.size = self._lib.switch_package_size(self._handle)
        self._at = 0

    def close(self):
        if self._handle:
            self._lib.switch_package_close(self._handle)
            self._handle = None
        super().close()

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=os.SEEK_SET):
        self._at = offset + {os.SEEK_SET: 0, os.SEEK_CUR: self._at, os.SEEK_END: self.size}[whence]
        return self._at

    def tell(self):
        return self._at

    def readinto(self, buffer):
        view = memoryview(buffer).cast('B')
        if not view.nbytes:
            return 0
        target = (ctypes.c_char * view.nbytes).from_buffer(view)
        got = self._lib.switch_package_read(self._handle, target, view.nbytes, self._at)
        if got < 0:
            raise OSError('the game files cannot be read')
        self._at += got
        return got

    def files(self):
        """[{path, offset, size}] of every file, as romfs/index.json lists them."""
        found, folders = [], [(FOLDER_ROOT, '')]
        while folders:
            folder, prefix = folders.pop()
            cursor, entry = _Cursor(), _Entry()
            while self._lib.switch_package_list(self._handle, folder, ctypes.byref(cursor), ctypes.byref(entry)):
                path = prefix + ctypes.string_at(entry.name, entry.name_length).decode('utf-8')
                if entry.is_folder:
                    folders.append((entry.id, path + '/'))
                else:
                    found.append({'path': path, 'offset': entry.offset, 'size': entry.size})
        return sorted(found, key=lambda f: f['path'].encode())


def packages(romfs):
    """The dict of NAMES to paths of a romfs folder that reads packages, else None."""
    try:
        text = (Path(romfs) / PACKAGES).read_text(encoding='utf-8')
    except FileNotFoundError:
        return None
    found = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
    if any(not found.get(n) for n in NAMES):
        raise PackageError(f'{Path(romfs) / PACKAGES} does not name the game, its update and the key file')
    return {n: found[n] for n in NAMES}


def write_packages(romfs, paths):
    """Record the packages of paths (a dict of NAMES) in the romfs folder."""
    text = ''.join(f'{n}={Path(paths[n]).resolve()}\n' for n in NAMES)
    part = Path(romfs) / (PACKAGES + '.part')
    part.write_text(text, encoding='utf-8', newline='\n')
    os.replace(part, Path(romfs) / PACKAGES)


def open_image(romfs):
    """The RomFS image of a romfs folder as a binary file, whichever way the folder holds it."""
    found = packages(romfs)
    if found is None:
        return (Path(romfs) / 'romfs.bin').open('rb')
    return io.BufferedReader(PackageImage(Path(romfs) / LIBRARY, found), 1 << 16)


def image_size(romfs):
    """The size of the image; OSError or PackageError when the folder has none that can be read."""
    with open_image(romfs) as image:
        return image.seek(0, os.SEEK_END)


def image_sha256(image, progress=None):
    """SHA-256 of an open PackageImage; progress(done, total) after each block."""
    h, buffer, done = hashlib.sha256(), bytearray(CHUNK), 0
    view = memoryview(buffer)
    image.seek(0)
    while n := image.readinto(buffer):
        h.update(view[:n])
        done += n
        if progress:
            progress(done, image.size)
    return h.hexdigest()


def adopt(romfs, library, paths, progress=None):
    """Make the romfs folder read the packages of paths: hash the whole image, list its files in index.json, and record
    the paths. Returns index.json's contents, which the caller compares with the hash it expects."""
    romfs = Path(romfs)
    with PackageImage(library, paths) as image:
        report = dict(status='pass', romfs_size=image.size, romfs_sha256=image_sha256(image, progress),
                      files=image.files(), integrity='SHA-256 of the image read from the packages')
    part = romfs / 'index.json.part'
    part.write_text(json.dumps(report, indent=2) + '\n')
    os.replace(part, romfs / 'index.json')
    write_packages(romfs, paths)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--romfs', type=Path, required=True, help='romfs folder of an install')
    ap.add_argument('--verify', action='store_true', help='hash the whole image and compare it with index.json')
    args = ap.parse_args()
    found = packages(args.romfs)
    print('romfs.bin' if found is None else '\n'.join(f'{n}: {p}' for n, p in found.items()))
    print(f'{image_size(args.romfs):,} bytes')
    if args.verify:
        with open_image(args.romfs) as image:
            digest = hashlib.sha256()
            while block := image.read(CHUNK):
                digest.update(block)
        ok = digest.hexdigest() == json.loads((args.romfs / 'index.json').read_text())['romfs_sha256']
        print('matches index.json' if ok else 'DIFFERS from index.json')
        sys.exit(not ok)


if __name__ == '__main__':
    main()
