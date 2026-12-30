import io
import logging
import math
import re
from typing import Dict, List, Optional, Tuple
from pypdf import PdfReader
from app.core.config import settings
from app.domain.biomarkers import (
    BiomarkerObservation,
    ReferenceInterval,
    evaluate_status,
)
from app.services.llm.factory import get_llm_provider
from app.services.llm.gemini_provider import GeminiProvider

logger = logging.getLogger(__name__)

CANONICAL_BIOMARKERS: Dict[str, dict] = {
    "APOB": {
        "loinc_code": "1884-6",
        "display_name": "Apolipoprotein B",
        "category": "Lipid Panel",
        "unit": "mg/dL",
        "ref": ReferenceInterval(low=50.0, high=90.0),
        "sane_range": (10.0, 500.0),
    },
    "LDL_C": {
        "loinc_code": "2089-1",
        "display_name": "LDL Cholesterol",
        "category": "Lipid Panel",
        "unit": "mg/dL",
        "ref": ReferenceInterval(low=0.0, high=100.0),
        "sane_range": (5.0, 600.0),
    },
    "HDL_C": {
        "loinc_code": "2085-9",
        "display_name": "HDL Cholesterol",
        "category": "Lipid Panel",
        "unit": "mg/dL",
        "ref": ReferenceInterval(low=40.0, high=100.0),
        "sane_range": (5.0, 200.0),
    },
    "TRIGLYCERIDES": {
        "loinc_code": "2571-8",
        "display_name": "Triglycerides",
        "category": "Lipid Panel",
        "unit": "mg/dL",
        "ref": ReferenceInterval(low=0.0, high=150.0),
        "sane_range": (10.0, 5000.0),
    },
    "HBA1C": {
        "loinc_code": "4548-4",
        "display_name": "Hemoglobin A1c",
        "category": "Glycemic Control",
        "unit": "%",
        "ref": ReferenceInterval(low=4.0, high=5.6),
        "sane_range": (2.5, 20.0),
    },
    "FASTING_GLUCOSE": {
        "loinc_code": "1558-6",
        "display_name": "Fasting Blood Glucose",
        "category": "Glycemic Control",
        "unit": "mg/dL",
        "ref": ReferenceInterval(low=70.0, high=99.0),
        "sane_range": (20.0, 1000.0),
    },
    "FERRITIN": {
        "loinc_code": "24331-1",
        "display_name": "Serum Ferritin (Iron Reserve)",
        "category": "Iron Panel",
        "unit": "ng/mL",
        "ref": ReferenceInterval(low=30.0, high=200.0),
        "sane_range": (1.0, 5000.0),
    },
    "HS_CRP": {
        "loinc_code": "30934-4",
        "display_name": "High-Sensitivity CRP",
        "category": "Inflammation",
        "unit": "mg/L",
        "ref": ReferenceInterval(low=0.0, high=1.0),
        "sane_range": (0.01, 300.0),
    },
    "VITAMIN_D3": {
        "loinc_code": "62292-8",
        "display_name": "Vitamin D (25-OH)",
        "category": "Micronutrients",
        "unit": "ng/mL",
        "ref": ReferenceInterval(low=30.0, high=80.0),
        "sane_range": (2.0, 300.0),
    },
    "VITAMIN_B12": {
        "loinc_code": "2132-9",
        "display_name": "Vitamin B12",
        "category": "Micronutrients",
        "unit": "pg/mL",
        "ref": ReferenceInterval(low=200.0, high=900.0),
        "sane_range": (30.0, 5000.0),
    },
    "URIC_ACID": {
        "loinc_code": "3084-1",
        "display_name": "Serum Uric Acid",
        "category": "Renal & Metabolic",
        "unit": "mg/dL",
        "ref": ReferenceInterval(low=3.5, high=7.0),
        "sane_range": (0.5, 30.0),
    },
    "TSH": {
        "loinc_code": "3016-3",
        "display_name": "Thyroid Stimulating Hormone (TSH)",
        "category": "Thyroid",
        "unit": "mIU/L",
        "ref": ReferenceInterval(low=0.4, high=4.5),
        "sane_range": (0.001, 200.0),
    },
}

