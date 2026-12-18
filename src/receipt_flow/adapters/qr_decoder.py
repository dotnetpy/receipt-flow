"""QR decoding for photos and PDFs (zxing-cpp + pypdfium2 + Pillow).

PDF pages are rendered to images first; only the first pages are scanned because the
AT QR code sits on the first page of a fatura (and the last page of long ones, which
the page limit trades off for speed).
"""

import io
import logging

import pypdfium2 as pdfium
import zxingcpp
from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)

PDF_MIME = "application/pdf"
MAX_PDF_PAGES = 3
RENDER_SCALE = 3  # ~216 dpi: small QR codes on A4 decode reliably
QR_FORMATS = zxingcpp.barcode_formats_from_str("QRCode")


class ZxingQrDecoder:
    """Implements :class:`receipt_flow.ports.QrDecoder`."""

    def decode(self, content: bytes, mime_type: str) -> list[str]:
        """Return the text of every QR code found (empty when the file is unreadable)."""
        try:
            images = self._pdf_pages(content) if mime_type == PDF_MIME else [self._image(content)]
        except (UnidentifiedImageError, pdfium.PdfiumError, OSError):
            logger.info("could not open the file to look for QR codes")
            return []
        found: list[str] = []
        for image in images:
            barcodes = zxingcpp.read_barcodes(image, formats=QR_FORMATS)
            found.extend(barcode.text for barcode in barcodes if barcode.valid)
        return found

    @staticmethod
    def _image(content: bytes) -> Image.Image:
        with Image.open(io.BytesIO(content)) as image:
            return image.convert("L")

    @staticmethod
    def _pdf_pages(content: bytes) -> list[Image.Image]:
        pdf = pdfium.PdfDocument(content)
        try:
            pages = range(min(len(pdf), MAX_PDF_PAGES))
            return [pdf[index].render(scale=RENDER_SCALE).to_pil().convert("L") for index in pages]
        finally:
            pdf.close()
