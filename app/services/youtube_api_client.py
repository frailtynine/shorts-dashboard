import httpx

from app.core.config import get_settings
from app.services.utils import chunked

YOUTUBE_API_BASE_URL = "https://www.googleapis.com/youtube/v3"


class YoutubeAPIClient:
    def __init__(self, api_key: str | None = None, timeout: float = 10.0) -> None:
        self.api_key = api_key if api_key is not None else get_settings().youtube_api_key
        self.timeout = timeout
        if not self.api_key:
            raise ValueError("YOUTUBE_API_KEY is not configured.")

    def get(self, resource: str, params: dict) -> dict:
        response = httpx.get(
            f"{YOUTUBE_API_BASE_URL}/{resource}",
            params={**params, "key": self.api_key},
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("error"):
            raise ValueError(str(payload["error"]))
        return payload

    def get_channel(self, channel: str) -> dict | None:
        """Resolve a channel by ID (UC...) or handle (with or without @)."""
        params = {"part": "snippet,statistics,contentDetails"}
        if channel.startswith("UC") and len(channel) == 24:
            params["id"] = channel
        else:
            params["forHandle"] = channel
        items = self.get("channels", params).get("items") or []
        return items[0] if items else None

    def get_videos(
        self,
        video_ids: list[str],
        part: str = "snippet,contentDetails,statistics",
    ) -> list[dict]:
        items: list[dict] = []
        for batch in chunked(video_ids, 50):
            payload = self.get("videos", {"part": part, "id": ",".join(batch)})
            items.extend(payload.get("items") or [])
        return items

