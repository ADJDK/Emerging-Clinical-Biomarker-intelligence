import json
import sqlite3
import time
from collections import Counter
from pathlib import Path
import requests

DB_PATH = Path(__file__).parent / "biomarkers.db"
CT_URL = "https://clinicaltrials.gov/api/v2/studies"
EPMC_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"

BIOMARKERS = [
    {"id": "ctdna_mrd", "name": "ctDNA (Minimal Residual Disease)", "area": "Oncology & Liquid Biopsy", "query": "ctDNA OR minimal residual disease"},
    {"id": "tmb", "name": "Tumor Mutational Burden (TMB)", "area": "Oncology & Liquid Biopsy", "query": "tumor mutational burden"},
    {"id": "exosomal_ev", "name": "Exosomal RNA & Extracellular Vesicles", "area": "Oncology & Liquid Biopsy", "query": "exosomal RNA OR extracellular vesicles biomarker"},
    {"id": "spatial_tx", "name": "Spatial Transcriptomics", "area": "Oncology & Liquid Biopsy", "query": "spatial transcriptomics"},
    {"id": "ptau217", "name": "Plasma p-Tau217", "area": "Neurology & CNS", "query": "p-Tau217 OR phosphorylated tau 217"},
    {"id": "nfl", "name": "Neurofilament Light Chain (NfL)", "area": "Neurology & CNS", "query": "neurofilament light chain"},
    {"id": "asyn_saa", "name": "Alpha-Synuclein Seed Amplification", "area": "Neurology & CNS", "query": "alpha-synuclein seed amplification"},
    {"id": "gfap", "name": "Glial Fibrillary Acidic Protein (GFAP)", "area": "Neurology & CNS", "query": "GFAP biomarker"},
    {"id": "microbiome", "name": "Gut Microbiome Signatures", "area": "Immunology & Autoimmune", "query": "gut microbiome biomarker"},
    {"id": "proteomics", "name": "Multiplex Proteomic Panels (Olink/SomaScan)", "area": "Immunology & Autoimmune", "query": "Olink OR SomaScan OR proteomic biomarker"},
    {"id": "scrna_immune", "name": "Single-Cell Immune Profiling", "area": "Immunology & Autoimmune", "query": "single-cell RNA sequencing immune"},
    {"id": "cart_exhaustion", "name": "CAR-T Persistence & Exhaustion Markers", "area": "Cell & Gene Therapy", "query": "CAR-T persistence OR T-cell exhaustion biomarker"},
    {"id": "aav_neutralizing", "name": "Anti-AAV Neutralizing Antibody Assays", "area": "Cell & Gene Therapy", "query": "AAV neutralizing antibody gene therapy"},
    {"id": "ai_radiomics", "name": "AI Digital Pathology & Radiomics", "area": "AI & Digital Biomarkers", "query": "radiomics OR digital pathology biomarker"},
]

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("DROP TABLE IF EXISTS trials")
    cur.execute("DROP TABLE IF EXISTS biomarkers")
    cur.execute("""
        CREATE TABLE biomarkers (
            id TEXT PRIMARY KEY,
            name TEXT,
            area TEXT,
            query TEXT,
            total_trials INTEGER,
            recruiting_trials INTEGER,
            industry_trials INTEGER,
            sampled_trials INTEGER,
            late_stage_pct REAL,
            industry_pct REAL,
            country_count INTEGER,
            pubs_recent INTEGER,
            pubs_older INTEGER,
            pub_growth_pct REAL,
            momentum_score REAL,
            quadrant TEXT,
            phases_json TEXT,
            countries_json TEXT,
            sponsors_json TEXT,
            agent_report_json TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE trials (
            nct_id TEXT,
            biomarker_id TEXT,
            title TEXT,
            phase TEXT,
            status TEXT,
            sponsor TEXT,
            sponsor_class TEXT,
            countries TEXT,
            start_date TEXT,
            PRIMARY KEY (nct_id, biomarker_id)
        )
    """)
    conn.commit()
    return conn

