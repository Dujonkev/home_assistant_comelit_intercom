"""On-demand WebRTC video, JPEG previews and atomic MP4 recording."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import tempfile
import time
import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from fractions import Fraction
from io import BytesIO
from pathlib import Path

import av
from aiortc import (
    RTCConfiguration,
    RTCIceServer,
    RTCPeerConnection,
    RTCSessionDescription,
)
from aiortc.mediastreams import MediaStreamError

from .api import ComelitClient, ComelitError
from .const import (
    FRAME_TIMEOUT,
    ICE_SERVERS,
    IDLE_TIMEOUT,
    LAST_IMAGE_MAX_AGE,
    RETRY_DELAY,
    STARTUP_TIMEOUT,
    THUMBNAIL_WAIT,
)

_LOGGER = logging.getLogger(__name__)

# The monitor ends each video session by itself after a while. That is a normal
# end, not an outage: reconnect at once instead of cooling down.
STREAM_ENDED = "Video frames stopped arriving"
CONNECTION_CLOSED = "Video connection closed"


def _loop_time() -> float:
    try:
        return asyncio.get_running_loop().time()
    except RuntimeError:
        return time.monotonic()


def _ended_normally(session, message: str | None) -> bool:
    sequence = getattr(session, "sequence", 0)
    return (
        isinstance(sequence, int)
        and sequence > 0
        and message in (STREAM_ENDED, CONNECTION_CLOSED)
    )


def compatible_offer(sdp: str) -> str:
    """Preserve the real certificate's SHA-256 fingerprint and all other SDP."""
    return (
        "\r\n".join(
            line
            for line in sdp.splitlines()
            if not line.startswith("a=fingerprint:")
            or line.startswith("a=fingerprint:sha-256 ")
        )
        + "\r\n"
    )


def _jpeg(frame: av.VideoFrame) -> bytes:
    output = BytesIO()
    frame.to_image().save(output, format="JPEG", quality=85)
    return output.getvalue()


def _copy_video_frame(frame: av.VideoFrame, width: int, height: int) -> av.VideoFrame:
    """Reformat/copy to yuv420p at target size without mutating shared input."""
    copy = frame.reformat(width=width, height=height, format="yuv420p")
    if copy is not frame:
        return copy
    # PyAV returns self when width, height, and pixel format already match.
    cloned = av.VideoFrame(width=width, height=height, format="yuv420p")
    if all(
        dst.line_size == src.line_size and dst.buffer_size == src.buffer_size
        for dst, src in zip(cloned.planes, frame.planes, strict=True)
    ):
        for dst, src in zip(cloned.planes, frame.planes, strict=True):
            dst.update(src)
        return cloned
    return av.VideoFrame.from_ndarray(
        frame.to_ndarray(format="yuv420p"), format="yuv420p"
    )


