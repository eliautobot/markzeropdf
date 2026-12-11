"""The logo: its icon files are whole, are what Windows, browsers, the page, the read-me and the shared copy
need, and are what packaging\\make_icons.py makes from packaging\\logo.png."""
import importlib.util
import re
import struct
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

import distribution
import live_activity as live
import qc
from test_markups import Workspace

HOME = Path(__file__).resolve().parent
WEB = HOME / "web"
FOR_WINDOWS = HOME / "packaging" / "app.ico"


def packaging_module(name):
    spec = importlib.util.spec_from_file_location(name, HOME / "packaging" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_icons = packaging_module("make_icons")
PNG = b"\x89PNG\r\n\x1a\n"


def pixels(picture):
    """One picture of an icon file as rows of (red, green, blue, how solid). A PNG comes with its colours multiplied
    by how solid each pixel is, which is all the comparisons below need."""
    if picture.startswith(PNG):
        shown = fitz.Pixmap(picture)
        return [[shown.pixel(x, y) for x in range(shown.width)] for y in range(shown.height)]
    _, wide, double = struct.unpack_from("<Iii", picture, 0)
    rows = [[(picture[at + 2], picture[at + 1], picture[at], picture[at + 3]) for at in range(40 + y * wide * 4, 40 + (y + 1) * wide * 4, 4)]
            for y in range(double // 2)]
    return rows[::-1]                                       # a bitmap keeps its bottom row first


class IconFileCase(unittest.TestCase):
    def setUp(self):
        self.pictures = make_icons.icon_pictures(FOR_WINDOWS.read_bytes())

    def test_the_browsers_file_is_short_enough_for_a_browser_to_read_all_of_it(self):
        # A browser built on Chromium reads the eight largest pictures of an icon file and shrinks one of them for
        # a size it did not read. A tab takes 16 pixels, or 32 on a sharp screen: both must be among those read.
        shown = make_icons.icon_pictures((WEB / "favicon.ico").read_bytes())
        self.assertEqual(sorted(shown), sorted(make_icons.BROWSER))
        self.assertLessEqual(len(shown), make_icons.BROWSER_READS)
        self.assertEqual(make_icons.BROWSER_READS, 8)
        self.assertTrue({16, 32} <= set(shown))
        for size, picture in shown.items():
            self.assertEqual(picture, self.pictures[size], f"{size}: the tab shows the picture Windows shows")

    def test_the_file_for_windows_holds_every_size_in_a_form_all_of_windows_reads(self):
        self.assertEqual(sorted(self.pictures), sorted({**make_icons.FROM_PICTURE, **make_icons.REDRAWN}))
        self.assertTrue({16, 24, 32, 48, 256} <= set(self.pictures), "the sizes Windows asks for at 100 percent")
        for size, picture in self.pictures.items():
            if size == 256:
                # The largest is a PNG, as Windows itself keeps it: 256 x 256, eight bits a channel, colour with transparency.
                self.assertTrue(picture.startswith(PNG))
                self.assertEqual(struct.unpack_from(">IIBB", picture, 16), (256, 256, 8, 6))
                continue
            # The others are plain bitmaps: a 40-byte header, four bytes a pixel, then one bit a pixel in rows of whole 4 bytes.
            self.assertEqual(struct.unpack_from("<IiiHHI", picture, 0), (40, size, 2 * size, 1, 32, 0), size)
            self.assertEqual(len(picture), 40 + size * size * 4 + size * ((size + 31) // 32 * 4), size)

    def test_every_size_shows_the_tile_on_a_clear_ground(self):
        for size, picture in self.pictures.items():
            shown = pixels(picture)
            self.assertEqual((len(shown), len(shown[0])), (size, size))
            for y, x in ((0, 0), (0, size - 1), (size - 1, 0), (size - 1, size - 1)):
                self.assertEqual(shown[y][x][3], 0, f"{size}: the corners are clear, because the tile's corners are rounded")
            for x in (1 + size // 16, size - 2 - size // 16):          # left and right of the zero, half way down
                red, green, blue, solid = shown[size // 2][x]
                self.assertEqual(solid, 255, f"{size}: the tile is solid")
                self.assertLess(max(red, green, blue), 130, f"{size}: the tile is dark")
            if size < 256:
                # The bits after the colours tell programs that know only clear and solid which pixels are clear:
                # those that are more clear than solid.
                wide = (size + 31) // 32 * 4
                bits = picture[40 + size * size * 4:]
                for y, row in enumerate(shown[::-1]):
                    for x, pixel in enumerate(row):
                        self.assertEqual(bool(bits[y * wide + x // 8] & 0x80 >> x % 8), pixel[3] < 128, (size, x, y))

    def test_the_smallest_size_shows_the_zero_and_the_bar_sharply(self):
        shown = pixels(self.pictures[16])
        white, dark, red = shown[8][4], shown[8][5], shown[7][8]
        self.assertGreater(min(white[:3]), 235, "the zero's outer line fills its own column of pixels")
        self.assertLess(max(dark[:3]), 40, "a dark pixel separates the zero's two lines")
        self.assertTrue(red[0] > 200 and max(red[1:3]) < 90, "the bar crosses the middle in red")

    def test_a_file_that_is_not_a_whole_icon_is_refused(self):
        whole = make_icons.icon_file({16: b"sixteen", 256: b"the largest"})
        self.assertEqual(make_icons.icon_pictures(whole), {16: b"sixteen", 256: b"the largest"})
        for broken, reason in ((b"", "ends before"), (whole[:20], "ends before"), (whole[:-3], "not all there"),
                               (b"\x89PNG" + whole[4:], "does not begin"), (whole[:6] + b"\x10\x20" + whole[8:], "not square")):
            with self.assertRaises(ValueError) as refused:
                make_icons.icon_pictures(broken)
            self.assertIn(reason, str(refused.exception))


class DrawingCase(unittest.TestCase):
    def lines(self, size, rim):
        found = [{name: float(value) for name, value in re.findall(r'(\w+)="([\d.]+)"', shape)}
                 for shape in make_icons.marks(size, rim) if shape.startswith("<rect")]
        self.assertEqual(len(found), 2)
        return found

    def test_the_lines_of_the_zero_lie_on_whole_pixels(self):
        for size, rim in {**make_icons.REDRAWN, make_icons.TOP_BAR: 0}.items():
            outer, inner = self.lines(size, rim)
            for line in (outer, inner):
                # A line one pixel thick covers exactly one row or column when its middle is half a pixel from a whole number.
                self.assertEqual((line["x"] % 1, line["y"] % 1, line["width"] % 1, line["height"] % 1), (0.5, 0.5, 0, 0), size)
                self.assertEqual(line["x"] + line["width"] / 2, size / 2, f"{size}: the zero stands in the middle")
                self.assertTrue(rim < line["x"] and line["x"] + line["width"] < size - rim and rim < line["y"] and line["y"] + line["height"] < size - rim)
            self.assertEqual(outer["y"] + outer["height"] / 2, inner["y"] + inner["height"] / 2, f"{size}: both lines share a middle")
            self.assertGreaterEqual(inner["x"] - outer["x"], 2, f"{size}: a dark pixel stays between the two lines")
            self.assertGreaterEqual(inner["y"] - outer["y"], 2, size)
            self.assertGreaterEqual(inner["width"], 3, f"{size}: the inner line keeps a hole")

    def test_the_bar_is_never_too_thin_to_read_as_red(self):
        for size, rim in make_icons.REDRAWN.items():
            bar = next(shape for shape in make_icons.marks(size, rim) if shape.startswith("<polygon"))
            (x0, y0), (x1, y1), (x2, y2), (x3, y3) = [tuple(map(float, point.split(","))) for point in re.search(r'points="([^"]+)"', bar)[1].split()]
            thin, thick = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5, ((x3 - x2) ** 2 + (y3 - y2) ** 2) ** 0.5
            self.assertGreaterEqual(round(thin, 2), 1.5, size)
            self.assertGreaterEqual(thick, thin - 0.01, f"{size}: the bar grows thicker toward its upper end, as in the logo")
            self.assertTrue(x0 < size / 2 < x2 and y0 > size / 2 > y2, f"{size}: it runs from the lower left to the upper right")


class MadeFromTheLogoCase(unittest.TestCase):
    def test_the_icon_files_are_what_make_icons_makes_from_the_logo(self):
        files, pictures = make_icons.make()
        self.assertEqual(sorted(files), ["packaging/app.ico", "web/favicon.ico", "web/logo-small.svg", "web/logo.png"])
        self.assertEqual(files["web/logo-small.svg"], (WEB / "logo-small.svg").read_bytes(), "run python packaging\\make_icons.py")
        self.assertEqual(make_icons.icon_pictures(files["packaging/app.ico"]), pictures)
        self.assertEqual(make_icons.icon_pictures(files["web/favicon.ico"]), {size: pictures[size] for size in make_icons.BROWSER})
        self.assertEqual(files["web/logo.png"], pictures[256])
        kept = make_icons.icon_pictures(FOR_WINDOWS.read_bytes())
        self.assertEqual(sorted(kept), sorted(pictures))
        self.assertEqual((WEB / "logo.png").read_bytes(), kept[256], "the read-me's picture is the icon's largest size")
        for size in sorted(pictures):
            if kept[size] == pictures[size]:
                continue
            # Another version of PyMuPDF may smooth an edge or pack a PNG a little differently. The pictures must
            # still agree: nearly everywhere exactly, nowhere by much.
            now, then = pixels(pictures[size]), pixels(kept[size])
            apart = [abs(a - b) for row_now, row_then in zip(now, then) for one, other in zip(row_now, row_then) for a, b in zip(one, other)]
            self.assertLess(sum(apart) / len(apart), 0.5, f"{size}: run python packaging\\make_icons.py")
            self.assertLessEqual(max(apart), 48 if size in make_icons.REDRAWN else 3, f"{size}: run python packaging\\make_icons.py")

    def test_a_picture_that_cannot_be_an_icon_is_refused(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)

        def refused(name, picture):
            picture.save(Path(folder.name) / name)
            with self.assertRaises(make_icons.Problem) as caught:
                make_icons.make(Path(folder.name) / name)
            return str(caught.exception)

        def on_clear_ground(left, top, right, bottom, size=40):
            stored = bytearray(size * size * 4)
            for y in range(top, bottom):
                stored[(y * size + left) * 4:(y * size + right) * 4] = bytes((10, 10, 10, 255)) * (right - left)
            return fitz.Pixmap(fitz.csRGB, size, size, bytes(stored), True)

        no_clear_ground = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 8), False)
        no_clear_ground.clear_with(40)
        self.assertIn("clear ground", refused("solid.png", no_clear_ground))
        self.assertIn("nothing solid", refused("empty.png", on_clear_ground(0, 0, 0, 0)))
        # A shape twice as wide as it is tall is found exactly, and is no icon.
        wide = on_clear_ground(4, 14, 36, 26)
        self.assertEqual(make_icons.shape_box(make_icons.as_picture(wide)), (4, 14, 36, 26))
        self.assertIn("32 x 12 pixels. An icon needs a square one", refused("wide.png", wide))


class UsedCase(Workspace):
    def test_the_page_the_read_me_and_the_shared_copy_use_the_files(self):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'<link rel="icon"[^>]*>', page), ['<link rel="icon" href="/favicon.ico">'])
        self.assertIn('<span class="logo" aria-hidden="true"></span>', page)
        self.assertEqual(re.findall(r"\.logo\s*\{[^}]*\}", (WEB / "shell.css").read_text(encoding="utf-8"))[0].count('url("/logo-small.svg")'), 1)
        self.assertIn('<img src="web/logo.png" alt="The MarkZeroPDF logo"', (HOME / "README.md").read_text(encoding="utf-8"))
        shared = {name for _, name in distribution._members()}
        self.assertTrue({"MarkZeroPDF/web/favicon.ico", "MarkZeroPDF/web/logo-small.svg", "MarkZeroPDF/web/logo.png"} <= shared)
        self.assertFalse([name for name in shared if "packaging" in name], "the logo's master and the script that makes the icons stay with the source")

    def test_the_service_hands_them_out_as_pictures(self):
        server = qc.LocalServer(("127.0.0.1", 0), qc.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(thread.join, 5); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        feed = patch.object(live, "feed", live.Feed()); feed.start(); self.addCleanup(feed.stop)
        for name, kind in (("favicon.ico", "image/x-icon"), ("logo-small.svg", "image/svg+xml"), ("logo.png", "image/png")):
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/{name}", timeout=30) as reply:
                self.assertEqual((reply.status, reply.headers["Content-Type"], reply.headers["X-Content-Type-Options"]), (200, kind, "nosniff"))
                self.assertEqual(reply.read(), (WEB / name).read_bytes())


if __name__ == "__main__":
    unittest.main()
