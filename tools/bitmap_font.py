"""Writes a colour bitmap font the game's nn::font loads (ResFont): a BFFNT whose sheet is an RGBA8 texture in a BNTX.

The layouts below are those the game reads (1.4.3 main: SetResource 0x10bfc60, FindGlyphIndex 0x10c0220, MakeGlyph
0x10c0480, the texture 0x10c0858) and those of its own BNTX files."""
import struct

import numpy as np

RGBA8_UNORM = 0xb01
GOB_BYTES, GOB_ROWS = 64, 8
BLOCK_GOBS_LOG2 = 4
PAGE = 0x1000
OWN_COLOUR = 0x10   # the sheet format (the loader takes 0 to 0x13): letters take only the alpha of the text (patch set bitmap_font)


def align(n, to):
    return (n + to - 1) // to * to


def block_linear(pixels):
    """pixels (height, width, 4 bytes) as the Tegra X1 stores them: GOBs of 64 bytes x 8 rows, 16 to a block."""
    height, width, _ = pixels.shape
    block = 1 << BLOCK_GOBS_LOG2
    stride, rows = align(width * 4, GOB_BYTES), align(height, GOB_ROWS * block)
    out = np.zeros(stride * rows, np.uint8)
    x, y = np.meshgrid(np.arange(width * 4), np.arange(height))
    at = ((y // (GOB_ROWS * block)) * 512 * block * (stride // GOB_BYTES) + (x // 64) * 512 * block
          + (y % (GOB_ROWS * block)) // 8 * 512 + (x % 64) // 32 * 256 + (y % 8) // 2 * 64 + (x % 32) // 16 * 32 + y % 2 * 16
          + x % 16)
    out[at] = pixels.reshape(height, width * 4)
    return out.tobytes()


def colour_bytes(pixels):
    return (pixels * 255 + 0.5).astype(np.uint8)


def paint_bntx(data, base, end, pictures):
    """The BNTX at data[base:end] with the image of each texture of pictures (name without the ^ suffix -> square pixels of
    0..1) replaced by an RGBA8 one, stored after the images it has."""
    blob = bytearray(data[base:end])
    count, table = struct.unpack_from('<IQ', blob, 0x24)
    brtd = struct.unpack_from('<Q', blob, 0x30)[0]
    rlt = struct.unpack_from('<I', blob, 0x18)[0]
    tail = blob[rlt:]
    image_end = align(brtd + struct.unpack_from('<Q', blob, brtd + 8)[0], 0x200)
    out = blob[:image_end] + bytes(max(0, image_end - len(blob)))
    left = dict(pictures)
    for k in range(count):
        info = struct.unpack_from('<Q', blob, table + 8 * k)[0]
        at = struct.unpack_from('<Q', blob, info + 0x60)[0]
        name = blob[at + 2:at + 2 + struct.unpack_from('<H', blob, at)[0]].decode().split('^')[0]
        if name not in left:
            continue
        pixels = left.pop(name)
        assert struct.unpack_from('<H', blob, info + 0x16)[0] == 1, f'{name}: has mip levels'
        image = block_linear(colour_bytes(pixels))
        struct.pack_into('<I', out, info + 0x1c, RGBA8_UNORM)
        struct.pack_into('<II', out, info + 0x24, pixels.shape[1], pixels.shape[0])
        struct.pack_into('<I', out, info + 0x34, BLOCK_GOBS_LOG2)
        struct.pack_into('<II4B', out, info + 0x50, len(image), 0x200, 2, 3, 4, 5)
        struct.pack_into('<Q', out, struct.unpack_from('<Q', blob, info + 0x70)[0], len(out))
        out += image + bytes(-len(image) % 0x200)
    assert not left, f'not in the texture list: {sorted(left)}'
    struct.pack_into('<Q', out, brtd + 8, len(out) - brtd)
    out += bytes(-len(out) % PAGE)
    assert tail[:4] == b'_RLT' and struct.unpack_from('<Q', blob, brtd + 8)[0] == struct.unpack_from('<I', tail, 0x10 + 0x18 + 0xc)[0]
    struct.pack_into('<I', tail, 4, len(out))
    struct.pack_into('<I', tail, 0x10 + 0x18 + 0xc, struct.unpack_from('<Q', out, brtd + 8)[0])
    struct.pack_into('<I', out, 0x18, len(out))
    out += tail
    struct.pack_into('<I', out, 0x1c, len(out))
    return bytes(out)


def bntx(name, pixels):
    """A BNTX with one texture, pixels (height, width, 4 bytes)."""
    height, width, _ = pixels.shape
    image = block_linear(pixels)
    strings = bytearray(b'\0\0\0\0')
    name_at = len(strings)
    strings += struct.pack('<H', len(name)) + name.encode() + b'\0'
    strings += bytes(-len(strings) % 8)
    table = 0x198
    str_at = table + 8
    str_size = 0x14 + len(strings)
    dic_at = align(str_at + str_size, 8)
    dic_size = 8 + 2 * 16
    brti = align(dic_at + dic_size, 8)
    brtd = align(brti + 0x2a8 + 0x10, PAGE) - 0x10
    rlt = align(brtd + 0x10 + len(image), PAGE)
    empty, text = str_at + 0x14, str_at + 0x14 + name_at
    out = bytearray(rlt)
    struct.pack_into('<4sIIHBBIHHI', out, 0, b'BNTX', 0, 0x00040100, 0xfeff, 0x0c, 0x40, text + 2, 0, str_at, rlt)
    struct.pack_into('<4sIQQQQ', out, 0x20, b'NX  ', 1, table, brtd, dic_at, 0x58)
    struct.pack_into('<Q', out, table, brti)
    struct.pack_into('<4sIIII', out, str_at, b'_STR', dic_at - str_at, dic_at - str_at, 0, 1)
    out[empty:empty + len(strings)] = strings
    last = name.encode()[-1]
    bit = (last & -last).bit_length() - 1   # the lowest bit in which the name differs from the empty one
    struct.pack_into('<4sIiHHQiHHQ', out, dic_at, b'_DIC', 1, -1, 1, 0, empty, bit, 0, 1, text)
    struct.pack_into('<4sIIIBBHHHIIIIIIIII', out, brti, b'BRTI', 0x2a8, 0x2a8, 0, 9, 2, 0, 0, 1, 1, RGBA8_UNORM, 0x20, width, height, 1, 1,
                     BLOCK_GOBS_LOG2, 0x00010007)
    struct.pack_into('<II4BI', out, brti + 0x50, len(image), 0x200, 2, 3, 4, 5, 1)   # red, green, blue, alpha; two dimensions
    struct.pack_into('<QQQQQQQQ', out, brti + 0x60, text, 0x20, brti + 0x2a0, 0, brti + 0xa0, brti + 0x1a0, 0, 0)
    struct.pack_into('<Q', out, brti + 0x2a0, brtd + 0x10)
    struct.pack_into('<4sIQ', out, brtd, b'BRTD', 0, 0x10 + len(image))
    out[brtd + 0x10:brtd + 0x10 + len(image)] = image
    # the pointers to relocate: (offset, structures, pointers each, words between), of the headers and of the image data
    headers = [(0x28, 1, 1, 0), (0x38, 1, 2, 0), (table, 1, 1, 0), (dic_at + 0x10, 2, 1, 1), (brti + 0x60, 1, 3, 0), (brti + 0x80, 1, 2, 0)]
    data = [(0x30, 1, 1, 0), (brti + 0x2a0, 1, 1, 0)]
    out += struct.pack('<4sIII', b'_RLT', rlt, 2, 0)
    out += struct.pack('<QIIII', 0, 0, brti + 0x2a8, 0, len(headers))
    out += struct.pack('<QIIII', 0, brtd, 0x10 + len(image), len(headers), len(data))
    for entry in headers + data:
        out += struct.pack('<IHBB', *entry)
    struct.pack_into('<I', out, 0x1c, len(out))
    return bytes(out)


def bffnt(glyphs, codes, width, height, ascent, base_line, own_colour=False, sheet_width=512):
    """The font file. glyphs: [(left, advance, pixels)], pixels (rows, columns, 4) of 0..1 with the base line under
    row base_line, all of one number of rows; the first is drawn for a code the font lacks. codes: code point -> index in glyphs.
    own_colour: the text's colour does not tint the pictures."""
    rows = glyphs[0][2].shape[0]
    cell = max(g[2].shape[1] for g in glyphs)
    across = (sheet_width - 1) // (cell + 1)
    down = -(-len(glyphs) // across)
    sheet_height = 1 << (down * (rows + 1)).bit_length()
    sheet = np.zeros((sheet_height, sheet_width, 4))
    sheet[..., :3] = 1
    for i, (_, _, pixels) in enumerate(glyphs):
        x, y = i % across * (cell + 1) + 1, i // across * (rows + 1) + 1
        sheet[y:y + rows, x:x + pixels.shape[1]] = pixels
    texture = bntx('External', colour_bytes(sheet[::-1]))   # a font's sheet is stored bottom row first (1.4.3 main 0x10b75cc)
    head = 0x14
    tglp = head + 0x20
    sheet_at = PAGE
    cwdh = align(sheet_at + len(texture), 4)
    widths = b''.join(struct.pack('<bBB', left, pixels.shape[1], advance) for left, advance, pixels in glyphs)
    cwdh_size = align(0x10 + len(widths), 4)
    cmap = cwdh + cwdh_size
    listed = b''.join(struct.pack('<IHH', code, index, 0) for code, index in sorted(codes.items()))
    cmap_size = 0x1c + len(listed)
    out = bytearray(cmap + cmap_size)
    struct.pack_into('<4sHHIIHH', out, 0, b'FFNT', 0xfeff, head, 0x04010000, len(out), 4, 0)
    struct.pack_into('<4sIBBBBhHbBBBIII', out, head, b'FINF', 0x20, 1, height, width, ascent, height, 0, *widths_of(glyphs[0]), 1,
                     tglp + 8, cwdh + 8, cmap + 8)
    struct.pack_into('<4sIBBBBIhHHHHHI', out, tglp, b'TGLP', cwdh - tglp, cell, rows, 1, cell, len(texture), base_line, OWN_COLOUR if own_colour else 0, across, down,
                     sheet_width, sheet_height, sheet_at)
    out[sheet_at:sheet_at + len(texture)] = texture
    struct.pack_into('<4sIHHI', out, cwdh, b'CWDH', cwdh_size, 0, len(glyphs) - 1, 0)
    out[cwdh + 0x10:cwdh + 0x10 + len(widths)] = widths
    struct.pack_into('<4sIIIHHIHH', out, cmap, b'CMAP', cmap_size, 0, 0xffffffff, 2, 0, 0, len(codes), 0)
    out[cmap + 0x1c:] = listed
    return bytes(out)


def widths_of(glyph):
    left, advance, pixels = glyph
    return left, pixels.shape[1], advance


def line_offset(fcpx, font):
    """How far the BFCPX, which names the outline font <font> alone, puts its letters above the line (negative: below)."""
    assert fcpx[:4] == b'FCPX' and struct.unpack_from('<I', fcpx, 0x24)[0] == 1, 'not a composite of one font'
    name, _, offset = struct.unpack_from('<IHh', fcpx, 0x44)
    assert fcpx[0x18 + name:fcpx.index(0, 0x18 + name)].decode() == font, f'the composite does not name {font}'
    return offset


def composite(font):
    """A BFCPX that names one bitmap font, font/<font> of the same archive (the game's loader, 1.4.3 main 0xc64144)."""
    name = font.encode() + b'\0'
    name += bytes(-len(name) % 4)
    return struct.pack('<4sHHIIIII', b'FCPX', 0xfeff, 0x14, 0x09030000, 0x1c + len(name), 1, 0, 8) + name
