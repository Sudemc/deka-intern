"""Unit tests for DigiKeyProvider, MouserProvider, and CloudLLMClient."""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from bom_enricher.providers import (
    CloudLLMClient,
    DigiKeyProvider,
    MouserProvider,
    normalize_distributor_parameters,
)


def test_normalize_distributor_parameters_maps_digikey_attributes():
    raw_params = {
        "Mounting Type": "Surface Mount",
        "Package / Case": "0805 (2012 Metric)",
        "Resistance": "10 kOhms",
        "Tolerance": "±1%",
        "Power (Watts)": "0.125W, 1/8W",
        "Composition": "Thick Film",
    }
    specs = normalize_distributor_parameters(
        raw_params,
        category_text="Chip Resistor - Surface Mount",
        description_text="RES SMD 10K OHM 1% 1/8W 0805",
        manufacturer_name="Yageo",
        part_number="RC0805FR-0710KL",
    )
    assert specs["mounting"] == "SMD"
    assert specs["package"] == "0805"
    assert specs["resistance_str"] in ("10k", "10K")
    assert specs["tolerance"] == "1%"
    assert specs["manufacturer"] == "Yageo"


def test_normalize_distributor_parameters_maps_connector_attributes():
    raw_params = {
        "Connector Type": "Header",
        "Contact Type": "Male Pin",
        "Number of Positions": "4",
        "Pitch - Mating": '0.050" (1.27mm)',
        "Mounting Type": "Through Hole",
        "Mounting Angle": "Vertical",
    }
    specs = normalize_distributor_parameters(
        raw_params,
        category_text="Rectangular Connectors - Headers, Male Pins",
        description_text="CONN HEADER VERT 4POS 1.27MM",
        manufacturer_name="Molex",
        part_number="90325-0004",
    )
    assert specs["mounting"] == "TH"
    assert specs["pin_type"] == "Erkek"
    assert specs["pin_number"] == "4 pin"
    assert specs["pitch"] == "1.27mm"
    assert specs["angle"] == "180°(Dik)"
    assert specs["manufacturer"] == "Molex"


def test_digikey_provider_unconfigured_returns_none(monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    provider = DigiKeyProvider()
    assert provider.is_configured() is False
    assert provider.lookup_part("RC0805FR-0710KL") is None


def test_digikey_provider_oauth_and_lookup_success():
    provider = DigiKeyProvider(client_id="dk-id", client_secret="dk-secret")
    assert provider.is_configured() is True

    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"access_token": "dk-token-123", "expires_in": 1800}

    search_resp = MagicMock(status_code=200)
    search_resp.json.return_value = {
        "Products": [
            {
                "ManufacturerProductNumber": "CL21B104KBCNNNC",
                "Manufacturer": {"Name": "Samsung Electro-Mechanics"},
                "Description": {
                    "ProductDescription": "CAP CER 0.1UF 50V X7R 0805",
                    "DetailedDescription": "0.1 µF ±10% 50V Ceramic Capacitor X7R 0805 (2012 Metric)",
                },
                "Category": {"Name": "Ceramic Capacitors"},
                "DatasheetUrl": "https://example.com/cl21b104.pdf",
                "Parameters": [
                    {"ParameterText": "Capacitance", "ValueText": "0.1 µF"},
                    {"ParameterText": "Voltage - Rated", "ValueText": "50V"},
                    {"ParameterText": "Tolerance", "ValueText": "±10%"},
                    {"ParameterText": "Temperature Coefficient", "ValueText": "X7R"},
                    {"ParameterText": "Mounting Type", "ValueText": "Surface Mount, MLCC"},
                    {"ParameterText": "Package / Case", "ValueText": "0805 (2012 Metric)"},
                ],
            }
        ]
    }

    with patch("httpx.post", side_effect=[token_resp, search_resp]) as mock_post:
        res = provider.lookup_part("CL21B104KBCNNNC")
        assert res is not None
        assert res["source"] == "digikey_api"
        assert res["material_type"] == "CAP"
        assert res["manufacturer"] == "Samsung"
        assert res["datasheet_url"] == "https://example.com/cl21b104.pdf"
        assert res["specs"]["mounting"] == "SMD"
        assert res["specs"]["package"] == "0805"
        assert res["specs"]["voltage"] == "50V"
        assert mock_post.call_count == 2


def test_mouser_provider_lookup_success():
    provider = MouserProvider(api_key="mouser-key-123")
    assert provider.is_configured() is True

    mouser_resp = MagicMock(status_code=200)
    mouser_resp.json.return_value = {
        "SearchResults": {
            "Parts": [
                {
                    "ManufacturerPartNumber": "SMAJ30CA",
                    "Manufacturer": "Littelfuse",
                    "Category": "TVS Diodes - Transient Voltage Suppressors",
                    "Description": "TVS DIODE 30VWM 48.4VC DO214AC SMA",
                    "DataSheetUrl": "https://example.com/smaj30ca.pdf",
                    "ProductAttributes": [
                        {"AttributeName": "Mounting Style", "AttributeValue": "SMD/SMT"},
                        {"AttributeName": "Package / Case", "AttributeValue": "DO-214AC (SMA)"},
                    ],
                }
            ]
        }
    }

    with patch("httpx.post", return_value=mouser_resp):
        res = provider.lookup_part("SMAJ30CA")
        assert res is not None
        assert res["source"] == "mouser_api"
        assert res["material_type"] == "DIO"
        assert res["specs"]["mounting"] == "SMD"
        assert res["specs"]["package"] == "SMA"


def test_cloud_llm_client_openai_text_and_image_extraction():
    client = CloudLLMClient(provider="openai", api_key="sk-test-123", model="gpt-4o-mini")
    assert client.is_available() is True

    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": '{"material_type": "CON", "confidence": 0.96, "manufacturer": "Wurth", "specs": {"mounting": "SMD", "type_connector": "Socket", "pin_type": "Dişi", "pitch": "2.54mm", "pin_number": "4 pin", "angle": "180°(Dik)"}}'
                }
            }
        ]
    }

    with patch("httpx.post", return_value=mock_resp) as mock_post:
        res = client.extract_specs_from_text(
            "WR-PHD 2.54mm SMT Socket Header 4 Pins",
            target_pn="61000413321",
            material_type_hint="CON",
        )
        assert res is not None
        assert client.last_status == "success"
        assert res["material_type"] == "CON"
        assert res["specs"]["pin_type"] == "Dişi"
        assert res["specs"]["pitch"] == "2.54mm"
        mock_post.assert_called_once()


def test_cloud_llm_client_gemini_extraction():
    client = CloudLLMClient(provider="gemini", api_key="AIza-test-123", model="gemini-2.5-flash")
    assert client.is_available() is True

    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": '{"material_type": "DIO", "confidence": 0.94, "manufacturer": "Panjit", "specs": {"mounting": "SMD", "package": "SOD123", "type_diode": "Schottky", "voltage": "20V", "current": "500mA"}}'
                        }
                    ]
                }
            }
        ]
    }

    with patch("httpx.post", return_value=mock_resp) as mock_post:
        res = client.extract_specs_from_images(
            images=["base64_dummy"],
            target_pn="SS0520",
            material_type_hint="DIO",
        )
        assert res is not None
        assert client.last_status == "success"
        assert res["material_type"] == "DIO"
        assert res["specs"]["voltage"] == "20V"
        mock_post.assert_called_once()
