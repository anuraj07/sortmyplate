# SortMyPlate — Action & Status Log

Last Updated: 2026-12-30

## Overall Status

| Workstream | Scope | Status | Verification |
| :--- | :--- | :--- | :--- |
| **Monorepo Merge & GitHub Push** | [anuraj07/sortmyplate](https://github.com/anuraj07/sortmyplate) (`backend/` + `kmp/` + `docs/`) | ✅ Done | Full histories merged & pushed to `origin/main`; clean working tree; old repos & `gh-pages` untouched |
| **KMP PDF Upload & Multi-Target Build** | `kmp/` (`Android`, `WasmJs`, `iOS Simulator Arm64`) | ✅ Done | All 3 targets compiled (`1m 33s`); `wasmJsBrowserDistribution` built (`1m 36s`) |
| **Backend Updates, Static Sync & Packaging** | `backend/`, `docs/openapi.yaml`, `sortmyplate-backend-deploy.zip` | ✅ Done | `backend/app/static/` refreshed (`366532e`); `pytest`: `31 passed in 2.35s`; zip rebuilt **`5.1M`** |
| **Manual Console Actions (Secrets & OAuth)** | AI Studio, RamNaym Cloud, Google Cloud Console | ⏳ User Action Needed | Requires your account login & API keys/secrets |

## Completed Actions
- **M1–M7 (✅ Done):** Excluded `composeApp.js.map`, committed `backend/` (`5509f2d`) & `kmp/` (`a889bf3`), initialized root `.gitignore` + `README.md` (`3e362cb`), merged full histories (`3d3d5ca`, `43c5249`), backed up nested `.git` dirs, created empty public repo `https://github.com/anuraj07/sortmyplate`, and pushed `main` (`origin/main`).
- **A1–A7 (✅ Done):** Cross-platform Blood Report PDF upload (`Android`, `iOS`, `WasmJs`), DTO alignment (`merged_total_count`, `preserved_count`), Gradle multi-target compile PASSED, production WasmJs distribution PASSED.
- **B1–B6 + Static Sync (✅ Done):** Merged PDF uploads into latest encrypted panel, zero-PHI RAG across OpenAI/DeepSeek/Claude, synced OpenAPI `3.1.0` (24 paths, 21 schemas), refreshed `backend/app/static/` (`366532e`), rebuilt `sortmyplate-backend-deploy.zip` (**`5.1M`**), and verified `pytest`: **`31 passed, 3 warnings in 2.35s`**.

## Remaining User Actions (Secrets & External Consoles)
- **U1 (⏳ Pending):** Rotate exposed Gemini API key and update `backend/.env` + RamNaym Cloud env vars.
- **U2 (⏳ Pending):** Set RamNaym Cloud env vars (`LLM_PROVIDER=gemini`, `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-2.5-flash`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, strong `SECRET_KEY`) and upload rebuilt **`5.1M`** `sortmyplate-backend-deploy.zip`.
- **U3 (⏳ Pending):** Add `https://j6tgemptpq36.ramnaymcloud.com` and `https://anuraj07.github.io` under Google Cloud OAuth Authorized JavaScript origins (and verify `/v1/auth/google/callback` under Authorized redirect URIs).
- **U4 (⏳ Optional):** Re-publish updated Wasm bundle to `gh-pages` on `anuraj07/sortmyplate-frontend`.

## Deferred / Enterprise Roadmap
- Phase 2 RAG (`pgvector/pgvector:pg16`), verifiable clinical source citations in `NextMealResponse`/UI, USDA FoodData Central macro math, split Zone A/B Postgres + KMS DEKs, async S3 WORM PDF worker, Approach C fridge-ingredient mode.
