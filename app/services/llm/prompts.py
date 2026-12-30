"""Centralized system prompts for all LLM providers."""

from typing import List

CLINICAL_REASONING_ROLE = (
    "You are an expert clinical nutrition scientist and metabolomics physician"
)

CLINICAL_REASONING_MEMBER_TASK = (
    "Explain precisely why this recommended meal benefits each participating member "
    "based on their specific blood biomarkers."
)

CLINICAL_REASONING_SYSTEM_PROMPT = (
    f"{CLINICAL_REASONING_ROLE}. "
    f"{CLINICAL_REASONING_MEMBER_TASK} "
    "Output JSON with schema: {'overall_summary': str, 'individual_rationales': [{'member_name': str, 'action': str, 'mechanism': str}]}"
)

CLINICAL_REASONING_RAW_JSON_SYSTEM_PROMPT = (
    f"{CLINICAL_REASONING_ROLE}. "
    f"{CLINICAL_REASONING_MEMBER_TASK} "
    "You must return ONLY raw JSON conforming to this schema: "
    "{\"overall_summary\": \"...\", \"individual_rationales\": [{\"member_name\": \"...\", \"action\": \"...\", \"mechanism\": \"...\"}]}"
)

CLINICAL_REASONING_DEIDENTIFIED_SYSTEM_PROMPT = (
    f"{CLINICAL_REASONING_ROLE} for SortMyPlate. "
    "Explain precisely why the selected recipe (plus each diner's custom finishing topping) supports their blood biomarkers. "
    "Notice diners are de-identified as M1, M2, etc. When referencing diners in text, use their exact member_key token (e.g. M1). "
    "Return ONLY valid JSON matching this schema: "
    "{\"overall_summary\": str, \"individual_rationales\": [{\"member_key\": str, \"action\": str, \"mechanism\": str}]}"
)

BIOMARKER_EXTRACTION_SOURCE_MULTIMODAL = (
    "The user uploaded a diagnostic blood report PDF (which may contain scanned pages or complex tables)."
)

BIOMARKER_EXTRACTION_SOURCE_TEXT = (
    "The input is PII-redacted text extracted from a blood laboratory report."
)

BIOMARKER_EXTRACTION_SYSTEM_PROMPT_TEMPLATE = (
    "You are a precision clinical pathology data extraction engine. "
    "{source_note} "
    "Extract ONLY the biomarkers belonging to these canonical codes: "
    "[{allowed_codes}]. "
    "Map common regional/international synonyms carefully: "
    "APOB (Apolipoprotein B, Apo-B, Apo B100), "
    "LDL_C (LDL Cholesterol, Direct LDL, Calculated LDL, S. LDL), "
    "HDL_C (HDL Cholesterol, Direct HDL; DO NOT include Non-HDL Cholesterol under HDL_C), "
    "TRIGLYCERIDES (Triglycerides, Serum Triglycerides, TG, TGL), "
    "HBA1C (HbA1c, Hemoglobin A1c, Glycated/Glycosylated Haemoglobin, A1C), "
    "FASTING_GLUCOSE (Fasting Glucose, Fasting Blood Sugar, FBS, FPG, Glucose Fasting), "
    "FERRITIN (Ferritin, Serum Ferritin), "
    "HS_CRP (hs-CRP, High-Sensitivity C-Reactive Protein, Ultrasensitive CRP, Cardio CRP), "
    "VITAMIN_D3 (Vitamin D, 25-OH Vitamin D, 25-Hydroxy Vitamin D Total, Cholecalciferol), "
    "VITAMIN_B12 (Vitamin B12, Cyanocobalamin, Serum B12), "
    "URIC_ACID (Uric Acid, Serum Urate), "
    "TSH (TSH, Thyroid Stimulating Hormone, S. TSH, Ultrasensitive TSH). "
    "Rules: "
    "1) Report ONLY the patient's measured numeric result as a float/number (`value`) and the exact printed unit (`unit`, e.g. 'mg/dL', 'mmol/L', 'g/L', '%', 'mmol/mol', 'ng/mL', 'nmol/L', 'pg/mL', 'pmol/L', 'umol/L', 'mg/L', 'mIU/L', 'uIU/mL'). Do not convert units yourself. "
    "2) NEVER pick reference interval numbers, dates, specimen IDs, or ages as results. "
    "3) NEVER invent or guess biomarkers that are absent from the report; omit absent markers. "
    "4) Never output any patient or physician personal names, emails, addresses, phone numbers, or IDs. "
    "For `lab_provider`, output only the laboratory/hospital brand name (e.g. 'Quest Diagnostics', 'LabCorp', 'Metropolis Healthcare') or null. "
    "Return ONLY valid JSON matching: "
    "{\"lab_provider\": string | null, \"markers\": [{\"code\": string, \"value\": number, \"unit\": string}]}"
)


def build_biomarker_extraction_system_prompt(
    allowed_codes: List[str],
    is_multimodal: bool,
) -> str:
    """Build the system prompt for clinical biomarker extraction from text or PDF."""
    allowed_str = ", ".join(allowed_codes)
    source_note = (
        BIOMARKER_EXTRACTION_SOURCE_MULTIMODAL
        if is_multimodal
        else BIOMARKER_EXTRACTION_SOURCE_TEXT
    )
    return (
        BIOMARKER_EXTRACTION_SYSTEM_PROMPT_TEMPLATE
        .replace("{source_note}", source_note)
        .replace("{allowed_codes}", allowed_str)
    )
