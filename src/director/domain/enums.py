from __future__ import annotations

from enum import StrEnum


class AspectRatio(StrEnum):
    LANDSCAPE = "16:9"
    PORTRAIT = "9:16"
    SQUARE = "1:1"
    CLASSIC = "4:3"
    TALL = "3:4"
    ULTRAWIDE = "21:9"


class Platform(StrEnum):
    GENERIC = "generic"
    TIKTOK = "tiktok"
    INSTAGRAM_REELS = "instagram_reels"
    YOUTUBE_SHORTS = "youtube_shorts"
    YOUTUBE = "youtube"
    LINKEDIN = "linkedin"


PLATFORM_DEFAULT_RATIO: dict[Platform, AspectRatio] = {
    Platform.GENERIC: AspectRatio.LANDSCAPE,
    Platform.TIKTOK: AspectRatio.PORTRAIT,
    Platform.INSTAGRAM_REELS: AspectRatio.PORTRAIT,
    Platform.YOUTUBE_SHORTS: AspectRatio.PORTRAIT,
    Platform.YOUTUBE: AspectRatio.LANDSCAPE,
    Platform.LINKEDIN: AspectRatio.LANDSCAPE,
}


class AssetKind(StrEnum):
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"


class AssetRole(StrEnum):
    PRODUCT = "product"
    CHARACTER = "character"
    LOCATION = "location"
    STYLE = "style"
    LOGO = "logo"
    FIRST_FRAME = "first_frame"
    LAST_FRAME = "last_frame"
    REFERENCE = "reference"


class AssetUsage(StrEnum):
    """How an asset is used inside one specific shot."""

    FIRST_FRAME = "first_frame"
    LAST_FRAME = "last_frame"
    REFERENCE = "reference"


class GenerationMode(StrEnum):
    TEXT_TO_VIDEO = "text_to_video"
    IMAGE_TO_VIDEO = "image_to_video"
    FIRST_LAST_FRAME = "first_last_frame"
    REFERENCE_TO_VIDEO = "reference_to_video"
