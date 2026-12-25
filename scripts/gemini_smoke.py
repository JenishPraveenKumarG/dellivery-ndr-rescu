"""Check live Gemini slot extraction with synthetic replies and no TMS calls."""

from app.agent.llm import DEFAULT_GEMINI_MODEL, GeminiError, GeminiSlotModel
from app.agent.parser import scheduling_projection, today_in_india
from app.config import read_settings


def main():
    settings = read_settings()
    key = settings["GEMINI_API_KEY"]
    if not key:
        print("Add GEMINI_API_KEY to .env.local first.")
        return 1
    model = GeminiSlotModel(key, settings["GEMINI_MODEL"] or DEFAULT_GEMINI_MODEL)
    examples = (
        ("Reported English reply", "like day after tomorrow evening", (2, "evening")),
        ("English", "2 days later evenings is fine im out of town", (2, "evening")),
        ("Hinglish", "Kal shaam", (1, "evening")),
        ("Hindi", "परसों दोपहर में भेज दीजिए", (2, "afternoon")),
        ("Tamil", "நாளை காலை வாருங்கள்", (1, "morning")),
    )
    passed = 0
    for label, text, expected in examples:
        try:
            actual = model.request_slot(scheduling_projection(text), today=today_in_india())
        except GeminiError as error:
            print(f"{label}: {error}")
            return 1
        if actual == expected:
            passed += 1
            print(f"{label}: PASS ({actual[0]}, {actual[1]})")
        else:
            print(f"{label}: FAIL (expected {expected}, got {actual})")
    print(f"{passed}/{len(examples)} Gemini checks passed.")
    return int(passed != len(examples))


if __name__ == "__main__":
    raise SystemExit(main())
