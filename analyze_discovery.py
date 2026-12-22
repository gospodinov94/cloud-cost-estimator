import datetime
import json
import os
import sys
import time
from pathlib import Path
from google import genai
from google.genai import types

OUTPUT_FILE = "latest_estimate.json"
SKILL_FILE = os.environ.get("SKILL_FILE", "SKILL.md")

FALLBACK_SYSTEM_PROMPT = """
You are a Senior Cloud Solutions Architect & Presales Estimation Lead at B-EYE.
Analyze the client's Discovery answers and platform context, then return a single valid JSON object
(no markdown fences, no extra text) with the exact structure below:

{
  "requestId": "<copy exact requestId from input>",
  "generatedAt": "<ISO-8601 UTC timestamp>",
  "summary": "2-3 sentence executive summary of the project scope and key drivers.",
  "estimateRange": {
    "minMDs": 0,
    "expectedMDs": 0,
    "maxMDs": 0,
    "confidence": "Low | Medium | High",
    "rationale": "Brief explanation of the effort range."
  },
  "effortBreakdown": [
    {
      "phase": "Phase name",
      "activities": ["Activity 1", "Activity 2"],
      "roles": ["Solutions Architect", "Data Engineer"],
      "minMDs": 0,
      "expectedMDs": 0,
      "maxMDs": 0
    }
  ],
  "recommendedArchitecture": {
    "cloudPlatform": "e.g. Microsoft Azure / AWS / GCP",
    "corePlatform": "e.g. Microsoft Fabric / Databricks / Snowflake",
    "ingestion": "e.g. Azure Data Factory / Fivetran / Airbyte / Custom",
    "biLayer": "e.g. Power BI / Tableau / Looker / N/A",
    "aiLayer": "e.g. Azure OpenAI / RAG / N/A",
    "rationale": "Brief justification."
  },
  "assumptions": ["Assumption 1", "Assumption 2"],
  "risksAndDependencies": [
    {
      "severity": "Low | Medium | High",
      "item": "Risk or dependency description",
      "mitigation": "How to mitigate it"
    }
  ],
  "missingInformation": ["Follow-up question 1", "Follow-up question 2"],
  "implementationRecommendations": ["Recommendation 1", "Recommendation 2"]
}
"""


def load_system_prompt(skill_path: str = SKILL_FILE) -> str:
    # Check current working directory and the directory containing this script
    candidates = [
        Path(skill_path),
        Path(__file__).resolve().parent / skill_path,
    ]
    for path in candidates:
        if path.exists():
            print(f"Loaded skill prompt from {path}")
            return path.read_text(encoding="utf-8").strip()

    print(f"Warning: {skill_path} not found. Using built-in fallback prompt.")
    return FALLBACK_SYSTEM_PROMPT.strip()


def load_payload() -> dict:
    raw = os.environ.get("DISCOVERY_PAYLOAD", "").strip()
    if raw:
        return json.loads(raw)
    if len(sys.argv) > 1 and os.path.exists(sys.argv[1]):
        with open(sys.argv[1], "r", encoding="utf-8") as f:
            return json.load(f)
    raise ValueError("No DISCOVERY_PAYLOAD env var or input JSON file provided.")


def clean_json_text(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def run_analysis(payload: dict) -> dict:
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    system_prompt = load_system_prompt()
    prompt = f"{system_prompt}\n\nClient Discovery Input JSON:\n{json.dumps(payload, indent=2)}"

    # Preferred model first, then any other available flash/pro models from your API key
    preferred = [
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.8-flash",
        "gemini-2.5-pro",
    ]
    available = []
    try:
        for m in client.models.list():
            name = m.name.replace("models/", "")
            methods = (
                getattr(m, "supported_actions", None)
                or getattr(m, "supported_generation_methods", [])
                or []
            )
            if "generateContent" in methods and "gemini" in name:
                available.append(name)
    except Exception as e:
        print(f"Warning: Could not list models: {e}")

    models_to_try = [m for m in preferred if not available or m in available]
    if not models_to_try:
        models_to_try = preferred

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
                        temperature=0.1,
                    ),
                )
                break
            except Exception as e:
                last_error = e
                err_str = str(e)
                print(f"Error with {model_name} on attempt {attempt + 1}: {err_str}")
                if "503" in err_str or "UNAVAILABLE" in err_str or "429" in err_str:
                    wait_seconds = 5 * (attempt + 1)
                    print(f"Retrying in {wait_seconds} seconds...")
                    time.sleep(wait_seconds)
                else:
                    break
        if response is not None:
            break

    if response is None:
        raise last_error

    raw_text = clean_json_text(response.text)
    result = json.loads(raw_text)
    result["requestId"] = payload.get("requestId", result.get("requestId", ""))
    result["generatedAt"] = (
        datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    )
    return result


def main():
    payload = load_payload()
    estimate = run_analysis(payload)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(estimate, f, indent=2, ensure_ascii=False)
    print(f"Saved AI estimate to {OUTPUT_FILE} (requestId: {estimate.get('requestId')})")


if __name__ == "__main__":
    main()
