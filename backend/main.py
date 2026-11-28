import json
import os
import sqlite3
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from groq import Groq
from pydantic import BaseModel

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "backend" / "biomarkers.db"
UI_PATH = BASE_DIR / "frontend" / "index.html"

app = FastAPI(title="ZenixBio Clinical Biomarker Intelligence API")


class AskRequest(BaseModel):
    question: str
    biomarker_id: Optional[str] = None


def get_db():
    if not DB_PATH.exists():
        raise HTTPException(
            status_code=404,
            detail="Database not found. Run `python backend/ingest.py` and `python backend/score_and_analyze.py` first.",
        )
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@app.get("/")
def serve_ui():
    if not UI_PATH.exists():
        return {"message": "API running. Create frontend/index.html to view dashboard."}
    return FileResponse(UI_PATH)


@app.get("/api/overview")
def get_overview():
    conn = get_db()
    rows = [dict(r) for r in conn.execute("SELECT * FROM biomarkers ORDER BY momentum_score DESC").fetchall()]
    conn.close()

    biomarkers = []
    area_stats = {}

    for r in rows:
        phases = json.loads(r.pop("phases_json") or "{}")
        countries = json.loads(r.pop("countries_json") or "{}")
        sponsors = json.loads(r.pop("sponsors_json") or "{}")
        report = json.loads(r.pop("agent_report_json") or "{}")

        item = {
            **r,
            "phases": phases,
            "countries": countries,
            "sponsors": sponsors,
            "report": report,
        }
        biomarkers.append(item)

        area = r["area"]
        bucket = area_stats.setdefault(
            area,
            {"area": area, "biomarker_count": 0, "total_trials": 0, "score_sum": 0.0, "growth_sum": 0.0},
        )
        bucket["biomarker_count"] += 1
        bucket["total_trials"] += int(r["total_trials"] or 0)
        bucket["score_sum"] += float(r["momentum_score"] or 0.0)
        bucket["growth_sum"] += float(r["pub_growth_pct"] or 0.0)

    areas = []
    for b in area_stats.values():
        cnt = max(b["biomarker_count"], 1)
        areas.append({
            "area": b["area"],
            "biomarker_count": b["biomarker_count"],
            "total_trials": b["total_trials"],
            "avg_momentum": round(b["score_sum"] / cnt, 1),
            "avg_pub_growth": round(b["growth_sum"] / cnt, 1),
        })
    areas.sort(key=lambda x: x["avg_momentum"], reverse=True)

    return {
        "kpis": {
            "tracked_biomarkers": len(biomarkers),
            "total_trials": sum(int(x["total_trials"] or 0) for x in biomarkers),
            "top_biomarker": biomarkers[0]["name"] if biomarkers else "N/A",
            "leading_area": areas[0]["area"] if areas else "N/A",
        },
        "biomarkers": biomarkers,
        "therapeutic_areas": areas,
    }


@app.get("/api/biomarkers/{biomarker_id}/trials")
def get_biomarker_trials(biomarker_id: str, limit: int = 25):
    conn = get_db()
    trials = [
        dict(r)
        for r in conn.execute(
            "SELECT nct_id, title, phase, status, sponsor, sponsor_class, countries, start_date "
            "FROM trials WHERE biomarker_id = ? LIMIT ?",
            (biomarker_id, limit),
        ).fetchall()
    ]
    conn.close()
    return {"biomarker_id": biomarker_id, "trials": trials}


@app.post("/api/ask")
def ask_copilot(req: AskRequest):
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise HTTPException(status_code=400, detail="GROQ_API_KEY missing in .env")

    conn = get_db()
    rows = [dict(r) for r in conn.execute("SELECT * FROM biomarkers ORDER BY momentum_score DESC").fetchall()]
    conn.close()

    compact = [
        {
            "id": r["id"],
            "name": r["name"],
            "area": r["area"],
            "bii_score": r["momentum_score"],
            "quadrant": r["quadrant"],
            "total_trials": r["total_trials"],
            "recruiting_trials": r["recruiting_trials"],
            "late_stage_pct": r["late_stage_pct"],
            "industry_pct": r["industry_pct"],
            "country_count": r["country_count"],
            "pub_growth_pct": r["pub_growth_pct"],
        }
        for r in rows
    ]

    client = Groq(api_key=api_key)
    model = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a precision medicine intelligence assistant. Answer strictly from the provided "
                    "biomarker dataset. Be concise, structured, and cite exact BII scores, trial counts, and growth percentages.\n"
                    f"Dataset: {json.dumps(compact)}"
                ),
            },
            {"role": "user", "content": req.question},
        ],
        temperature=0.2,
    )
    return {"answer": resp.choices[0].message.content}