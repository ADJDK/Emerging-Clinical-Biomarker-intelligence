# Emerging Clinical Biomarker Intelligence Platform

**Zenix Bio Hackathon 01 — Problem Statement 1: Emerging Clinical Biomarker Intelligence for Precision Medicine**

For this using AI. I have created a website that takes data from government APIs and connects them to my SQLite Database and using an algorithm check which ever biomarker is ready for commercial use and what state of development it is in. This is an end-to-end clinical intelligence pipeline and interactive web dashboard that evaluates **14 emerging biomarker areas** across **5 therapeutic domains** using live data from **ClinicalTrials.gov API v2** and **Europe PMC**, computes a transparent **Biomarker Intelligence Index (BII)**, generates structured multi-agent assessments with **LangGraph** and **Pydantic**, and provides auditable study drill-downs and dataset-grounded Q&A.

---

## Tracked Biomarkers & Therapeutic Domains (14 Areas)

* **Oncology & Liquid Biopsy:** ctDNA (Minimal Residual Disease), Tumor Mutational Burden (TMB), Exosomal RNA & Extracellular Vesicles, Spatial Transcriptomics
* **Neurology & CNS:** Plasma p-Tau217, Neurofilament Light Chain (NfL), Alpha-Synuclein Seed Amplification, Glial Fibrillary Acidic Protein (GFAP)
* **Immunology & Autoimmune:** Gut Microbiome Signatures, Multiplex Proteomic Panels (Olink/SomaScan), Single-Cell Immune Profiling
* **Cell & Gene Therapy:** CAR-T Persistence & Exhaustion Markers, Anti-AAV Neutralizing Antibody Assays
* **AI & Digital Biomarkers:** AI Digital Pathology & Radiomics

---

## System Architecture & Data Flow

1. **Data Ingestion (`backend/ingest.py`):**
   * Queries **ClinicalTrials.gov API v2** (`https://clinicaltrials.gov/api/v2/studies`) with `countTotal=true` and `pageSize=100` per biomarker to retrieve total study counts, recruiting/active study counts, trial phases, lead sponsors and sponsor classes (`INDUSTRY` vs. academic/other), country footprints, and `NCT` study records.
   * Queries **Europe PMC REST API** (`https://www.ebi.ac.uk/europepmc/webservices/rest/search`) comparing publication counts from `2024–2026` against `2021–2023` to calculate recent publication growth.
   * Stores normalized summary metrics in the `biomarkers` table and study-level records in the `trials` table inside SQLite (`backend/biomarkers.db`).

2. **Quantitative Scoring & LangGraph Multi-Agent Pipeline (`backend/score_and_analyze.py`):**
   * **Biomarker Intelligence Index (0–100):** Min-max normalizes five weighted pillars across the tracked biomarkers:
     * **Active / Recruiting Trials (25%)**
     * **Industry Sponsor Share (20%)**
     * **Late-Stage Trial Share — Phase 2–4 (20%)**
     * **Country Footprint (15%)**
     * **Publication Growth — 2024–2026 vs. 2021–2023 (20%)**
   * **Quadrant Classification:** Categorizes biomarkers into *Commercial & Clinical Leaders*, *High-Momentum Emerging*, *Late-Stage / Specialized*, or *Early / Discovery Stage*.
   * **3-Node LangGraph Workflow (`StateGraph`):**
     * `clinical_analyst`: Compiles verified trial, sponsor, and publication metrics into a structured clinical signal.
     * `strategist`: Uses Groq + Pydantic (`BiomarkerAssessment`) to produce structured `clinical_readiness`, `executive_summary`, `key_bottleneck`, `future_outlook`, and `confidence_note` (with deterministic fallback if no API key is configured).
     * `risk_reviewer`: Adds sample-size caveats when sampled study counts are small (`< 25`) before persisting the report to SQLite.

3. **Backend API & Interactive Dashboard (`backend/main.py` & `frontend/index.html`):**
   * `GET /`: Serves the interactive web dashboard.
   * `GET /api/overview`: Returns KPIs, ranked biomarkers, and aggregated therapeutic area metrics.
   * `GET /api/biomarkers/{biomarker_id}/trials`: Returns sampled `NCT` records linking directly to `https://clinicaltrials.gov/study/{nct_id}`.
   * `POST /api/ask`: Answers user questions strictly from the SQLite biomarker dataset via Groq.

---

## Project Structure

```text
zenixbio-intelligence/
├── backend/
│   ├── ingest.py              # Fetches ClinicalTrials.gov v2 & Europe PMC data into SQLite
│   ├── score_and_analyze.py   # Computes BII scores, quadrants, and runs LangGraph agents
│   ├── main.py                # FastAPI server exposing REST endpoints and serving the UI
│   └── biomarkers.db          # SQLite database (generated after running ingest & analyze)
├── frontend/
│   └── index.html             # Interactive dashboard (filters, BII bars, quadrant plot, trials, copilot)
├── .env.example               # Environment variable template
├── .gitignore                 # Excludes virtual environments, caches, and secrets
└── README.md   
