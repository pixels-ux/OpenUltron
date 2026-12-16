"""REST routes for generated artifacts and their share links."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ultron.artifacts import ArtifactStore

router = APIRouter(prefix="/v1/artifacts", tags=["artifacts"])


@router.get("")
def list_artifacts(limit: int = 50) -> dict[str, Any]:
    store = ArtifactStore()
    try:
        return {"artifacts": store.list(limit)}
    finally:
        store.close()


@router.get("/{token}")
def get_artifact(token: str) -> Response:
    store = ArtifactStore()
    try:
        try:
            meta, data = store.read(token)
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="Artifact not found") from exc
    finally:
        store.close()
    filename = re.sub(r'["\r\n]', "", meta["filename"])
    headers = {
        "Content-Disposition": f'inline; filename="{filename}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }
    return Response(content=data, media_type=meta["mime"], headers=headers)


__all__ = ["router"]
