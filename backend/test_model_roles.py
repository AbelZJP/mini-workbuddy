from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from .api.routers import messages
from .api.routers import tasks
from .schemas import ModelConfig


class _CaptureStore:
    def __init__(self) -> None:
        self.inserted: dict[str, object] | None = None

    def insert(self, table: str, data: dict[str, object]) -> dict[str, object]:
        self.inserted = data
        return data


class ModelRolePersistenceTests(unittest.TestCase):
    def test_create_model_persists_chat_role_in_config(self) -> None:
        """Dropping this flag would make a media-only model reappear in the chat picker after reload."""
        store = _CaptureStore()
        payload = ModelConfig(
            id="seedream",
            name="火山图片",
            model="doubao-seedream-5-0-260128",
            supports_chat=False,
            supports_image_generation=True,
        )

        with patch("backend.api.routers.tasks.store", store):
            asyncio.run(tasks.create_model(payload))

        self.assertIsNotNone(store.inserted)
        self.assertIs(json.loads(str(store.inserted["config"])).get("supports_chat"), False)
        self.assertNotIn("supports_chat", store.inserted)

    def test_messages_reject_media_only_chat_model_before_run_creation(self) -> None:
        """Skipping this guard would let an image-only model reach the provider chat API."""
        require_chat_model = getattr(messages, "_require_chat_model", None)
        if require_chat_model is None:
            self.fail("聊天模型请求校验尚未实现")

        with self.assertRaisesRegex(HTTPException, "仅用于图片/视频等专项能力") as raised:
            require_chat_model(
                {
                    "name": "火山图片",
                    "config": json.dumps({"supports_chat": False}),
                }
            )
        self.assertEqual(raised.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
