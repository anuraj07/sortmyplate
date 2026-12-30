# SortMyPlate: Enterprise Biomarker Nutrition Platform

> **AI-Driven, Zero-Trust Biomarker Nutrition Engine for Individuals, Families & Flatmates**

SortMyPlate ingests semi-annual or annual full-body blood biomarker panels, standardizes clinical observations into encrypted longitudinal metabolic profiles, and serves instant **Next Meal** recommendations with clinically explainable reasoning across **Android**, **iOS**, and **Web**.

This monorepo (`sortmyplate`) combines the Python FastAPI backend (`backend/`) and Kotlin Multiplatform frontend (`kmp/`) with full Git history preserved from the original `sortmyplate-backend` and `sortmyplate-frontend` repositories.

**Live Cloud API**: [https://j6tgemptpq36.ramnaymcloud.com](https://j6tgemptpq36.ramnaymcloud.com)  
**GitHub Pages Web Test Client**: [https://anuraj07.github.io/sortmyplate-frontend/](https://anuraj07.github.io/sortmyplate-frontend/) *(legacy Pages repo kept intact until monorepo verification completes)*

---

## Repository Structure

```text
SortMyPlate/
├── backend/                       # Python FastAPI Backend & Zero-Trust PHI Vault
│   ├── app/
│   │   ├── api/v1/                # Google Sign-In, Reset, Households, Encrypted Biomarkers, Next Meal & Quota
│   │   ├── core/                  # AES-256-GCM Field-Level Encryption & Security
│   │   ├── data/                  # Verified 520-recipe JSON catalog
│   │   ├── db/                    # SQLAlchemy 2.0 Models & Schema Initializer
│   │   ├── domain/                # LOINC Biomarkers, Recipes & Recommendation Models
│   │   ├── knowledge/             # Clinical Nutrition Knowledge Base (RAG)
│   │   ├── repositories/          # User, Group, Biomarker & Recommendation Repositories
│   │   ├── services/              # Consensus Engine, Validator, RAG Retriever, PDF Parser & LLM Gateway
│   │   │   └── llm/               # Gemini, OpenAI, DeepSeek, Claude & Mock Providers + Centralized Prompts
│   │   ├── static/                # Compiled KMP Wasm web bundle served at /
│   │   └── main.py                # FastAPI Application, /bootstrap & /health Endpoints
│   ├── scripts/                   # Gemini batch recipe generator CLI
│   ├── tests/                     # Pytest suite (31 tests)
│   ├── docs/openapi.yaml          # Synced OpenAPI 3.1.0 contract
│   ├── docker-compose.yml         # PostgreSQL 16 setup
│   ├── package_deploy.sh          # RamNaym Cloud ZIP packager (excludes .env, *.db, composeApp.js.map)
│   └── requirements.txt           # Python dependencies
│
├── kmp/                           # Kotlin Multiplatform (Compose Multiplatform) Frontend
│   ├── composeApp/
│   │   ├── src/commonMain/        # Shared UI, MainViewModel, Session /bootstrap Discovery, PDF Picker Contract
│   │   ├── src/androidMain/       # Android entry point & OpenDocument PDF picker
│   │   ├── src/iosMain/           # iOS framework export & UIDocumentPickerViewController PDF picker
│   │   └── src/wasmJsMain/        # Web (WasmJs) entry point & HTML5 file PDF picker
│   └── iosApp/                    # Native Xcode SwiftUI wrapper
│
└── docs/
    ├── openapi.yaml               # OpenAPI 3.1.0 contract (synced with backend/docs/openapi.yaml)
    └── ACTION_STATUS.md           # Project action & status log
```

---

## Quickstart

### Production Cloud Endpoints
- **Dynamic Discovery**: [https://j6tgemptpq36.ramnaymcloud.com/bootstrap](https://j6tgemptpq36.ramnaymcloud.com/bootstrap)
- **Health Check**: [https://j6tgemptpq36.ramnaymcloud.com/health](https://j6tgemptpq36.ramnaymcloud.com/health)
- **LLM Status**: [https://j6tgemptpq36.ramnaymcloud.com/health/llm-status](https://j6tgemptpq36.ramnaymcloud.com/health/llm-status)
- **Swagger Documentation**: [https://j6tgemptpq36.ramnaymcloud.com/docs](https://j6tgemptpq36.ramnaymcloud.com/docs)

### Run the Backend Locally
```bash
cd backend
source .venv/bin/activate
uvicorn main:app --reload --port 8000
pytest -v tests/
```

### Package Backend for RamNaym Cloud
```bash
./backend/package_deploy.sh
```

### Run the KMP Frontend (Android, iOS & Web)
```bash
cd kmp
./gradlew :composeApp:wasmJsBrowserDevelopmentRun   # Web (Wasm)
./gradlew :composeApp:installDebug                  # Android
```
For iOS, open `kmp/iosApp` in **Xcode** and click **Run**.
