"""
imaging.py - the branded pictures.

make_cover()  AI background + attractive Persian text + logo  -> the featured image of the post
add_logo()    small logo watermark on the other images

Why not let the image model write the text? Image models cannot spell Persian letters. So the model draws
only the background and this file writes the real text on top with a Persian font.
"""
import io

import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont

import config

log = config.log
WIDTH, HEIGHT = 1280, 720


def _rtl(text):
    """Join Persian letters correctly and put them in right-to-left order (Pillow does not do it)."""
    return get_display(arabic_reshaper.reshape(text))


def _load_logo(target_height):
    """The logo resized to the given height, or None when assets/logo.png does not exist."""
    if not config.LOGO_PATH.exists():
        log.warning("Logo not found at %s, images are created without a logo", config.LOGO_PATH)
        return None
    logo = Image.open(config.LOGO_PATH).convert("RGBA")
    return logo.resize((max(1, round(logo.width * target_height / logo.height)), target_height), Image.LANCZOS)


def _is_light(logo):
    """True when the visible part of the logo is light (then it needs a dark background behind it)."""
    pixels = [(r + g + b) / 3 for r, g, b, a in logo.getdata() if a > 128]
    return bool(pixels) and sum(pixels) / len(pixels) > 140


def _paste_logo(image, logo, x, y):
    """Paste the logo on a soft rounded plate so it is readable on any background."""
    pad = 14
    plate = Image.new("RGBA", image.size, (0, 0, 0, 0))
    color = (0, 0, 0, 120) if _is_light(logo) else (255, 255, 255, 215)
    ImageDraw.Draw(plate).rounded_rectangle(
        (x - pad, y - pad, x + logo.width + pad, y + logo.height + pad), radius=16, fill=color)
    image.alpha_composite(plate)
    image.alpha_composite(logo, (x, y))


def _crop_to_size(image, width, height):
    """Scale and crop the picture so it fills width x height exactly."""
    scale = max(width / image.width, height / image.height)
    image = image.resize((round(image.width * scale), round(image.height * scale)), Image.LANCZOS)
    left, top = (image.width - width) // 2, (image.height - height) // 2
    return image.crop((left, top, left + width, top + height))


def _to_jpeg(image):
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def _darken_right_side(image):
    """A gradient that gets darker towards the right, where the Persian text is, so it stays readable."""
    gradient = Image.new("L", (image.width, 1))
    for x in range(image.width):
        t = min(max((x / image.width - 0.2) / 0.7, 0), 1)
        gradient.putpixel((x, 0), int(225 * t * t * (3 - 2 * t)))
    mask = gradient.resize(image.size)
    shade = Image.new("RGBA", image.size, (8, 12, 30, 255))
    shade.putalpha(mask)
    image.alpha_composite(shade)


def _wrap(text, font, max_width):
    """Split the text into lines that fit max_width (measured after Persian shaping)."""
    lines, current = [], ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if not current or font.getlength(_rtl(trial)) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    return lines + [current] if current else lines


# def make_cover(background_bytes, text):
    """Return the cover as JPEG bytes: background + dark gradient + big Persian text + logo."""
    image = _crop_to_size(Image.open(io.BytesIO(background_bytes)).convert("RGB"), WIDTH, HEIGHT).convert("RGBA")
    _darken_right_side(image)

    margin, max_width = 80, 640
    for size in range(92, 40, -4):                     # biggest font that fits in at most 3 lines
        font = ImageFont.truetype(str(config.FONT_PATH), size, layout_engine=ImageFont.Layout.BASIC)
        lines = _wrap(text, font, max_width)
        if len(lines) <= 3:
            break

    line_height = round(size * 1.55)
    top = (HEIGHT - line_height * len(lines)) // 2 + 30
    draw = ImageDraw.Draw(image)
    draw.rectangle((WIDTH - margin - 120, top - 34, WIDTH - margin, top - 24), fill=config.BRAND_ACCENT)  # accent bar
    for i, line in enumerate(lines):
        shaped = _rtl(line)
        x = WIDTH - margin - font.getlength(shaped)    # right-aligned
        y = top + i * line_height
        draw.text((x + 3, y + 3), shaped, font=font, fill=(0, 0, 0, 160))     # soft shadow
        draw.text((x, y), shaped, font=font, fill=(255, 255, 255, 255))

    logo = _load_logo(70)
    if logo:
        _paste_logo(image, logo, WIDTH - margin - logo.width, 50)
    return _to_jpeg(image)


def add_logo(image_bytes):
    """Return the image (as JPEG bytes) with a small logo in the bottom-left corner."""
    image = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    logo = _load_logo(max(36, image.height // 14))
    if logo:
        _paste_logo(image, logo, image.width // 40 + 14, image.height - logo.height - image.height // 30 - 14)
    return _to_jpeg(image)
