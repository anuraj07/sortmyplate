import base64
import io
import json
import httpx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from app.core.config import settings
from app.main import app
from app.services.pdf_parser import pdf_parser


def _build_text_pdf(lines: list[str]) -> bytes:
    """Builds a minimal valid single-page PDF 1.4 containing selectable text lines."""
    stream_cmds = ["BT", "/F1 11 Tf", "40 740 Td", "14 TL"]
    for idx, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx == 0:
            stream_cmds.append(f"({escaped}) Tj")
        else:
            stream_cmds.append(f"T* ({escaped}) Tj")
    stream_cmds.append("ET")
    stream_bytes = "\n".join(stream_cmds).encode("latin-1", errors="replace")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)

    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return buf.getvalue()


def _build_blank_scanned_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_pdf_text_biomarker_extraction():
    sample_lab_report_text = """
    QUEST DIAGNOSTICS LABORATORY REPORT
    PATIENT: DEMO, ALEX    DOB: 1990-05-12
    TEST REQUESTED                     RESULT    REFERENCE RANGE    UNITS
    ---------------------------------------------------------------------
    Apolipoprotein B                   118       50-90              mg/dL (HIGH)
    Non-HDL Cholesterol                165       <130               mg/dL (HIGH)
    LDL Cholesterol                    142       <100               mg/dL (HIGH)
    HDL Cholesterol                    54        >40                mg/dL (NORMAL)
    Triglycerides                      182       <150               mg/dL (HIGH)
    Hemoglobin A1c                     5.8       4.0-5.6            %     (HIGH)
    Serum Ferritin                     18        30-200             ng/mL (LOW)
    High Sensitivity C-Reactive Prot   2.8       <1.0               mg/L  (HIGH)
    Vitamin B12                        290       200-900            pg/mL (NORMAL)
    Thyroid Stimulating Hormone (TSH)  2.4       0.4-4.5            mIU/L (NORMAL)
    """

    observations = pdf_parser.parse_biomarkers(sample_lab_report_text)
    assert len(observations) >= 8

    obs_map = {o.code: o for o in observations}
    assert "APOB" in obs_map
    assert obs_map["APOB"].numeric_value == 118.0
    assert obs_map["APOB"].status == "HIGH"

    assert "FERRITIN" in obs_map
    assert obs_map["FERRITIN"].numeric_value == 18.0
    assert obs_map["FERRITIN"].status == "LOW"

    assert "HBA1C" in obs_map
    assert obs_map["HBA1C"].numeric_value == 5.8

    assert "HDL_C" in obs_map
    assert obs_map["HDL_C"].numeric_value == 54.0

    assert "TRIGLYCERIDES" in obs_map
    assert obs_map["TRIGLYCERIDES"].numeric_value == 182.0
    assert obs_map["TRIGLYCERIDES"].status == "HIGH"

    assert "VITAMIN_B12" in obs_map
    assert obs_map["VITAMIN_B12"].numeric_value == 290.0

    assert "TSH" in obs_map
    assert obs_map["TSH"].numeric_value == 2.4


def test_scrub_pii_strips_identifiers_and_preserves_biomarkers():
    raw_report = """
    QUEST DIAGNOSTICS LABORATORY REPORT
    Patient Name: Priya Sharma    DOB: 1992-08-14    MRN: UH-99281
    Phone: +1-415-555-0199    Email: priya.private@gmail.com
    Referring Physician: Dr. R. Mehta
    Address: 420 Market St, San Francisco
    TEST NAME              RESULT    UNITS
    Apolipoprotein B       118       mg/dL
    Hemoglobin A1c         5.8       %
    """
    scrubbed = pdf_parser.scrub_pii(
        raw_report,
        user_full_name="Priya Sharma",
        user_email="priya.private@gmail.com",
    )

    assert "Priya" not in scrubbed
    assert "Sharma" not in scrubbed
    assert "priya.private@gmail.com" not in scrubbed
    assert "1992-08-14" not in scrubbed
    assert "UH-99281" not in scrubbed
    assert "555-0199" not in scrubbed
    assert "Mehta" not in scrubbed
    assert "Market St" not in scrubbed
    assert "QUEST DIAGNOSTICS LABORATORY REPORT" in scrubbed
    assert "TEST NAME" in scrubbed
    assert "Apolipoprotein B" in scrubbed
    assert "118" in scrubbed


