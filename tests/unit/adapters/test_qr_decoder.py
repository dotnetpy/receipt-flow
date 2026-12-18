import io

import zxingcpp
from PIL import Image

from receipt_flow.adapters.qr_decoder import ZxingQrDecoder

TEXT = "A:501234560*B:509876544*C:PT*D:FT*E:N*F:20240601*G:FT A/1*H:ABCD-1*I1:PT*N:0.00*O:1.00"


def qr_image(text: str = TEXT) -> Image.Image:
    barcode = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
    view = memoryview(barcode.to_image(scale=6, add_quiet_zones=True))
    shape = view.shape
    assert shape is not None
    image = Image.frombytes("L", (shape[1], shape[0]), bytes(view))
    page = Image.new("L", (image.width + 200, image.height + 300), 255)
    page.paste(image, (100, 150))
    return page


def encoded(image: Image.Image, fmt: str) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, fmt)
    return buffer.getvalue()


def test_reads_qr_from_photo():
    assert ZxingQrDecoder().decode(encoded(qr_image(), "PNG"), "image/png") == [TEXT]


def test_reads_qr_from_pdf():
    assert ZxingQrDecoder().decode(encoded(qr_image(), "PDF"), "application/pdf") == [TEXT]


def test_no_qr():
    blank = Image.new("L", (200, 200), 255)
    assert ZxingQrDecoder().decode(encoded(blank, "JPEG"), "image/jpeg") == []


def test_unreadable_files_yield_nothing():
    assert ZxingQrDecoder().decode(b"not an image", "image/jpeg") == []
    assert ZxingQrDecoder().decode(b"not a pdf", "application/pdf") == []