def fetch_ct_data(bm: dict):
    params = {
        "query.term": bm["query"],
        "countTotal": "true",
        "pageSize": 100,
        "fields": "NCTId,BriefTitle,Phase,OverallStatus,LocationCountry,LeadSponsorName,LeadSponsorClass,StartDate",
    }
    res = requests.get(CT_URL, params=params, timeout=25)
    res.raise_for_status()
    payload = res.json()
    total_trials = payload.get("totalCount", 0)
    studies = payload.get("studies", [])

    phases = Counter()
    countries = Counter()
    sponsors = Counter()
    recruiting = 0
    industry = 0
    trial_rows = []

    for s in studies:
        p = s.get("protocolSection", {})
        nct = p.get("identificationModule", {}).get("nctId", "")
        title = p.get("identificationModule", {}).get("briefTitle", "Untitled Study")
        status = p.get("statusModule", {}).get("overallStatus", "UNKNOWN")
        start_date = p.get("statusModule", {}).get("startDateStruct", {}).get("date", "N/A")
        phase_list = p.get("designModule", {}).get("phases", ["NA"])
        phase_str = ", ".join(phase_list)

        lead_mod = p.get("sponsorCollaboratorsModule", {}).get("leadSponsor", {})
        sponsor_name = lead_mod.get("name", "Unknown")
        sponsor_class = lead_mod.get("class", "OTHER")

        if status in ("RECRUITING", "ACTIVE_NOT_RECRUITING", "ENROLLING_BY_INVITATION"):
            recruiting += 1
        if sponsor_class == "INDUSTRY":
            industry += 1

        for ph in phase_list:
            phases[ph] += 1
        sponsors[sponsor_name] += 1

        locs = p.get("contactsLocationsModule", {}).get("locations", [])
        unique_c = sorted({loc.get("country") for loc in locs if loc.get("country")})
        for c in unique_c:
            countries[c] += 1

        if nct:
            trial_rows.append((
                nct, bm["id"], title, phase_str, status,
                sponsor_name, sponsor_class, ", ".join(unique_c[:5]), start_date
            ))

    return {
        "total_trials": total_trials,
        "sampled_trials": len(studies),
        "recruiting_trials": recruiting,
        "industry_trials": industry,
        "phases": dict(phases),
        "countries": dict(countries.most_common(25)),
        "sponsors": dict(sponsors.most_common(8)),
        "trial_rows": trial_rows,
    }

def fetch_epmc_data(query: str):
    q_recent = f"({query}) AND FIRST_PDATE:[2024-01-01 TO 2026-12-31]"
    q_older = f"({query}) AND FIRST_PDATE:[2021-01-01 TO 2023-12-31]"
    r1 = requests.get(EPMC_URL, params={"query": q_recent, "resultType": "idlist", "format": "json"}, timeout=20).json()
    r2 = requests.get(EPMC_URL, params={"query": q_older, "resultType": "idlist", "format": "json"}, timeout=20).json()
    recent = r1.get("hitCount", 0)
    older = r2.get("hitCount", 0)
    growth = round(((recent - older) / max(older, 1)) * 100, 1)
    return {"pubs_recent": recent, "pubs_older": older, "pub_growth_pct": growth}

def run_ingestion():
    conn = init_db()
    cur = conn.cursor()
    for bm in BIOMARKERS:
        print(f"[Ingesting] {bm['name']}...")
        ct = fetch_ct_data(bm)
        epmc = fetch_epmc_data(bm["query"])

        sampled = max(ct["sampled_trials"], 1)
        phases = ct["phases"]
        total_p = sum(v for k, v in phases.items() if k != "NA") or 1
        late_p = phases.get("PHASE2", 0) + phases.get("PHASE3", 0) + phases.get("PHASE4", 0)

        late_pct = round((late_p / total_p) * 100, 1)
        ind_pct = round((ct["industry_trials"] / sampled) * 100, 1)

        cur.execute("""
            INSERT INTO biomarkers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, '', ?, ?, ?, '{}')
        """, (
            bm["id"], bm["name"], bm["area"], bm["query"],
            ct["total_trials"], ct["recruiting_trials"], ct["industry_trials"], ct["sampled_trials"],
            late_pct, ind_pct, len(ct["countries"]),
            epmc["pubs_recent"], epmc["pubs_older"], epmc["pub_growth_pct"],
            json.dumps(ct["phases"]), json.dumps(ct["countries"]), json.dumps(ct["sponsors"])
        ))
        cur.executemany("INSERT OR IGNORE INTO trials VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", ct["trial_rows"])
        conn.commit()
        time.sleep(0.35)

    conn.close()
    print("Ingestion complete! SQLite DB saved at backend/biomarkers.db")

if __name__ == "__main__":
    run_ingestion()