import chromadb
import requests
# from chromadb.auth.token_authn import TokenAuthClientProvider  # ← new
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
import os
from dotenv import load_dotenv

from llm_provider import get_llm_no_tools

load_dotenv()

# ✅ Reusable cloud client function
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

def retrieve_context(query):
    client = get_chroma_client()
    collection = client.get_collection("web_knowledge")
    
    # Embed the query yourself using HuggingFace (same model used in store_text)
    embeddings_model = HuggingFaceEmbeddings(model_name="sentence-transformers/all-MiniLM-L6-v2")
    query_embedding = embeddings_model.embed_query(query)
    
    # Use query_embeddings instead of query_texts
    results = collection.query(query_embeddings=[query_embedding], n_results=5)
    return "\n".join(results["documents"][0])

# generate_answer and call_groq_api stay exactly the same ✅
def generate_answer(query):
    context = retrieve_context(query)

    prompt = f"""
Use this website information to answer:

{context}

Question: {query}
"""

    # Get LLM instance
    llm = get_llm_no_tools()

    # Call the model
    response = llm.invoke(prompt)

    return response.content


def detect_intent(query: str) -> str:
    greetings = [
        "hi", "hello", "hey",
        "good morning", "good evening"
    ]

    query_clean = query.strip().lower()

    # Only greeting if EXACT or SHORT
    if query_clean in greetings:
        return "greeting"

    if len(query_clean.split()) <= 2 and query_clean in greetings:
        return "greeting"

    return "question"