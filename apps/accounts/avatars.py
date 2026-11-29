"""
Profile photo processing. An upload is never stored as received:
it is checked, decoded, cropped to a square, resized and re-encoded as a
fresh JPEG. That removes hidden data (EXIF location, embedded scripts) and
keeps every stored photo small and identical in format.
"""
import io
import warnings

from django.core.exceptions import ValidationError
from PIL import Image, ImageOps, UnidentifiedImageError

from apps.core.components import (AVATAR_ALLOWED_TYPES, AVATAR_JPEG_QUALITY, AVATAR_MAX_PIXELS,
                                  AVATAR_MAX_UPLOAD_BYTES, AVATAR_SIZE_PX)

BAD_IMAGE = 'That file is not a valid JPG, PNG or WebP image.'


def process_upload(uploaded_file):
    """Return (jpeg_bytes, 'image/jpeg') or raise ValidationError."""
    if uploaded_file.size > AVATAR_MAX_UPLOAD_BYTES:
        raise ValidationError(f'The photo is too big. The limit is {AVATAR_MAX_UPLOAD_BYTES // (1024 * 1024)} MB.')
    raw = uploaded_file.read(AVATAR_MAX_UPLOAD_BYTES + 1)
    try:
        # Pillow raises DecompressionBombError/Warning for absurd pixel counts
        Image.MAX_IMAGE_PIXELS = AVATAR_MAX_PIXELS
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            probe = Image.open(io.BytesIO(raw))
            if probe.format not in AVATAR_ALLOWED_TYPES:
                raise ValidationError(BAD_IMAGE)
            probe.verify()
            image = Image.open(io.BytesIO(raw))
            image.load()
    except ValidationError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning,
            OSError, SyntaxError, ValueError, EOFError):
        raise ValidationError(BAD_IMAGE) from None

    image = ImageOps.exif_transpose(image)          # honour phone rotation, then drop all metadata
    if image.mode in ('RGBA', 'LA', 'P'):
        image = image.convert('RGBA')
        background = Image.new('RGB', image.size, (255, 255, 255))
        background.paste(image, mask=image.getchannel('A'))
        image = background
    else:
        image = image.convert('RGB')
    image = ImageOps.fit(image, (AVATAR_SIZE_PX, AVATAR_SIZE_PX), Image.LANCZOS)

    out = io.BytesIO()
    image.save(out, format='JPEG', quality=AVATAR_JPEG_QUALITY, optimize=True)
    return out.getvalue(), 'image/jpeg'