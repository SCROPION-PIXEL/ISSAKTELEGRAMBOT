"""Dark Telegram panel images used by Group Pulse command replies."""

from __future__ import annotations

from io import BytesIO
import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from currency import currency_label


WIDTH = 1080

# Every bot reply shares a high-contrast black and graphite identity. The first
# three places are intentionally special: their panels use real gold, silver,
# and bronze finishes inspired by the supplied metal reference backgrounds.
BACKGROUND = "#020202"
CARD = "#080808"
CARD_ALT = "#121212"
SURFACE = "#101010"
TEXT = "#F5F5F5"
MUTED = "#A3A3A3"
ACCENT = "#FFFFFF"
SECONDARY = "#B8B8B8"
LINE = "#303030"
FRAME = "#737373"

METALS = {
    1: {
        "name": "GOLD",
        "main": "#DFA72F",
        "light": "#FFF4B0",
        "shadow": "#674000",
        "ink": "#1C1100",
    },
    2: {
        "name": "SILVER",
        "main": "#BFC6CB",
        "light": "#F7F8F8",
        "shadow": "#363C41",
        "ink": "#121619",
    },
    3: {
        "name": "BRONZE",
        "main": "#B96C31",
        "light": "#FFD0A0",
        "shadow": "#5A290A",
        "ink": "#1A0A02",
    },
}


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Use a readable system font on Windows or common Linux servers."""
    names = (
        ("C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf")
        if bold
        else ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf")
    ) + (
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",)
        if bold
        else ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",)
    )
    for name in names:
        if Path(name).is_file():
            return ImageFont.truetype(name, size=size)
    # Pillow's scalable fallback must retain the requested size on minimal hosts.
    return ImageFont.load_default(size=size)


def _text_width(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    return draw.textlength(text, font=font)


def _trim(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    if text.endswith(" ★"):
        return _trim(draw, text[:-2], font, max_width - _text_width(draw, " ★", font)) + " ★"
    if _text_width(draw, text, font) <= max_width:
        return text
    suffix = "…"
    while text and _text_width(draw, text + suffix, font) > max_width:
        text = text[:-1]
    return text + suffix


def _ranking_label(entry):
    name = f"@{entry['username']}" if entry.get("username") else entry.get("display_name", "Member")
    return name + (" ★" if entry.get("supporter") else "")


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        words = paragraph.split() or [""]
        line = ""
        for word in words:
            candidate = f"{line} {word}".strip()
            if line and _text_width(draw, candidate, font) > max_width:
                lines.append(line)
                line = word
            else:
                line = candidate
        lines.append(line)
    return lines


def _bezier(
    start: tuple[float, float],
    control_one: tuple[float, float],
    control_two: tuple[float, float],
    end: tuple[float, float],
    steps: int = 42,
) -> list[tuple[int, int]]:
    """Return points for a smooth cubic curve without adding another dependency."""
    points: list[tuple[int, int]] = []
    for index in range(steps + 1):
        t = index / steps
        inverse = 1 - t
        x = (
            inverse**3 * start[0]
            + 3 * inverse**2 * t * control_one[0]
            + 3 * inverse * t**2 * control_two[0]
            + t**3 * end[0]
        )
        y = (
            inverse**3 * start[1]
            + 3 * inverse**2 * t * control_one[1]
            + 3 * inverse * t**2 * control_two[1]
            + t**3 * end[1]
        )
        points.append((round(x), round(y)))
    return points


def _marble_ribbon(
    layer: Image.Image,
    points: list[tuple[int, int]],
    *,
    width: int = 18,
) -> None:
    """Paint layered grayscale arcs that read like sculpted black marble."""
    ribbon = ImageDraw.Draw(layer)
    ribbon.line(points, fill=(40, 40, 40, 155), width=width * 5, joint="curve")
    ribbon.line(points, fill=(84, 84, 84, 165), width=width * 3, joint="curve")
    ribbon.line(points, fill=(14, 14, 14, 235), width=width * 2, joint="curve")
    ribbon.line(points, fill=(144, 144, 144, 160), width=max(2, width // 2), joint="curve")
    ribbon.line(points, fill=(29, 29, 29, 230), width=max(1, width // 5), joint="curve")


def _monochrome_background(height: int) -> Image.Image:
    """Create an obsidian field with restrained layered marble waves."""
    image = Image.new("RGBA", (WIDTH, height), BACKGROUND)
    atmosphere = Image.new("RGBA", image.size, (0, 0, 0, 0))
    glow = ImageDraw.Draw(atmosphere)
    glow.ellipse((-250, -150, 420, 340), fill=(135, 135, 135, 27))
    glow.ellipse((WIDTH - 290, height - 290, WIDTH + 130, height + 100), fill=(122, 122, 122, 22))
    image = Image.alpha_composite(image, atmosphere.filter(ImageFilter.GaussianBlur(110)))

    ribbons = Image.new("RGBA", image.size, (0, 0, 0, 0))
    _marble_ribbon(ribbons, _bezier((-130, 124), (236, -46), (-72, 330), (102, 510)), width=20)
    _marble_ribbon(ribbons, _bezier((WIDTH + 105, 74), (770, 8), (1120, 330), (894, 500)), width=17)
    _marble_ribbon(ribbons, _bezier((-120, height - 64), (240, height - 278), (148, height + 102), (430, height + 42)), width=16)
    _marble_ribbon(ribbons, _bezier((WIDTH + 84, height - 212), (804, height - 342), (1042, height + 72), (662, height + 48)), width=19)
    image = Image.alpha_composite(image, ribbons.filter(ImageFilter.GaussianBlur(12)))
    image = Image.alpha_composite(image, ribbons)
    return image


class CoinDraw(ImageDraw.ImageDraw):
    """Render static BAN coins in existing image panels; keep all metric keys intact."""
    def textlength(self, text, *args, **kwargs):
        text = currency_label(text, "₿")
        width = super().textlength(text, *args, **kwargs)
        if "₿" in text:
            font = kwargs.get("font") or (args[0] if args else None) or _font(18)
            width += text.count("₿") * (getattr(font, "size", 18) - super().textlength("₿", font=font))
        if "★" in text:
            font = kwargs.get("font") or (args[0] if args else None) or _font(18)
            width += text.count("★") * (getattr(font, "size", 18) - super().textlength("★", font=font))
        return width

    def text(self, xy, text, fill=None, font=None, *args, **kwargs):
        text = currency_label(text, "₿")
        if "★" in text and not kwargs.get("anchor") and "\n" not in text:
            x, y = xy
            font = font or _font(18)
            size = getattr(font, "size", 18)
            for index, part in enumerate(text.split("★")):
                if index:
                    vertices = []
                    for point in range(10):
                        angle = -math.pi / 2 + point * math.pi / 5
                        radius = size * (.48 if point % 2 == 0 else .21)
                        vertices.append((x + size / 2 + math.cos(angle) * radius, y + size * .65 + math.sin(angle) * radius))
                    self.polygon(vertices, fill=fill)
                    x += size
                self.text((x, y), part, fill, font, *args, **kwargs)
                x += self.textlength(part, font=font)
            return
        if "₿" not in text or kwargs.get("anchor") or "\n" in text:
            return super().text(xy, text, fill, font, *args, **kwargs)
        x, y = xy
        font = font or _font(18)
        for index, part in enumerate(text.split("₿")):
            if index:
                width = getattr(font, "size", 18)
                # Currency marker shares the glyph advance so existing alignment
                # and truncation remain stable. Static images cannot animate.
                diameter = max(8, width - 1)
                top = y + max(0, getattr(font, "size", 18) * .15)
                self.ellipse((x, top, x + diameter, top + diameter), fill="#000000", outline="#FFFFFF", width=max(1, round(diameter / 14)))
                glyph_font = _font(max(6, round(diameter * .70)), bold=True)
                super().text((x + diameter / 2, top + diameter / 2), "₿", fill="#FFFFFF", font=glyph_font, anchor="mm")
                x += width
            super().text((x, y), part, fill, font, *args, **kwargs)
            x += super().textlength(part, font=font)


def _canvas(height: int, width: int = WIDTH) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = _monochrome_background(height)
    if width != WIDTH:
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    frame_glow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(frame_glow)
    glow_draw.rounded_rectangle((35, 27, width - 35, height - 27), radius=31, outline=(210, 210, 210, 115), width=7)
    image = Image.alpha_composite(image, frame_glow.filter(ImageFilter.GaussianBlur(13))).convert("RGB")
    draw = CoinDraw(image)
    # A crisp white display frame keeps every command legible on Telegram's dark UI.
    draw.rounded_rectangle((36, 28, width - 36, height - 28), radius=30, fill=CARD, outline=ACCENT, width=2)
    draw.rounded_rectangle((46, 38, width - 46, height - 38), radius=24, outline=FRAME, width=1)
    draw.rounded_rectangle((58, 60, 66, 184), radius=4, fill=ACCENT)
    for index, (x, y, radius) in enumerate(((88, 46, 4), (width - 94, 62, 3), (width - 76, height - 64, 4), (82, height - 78, 3))):
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=ACCENT if index % 2 == 0 else SECONDARY)
    return image, draw


def _rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[index : index + 2], 16) for index in (0, 2, 4))


def _blend(left: tuple[int, int, int], right: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    amount = max(0.0, min(1.0, amount))
    return tuple(round(start + (end - start) * amount) for start, end in zip(left, right))


@lru_cache(maxsize=32)
def _metal_texture(width: int, height: int, rank: int) -> Image.Image:
    """Build a reusable brushed metal surface, avoiding temporary image-file assets."""
    metal = METALS[rank]
    shadow, main, light = _rgb(metal["shadow"]), _rgb(metal["main"]), _rgb(metal["light"])
    texture = Image.new("RGB", (width, height), shadow)
    draw = ImageDraw.Draw(texture)
    denominator = max(1, width - 1)
    for x in range(width):
        position = x / denominator
        if rank == 1:
            # Warm central gold reflection, with softer light at both edges.
            sheen = 0.68 * math.exp(-((position - 0.54) / 0.23) ** 2)
            sheen += 0.14 * math.exp(-((position - 0.10) / 0.13) ** 2)
        elif rank == 2:
            # Silver's darker core and mirror-like bands echo the supplied reference.
            sheen = 0.46 * math.exp(-((position - 0.18) / 0.12) ** 2)
            sheen += 0.46 * math.exp(-((position - 0.86) / 0.13) ** 2)
            sheen += 0.08
        else:
            # Copper/bronze gets a wider, warmer reflection rather than a flat orange fill.
            sheen = 0.44 * math.exp(-((position - 0.66) / 0.27) ** 2)
            sheen += 0.17 * math.exp(-((position - 0.16) / 0.16) ** 2)
        base = _blend(shadow, main, 0.58 + 0.12 * math.sin(position * math.pi * 4 + rank))
        colour = _blend(base, light, sheen)
        draw.line((x, 0, x, height), fill=colour)

    grain = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    grain_draw = ImageDraw.Draw(grain)
    for y in range(0, height, 3):
        pulse = math.sin(y * 0.67 + rank * 1.9) + math.sin(y * 0.13 + rank)
        alpha = min(34, 10 + int(abs(pulse) * 12))
        shade = (255, 255, 255, alpha) if pulse > 0 else (0, 0, 0, alpha)
        grain_draw.line((0, y, width, y), fill=shade, width=1)
    return Image.alpha_composite(texture.convert("RGBA"), grain).convert("RGB")


def _paste_metal_texture(
    image: Image.Image, box: tuple[int | float, int | float, int | float, int | float], rank: int, radius: int
) -> None:
    """Paste a rank-specific metal background through a rounded clipping mask."""
    left, top, right, bottom = (round(value) for value in box)
    width, height = right - left + 1, bottom - top + 1
    if width <= 0 or height <= 0:
        return
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    image.paste(_metal_texture(width, height, rank), (left, top), mask)


def _header(draw: ImageDraw.ImageDraw, title: str, subtitle: str, width: int = WIDTH) -> int:
    product_font = _font(20, bold=True)
    title_font = _font(39, bold=True)
    subtitle_font = _font(19)
    draw.text((88, 66), "GROUP PULSE  /  COMMAND CENTRE", fill=ACCENT, font=product_font)
    draw.text((88, 106), title.upper(), fill=TEXT, font=title_font)
    draw.text((88, 158), subtitle, fill=MUTED, font=subtitle_font)
    draw.line((88, 206, width - 88, 206), fill=LINE, width=2)
    return 238


def _output(image: Image.Image, filename: str = "group-pulse-panel.png") -> BytesIO:
    stream = BytesIO()
    image.save(stream, format="PNG", optimize=True)
    stream.seek(0)
    stream.name = filename
    return stream


def _circle_photo(image, x, y, size, photo):
    """Paste only inside an existing circle, leaving all other pixels untouched."""
    if not photo:
        return False
    try:
        with Image.open(BytesIO(photo)) as source:
            fitted = ImageOps.fit(source.convert('RGB'), (size, size), method=Image.Resampling.LANCZOS)
        mask = Image.new('L', (size, size), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
        image.paste(fitted, (int(x), int(y)), mask)
        return True
    except (OSError, ValueError):
        return False


def _row_avatar(image, draw, x, y, size, entry, avatars):
    if _circle_photo(image, x, y, size, (avatars or {}).get(entry.get('user_id'))):
        return
    draw.ellipse((x, y, x + size - 1, y + size - 1), fill='#202020')
    initial = (entry.get('display_name') or entry.get('username') or 'Member').strip()[:1].upper() or 'M'
    font = _font(max(10, size // 2), bold=True)
    box = draw.textbbox((0, 0), initial, font=font)
    draw.text((x + (size - _text_width(draw, initial, font)) / 2, y + (size - (box[3] - box[1])) / 2 - box[1]), initial, fill=TEXT, font=font)


def command_panel_avatar(panel, display_name, photo=None):
    """Add a header portrait without resizing the panel or moving its text."""
    panel.seek(0)
    with Image.open(panel) as source:
        image = source.convert('RGB')
    draw = CoinDraw(image)
    x, y, size = WIDTH - 168, 86, 70
    if getattr(panel, 'header_title_width', 0) > x - 100:
        x, y, size = WIDTH - 130, 56, 36
    _row_avatar(image, draw, x, y, size, {'user_id': 1, 'display_name': display_name}, {1: photo} if photo else {})
    return _output(image, 'group-pulse-details.png')


def _readable_balance_board(subtitle, entries, current_user_id, animated, avatars=None):
    """Size text for Telegram's scaled chat preview, not only the source PNG."""
    visible = entries[:10]
    height = 254 + max(1, len(visible)) * 60
    image, draw = _canvas(height)
    draw.text((88, 68), "LEADERBOARD", fill=TEXT, font=_font(42, bold=True))
    draw.text((88, 122), _trim(draw, subtitle, _font(22), 740), fill=SECONDARY, font=_font(22))
    draw.line((88, 160, WIDTH - 88, 160), fill=LINE, width=2)
    positions = [(WIDTH - 164, 76, 66)]
    draw.text((92, 177), "#", fill=SECONDARY, font=_font(20, bold=True))
    draw.text((160, 177), "MEMBER", fill=SECONDARY, font=_font(20, bold=True))
    draw.text((828, 177), "BALANCE", fill=SECONDARY, font=_font(20, bold=True))
    y = 216
    if not visible:
        draw.text((92, y + 8), "No balances recorded yet.", fill=TEXT, font=_font(32))
    for rank, entry in enumerate(visible, start=1):
        metal = METALS.get(rank)
        selected = entry.get("user_id") == current_user_id
        if metal:
            _paste_metal_texture(image, (70, y, WIDTH - 70, y + 50), rank, radius=10)
            ink = metal['ink']
        else:
            draw.rounded_rectangle((70, y, WIDTH - 70, y + 50), radius=10, fill=CARD_ALT if selected else CARD, outline=ACCENT if selected else FRAME, width=1)
            ink = TEXT
        draw.text((92, y + 8), str(rank), fill=ink, font=_font(29, bold=True))
        value = f"{entry['points']:,.2f}".rstrip("0").rstrip(".")
        value_font = _font(34, bold=True)
        # Long balances must not collide with a member's name or supporter star.
        while _text_width(draw, value, value_font) > 245 and value_font.size > 24:
            value_font = _font(value_font.size - 2, bold=True)
        value_x = 934 - _text_width(draw, value, value_font)
        name_font = _font(34, bold=True)
        name = _trim(draw, _ranking_label(entry), name_font, min(585, value_x - 180))
        draw.text((160, y + 8), name, fill=ink, font=name_font)
        _row_avatar(image, draw, 131, y + 12, 26, entry, avatars)
        draw.text((value_x, y + 8), value, fill=ink, font=value_font)
        positions.append((950, y + 7, 36))
        y += 60
    if animated:
        return _animated_coin_board(image, positions)
    for x, top, size in positions:
        _paste_turning_coin(image, x, top, size, 1)
    return _output(image, "ban-leaderboard-readable.png")


