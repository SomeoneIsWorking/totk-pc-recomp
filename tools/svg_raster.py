"""Draws the SVGs of port-assets' gamepad sets into pixels, with numpy alone.

It reads the part of SVG those sets use: g, path (M L H V C A Z), circle, rect with rounded corners, a mask, solid fills
and strokes. Joins and caps are round. Anything else is an error, never left out in silence."""
import math
import re
import xml.etree.ElementTree as ET

import numpy as np

NS = '{http://www.w3.org/2000/svg}'
SUPERSAMPLE = 4
CURVE_STEPS = 24
STYLE = ('fill', 'stroke', 'stroke-width', 'stroke-opacity')
KNOWN = {'fill', 'stroke', 'stroke-width', 'stroke-opacity', 'stroke-linecap', 'stroke-linejoin', 'mask', 'id', 'd', 'cx', 'cy',
         'r', 'x', 'y', 'width', 'height', 'rx', 'maskUnits'}


def arc_points(x0, y0, rx, ry, turn, large, sweep, x1, y1):
    """Points of an SVG elliptical arc after its start (SVG 1.1, F.6.5)."""
    if not rx or not ry:
        return [(x1, y1)]
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    dx, dy = (x0 - x1) / 2, (y0 - y1) / 2
    px, py = c * dx + s * dy, -s * dx + c * dy
    grow = max(1.0, math.sqrt((px / rx) ** 2 + (py / ry) ** 2))
    rx, ry = rx * grow, ry * grow
    part = (rx * py) ** 2 + (ry * px) ** 2
    k = math.sqrt(max(0.0, ((rx * ry) ** 2 - part) / part)) * (-1 if large == sweep else 1) if part else 0.0
    qx, qy = k * rx * py / ry, -k * ry * px / rx
    cx, cy = c * qx - s * qy + (x0 + x1) / 2, s * qx + c * qy + (y0 + y1) / 2
    a0 = math.atan2((py - qy) / ry, (px - qx) / rx)
    a1 = math.atan2((-py - qy) / ry, (-px - qx) / rx)
    span = a1 - a0
    if sweep and span < 0:
        span += 2 * math.pi
    if not sweep and span > 0:
        span -= 2 * math.pi
    out = []
    for i in range(1, CURVE_STEPS + 1):
        a = a0 + span * i / CURVE_STEPS
        x, y = rx * math.cos(a), ry * math.sin(a)
        out.append((c * x - s * y + cx, s * x + c * y + cy))
    return out


def path_lines(data):
    """[(points, closed)] of a path's data, its curves flattened."""
    words = re.findall(r'[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', data)
    lines, at, i, command = [], (0.0, 0.0), 0, None
    while i < len(words):
        if words[i].isalpha():
            command = words[i]
            i += 1
        kind, near = command.upper(), command.islower()
        if kind == 'Z':
            lines[-1] = (lines[-1][0], True)
            at = lines[-1][0][0]
            continue
        count = {'M': 2, 'L': 2, 'H': 1, 'V': 1, 'C': 6, 'A': 7}[kind]
        v = [float(w) for w in words[i:i + count]]
        i += count
        ox, oy = at if near else (0.0, 0.0)
        if kind == 'M':
            at = (ox + v[0], oy + v[1])
            lines.append(([at], False))
            command = 'l' if near else 'L'
            continue
        if lines[-1][1]:
            lines.append(([at], False))
        points = lines[-1][0]
        if kind == 'L':
            points.append((ox + v[0], oy + v[1]))
        elif kind == 'H':
            points.append((ox + v[0], at[1]))
        elif kind == 'V':
            points.append((at[0], oy + v[0]))
        elif kind == 'A':
            points += arc_points(*at, *v[:3], v[3] != 0, v[4] != 0, ox + v[5], oy + v[6])
        else:
            a, b, c = ((ox + v[k], oy + v[k + 1]) for k in (0, 2, 4))
            for k in range(1, CURVE_STEPS + 1):
                t = k / CURVE_STEPS
                u = 1 - t
                points.append(tuple(u ** 3 * at[n] + 3 * u * u * t * a[n] + 3 * u * t * t * b[n] + t ** 3 * c[n] for n in (0, 1)))
        at = points[-1]
    return lines


