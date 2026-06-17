import chromadb
import os
from dotenv import load_dotenv

load_dotenv()

print("Tenant:", os.getenv("CHROMA_TENANT"))
print("Database:", os.getenv("CHROMA_DATABASE"))
print("API Key starts with:", os.getenv("CHROMA_API_KEY", "")[:6])

try:
    client = chromadb.HttpClient(
        ssl=True,
        host="api.trychroma.com",
        port=443,
        tenant=os.getenv("CHROMA_TENANT"),
        database=os.getenv("CHROMA_DATABASE"),
        headers={"x-chroma-token": os.getenv("CHROMA_API_KEY")}
    )
    print("✅ Connected! Collections:", client.list_collections())
except Exception as e:
    print("❌ Connection failed:", e)

# test_chroma.py - add this line
collection = client.get_or_create_collection("web_knowledge")
print("Document count:", collection.count())