from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import yt_dlp

from app.ai.client import AIProcessor
from app.core.config import get_settings
from app.db.crud import ChannelOverviewCRUD, RetrievedShortCRUD, ThemeCRUD
from app.db.session import session_scope
from app.schemas.models import (
    ChannelOverviewCreate,
    RetrievedShortCreate,
    RetrievedShortSchema,
    RetrievedShortUpdate,
)
from app.services.youtube_api_client import YoutubeAPIClient


def _to_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


class ChannelOverviewService:

    def get_channel_data(self, channel_id: str) -> dict:
        client = YoutubeAPIClient(get_settings().youtube_api_key)
        channel = client.get_channel(channel_id)
        if channel is None:
            raise ValueError(f"Channel with ID {channel_id} not found.")

        youtube_channel_id = channel["id"]
        snippet = channel.get("snippet") or {}
        statistics = channel.get("statistics") or {}
        custom_url = str(snippet.get("customUrl") or "")
        channel_overview = ChannelOverviewCreate(
            channel_id=channel_id,
            channel_title=str(snippet.get("title") or ""),
            channel_url=(
                f"https://www.youtube.com/channel/{youtube_channel_id}"
            ),
            uploader_id=custom_url,
            uploader_url=(
                f"https://www.youtube.com/{custom_url}" if custom_url else ""
            ),
            description=str(snippet.get("description") or ""),
            channel_follower_count=(
                None
                if statistics.get("hiddenSubscriberCount")
                else _to_int(statistics.get("subscriberCount"))
            ),
            playlist_count=_to_int(statistics.get("videoCount")),
            last_synced_at=datetime.now(timezone.utc),
        )

        playlist_items = self._list_channel_shorts(
            youtube_channel_id,
            get_settings().sync_max_results,
        )
        video_ids = [item["id"] for item in playlist_items]
        stats_by_id = {
            video["id"]: video.get("statistics") or {}
            for video in client.get_videos(video_ids, part="statistics")
        }

        fetched_at = datetime.now(timezone.utc)
        entries = []
        for item in playlist_items:
            video_id = item["id"]
            video_stats = stats_by_id.get(video_id, {})
            entries.append(
                RetrievedShortCreate(
                    video_id=video_id,
                    channel_id=channel_id,
                    channel_title=channel_overview.channel_title,
                    title=str(item.get("title") or ""),
                    view_count=_to_int(video_stats.get("viewCount")) or 0,
                    like_count=_to_int(video_stats.get("likeCount")) or 0,
                    comment_count=(
                        _to_int(video_stats.get("commentCount")) or 0
                    ),
                    fetched_at=fetched_at,
                )
            )

        return {
            "channel_overview": channel_overview,
            "entries": entries,
            "view_count": _to_int(statistics.get("viewCount")) or 0,
        }

    def _list_channel_shorts(
        self,
        youtube_channel_id: str,
        max_results: int,
    ) -> list[dict]:
        """List Shorts via yt-dlp; only IDs and titles are used from it."""
        ydl_opts = {
            "quiet": True,
            "skip_download": True,
            "extract_flat": True,
            "playlistend": max_results,
            "js_runtimes": {"node": {}},
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(
                f"https://www.youtube.com/channel/{youtube_channel_id}/shorts",
                download=False,
            )
        if info is None:
            raise ValueError(f"Channel {youtube_channel_id} not found.")
        return [
            entry for entry in info.get("entries") or []
            if entry and entry.get("id")
        ]

    def save_channel_data(
        self,
        channel_overview: ChannelOverviewCreate,
        view_count: int = 0,
    ):
        with session_scope() as session:
            channel_crud = ChannelOverviewCRUD(session)
            channel_crud.save_with_view_point(
                channel_overview,
                view_count
            )

    def save_shorts_from_channel_overview(
        self,
        channel_id: str,
        payload_list: list[RetrievedShortCreate]
    ) -> None:
        with session_scope() as session:
            shorts_crud = RetrievedShortCRUD(session)
            all_shorts = shorts_crud.list_by_channel(
                channel_id
            )
            all_shorts_ids = [item.video_id for item in all_shorts]
            for retrieved_short in payload_list:
                if retrieved_short.video_id in all_shorts_ids:
                    shorts_crud.update(
                        retrieved_short.video_id,
                        retrieved_short
                    )
                else:
                    shorts_crud.create(retrieved_short)
                all_shorts_ids.append(retrieved_short.video_id)

    def save_full_short_data(
        self,
        payload_list: list[tuple[str, RetrievedShortUpdate]],
    ) -> None:
        with session_scope() as session:
            shorts_crud = RetrievedShortCRUD(session)
            for video_id, payload in payload_list:
                shorts_crud.apply_full_data_update(video_id, payload)

    def mark_shorts_as_not_processed(
        self,
        video_ids: list[str],
    ) -> None:
        if not video_ids:
            return

        with session_scope() as session:
            theme_crud = ThemeCRUD(session)
            shorts_crud = RetrievedShortCRUD(session)
            theme = theme_crud.get_by_name("Не обработано")
            if theme is None:
                theme = theme_crud.create("Не обработано")

            for video_id in video_ids:
                shorts_crud.update(
                    video_id,
                    RetrievedShortUpdate(theme_id=theme.id),
                )

    def get_latest_shorts_without_theme(
        self,
        channel_id: str,
        limit: int,
    ) -> list[RetrievedShortSchema]:
        with session_scope() as session:
            shorts_crud = RetrievedShortCRUD(session)
            return shorts_crud.list_latest_without_theme(limit, channel_id)

    def get_latest_described_shorts_without_theme(
        self,
        channel_id: str,
        limit: int,
    ) -> list[RetrievedShortSchema]:
        with session_scope() as session:
            shorts_crud = RetrievedShortCRUD(session)
            return shorts_crud.list_latest_described_without_theme(
                limit,
                channel_id,
            )

    def get_theme_names(self) -> list[str]:
        with session_scope() as session:
            theme_crud = ThemeCRUD(session)
            return theme_crud.list_names()

    def choose_themes_for_batch(
        self,
        shorts: list[RetrievedShortSchema],
        themes: list[str],
    ) -> list[tuple[str, str]]:
        if not shorts:
            return []

        with ThreadPoolExecutor(max_workers=min(10, len(shorts))) as executor:
            return list(
                executor.map(
                    lambda short: self.choose_theme_for_short(short, themes),
                    shorts,
                )
            )

    def choose_theme_for_short(
        self,
        short: RetrievedShortSchema,
        themes: list[str],
    ) -> tuple[str, str]:
        processor = AIProcessor()
        theme_name = processor.choose_theme_name(
            short.title,
            short.description,
            themes,
        )
        return short.video_id, theme_name

    def save_short_theme(self, video_id: str, theme_name: str) -> None:
        with session_scope() as session:
            theme_crud = ThemeCRUD(session)
            shorts_crud = RetrievedShortCRUD(session)
            theme = theme_crud.get_by_name(theme_name)
            if theme is None:
                theme = theme_crud.create(theme_name)
            shorts_crud.update(
                video_id,
                RetrievedShortUpdate(theme_id=theme.id),
            )

    def process_channel(self, channel_id: str):
        channel_data = self.get_channel_data(channel_id)
        self.save_channel_data(
            channel_data["channel_overview"],
            channel_data["view_count"],
        )
        self.save_shorts_from_channel_overview(
            channel_id,
            channel_data["entries"]
        )
