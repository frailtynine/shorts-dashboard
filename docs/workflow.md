# Sync Workflow

Two background jobs run inside the FastAPI process via APScheduler
(`app/services/worker.py`). Both iterate over `SYNC_CHANNELS`.

## Overview

```mermaid
flowchart LR
    subgraph Scheduler["APScheduler (AppWorker)"]
        R["youtube_retrieval<br/>every YOUTUBE_RETRIEVAL_INTERVAL_SECONDS"]
        A["shorts_ai_processing<br/>every AI_PROCESSING_INTERVAL_SECONDS"]
    end

    R --> COS["ChannelOverviewService.process_channel"]
    A --> YPS["YoutubeAPIProcessingService.process_channel"]

    COS --> API[("YouTube Data API v3")]
    COS --> YTDLP[("yt-dlp<br/>/channel/UC…/shorts")]
    YPS --> API
    YPS --> AI[("Google GenAI")]

    COS --> DB[("SQLite")]
    YPS --> DB
    DB --> UI["Dashboard (FastAPI)"]
```

## 1. YouTube retrieval (hourly)

yt-dlp only lists which videos are Shorts; all numbers come from the Data API.

```mermaid
sequenceDiagram
    autonumber
    participant W as run_youtube_retrieval
    participant S as ChannelOverviewService
    participant API as YouTube Data API
    participant Y as yt-dlp
    participant DB as SQLite

    loop each channel in SYNC_CHANNELS
        W->>S: process_channel(channel)
        S->>API: channels.list (forHandle or id)
        API-->>S: UC id, title, description,<br/>subscribers, video count, total views
        alt channel not found
            S-->>W: ValueError (logged, next channel)
        end
        S->>Y: extract_info(/channel/UC…/shorts,<br/>extract_flat, playlistend=SYNC_MAX_RESULTS)
        Y-->>S: Shorts IDs + titles
        S->>API: videos.list part=statistics (batches of 50)
        API-->>S: views, likes, comments per Short
        S->>DB: save_with_view_point (channel_overviews<br/>+ channel views timeline point)
        S->>DB: create / update retrieved_shorts
        W->>W: sleep YOUTUBE_RETRIEVAL_CHANNEL_PAUSE_SECONDS
    end
```

## 2. Full data + AI theme processing (every minute)

```mermaid
flowchart TD
    Start([run_ai_processing]) --> Loop{{each channel in SYNC_CHANNELS}}
    Loop --> Pick["DB: up to SYNC_THEME_SCAN_LIMIT<br/>shorts without theme (oldest fetched first)"]
    Pick --> Empty{any?}
    Empty -- no --> Loop
    Empty -- yes --> Fetch["YouTube Data API videos.list<br/>part=snippet,contentDetails,statistics"]
    Fetch --> Save["DB: apply_full_data_update<br/>title, description, duration, published_at,<br/>counts, thumbnail + views/likes/comments timeline points"]
    Fetch --> Missing["IDs not returned by API"]
    Missing --> Mark["DB: assign theme 'Не обработано'"]
    Save --> Described["DB: latest shorts without theme"]
    Mark --> Described
    Described --> Batch["batches of 10, parallel threads"]
    Batch --> Gemini["Google GenAI: choose_theme_name<br/>(title, description, known themes)"]
    Gemini --> Theme["DB: get or create theme,<br/>set short.theme_id"]
    Theme --> Loop
```

## External calls per channel

| Step | Source | Endpoint / call | Quota |
| --- | --- | --- | --- |
| Resolve channel | Data API | `channels.list` | 1 unit |
| List Shorts | yt-dlp | `/channel/UC…/shorts` (flat) | — |
| Short stats | Data API | `videos.list?part=statistics` | 1 unit / 50 Shorts |
| Full short data | Data API | `videos.list?part=snippet,contentDetails,statistics` | 1 unit / 50 Shorts |
| Theme | Google GenAI | `choose_theme_name` | per Short |
