"""One live Gemini call to check the key and model: python scripts/check_gemini.py

Prints the model name and a short reply, then makes one small structured-JSON call per AI task schema so a
schema Gemini rejects shows up early. Never prints the API key (errors are redacted by the provider).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.ai.provider import GeminiProvider, Part, ProviderError  # noqa: E402
from src.ai.schemas import TASKS  # noqa: E402
from src.core.config import llm_config  # noqa: E402

SCHEMA_PROMPT = ("This is a connectivity test for a motor-insurance claims app. Invent a short, plausible, "
                 "synthetic example and answer only with JSON that matches the schema.")


def main() -> int:
    try:
        provider = GeminiProvider(llm_config()["providers"]["gemini"])
    except ProviderError as exc:
        print(f"Gemini is not configured: {exc}")
        return 1
    print(f"Model: {provider.model}")
    try:
        reply = provider.generate_text("Reply with one short sentence confirming you can read this.")
    except ProviderError as exc:
        print(f"Gemini call failed: {exc}")
        return 1
    print(f"Reply: {reply}")

    failures = 0
    for task, spec in TASKS.items():
        try:
            provider.generate_json(task, SCHEMA_PROMPT, [Part.of_text(f"Task: {task}")], spec["output"])
            print(f"  schema {task:<24} OK")
        except ProviderError as exc:
            failures += 1
            print(f"  schema {task:<24} FAILED: {exc}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