def leaderboard_card(
    title: str,
    subtitle: str,
    entries: list[dict],
    value_key: str,
    value_label: str,
    current_user_id: int | None = None,
    animated: bool = False,
    avatars: dict[int, bytes] | None = None,
) -> BytesIO:
    """Render a compact ranking card, like a small dashboard rather than a text dump."""
    if value_key == "points":
        return _readable_balance_board(subtitle, entries, current_user_id, animated, avatars)
    visible = entries[:10]
    height = 308 + max(1, len(visible)) * 72
    currency_board = value_key == "points"
    panel_width = 1440 if currency_board else WIDTH
    image, draw = _canvas(height, panel_width)
    y = _header(draw, "Leaderboard" if currency_board else title, _trim(draw, subtitle, _font(19), panel_width - 310), panel_width)
    coin_positions = [(panel_width - 178, 98, 76)] if currency_board else []
    label_font = _font(17, bold=True)
    row_font = _font(29 if currency_board else 23, bold=True)
    rank_font = _font(20)
    value_font = _font(29 if currency_board else 23, bold=True)
    draw.text((92, y), "RANK", fill=MUTED, font=label_font)
    draw.text((190, y), "MEMBER", fill=MUTED, font=label_font)
    right_label = "BALANCE" if currency_board else value_label.upper()
    value_right = panel_width - (145 if currency_board else 92)
    draw.text(
        (value_right - _text_width(draw, right_label, label_font), y),
        right_label,
        fill=MUTED,
        font=label_font,
    )
    if currency_board:
        coin_positions.append((panel_width - 134, y - 10, 38))
    y += 43
    if not visible:
        draw.text((92, y + 18), "No activity has been recorded yet.", fill=MUTED, font=_font(24))
    for rank, entry in enumerate(visible, start=1):
        selected = entry.get("user_id") == current_user_id
        metal = METALS.get(rank)
        if metal:
            _paste_metal_texture(image, (70, y, panel_width - 70, y + 56), rank, radius=12)
            draw.rounded_rectangle(
                (70, y, panel_width - 70, y + 56),
                radius=12,
                outline=ACCENT if selected else metal["shadow"],
                width=2,
            )
            rank_colour = metal["ink"]
            name_colour = metal["ink"]
            value_colour = metal["ink"]
        else:
            draw.rounded_rectangle(
                (70, y, panel_width - 70, y + 56),
                radius=12,
                fill=CARD_ALT if selected else CARD,
                outline=LINE if not selected else ACCENT,
                width=1,
            )
            rank_colour = ACCENT if selected else MUTED
            name_colour = TEXT
            value_colour = TEXT
        draw.text((94, y + 15), str(rank), fill=rank_colour, font=rank_font)
        name = _ranking_label(entry)
        name = _trim(draw, name, row_font, panel_width - 550)
        draw.text((190, y + 13), name, fill=name_colour, font=row_font)
        _row_avatar(image, draw, 140, y + 8, 40, entry, avatars)
        value = f"{entry[value_key]:,}"
        value_x = value_right - _text_width(draw, value, value_font)
        draw.text((value_x, y + 13), value, fill=value_colour, font=value_font)
        if currency_board:
            coin_positions.append((panel_width - 134, y + 10, 36))
        y += 72
    if currency_board and animated:
        return _animated_coin_board(image, coin_positions)
    for x, top, size in coin_positions:
        _paste_turning_coin(image, x, top, size, 1)
    return _output(image, "group-pulse-leaderboard.png")


