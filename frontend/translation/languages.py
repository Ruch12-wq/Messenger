"""Loading helpers for the application's bundled translations."""
import json
from pathlib import Path


class Language:
    """Load a language dictionary by its stable language code."""

    DIRECTORY = Path(__file__).resolve().parent
    DEFAULT_CODE = "eng"
    AVAILABLE = ("eng", "ukr")

    @classmethod
    def load_language(cls, code):
        """Return *code*'s translations, falling back to English when needed."""
        selected_code = code if code in cls.AVAILABLE else cls.DEFAULT_CODE
        with (cls.DIRECTORY / f"{selected_code}.json").open(encoding="utf-8") as file:
            return json.load(file)
