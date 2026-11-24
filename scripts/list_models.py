"""Print the Gemini models your key can use. Pick a 'flash' one for LLM_MODEL."""
import os
from dotenv import load_dotenv
from google import genai

load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

for m in client.models.list():
    actions = getattr(m, "supported_actions", None) or []
    if "flash" in m.name.lower() and "generateContent" in actions:
        print(m.name.replace("models/", ""), "|", m.display_name)