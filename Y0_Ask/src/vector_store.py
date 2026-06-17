import chromadb
import os
from dotenv import load_dotenv
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

load_dotenv()

def get_chroma_client():
    return chromadb.HttpClient(
        ssl=True,
        host="api.trychroma.com",   # ← double check this in your dashboard
        port=443,                    # ← explicitly set port 443 for SSL
        tenant=os.getenv("CHROMA_TENANT"),
        database=os.getenv("CHROMA_DATABASE"),
        headers={"x-chroma-token": os.getenv("CHROMA_API_KEY")}
    )

def store_text(text_list):
    client = get_chroma_client()
    collection = client.get_or_create_collection("web_knowledge")

    splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=100)
    embeddings_model = HuggingFaceEmbeddings(model_name="sentence-transformers/all-MiniLM-L6-v2")

    for idx, text in enumerate(text_list):
        chunks = splitter.split_text(text)
        embeddings = embeddings_model.embed_documents(chunks)
        collection.add(
            documents=chunks,
            ids=[f"{idx}-{i}" for i in range(len(chunks))],
            embeddings=embeddings
        )

def clear_vector_store():
    client = get_chroma_client()
    collection_name = "web_knowledge"

    if collection_name in [c.name for c in client.list_collections()]:
        client.delete_collection(collection_name)
        return f"✅ '{collection_name}' collection cleared successfully."
    else:
        return f"⚠️ Collection '{collection_name}' not found."

