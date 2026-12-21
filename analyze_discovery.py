import datetime
import json
import os
import sys
import time
from google import genai
from google.genai import types

OUTPUT_FILE = "latest_estimate.json"

SYSTEM_PROMPT = """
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
      "phase": "Phase name (e.g. Discovery & Design, Data Platform & Ingestion, BI & Analytics, AI/GenAI, QA & Go-Live)",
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

Rules:
- Base effort estimates (in Man-Days, MDs) realistically on the provided scopes, data volume, sources, environments, security, and answers.
- Ensure the sum of effortBreakdown expectedMDs/minMDs/maxMDs aligns with estimateRange.
- Be transparent about missing details in missingInformation and assumptions.
"""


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
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise EnvironmentError("GEMINI_API_KEY environment variable is not set.")

    client = genai.Client(api_key=api_key)

    models_to_try = [
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
    ]

    user_prompt = (
        f"{SYSTEM_PROMPT}\n\n"
        f"Client Discovery Input JSON:\n{json.dumps(payload, indent=2)}"
    )

    last_error = None
    for model_name in models_to_try:
        for attempt in range(1, 4):
            try:
                print(f"Trying {model_name} (attempt {attempt}/3)...")
                response = client.models.generate_content(
                    model=model_name,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.2,
                    ),
                )
                raw_text = clean_json_text(response.text)
                result = json.loads(raw_text)

                # Ensure required metadata is always present and accurate
                result["requestId"] = payload.get("requestId", result.get("requestId", ""))
                result["generatedAt"] = (
                    datetime.datetime.now(datetime.timezone.utc)
                    .isoformat()
                    .replace("+00:00", "Z")
                )
                return result

            except Exception as e:
                last_error = e
                err_str = str(e)
                print(f"Error with {model_name} on attempt {attempt}: {err_str}")

                # Do not waste retries on a model that is not found (404)
                if "404" in err_str or "NOT_FOUND" in err_str:
                    print(f"Model {model_name} not available; trying next fallback model...")
                    break

                # Backoff on temporary capacity/rate errors (503 / 429)
                if attempt < 3 and (
                    "503" in err_str
                    or "429" in err_str
                    or "UNAVAILABLE" in err_str
                    or "RESOURCE_EXHAUSTED" in err_str
                ):
                    wait = 5 * attempt  # 5s, 10s
                    print(f"Waiting {wait}s before retrying...")
                    time.sleep(wait)

    raise last_error


def main():
    payload = load_payload()
    estimate = run_analysis(payload)

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(estimate, f, indent=2, ensure_ascii=False)

    print(f"Saved AI estimate to {OUTPUT_FILE} (requestId: {estimate.get('requestId')})")


if __name__ == "__main__":
    main()
