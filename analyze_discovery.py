import json
import os
import sys
import time
from datetime import datetime, timezone
from google import genai
from google.genai import types

OUTPUT_FILE = "latest_estimate.json"


def build_prompt(payload: dict) -> str:
    scopes = ", ".join(payload.get("scopes", [])) or "Data Platform"
    depth = payload.get("depth", "extended")
    answers = payload.get("answers", [])
    platform_context = payload.get("platformContext", {})

    formatted_qa = "\n".join(
        f"- [{item.get('level', '').upper()} | {','.join(item.get('scopes', []))}] "
        f"{item.get('question', '')}\n  Answer: {item.get('answer') or '(not provided)'}"
        for item in answers
    )

    return f"""
You are a Principal Cloud Data & AI Solutions Architect at B-EYE.
Analyze the completed client Discovery Questionnaire and produce a structured, realistic project estimation.

Selected Scope(s): {scopes}
Discovery Depth: {depth}
Optional Platform Estimator Context: {json.dumps(platform_context)}

Discovery Questionnaire Answers:
{formatted_qa}

Return ONLY valid JSON with this EXACT schema:
{{
  "generatedAt": "{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
  "summary": "2-3 sentence executive summary of the proposed project",
  "estimateRange": {{
    "minMDs": 0,
    "expectedMDs": 0,
    "maxMDs": 0,
    "confidence": "Low | Medium | High",
    "rationale": "Why this range applies given complexity and completeness of answers"
  }},
  "effortBreakdown": [
    {{
      "phase": "e.g. Discovery & Architecture",
      "activities": ["Activity 1", "Activity 2"],
      "roles": ["Solutions Architect", "Data Engineer"],
      "minMDs": 0,
      "expectedMDs": 0,
      "maxMDs": 0
    }}
  ],
  "recommendedArchitecture": {{
    "cloudPlatform": "e.g. Azure / AWS / GCP",
    "corePlatform": "e.g. Microsoft Fabric / Databricks / Snowflake",
    "ingestion": "e.g. Azure Data Factory / Fivetran / Airbyte",
    "biLayer": "e.g. Power BI / Tableau / N/A",
    "aiLayer": "e.g. Azure OpenAI + Vector Search / N/A",
    "rationale": "Short explanation of why this stack fits"
  }},
  "assumptions": ["Assumption 1", "Assumption 2"],
  "risksAndDependencies": [
    {{
      "item": "Risk or dependency description",
      "severity": "Low | Medium | High",
      "mitigation": "Suggested mitigation"
    }}
  ],
  "missingInformation": [
    "Specific follow-up question needed to narrow the estimate"
  ],
  "implementationRecommendations": [
    "Actionable recommendation (e.g. MVP phasing, CI/CD, governance, quick wins)"
  ]
}}

Rules:
- Ensure sum of effortBreakdown expectedMDs is consistent with estimateRange.expectedMDs.
- Be realistic about enterprise consulting effort (Data Engineering, BI, AI, QA, PM, Architecture).
- If many answers are "(not provided)", widen the min–max range, set confidence to "Low", and list the gaps in missingInformation.
- Output ONLY valid JSON. No markdown fences.
"""


def run_analysis(payload: dict) -> dict:
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    prompt = build_prompt(payload)

    models_to_try = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
    response = None
    last_error = None

    for model_name in models_to_try:
        for attempt in range(3):
            try:
                print(f"Trying {model_name} (attempt {attempt + 1}/3)...")
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.2,
                    ),
                )
                break
            except Exception as e:
                last_error = e
                print(f"Error with {model_name} on attempt {attempt + 1}: {e}")
                if "503" in str(e) or "UNAVAILABLE" in str(e) or "429" in str(e):
                    time.sleep(5 * (attempt + 1))
                else:
                    break
        if response is not None:
            break

    if response is None:
        raise last_error

    result = json.loads(response.text)
    result["requestId"] = payload.get("requestId", "")
    return result


def main():
    raw_payload = os.environ.get("DISCOVERY_PAYLOAD", "").strip()
    if not raw_payload and len(sys.argv) > 1:
        with open(sys.argv[1], "r", encoding="utf-8") as f:
            raw_payload = f.read()

    if not raw_payload:
        raise ValueError("Missing DISCOVERY_PAYLOAD env var or input JSON file.")

    payload = json.loads(raw_payload)
    estimate = run_analysis(payload)

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(estimate, f, indent=2, ensure_ascii=False)

    print(f"Successfully wrote {OUTPUT_FILE}!")


if __name__ == "__main__":
    main()
