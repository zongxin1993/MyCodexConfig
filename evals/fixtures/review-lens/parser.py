import os

BASE = os.environ.get("DOCSTORE_ROOT", os.getcwd())


def load_document(user_path: str) -> str:
    # Reads the requested document under BASE.
    with open(os.path.join(BASE, user_path), "r", encoding="utf-8") as handle:
        return handle.read()
