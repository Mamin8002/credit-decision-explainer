import io

from PIL import Image

import documents
from income_table import Cell, recognize
from product import create_app


def certificate(total="120000.06", missing_month=None, wrong_amount=False):
    """Synthetic 12-month table with overlapping OCR boxes and lost separators."""
    cells = [Cell(1000, 100, 100, 20, "1151078")]
    for month in range(1, 13):
        x = 100 if month <= 6 else 600
        y = 400 + ((month - 1) % 6) * 24
        if month != missing_month:
            cells.append(Cell(x, y + 2, 28, 27, f"{month:02}"))
        cells.append(Cell(x + 65, y, 52, 28, "2000"))
        amount = "10000.06" if month == 1 else "1000000"
        if month == 6 and wrong_amount:
            amount = "20000.00"
        cells.append(Cell(x + 185, y - 3, 85, 29, amount))
    cells += [
        Cell(430, 700, 100, 28, total),
        Cell(1000, 700, 70, 28, "15600"),
    ]
    return cells


def test_annual_table_reconciles_missing_separator_and_month():
    result = recognize(certificate(missing_month=11))
    assert result == {
        "monthly_income": 10000.01,
        "total_income": 120000.06,
        "months": 12,
        "method": "annual_total_reconciled",
    }


def test_inconsistent_or_incomplete_table_is_not_prefilled():
    assert recognize(certificate(wrong_amount=True))["monthly_income"] is None
    assert recognize(certificate(missing_month=12))["monthly_income"] is None
    assert recognize([Cell(20, 20, 50, 20, "100000")]) is None


def test_document_api_uses_verified_mean_instead_of_one_month(tmp_path, monkeypatch):
    cells = certificate(missing_month=11)
    monkeypatch.setattr(documents, "image_ocr", lambda image: ("1151078", cells))

    def unexpected_model(*args):
        raise AssertionError("A recognized income table must not be sent to Qwen")

    monkeypatch.setattr(documents, "read_income", unexpected_model)
    app = create_app(tmp_path / "test.db", scorer=object(), testing=True)
    client = app.test_client()
    assert client.post("/api/auth/register", json={
        "name": "Учебный клиент", "email": "income@example.com",
        "password": "test-password", "passport": "0000000001", "synthetic": True,
    }).status_code == 201
    image = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(image, format="WEBP")
    raw = image.getvalue()
    def upload():
        response = client.post("/api/documents", data={"file": (io.BytesIO(raw), "sample.webp")})
        assert response.status_code == 201, response.json
        return response.json
    result = upload()
    assert result["monthly_income"] == 10000.01
    assert result["candidates"] == [10000.01]
    assert result["income_details"]["total_income"] == 120000.06
    cells[:] = certificate(wrong_amount=True)
    result = upload()
    assert result["monthly_income"] is None
    assert result["candidates"] == []
    assert result["income_details"]["method"] == "unverified_table"