def test_unit_normalization_and_bounds_enforced_in_python():
    raw_markers = [
        {"code": "APOB", "value": 1.18, "unit": "g/L"},
        {"code": "LDL_C", "value": 3.5, "unit": "mmol/L"},
        {"code": "HDL_C", "value": 1.5, "unit": "mmol/L"},
        {"code": "TRIGLYCERIDES", "value": 2.0, "unit": "mmol/L"},
        {"code": "HBA1C", "value": 42.0, "unit": "mmol/mol"},
        {"code": "FASTING_GLUCOSE", "value": 6.0, "unit": "mmol/L"},
        {"code": "HS_CRP", "value": 0.42, "unit": "mg/dL"},
        {"code": "VITAMIN_D3", "value": 50.0, "unit": "nmol/L"},
        {"code": "VITAMIN_B12", "value": 140.0, "unit": "pmol/L"},
        {"code": "URIC_ACID", "value": 446.0, "unit": "umol/L"},
        {"code": "TSH", "value": 2.1, "unit": "µIU/mL"},
        # Out-of-bounds hallucinated number and non-HDL should be safely rejected
        {"code": "APOB", "value": 9999, "unit": "mg/dL"},
        {"code": "NON_HDL", "value": 170, "unit": "mg/dL"},
        {"code": "FERRITIN", "value": 99999, "unit": "ng/mL"},
    ]
    obs_list = pdf_parser.build_observations_from_raw(raw_markers)
    obs = {o.code: o for o in obs_list}

    assert obs["APOB"].numeric_value == 118.0
    assert obs["APOB"].unit == "mg/dL"
    assert obs["APOB"].status == "HIGH"

    assert obs["LDL_C"].numeric_value == 135.34 or abs(obs["LDL_C"].numeric_value - 135.35) < 0.1
    assert obs["LDL_C"].status == "HIGH"

    assert abs(obs["HDL_C"].numeric_value - 58.01) < 0.1
    assert obs["HDL_C"].status == "NORMAL"

    assert abs(obs["TRIGLYCERIDES"].numeric_value - 177.14) < 0.1
    assert obs["TRIGLYCERIDES"].status == "HIGH"

    assert abs(obs["HBA1C"].numeric_value - 5.99) < 0.05
    assert obs["HBA1C"].status == "HIGH"

    assert abs(obs["FASTING_GLUCOSE"].numeric_value - 108.11) < 0.1
    assert obs["FASTING_GLUCOSE"].status == "HIGH"

    assert obs["HS_CRP"].numeric_value == 4.2
    assert obs["HS_CRP"].unit == "mg/L"
    assert obs["HS_CRP"].status == "HIGH"

    assert abs(obs["VITAMIN_D3"].numeric_value - 20.03) < 0.1
    assert obs["VITAMIN_D3"].status == "NORMAL"

    assert abs(obs["VITAMIN_B12"].numeric_value - 189.7) < 0.2
    assert obs["VITAMIN_B12"].status == "LOW"

    assert abs(obs["URIC_ACID"].numeric_value - 7.5) < 0.1
    assert obs["URIC_ACID"].status == "HIGH"

    assert obs["TSH"].numeric_value == 2.1
    assert obs["TSH"].unit == "mIU/L"
    assert obs["TSH"].status == "NORMAL"

    assert "FERRITIN" not in obs


