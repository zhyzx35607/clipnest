"""本机 Tesseract 图片文字识别。"""

from .recognizer import ImageTextError, recognize_image

__all__ = ["ImageTextError", "recognize_image"]