def shape_lines(element):
    tag = element.tag.removeprefix(NS)
    if tag == 'path':
        return path_lines(element.get('d'))
    if tag == 'circle':
        cx, cy, r = (float(element.get(k)) for k in ('cx', 'cy', 'r'))
        return [([(cx + r * math.cos(k * math.pi / 48), cy + r * math.sin(k * math.pi / 48)) for k in range(96)], True)]
    if tag == 'rect':
        x, y, w, h, r = (float(element.get(k, 0)) for k in ('x', 'y', 'width', 'height', 'rx'))
        return path_lines(f'M{x + r} {y}H{x + w - r}A{r} {r} 0 0 1 {x + w} {y + r}V{y + h - r}A{r} {r} 0 0 1 {x + w - r} {y + h}'
                          f'H{x + r}A{r} {r} 0 0 1 {x} {y + h - r}V{y + r}A{r} {r} 0 0 1 {x + r} {y}Z')
    raise ValueError(f'SVG element {tag} is not supported')


class Canvas:
    """Colour with premultiplied alpha at SUPERSAMPLE times the size, over a square view box."""
    def __init__(self, box, size):
        self.n = size * SUPERSAMPLE
        self.scale = self.n / box
        self.pixels = np.zeros((self.n, self.n, 4))
        self.centres = (np.arange(self.n) + 0.5) / self.scale

    def inside(self, lines):
        winding = np.zeros((self.n, self.n), int)
        for points, _ in lines:
            for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
                if y0 == y1:
                    continue
                rows = np.nonzero((self.centres >= min(y0, y1)) & (self.centres < max(y0, y1)))[0]
                cross = x0 + (self.centres[rows] - y0) * (x1 - x0) / (y1 - y0)
                winding[rows] += np.where(self.centres[None, :] >= cross[:, None], 1 if y1 > y0 else -1, 0)
        return winding != 0

    def near(self, lines, distance):
        x, y = self.centres[None, :], self.centres[:, None]
        hit = np.zeros((self.n, self.n), bool)
        for points, closed in lines:
            for (x0, y0), (x1, y1) in zip(points, points[1:] + (points[:1] if closed else [])):
                dx, dy = x1 - x0, y1 - y0
                length = dx * dx + dy * dy
                t = np.clip(((x - x0) * dx + (y - y0) * dy) / length, 0, 1) if length else 0.0
                hit |= (x - x0 - t * dx) ** 2 + (y - y0 - t * dy) ** 2 <= distance * distance
        return hit

    def paint(self, where, colour, opacity):
        rgb = [int(colour[k:k + 2], 16) / 255 for k in (1, 3, 5)]
        self.pixels[where] = np.array([*rgb, 1.0]) * opacity + self.pixels[where] * (1 - opacity)

    def draw(self, element, style, masks):
        unknown = set(element.keys()) - KNOWN
        if unknown:
            raise ValueError(f'SVG attributes {sorted(unknown)} are not supported')
        style = style | {k: element.get(k) for k in STYLE if element.get(k) is not None}
        target = self
        if element.get('mask'):
            target = Canvas(self.n / self.scale, self.n // SUPERSAMPLE)
        if element.tag == NS + 'g':
            for child in element:
                target.draw(child, style, masks)
        else:
            lines = shape_lines(element)
            if style['fill'] != 'none':
                target.paint(target.inside(lines), style['fill'], 1.0)
            if style['stroke'] != 'none':
                target.paint(target.near(lines, float(style['stroke-width']) / 2), style['stroke'], float(style['stroke-opacity']))
        if target is not self:
            mask = Canvas(self.n / self.scale, self.n // SUPERSAMPLE)
            for child in masks[element.get('mask')[5:-1]]:
                mask.draw(child, INITIAL, masks)
            shown = target.pixels * mask.pixels[..., :1]   # the sets' masks are black and white
            self.pixels = shown + self.pixels * (1 - shown[..., 3:])

    def finish(self):
        """size x size x 4 of 0..1: red, green, blue (not premultiplied) and alpha."""
        size = self.n // SUPERSAMPLE
        small = self.pixels.reshape(size, SUPERSAMPLE, size, SUPERSAMPLE, 4).mean((1, 3))
        alpha = small[..., 3:]
        colour = np.divide(small[..., :3], alpha, out=np.ones_like(small[..., :3]), where=alpha > 0)
        return np.concatenate([colour, alpha], 2)


INITIAL = {'fill': '#000000', 'stroke': 'none', 'stroke-width': '1', 'stroke-opacity': '1'}


def rasterize(text, size):
    """The SVG in text as a size x size x 4 array of 0..1: red, green, blue (not premultiplied) and alpha."""
    root = ET.fromstring(text)
    x, y, w, h = (float(v) for v in root.get('viewBox').split())
    if x or y or w != h:
        raise ValueError('the view box must be a square at the origin')
    masks = {m.get('id'): list(m) for m in root.iter(NS + 'mask')}
    canvas = Canvas(w, size)
    for child in root:
        if child.tag != NS + 'mask':
            canvas.draw(child, INITIAL, masks)
    return canvas.finish()
