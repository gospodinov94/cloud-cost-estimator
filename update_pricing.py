import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from google import genai
from google.genai import types

HTML_FILE = "index.html"


def get_fabric_azure_prices():
    """Fetches official US East Pay-As-You-Go rates for Fabric F8, F16, and F64 from Azure Retail Prices API."""
    query = urllib.parse.quote(
        "serviceName eq 'Microsoft Fabric' and armRegionName eq 'eastus' and priceType eq 'Consumption'"
    )
    url = f"https://prices.azure.com/api/retail/prices?$filter={query}"
    req = urllib.request.urlopen(url, timeout=15)
    data = json.loads(req.read().decode("utf-8"))

    rates = {}
    for item in data.get("Items", []):
        sku = item.get("skuName", "")
        if sku in ("F8", "F16", "F64") and item.get("unitOfMeasure") == "1 Hour":
            rates[sku] = float(item["retailPrice"])
    return rates


def refresh_config_with_ai(current_config: dict) -> dict:
    """Uses Gemini to update rates while strictly preserving the JSON schema."""
    fabric_live = {}
    try:
        fabric_live = get_fabric_azure_prices()
        print("Live Azure Fabric rates fetched:", fabric_live)
    except Exception as e:
        print("Warning: Could not fetch Azure Retail API directly:", e)

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    current_timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    prompt = f"""
    You are updating the pricing configuration JSON for a Cloud Data Platform Cost Estimator (US East standard enterprise rates).
    Current UTC timestamp: {current_timestamp}.
    Live Azure Retail API rates fetched for Microsoft Fabric (hourly Pay-As-You-Go): {json.dumps(fabric_live)}

    Verify the current official US East list rates for:
    1. Databricks (Jobs/SQL Serverless Small, All-Purpose/SQL Pro Medium, Multi-Node Photon Cluster Large, storage per TB, and 1-year reserved discount multiplier).
    2. Snowflake Enterprise Edition (Small 2 credits/hr, Medium 4 credits/hr, Large 8 credits/hr, storage per TB, and 1-year capacity discount multiplier).
    3. Microsoft Fabric (F8, F16, F64 hourly compute using the live rates above if present, OneLake storage per TB, and 1-year reserved capacity discount multiplier ~0.59).

    Rules:
    - Return ONLY valid JSON matching the exact schema of the input JSON below.
    - Update meta.lastUpdated to "{current_timestamp}".
    - Keep all IDs, structure, and keys identical so the frontend does not break.

    Current JSON:
    {json.dumps(current_config, indent=2)}
    """

    models_to_try = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite"]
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
                print(f"Error with {model_name} on attempt {attempt + 1}: {e}")
                if "503" in str(e) or "UNAVAILABLE" in str(e) or "429" in str(e):
                    wait_seconds = 5 * (attempt + 1)
                    print(f"Retrying in {wait_seconds} seconds...")
                    time.sleep(wait_seconds)
                else:
                    break
        if response is not None:
            break

    if response is None:
        raise last_error

    updated = json.loads(response.text)

    # Validate structure before overwriting HTML
    assert "meta" in updated and "vendors" in updated and "questions" in updated
    for vendor in ("databricks", "snowflake", "fabric"):
        assert vendor in updated["vendors"]
        for tier in ("small", "medium", "large"):
            val = updated["vendors"][vendor]["tiers"][tier]["hourlyCompute"]
            assert isinstance(val, (int, float)) and val > 0

    return updated


def main():
    with open(HTML_FILE, "r", encoding="utf-8") as f:
        html = f.read()

    pattern = re.compile(
        r'(<script id="pricing-config" type="application/json">\s*)(.*?)(\s*</script>)',
        re.DOTALL,
    )
    match = pattern.search(html)
    if not match:
        raise ValueError(f"Could not find <script id='pricing-config'> block in {HTML_FILE}")

    current_config = json.loads(match.group(2))
    updated_config = refresh_config_with_ai(current_config)

    formatted_json = json.dumps(updated_config, indent=2)
    indented_json = "\n".join("  " + line for line in formatted_json.splitlines())

    new_html = html[: match.start(2)] + indented_json + html[match.end(2) :]

    with open(HTML_FILE, "w", encoding="utf-8") as f:
        f.write(new_html)

    print(f"Successfully updated {HTML_FILE}!")


if __name__ == "__main__":
    main()
