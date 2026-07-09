# decode_icon.py
import requests
import base64
import json
 
ES_URL = "http://localhost:9200/yzero_nodes/_doc/<node name>"  # apna index name daalo
 
resp = requests.get(ES_URL)
data = resp.json()
 
raw_b64 = data["_source"]["_raw"]
decoded = base64.b64decode(raw_b64).decode("utf-8")
node = json.loads(decoded)
 
print(json.dumps(node))
print("\n--- ICON FIELD ---")
print(node.get("icon"))