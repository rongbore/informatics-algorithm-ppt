import os
import tempfile
import unittest
from pathlib import Path
import sys

# unittest discovery may run from the parent `skills` directory, so make the
# engine root explicit before importing its scripts namespace.
ENGINE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ENGINE_ROOT))

from scripts.build_dsu_v30_animations import resolve_font_paths


class TestDsuFontResolution(unittest.TestCase):
    def test_windows_microsoft_yahei_is_detected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fonts = root / "Fonts"
            fonts.mkdir()
            regular = fonts / "msyh.ttc"
            bold = fonts / "msyhbd.ttc"
            regular.write_bytes(b"font-placeholder")
            bold.write_bytes(b"font-placeholder")

            regular_path, bold_path = resolve_font_paths({"WINDIR": str(root)})

            self.assertEqual(regular_path, str(regular))
            self.assertEqual(bold_path, str(bold))

    def test_explicit_font_override_takes_precedence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            override = root / "custom-cjk.ttc"
            override.write_bytes(b"font-placeholder")

            regular_path, bold_path = resolve_font_paths({
                "WINDIR": str(root / "no-windows-fonts"),
                "VIDEO_BUILDER_FONT_FILE": str(override),
            })

            self.assertEqual(regular_path, str(override))
            self.assertEqual(bold_path, str(override))


if __name__ == "__main__":
    unittest.main()