@lru_cache(maxsize=16)
def _large_coin(size: int) -> Image.Image:
    """Native vector-style rendering, at 3x size for a clean coin silhouette."""
    diameter = size * 3
    coin = Image.new("RGBA", (diameter, diameter), (0, 0, 0, 0))
    draw = ImageDraw.Draw(coin)
    padding = max(2, diameter // 40)
    draw.ellipse((padding, padding, diameter - padding - 1, diameter - padding - 1),
                 fill="#000000", outline="#FFFFFF", width=max(3, diameter // 20))
    # Draw the BAN mark directly: server fonts may not contain the Bitcoin glyph.
    def box(left, top, right, bottom):
        return tuple(round(value * diameter) for value in (left, top, right, bottom))

    for left in (.43, .54):
        draw.rectangle(box(left, .20, left + .055, .80), fill="#FFFFFF")
    draw.rounded_rectangle(box(.36, .29, .65, .51), radius=round(diameter * .08), fill="#FFFFFF")
    draw.rounded_rectangle(box(.36, .47, .68, .71), radius=round(diameter * .09), fill="#FFFFFF")
    draw.rectangle(box(.36, .29, .43, .71), fill="#FFFFFF")
    draw.rounded_rectangle(box(.44, .36, .58, .44), radius=round(diameter * .03), fill="#000000")
    draw.rounded_rectangle(box(.44, .55, .61, .63), radius=round(diameter * .03), fill="#000000")
    return coin.resize((size, size), Image.Resampling.LANCZOS)


def _paste_turning_coin(image, x, y, size, face_width):
    # Keep a solid metallic edge visible when the face is side-on. Both sides
    # use an upright symbol; the rest of the leaderboard never moves.
    edge = ImageDraw.Draw(image)
    middle = x + size / 2
    half_edge = max(1, size * .035)
    edge.rounded_rectangle((middle - half_edge, y + 2, middle + half_edge, y + size - 2),
                           radius=max(1, size // 25), fill="#A6A6A6", outline="#FFFFFF", width=1)
    width = max(1, round(size * abs(face_width)))
    sprite = _large_coin(size).resize((width, size), Image.Resampling.LANCZOS)
    image.paste(sprite, (round(x + (size - width) / 2), y), sprite)


def _animated_coin_board(base, positions) -> BytesIO:
    """Animate only the enlarged coins: 2.5-second sideways turn, 0.5s pause."""
    palette_base = base.copy()
    for x, y, size in positions:
        _paste_turning_coin(palette_base, x, y, size, 1)
    palette = palette_base.quantize(colors=256)
    frames = []
    for index in range(26):
        frame = base.copy()
        face_width = math.cos(math.tau * index / 25)
        for x, y, size in positions:
            _paste_turning_coin(frame, x, y, size, face_width)
        frames.append(frame.quantize(palette=palette, dither=Image.Dither.NONE))
    output = BytesIO()
    frames[0].save(output, format="GIF", save_all=True, append_images=frames[1:],
                   duration=[100] * 25 + [500], loop=0, disposal=1, optimize=True)
    output.seek(0)
    output.name = "ban-leaderboard-animated.gif"
    return output


def _chatter_row(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    entry: dict,
    rank: int,
    x: int,
    y: int,
    width: int,
    highlight: str,
    avatars=None,
) -> None:
    """Draw one compact ranking row used in the two-period chatters board."""
    metal = METALS.get(rank)
    if metal:
        _paste_metal_texture(image, (x, y, x + width, y + 45), rank, radius=10)
        draw.rounded_rectangle((x, y, x + width, y + 45), radius=10, outline=metal["shadow"], width=1)
        accent = metal["ink"]
        name_colour = metal["ink"]
        value_colour = metal["ink"]
    else:
        accent = highlight
        name_colour = TEXT
        value_colour = accent
        draw.rounded_rectangle((x, y, x + width, y + 45), radius=10, fill=CARD_ALT, outline=LINE, width=1)
    draw.rounded_rectangle((x + 12, y + 12, x + 16, y + 33), radius=2, fill=accent)
    draw.text((x + 28, y + 12), f"{rank:02d}", fill=accent, font=_font(16, bold=True))
    name = _ranking_label(entry)
    name_font = _font(17, bold=True)
    name = _trim(draw, name, name_font, width - 170)
    draw.text((x + 72, y + 12), name, fill=name_colour, font=name_font)
    _row_avatar(image, draw, x + 50, y + 12, 20, entry, avatars)
    value = f"{entry['message_count']:,}"
    value_font = _font(17, bold=True)
    draw.text((x + width - 18 - _text_width(draw, value, value_font), y + 12), value, fill=value_colour, font=value_font)


def _chatter_member_place(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    width: int,
    rank: int | None,
    message_count: int,
    highlight: str,
) -> None:
    """Show the requesting member after each top-ten list, even when unranked."""
    draw.rounded_rectangle((x, y, x + width, y + 78), radius=13, fill=SURFACE, outline=highlight, width=1)
    draw.rounded_rectangle((x + 15, y + 16, x + 20, y + 62), radius=3, fill=highlight)
    place = f"YOUR POSITION  #{rank}" if rank else "YOUR POSITION  NOT RANKED"
    draw.text((x + 36, y + 16), place, fill=TEXT, font=_font(16, bold=True))
    value = f"{message_count:,} messages"
    value_font = _font(22, bold=True)
    draw.text((x + 36, y + 39), value, fill=highlight, font=value_font)


def chat_race_update_card(group_name, today_entries, month_entries, avatars=None):
    """Public race image; displayed prizes do not trigger any payments."""
    image, draw = _canvas(1040)
    draw.text((72,52), "CHAT RACE", fill=TEXT, font=_font(46,bold=True))
    draw.text((72,114), _trim(draw,group_name or "Group activity",_font(22),930), fill=MUTED,font=_font(22))
    draw.text((72,171), "Today's chat race so far!", fill=ACCENT,font=_font(30,bold=True))
    prizes, ordinals = {1:50,2:30,3:20}, ("1st","2nd","3rd")
    for entries, base_y, monthly in ((today_entries,226,False),(month_entries,622,True)):
        for index in range(3):
            y = base_y + index*88
            draw.rounded_rectangle((72,y,WIDTH-72,y+74),radius=16,fill=SURFACE,outline=LINE,width=2)
            entry = entries[index] if index<len(entries) else None
            draw.text((153,y+10),ordinals[index]+" chatter",fill=SECONDARY if monthly else ACCENT,font=_font(18,bold=True))
            if entry:
                _row_avatar(image,draw,90,y+15,44,entry,avatars)
                label = _ranking_label(entry)
                messages = f"({int(entry.get('message_count',0)):,} msgs)"
            else:
                draw.ellipse((90,y+15,134,y+59),fill=CARD_ALT,outline=LINE)
                label,messages = "Not ranked yet",""
            draw.text((153,y+34),_trim(draw,label,_font(25,bold=True),480 if monthly else 560),fill=TEXT,font=_font(25,bold=True))
            draw.text((650 if monthly else 750,y+37),messages,fill=MUTED,font=_font(21))
            if monthly:
                draw.text((WIDTH-160,y+21),chr(36)+str(prizes[index+1]),fill=SECONDARY,font=_font(30,bold=True))
    draw.line((72,514,WIDTH-72,514),fill=LINE,width=2)
    draw.text((72,546),"Monthly race",fill=TEXT,font=_font(32,bold=True))
    draw.text((645,554),"$100 PRIZE POOL",fill=SECONDARY,font=_font(24,bold=True))
    footer,font = "Spams won't count, keep it fair!",_font(27,bold=True)
    draw.text(((WIDTH-_text_width(draw,footer,font))/2,938),footer,fill=ACCENT,font=font)
    draw.text((72,982),"TWO-HOUR UPDATE  ·  ACCEPTED MESSAGES  ·  UTC",fill=MUTED,font=_font(14))
    return _output(image,"chat-race-update.png")

def chatters_comparison_card(
    group_name: str,
    today_entries: list[dict],
    month_entries: list[dict],
    today_rank: int | None,
    today_messages: int,
    month_rank: int | None,
    month_messages: int,
    avatars: dict[int, bytes] | None = None,
    public_view: bool = False,
) -> BytesIO:
    """Render the requested side-by-side top-ten chatters board."""
    height = 1015
    image, draw = _canvas(height)
    draw.text((88, 66), "GROUP PULSE  /  ACTIVITY INTELLIGENCE", fill=ACCENT, font=_font(18, bold=True))
    draw.text((88, 98), "CHATTERS", fill=TEXT, font=_font(42, bold=True))
    draw.text((88, 152), _trim(draw, group_name or "Group message activity", _font(19), 740), fill=MUTED, font=_font(19))
    draw.line((88, 210, WIDTH - 88, 210), fill=LINE, width=2)

    columns = (
        (72, "TODAY", today_entries, today_rank, today_messages, ACCENT),
        (558, "THIS MONTH", month_entries, month_rank, month_messages, SECONDARY),
    )
    for x, label, entries, rank, messages, highlight in columns:
        width = 450
        draw.rounded_rectangle((x, 242, x + width, 306), radius=14, fill=SURFACE, outline=highlight, width=1)
        draw.text((x + 22, 258), label, fill=TEXT, font=_font(20, bold=True))
        status = "TOP 10 · ACCEPTED MESSAGES"
        status_font = _font(12, bold=True)
        draw.text((x + width - 20 - _text_width(draw, status, status_font), 265), status, fill=highlight, font=status_font)
        if entries:
            for index, entry in enumerate(entries[:10], start=1):
                _chatter_row(image, draw, entry, index, x, 324 + (index - 1) * 50, width, highlight, avatars)
        else:
            draw.rounded_rectangle((x, 324, x + width, 369), radius=10, fill=CARD_ALT, outline=LINE, width=1)
            draw.text((x + 22, 337), "No accepted messages yet.", fill=MUTED, font=_font(17))
        if not public_view:
            _chatter_member_place(draw, x, 840, width, rank, messages, highlight)

    footer = "LIVE POSITIONS UPDATE WITH EACH ACCEPTED GROUP MESSAGE"
    footer_font = _font(14, bold=True)
    footer_width = _text_width(draw, footer, footer_font)
    draw.text(((WIDTH - footer_width) / 2, 955), footer, fill=MUTED, font=footer_font)
    return _output(image, "group-pulse-chatters.png")


def _podium_avatar(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    size: int,
    entry: dict,
    metal: dict[str, str],
    avatar_bytes: bytes | None,
) -> None:
    """Use a Telegram photo in a layered metallic frame, or an initial fallback."""
    mask = Image.new("L", (size, size), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.ellipse((0, 0, size - 1, size - 1), fill=255)
    # Stacked rings create a small, convincing polished-metal finish around each
    # portrait instead of a single flat coloured circle.
    draw.ellipse((x - 11, y - 11, x + size + 11, y + size + 11), fill=metal["shadow"])
    draw.ellipse((x - 8, y - 8, x + size + 8, y + size + 8), fill=metal["main"])
    draw.arc((x - 8, y - 8, x + size + 8, y + size + 8), 188, 346, fill=metal["light"], width=4)
    draw.ellipse((x - 4, y - 4, x + size + 4, y + size + 4), fill="#050505")
    if avatar_bytes:
        try:
            source = Image.open(BytesIO(avatar_bytes)).convert("RGB")
            fitted = ImageOps.fit(source, (size, size), method=Image.Resampling.LANCZOS)
            image.paste(fitted, (x, y), mask)
            return
        except (OSError, ValueError):
            pass
    draw.ellipse((x, y, x + size, y + size), fill="#090909")
    name = entry.get("display_name") or "Member"
    initial = name.strip()[0].upper() if name.strip() else "M"
    initial_font = _font(max(28, size // 2), bold=True)
    initial_width = _text_width(draw, initial, initial_font)
    draw.text((x + (size - initial_width) / 2, y + size * 0.18), initial, fill=metal["light"], font=initial_font)


def streak_card(
    group_name: str,
    entries: list[dict],
    avatars: dict[int, bytes] | None = None,
    current_user_id: int | None = None,
) -> BytesIO:
    """Render active claim runs as a medal stage plus seven compact contenders."""
    height = 875
    image, draw = _canvas(height)
    draw.text((88, 66), "GROUP PULSE  /  DAILY REWARDS", fill=ACCENT, font=_font(18, bold=True))
    draw.text((88, 98), "CLAIM STREAKS", fill=TEXT, font=_font(42, bold=True))
    draw.text((88, 152), _trim(draw, group_name or "Daily claim activity", _font(19), 700), fill=MUTED, font=_font(19))
    badge = "CLAIM DAILY"
    badge_font = _font(14, bold=True)
    badge_width = _text_width(draw, badge, badge_font)
    draw.rounded_rectangle((WIDTH - badge_width - 132, 82, WIDTH - 86, 116), radius=17, fill=SURFACE, outline=SECONDARY, width=1)
    draw.text((WIDTH - badge_width - 109, 91), badge, fill=SECONDARY, font=badge_font)
    draw.line((88, 210, WIDTH - 88, 210), fill=LINE, width=2)

    visible = entries[:10]
    placements = {
        1: (390, 260, 300, 300),
        2: (82, 315, 270, 250),
        3: (728, 315, 270, 250),
    }
    for rank, entry in enumerate(visible[:3], start=1):
        x, y, width, card_height = placements[rank]
        metal = METALS[rank]
        selected = entry.get("user_id") == current_user_id
        _paste_metal_texture(image, (x, y, x + width, y + card_height), rank, radius=24)
        draw.rounded_rectangle((x, y, x + width, y + card_height), radius=24, outline=metal["shadow"], width=3)
        draw.rounded_rectangle((x + 8, y + 8, x + width - 8, y + card_height - 8), radius=18, outline=metal["light"], width=1)
        draw.line((x + 32, y + 15, x + width - 32, y + 15), fill=metal["ink"], width=1)
        badge_x = x + width / 2
        draw.ellipse((badge_x - 31, y - 28, badge_x + 31, y + 34), fill="#050505", outline=metal["main"], width=3)
        rank_text = f"{rank:02d}"
        rank_font = _font(20, bold=True)
        rank_width = _text_width(draw, rank_text, rank_font)
        draw.text((badge_x - rank_width / 2, y - 15), rank_text, fill=metal["light"], font=rank_font)
        medal_font = _font(14, bold=True)
        medal_width = _text_width(draw, metal["name"], medal_font)
        draw.text((x + (width - medal_width) / 2, y + 30), metal["name"], fill=metal["ink"], font=medal_font)
        avatar_size = 104 if rank == 1 else 82
        avatar_x = int(x + (width - avatar_size) / 2)
        avatar_y = y + 59
        _podium_avatar(
            image,
            draw,
            avatar_x,
            avatar_y,
            avatar_size,
            entry,
            metal,
            (avatars or {}).get(entry.get("user_id")),
        )
        name = _ranking_label(entry)
        name_font = _font(20 if rank == 1 else 17, bold=True)
        name = _trim(draw, name, name_font, width - 34)
        name_width = _text_width(draw, name, name_font)
        name_y = avatar_y + avatar_size + 18
        draw.text((x + (width - name_width) / 2, name_y), name, fill=metal["ink"], font=name_font)
        streak = f"{entry['current_streak']:,} DAYS"
        streak_font = _font(18, bold=True)
        streak_width = _text_width(draw, streak, streak_font)
        draw.rounded_rectangle((x + 30, name_y + 39, x + width - 30, name_y + 75), radius=14, fill="#050505", outline=metal["shadow"], width=1)
        draw.text((x + (width - streak_width) / 2, name_y + 47), streak, fill=metal["main"], font=streak_font)
        if selected:
            draw.text((x + 20, y + card_height - 30), "YOU", fill=metal["ink"], font=_font(12, bold=True))

    draw.text((88, 600), "CONTENDERS  /  04—10", fill=ACCENT, font=_font(16, bold=True))
    compact = visible[3:10]
    compact_width, compact_gap, compact_y = 126, 9, 632
    for offset, entry in enumerate(compact, start=4):
        x = 80 + (offset - 4) * (compact_width + compact_gap)
        selected = entry.get("user_id") == current_user_id
        outline = SECONDARY if selected else LINE
        draw.rounded_rectangle((x, compact_y, x + compact_width, compact_y + 126), radius=16, fill=CARD_ALT, outline=outline, width=1)
        rank_text = f"{offset:02d}"
        draw.text((x + 12, compact_y + 11), rank_text, fill=ACCENT if not selected else SECONDARY, font=_font(14, bold=True))
        circle_size = 46
        circle_x = x + (compact_width - circle_size) / 2
        circle_y = compact_y + 28
        draw.ellipse((circle_x - 3, circle_y - 3, circle_x + circle_size + 3, circle_y + circle_size + 3), fill=ACCENT if not selected else SECONDARY)
        draw.ellipse((circle_x, circle_y, circle_x + circle_size, circle_y + circle_size), fill="#080808")
        name = entry.get("display_name") or "Member"
        initial = name.strip()[0].upper() if name.strip() else "M"
        initial_font = _font(23, bold=True)
        initial_width = _text_width(draw, initial, initial_font)
        draw.text((circle_x + (circle_size - initial_width) / 2, circle_y + 7), initial, fill=TEXT, font=initial_font)
        _circle_photo(image, circle_x, circle_y, circle_size, (avatars or {}).get(entry.get('user_id')))
        member_name = _ranking_label(entry)
        member_font = _font(11, bold=True)
        member_name = _trim(draw, member_name, member_font, compact_width - 16)
        member_width = _text_width(draw, member_name, member_font)
        draw.text((x + (compact_width - member_width) / 2, compact_y + 81), member_name, fill=TEXT, font=member_font)
        days = f"{entry['current_streak']:,}d"
        days_font = _font(14, bold=True)
        days_width = _text_width(draw, days, days_font)
        draw.text((x + (compact_width - days_width) / 2, compact_y + 101), days, fill=SECONDARY if selected else MUTED, font=days_font)

    footer = "ACTIVE RUNS · CLAIM ONCE EACH DAY TO KEEP YOUR STREAK"
    footer_font = _font(14, bold=True)
    footer_width = _text_width(draw, footer, footer_font)
    draw.rounded_rectangle((200, 803, WIDTH - 200, 843), radius=20, fill=SURFACE, outline=FRAME, width=1)
    draw.text(((WIDTH - footer_width) / 2, 815), footer, fill=MUTED, font=footer_font)
    return _output(image, "group-pulse-streaks.png")


def podium_card(
    title: str,
    subtitle: str,
    entries: list[dict],
    value_key: str,
    value_label: str,
    avatars: dict[int, bytes] | None = None,
    current_user_id: int | None = None,
) -> BytesIO:
    """Render an original first/second/third place activity stage with optional profile photos."""
    height = 830
    image, draw = _canvas(height)
    # Keep the monochrome stage deliberately quiet: rank finishes should be the first
    # thing members notice, not a busy grid behind the winners.
    for y in (272, 698):
        draw.line((92, y, WIDTH - 92, y), fill="#272727", width=1)
    draw.text((88, 62), "GROUP PULSE  /  LIVE RANKING", fill=ACCENT, font=_font(18, bold=True))
    draw.text((88, 98), title.upper(), fill=TEXT, font=_font(42, bold=True))
    draw.text((88, 152), subtitle, fill=MUTED, font=_font(19))
    badge_font = _font(16, bold=True)
    badge = "TOP THREE"
    badge_width = _text_width(draw, badge, badge_font)
    draw.rounded_rectangle((WIDTH - badge_width - 130, 80, WIDTH - 86, 116), radius=18, fill=SURFACE, outline=ACCENT, width=1)
    draw.text((WIDTH - badge_width - 108, 89), badge, fill=ACCENT, font=badge_font)
    draw.line((88, 210, WIDTH - 88, 210), fill=LINE, width=2)
    if not entries:
        draw.text((92, 300), "No ranked activity yet.", fill=MUTED, font=_font(28))
        return _output(image, "group-pulse-podium.png")

    visible = entries[:3]
    placements = {
        1: (390, 285, 300, 405),
        2: (78, 395, 285, 300),
        3: (717, 395, 285, 300),
    }
    # The central winner is drawn first so the side panels visually support it.
    ordered = sorted(enumerate(visible, start=1), key=lambda item: item[0] != 1)
    for rank, entry in ordered:
        x, y, width, card_height = placements[rank]
        metal = METALS[rank]
        selected = entry.get("user_id") == current_user_id
        _paste_metal_texture(image, (x, y, x + width, y + card_height), rank, radius=26)
        draw.rounded_rectangle((x, y, x + width, y + card_height), radius=26, outline=metal["shadow"], width=3)
        draw.rounded_rectangle((x + 8, y + 8, x + width - 8, y + card_height - 8), radius=20, outline=metal["light"], width=1)
        draw.line((x + 34, y + 15, x + width - 34, y + 15), fill=metal["ink"], width=1)
        rank_font = _font(24, bold=True)
        marker = f"{rank:02d}"
        marker_width = _text_width(draw, marker, rank_font)
        draw.rounded_rectangle((x + width / 2 - 37, y - 25, x + width / 2 + 37, y + 25), radius=25, fill="#050505", outline=metal["main"], width=3)
        draw.arc((x + width / 2 - 34, y - 22, x + width / 2 + 34, y + 22), 190, 346, fill=metal["light"], width=2)
        draw.text((x + width / 2 - marker_width / 2, y - 14), marker, fill=metal["light"], font=rank_font)
        medal_font = _font(15, bold=True)
        medal_width = _text_width(draw, metal["name"], medal_font)
        draw.text((x + (width - medal_width) / 2, y + 34), metal["name"], fill=metal["ink"], font=medal_font)
        avatar_size = 128 if rank == 1 else 104
        avatar_x = int(x + (width - avatar_size) / 2)
        avatar_y = y + 75
        _podium_avatar(
            image,
            draw,
            avatar_x,
            avatar_y,
            avatar_size,
            entry,
            metal,
            (avatars or {}).get(entry.get("user_id")),
        )
        name = _ranking_label(entry)
        name_font = _font(23 if rank == 1 else 20, bold=True)
        name = _trim(draw, name, name_font, width - 42)
        name_width = _text_width(draw, name, name_font)
        text_y = avatar_y + avatar_size + 28
        draw.text((x + (width - name_width) / 2, text_y), name, fill=metal["ink"], font=name_font)
        metric = f"{entry[value_key]:,} {value_label}"
        metric_font = _font(19, bold=True)
        metric_width = _text_width(draw, metric, metric_font)
        metric_y = text_y + 48
        draw.rounded_rectangle((x + 28, metric_y - 8, x + width - 28, metric_y + 31), radius=14, fill="#050505", outline=metal["shadow"], width=1)
        draw.text((x + (width - metric_width) / 2, metric_y), metric, fill=metal["main"], font=metric_font)
        if selected:
            selected_font = _font(13, bold=True)
            draw.text((x + 20, y + card_height - 34), "YOU", fill=metal["ink"], font=selected_font)
    draw.rounded_rectangle((205, 735, WIDTH - 205, 775), radius=20, fill=SURFACE, outline=FRAME, width=1)
    footer = f"ALL-TIME {value_label.upper()} · UPDATED WITH EACH ACCEPTED MESSAGE"
    footer_font = _font(15, bold=True)
    footer_width = _text_width(draw, footer, footer_font)
    draw.text(((WIDTH - footer_width) / 2, 747), footer, fill=MUTED, font=footer_font)
    return _output(image, "group-pulse-podium.png")


def top_chatters_card(
    group_name: str,
    entries: list[dict],
    avatars: dict[int, bytes] | None = None,
    current_user_id: int | None = None,
) -> BytesIO:
    """Render five top chatters: a three-place stage and two untitled contenders."""
    height = 960
    image, draw = _canvas(height)
    draw.text((88, 66), "GROUP PULSE  /  LIVE ACTIVITY", fill=ACCENT, font=_font(18, bold=True))
    draw.text((88, 98), "TOP CHATTERS", fill=TEXT, font=_font(42, bold=True))
    draw.text((88, 152), _trim(draw, group_name or "All-time group activity", _font(19), 720), fill=MUTED, font=_font(19))
    badge = "TOP FIVE"
    badge_font = _font(15, bold=True)
    badge_width = _text_width(draw, badge, badge_font)
    draw.rounded_rectangle((WIDTH - badge_width - 132, 82, WIDTH - 86, 116), radius=17, fill=SURFACE, outline=ACCENT, width=1)
    draw.text((WIDTH - badge_width - 109, 91), badge, fill=TEXT, font=badge_font)
    draw.line((88, 210, WIDTH - 88, 210), fill=LINE, width=2)

    visible = entries[:5]
    if not visible:
        draw.text((92, 290), "No chatter activity has been recorded yet.", fill=MUTED, font=_font(26))
        return _output(image, "group-pulse-top-chatters.png")

    placements = {
        1: (390, 260, 300, 290),
        2: (82, 320, 270, 230),
        3: (728, 320, 270, 230),
    }
    ordered = sorted(enumerate(visible[:3], start=1), key=lambda item: item[0] != 1)
    for rank, entry in ordered:
        x, y, width, card_height = placements[rank]
        metal = METALS[rank]
        selected = entry.get("user_id") == current_user_id
        _paste_metal_texture(image, (x, y, x + width, y + card_height), rank, radius=24)
        draw.rounded_rectangle((x, y, x + width, y + card_height), radius=24, outline=metal["shadow"], width=3)
        draw.rounded_rectangle((x + 8, y + 8, x + width - 8, y + card_height - 8), radius=18, outline=metal["light"], width=1)
        draw.line((x + 34, y + 15, x + width - 34, y + 15), fill=metal["ink"], width=1)
        marker = f"{rank:02d}"
        marker_font = _font(21, bold=True)
        marker_width = _text_width(draw, marker, marker_font)
        draw.ellipse((x + width / 2 - 31, y - 27, x + width / 2 + 31, y + 35), fill="#050505", outline=metal["main"], width=3)
        draw.text((x + width / 2 - marker_width / 2, y - 15), marker, fill=metal["light"], font=marker_font)
        title_font = _font(14, bold=True)
        title_width = _text_width(draw, metal["name"], title_font)
        draw.text((x + (width - title_width) / 2, y + 29), metal["name"], fill=metal["ink"], font=title_font)
        avatar_size = 102 if rank == 1 else 78
        avatar_x = int(x + (width - avatar_size) / 2)
        avatar_y = y + 57
        _podium_avatar(image, draw, avatar_x, avatar_y, avatar_size, entry, metal, (avatars or {}).get(entry.get("user_id")))
        name = _ranking_label(entry)
        name_font = _font(20 if rank == 1 else 17, bold=True)
        name = _trim(draw, name, name_font, width - 36)
        name_width = _text_width(draw, name, name_font)
        name_y = avatar_y + avatar_size + 17
        draw.text((x + (width - name_width) / 2, name_y), name, fill=metal["ink"], font=name_font)
        metric = f"{entry['message_count']:,} MESSAGES"
        metric_font = _font(16, bold=True)
        metric_width = _text_width(draw, metric, metric_font)
        draw.rounded_rectangle((x + 29, name_y + 35, x + width - 29, name_y + 70), radius=14, fill="#050505", outline=metal["shadow"], width=1)
        draw.text((x + (width - metric_width) / 2, name_y + 44), metric, fill=metal["main"], font=metric_font)
        if selected:
            draw.text((x + 18, y + card_height - 29), "YOU", fill=metal["ink"], font=_font(12, bold=True))

    draw.text((88, 610), "NEXT IN LINE", fill=MUTED, font=_font(16, bold=True))
    for rank, entry in enumerate(visible[3:5], start=4):
        x = 172 + (rank - 4) * 375
        y, width, card_height = 640, 360, 152
        selected = entry.get("user_id") == current_user_id
        draw.rounded_rectangle((x, y, x + width, y + card_height), radius=18, fill=CARD_ALT, outline=ACCENT if selected else FRAME, width=1)
        draw.text((x + 21, y + 17), f"{rank:02d}", fill=TEXT, font=_font(18, bold=True))
        avatar_size = 66
        avatar_x, avatar_y = x + 30, y + 54
        draw.ellipse((avatar_x - 5, avatar_y - 5, avatar_x + avatar_size + 5, avatar_y + avatar_size + 5), fill=SECONDARY if selected else FRAME)
        draw.ellipse((avatar_x, avatar_y, avatar_x + avatar_size, avatar_y + avatar_size), fill="#080808")
        avatar_bytes = (avatars or {}).get(entry.get("user_id"))
        if avatar_bytes:
            try:
                source = Image.open(BytesIO(avatar_bytes)).convert("RGB")
                fitted = ImageOps.fit(source, (avatar_size, avatar_size), method=Image.Resampling.LANCZOS)
                mask = Image.new("L", (avatar_size, avatar_size), 0)
                ImageDraw.Draw(mask).ellipse((0, 0, avatar_size - 1, avatar_size - 1), fill=255)
                image.paste(fitted, (avatar_x, avatar_y), mask)
            except (OSError, ValueError):
                avatar_bytes = None
        if not avatar_bytes:
            name = entry.get("display_name") or "Member"
            initial = name.strip()[0].upper() if name.strip() else "M"
            initial_font = _font(30, bold=True)
            initial_width = _text_width(draw, initial, initial_font)
            draw.text((avatar_x + (avatar_size - initial_width) / 2, avatar_y + 11), initial, fill=TEXT, font=initial_font)
        name = _ranking_label(entry)
        name_font = _font(20, bold=True)
        name = _trim(draw, name, name_font, 205)
        draw.text((x + 120, y + 54), name, fill=TEXT, font=name_font)
        count = f"{entry['message_count']:,} messages"
        draw.text((x + 120, y + 84), count, fill=MUTED, font=_font(16, bold=True))
        if selected:
            draw.text((x + width - 52, y + 19), "YOU", fill=ACCENT, font=_font(12, bold=True))

    footer = "ALL-TIME MESSAGE ACTIVITY · UPDATED WITH EACH ACCEPTED MESSAGE"
    footer_font = _font(14, bold=True)
    footer_width = _text_width(draw, footer, footer_font)
    draw.rounded_rectangle((195, 852, WIDTH - 195, 892), radius=20, fill=SURFACE, outline=FRAME, width=1)
    draw.text(((WIDTH - footer_width) / 2, 864), footer, fill=MUTED, font=footer_font)
    return _output(image, "group-pulse-top-chatters.png")


def profile_card(
    display_name: str,
    username: str | None,
    group_name: str,
    stats: dict[str, int],
    rating: str,
    rating_score: int,
    rank: int | None,
    avatar_bytes: bytes | None = None,
    animated: bool = False,
) -> BytesIO:
    """Render /me as a readable, tall identity and activity dashboard."""
    height = 960
    image, draw = _canvas(height)
    draw.text((88, 66), "GROUP PULSE  /  MEMBER ID", fill=ACCENT, font=_font(18, bold=True))
    draw.text((88, 98), "MY PROFILE", fill=TEXT, font=_font(42, bold=True))
    draw.text(
        (88, 152),
        _trim(draw, group_name or "This group", _font(19), 800),
        fill=MUTED,
        font=_font(19),
    )
    draw.line((88, 210, WIDTH - 88, 210), fill=LINE, width=2)

    # Main identity surface: the profile image is optional because some Telegram
    # accounts have no public photo or restrict bot access to it.
    draw.rounded_rectangle((72, 242, WIDTH - 72, 846), radius=25, fill=SURFACE, outline=FRAME, width=1)
    avatar_x, avatar_y, avatar_size = 102, 280, 156
    avatar_mask = Image.new("L", (avatar_size, avatar_size), 0)
    ImageDraw.Draw(avatar_mask).ellipse((0, 0, avatar_size - 1, avatar_size - 1), fill=255)
    draw.ellipse((avatar_x - 11, avatar_y - 11, avatar_x + avatar_size + 11, avatar_y + avatar_size + 11), fill="#4A4A4A")
    draw.ellipse((avatar_x - 7, avatar_y - 7, avatar_x + avatar_size + 7, avatar_y + avatar_size + 7), fill=ACCENT)
    draw.arc((avatar_x - 7, avatar_y - 7, avatar_x + avatar_size + 7, avatar_y + avatar_size + 7), 196, 344, fill=SECONDARY, width=5)
    if avatar_bytes:
        try:
            source = Image.open(BytesIO(avatar_bytes)).convert("RGB")
            fitted = ImageOps.fit(source, (avatar_size, avatar_size), method=Image.Resampling.LANCZOS)
            image.paste(fitted, (avatar_x, avatar_y), avatar_mask)
        except (OSError, ValueError):
            avatar_bytes = None
    if not avatar_bytes:
        draw.ellipse((avatar_x, avatar_y, avatar_x + avatar_size, avatar_y + avatar_size), fill="#080808")
        initial = display_name.strip()[0].upper() if display_name.strip() else "M"
        initial_font = _font(63, bold=True)
        initial_width = _text_width(draw, initial, initial_font)
        draw.text((avatar_x + (avatar_size - initial_width) / 2, avatar_y + 23), initial, fill=TEXT, font=initial_font)

    name_font = _font(36, bold=True)
    draw.text((300, 275), _trim(draw, display_name, name_font, 410), fill=TEXT, font=name_font)
    handle = f"@{username}" if username else display_name or "GROUP MEMBER"
    handle_font = _font(30, bold=True)
    handle = _trim(draw, handle, handle_font, 380 if stats.get("supporter") else 410)
    draw.text((302, 324), handle, fill=ACCENT, font=handle_font)
    if stats.get("supporter"):
        # Draw the badge geometrically: the panel font lacks the star glyph.
        star = []
        for index in range(10):
            angle = -math.pi / 2 + index * math.pi / 5
            radius = 14 if index % 2 == 0 else 6
            star.append((322 + _text_width(draw, handle, handle_font) + math.cos(angle) * radius, 345 + math.sin(angle) * radius))
        draw.polygon(star, fill=TEXT)
    draw.text((302, 370), "ACTIVITY LEVEL", fill=MUTED, font=_font(20, bold=True))
    draw.text((302, 400), _trim(draw, rating.upper(), _font(28, bold=True), 370), fill=SECONDARY, font=_font(28, bold=True))
    score_label = f"SCORE  {rating_score:,}  ·  GAMES  {stats['games_played']:,}"
    draw.text((302, 448), _trim(draw, score_label, _font(21, bold=True), 650), fill=SECONDARY, font=_font(21, bold=True))

    balance_label = "BALANCE"
    balance_font = _font(38, bold=True)
    balance = f"{stats['points']:,.2f}".rstrip("0").rstrip(".")
    balance_width = _text_width(draw, balance, balance_font)
    draw.text((WIDTH - 106 - _text_width(draw, balance_label, _font(20, bold=True)), 278), balance_label, fill=SECONDARY, font=_font(20, bold=True))
    draw.text((WIDTH - 184 - balance_width, 326), balance, fill=TEXT, font=balance_font)
    coin_positions = [(WIDTH - 166, 315, 60)]

    draw.line((94, 500, WIDTH - 94, 500), fill=LINE, width=1)
    summary = (
        ("ALL-TIME RANK", f"#{rank}" if rank else "—", ACCENT),
        ("MESSAGES TODAY", f"{stats.get('today_messages', 0):,}", TEXT),
        ("THIS MONTH", f"{stats.get('month_messages', 0):,}", SECONDARY),
        ("ALL-TIME", f"{stats['message_count']:,}", TEXT),
    )
    summary_width = (WIDTH - 188) // 2
    for index, (label, value, colour) in enumerate(summary):
        x = 94 + (index % 2) * summary_width
        top = 520 + (index // 2) * 148
        draw.rounded_rectangle((x + 8, top, x + summary_width - 8, top + 132), radius=18, fill=CARD, outline=LINE, width=1)
        draw.text((x + 30, top + 20), label, fill=SECONDARY, font=_font(28, bold=True))
        draw.text((x + 30, top + 55), _trim(draw, value, _font(46, bold=True), summary_width - 60), fill=colour, font=_font(46, bold=True))

    footer = f"WAGERED  {stats['total_wagered']:,} POINTS  ·  /SUPPORTER"
    footer_font = _font(20, bold=True)
    footer_width = _text_width(draw, footer, footer_font)
    draw.rounded_rectangle((88, 872, WIDTH - 88, 930), radius=20, fill=SURFACE, outline=FRAME, width=1)
    draw.text(((WIDTH - footer_width) / 2, 888), footer, fill=SECONDARY, font=footer_font)
    if animated:
        return _animated_coin_board(image, coin_positions)
    for x, top, size in coin_positions:
        _paste_turning_coin(image, x, top, size, 1.0)
    return _output(image, "group-pulse-profile.png")


def balance_card(display_name, username, group_name, points, avatar_bytes=None, supporter=False):
    """Static, compact identity and balance panel; no activity or reward stats."""
    image, draw = _canvas(680)
    draw.text((88, 66), "GROUP PULSE / MEMBER WALLET", fill=ACCENT, font=_font(18, bold=True))
    draw.text((88, 98), "MY BALANCE", fill=TEXT, font=_font(42, bold=True))
    draw.text((88, 152), _trim(draw, group_name or "This group", _font(23), 850), fill=MUTED, font=_font(23))
    draw.line((88, 210, WIDTH - 88, 210), fill=LINE, width=2)
    draw.rounded_rectangle((72, 242, WIDTH - 72, 600), radius=25, fill=SURFACE, outline=FRAME, width=1)
    x, y, size = 102, 280, 128
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    draw.ellipse((x - 7, y - 7, x + size + 7, y + size + 7), fill=ACCENT)
    avatar = None
    if avatar_bytes:
        try:
            avatar = ImageOps.fit(Image.open(BytesIO(avatar_bytes)).convert("RGB"), (size, size), method=Image.Resampling.LANCZOS)
        except (OSError, ValueError):
            pass
    if avatar is not None:
        image.paste(avatar, (x, y), mask)
    else:
        draw.ellipse((x, y, x + size, y + size), fill=CARD)
        initial = (display_name or "Member").strip()[:1].upper() or "M"
        font = _font(56, bold=True)
        draw.text((x + (size - _text_width(draw, initial, font)) / 2, y + 25), initial, fill=TEXT, font=font)
    draw.text((272, 286), _trim(draw, display_name or "Member", _font(36, bold=True), 690), fill=TEXT, font=_font(36, bold=True))
    font = _font(30, bold=True)
    handle = _trim(draw, f"@{username}" if username else display_name or "Member", font, 630)
    draw.text((274, 344), handle, fill=ACCENT, font=font)
    if supporter:
        center = 294 + _text_width(draw, handle, font)
        star = [(center + math.cos(-math.pi / 2 + i * math.pi / 5) * (14 if i % 2 == 0 else 6),
                 365 + math.sin(-math.pi / 2 + i * math.pi / 5) * (14 if i % 2 == 0 else 6)) for i in range(10)]
        draw.polygon(star, fill=TEXT)
    draw.line((94, 444, WIDTH - 94, 444), fill=LINE, width=1)
    draw.text((116, 472), "AVAILABLE BALANCE", fill=SECONDARY, font=_font(28, bold=True))
    value = f"{points:,.2f}".rstrip("0").rstrip(".")
    font = _font(48, bold=True)
    while _text_width(draw, value, font) > 700 and font.size > 20:
        font = _font(font.size - 2, bold=True)
    draw.text((116, 518), value, fill=TEXT, font=font)
    _paste_turning_coin(image, 136 + int(_text_width(draw, value, font)), 514, 60, 1.0)
    return _output(image, "group-pulse-balance.png")


def leadership_card(display_name, username, group_name, role, access, avatar_bytes=None, supporter=False):
    """Render a leadership identity card without member-reward statistics."""
    height = 900
    image, draw = _canvas(height)
    draw.text((88, 66), "GROUP PULSE / LEADERSHIP", fill=ACCENT, font=_font(18, bold=True))
    draw.text((88, 98), "LEADERSHIP PROFILE", fill=TEXT, font=_font(42, bold=True))
    draw.text((88, 152), _trim(draw, group_name or "This group", _font(19), 800), fill=MUTED, font=_font(19))
    draw.line((88, 210, WIDTH - 88, 210), fill=LINE, width=2)
    draw.rounded_rectangle((72, 242, WIDTH - 72, 750), radius=25, fill=SURFACE, outline=FRAME, width=1)
    avatar_x, avatar_y, avatar_size = 102, 286, 176
    avatar_mask = Image.new("L", (avatar_size, avatar_size), 0)
    ImageDraw.Draw(avatar_mask).ellipse((0, 0, avatar_size - 1, avatar_size - 1), fill=255)
    draw.ellipse((avatar_x - 11, avatar_y - 11, avatar_x + avatar_size + 11, avatar_y + avatar_size + 11), fill="#4A4A4A")
    draw.ellipse((avatar_x - 7, avatar_y - 7, avatar_x + avatar_size + 7, avatar_y + avatar_size + 7), fill=ACCENT)
    if avatar_bytes:
        try:
            source = Image.open(BytesIO(avatar_bytes)).convert("RGB")
            fitted = ImageOps.fit(source, (avatar_size, avatar_size), method=Image.Resampling.LANCZOS)
            image.paste(fitted, (avatar_x, avatar_y), avatar_mask)
        except (OSError, ValueError):
            avatar_bytes = None
    if not avatar_bytes:
        draw.ellipse((avatar_x, avatar_y, avatar_x + avatar_size, avatar_y + avatar_size), fill="#080808")
        initial = display_name.strip()[0].upper() if display_name.strip() else "L"
        initial_font = _font(63, bold=True)
        initial_width = _text_width(draw, initial, initial_font)
        draw.text((avatar_x + (avatar_size - initial_width) / 2, avatar_y + 24), initial, fill=TEXT, font=initial_font)
    name_font = _font(40, bold=True)
    draw.text((326, 282), _trim(draw, display_name, name_font, 540 if supporter else 620), fill=TEXT, font=name_font)
    handle = f"@{username}" if username else display_name or "GROUP MEMBER"
    handle = _trim(draw, handle, _font(30, bold=True), 550)
    if supporter:
        star = []
        for index in range(10):
            angle = -math.pi / 2 + index * math.pi / 5
            radius = 14 if index % 2 == 0 else 6
            star.append((348 + _text_width(draw, handle, _font(30, bold=True)) + math.cos(angle) * radius, 361 + math.sin(angle) * radius))
        draw.polygon(star, fill=TEXT)
    draw.text((328, 340), handle, fill=ACCENT, font=_font(30, bold=True))
    draw.text((328, 393), "GROUP ROLE", fill=SECONDARY, font=_font(22, bold=True))
    draw.text((328, 430), _trim(draw, role.upper(), _font(34, bold=True), 620), fill=TEXT, font=_font(34, bold=True))
    draw.line((94, 508, WIDTH - 94, 508), fill=LINE, width=1)
    draw.text((116, 550), "ACCESS", fill=SECONDARY, font=_font(24, bold=True))
    for index, line in enumerate(_wrap(draw, access, _font(32, bold=True), 830)[:3]):
        draw.text((116, 598 + index * 42), line, fill=TEXT, font=_font(32, bold=True))
    footer = "LEADERSHIP ACCOUNT · MEMBER REWARDS DISABLED"
    footer_font = _font(20, bold=True)
    footer_width = _text_width(draw, footer, footer_font)
    draw.text(((WIDTH - footer_width) / 2, 812), footer, fill=SECONDARY, font=footer_font)
    return _output(image, "group-pulse-leadership.png")


def details_card(title: str, subtitle: str, fields: list[tuple[str, str]], note: str = "") -> BytesIO:
    """Render a framed command card for balances, rules, activity, and status."""
    label_font = _font(17, bold=True)
    value_font = _font(24, bold=True)
    normal_font = _font(22)
    measure = ImageDraw.Draw(Image.new("RGB", (WIDTH, 20)))
    wrapped_fields = [
        (label, _wrap(measure, value, value_font, 850)) for label, value in fields
    ]
    note_lines = _wrap(measure, note, normal_font, 850) if note else []
    content_height = sum(64 + 31 * len(lines) for _label, lines in wrapped_fields)
    content_height += 29 * len(note_lines) + (24 if note_lines else 0)
    image, draw = _canvas(max(430, 238 + content_height + 54))
    y = _header(draw, title, subtitle)
    for label, value_lines in wrapped_fields:
        field_height = 52 + 31 * len(value_lines)
        draw.rounded_rectangle(
            (76, y, WIDTH - 76, y + field_height),
            radius=15,
            fill=CARD_ALT,
            outline=LINE,
            width=1,
        )
        draw.rounded_rectangle((92, y + 16, 98, y + field_height - 16), radius=3, fill=ACCENT)
        draw.text((116, y + 12), label.upper(), fill=MUTED, font=label_font)
        line_y = y + 34
        for line in value_lines:
            draw.text((116, line_y), line, fill=TEXT, font=value_font)
            line_y += 31
        y += field_height + 12
    if note:
        y += 8
        for line in note_lines:
            draw.text((92, y), line, fill=MUTED, font=normal_font)
            y += 29
    # Crop unused lower space so Telegram cards stay compact.
    output = _output(image.crop((0, 0, WIDTH, min(image.height, y + 62))), "group-pulse-details.png")
    output.panel_kind = 'details'
    output.header_title_width = _text_width(draw, title.upper(), _font(39, bold=True))
    return output