CODE_ALIASES: Dict[str, str] = {
    "1884-6": "APOB",
    "APOB": "APOB",
    "APO_B": "APOB",
    "APOLIPOPROTEIN_B": "APOB",
    "APOLIPOPROTEIN_B100": "APOB",
    "2089-1": "LDL_C",
    "LDL_C": "LDL_C",
    "LDLC": "LDL_C",
    "LDL": "LDL_C",
    "LDL_CHOLESTEROL": "LDL_C",
    "2085-9": "HDL_C",
    "HDL_C": "HDL_C",
    "HDLC": "HDL_C",
    "HDL": "HDL_C",
    "HDL_CHOLESTEROL": "HDL_C",
    "2571-8": "TRIGLYCERIDES",
    "TRIGLYCERIDES": "TRIGLYCERIDES",
    "TRIGLYCERIDE": "TRIGLYCERIDES",
    "TG": "TRIGLYCERIDES",
    "TGL": "TRIGLYCERIDES",
    "4548-4": "HBA1C",
    "HBA1C": "HBA1C",
    "A1C": "HBA1C",
    "HEMOGLOBIN_A1C": "HBA1C",
    "HAEMOGLOBIN_A1C": "HBA1C",
    "1558-6": "FASTING_GLUCOSE",
    "FASTING_GLUCOSE": "FASTING_GLUCOSE",
    "GLUCOSE_FASTING": "FASTING_GLUCOSE",
    "FBS": "FASTING_GLUCOSE",
    "FPG": "FASTING_GLUCOSE",
    "24331-1": "FERRITIN",
    "FERRITIN": "FERRITIN",
    "SERUM_FERRITIN": "FERRITIN",
    "30934-4": "HS_CRP",
    "HS_CRP": "HS_CRP",
    "HSCRP": "HS_CRP",
    "HIGH_SENSITIVITY_CRP": "HS_CRP",
    "62292-8": "VITAMIN_D3",
    "VITAMIN_D3": "VITAMIN_D3",
    "VITAMIN_D": "VITAMIN_D3",
    "25_OH_VITAMIN_D": "VITAMIN_D3",
    "VIT_D3": "VITAMIN_D3",
    "2132-9": "VITAMIN_B12",
    "VITAMIN_B12": "VITAMIN_B12",
    "VIT_B12": "VITAMIN_B12",
    "B12": "VITAMIN_B12",
    "CYANOCOBALAMIN": "VITAMIN_B12",
    "3084-1": "URIC_ACID",
    "URIC_ACID": "URIC_ACID",
    "SERUM_URIC_ACID": "URIC_ACID",
    "URATE": "URIC_ACID",
    "3016-3": "TSH",
    "TSH": "TSH",
    "THYROID_STIMULATING_HORMONE": "TSH",
}

