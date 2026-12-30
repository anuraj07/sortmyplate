# SortMyPlate — Action & Status Log

Last Updated: 2026-12-30

## Overall Status

| Workstream | Scope | Status | Verification |
| :--- | :--- | :--- | :--- |
| **Monorepo Merge (`sortmyplate`)** | `SortMyPlate/` (`kmp/` + `backend/` + `docs/`) | ✅ Done (Local) | Full Git histories merged (`43c5249`); `backend/` (67 files) & `kmp/` (79 files) intact; clean working tree |
| **Backend Updates & Packaging** | `backend/`, `docs/openapi.yaml`, `sortmyplate-backend-deploy.zip` | ✅ Done | `pytest`: `31 passed in 2.40s`; OpenAPI `3.1.0` synced (24 paths, 21 schemas); zip rebuilt **`5.1M`** (`composeApp.js.map` excluded) |
| **KMP PDF Upload Flow** | `kmp/composeApp/src/` | ⚠️ Code Done / Gradle Blocked | iOS `konanc 2.0.21` & WasmJs JS syntax OK; DTO aligned (`merged_total_count`, `preserved_count`); full Gradle blocked offline |
| **GitHub Monorepo Push (`anuraj07/sortmyplate`)** | GitHub remote | ⛔ Blocked | `gh` hit `x509: “api.github.com” certificate is not trusted` on this host |
| **Manual Ops & Secrets** | Google Cloud, AI Studio, RamNaym Cloud | ⏳ User Action Needed | External consoles |

## Completed Actions

### Monorepo Merge & Packaging
- **M1 (✅ Done):** Updated `backend/package_deploy.sh` to exclude `app/static/composeApp.js.map` and rebuilt `sortmyplate-backend-deploy.zip` (`5.3M` → **`5.1M`**, all catalog/validator/RAG/prompt files verified present; `.env`/`*.db`/`.venv`/`__pycache__` excluded).
- **M2 (✅ Done):** Secret-checked & committed pending work in `backend/` (`5509f2d`, 46 files) and `kmp/` (`a889bf3`, 10 files).
- **M3 (✅ Done):** Added root `.gitignore` and updated root `README.md` (`3e362cb`).
- **M4 (✅ Done):** Merged full histories into parent `main` under `backend/` (`3d3d5ca`) and `kmp/` (`43c5249`), leaving old GitHub repos untouched (keeping `gh-pages` live).
- **M5 (✅ Done):** Moved nested `backend/.git` and `kmp/.git` safely out of the working tree to conversation scratch backup (`old_git_backups/{backend,kmp}.git`).
- **M6 (✅ Done):** Confirmed `backend/.env`, `backend/sortmyplate.db`, and `kmp/local.properties` intact; re-ran `pytest -q tests/` (**`31 passed, 3 warnings in 2.40s`**).

### Workstream A — KMP Blood Report PDF Upload (`kmp/`)
- **A1–A6 (✅ Done):** Cross-platform PDF picker (`Android`, `iOS`, `WasmJs`), multipart upload via discovered `biomarkers_upload_pdf`, privacy notice, `BiomarkersView` card, ViewModel state/refresh, and DTO alignment (`merged_total_count`, `preserved_count`).
- **A7 (⛔ Blocked):** Full Gradle compile (`compileDebugKotlinAndroid`, `compileKotlinWasmJs`, `compileKotlinIosSimulatorArm64`) blocked offline (missing `gradle-8.10.2` and Kotlin `2.0.21`/Compose `1.7.0`/Ktor cache).

### Workstream B — Backend Maintenance, RAG & OpenAPI (`backend/` + `docs/`)
- **B1 (✅ Done):** Merged PDF biomarker uploads into latest encrypted panel (`BiomarkerPdfUploadResponse`).
- **B2 (✅ Done):** Extended zero-PHI RAG injection to `OpenAIProvider`, `DeepSeekProvider`, and `ClaudeProvider`.
- **B3 (✅ Done):** Synced `docs/openapi.yaml` and `backend/docs/openapi.yaml` (OpenAPI `3.1.0`, 24 paths, 21 schemas).
- **B4 (✅ Done):** Kept `gemini-2.5-flash` runtime default and kept `backend/app/static/` (`16M`, served at `/`), excluding `composeApp.js.map` from the deploy zip.
- **B5–B6 (✅ Done):** `31 passed` and rebuilt `5.1M` deploy zip.

## Remaining User Actions
- **U1 (⛔ Blocked — TLS):** Create empty GitHub repo `anuraj07/sortmyplate` and push once `api.github.com` cert trust is resolved:
  ```bash
  git remote add origin https://github.com/anuraj07/sortmyplate.git
  git push -u origin main
  ```
- **U2 (⏳ Pending):** Rotate exposed Gemini API key and update `backend/.env` + RamNaym Cloud env vars.
- **U3 (⏳ Pending):** Configure RamNaym Cloud env vars (`LLM_PROVIDER`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, strong `SECRET_KEY`).
- **U4 (⏳ Pending):** Add `https://j6tgemptpq36.ramnaymcloud.com` and `https://anuraj07.github.io` to Google Cloud OAuth Authorized JavaScript origins (+ verify `/v1/auth/google/callback` redirect URI).
- **U5 (⏳ Pending):** Upload rebuilt `sortmyplate-backend-deploy.zip` (`5.1M`) to RamNaym Cloud.
- **U6 (⏳ Pending):** Run KMP multi-target Gradle compile online (`Android`, `WasmJs`, `iOS Simulator Arm64`).
- **U7 (⏳ Pending):** Redeploy KMP Web (`gh-pages`) and refresh `backend/app/static/` after U6.

## Deferred / Enterprise Roadmap
- Phase 2 RAG (`pgvector/pgvector:pg16` hybrid search)
- Verifiable clinical source citations in `NextMealResponse` & KMP UI
- USDA FoodData Central macro validation in `recipe_validator.py`
- Split Zone A/B PostgreSQL with RLS + KMS per-tenant DEKs
- Async S3 WORM lab PDF upload + background OCR worker
- Conversational meal Q&A / fridge-ingredient mode (Approach C)
