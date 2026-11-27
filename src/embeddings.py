import os
from functools import lru_cache

MODEL_NAME = "BAAI/bge-small-en-v1.5"


@lru_cache(maxsize=1)
def get_model():
    from fastembed import TextEmbedding
    return TextEmbedding(MODEL_NAME, cache_dir=os.getenv("MODEL_CACHE_DIR"))


def embed(texts, batch_size=16):
    return [[float(x) for x in vec] for vec in get_model().embed(list(texts), batch_size=batch_size)]


def to_pg(vec):
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"
