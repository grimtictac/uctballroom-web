import io

import pytest
from PIL import Image

from app.images import GPS_IFD, UnsupportedImage, process


def make_jpeg(size=(2000, 1000), orientation=None, gps=False, taken="2025:03:01 19:30:00"):
    img = Image.new("RGB", size, (200, 40, 40))
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    if taken:
        exif.get_ifd(0x8769)[0x9003] = taken
    if gps:
        g = exif.get_ifd(GPS_IFD)
        g[1] = "S"
        g[3] = "E"
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif.tobytes())
    return buf.getvalue()


def exif_of(data):
    return Image.open(io.BytesIO(data)).getexif()


def test_variants_and_dimensions():
    p = process(make_jpeg((2000, 1000)))
    assert (p.width, p.height) == (2000, 1000)
    assert sorted(p.variants) == [320, 400, 800, 1600]
    for w, blob in p.variants.items():
        im = Image.open(io.BytesIO(blob))
        assert im.format == "WEBP" and im.size == (w, w // 2)


def test_never_upscales():
    p = process(make_jpeg((600, 400)))
    assert sorted(p.variants) == [320, 400]
    p = process(make_jpeg((300, 200)))
    assert sorted(p.variants) == [300]


def test_orientation_applied_to_dimensions_and_variants():
    p = process(make_jpeg((2000, 1000), orientation=6))  # rotated 90deg
    assert (p.width, p.height) == (1000, 2000)
    im = Image.open(io.BytesIO(p.variants[800]))
    assert im.size == (800, 1600)


def test_taken_at_from_exif():
    assert process(make_jpeg()).taken_at == "2025-03-01T19:30:00"
    assert process(make_jpeg(taken=None)).taken_at is None
    assert process(make_jpeg(taken="garbage")).taken_at is None


def test_gps_stripped_from_original_but_date_kept():
    src = make_jpeg(gps=True, orientation=6)
    assert exif_of(src).get_ifd(GPS_IFD)
    p = process(src)
    out = exif_of(p.original)
    assert not out.get_ifd(GPS_IFD)
    assert out.get(0x0112) == 6  # orientation preserved in original
    assert p.taken_at == "2025-03-01T19:30:00"
    assert p.original_ext == "jpg"


def test_original_untouched_when_no_gps():
    src = make_jpeg()
    assert process(src).original == src


def test_png_supported():
    buf = io.BytesIO()
    Image.new("RGB", (900, 600)).save(buf, "PNG")
    p = process(buf.getvalue())
    assert p.original_ext == "png" and sorted(p.variants) == [320, 400, 800]


def test_placeholder_is_small_data_uri():
    p = process(make_jpeg())
    assert p.placeholder.startswith("data:image/webp;base64,")
    assert len(p.placeholder) < 2000


def test_rejects_garbage():
    with pytest.raises(UnsupportedImage):
        process(b"not an image")


# ---- the viewer JPEG: what the photo viewer shows and what people download -----------------------------------------

def test_the_viewer_image_is_a_1600_px_progressive_jpeg_without_metadata():
    p = process(make_jpeg((3000, 2000), gps=True))
    im = Image.open(io.BytesIO(p.viewer))
    assert im.format == "JPEG" and im.size == (1600, 1067)
    assert im.info.get("progressive") or im.info.get("progression")
    assert len(im.getexif()) == 0  # no date taken, no GPS: nothing but pixels (and the colour profile if there is one)


def test_the_viewer_image_is_never_upscaled():
    p = process(make_jpeg((900, 600)))
    assert Image.open(io.BytesIO(p.viewer)).size == (900, 600)


def test_the_viewer_image_has_the_orientation_applied():
    p = process(make_jpeg((2000, 1000), orientation=6))  # a wide photo that is displayed turned on its side
    w, h = Image.open(io.BytesIO(p.viewer)).size
    assert h > w and (p.width, p.height) == (1000, 2000)  # the viewer image is tall, like the photo on screen


def test_the_viewer_image_is_made_from_the_original_at_quality_85_and_is_larger_than_the_webp_copy():
    img = Image.effect_noise((2400, 1600), 60).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    p = process(buf.getvalue())
    assert p.viewer[:3] == b"\xff\xd8\xff"  # a JPEG
    assert len(p.viewer) > len(p.variants[1600])  # the cost we accepted: bigger than the webp copy


def test_a_png_with_transparency_goes_on_white_in_the_viewer_jpeg():
    img = Image.new("RGBA", (800, 600), (255, 0, 0, 0))  # fully transparent
    buf = io.BytesIO()
    img.save(buf, "PNG")
    out = Image.open(io.BytesIO(process(buf.getvalue()).viewer)).convert("RGB")
    r, g, b = out.getpixel((10, 10))
    assert min(r, g, b) > 240  # white, not black


def test_the_colour_profile_is_kept():
    from PIL import ImageCms
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    img = Image.new("RGB", (2000, 1000), (10, 120, 200))
    buf = io.BytesIO()
    img.save(buf, "JPEG", icc_profile=profile)
    assert Image.open(io.BytesIO(process(buf.getvalue()).viewer)).info.get("icc_profile") == profile


def test_the_re_process_can_ask_for_only_the_new_sizes_and_no_viewer():
    p = process(make_jpeg((3000, 2000)), sizes=(320,), viewer=False)
    assert sorted(p.variants) == [320] and p.viewer is None
    assert process(make_jpeg((200, 100)), sizes=(320,), viewer=False).variants == {}  # too small: nothing to add
