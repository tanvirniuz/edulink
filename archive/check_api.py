import os
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
import os
from google import genai

API_KEY = os.environ["GEMINI_API_KEY"]

try:
    client = genai.Client(api_key=API_KEY)
    response = client.models.generate_content(
        model="gemini-3.8-flash",
        contents="Hello, reply with 'API working!'"
    )
    print("\n✅ SUCCESS:", response.text)
except Exception as e:
    print("\n❌ API ERROR DETAILS:\n", e)