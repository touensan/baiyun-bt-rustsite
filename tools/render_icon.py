"""Render the transparent SVG to the BT software-list PNG on the build node."""
import ctypes as c
from PIL import Image

svg = c.CDLL("librsvg-2.so.2")
cairo = c.CDLL("libcairo.so.2")
ptr, integer = c.c_void_p, c.c_int


def call(lib, name, result, *args):
    function = getattr(lib, name)
    function.restype, function.argtypes = result, args
    return function


handle = call(svg, "rsvg_handle_new_from_file", ptr, c.c_char_p, ptr)(b"rustsite/icon.svg", None)
assert handle
surface = call(cairo, "cairo_image_surface_create", ptr, integer, integer, integer)(0, 256, 256)
context = call(cairo, "cairo_create", ptr, ptr)(surface)
call(cairo, "cairo_scale", None, ptr, c.c_double, c.c_double)(context, 4, 4)
assert call(svg, "rsvg_handle_render_cairo", integer, ptr, ptr)(handle, context)
assert call(cairo, "cairo_surface_write_to_png", integer, ptr, c.c_char_p)(surface, b"icon-test.png") == 0
with Image.open("icon-test.png") as original:
    icon = original.convert("RGBA").resize((96, 96), getattr(Image, "Resampling", Image).LANCZOS)
    alpha = icon.getchannel("A")
    assert alpha.getextrema() == (0, 255) and not alpha.getpixel((0, 0))
    assert alpha.histogram()[0] > 4608
    icon.save("rustsite/icon.png", optimize=True)
    print("PNG alpha, transparent pixels:", alpha.histogram()[0])
