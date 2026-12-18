import pytest

from receipt_flow.domain.names import clean_supplier_name


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("GRACIELE  SANTOS\nDE MORAES", "GRACIELE SANTOS DE MORAES"),
        ("Leroy Merlin", "Leroy Merlin"),
        ("AT\nautoridade\ntributária e aduaneira", None),
        ("Autoridade Tributária e Aduaneira", None),
        ("Portal das Finanças", None),
        ("AT", None),
        ("AT - Faturas", None),
        ("ATELIER Lda", "ATELIER Lda"),
        ("  ", None),
        (None, None),
    ],
)
def test_clean_supplier_name(raw, clean):
    assert clean_supplier_name(raw) == clean
