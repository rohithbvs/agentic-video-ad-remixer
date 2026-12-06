import shutil
from pathlib import Path
from typing import Protocol
from app.config import settings


class StorageBackend(Protocol):
    def save_file(self, src_path: Path, object_key: str) -> str: ...
    def get_path(self, object_key: str) -> Path: ...
    def public_url(self, object_key: str) -> str: ...


class LocalStorage:
    """Shared-volume storage implementation. Swappable with S3Storage for multi-node deploys."""

    def __init__(self, base_dir: str = settings.media_root):
        self.base = Path(base_dir)
        self.base.mkdir(parents=True, exist_ok=True)

    def save_file(self, src_path: Path, object_key: str) -> str:
        dest = self.base / object_key
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dest)
        return object_key

    def get_path(self, object_key: str) -> Path:
        return self.base / object_key

    def public_url(self, object_key: str) -> str:
        return f"/media/{object_key.lstrip('/')}"


storage = LocalStorage()
