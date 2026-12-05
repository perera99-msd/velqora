"""Sub-150ms deterministic General Chat Intent Redirection Classifier (Zone 3).

Zero external network calls. Evaluates user prompt + attachment metadata in < 5ms
to detect explicit specialist studio intents (Image, Video, Data/Excel, Voice STT/TTS)
and checks whether the user has an active key supporting the target capabilities.
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from .registry import ProviderMetadata
from .router import UserActiveKey, resolve_agent_mode

IntentKind = Literal["image_gen", "video_gen", "data_analysis", "audio_stt", "audio_tts"]

_DATA_EXTENSIONS = (".csv", ".xlsx", ".xls", ".tsv", ".parquet")
_AUDIO_EXTENSIONS = (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".webm")

_IMAGE_GEN_RE = re.compile(
    r"\b("
    r"(?:generate|create|draw|render|design|paint|make|illustrate)\s+"
    r"(?:an?\s+|me\s+an?\s+|some\s+)?(?:\w+\s+){0,3}"
    r"(?:image|picture|photo|illustration|artwork|logo|poster|icon|wallpaper|diagram|thumbnail)"
    r"|text[-\s]to[-\s]image"
    r"|flux\s+image"
    r")\b",
    re.IGNORECASE,
)

_VIDEO_GEN_RE = re.compile(
    r"\b("
    r"(?:generate|create|render|make|animate|produce)\s+"
    r"(?:an?\s+|me\s+an?\s+|some\s+)?(?:\w+\s+){0,3}"
    r"(?:video|clip|animation|reel|short\s+film|motion\s+graphic)"
    r"|text[-\s]to[-\s]video"
    r"|image[-\s]to[-\s]video"
    r")\b",
    re.IGNORECASE,
)

_DATA_ANALYSIS_RE = re.compile(
    r"\b("
    r"(?:analyze|analyse|parse|plot|chart|graph|summarize|clean|pivot|aggregate|correlate)\s+"
    r"(?:this|the|my)?\s*(?:\w+\s+){0,2}"
    r"(?:csv|excel|xlsx|spreadsheet|dataset|dataframe|table|workbook|sales\s+data)"
    r"|pandas\s+dataframe"
    r"|excel\s+(?:formula|sheet|workbook|pivot)"
    r"|\.csv\b|\.xlsx\b"
    r")\b",
    re.IGNORECASE,
)

_AUDIO_STT_RE = re.compile(
    r"\b("
    r"(?:transcribe|transcription|speech[-\s]to[-\s]text|audio[-\s]to[-\s]text|dictate|subtitle)"
    r"|convert\s+(?:this\s+|the\s+|my\s+)?(?:audio|voice|recording|podcast|mp3|wav)\s+to\s+text"
    r")\b",
    re.IGNORECASE,
)

_AUDIO_TTS_RE = re.compile(
    r"\b("
    r"(?:text[-\s]to[-\s]speech|read\s+(?:this\s+)?aloud|speak\s+(?:this|aloud))"
    r"|(?:generate|create|synthesize|produce)\s+(?:an?\s+|me\s+an?\s+)?(?:\w+\s+){0,2}"
    r"(?:voiceover|voice[-\s]over|narration|spoken\s+audio|tts\s+audio|speech\s+clip)"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AttachmentHint:
    """Non-sensitive attachment metadata passed alongside a chat request."""

    filename: str
    content_type: str | None = None


@dataclass(frozen=True)
class _StudioTarget:
    intent: IntentKind
    target_agent: str
    target_studio_label: str
    cta_route: str
    required_capabilities: tuple[str, ...]


_STUDIO_TARGETS: dict[IntentKind, _StudioTarget] = {
    "image_gen": _StudioTarget(
        intent="image_gen",
        target_agent="image_studio",
        target_studio_label="Image Studio",
        cta_route="/workspace?agent=image_studio",
        required_capabilities=("image_gen",),
    ),
    "video_gen": _StudioTarget(
        intent="video_gen",
        target_agent="video_studio",
        target_studio_label="Video Studio",
        cta_route="/workspace?agent=video_studio",
        required_capabilities=("video_gen",),
    ),
    "data_analysis": _StudioTarget(
        intent="data_analysis",
        target_agent="data_analyst",
        target_studio_label="Data & Excel Analyst",
        cta_route="/workspace?agent=data_analyst",
        required_capabilities=("text", "coding"),
    ),
    "audio_stt": _StudioTarget(
        intent="audio_stt",
        target_agent="voice_studio",
        target_studio_label="Voice & Audio Studio",
        cta_route="/workspace?agent=voice_studio",
        required_capabilities=("stt",),
    ),
    "audio_tts": _StudioTarget(
        intent="audio_tts",
        target_agent="voice_studio",
        target_studio_label="Voice & Audio Studio",
        cta_route="/workspace?agent=voice_studio",
        required_capabilities=("tts",),
    ),
}


@dataclass(frozen=True)
class IntentDelegationResult:
    """Structured delegation card metadata emitted in velqora.meta & persisted metadata_json."""

    intent: IntentKind
    target_agent: str
    target_studio_label: str
    has_compatible_key: bool
    cta_route: str | None
    cta_label: str | None
    recommended_providers: tuple[str, ...]
    onboarding_route: str | None
    latency_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "target_agent": self.target_agent,
            "target_studio_label": self.target_studio_label,
            "has_compatible_key": self.has_compatible_key,
            "cta_route": self.cta_route,
            "cta_label": self.cta_label,
            "recommended_providers": list(self.recommended_providers),
            "onboarding_route": self.onboarding_route,
            "latency_ms": self.latency_ms,
        }


class IntentClassifier:
    """Fast, deterministic (<150ms, zero-network) General Chat intent redirection classifier."""

    def __init__(self, catalog: dict[str, ProviderMetadata]) -> None:
        self._catalog = catalog

    @staticmethod
    def _detect_intent(
        prompt: str,
        attachments: Sequence[AttachmentHint],
    ) -> IntentKind | None:
        # 1. Explicit attachment-driven routing takes highest priority
        for att in attachments:
            fname = att.filename.strip().lower()
            ctype = (att.content_type or "").strip().lower()
            if fname.endswith(_DATA_EXTENSIONS) or ctype in {
                "text/csv",
                "application/vnd.ms-excel",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            }:
                return "data_analysis"
            if fname.endswith(_AUDIO_EXTENSIONS) or ctype.startswith("audio/"):
                return "audio_stt"

        text = prompt.strip()
        if not text:
            return None

        # 2. Deterministic keyword/pattern classification (ordered by specificity)
        if _VIDEO_GEN_RE.search(text):
            return "video_gen"
        if _IMAGE_GEN_RE.search(text):
            return "image_gen"
        if _AUDIO_STT_RE.search(text):
            return "audio_stt"
        if _AUDIO_TTS_RE.search(text):
            return "audio_tts"
        if _DATA_ANALYSIS_RE.search(text):
            return "data_analysis"
        return None

    def _provider_supports(
        self,
        meta: ProviderMetadata,
        required_caps: tuple[str, ...],
    ) -> bool:
        req = set(required_caps)
        for mod in meta.models:
            if not bool(mod.get("default_enabled", True)):
                continue
            if req.issubset(set(mod.get("capabilities", []))):
                return True
        return False

    def _has_compatible_active_key(
        self,
        user_keys: Sequence[UserActiveKey],
        required_caps: tuple[str, ...],
    ) -> bool:
        for key in user_keys:
            if key.status != "active":
                continue
            meta = self._catalog.get(key.provider_id)
            if meta is not None and self._provider_supports(meta, required_caps):
                return True
        return False

    def _recommended_providers(self, required_caps: tuple[str, ...]) -> tuple[str, ...]:
        tier_rank = {"tier_1": 0, "tier_2": 1, "tier_3": 2, "overflow": 3, "tier_4": 4}
        candidates: list[tuple[int, str]] = []
        for pid, meta in self._catalog.items():
            if meta.paid_only:
                continue
            if self._provider_supports(meta, required_caps):
                candidates.append((tier_rank.get(meta.tier, 9), pid))
        candidates.sort(key=lambda item: (item[0], item[1]))
        return tuple(pid for _, pid in candidates[:4])

    def classify(
        self,
        *,
        agent_mode: str,
        prompt: str,
        user_keys: Sequence[UserActiveKey],
        attachments: Sequence[AttachmentHint] = (),
    ) -> IntentDelegationResult | None:
        """Classify a General Chat prompt and return delegation metadata or None."""
        t0 = time.perf_counter()
        if resolve_agent_mode(agent_mode).mode != "general":
            return None

        intent = self._detect_intent(prompt, attachments)
        if intent is None:
            return None

        target = _STUDIO_TARGETS[intent]
        has_key = self._has_compatible_active_key(user_keys, target.required_capabilities)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        if has_key:
            return IntentDelegationResult(
                intent=target.intent,
                target_agent=target.target_agent,
                target_studio_label=target.target_studio_label,
                has_compatible_key=True,
                cta_route=target.cta_route,
                cta_label=f"Open in {target.target_studio_label} →",
                recommended_providers=(),
                onboarding_route=None,
                latency_ms=elapsed_ms,
            )

        return IntentDelegationResult(
            intent=target.intent,
            target_agent=target.target_agent,
            target_studio_label=target.target_studio_label,
            has_compatible_key=False,
            cta_route=None,
            cta_label=None,
            recommended_providers=self._recommended_providers(target.required_capabilities),
            onboarding_route="/onboarding",
            latency_ms=elapsed_ms,
        )
