// See romfs_image.h.
#include "romfs_image.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "third_party/switch-package-reader/src/switch_package.h"

#define TOTK_APPLICATION 0x0100F2C0115B6000ull

static char file[2048];            // romfs.bin, or the game's package
static PlatFile *image;            // the same file
static PlatFile *update;           // the update's package, NULL with romfs.bin
static SwitchPackage *package;     // NULL with romfs.bin

// The value of the line "name=value" of text into out; 0 when there is none.
static int line_value(const char *text, const char *name, char *out, size_t cap) {
    size_t n = strlen(name);
    for (const char *line = text; line; line = strchr(line, '\n') ? strchr(line, '\n') + 1 : NULL) {
        if (strncmp(line, name, n) || line[n] != '=') continue;
        size_t len = strcspn(line + n + 1, "\r\n");
        if (!len || len >= cap) return 0;
        memcpy(out, line + n + 1, len);
        out[len] = 0;
        return 1;
    }
    return 0;
}

static int open_packages(const char *text, char *why, uint32_t cap) {
    static char update_file[2048], keys[2048];
    if (!line_value(text, "game", file, sizeof file) || !line_value(text, "update", update_file, sizeof update_file) ||
        !line_value(text, "keys", keys, sizeof keys)) {
        snprintf(why, cap, "romfs/packages.txt does not name the game, its update and the key file.");
        return 0;
    }
    SwitchPackagePaths paths = {.game = file, .update = update_file, .keys = keys, .application = TOTK_APPLICATION};
    package = switch_package_open(&paths, why, cap);
    if (!package) return 0;
    image = plat_file_open(file);
    update = plat_file_open(update_file);
    if (image && update) return 1;
    snprintf(why, cap, "The game's package or its update cannot be opened.");
    return 0;
}

int romfs_image_open(const char *dir, char *why, uint32_t cap, int *packages) {
    char list[2100];
    uint64_t n = 0;
    snprintf(list, sizeof list, "%s/packages.txt", dir);
    uint8_t *raw = plat_file_exists(list) ? plat_file_read(list, &n) : NULL;
    *packages = raw != NULL;
    if (raw) {
        char *text = malloc((size_t)n + 1);
        if (text) memcpy(text, raw, (size_t)n), text[n] = 0;
        int ok = text && open_packages(text, why, cap);
        free(text);
        free(raw);
        return ok;
    }
    if (snprintf(file, sizeof file, "%s/romfs.bin", dir) < (int)sizeof file) image = plat_file_open(file);
    if (!image) snprintf(why, cap, "RomFS image %s missing; run the setup again or set TOTK_ROMFS", file);
    return image != NULL;
}

uint64_t romfs_image_size(void) {
    PlatFileId id;
    if (package) return switch_package_size(package);
    return plat_file_id(image, &id) ? id.size : 0;
}

int64_t romfs_image_read(void *buf, uint32_t n, uint64_t off) {
    return package ? switch_package_read(package, buf, n, off) : plat_file_pread(image, buf, n, off);
}

int romfs_image_id(PlatFileId *id) {
    PlatFileId second;
    if (!plat_file_id(image, id)) return 0;
    if (!package) return 1;
    if (!plat_file_id(update, &second)) return 0;
    id->size = switch_package_size(package);
    id->create_time ^= second.file_id ^ second.write_time ^ second.size;
    return 1;
}

const void *romfs_image_map(void) { return package ? NULL : plat_file_map(image); }

const char *romfs_image_file(void) { return file; }
