"""图片文字识别、修订持久化与搜索的精简功能检查。"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from clipnest.collections import CollectionStore
from clipnest.image_text import recognize_image

FONT_PATH = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")


class ImageTextTests(unittest.TestCase):
    def test_recognize_image_normalizes_language_list(self) -> None:
        language_list = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=b"List of available languages in \"tessdata\" (2):\nchi_sim\neng\n",
            stderr=b"",
        )
        recognition = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="识别结果".encode(),
            stderr=b"",
        )

        with (
            patch(
                "clipnest.image_text.recognizer.shutil.which",
                return_value="/usr/bin/tesseract",
            ),
            patch(
                "clipnest.image_text.recognizer.subprocess.run",
                side_effect=[language_list, recognition],
            ) as run,
        ):
            result = recognize_image(b"image", lang=" chi_sim + eng ")

        self.assertEqual(result, "识别结果")
        self.assertEqual(
            run.call_args_list[1].args[0][-2:], ["-l", "chi_sim+eng"]
        )

    def test_image_ocr_revision_survives_restart_and_drives_search(self) -> None:
        image = Image.new("RGB", (720, 110), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype(str(FONT_PATH), 42)
        draw.text((18, 18), "订单号 A202612345", font=font, fill="black")
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        image_bytes = buffer.getvalue()

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "clipnest.sqlite3"
            store = CollectionStore(database)
            clip = store.create_image_clip(
                "订单截图", image_bytes, "image/png", "订单截图.png"
            )
            original = recognize_image(image_bytes)
            self.assertIn("订单号", original)
            self.assertIn("A202612345", original)

            refreshed = f"{original}\n识别复核内容"
            store.update_image_text(clip["id"], raw_ocr_text=refreshed)
            self.assertEqual(
                store.get_image_text(clip["id"]),
                {"raw_ocr_text": refreshed, "corrected_ocr_text": refreshed},
            )

            corrected = "订单号 ZH-246801"
            store.update_image_text(clip["id"], corrected_ocr_text=corrected)
            latest_raw = f"{refreshed}\n再次识别的内容"
            store.update_image_text(clip["id"], raw_ocr_text=latest_raw)
            store.close()

            reopened = CollectionStore(database)
            try:
                text = reopened.get_image_text(clip["id"])
                self.assertEqual(text, {
                    "raw_ocr_text": latest_raw,
                    "corrected_ocr_text": corrected,
                })
                self.assertEqual(reopened.get_clip_image(clip["id"])["image_data"], image_bytes)
                self.assertEqual(
                    [item["id"] for item in reopened.list_clips(query="ZH-246801")],
                    [clip["id"]],
                )
                self.assertEqual(reopened.list_clips(query="A202612345"), [])
            finally:
                reopened.close()


if __name__ == "__main__":
    unittest.main()
