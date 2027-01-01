from __future__ import annotations

import argparse
from pathlib import Path

from bot.intent_recognition import IntentRecognizer


def main() -> int:
    parser = argparse.ArgumentParser(description="Test local intent recognition without Discord")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("intents.json"))
    parser.add_argument("text", nargs="*", help="Optional phrase. Omit for interactive mode.")
    args = parser.parse_args()

    try:
        recognizer = IntentRecognizer.load(args.config)
    except Exception as exc:
        print(f"Could not initialize intent recognition: {exc}")
        return 1

    def show(text: str) -> None:
        print(f"Input: {text!r}")
        try:
            result = recognizer.classify(text, rank_rejected=True)
        except Exception as exc:
            print(f"Classification rejected: recognition error ({type(exc).__name__})")
            return
        for index, match in enumerate(result.matches[:3], 1):
            print(f"{index}. {match.intent}: {match.score:.3f} "
                  f"(threshold {match.threshold:.3f}, example: {match.example!r})")
        if not result.matches:
            print("Matches: unavailable")
        margin = "unavailable" if result.margin is None else f"{result.margin:.3f}"
        print(f"Top-two margin: {margin} (minimum {recognizer.config.min_margin:.3f})")
        if result.accepted:
            print(f"Classification: {result.accepted.intent} ({result.accepted.score:.3f})")
        else:
            print(f"Classification rejected: {result.reason}")
        print(f"Processing time: {result.elapsed_ms:.1f} ms")

    if args.text:
        show(" ".join(args.text))
        return 0
    print("Enter a phrase or type /quit to exit.")
    while True:
        try:
            text = input("> ")
        except (EOFError, KeyboardInterrupt):
            return 0
        if text.strip() == "/quit":
            return 0
        show(text)


if __name__ == "__main__":
    raise SystemExit(main())
