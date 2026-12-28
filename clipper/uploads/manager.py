"""Platform adapter registry."""
from __future__ import annotations

from ..i18n import t
from .base import UploadError
from .instagram import InstagramPlatform
from .tiktok import TikTokPlatform
from .youtube import YouTubePlatform


class UploadManager:
    def __init__(self, cfg):
        self.cfg = cfg
        self.platforms = {
            "tiktok": TikTokPlatform(cfg),
            "instagram": InstagramPlatform(cfg),
            "youtube": YouTubePlatform(cfg),
        }

    def get(self, name: str):
        if name not in self.platforms:
            raise UploadError(t("platform.unknown", name=name), code="unknown_platform")
        return self.platforms[name]

    def status(self) -> dict:
        out = {}
        for name, plat in self.platforms.items():
            try:
                out[name] = plat.status()
            except Exception as e:  # never break the UI because of a status probe
                out[name] = {"name": name, "label": name.title(), "configured": False,
                             "username": "", "detail": f"Error: {e}"}
            enabled = bool(self.cfg.get(f"{name}.enabled", True))
            out[name]["enabled"] = enabled
            if not enabled:
                out[name]["configured"] = False
                out[name]["detail"] = t("platform.disabled_config")
        return out

    def upload(self, platform: str, video_path, caption: str, progress=None) -> dict:
        plat = self.get(platform)
        if not self.cfg.get(f"{platform}.enabled", True):
            raise UploadError(t("platform.disabled_config"), code="disabled")
        return plat.upload(video_path, caption, progress=progress)