class VideoSession:
    """One monitor connection. A track event alone does not imply usable video."""

    def __init__(self, client: ComelitClient, endpoint_id: str, resolution: str):
        self.client = client
        self.endpoint_id = endpoint_id
        self.resolution = resolution
        self.pc = RTCPeerConnection(
            RTCConfiguration(
                iceServers=[RTCIceServer(urls=[url]) for url in ICE_SERVERS]
            )
        )
        self.frame: av.VideoFrame | None = None
        self.sequence = 0
        self.changed = asyncio.Event()
        self.failure: str | None = None
        self.closed = False
        self.on_state_change: Callable[[], None] | None = None
        self.has_audio = False
        self.audio_sample_rate = 48000
        self.audio_channels = 1
        self._audio_queues: set[asyncio.Queue[av.AudioFrame]] = set()
        self._readers: set[asyncio.Task] = set()
        self._jpeg_lock = asyncio.Lock()
        self._jpeg: bytes | None = None
        self._jpeg_sequence = 0
        self._jpeg_at = 0.0
        self._channels = {}

    def _emit_state_change(self) -> None:
        callback = self.on_state_change
        if callback is not None:
            try:
                callback()
            except Exception:
                _LOGGER.debug("Video session state listener failed", exc_info=True)

    def subscribe_audio(self) -> asyncio.Queue[av.AudioFrame]:
        queue: asyncio.Queue[av.AudioFrame] = asyncio.Queue(maxsize=200)
        self._audio_queues.add(queue)
        return queue

    def unsubscribe_audio(self, queue: asyncio.Queue[av.AudioFrame]) -> None:
        self._audio_queues.discard(queue)

    def _timeout_message(self, message: str) -> str:
        """Report transport progress without SDP, addresses or credentials."""
        channels = (
            ", ".join(
                f"{name}={channel.readyState}"
                for name, channel in self._channels.items()
            )
            or "not created"
        )
        return (
            f"{message} (connection={self.pc.connectionState}, "
            f"ICE={self.pc.iceConnectionState}, channels: {channels}, "
            f"video frames={self.sequence})"
        )

    async def start(self) -> None:
        @self.pc.on("track")
        def on_track(track):
            task = asyncio.create_task(self._read(track))
            self._readers.add(task)
            task.add_done_callback(self._readers.discard)

        @self.pc.on("connectionstatechange")
        def on_state():
            if self.pc.connectionState in ("failed", "closed"):
                self.failure = CONNECTION_CLOSED
                self.changed.set()
                self._emit_state_change()

        for label in ("libcomelit-channel", "iu-channel"):
            channel = self.pc.createDataChannel(label, ordered=True)
            self._channels[label] = channel
            if label == "libcomelit-channel":

                @channel.on("open")
                def on_open(channel=channel):
                    if self.closed:
                        return
                    try:
                        channel.send(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "method": "set-video-resolution",
                                    "params": {"resolution": self.resolution},
                                    "id": 1,
                                }
                            )
                        )
                    except Exception:
                        _LOGGER.debug(
                            "Failed to send video resolution command", exc_info=True
                        )
                        self.failure = "Failed to send video start command"
                        self.changed.set()
                        self._emit_state_change()

                @channel.on("message")
                def on_message(message):
                    try:
                        response = json.loads(message)
                        if response.get("id") == 1 and (
                            response.get("error")
                            or (
                                isinstance(response.get("result"), dict)
                                and response["result"].get("rescode", 0) != 0
                            )
                        ):
                            self.failure = "Monitor rejected the video start command"
                            self.changed.set()
                            self._emit_state_change()
                    except (ValueError, TypeError, AttributeError):
                        pass

        self.pc.addTransceiver("video", direction="recvonly")
        self.pc.addTransceiver("audio", direction="recvonly")
        try:
            async with asyncio.timeout(STARTUP_TIMEOUT):
                await self.pc.setLocalDescription(await self.pc.createOffer())
                answer = await self.client.offer(
                    self.endpoint_id,
                    str(uuid.uuid4()),
                    compatible_offer(self.pc.localDescription.sdp),
                )
                await self.pc.setRemoteDescription(
                    RTCSessionDescription(sdp=answer, type="answer")
                )
                await self.next_frame(0, timeout=30)
        except TimeoutError:
            message = self._timeout_message("Video startup timed out")
            await self.close()
            raise ComelitError(message) from None
        except BaseException:
            await self.close()
            raise

    async def _read(self, track) -> None:
        try:
            while True:
                frame = await track.recv()
                if track.kind == "video":
                    self.frame = frame
                    self.sequence += 1
                    self.changed.set()
                    if self.sequence == 1:
                        self._emit_state_change()
                elif track.kind == "audio":
                    self.has_audio = True
                    if getattr(frame, "sample_rate", None):
                        self.audio_sample_rate = int(frame.sample_rate)
                    layout = getattr(frame, "layout", None)
                    if getattr(layout, "nb_channels", None):
                        self.audio_channels = int(layout.nb_channels)
                    for queue in tuple(self._audio_queues):
                        if queue.full():
                            try:
                                queue.get_nowait()
                            except asyncio.QueueEmpty:
                                pass
                        try:
                            queue.put_nowait(frame)
                        except asyncio.QueueFull:
                            pass
        except asyncio.CancelledError:
            raise
        except (MediaStreamError, RuntimeError, ValueError):
            if track.kind == "video":
                self.failure = STREAM_ENDED
                self.changed.set()
                self._emit_state_change()

    async def next_frame(self, after: int, timeout: float = FRAME_TIMEOUT):
        try:
            async with asyncio.timeout(timeout):
                while True:
                    if self.failure or self.closed:
                        raise ComelitError(self.failure or "Video session closed")
                    if self.sequence > after and self.frame is not None:
                        return self.sequence, self.frame
                    self.changed.clear()
                    await self.changed.wait()
        except TimeoutError:
            raise ComelitError(
                self._timeout_message("No video frames arrived before the timeout")
            ) from None

    async def image(self) -> bytes:
        async with self._jpeg_lock:
            now = asyncio.get_running_loop().time()
            if (
                self._jpeg is not None
                and now - self._jpeg_at < 0.25
                and not self.failure
            ):
                return self._jpeg
            # Encode frame #1 immediately on cold start or any newer arrived
            # frame; otherwise wait for a fresh frame instead of serving stale video.
            after = min(self.sequence, self._jpeg_sequence)
            sequence, frame = await self.next_frame(after)
            self._jpeg = await asyncio.to_thread(_jpeg, frame)
            self._jpeg_sequence = sequence
            self._jpeg_at = asyncio.get_running_loop().time()
            return self._jpeg

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._audio_queues.clear()
        self.changed.set()
        self._emit_state_change()
        tasks = list(self._readers)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.pc.close()


