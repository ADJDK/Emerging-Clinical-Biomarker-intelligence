import json
import os
import sqlite3
from pathlib import Path
from typing import List, TypedDict
from dotenv import load_dotenv
from groq import Groq
from langgraph.graph import END, StateGraph
from pydantic import BaseModel

load_dotenv()

DB_PATH = Path(__file__).parent / "biomarkers.db"


class BiomarkerAssessment(BaseModel):
    clinical_readiness: str
    executive_summary: str
    key_bottleneck: str
    future_outlook: str
    confidence_note: str


class GraphState(TypedDict):
    biomarker: dict
    clinical_signal: str
    assessment: dict
    final_report: dict


def min_max_normalize(values: List[float]) -> List[float]:
    low, high = min(values), max(values)
    if high == low:
        return [50.0 for _ in values]
    return [round(((v - low) / (high - low)) * 100, 1) for v in values]


def classify_quadrant(score: float, growth: float, late_pct: float) -> str:
    if score >= 55 and late_pct >= 35:
        return "Commercial & Clinical Leaders"
    if growth >= 25 or (score >= 40 and late_pct < 35):
        return "High-Momentum Emerging"
    if late_pct >= 35:
        return "Late-Stage / Specialized"
    return "Early / Discovery Stage"


def compute_all_scores(conn: sqlite3.Connection) -> List[dict]:
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM biomarkers").fetchall()]
    if not rows:
        return []

    recruiting_vals = [float(r["recruiting_trials"]) for r in rows]
    industry_vals = [float(r["industry_pct"]) for r in rows]
    late_vals = [float(r["late_stage_pct"]) for r in rows]
    country_vals = [float(r["country_count"]) for r in rows]
    growth_vals = [max(float(r["pub_growth_pct"]), 0.0) for r in rows]

    n_rec = min_max_normalize(recruiting_vals)
    n_ind = min_max_normalize(industry_vals)
    n_late = min_max_normalize(late_vals)
    n_cnt = min_max_normalize(country_vals)
    n_grw = min_max_normalize(growth_vals)

    scored = []
    for idx, r in enumerate(rows):
        bii = round(
            0.25 * n_rec[idx]
            + 0.20 * n_ind[idx]
            + 0.20 * n_late[idx]
            + 0.15 * n_cnt[idx]
            + 0.20 * n_grw[idx],
            1,
        )
        quadrant = classify_quadrant(bii, float(r["pub_growth_pct"]), float(r["late_stage_pct"]))
        r["momentum_score"] = bii
        r["quadrant"] = quadrant
        scored.append(r)

    scored.sort(key=lambda x: x["momentum_score"], reverse=True)
    for r in scored:
        conn.execute(
            "UPDATE biomarkers SET momentum_score = ?, quadrant = ? WHERE id = ?",
            (r["momentum_score"], r["quadrant"], r["id"]),
        )
    conn.commit()
    return scored


def build_agent_graph(client: Groq | None, model: str):
    def clinical_analyst_node(state: GraphState) -> GraphState:
        bm = state["biomarker"]
        sponsors = json.loads(bm.get("sponsors_json") or "{}")
        top_sponsors = ", ".join(list(sponsors.keys())[:3]) or "N/A"
        signal = (
            f"{bm['name']} ({bm['area']}) has {bm['total_trials']} total trials, "
            f"{bm['recruiting_trials']} actively recruiting/active in sample, "
            f"{bm['late_stage_pct']}% late-stage share, {bm['industry_pct']}% industry-led share, "
            f"{bm['country_count']} countries, and {bm['pub_growth_pct']}% pub growth. Top sponsors: {top_sponsors}."
        )
        return {"clinical_signal": signal}

    def strategist_node(state: GraphState) -> GraphState:
        bm = state["biomarker"]
        signal = state["clinical_signal"]

        fallback = {
            "clinical_readiness": "Late-Stage Adoption" if bm["late_stage_pct"] >= 45 else "Mid-Stage Growth",
            "executive_summary": (
                f"{bm['name']} posts a Biomarker Intelligence Index of {bm['momentum_score']}/100 "
                f"within {bm['area']}, supported by {bm['total_trials']} trials and {bm['pub_growth_pct']}% recent publication growth."
            ),
            "key_bottleneck": "Multi-center clinical assay standardization and regulatory qualification across cohorts.",
            "future_outlook": f"Expected to play a growing role in precision patient selection across {bm['area']}.",
            "confidence_note": "Generated via deterministic fallback (no GROQ_API_KEY configured).",
        }

        if not client:
            return {"assessment": fallback}

        prompt = f"""
You are a precision medicine market intelligence analyst.
Using ONLY the verified metrics below, return valid JSON matching:
{{
  "clinical_readiness": "Early Discovery | Translational / Phase 1-2 | Late-Stage / Clinical Adoption",
  "executive_summary": "2 concise sentences summarizing pipeline traction and research momentum.",
  "key_bottleneck": "1 concise sentence on clinical, regulatory, or validation friction.",
  "future_outlook": "1 concise sentence on 3-5 year precision medicine impact.",
  "confidence_note": "1 short note on data scope or sample limitations."
}}

Verified Data:
{signal}
BII Score: {bm['momentum_score']}/100 | Quadrant: {bm['quadrant']}
"""
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.2,
            )
            raw_text = resp.choices[0].message.content or "{}"
            parsed = BiomarkerAssessment.model_validate_json(raw_text)
            return {"assessment": parsed.model_dump()}
        except Exception as exc:
            fallback["confidence_note"] = f"Fallback used after LLM error: {exc}"
            return {"assessment": fallback}

    def risk_reviewer_node(state: GraphState) -> GraphState:
        bm = state["biomarker"]
        assess = dict(state["assessment"])
        if bm["sampled_trials"] < 25:
            assess["confidence_note"] = (
                f"{assess.get('confidence_note', '')} Sample size is small ({bm['sampled_trials']} studies); interpret ratios cautiously."
            ).strip()
        return {"final_report": assess}

    graph = StateGraph(GraphState)
    graph.add_node("clinical_analyst", clinical_analyst_node)
    graph.add_node("strategist", strategist_node)
    graph.add_node("risk_reviewer", risk_reviewer_node)

    graph.set_entry_point("clinical_analyst")
    graph.add_edge("clinical_analyst", "strategist")
    graph.add_edge("strategist", "risk_reviewer")
    graph.add_edge("risk_reviewer", END)

    return graph.compile()


def run_analysis():
    if not DB_PATH.exists():
        raise FileNotFoundError("Run python backend/ingest.py first to create backend/biomarkers.db.")

    conn = sqlite3.connect(DB_PATH)
    scored_rows = compute_all_scores(conn)

    api_key = os.getenv("GROQ_API_KEY")
    model = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    client = Groq(api_key=api_key) if api_key else None

    app_graph = build_agent_graph(client, model)

    for bm in scored_rows:
        print(f"[Analyzing] {bm['name']} -> BII {bm['momentum_score']} ({bm['quadrant']})")
        result = app_graph.invoke({
            "biomarker": bm,
            "clinical_signal": "",
            "assessment": {},
            "final_report": {},
        })
        report_json = json.dumps(result["final_report"])
        conn.execute(
            "UPDATE biomarkers SET agent_report_json = ? WHERE id = ?",
            (report_json, bm["id"]),
        )
        conn.commit()

    conn.close()
    print("Scoring and LangGraph multi-agent analysis complete!")


if __name__ == "__main__":
    run_analysis()