def test_upload_text_pdf_with_gemini_redacted_text_and_zero_pii(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "AQ.fake-pdf-key")

    captured_payloads = []

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self) -> dict:
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, headers=None, json=None):
            assert url.endswith("/models/gemini-2.5-flash:generateContent")
            assert headers["x-goog-api-key"] == "AQ.fake-pdf-key"
            captured_payloads.append(json)
            return _FakeResponse(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"thought": True, "text": "internal thought trace"},
                                    {
                                        "text": (
                                            "```json\n"
                                            + json_module.dumps(
                                                {
                                                    "lab_provider": "Metropolis Healthcare",
                                                    "markers": [
                                                        {"code": "APOB", "value": 1.18, "unit": "g/L"},
                                                        {"code": "HBA1C", "value": 42, "unit": "mmol/mol"},
                                                        {"code": "HDL_C", "value": 1.5, "unit": "mmol/L"},
                                                    ],
                                                }
                                            )
                                            + "\n```"
                                        )
                                    },
                                ]
                            }
                        }
                    ]
                },
            )

    json_module = json
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    pdf_bytes = _build_text_pdf(
        [
            "METROPOLIS HEALTHCARE REPORT",
            "Patient Name: Priya Sharma    DOB: 1992-08-14    MRN: 88991234",
            "Phone: +1-415-555-0199    Email: priya.private@gmail.com",
            "Apolipoprotein B (ApoB)    1.18    g/L",
            "Glycosylated Haemoglobin    42     mmol/mol",
            "HDL Cholesterol            1.5     mmol/L",
        ]
    )

    with TestClient(app) as client:
        auth = client.post(
            "/v1/auth/google",
            json={"email": "priya.private@gmail.com", "name": "Priya Sharma"},
        ).json()
        headers = {"Authorization": f"Bearer {auth['access_token']}"}

        upload_resp = client.post(
            "/v1/health/biomarkers/upload-pdf",
            files={"file": ("metropolis_report.pdf", pdf_bytes, "application/pdf")},
            headers=headers,
        )
        assert upload_resp.status_code == 200
        panel = upload_resp.json()
        assert panel["lab_provider"] == "Metropolis Healthcare (AI Redacted Text)"
        assert panel["observations"]["APOB"]["numeric_value"] == 118.0
        assert panel["observations"]["APOB"]["unit"] == "mg/dL"
        assert panel["observations"]["APOB"]["status"] == "HIGH"
        assert abs(panel["observations"]["HBA1C"]["numeric_value"] - 5.99) < 0.05
        assert abs(panel["observations"]["HDL_C"]["numeric_value"] - 58.01) < 0.1

        latest_resp = client.get("/v1/health/biomarkers/latest", headers=headers)
        assert latest_resp.status_code == 200
        assert latest_resp.json()["observations"]["APOB"]["numeric_value"] == 118.0

    assert len(captured_payloads) == 1
    sent_payload_str = json.dumps(captured_payloads[0])
    assert "inline_data" not in sent_payload_str
    for pii in ["Priya", "Sharma", "priya.private@gmail.com", "1992-08-14", "88991234", "555-0199"]:
        assert pii not in sent_payload_str


