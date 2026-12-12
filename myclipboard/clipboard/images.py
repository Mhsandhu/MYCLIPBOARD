from dataclasses import replace
from io import BytesIO

from PIL import Image, UnidentifiedImageError
from PIL.BmpImagePlugin import DibImageFile


def prepare_image(item):
    for name, data in item.formats:
        try:
            stream = BytesIO(data)
            image = Image.open(stream, formats=["PNG"]) if name == "PNG" else DibImageFile(stream)
            with image:
                return build_thumbnail(item, image, name)
        except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
            continue
    # Keep original formats available for paste even when a thumbnail cannot be decoded.
    return item


def build_thumbnail(item, image, source):
    dimensions = image.size
    if dimensions[0] * dimensions[1] > 40_000_000:
        return replace(item, dimensions=dimensions)
    formats = item.formats
    if source == "PNG" and len(formats) == 1:
        dib = BytesIO()
        # PNG retains the original alpha. Provide a bitmap for applications that only accept DIB.
        with image.convert("RGB") as bitmap:
            bitmap.save(dib, format="DIB")
        formats += (("DIB", dib.getvalue()),)
    image.thumbnail((240, 144), Image.Resampling.BILINEAR)
    thumbnail = BytesIO()
    image.save(thumbnail, format="PNG", compress_level=1)
    return replace(item, formats=formats, dimensions=dimensions, thumbnail=thumbnail.getvalue())
