# SortMyPlate — Parallel Action & Status Log

Last Updated: 2026-12-30

> **Note:** No `git commit` or `git push` was run in either repository. Review diffs before committing.

## Overall Workstream Status

| Workstream | Owner | Scope | Status | Verification |
| :--- | :--- | :--- | :--- | :--- |
| **KMP PDF Upload Flow** | Subagent A (`KMP PDF Upload Engineer`) | `kmp/` only | ⚠️ Code Done / Gradle Blocked | iOS `konanc` (`ios_simulator_arm64`) & WasmJs JS syntax OK; full Gradle blocked offline (missing `gradle-8.10.2` & Kotlin `2.0.21` cache) |
| **Backend Updates & Packaging** | Subagent B (`Backend Maintenance Engineer`) | `backend/`, `docs/openapi.yaml`, `sortmyplate-backend-deploy.zip` | ✅ Done | `pytest`: `31 passed`; OpenAPI `3.1.0` synced (24 paths, 21 schemas); deploy zip rebuilt (`5.3M`, 66 files) |
| **Cross-Workstream DTO Sync** | Coordinator | `kmp/composeApp/.../Models.kt`, `MainViewModel.kt` | ✅ Done | Aligned `merged_total_count` & `preserved_count` to match backend `BiomarkerPdfUploadResponse` |
| **Manual Ops & Secrets** | User | Google Cloud, AI Studio, RamNaym Cloud | ⏳ User Action Needed | External consoles |

## Workstream A — KMP Blood Report PDF Upload (`kmp/`)

| # | Action | Files | Status | Notes |
| :--- | :--- | :--- | :--- | :--- |
| A1 | Audit endpoint keys & DTOs (`biomarkers_upload_pdf`, `biomarkers_abnormals`) | `Models.kt` | ✅ Done | Resilient optional fields, `ignoreUnknownKeys = true` |
| A2 | Cross-platform PDF picker (`expect`/`actual`, `.pdf`, `<= 12 MB`) | `PlatformPdfPicker*.kt`, `MainActivity.kt` | ✅ Done | iOS `konanc 2.0.21` passed; WasmJs inline JS syntax passed |
| A3 | Multipart upload & abnormal fetch via discovered endpoints | `SortMyPlateApi.kt` | ✅ Done | Uses `resolveEndpoint("biomarkers_upload_pdf")` & Bearer auth |
| A4 | ViewModel upload state, messaging & refresh | `MainViewModel.kt` | ✅ Done | Added `abnormalBiomarkers`, `isUploadingPdf`, `uploadedPdfFileName`, `uploadBloodReportPdf()` |
| A5 | PDF upload card & Zero-Trust privacy notice | `BiomarkersView.kt`, `App.kt` | ✅ Done | Botanical styling, `PDF • Max 12 MB` & `Flagged` badges |
| A6 | Align DTO fields to backend `BiomarkerPdfUploadResponse` | `Models.kt`, `MainViewModel.kt` | ✅ Done | Switched `merged_panel_count` -> `merged_total_count` + `preserved_count` |
| A7 | Multi-target Gradle compile (`Android`, `WasmJs`, `iOS Simulator Arm64`) | `kmp/` | ⛔ Blocked | Offline cache missing `gradle-8.10.2` & Kotlin `2.0.21`/Compose `1.7.0`/Ktor artifacts; run online |

Caveats:
- Android OkHttp read/write timeout is 30s; scanned multimodal PDFs may take longer.
- Verify WasmJs `<input type="file">` trigger behavior in Safari/mobile browsers.
- `NetworkInspector.kt` maps `MultiPartFormDataContent` to `null` body so PDF bytes/PHI are not logged.

## Workstream B — Backend Maintenance, RAG & Packaging (`backend/` + `docs/`)

| # | Action | Files | Status | Notes |
| :--- | :--- | :--- | :--- | :--- |
| B1 | Merge PDF biomarker uploads into latest panel | `backend/app/domain/biomarkers.py`, `backend/app/api/v1/biomarkers.py`, `backend/tests/test_pdf_parser.py` | ✅ Done | Added `BiomarkerPdfUploadResponse` (`extracted_count`, `merged_total_count`, `preserved_count`) |
| B2 | Extend zero-PHI RAG context to OpenAI, DeepSeek, Claude | `openai_provider.py`, `deepseek_provider.py`, `claude_provider.py`, `test_llm_connectivity.py` | ✅ Done | Compact `clinical_knowledge_context`, de-identified codes/tags only (`top_k=5`) |
| B3 | Sync OpenAPI specs identically | `docs/openapi.yaml`, `backend/docs/openapi.yaml` | ✅ Done | OpenAPI `3.1.0` (`24` paths, `21` schemas), byte-for-byte identical |
| B4 | Audit `GEMINI_MODEL` & `backend/app/static/` | `config.py`, `app/static/`, `package_deploy.sh` | ✅ Done | `config.py` defaults to `gemini-2.5-flash` vs batch generator 3.x Flash list; `app/static/` is `16M` (actively served by `app/main.py`; `1.4M` `composeApp.js.map` optional to exclude) |
| B5 | Run backend `pytest` suite | `backend/tests/` | ✅ Done | `31 passed, 3 warnings in 2.42s` |
| B6 | Rebuild & verify `sortmyplate-backend-deploy.zip` | `backend/package_deploy.sh` | ✅ Done | `Dec 30 20:10:53 2026`, `5.3M` (66 files); catalog, validator, RAG, prompts included; `.env`/`*.db`/`.venv`/`__pycache__`/`app.js`/`styles.css` excluded |

## Manual Actions (User Required)

| # | Action | Status |
| :--- | :--- | :--- |
| U1 | Rotate exposed Gemini API key and update `backend/.env` + RamNaym Cloud env vars | ⏳ Pending |
| U2 | Set RamNaym Cloud env vars (`LLM_PROVIDER`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, strong `SECRET_KEY`) | ⏳ Pending |
| U3 | Add `https://j6tgemptpq36.ramnaymcloud.com` and `https://anuraj07.github.io` to Google Cloud OAuth Authorized JavaScript origins (+ verify redirect URI) | ⏳ Pending |
| U4 | Upload rebuilt `sortmyplate-backend-deploy.zip` (`5.3M`) to RamNaym Cloud | ⏳ Pending |
| U5 | Run KMP Gradle compile online across Android, WasmJs, and iOS Simulator | ⏳ Pending |
| U6 | Review diffs & confirm `git commit`/`git push` for `backend/` (45 status entries) and `kmp/` (6 modified + 4 new files) | ⏳ Pending |
| U7 | Redeploy KMP Web to GitHub Pages (`gh-pages`) & refresh `backend/app/static/` | ⏳ Pending |
| U8 | Decide whether runtime `GEMINI_MODEL` stays `gemini-2.5-flash` or aligns with 3.x Flash | ⏳ Optional |

## Deferred / Enterprise Roadmap

| # | Action | Status |
| :--- | :--- | :--- |
| R1 | Phase 2 RAG: `pgvector/pgvector:pg16` hybrid search | 🧊 Deferred |
| R2 | Clinical source citations in `NextMealResponse` & KMP UI | 🧊 Deferred |
| R3 | USDA FoodData Central macro validation in `recipe_validator.py` | 🧊 Deferred |
| R4 | Split Zone A/B PostgreSQL with RLS + KMS per-tenant DEKs | 🧊 Deferred |
| R5 | Async S3 WORM PDF upload + background OCR worker | 🧊 Deferred |
| R6 | Conversational meal Q&A / fridge-ingredient mode (Approach C) | 🧊 Deferred |
