"""Generate synthetic invoices and receipts (PDF and JPG) with a real AT QR code.

Nothing is real: NIFs are random but pass the check digit, and the supplier and buyer
names are made up. The files exercise the whole cascade (QR decoding included) without
real samples, which stay in the gitignored ``samples/`` folder.

Usage: ``uv run python -m scripts.generate_fixtures --out data/fixtures --count 5``
(``data/`` is gitignored).
"""

import argparse
import io
import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import zxingcpp
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from receipt_flow.synthetic import DEFAULT_RATES, SyntheticInvoice, make_nif

A4 = (1240, 1754)  # 150 dpi
RECEIPT = (600, 1300)
SUPPLIERS = ("Materiais Alfa, Lda", "Ferragens Beta, SA", "Drogaria Gama", "Madeiras Delta, Lda")


@dataclass(frozen=True, slots=True)
class Fixture:
    """A rendered document and the invoice it encodes."""

    name: str
    content: bytes
    mime_type: str
    invoice: SyntheticInvoice
    supplier_name: str


def random_invoice(rng: random.Random, today: date) -> tuple[SyntheticInvoice, str]:
    """A consistent random invoice from the last 60 days."""
    rates = rng.sample(DEFAULT_RATES, k=rng.randint(1, 2))
    bases = {rate: Decimal(rng.randint(100, 50000)) / 100 for rate in rates}
    number = rng.randint(1, 9999)
    invoice = SyntheticInvoice(
        supplier_nif=make_nif(rng),
        buyer_nif=make_nif(rng),
        issue_date=today - timedelta(days=rng.randint(0, 60)),
        document_id=f"FT A{today.year}/{number}",
        atcud=f"JF{rng.randint(1000, 9999)}-{number}",
        bases=bases,
    )
    return invoice, rng.choice(SUPPLIERS)


def qr_image(payload: str, scale: int = 4) -> Image.Image:
    """Render a QR code as a grayscale image (with quiet zone)."""
    barcode = zxingcpp.create_barcode(payload, zxingcpp.BarcodeFormat.QRCode)
    view = memoryview(barcode.to_image(scale=scale, add_quiet_zones=True))
    shape = view.shape
    if shape is None:  # pragma: no cover - zxing images are 2-D
        msg = "unexpected QR image shape"
        raise RuntimeError(msg)
    return Image.frombytes("L", (shape[1], shape[0]), bytes(view))


def _text_lines(invoice: SyntheticInvoice, supplier: str) -> list[str]:
    lines = [
        supplier,
        f"NIF: {invoice.supplier_nif}",
        "",
        f"FATURA {invoice.document_id}",
        f"Data: {invoice.issue_date:%d-%m-%Y}",
        f"ATCUD: {invoice.atcud}",
        f"NIF adquirente: {invoice.buyer_nif}",
        "",
    ]
    for rate in sorted(invoice.bases):
        base = invoice.bases[rate]
        lines.append(f"Base {rate}%: {base:.2f} EUR   IVA: {invoice.vat(rate):.2f} EUR")
    lines += ["", f"Total IVA: {invoice.total_vat:.2f} EUR", f"TOTAL: {invoice.total:.2f} EUR"]
    return [line.replace(".", ",") if "EUR" in line else line for line in lines]


def render_page(invoice: SyntheticInvoice, supplier: str, size: tuple[int, int]) -> Image.Image:
    """Draw the document text and its QR code on a white page."""
    page = Image.new("L", size, 255)
    draw = ImageDraw.Draw(page)
    font_size = max(size[0] // 40, 14)
    font = ImageFont.load_default(size=font_size)
    y = size[1] // 20
    for line in _text_lines(invoice, supplier):
        draw.text((size[0] // 15, y), line, fill=0, font=font)
        y += int(font_size * 1.6)
    qr = qr_image(invoice.qr_payload(), scale=max(size[0] // 300, 3))
    page.paste(qr, (size[0] // 15, y + 20))
    return page


def as_pdf(page: Image.Image) -> bytes:
    """Encode a page as a one-page PDF."""
    buffer = io.BytesIO()
    page.convert("RGB").save(buffer, "PDF", resolution=150)
    return buffer.getvalue()


def as_photo(page: Image.Image, rng: random.Random) -> bytes:
    """Encode a page as a slightly rotated, blurred JPEG, like a phone photo."""
    photo = page.rotate(rng.uniform(-3, 3), expand=True, fillcolor=235)
    photo = photo.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 0.8)))
    buffer = io.BytesIO()
    photo.convert("RGB").save(buffer, "JPEG", quality=80)
    return buffer.getvalue()


def generate(count: int, seed: int, today: date) -> list[Fixture]:
    """Build ``count`` invoices, each as a PDF and as a receipt photo."""
    rng = random.Random(seed)  # noqa: S311 - reproducible synthetic data
    fixtures: list[Fixture] = []
    for index in range(1, count + 1):
        invoice, supplier = random_invoice(rng, today)
        fixtures.append(
            Fixture(
                f"fatura-{index:02d}.pdf",
                as_pdf(render_page(invoice, supplier, A4)),
                "application/pdf",
                invoice,
                supplier,
            )
        )
        fixtures.append(
            Fixture(
                f"talao-{index:02d}.jpg",
                as_photo(render_page(invoice, supplier, RECEIPT), rng),
                "image/jpeg",
                invoice,
                supplier,
            )
        )
    return fixtures


def main(argv: list[str] | None = None) -> int:
    """Write fixtures to a folder."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("data/fixtures"))
    parser.add_argument("--count", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    for fixture in generate(args.count, args.seed, date.today()):  # noqa: DTZ011 - local business date is fine for fake data
        (args.out / fixture.name).write_bytes(fixture.content)
    print(f"wrote {args.count * 2} files to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
