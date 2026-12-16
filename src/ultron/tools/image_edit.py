"""Image editing tool — local Pillow edits saved as PNG artifacts."""

from __future__ import annotations

import json
from typing import Any

from ultron.core.registry import ToolRegistry
from ultron.core.types import ToolResult
from ultron.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("image_edit")
class ImageEditTool(BaseTool):
    """Crop, resize, rotate, filter or add text to a local image."""

    tool_id = "image_edit"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="image_edit",
            description=(
                "Edit a local image (crop, resize, rotate, grayscale, blur, "
                "brightness, contrast, flip, text) and save a new PNG."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "source_path": {
                        "type": "string",
                        "description": "Path to the source image.",
                    },
                    "operations": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Ordered list of edit operations.",
                    },
                    "title": {
                        "type": "string",
                        "description": "Optional title for the new image artifact.",
                    },
                },
                "required": ["source_path", "operations"],
            },
            category="media",
            required_capabilities=["file:read", "file:write"],
        )

    def execute(self, **params: Any) -> ToolResult:
        from ultron.artifacts import edit_image

        source = str(params.get("source_path") or "")
        operations = params.get("operations")
        if not source:
            return ToolResult(
                tool_name="image_edit",
                content="No source image path provided.",
                success=False,
            )
        if not isinstance(operations, list):
            return ToolResult(
                tool_name="image_edit",
                content="operations must be a list of edit objects.",
                success=False,
            )
        try:
            meta = edit_image(source, operations, str(params.get("title") or ""))
        except Exception as exc:  # noqa: BLE001 - return a clear error
            return ToolResult(
                tool_name="image_edit",
                content=f"Image edit failed: {exc}",
                success=False,
            )
        return ToolResult(
            tool_name="image_edit",
            content=json.dumps(meta),
            success=True,
            metadata=meta,
        )


__all__ = ["ImageEditTool"]