class _Recording:
    """All methods run sequentially in the executor, including disk I/O and codecs."""

    def __init__(
        self,
        destination: Path,
        *,
        with_audio: bool = False,
        audio_sample_rate: int = 48000,
        audio_channels: int = 1,
    ):
        self.destination = destination
        self.with_audio = with_audio
        self.audio_sample_rate = audio_sample_rate
        self.audio_channels = audio_channels
        self.pending: Path | None = None
        self.container = None
        self.stream = None
        self.audio_stream = None
        self.audio_resampler = None
        self.audio_pts = 0
        self.first_time = None
        self.last_pts = -1
        self._muxed = False

    def open(self) -> None:
        fd, name = tempfile.mkstemp(
            prefix=".comelit-", suffix=".mp4", dir=self.destination.parent
        )
        os.close(fd)
        self.pending = Path(name)

    def _init_audio_stream(self, sample_rate: int, channels: int) -> None:
        if self.container is None or self.audio_stream is not None or self._muxed:
            return
        layout = "mono" if channels <= 1 else "stereo"
        rate = sample_rate or 48000
        self.audio_stream = self.container.add_stream("aac", rate=rate)
        self.audio_stream.codec_context.layout = layout
        self.audio_resampler = av.AudioResampler(
            format="fltp", layout=layout, rate=rate
        )

    def write(
        self,
        frame: av.VideoFrame,
        audio_frames: list[av.AudioFrame] | None = None,
    ) -> None:
        if self.container is None:
            self.container = av.open(str(self.pending), mode="w", format="mp4")
            self.stream = self.container.add_stream("libx264", rate=25)
            self.stream.width, self.stream.height = frame.width, frame.height
            self.stream.pix_fmt = "yuv420p"
            # Retain RTP timing rather than rounding to the nominal 25 fps rate.
            # Otherwise 30 fps input can produce duplicate DTS values in MP4.
            self.stream.time_base = Fraction(1, 90000)
            self.stream.codec_context.time_base = Fraction(1, 90000)
            self.stream.options = {"preset": "ultrafast", "crf": "23"}
            if self.with_audio or audio_frames:
                rate = self.audio_sample_rate
                channels = self.audio_channels
                if audio_frames:
                    first_audio = audio_frames[0]
                    if getattr(first_audio, "sample_rate", None):
                        rate = int(first_audio.sample_rate)
                    layout = getattr(first_audio, "layout", None)
                    if getattr(layout, "nb_channels", None):
                        channels = int(layout.nb_channels)
                try:
                    self._init_audio_stream(rate, channels)
                except (av.FFmpegError, ValueError, RuntimeError):
                    _LOGGER.debug(
                        "Audio stream initialization failed; recording video only",
                        exc_info=True,
                    )
                    self.audio_stream = None
                    self.audio_resampler = None
        copy = _copy_video_frame(frame, self.stream.width, self.stream.height)
        stamp = (
            float(frame.time)
            if frame.time is not None
            else self.last_pts / 90000 + 0.04
        )
        if self.first_time is None:
            self.first_time = stamp
        copy.pts = max(self.last_pts + 1, round((stamp - self.first_time) * 90000))
        copy.time_base = Fraction(1, 90000)
        self.last_pts = copy.pts
        for packet in self.stream.encode(copy):
            self.container.mux(packet)
            self._muxed = True
        if audio_frames:
            for audio_frame in audio_frames:
                self.write_audio(audio_frame)

    def write_audio(self, frame: av.AudioFrame) -> None:
        if self.container is None or self.audio_stream is None:
            return
        if self.audio_resampler is None:
            return
        try:
            for resampled in self.audio_resampler.resample(frame):
                resampled.pts = self.audio_pts
                resampled.time_base = Fraction(1, self.audio_stream.rate)
                self.audio_pts += resampled.samples
                for packet in self.audio_stream.encode(resampled):
                    self.container.mux(packet)
                    self._muxed = True
        except (av.FFmpegError, ValueError, RuntimeError):
            _LOGGER.debug("Skipping audio frame during recording", exc_info=True)

    def finish(self) -> None:
        if self.container is None:
            raise ComelitError("Recording contains no video")
        for packet in self.stream.encode(None):
            self.container.mux(packet)
            self._muxed = True
        if self.audio_stream is not None:
            try:
                if self.audio_resampler is not None:
                    for resampled in self.audio_resampler.resample(None):
                        resampled.pts = self.audio_pts
                        resampled.time_base = Fraction(1, self.audio_stream.rate)
                        self.audio_pts += resampled.samples
                        for packet in self.audio_stream.encode(resampled):
                            self.container.mux(packet)
                            self._muxed = True
                for packet in self.audio_stream.encode(None):
                    self.container.mux(packet)
                    self._muxed = True
            except (av.FFmpegError, ValueError, RuntimeError):
                _LOGGER.debug("Skipping audio flush error", exc_info=True)
        self.container.close()
        self.container = None
        with av.open(str(self.pending)) as check:
            if not check.streams.video or next(check.decode(video=0), None) is None:
                raise ComelitError("Recording contains no decodable video")
        os.replace(self.pending, self.destination)

    def cleanup(self) -> None:
        try:
            if self.container is not None:
                self.container.close()
        finally:
            if self.pending:
                self.pending.unlink(missing_ok=True)


