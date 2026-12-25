// The game's RomFS image: the player's own XCI or NSP and update NSP read in place, or an extracted romfs.bin.
//
// <romfs>/packages.txt (tools/package_image.py) names the packages, one "game=", "update=" and "keys=" line each with
// an absolute path. Without that file the image is <romfs>/romfs.bin, which setups of compressed games (NSZ, XCZ) make.
#pragma once
#include <stdint.h>

#include "platform/platform.h"

// Opens the image of the romfs folder dir. On failure 0, with a sentence for the player in why; *packages is 1 when a
// package or the key file cannot be read, which the setup window can put right.
int romfs_image_open(const char *dir, char *why, uint32_t cap, int *packages);
uint64_t romfs_image_size(void);
// Bytes read at off, 0 at or past the end, -1 on an I/O error, -2 when buf is not writable. Any thread.
int64_t romfs_image_read(void *buf, uint32_t n, uint64_t off);
// What a start remembers the image by: another file, or a changed one, gives another identity.
int romfs_image_id(PlatFileId *id);
// A read-only view of the whole image, NULL when it is read from packages.
const void *romfs_image_map(void);
// The file the image comes from, for messages: romfs.bin or the game's package.
const char *romfs_image_file(void);
