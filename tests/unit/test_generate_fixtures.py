from datetime import date

import pytest

from receipt_flow.adapters.fakes import FakeDocumentAnalyzer, FakeLlm
from receipt_flow.adapters.qr_decoder import ZxingQrDecoder
from receipt_flow.domain.models import ExtractionSource
from receipt_flow.extraction.cascade import ExtractionCascade
from scripts.generate_fixtures import generate, main

FIXTURES = generate(count=3, seed=1, today=date(2024, 6, 30))


@pytest.mark.parametrize("fixture", FIXTURES, ids=[f.name for f in FIXTURES])
def test_rendered_documents_go_through_the_real_qr_layer(fixture):
    cascade = ExtractionCascade(ZxingQrDecoder(), FakeDocumentAnalyzer(), FakeLlm(), threshold=0.8)
    result = cascade.from_document(fixture.content, fixture.mime_type, lambda _data: ())
    assert result.layers_run == (ExtractionSource.QR,)
    data = result.data
    assert data.total is not None
    assert data.total.value == fixture.invoice.total
    assert data.supplier_nif is not None
    assert data.supplier_nif.value == fixture.invoice.supplier_nif


def test_generation_is_reproducible():
    again = generate(count=3, seed=1, today=date(2024, 6, 30))
    assert [f.invoice for f in again] == [f.invoice for f in FIXTURES]


def test_cli_writes_files(tmp_path, capsys):
    assert main(["--out", str(tmp_path), "--count", "1"]) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fatura-01.pdf", "talao-01.jpg"]
    assert "wrote 2 files" in capsys.readouterr().out
