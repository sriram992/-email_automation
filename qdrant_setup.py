from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams

# Connect to Qdrant
client = QdrantClient(host="localhost", port=6333)

# Create collection for email embeddings
collection_name = "email_embeddings"

# Delete if exists (for fresh start)
try:
    client.delete_collection(collection_name=collection_name)
    print(f"Deleted existing collection: {collection_name}")
except:
    print(f"Collection {collection_name} doesn't exist, creating new one")

# Create new collection
# Using 384 dimensions for sentence-transformers/all-MiniLM-L6-v2
client.create_collection(
    collection_name=collection_name,
    vectors_config=VectorParams(size=384, distance=Distance.COSINE)
)

print(f"✓ Created Qdrant collection: {collection_name}")
print(f"✓ Vector dimension: 384")
print(f"✓ Distance metric: COSINE")

# Verify collection
collections = client.get_collections()
print(f"\nAvailable collections: {collections}")