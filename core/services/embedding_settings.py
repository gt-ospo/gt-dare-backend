"""The embedding model that documents and search queries use.

GT Granite adapters always use the environment model and collection. On other
deployments an admin can override these in Platform settings. Each model gets
its own Weaviate collection because two vector spaces cannot be searched together.
"""

import re
from dataclasses import dataclass

from django.conf import settings

from config import env
from core.models import PlatformSettings

# The local GT adapters expose OpenAI-compatible aliases, also used by other
# deployments. The alias alone does not identify the Granite adapter.
_GRANITE_ADAPTERS = {
    "http://embed.dns.podman:8000/v1",
    "http://embed:8000/v1",
    "http://granite:8000/v1",
}


def uses_fixed_granite() -> bool:
    return (
        env.GT_DEPLOYMENT
        or (env.EMBEDDING_BASE_URL or "").rstrip("/") in _GRANITE_ADAPTERS
    )


@dataclass(frozen=True)
class ActiveEmbedding:
    model: str
    dimensions: int
    collection: str


def active_embedding() -> ActiveEmbedding:
    row = None
    if not uses_fixed_granite():
        row = PlatformSettings.objects.filter(pk=PlatformSettings.SINGLETON_ID).first()
    if row and row.embedding_model:
        return ActiveEmbedding(
            row.embedding_model, row.embedding_dimensions, row.embedding_collection
        )
    return ActiveEmbedding(
        env.EMBEDDING_MODEL,
        env.EMBEDDING_DIMENSIONS,
        settings.WEAVIATE["COLLECTION_NAME"],
    )


def collection_for(model: str, dimensions: int) -> str:
    # Weaviate collection names allow only letters, digits and underscores.
    slug = re.sub(r"[^A-Za-z0-9]+", "_", model).strip("_")
    return f"{settings.WEAVIATE['COLLECTION_NAME']}_{slug}_{dimensions}"
