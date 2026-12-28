"""Standard HA JPEG/MJPEG camera backed by the monitor's WebRTC connection."""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

import av
from homeassistant.components.camera import Camera
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import ComelitAuthError, ComelitError, Endpoint
from .const import DOMAIN, SNAPSHOT_TIMEOUT
from .entity import ComelitEntity

if TYPE_CHECKING:
    from . import ComelitConfigEntry

PARALLEL_UPDATES = 0
LAST_VISITOR_LIVE_INTERVAL = 10.0
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComelitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        ComelitCamera(entry, endpoint)
        for endpoint in entry.runtime_data.endpoints
        if endpoint.camera
    )


class ComelitCamera(ComelitEntity, Camera):
    _attr_name = None
    _attr_brand = "Comelit"
    _attr_model = "ViP WebRTC"
    _attr_frame_interval = 0.25

    def __init__(self, entry: ComelitConfigEntry, endpoint: Endpoint) -> None:
        Camera.__init__(self)
        ComelitEntity.__init__(self, entry, endpoint)
        self._attr_unique_id = f"{entry.unique_id}_{endpoint.id}_camera"
        self._attr_entity_registry_enabled_default = "CAMERA" in endpoint.categories
        self.video = entry.runtime_data.videos[endpoint.id]
        self._attr_is_recording = False
        self._image_failed = False
        self._last_notified_image: bytes | None = None
        self._last_notified_at = 0.0

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        try:
            image = await self.video.image()
        except ComelitAuthError as err:
            self.start_reauth()
            self._report_image_failure(err)
            return None
        except (ComelitError, TimeoutError) as err:
            self._report_image_failure(err)
            return None
        if self._image_failed:
            _LOGGER.info("Comelit camera %s video recovered", self.endpoint.name)
            self._image_failed = False
        now = time.monotonic()
        if (
            image
            and image is not self._last_notified_image
            and (
                self._last_notified_at == 0.0
                or now - self._last_notified_at >= LAST_VISITOR_LIVE_INTERVAL
            )
        ):
            self._last_notified_image = image
            self._last_notified_at = now
            self.entry.runtime_data.notify_snapshot(self.endpoint.id, image)
        return image

    def _report_image_failure(self, error: Exception) -> None:
        # HA's MJPEG callback expects None when no image is available. Raising
        # here aborts an already prepared HTTP response with an aiohttp traceback.
        if not self._image_failed:
            _LOGGER.warning(
                "Comelit camera %s temporarily unavailable: %s",
                self.endpoint.name,
                str(error) or "Video request timed out",
            )
            self._image_failed = True
        else:
            _LOGGER.debug("Comelit camera %s: %s", self.endpoint.name, error)

    async def _destination(self, filename: str, suffixes: tuple[str, ...]) -> Path:
        if not Path(filename).is_absolute():
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="relative_path",
            )
        destination = await self.hass.async_add_executor_job(Path(filename).resolve)
        if destination.suffix.lower() not in suffixes:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_extension",
                translation_placeholders={"suffixes": " / ".join(suffixes)},
            )
        if not await self.hass.async_add_executor_job(
            self.hass.config.is_allowed_path, str(destination)
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="path_not_allowed",
            )
        return destination

    async def async_snapshot(self, filename: str) -> None:
        """Save a JPEG, waiting for a cold video start (HA's own snapshot gives up
        after 10 seconds, often before the monitor's first frame)."""
        destination = await self._destination(filename, (".jpg", ".jpeg"))
        try:
            async with asyncio.timeout(SNAPSHOT_TIMEOUT):
                image = await self.video.image()
        except ComelitAuthError as err:
            self.start_reauth()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        except (ComelitError, TimeoutError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="snapshot_failed",
                translation_placeholders={
                    "error": str(err) or "video did not start in time"
                },
            ) from err

        self.entry.runtime_data.notify_snapshot(self.endpoint.id, image)

        def write() -> None:
            destination.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(
                prefix=".comelit-", suffix=".jpg", dir=destination.parent
            )
            pending = Path(name)
            try:
                try:
                    handle = os.fdopen(fd, "wb")
                except OSError:
                    os.close(fd)
                    raise
                with handle:
                    handle.write(image)
                os.replace(pending, destination)
            finally:
                pending.unlink(missing_ok=True)

        try:
            await self.hass.async_add_executor_job(write)
        except OSError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="snapshot_write_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def async_record(self, filename: str, duration: int = 20) -> None:
        destination = await self._destination(filename, (".mp4",))
        if self._attr_is_recording:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="recording_in_progress",
            )
        self._attr_is_recording = True
        self.async_write_ha_state()
        try:
            await self.video.record(destination, duration)
        except ComelitAuthError as err:
            self.start_reauth()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        except (ComelitError, OSError, TimeoutError, ValueError, av.FFmpegError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="recording_failed",
            ) from err
        finally:
            self._attr_is_recording = False
            self.async_write_ha_state()