def test_upload_scanned_pdf_triggers_gemini_multimodal_and_blocks_without_ai(monkeypatch):
    scanned_pdf = _build_blank_scanned_pdf()

    with TestClient(app) as client:
        auth = client.post(
            "/v1/auth/google",
            json={"email": "scan.user@gmail.com", "name": "Scan User"},
        ).json()
        headers = {"Authorization": f"Bearer {auth['access_token']}"}

        # 1. Offline/mock mode refuses unreadable scanned PDF clearly
        offline_resp = client.post(
            "/v1/health/biomarkers/upload-pdf",
            files={"file": ("scanned_lab.pdf", scanned_pdf, "application/pdf")},
            headers=headers,
        )
        assert offline_resp.status_code == 422
        assert "scanned or image-only" in offline_resp.json()["detail"].lower()

        # 2. Gemini Multimodal Vision extracts scanned PDF natively
        monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
        monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")
        monkeypatch.setattr(settings, "GEMINI_API_KEY", "AQ.fake-mm-key")

        captured_payloads = []

        class _FakeResponse:
            def __init__(self, status_code: int, payload: dict):
                self.status_code = status_code
                self._payload = payload
                self.text = json.dumps(payload)

            def json(self) -> dict:
                return self._payload

        class _FakeAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def post(self, url: str, headers=None, json=None):
                captured_payloads.append(json)
                return _FakeResponse(
                    200,
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {
                                            "text": json_module.dumps(
                                                {
                                                    "lab_provider": "Dr Lal PathLabs",
                                                    "markers": [
                                                        {"code": "TSH", "value": 6.4, "unit": "uIU/mL"},
                                                        {"code": "VITAMIN_B12", "value": 175, "unit": "pg/mL"},
                                                    ],
                                                }
                                            )
                                        }
                                    ]
                                }
                            }
                        ]
                    },
                )

        json_module = json
        monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

        mm_resp = client.post(
            "/v1/health/biomarkers/upload-pdf",
            files={"file": ("scanned_lab.pdf", scanned_pdf, "application/pdf")},
            headers=headers,
        )
        assert mm_resp.status_code == 200
        panel = mm_resp.json()
        assert panel["lab_provider"] == "Dr Lal PathLabs (Gemini Multimodal)"
        assert panel["observations"]["TSH"]["numeric_value"] == 6.4
        assert panel["observations"]["TSH"]["unit"] == "mIU/L"
        assert panel["observations"]["TSH"]["status"] == "HIGH"
        assert panel["observations"]["VITAMIN_B12"]["numeric_value"] == 175.0
        assert panel["observations"]["VITAMIN_B12"]["status"] == "LOW"

    assert len(captured_payloads) == 1
    parts = captured_payloads[0]["contents"][0]["parts"]
    assert parts[0]["inline_data"]["mime_type"] == "application/pdf"
    assert base64.b64decode(parts[0]["inline_data"]["data"]) == scanned_pdf


def test_upload_text_pdf_falls_back_to_regex_when_gemini_fails(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "AQ.fake-fail-key")

    class _FakeErrorResponse:
        status_code = 500
        text = "Upstream error"

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, *args, **kwargs):
            return _FakeErrorResponse()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    pdf_bytes = _build_text_pdf(
        [
            "QUEST DIAGNOSTICS LABORATORY REPORT",
            "Patient Name: Fallback User    DOB: 1991-01-01",
            "Apolipoprotein B    122    50-90    mg/dL",
            "Serum Ferritin      22     30-200   ng/mL",
        ]
    )

    with TestClient(app) as client:
        auth = client.post(
            "/v1/auth/google",
            json={"email": "fallback@gmail.com", "name": "Fallback User"},
        ).json()
        headers = {"Authorization": f"Bearer {auth['access_token']}"}

        resp = client.post(
            "/v1/health/biomarkers/upload-pdf",
            files={"file": ("report.pdf", pdf_bytes, "application/pdf")},
            headers=headers,
        )
        assert resp.status_code == 200
        panel = resp.json()
        assert panel["lab_provider"] == "Extracted from report.pdf"
        assert panel["observations"]["APOB"]["numeric_value"] == 122.0
        assert panel["observations"]["FERRITIN"]["numeric_value"] == 22.0