def _drain_audio(queue: asyncio.Queue[av.AudioFrame] | None) -> list[av.AudioFrame]:
    if queue is None:
        return []
    frames: list[av.AudioFrame] = []
    while True:
        try:
            frames.append(queue.get_nowait())
        except asyncio.QueueEmpty:
            break
    return frames


async def _io(function, *args):
    """Let in-flight disk/codec work finish before cancellation cleanup touches it."""
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


class VideoManager:
    """Share a connection per endpoint and close it after the last consumer."""

    def __init__(self, client: ComelitClient, endpoint_id: str, resolution: str):
        self.client, self.endpoint_id, self.resolution = client, endpoint_id, resolution
        self._session: VideoSession | None = None
        self._start_lock = asyncio.Lock()
        self._users = 0
        self._idle: asyncio.Task | None = None
        self._closed = False
        self._record_lock = asyncio.Lock()
        self._consumers: set[asyncio.Task] = set()
        self._image_task: asyncio.Task | None = None
        self._retry_after = 0.0
        self._retry_error: tuple[type[ComelitError], str] | None = None
        self._cooldown_timer: asyncio.TimerHandle | None = None
        self._last_image: bytes | None = None
        self._last_image_at = 0.0
        self._last_image_iso: str | None = None
        self._last_size: str | None = None
        self.last_error: str | None = None
        self._status_listeners: set[Callable[[], None]] = set()

    def add_status_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Register a push callback invoked when connection/status changes."""
        self._status_listeners.add(listener)

        def remove() -> None:
            self._status_listeners.discard(listener)

        return remove

    def _notify_status(self) -> None:
        for listener in tuple(self._status_listeners):
            try:
                listener()
            except Exception:
                _LOGGER.debug("Video status listener failed", exc_info=True)

    def _cancel_cooldown_timer(self) -> None:
        if self._cooldown_timer is not None:
            self._cooldown_timer.cancel()
            self._cooldown_timer = None

    def _defer_retry(self, error: ComelitError) -> None:
        self._cancel_cooldown_timer()
        now = _loop_time()
        self._retry_after = now + RETRY_DELAY
        self._retry_error = (type(error), str(error))
        self.last_error = str(error) or None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None and not self._closed:
            self._cooldown_timer = loop.call_later(RETRY_DELAY, self._on_cooldown_done)
        self._notify_status()

    def _on_cooldown_done(self) -> None:
        self._cooldown_timer = None
        self._notify_status()

    @property
    def connected(self) -> bool:
        """True while a monitor connection is open and delivering video."""
        session = self._session
        return bool(
            session is not None
            and not session.closed
            and not session.failure
            and getattr(session, "sequence", 0) > 0
        )

    def status(self) -> dict:
        """Snapshot for entities and diagnostics. Never contains SDP or tokens."""
        now = _loop_time()
        session = self._session
        return {
            "connected": self.connected,
            "cooling_down": self._retry_error is not None and now < self._retry_after,
            "resolution_requested": self.resolution,
            "resolution_received": self._last_size,
            "last_image_at": self._last_image_iso,
            "frames_in_session": getattr(session, "sequence", 0) if session else 0,
            "last_error": self.last_error,
        }

    @asynccontextmanager
    async def acquire(self):
        task = asyncio.current_task()
        if task is not None:
            self._consumers.add(task)
        acquired = False
        session = None
        try:
            async with self._start_lock:
                if self._closed:
                    raise ComelitError("Video manager is shutting down")
                if self._idle:
                    self._idle.cancel()
                    self._idle = None
                if self._session and (self._session.failure or self._session.closed):
                    old_session, self._session = self._session, None
                    if not _ended_normally(old_session, old_session.failure):
                        self._defer_retry(
                            ComelitError(old_session.failure or "Video session closed")
                        )
                    else:
                        self._notify_status()
                    await old_session.close()
                if self._session is None:
                    if (
                        self._retry_error is not None
                        and _loop_time() < self._retry_after
                    ):
                        error_type, message = self._retry_error
                        raise error_type(f"Camera reconnect is cooling down: {message}")
                    new_session = VideoSession(
                        self.client, self.endpoint_id, self.resolution
                    )
                    new_session.on_state_change = self._notify_status
                    try:
                        await new_session.start()
                    except ComelitError as err:
                        self._defer_retry(err)
                        raise
                    if self._closed:
                        await new_session.close()
                        raise ComelitError("Video manager is shutting down")
                    self._session = new_session
                    self._retry_error = None
                    self._cancel_cooldown_timer()
                    self._notify_status()
                self._users += 1
                acquired = True
                session = self._session
            yield session
        except ComelitError as err:
            # A stalled stream must not be reused by the next preview or recording.
            if acquired and self._session is session:
                self._session = None
                if not _ended_normally(session, str(err)):
                    self._defer_retry(err)
                else:
                    self._notify_status()
                await session.close()
            raise
        finally:
            if task is not None:
                self._consumers.discard(task)
            if acquired:
                # Synchronous release: never awaits a lock, so cancellation cannot
                # leak _users and release is never blocked behind session.start().
                self._users -= 1
                if (
                    not self._users
                    and not self._closed
                    and self._session is not None
                    and (self._idle is None or self._idle.done())
                ):
                    self._idle = asyncio.create_task(self._close_idle())

    async def _close_idle(self):
        await asyncio.sleep(IDLE_TIMEOUT)
        if self._users or self._session is None:
            self._idle = None
            return
        session, self._session = self._session, None
        # Do not allow acquire() to cancel an in-progress close.
        self._idle = None
        self._notify_status()
        await session.close()

    async def image(self) -> bytes:
        # HA can abandon a thumbnail after 10 seconds. Let the bounded startup
        # finish so its next request can use the same connection.
        if self._image_task is None or self._image_task.done():
            self._image_task = asyncio.create_task(self._image())
            self._image_task.add_done_callback(self._consume_image_error)
        task = self._image_task
        # wait() leaves the shared task running when a thumbnail is cancelled.
        # Unlike shield() on Python 3.14, it does not log a later background
        # failure as an unhandled exception after that cancellation.
        recent = self._recent_image()
        if recent is not None:
            # A cold WebRTC start often takes longer than HA's 10 s thumbnail
            # limit: show the last good picture instead of an error meanwhile.
            await asyncio.wait({task}, timeout=THUMBNAIL_WAIT)
            if not task.done():
                return recent
        else:
            await asyncio.wait({task})
        return task.result()

    def _recent_image(self) -> bytes | None:
        if self._last_image is None:
            return None
        age = _loop_time() - self._last_image_at
        return self._last_image if age <= LAST_IMAGE_MAX_AGE else None

    @staticmethod
    def _consume_image_error(task):
        if not task.cancelled():
            task.exception()

    async def _image(self) -> bytes:
        for attempt in range(2):
            try:
                async with self.acquire() as session:
                    image = await session.image()
                    frame = getattr(session, "frame", None)
                    if frame is not None:
                        self._last_size = f"{frame.width}x{frame.height}"
                break
            except ComelitError as err:
                # A session the monitor just ended: open a fresh one once.
                if attempt or str(err) not in (STREAM_ENDED, CONNECTION_CLOSED):
                    raise
        self._last_image = image
        self._last_image_at = _loop_time()
        self._last_image_iso = datetime.now(UTC).isoformat()
        self._notify_status()
        return image

    async def record(self, destination: Path, duration: int) -> None:
        if self._record_lock.locked():
            raise ComelitError("A recording is already running for this camera")
        async with self._record_lock:
            for attempt in range(2):
                written = False
                try:
                    async with self.acquire() as session:
                        subscribe = getattr(session, "subscribe_audio", None)
                        unsubscribe = getattr(session, "unsubscribe_audio", None)
                        audio_queue = (
                            subscribe()
                            if callable(subscribe)
                            and not inspect.iscoroutinefunction(subscribe)
                            else None
                        )
                        try:
                            sequence, frame = await session.next_frame(0)
                            initial_audio = _drain_audio(audio_queue)
                            session_has_audio = getattr(session, "has_audio", False)
                            has_audio = bool(
                                (
                                    isinstance(session_has_audio, bool)
                                    and session_has_audio
                                )
                                or initial_audio
                            )
                            raw_rate = getattr(session, "audio_sample_rate", 48000)
                            raw_channels = getattr(session, "audio_channels", 1)
                            writer = _Recording(
                                destination,
                                with_audio=has_audio,
                                audio_sample_rate=(
                                    raw_rate if isinstance(raw_rate, int) else 48000
                                ),
                                audio_channels=(
                                    raw_channels if isinstance(raw_channels, int) else 1
                                ),
                            )
                            try:
                                await _io(writer.open)
                                deadline = asyncio.get_running_loop().time() + duration
                                await _io(writer.write, frame, initial_audio)
                                written = True
                                while asyncio.get_running_loop().time() < deadline:
                                    sequence, frame = await session.next_frame(sequence)
                                    await _io(
                                        writer.write, frame, _drain_audio(audio_queue)
                                    )
                                await _io(writer.finish)
                            finally:
                                await _io(writer.cleanup)
                        finally:
                            if (
                                audio_queue is not None
                                and callable(unsubscribe)
                                and not inspect.iscoroutinefunction(unsubscribe)
                            ):
                                unsubscribe(audio_queue)
                    return
                except ComelitError as err:
                    # Retry once only if the monitor ended the session before
                    # any frame of this recording was written.
                    if (
                        attempt
                        or written
                        or str(err) not in (STREAM_ENDED, CONNECTION_CLOSED)
                    ):
                        raise

    async def close(self) -> None:
        self._closed = True
        self._cancel_cooldown_timer()
        if self._image_task and not self._image_task.done():
            self._image_task.cancel()
            await asyncio.gather(self._image_task, return_exceptions=True)
        if self._idle:
            self._idle.cancel()
            await asyncio.gather(self._idle, return_exceptions=True)
            self._idle = None
        tasks = [task for task in self._consumers if task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._session is not None:
            session, self._session = self._session, None
            await session.close()
        self._notify_status()
