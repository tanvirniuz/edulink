import os
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
from groq import Groq

client = Groq(api_key=os.environ["GROQ_API_KEY"])

models = client.models.list()
print("Available model IDs for your account:")
for m in models.data:
  print(" -", m.id)