BIOMARKER_PATTERNS = [
    {
        "code": "APOB",
        "regex": r"(?:apolipoprotein\s*b|apo\s*-?\s*b)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "LDL_C",
        "regex": r"\bldl(?!\s*/\s*hdl)(?:\s*(?:cholesterol|calculated|direct|c))?(?!\s*ratio)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "HDL_C",
        "regex": r"(?<!non-)(?<!non\s)(?<!/)\bhdl(?!\s*ratio)(?:\s*(?:cholesterol|direct|c))?(?!\s*ratio)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "TRIGLYCERIDES",
        "regex": r"\b(?:triglycerides?|tgl)\b[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "HBA1C",
        "regex": r"(?:hba1c|hemoglobin\s*a1c|haemoglobin\s*a1c|glycated\s*h(?:a)?emoglobin|glycosylated\s*h(?:a)?emoglobin)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "FASTING_GLUCOSE",
        "regex": r"(?:fasting\s*(?:blood\s*)?(?:glucose|sugar)|glucose\s*fasting)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "FERRITIN",
        "regex": r"(?:serum\s*ferritin|\bferritin\b)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "HS_CRP",
        "regex": r"(?:hs-?crp|high\s*-?\s*sensitivity\s*c-?reactive\s*protein|crp\s*high\s*sensitivity)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "VITAMIN_D3",
        "regex": r"(?:vitamin\s*d3?|25-?hydroxy\s*vitamin\s*d|25-?oh\s*vitamin\s*d)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "VITAMIN_B12",
        "regex": r"(?:vitamin\s*b-?12|vit\s*b-?12|cyanocobalamin)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "URIC_ACID",
        "regex": r"(?:uric\s*acid|serum\s*urate)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
    {
        "code": "TSH",
        "regex": r"(?:thyroid\s*stimulating\s*hormone|\btsh\b(?:\s*ultrasensitive)?)[^\d\n]*?(\d+(?:\.\d+)?)",
    },
]

_SAFE_CLINICAL_TOKENS = {
    "serum",
    "blood",
    "total",
    "direct",
    "fasting",
    "level",
    "test",
    "panel",
    "acid",
    "iron",
    "vitamin",
    "high",
    "low",
    "normal",
    "ratio",
    "report",
    "lab",
}


class LabPdfParser:
    def extract_text(self, pdf_bytes: bytes) -> str:
        try:
            reader = PdfReader(io.BytesIO(pdf_bytes))
        except Exception as exc:
            raise ValueError(f"Could not read PDF file: {exc}") from exc

        pages_text = []
        for page in reader.pages:
            text = page.extract_text() or ""
            pages_text.append(text)
        return "\n".join(pages_text)

    def is_text_viable(self, text: str) -> bool:
        stripped = (text or "").strip()
        if len(stripped) < 50:
            return False
        if not re.search(r"\d", stripped):
            return False
        if stripped.count("(cid:") >= 5:
            cleaned_cid = re.sub(r"\(cid:\d+\)", "", stripped).strip()
            if len(cleaned_cid) < 50:
                return False
        words = re.findall(r"[A-Za-z]{2,}", stripped)
        return len(words) >= 3

    def scrub_pii(
        self,
        text: str,
        user_full_name: str = "",
        user_email: str = "",
    ) -> str:
        """
        Locally strips patient PII (Zone A user identity, demographic headers, DOBs, emails,
        phone numbers, MRNs/IDs) before sending extracted report text to an external LLM.
        """
        if not text:
            return ""

        scrubbed = text

        # 1. Exact Zone A account email and name forms
        clean_email = (user_email or "").strip()
        if clean_email:
            scrubbed = re.sub(re.escape(clean_email), "[REDACTED_EMAIL]", scrubbed, flags=re.IGNORECASE)

        clean_name = " ".join((user_full_name or "").strip().split())
        if clean_name:
            scrubbed = re.sub(re.escape(clean_name), "[REDACTED_NAME]", scrubbed, flags=re.IGNORECASE)
            parts = [p for p in re.split(r"[\s,]+", clean_name) if p]
            if len(parts) >= 2:
                reversed_comma = f"{parts[-1]}, {parts[0]}"
                reversed_space = f"{parts[-1]} {parts[0]}"
                scrubbed = re.sub(re.escape(reversed_comma), "[REDACTED_NAME]", scrubbed, flags=re.IGNORECASE)
                scrubbed = re.sub(re.escape(reversed_space), "[REDACTED_NAME]", scrubbed, flags=re.IGNORECASE)
            for token in parts:
                alpha_only = re.sub(r"[^A-Za-z]", "", token)
                if len(alpha_only) >= 3 and alpha_only.lower() not in _SAFE_CLINICAL_TOKENS:
                    scrubbed = re.sub(
                        rf"\b{re.escape(token)}\b",
                        "[REDACTED_NAME]",
                        scrubbed,
                        flags=re.IGNORECASE,
                    )

        # 2. Inline demographic segments (preserves preceding lab letterhead if on same line)
        scrubbed = re.sub(
            r"(?i)\b(?:patient(?:\s*(?:name|id|info(?:rmation)?))?|dob|date\s*of\s*birth|birth\s*date|age\s*/?\s*(?:sex|gender)|mrn|uhid|patient\s*code|lab\s*id|specimen\s*id|sample\s*id|accession(?:\s*(?:no|num|number|#))?|account\s*(?:no|num|number|#)|ref(?:\.|erring)?\s*(?:by|dr\.?|doctor|physician)|ordered\s*by|collected\s*(?:at|for)|address|street|pin\s*code|phone|mobile|tel(?:ephone)?|fax|e-?mail)\b\s*[:\-][^\n]*",
            "[REDACTED_PHI]",
            scrubbed,
        )

        # 3. Line-start standalone demographic keys like "Name: ...", "Age/Sex: ..."
        scrubbed = re.sub(
            r"(?im)^[ \t]*(?:name|sex|gender|age|city|postal|zip)\s*[:\-].*$",
            "[REDACTED_PHI]",
            scrubbed,
        )

        # 4. Remaining emails, phones, SSNs
        scrubbed = re.sub(
            r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
            "[REDACTED_EMAIL]",
            scrubbed,
        )
        scrubbed = re.sub(
            r"(?:\+\d{1,3}[\s\-\.]?)?(?:\(\d{3}\)|\b\d{3})[\s\-\.]\d{3}[\s\-\.]\d{4}\b",
            "[REDACTED_PHONE]",
            scrubbed,
        )
        scrubbed = re.sub(
            r"\+\d{1,3}[\s\-]?\d{8,12}\b",
            "[REDACTED_PHONE]",
            scrubbed,
        )
        scrubbed = re.sub(
            r"\b\d{3}-\d{2}-\d{4}\b",
            "[REDACTED_ID]",
            scrubbed,
        )

        return scrubbed

    def normalize_marker_value(
        self,
        code: str,
        raw_value: object,
        unit: Optional[str],
    ) -> Optional[float]:
        canonical = self._resolve_canonical_code(code)
        if not canonical:
            return None

        val = self._parse_numeric(raw_value)
        if val is None or not math.isfinite(val) or val <= 0:
            return None

        u = self._normalize_unit(unit)
        converted = val

        if canonical == "APOB":
            if u == "g/l":
                converted = val * 100.0
            elif u == "mg/l":
                converted = val / 10.0
        elif canonical in ("LDL_C", "HDL_C"):
            if u == "mmol/l":
                converted = val * 38.67
        elif canonical == "TRIGLYCERIDES":
            if u == "mmol/l":
                converted = val * 88.57
        elif canonical == "HBA1C":
            if u in ("mmol/mol", "ifcc"):
                converted = (val / 10.929) + 2.15
        elif canonical == "FASTING_GLUCOSE":
            if u == "mmol/l":
                converted = val * 18.018
        elif canonical == "FERRITIN":
            if u == "pmol/l":
                converted = val * 0.445
        elif canonical == "HS_CRP":
            if u == "mg/dl":
                converted = val * 10.0
        elif canonical == "VITAMIN_D3":
            if u == "nmol/l":
                converted = val / 2.496
        elif canonical == "VITAMIN_B12":
            if u == "pmol/l":
                converted = val * 1.355
        elif canonical == "URIC_ACID":
            if u in ("umol/l", "mcmol/l"):
                converted = val / 59.48
            elif u == "mmol/l":
                converted = val * 16.81
        elif canonical == "TSH":
            # uIU/mL, mcIU/mL, mU/L, and mIU/L are 1:1 equivalent
            converted = val

        low_bound, high_bound = CANONICAL_BIOMARKERS[canonical]["sane_range"]
        if not (low_bound <= converted <= high_bound):
            return None

        return round(converted, 3 if converted < 1.0 else 2)

    def build_observations_from_raw(self, raw_markers: list) -> List[BiomarkerObservation]:
        observations: List[BiomarkerObservation] = []
        seen_codes = set()

        for item in raw_markers or []:
            if not isinstance(item, dict):
                continue
            raw_code = str(item.get("code") or "")
            canonical = self._resolve_canonical_code(raw_code)
            if not canonical or canonical in seen_codes:
                continue

            normalized_val = self.normalize_marker_value(
                canonical,
                item.get("value"),
                item.get("unit"),
            )
            if normalized_val is None:
                continue

            meta = CANONICAL_BIOMARKERS[canonical]
            status = evaluate_status(canonical, normalized_val)
            observations.append(
                BiomarkerObservation(
                    code=canonical,
                    loinc_code=meta["loinc_code"],
                    display_name=meta["display_name"],
                    category=meta["category"],
                    numeric_value=normalized_val,
                    unit=meta["unit"],
                    reference_interval=meta["ref"],
                    status=status,
                )
            )
            seen_codes.add(canonical)

        return observations

    def parse_biomarkers(self, text: str) -> List[BiomarkerObservation]:
        observations: List[BiomarkerObservation] = []
        if not text:
            return observations
        text_lower = text.lower()

        for pattern in BIOMARKER_PATTERNS:
            canonical = pattern["code"]
            meta = CANONICAL_BIOMARKERS[canonical]
            match = re.search(pattern["regex"], text_lower, re.IGNORECASE)
            if not match:
                continue
            try:
                val = float(match.group(1))
                low_bound, high_bound = meta["sane_range"]
                if not (low_bound <= val <= high_bound):
                    continue
                status = evaluate_status(canonical, val)
                observations.append(
                    BiomarkerObservation(
                        code=canonical,
                        loinc_code=meta["loinc_code"],
                        display_name=meta["display_name"],
                        category=meta["category"],
                        numeric_value=val,
                        unit=meta["unit"],
                        reference_interval=meta["ref"],
                        status=status,
                    )
                )
            except (ValueError, IndexError):
                continue

        return observations

    async def parse_pdf_report(
        self,
        pdf_bytes: bytes,
        filename: str = "report.pdf",
        user_full_name: str = "",
        user_email: str = "",
    ) -> Tuple[List[BiomarkerObservation], str, str]:
        """
        Hybrid Multimodal PDF Extraction:
        1. Text-layer PDF + Gemini -> scrub PII locally -> redacted text Gemini extraction
           (with multimodal fallback if text layer contains only header boilerplate).
        2. Scanned / image-only PDF + Gemini -> Gemini native multimodal PDF extraction.
        3. Offline / API failure fallback -> deterministic regex extraction on text-layer PDFs.
        Returns: (observations, lab_provider_label, extraction_mode)
        """
        raw_text = self.extract_text(pdf_bytes)
        text_viable = self.is_text_viable(raw_text)

        provider = get_llm_provider()
        ai_enabled = isinstance(provider, GeminiProvider) and bool(settings.GEMINI_API_KEY.strip())
        allowed_codes = list(CANONICAL_BIOMARKERS.keys())

        if ai_enabled:
            if text_viable:
                redacted_text = self.scrub_pii(
                    raw_text,
                    user_full_name=user_full_name,
                    user_email=user_email,
                )
                ai_payload = await provider.extract_biomarkers_from_text(redacted_text, allowed_codes)
                if ai_payload is not None:
                    observations = self.build_observations_from_raw(ai_payload.get("markers") or [])
                    if observations:
                        lab_name = self._sanitize_lab_provider(ai_payload.get("lab_provider"), filename)
                        return observations, f"{lab_name} (AI Redacted Text)", "ai_redacted_text"

                    # Hybrid PDF case: text layer only had minimal boilerplate while values are scanned images
                    logger.info("Redacted text extraction yielded 0 markers; trying Gemini multimodal PDF fallback.")
                    mm_payload = await provider.extract_biomarkers_from_pdf(pdf_bytes, allowed_codes)
                    if mm_payload is not None:
                        mm_obs = self.build_observations_from_raw(mm_payload.get("markers") or [])
                        if mm_obs:
                            lab_name = self._sanitize_lab_provider(mm_payload.get("lab_provider"), filename)
                            return mm_obs, f"{lab_name} (Gemini Multimodal)", "gemini_multimodal"

                # Deterministic regex fallback when Gemini request fails or returns empty
                regex_obs = self.parse_biomarkers(raw_text)
                if regex_obs:
                    return regex_obs, f"Extracted from {filename}", "regex_fallback"
                return [], "", "no_markers"

            # Scanned / image-only / non-selectable PDF -> Gemini Multimodal Vision
            mm_payload = await provider.extract_biomarkers_from_pdf(pdf_bytes, allowed_codes)
            if mm_payload is not None:
                mm_obs = self.build_observations_from_raw(mm_payload.get("markers") or [])
                if mm_obs:
                    lab_name = self._sanitize_lab_provider(mm_payload.get("lab_provider"), filename)
                    return mm_obs, f"{lab_name} (Gemini Multimodal)", "gemini_multimodal"
            return [], "", "scanned_no_markers"

        # Offline / Mock / non-Gemini mode
        if text_viable or raw_text.strip():
            regex_obs = self.parse_biomarkers(raw_text)
            if regex_obs:
                return regex_obs, f"Extracted from {filename}", "regex_offline"
            if not text_viable:
                return [], "", "scanned_no_ai"
            return [], "", "no_markers"

        return [], "", "scanned_no_ai"

    def _resolve_canonical_code(self, raw_code: str) -> Optional[str]:
        cleaned = re.sub(r"[\s]+", "_", (raw_code or "").strip().upper())
        if cleaned in ("NON_HDL", "NON_HDL_C", "NON_HDL_CHOLESTEROL"):
            return None
        if cleaned in CANONICAL_BIOMARKERS:
            return cleaned
        if cleaned in CODE_ALIASES:
            return CODE_ALIASES[cleaned]
        hyphen_clean = cleaned.replace("-", "_")
        return CODE_ALIASES.get(hyphen_clean)

    def _normalize_unit(self, unit: Optional[str]) -> str:
        u = (unit or "").strip().lower()
        u = u.replace(" ", "").replace("\u00b5", "u").replace("\u03bc", "u")
        return u

    def _parse_numeric(self, raw_value: object) -> Optional[float]:
        if isinstance(raw_value, bool):
            return None
        if isinstance(raw_value, (int, float)):
            return float(raw_value)
        if isinstance(raw_value, str):
            cleaned = raw_value.strip().replace(",", "")
            cleaned = re.sub(r"^[<>~=]+\s*", "", cleaned)
            match = re.match(r"^([-+]?\d+(?:\.\d+)?)", cleaned)
            if match:
                try:
                    return float(match.group(1))
                except ValueError:
                    return None
        return None

    def _sanitize_lab_provider(self, raw_provider: object, fallback_filename: str) -> str:
        text = " ".join(str(raw_provider or "").strip().split())
        if not text or text.lower() in ("null", "none", "unknown", "n/a"):
            return fallback_filename or "Diagnostic Lab Report"
        if "@" in text:
            return fallback_filename or "Diagnostic Lab Report"
        return text[:60]


pdf_parser = LabPdfParser()
