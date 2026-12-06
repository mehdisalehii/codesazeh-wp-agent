"""
images.py - generates one image from a text prompt and returns it as a 1200x675 JPEG.
IMAGE_PROVIDER in .env: "pollinations" (free, no key) or "cloudflare" (free FLUX model, needs a token).
"""
import base64
import io
import time
import urllib.parse

import requests
from PIL import Image

import config

log = config.log
OUT_W, OUT_H = 1200, 675


class ImageError(Exception):
    pass


def make_image(prompt, seed=0):
    """Return (JPEG bytes, mime type). Tries up to 3 times."""
    last_error = None
    for attempt in range(1, 4):
        try:
            if config.IMAGE_PROVIDER == "cloudflare":
                raw = _cloudflare(prompt, seed)
            else:
                raw = _pollinations(prompt, seed)
            return _finish(raw), "image/jpeg"
        except (requests.RequestException, ImageError, OSError) as e:
            last_error = e
            log.warning("Image generation attempt %d of 3 failed: %s", attempt, str(e)[:200])
            time.sleep(8 * attempt)
    raise ImageError(f"Image generation with '{config.IMAGE_PROVIDER}' failed 3 times: {last_error}. "
                     f"Try the other IMAGE_PROVIDER in .env, or run: python check.py")


# def _finish(raw):
#     """FLUX on Cloudflare returns a square picture: crop it to 16:9, resize and sharpen slightly."""
#     image = Image.open(io.BytesIO(raw)).convert("RGB")
#     target = OUT_W / OUT_H
#     if image.width / image.height > target:            # too wide: cut the sides
#         new_w = round(image.height * target)
#         left = (image.width - new_w) // 2
#         image = image.crop((left, 0, left + new_w, image.height))
#     else:                                              # too tall (square): cut top and bottom
#         new_h = round(image.width / target)
#         top = (image.height - new_h) // 2
#         image = image.crop((0, top, image.width, top + new_h))
#     image = image.resize((OUT_W, OUT_H), Image.LANCZOS)
#     buffer = io.BytesIO()
#     image.save(buffer, "JPEG", quality=90, optimize=True)
#     return buffer.getvalue()


def _pollinations(prompt, seed):
    url = (f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt)}"
           f"?width=1280&height=720&nologo=true&seed={seed}")
    response = requests.get(url, timeout=180)
    content_type = response.headers.get("content-type", "")
    if response.status_code != 200 or not content_type.startswith("image"):
        raise ImageError(f"Pollinations answered HTTP {response.status_code} ({content_type})")
    return response.content


def _finish(raw):
    """No resizing, no sharpening. Optional centered crop only if IMAGE_CROP is set in .env."""
    image = Image.open(io.BytesIO(raw)).convert("RGB")
    ratio = {"16:9": 16 / 9, "4:3": 4 / 3}.get(config.IMAGE_CROP)
    if ratio:
        if image.width / image.height > ratio:
            new_w = round(image.height * ratio)
            left = (image.width - new_w) // 2
            image = image.crop((left, 0, left + new_w, image.height))
        else:
            new_h = round(image.width / ratio)
            top = (image.height - new_h) // 2
            image = image.crop((0, top, image.width, top + new_h))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=92, optimize=True)
    return buffer.getvalue()


def _cloudflare(prompt, seed):
    model = config.CF_IMAGE_MODEL
    url = f"https://api.cloudflare.com/client/v4/accounts/{config.CF_ACCOUNT_ID}/ai/run/{model}"
    payload = {"prompt": prompt, "steps": config.CF_IMAGE_STEPS}
    if "flux-1-schnell" not in model:                  # models that support real wide images
        payload.update({"width": config.IMAGE_WIDTH, "height": config.IMAGE_HEIGHT})
    response = requests.post(url, headers={"Authorization": f"Bearer {config.CF_API_TOKEN}"},
                             json=payload, timeout=180)
    if response.status_code != 200:
        raise ImageError(f"Cloudflare answered HTTP {response.status_code}: {response.text[:200]}")
    if response.headers.get("content-type", "").startswith("image"):
        return response.content
    encoded = response.json().get("result", {}).get("image")
    if not encoded:
        raise ImageError("Cloudflare answered without an image")
    return base64.b64decode(encoded)