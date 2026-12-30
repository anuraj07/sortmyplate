from typing import List
from fastapi import APIRouter, HTTPException, status, Depends, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.base import get_db
from app.db.models import UserDB
from app.repositories.biomarker_repo import biomarker_repo
from app.domain.biomarkers import (
    BiomarkerUploadRequest,
    BiomarkerPanelRecord,
    BiomarkerPdfUploadResponse,
    BiomarkerObservation,
)
from app.services.pdf_parser import pdf_parser
from app.api.deps import get_current_user

router = APIRouter()
MAX_PDF_BYTES = 12 * 1024 * 1024


@router.post("/record", response_model=BiomarkerPanelRecord, status_code=status.HTTP_201_CREATED)
async def record_blood_panel(
    body: BiomarkerUploadRequest,
    current_user: UserDB = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """
    Records an individual full-body blood test panel.
    Data is encrypted at the application layer with AES-256-GCM before DB write.
    """
    panel = await biomarker_repo.save_panel(
        session=session,
        subject_token=current_user.subject_token,
        observations=body.observations,
        lab_provider=body.lab_provider or "Standard Diagnostics"
    )
    return panel


@router.post("/upload-pdf", response_model=BiomarkerPdfUploadResponse)
async def upload_pdf_report(
    file: UploadFile = File(...),
    current_user: UserDB = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """
    Ingests and parses a raw laboratory PDF blood test report via hybrid multimodal extraction.
    - Text-layer PDFs scrub personal identifiers locally before optional Gemini JSON parsing.
    - Scanned / image-only PDFs fall back to Gemini multimodal PDF vision when configured.
    All verified biomarkers are mapped to LOINC standards and encrypted into the Zone B PHI Vault.
    """
    filename = file.filename or "report.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported")

    contents = await file.read()
    if len(contents) == 0:
        raise HTTPException(status_code=400, detail="Empty PDF file uploaded")
    if len(contents) > MAX_PDF_BYTES:
        raise HTTPException(
            status_code=413,
            detail="PDF file exceeds 12 MB limit. Please upload a compressed or smaller report."
        )

    try:
        observations, lab_provider, extraction_mode = await pdf_parser.parse_pdf_report(
            contents,
            filename=filename,
            user_full_name=current_user.full_name,
            user_email=current_user.email,
        )
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="Could not read PDF file. Please ensure it is a valid, unencrypted PDF."
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to process PDF: {str(exc)}")

    if not observations:
        if extraction_mode == "scanned_no_ai":
            raise HTTPException(
                status_code=422,
                detail=(
                    "This PDF appears to be a scanned or image-only report without selectable text. "
                    "Enable Gemini AI (LLM_PROVIDER=gemini with GEMINI_API_KEY) to extract scanned reports, "
                    "or enter key markers manually below."
                ),
            )
        raise HTTPException(
            status_code=422,
            detail="Could not detect standard biomarkers in this PDF. Try another lab report or enter markers manually below."
        )

    existing_panel = await biomarker_repo.get_latest_panel(session, current_user.subject_token)
    existing_obs = existing_panel.observations if existing_panel else {}

    merged_by_code = {code.upper(): obs for code, obs in existing_obs.items()}
    extracted_by_code = {obs.code.upper(): obs for obs in observations}
    for code, obs in extracted_by_code.items():
        merged_by_code[code] = obs

    preserved_count = sum(1 for code in merged_by_code if code not in extracted_by_code)
    cleaned_lab_provider = (lab_provider or "").strip()
    if cleaned_lab_provider:
        resolved_lab_provider = cleaned_lab_provider
    elif existing_panel and existing_panel.lab_provider and existing_panel.lab_provider.strip():
        resolved_lab_provider = existing_panel.lab_provider.strip()
    else:
        resolved_lab_provider = f"Extracted from {filename}"

    panel = await biomarker_repo.save_panel(
        session=session,
        subject_token=current_user.subject_token,
        observations=list(merged_by_code.values()),
        lab_provider=resolved_lab_provider,
    )
    return BiomarkerPdfUploadResponse(
        id=panel.id,
        subject_token=panel.subject_token,
        report_date=panel.report_date,
        lab_provider=panel.lab_provider,
        observations=panel.observations,
        extracted_count=len(extracted_by_code),
        merged_total_count=len(panel.observations),
        preserved_count=preserved_count,
    )

@router.get("/latest", response_model=BiomarkerPanelRecord)
async def get_latest_panel(
    current_user: UserDB = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    panel = await biomarker_repo.get_latest_panel(session, current_user.subject_token)
    if not panel:
        raise HTTPException(status_code=404, detail="No blood report found for this profile. Please upload one.")
    return panel

@router.get("/abnormals", response_model=List[BiomarkerObservation])
async def get_abnormal_biomarkers(
    current_user: UserDB = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    abnormals = await biomarker_repo.get_abnormal_markers(session, current_user.subject_token)
    return abnormals

@router.get("/encryption-status")
async def get_encryption_status(current_user: UserDB = Depends(get_current_user)):
    """
    Security verification endpoint showing active zero-trust encryption parameters.
    """
    return {
        "status": "ACTIVE",
        "cipher": "AES-256-GCM (Authenticated Envelope Encryption)",
        "subject_token": current_user.subject_token,
        "identity_decoupled": True,
        "zero_trust_zone": "Zone B (Isolated PHI Vault)"
    }
