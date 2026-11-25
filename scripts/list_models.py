"""Print the models your key can use.

Usage:
    python scripts/list_models.py            (Flash models)
    python scripts/list_models.py gemma      (Gemma open-weight models)
"""
import os
import sys

from dotenv import load_dotenv
from google import genai

load_dotenv()
word = (sys.argv[1] if len(sys.argv) > 1 else "flash").lower()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

for m in client.models.list():
    actions = getattr(m, "supported_actions", None) or []
    if word in m.name.lower() and "generateContent" in actions:
        print(m.name.replace("models/", ""), "|", m.display_name)