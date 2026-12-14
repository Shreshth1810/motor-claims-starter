"""One live Gemini call to check the key and model: python scripts/check_gemini.py

Prints the model name and a short reply, then makes one small structured-JSON call with a task schema so a
schema Gemini rejects shows up early. Never prints the API key.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.ai.provider import GeminiProvider, Part, ProviderError  # noqa: E402
from src.ai.schemas import ScoreRiskOutput  # noqa: E402
from src.core.config import llm_config  # noqa: E402


def main() -> int:
    try:
        provider = GeminiProvider(llm_config()["providers"]["gemini"])
    except ProviderError as exc:
        print(f"Gemini is not configured: {exc}")
        return 1
    print(f"Model: {provider.model}")
    try:
        reply = provider.generate_text("Reply with one short sentence confirming you can read this.")
        print(f"Reply: {reply}")
        data = provider.generate_json(
            "score_risk",
            "Explain a fraud risk score for a motor claim. Answer only with JSON matching the schema.",
            [Part.of_text('{"score": 10, "band": "low", "contributions": [{"id": "night_single_vehicle", '
                          '"label": "Night-time single-vehicle accident", "weight": 10}]}')],
            ScoreRiskOutput,
        )
        print(f"Structured JSON call: OK (confidence {data['confidence']:.2f}, summary: {data['summary'][:80]})")
    except ProviderError as exc:
        print(f"Gemini call failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
