import chromadb
import os
from dotenv import load_dotenv

load_dotenv()

client = chromadb.HttpClient(
    ssl=True,
    host="api.trychroma.com",
    tenant=os.getenv("CHROMA_TENANT"),
    database=os.getenv("CHROMA_DATABASE"),
    headers={"x-chroma-token": os.getenv("CHROMA_API_KEY")}
)

collections = client.list_collections()
print('Collections:', [c.name for c in collections])

if 'web_knowledge' in [c.name for c in collections]:
    collection = client.get_collection('web_knowledge')
    print('Document count:', collection.count())
else:
    print('Collection web_knowledge does not exist')