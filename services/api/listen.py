"""Private MP3 mount. The client cannot choose an upstream or relay arbitrary headers."""

import time

import anyio
import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from .publication_read import published
from . import ai_labels, station_catalog, stream_lease, studio
from .settings import current


def attach_listener(app, api, connection, listener, checked_listener, engine, *, observations=None):
    @api.get("/radio/first")
    def first(user=Depends(listener), db=Depends(connection)):
        return now_playing(user,db,"main")

    @api.get("/radio/ai")
    def ai(user=Depends(listener), db=Depends(connection)):
        return now_playing(user,db,"ai")

    @api.get("/radio/release")
    def release(user=Depends(listener), db=Depends(connection)):
        return now_playing(user,db,"release")

    def now_playing(user,db,station):
        settings = current(db).settings
        mode = stream_lease.metadata(db, user, settings)
        ready = station_catalog.ready(db,station)
        if station!="main" or ai_labels.active(db):
            eligible = station_catalog.count(db,station)
            airings = db.scalar(published(db,"""
                SELECT count(*) FROM playback_sessions WHERE station_id=:station AND created_at<=clock_timestamp()
            """), {"station":station})
            mode = dict(mode,ready=ready,station_id=station,eligible=eligible,airings=airings)
        row = db.execute(published(db, """
            SELECT p.playback_session_id,p.sequence,p.track_version_id,u.artist,u.title
            FROM playback_sessions p JOIN live_uploads u USING(track_version_id)
            WHERE station_id=:station AND ends_at>clock_timestamp() AND p.created_at<=clock_timestamp()
            ORDER BY sequence DESC LIMIT 1
        """),{"station":station}).first()
        if not row or (station!="main" and (not ready or not eligible)):
            return dict(active=False, artist=None, title=None, marker=None, sequence=None,
                        playback_session_id=None, track_version_id=None, **mode)
        card = ai_labels.info(db,[row.track_version_id])[row.track_version_id] if ai_labels.active(db) else {}
        if studio.active(db) and settings["feature_flags"].get("artist_music", True):
            details = db.execute(published(db, ai_labels.route(db,"""
                SELECT t.id AS track_id, t.owner_id AS artist_id, u.duration_seconds, v.genre, v.style, v.bpm, v.key,
                       d.details->>'cover' AS cover,
                       (v.preview_allowed AND v.telegram_file_id IS NOT NULL
                         AND v.track_version_id ~ '^[a-zA-Z0-9-]{1,128}$') AS playable,
                       CASE WHEN a.info->'public_city'='true'::jsonb THEN c.canonical_name END AS city
                FROM track_versions v JOIN tracks t ON t.id=v.track_id
                JOIN live_uploads u USING(track_version_id)
                JOIN users author ON author.id=t.owner_id
                LEFT JOIN cities c ON c.id=author.city_id
                LEFT JOIN zrd_extensions.artist_details a ON a.user_id=author.id
                LEFT JOIN zrd_extensions.upload_details d USING(upload_id)
                WHERE v.track_version_id=:id AND t.visible AND v.withdrawn_at IS NULL
                  AND v.approved_at IS NOT NULL AND u.status='approved' AND v.broadcast_allowed
            ""","ai" if station=="ai" else "main")), {"id": row.track_version_id}).mappings().first()
            if details:
                card["details"] = dict(details, **card)
        return dict(active=True, **row._mapping, **card, **mode,
                    marker=f"{row.sequence}-{row.track_version_id}-{row.playback_session_id.hex}")

    @app.get("/radio/first")
    async def stream(request: Request):
        return await relay(request,"main")

    @api.get("/radio/ai/stream")
    async def ai_stream(request: Request):
        return await relay(request,"ai")

    @api.get("/radio/release/stream")
    async def release_stream(request: Request):
        return await relay(request,"release")

    def available(station):
        with engine.connect() as db:
            return station_catalog.ready(db,station)

    async def relay(request,station):
        requested = stream_lease.parse(request)
        uid = await anyio.to_thread.run_sync(checked_listener, request, True)
        if station!="main" and not await anyio.to_thread.run_sync(available,station):
            raise HTTPException(503,"off_air")
        intent = await anyio.to_thread.run_sync(stream_lease.reserve, engine, request, uid, "live:"+station, requested)
        next_membership = time.monotonic() + 12
        client = httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(12, connect=3))
        icy = request.headers.get("icy-metadata") == "1"
        try:
            upstream_urls = {"ai":"http://icecast-ai:8000/main.mp3","release":"http://icecast-release:8000/main.mp3",
                             "main":"http://icecast:8000/main.mp3"}
            upstream = await client.send(client.build_request(
                "GET",upstream_urls[station],
                headers={"Accept-Encoding": "identity", **({"Icy-MetaData": "1"} if icy else {})}
            ), stream=True)
            if (upstream.status_code != 200 or
                    upstream.headers.get("content-type", "").split(";")[0] != "audio/mpeg"):
                raise HTTPException(503, "off_air")
            headers = {"X-Accel-Buffering": "no", "Cache-Control": "private, no-store"}
            interval = upstream.headers.get("icy-metaint")
            if interval is not None:
                if not icy or not interval.isdecimal() or not 1 <= int(interval) <= 1048576:
                    raise HTTPException(503, "off_air")
                headers["icy-metaint"] = interval
            blocks = upstream.aiter_raw()
            lead = b""
            if intent:
                # Do not replace healthy playback after a successful HTTP header
                # alone. Wait for the first available bytes of the new source.
                async for block in blocks:
                    if block:
                        lead = block
                        break
                if not lead:
                    raise HTTPException(503, "off_air")
            if intent and await request.is_disconnected():
                raise HTTPException(409, "stream_replaced")
            lease = await anyio.to_thread.run_sync(stream_lease.activate, engine, intent) if intent else None
        except httpx.HTTPError:
            await client.aclose()
            raise HTTPException(503, "off_air") from None
        except BaseException:
            with anyio.CancelScope(shield=True):
                await client.aclose()
            raise

        async def media():
            if lead:
                yield lead
            async for block in blocks:
                yield block

        async def chunks():
            until, membership = time.monotonic() + 4, next_membership
            report = getattr(app.state, "rollout", None)
            first_chunk = True
            try:
                verify_lease = 0.0
                if lease and lease.wait:
                    await anyio.sleep(lease.wait)
                async for block in media():
                    now = time.monotonic()
                    if now >= until or now >= membership:
                        if station!="main" and not await anyio.to_thread.run_sync(available,station):
                            break
                        refresh = now >= membership
                        if await anyio.to_thread.run_sync(checked_listener, request, refresh) != uid:
                            break
                        if refresh:
                            membership = time.monotonic() + 12
                        until = time.monotonic() + 4
                    if stream_lease.enforced(request) and now >= verify_lease:
                        if not await anyio.to_thread.run_sync(stream_lease.owns, engine, lease):
                            return
                        verify_lease = time.monotonic() + stream_lease.CHECK_SECONDS
                    if report is not None and block and getattr(request.state, "ordinary_listener", False):
                        report["user_audio"] = True
                        report = None
                    if first_chunk and block:
                        if observations is not None:
                            observations.radio(uid, "radio_audio_started")
                        first_chunk = False
                    yield block
            except (httpx.HTTPError, HTTPException):
                return
            finally:
                with anyio.CancelScope(shield=True):
                    await client.aclose()

        return StreamingResponse(chunks(), media_type="audio/mpeg", headers=headers,
                                 background=BackgroundTask(client.aclose))