def test_hybrid_pdf_escalates_to_multimodal_and_validates_bad_uploads(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "AQ.fake-hybrid-key")

    call_count = 0

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self) -> dict:
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, headers=None, json=None):
            nonlocal call_count
            call_count += 1
            parts = json["contents"][0]["parts"]
            if "inline_data" not in parts[0]:
                # 1st attempt (text layer had boilerplate only) -> return empty markers
                return _FakeResponse(
                    200,
                    {"candidates": [{"content": {"parts": [{"text": json_module.dumps({"lab_provider": "Apollo Diagnostics", "markers": []})}]}}]},
                )
            # 2nd attempt (multimodal escalation reads embedded table image)
            return _FakeResponse(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json_module.dumps(
                                            {
                                                "lab_provider": "Apollo Diagnostics",
                                                "markers": [{"code": "TRIGLYCERIDES", "value": 2.2, "unit": "mmol/L"}],
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                },
            )

    json_module = json
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    # Text layer has >50 chars & digit (lab letterhead), no actual table values in text
    hybrid_pdf = _build_text_pdf(
        [
            "APOLLO DIAGNOSTICS CLINICAL BIOCHEMISTRY REPORT PAGE 1 OF 2",
            "Accredited Lab ISO 15189 - Scanned result image attached on page",
        ]
    )

    with TestClient(app) as client:
        auth = client.post(
            "/v1/auth/google",
            json={"email": "hybrid@gmail.com", "name": "Hybrid User"},
        ).json()
        headers = {"Authorization": f"Bearer {auth['access_token']}"}

        # Non-PDF rejected
        bad_ext = client.post(
            "/v1/health/biomarkers/upload-pdf",
            files={"file": ("notes.txt", b"hello", "text/plain")},
            headers=headers,
        )
        assert bad_ext.status_code == 400

        # Corrupt PDF rejected cleanly with 422
        bad_pdf = client.post(
            "/v1/health/biomarkers/upload-pdf",
            files={"file": ("corrupt.pdf", b"%PDF-broken-content", "application/pdf")},
            headers=headers,
        )
        assert bad_pdf.status_code == 422

        # Hybrid PDF escalates from redacted text -> Gemini multimodal
        ok_resp = client.post(
            "/v1/health/biomarkers/upload-pdf",
            files={"file": ("apollo_hybrid.pdf", hybrid_pdf, "application/pdf")},
            headers=headers,
        )
        assert ok_resp.status_code == 200
        panel = ok_resp.json()
        assert call_count == 2
        assert panel["lab_provider"] == "Apollo Diagnostics (Gemini Multimodal)"
        assert abs(panel["observations"]["TRIGLYCERIDES"]["numeric_value"] - 194.85) < 0.1
        assert panel["observations"]["TRIGLYCERIDES"]["status"] == "HIGH"


def test_upload_pdf_merges_with_existing_panel_and_preserves_zone_b_encryption(monkeypatch):
    import asyncio
    from sqlalchemy import select
    from app.core.crypto import fle_service
    from app.db.base import AsyncSessionLocal
    from app.db.models import BiomarkerPanelDB

    first_pdf = _build_text_pdf(
        [
            "QUEST DIAGNOSTICS LABORATORY REPORT",
            "Patient Name: Merge User    DOB: 1990-02-02",
            "Apolipoprotein B    122    50-90    mg/dL",
            "Serum Ferritin      22     30-200   ng/mL",
        ]
    )
    second_pdf = _build_text_pdf(
        [
            "LABCORP FOLLOW UP REPORT",
            "Patient Name: Merge User    DOB: 1990-02-02",
            "Apolipoprotein B    94     50-90    mg/dL",
            "Hemoglobin A1c      5.9    4.0-5.6  %",
        ]
    )

    with TestClient(app) as client:
        auth = client.post(
            "/v1/auth/google",
            json={"email": "merge.user@gmail.com", "name": "Merge User"},
        ).json()
        headers = {"Authorization": f"Bearer {auth['access_token']}"}
        subject_token = auth["subject_token"]

        # 1. First-ever upload
        first_resp = client.post(
            "/v1/health/biomarkers/upload-pdf",
            files={"file": ("first_panel.pdf", first_pdf, "application/pdf")},
            headers=headers,
        )
        assert first_resp.status_code == 200
        first_data = first_resp.json()
        assert first_data["subject_token"] == subject_token
        assert first_data["lab_provider"] == "Extracted from first_panel.pdf"
        assert first_data["extracted_count"] == 2
        assert first_data["preserved_count"] == 0
        assert first_data["merged_total_count"] == 2
        assert first_data["observations"]["APOB"]["numeric_value"] == 122.0
        assert first_data["observations"]["APOB"]["status"] == "HIGH"
        assert first_data["observations"]["FERRITIN"]["numeric_value"] == 22.0
        assert first_data["observations"]["FERRITIN"]["status"] == "LOW"

        # 2. Follow-up upload with a detected provider: updates APOB, adds HBA1C, preserves FERRITIN
        orig_parse = pdf_parser.parse_pdf_report

        async def _parse_with_provider(contents, filename, user_full_name=None, user_email=None):
            obs, _, mode = await orig_parse(
                contents,
                filename=filename,
                user_full_name=user_full_name,
                user_email=user_email,
            )
            return obs, "LabCorp", mode

        monkeypatch.setattr(pdf_parser, "parse_pdf_report", _parse_with_provider)

        second_resp = client.post(
            "/v1/health/biomarkers/upload-pdf",
            files={"file": ("followup_panel.pdf", second_pdf, "application/pdf")},
            headers=headers,
        )
        assert second_resp.status_code == 200
        second_data = second_resp.json()
        assert second_data["lab_provider"] == "LabCorp"
        assert second_data["extracted_count"] == 2
        assert second_data["preserved_count"] == 1
        assert second_data["merged_total_count"] == 3
        assert second_data["observations"]["APOB"]["numeric_value"] == 94.0
        assert second_data["observations"]["APOB"]["status"] == "NORMAL"
        assert second_data["observations"]["HBA1C"]["numeric_value"] == 5.9
        assert second_data["observations"]["HBA1C"]["status"] == "HIGH"
        assert second_data["observations"]["FERRITIN"]["numeric_value"] == 22.0
        assert second_data["observations"]["FERRITIN"]["status"] == "LOW"

        # 3. Follow-up upload with empty detected provider keeps existing LabCorp provider
        third_pdf = _build_text_pdf(
            [
                "PARTIAL ADDON REPORT",
                "Triglycerides    175    <150    mg/dL",
            ]
        )

        async def _parse_without_provider(contents, filename, user_full_name=None, user_email=None):
            obs, _, mode = await orig_parse(
                contents,
                filename=filename,
                user_full_name=user_full_name,
                user_email=user_email,
            )
            return obs, "", mode

        monkeypatch.setattr(pdf_parser, "parse_pdf_report", _parse_without_provider)

        third_resp = client.post(
            "/v1/health/biomarkers/upload-pdf",
            files={"file": ("addon.pdf", third_pdf, "application/pdf")},
            headers=headers,
        )
        assert third_resp.status_code == 200
        third_data = third_resp.json()
        assert third_data["lab_provider"] == "LabCorp"
        assert third_data["extracted_count"] == 1
        assert third_data["preserved_count"] == 3
        assert third_data["merged_total_count"] == 4
        assert third_data["observations"]["TRIGLYCERIDES"]["numeric_value"] == 175.0
        assert third_data["observations"]["APOB"]["numeric_value"] == 94.0
        assert third_data["observations"]["HBA1C"]["numeric_value"] == 5.9
        assert third_data["observations"]["FERRITIN"]["numeric_value"] == 22.0

        # 4. /latest returns the full merged panel
        latest_resp = client.get("/v1/health/biomarkers/latest", headers=headers)
        assert latest_resp.status_code == 200
        latest_obs = latest_resp.json()["observations"]
        assert set(latest_obs.keys()) == {"APOB", "FERRITIN", "HBA1C", "TRIGLYCERIDES"}

    # 5. Verify Zone B AES-256-GCM encryption at rest on the latest stored DB row
    async def _fetch_latest_db_row():
        async with AsyncSessionLocal() as session:
            stmt = (
                select(BiomarkerPanelDB)
                .where(BiomarkerPanelDB.subject_token == subject_token)
                .order_by(BiomarkerPanelDB.report_date.desc())
            )
            result = await session.execute(stmt)
            return result.scalars().first()

    db_row = asyncio.run(_fetch_latest_db_row())
    assert db_row is not None
    assert "FERRITIN" not in db_row.encrypted_payload
    assert "TRIGLYCERIDES" not in db_row.encrypted_payload
    assert "merge.user@gmail.com" not in db_row.encrypted_payload
    decrypted = fle_service.decrypt_json(db_row.encrypted_payload)
    assert set(decrypted.keys()) == {"APOB", "FERRITIN", "HBA1C", "TRIGLYCERIDES"}
    assert decrypted["APOB"]["numeric_value"] == 94.0
    assert decrypted["FERRITIN"]["numeric_value"] == 22.0
