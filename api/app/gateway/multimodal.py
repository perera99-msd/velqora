"""Multimodal Studio Capability Router & Bounded Failover Executor (Trust Zone 3)."""

from __future__ import annotations

import base64
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from ..core.broker_client import BrokerClient, BrokerClientError
from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from .adapters.base import (
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUpstreamError,
    raise_for_provider_status,
)
from .egress import EgressGuard, EgressViolationError
from .executor import ChatExecutionExhaustedError, FailoverEvent, RouteExecutionMeta
from .registry import ProviderMetadata, build_provider_terms
from .router import ModelCompatibilityError, ProviderHealthTracker, RouteCandidate, UserActiveKey
from .secrets import SecretStr

logger = logging.getLogger("velqora.gateway.multimodal")

MultimodalCapability = Literal["image_gen", "stt", "tts", "video_gen"]

ALIBABA_PROVIDER_ID = "alibaba-model-studio-sg"
ALIBABA_ALIASES: dict[tuple[str, MultimodalCapability], tuple[str, str]] = {
    ("alibaba_wan", "video_gen"): (ALIBABA_PROVIDER_ID, "wan-2.5-t2v"),
    ("alibaba_model_studio", "video_gen"): (ALIBABA_PROVIDER_ID, "wan-2.5-t2v"),
    ("alibaba-model-studio-sg", "video_gen"): (ALIBABA_PROVIDER_ID, "wan-2.5-t2v"),
    ("alibaba_wan", "image_gen"): (ALIBABA_PROVIDER_ID, "qwen-image-plus"),
    ("alibaba_model_studio", "image_gen"): (ALIBABA_PROVIDER_ID, "qwen-image-plus"),
    ("alibaba-model-studio-sg", "image_gen"): (ALIBABA_PROVIDER_ID, "qwen-image-plus"),
}
ALIBABA_RAW_NAMES = frozenset(
    {
        "alibaba-model-studio-sg",
        "alibaba_wan",
        "alibaba_model_studio",
        "wan-2.5-t2v",
        "qwen-image-plus",
        "alibaba-model-studio-sg/wan-2.5-t2v",
        "alibaba-model-studio-sg/qwen-image-plus",
    }
)

PROVIDER_PRIORITY: dict[MultimodalCapability, tuple[str, ...]] = {
    "image_gen": (
        "cloudflare-workers-ai",
        "runware",
        "pollinations",
        "bigmodel-cn",
        "agnes-ai",
        "alibaba-model-studio-sg",
    ),
    "stt": (
        "groq",
        "deepgram",
        "assemblyai",
        "google-ai-studio",
        "sarvam-ai",
        "nvidia-nim",
    ),
    "tts": (
        "groq",
        "gradium",
        "deepgram",
        "sarvam-ai",
    ),
    "video_gen": (
        "bigmodel-cn",
        "alibaba-model-studio-sg",
        "agnes-ai",
        "openrouter-paid",
    ),
}

ASPECT_RATIO_TO_SIZE: dict[str, str] = {
    "1:1": "1024x1024",
    "16:9": "1344x768",
    "9:16": "768x1344",
    "4:3": "1152x896",
}

_INDIC_VOICE_PREFIXES = (
    "hi-",
    "ta-",
    "te-",
    "bn-",
    "kn-",
    "ml-",
    "mr-",
    "gu-",
    "pa-",
    "indic-",
    "bulbul",
    "sarvam",
)


class AlibabaTermsRequiredError(RuntimeError):
    """Raised when Alibaba Cloud Model Studio is targeted without free-quota terms ack."""

    def __init__(self) -> None:
        self.status_code = 403
        self.code = "terms_acknowledgment_required"
        self.message = (
            "Alibaba Cloud Model Studio requires explicit free-quota terms acknowledgment "
            "(acknowledge_free_quota_terms=true) before invoking Free Quota Only models."
        )
        super().__init__(self.message)


@dataclass(frozen=True)
class BinaryStudioResult:
    """Binary asset output (image, TTS audio, or MP4 video) paired with routing telemetry."""

    data: bytes
    mime_type: str
    meta: RouteExecutionMeta
    revised_prompt: str | None = None


@dataclass(frozen=True)
class SttStudioResult:
    """Speech-to-text output paired with sanitized routing telemetry."""

    transcript: str
    meta: RouteExecutionMeta


def _is_indic_voice(voice_id: str) -> bool:
    norm = voice_id.strip().lower()
    return norm.startswith(_INDIC_VOICE_PREFIXES)


class MultimodalStudioExecutor:
    """Capability-enforced multimodal studio router & bounded failover executor."""

    def __init__(
        self,
        *,
        cfg: GatewaySettings,
        catalog: dict[str, ProviderMetadata],
        health_tracker: ProviderHealthTracker,
        broker: BrokerClient,
        egress: EgressGuard,
        provider_transport: httpx.AsyncBaseTransport | None = None,
        max_attempts: int = 4,
    ) -> None:
        self._cfg = cfg
        self._catalog = catalog
        self._health = health_tracker
        self._broker = broker
        self._egress = egress
        self._transport = provider_transport
        self._max_attempts = max(1, max_attempts)

    def has_active_capability_key(
        self,
        *,
        capability: MultimodalCapability,
        active_keys: Sequence[UserActiveKey],
        allow_paid_escalation: bool = False,
    ) -> bool:
        """Return True when the user has at least one active key supporting `capability`."""
        active_providers = {k.provider_id for k in active_keys if k.status == "active"}
        for pid in active_providers:
            pmeta = self._catalog.get(pid)
            if pmeta is None:
                continue
            if pmeta.paid_only and not allow_paid_escalation:
                continue
            for m in pmeta.models:
                if capability in m.get("capabilities", ()):
                    return True
        return False

    def compatible_configured_models(
        self,
        *,
        capability: MultimodalCapability,
        active_keys: Sequence[UserActiveKey],
        allow_paid_escalation: bool = False,
    ) -> list[str]:
        active_providers = {k.provider_id for k in active_keys if k.status == "active"}
        models: list[str] = []
        for pid in PROVIDER_PRIORITY[capability]:
            if pid not in active_providers:
                continue
            pmeta = self._catalog.get(pid)
            if pmeta is None or (pmeta.paid_only and not allow_paid_escalation):
                continue
            for m in pmeta.models:
                if capability in m.get("capabilities", ()):
                    models.append(str(m["model_id"]))
        return models

    def _find_model_in_catalog(
        self,
        requested_model: str,
        capability: MultimodalCapability,
    ) -> tuple[ProviderMetadata, dict[str, Any]] | None:
        norm = requested_model.strip()
        alias_hit = ALIBABA_ALIASES.get((norm.lower(), capability))
        if alias_hit is not None:
            apid, amid = alias_hit
            pmeta = self._catalog.get(apid)
            if pmeta is not None:
                for m in pmeta.models:
                    if str(m["model_id"]) == amid:
                        return pmeta, m

        if "/" in norm:
            maybe_pid, maybe_mid = norm.split("/", 1)
            if maybe_pid in self._catalog:
                pmeta = self._catalog[maybe_pid]
                for m in pmeta.models:
                    if str(m["model_id"]) == maybe_mid or str(m["model_id"]) == norm:
                        return pmeta, m

        # Prefer provider matching the target capability first if model_id exists in catalog
        fallback_match: tuple[ProviderMetadata, dict[str, Any]] | None = None
        for pmeta in self._catalog.values():
            for m in pmeta.models:
                if str(m["model_id"]) == norm:
                    if capability in m.get("capabilities", ()):
                        return pmeta, m
                    if fallback_match is None:
                        fallback_match = (pmeta, m)
        return fallback_match

    async def select_candidates(
        self,
        *,
        user_id: str,
        capability: MultimodalCapability,
        requested_model: str,
        active_keys: Sequence[UserActiveKey],
        privacy_shield: bool = False,
        allow_paid_escalation: bool = False,
        acknowledge_free_quota_terms: bool = False,
        prefer_indic_voice: bool = False,
    ) -> list[RouteCandidate]:
        """Validate capability/terms guards and return ranked studio candidates."""
        norm_req = (requested_model or "auto").strip()
        is_auto = norm_req.lower() == "auto"

        # Pre-check explicit Alibaba Cloud Free-Quota Guard before any key/socket work
        if (
            not is_auto
            and norm_req.lower() in ALIBABA_RAW_NAMES
            and not acknowledge_free_quota_terms
        ):
            raise AlibabaTermsRequiredError()

        key_by_provider: dict[str, UserActiveKey] = {}
        for k in active_keys:
            if k.status == "active" and k.provider_id not in key_by_provider:
                key_by_provider[k.provider_id] = k

        compat_models = self.compatible_configured_models(
            capability=capability,
            active_keys=active_keys,
            allow_paid_escalation=allow_paid_escalation,
        )

        if not is_auto:
            found = self._find_model_in_catalog(norm_req, capability)
            if found is None:
                raise ChatExecutionExhaustedError(
                    status_code=422,
                    code="UNKNOWN_MODEL",
                    message=(
                        f"Model '{redact_string(norm_req)}' is not present in the model catalog."
                    ),
                )
            pmeta, model_entry = found
            caps = [str(c) for c in model_entry.get("capabilities", ())]
            if capability not in caps:
                raise ModelCompatibilityError(
                    requested_model=str(model_entry["model_id"]),
                    missing_capabilities=[capability],
                    compatible_models=compat_models,
                    auto_mode_available=bool(compat_models),
                )
            if pmeta.provider_id == ALIBABA_PROVIDER_ID and not acknowledge_free_quota_terms:
                raise AlibabaTermsRequiredError()
            if pmeta.paid_only and not allow_paid_escalation:
                raise ChatExecutionExhaustedError(
                    status_code=403,
                    code="PAID_ESCALATION_DISABLED",
                    message="Paid provider escalation is disabled for this request.",
                )
            if privacy_shield and not bool(
                pmeta.privacy_and_terms.get("zero_training_eligible", False)
            ):
                raise ChatExecutionExhaustedError(
                    status_code=422,
                    code="PRIVACY_SHIELD_BLOCKED",
                    message=(
                        "Selected provider does not satisfy Privacy Shield zero-training rules."
                    ),
                )
            user_key = key_by_provider.get(pmeta.provider_id)
            if user_key is None:
                raise ChatExecutionExhaustedError(
                    status_code=422,
                    code="NO_PROVIDER_KEY",
                    message=f"No active API key configured for provider '{pmeta.display_name}'.",
                )
            return [
                RouteCandidate(
                    provider_id=pmeta.provider_id,
                    model_id=str(model_entry["model_id"]),
                    key_id=user_key.key_id,
                    tier=pmeta.tier,
                    adapter=pmeta.adapter,
                    zero_training_eligible=bool(
                        pmeta.privacy_and_terms.get("zero_training_eligible", False)
                    ),
                    score=1.0,
                    reason="manual_selection",
                )
            ]

        priority_list = list(PROVIDER_PRIORITY[capability])
        if capability == "tts" and prefer_indic_voice:
            priority_list = ["sarvam-ai", "gradium", "groq", "deepgram"]

        healthy_candidates: list[RouteCandidate] = []
        cooling_candidates: list[RouteCandidate] = []
        skipped_unacknowledged_alibaba = False

        for idx, pid in enumerate(priority_list):
            user_key = key_by_provider.get(pid)
            pmeta = self._catalog.get(pid)
            if user_key is None or pmeta is None:
                continue
            if pmeta.paid_only and not allow_paid_escalation:
                continue
            zero_train = bool(pmeta.privacy_and_terms.get("zero_training_eligible", False))
            if privacy_shield and not zero_train:
                continue
            if pid == ALIBABA_PROVIDER_ID and not acknowledge_free_quota_terms:
                skipped_unacknowledged_alibaba = True
                continue

            matching_models = [m for m in pmeta.models if capability in m.get("capabilities", ())]
            if not matching_models:
                continue
            # Pick top priority model for this provider so cross-provider failover stays crisp
            primary_model = matching_models[0]
            cand = RouteCandidate(
                provider_id=pid,
                model_id=str(primary_model["model_id"]),
                key_id=user_key.key_id,
                tier=pmeta.tier,
                adapter=pmeta.adapter,
                zero_training_eligible=zero_train,
                score=round(max(0.1, 1.0 - (idx * 0.1)), 3),
                reason=f"auto_{capability}",
            )
            if await self._health.is_available(user_id=user_id, provider_id=pid):
                healthy_candidates.append(cand)
            else:
                cooling_candidates.append(cand)

        ranked = [*healthy_candidates, *cooling_candidates]
        if not ranked:
            if skipped_unacknowledged_alibaba:
                raise AlibabaTermsRequiredError()
            raise ChatExecutionExhaustedError(
                status_code=422,
                code=f"NO_{capability.upper()}_KEY",
                message=(
                    f"No active healthy provider key configured for '{capability}'. "
                    "Add a compatible key in Key Management to unlock this studio capability."
                ),
            )
        return ranked

    def _resolve_mock_scenario(
        self,
        provider_id: str,
        mock_scenarios: dict[str, str] | None,
    ) -> str | None:
        if self._cfg.app_env not in {"local", "test"} or not mock_scenarios:
            return None
        raw = mock_scenarios.get(provider_id)
        return str(raw).strip() if raw else None

    def _build_provider_endpoint(self, provider_id: str, path_suffix: str) -> str:
        clean_suffix = path_suffix.lstrip("/")
        if self._egress.is_local_or_test:
            base_mock = self._cfg.mock_provider_url.rstrip("/")
            return f"{base_mock}/v1/{clean_suffix}"
        pmeta = self._catalog.get(provider_id)
        if pmeta is None:
            raise EgressViolationError(f"Unknown provider_id '{provider_id}' in catalog")
        return f"{pmeta.base_url.rstrip('/')}/{clean_suffix}"

    async def _unwrap_secret(
        self,
        *,
        user_id: str,
        candidate: RouteCandidate,
        request_id: str,
    ) -> SecretStr:
        data = await self._broker.unwrap_for_call(
            user_id=user_id,
            key_id=candidate.key_id,
            provider_id=candidate.provider_id,
            request_id=request_id,
        )
        raw = str(data.pop("plaintext", ""))
        data.clear()
        secret = SecretStr(raw)
        del raw
        return secret

    async def _record_use(
        self,
        *,
        user_id: str,
        key_id: str,
        mark_invalid: bool,
        request_id: str,
    ) -> None:
        try:
            await self._broker.record_use(
                user_id=user_id,
                key_id=key_id,
                mark_invalid=mark_invalid,
                request_id=request_id,
            )
        except BrokerClientError as exc:
            logger.warning(
                "Studio Key Broker record-use failed code=%s status=%s",
                redact_string(exc.code),
                exc.status_code,
            )

    def _build_meta(
        self,
        *,
        candidate: RouteCandidate,
        studio_mode: str,
        failovers: Sequence[FailoverEvent],
    ) -> RouteExecutionMeta:
        pmeta = self._catalog.get(candidate.provider_id)
        terms = (
            build_provider_terms(pmeta.privacy_and_terms, pmeta.rate_limits)
            if pmeta is not None
            else None
        )
        return RouteExecutionMeta(
            provider_id=candidate.provider_id,
            model_id=candidate.model_id,
            tier=candidate.tier,
            agent_mode=studio_mode,
            failover_count=len(failovers),
            recovered_midstream=False,
            failover_events=tuple(failovers),
            provider_terms=terms,
        )

    async def _handle_attempt_error(
        self,
        *,
        user_id: str,
        candidate: RouteCandidate,
        exc: Exception,
        request_id: str,
    ) -> FailoverEvent:
        if isinstance(exc, ProviderRateLimitError):
            ttl = await self._health.record_429(
                user_id=user_id,
                provider_id=candidate.provider_id,
                retry_after=exc.retry_after,
            )
            await self._record_use(
                user_id=user_id,
                key_id=candidate.key_id,
                mark_invalid=False,
                request_id=request_id,
            )
            return FailoverEvent(
                from_provider_id=candidate.provider_id,
                from_model_id=candidate.model_id,
                reason="rate_limited",
                status_code=429,
                retry_after_seconds=ttl,
            )

        if isinstance(exc, ProviderAuthError):
            await self._health.record_failure(user_id=user_id, provider_id=candidate.provider_id)
            await self._record_use(
                user_id=user_id,
                key_id=candidate.key_id,
                mark_invalid=True,
                request_id=request_id,
            )
            return FailoverEvent(
                from_provider_id=candidate.provider_id,
                from_model_id=candidate.model_id,
                reason="invalid_key",
                status_code=exc.status_code,
            )

        await self._health.record_failure(user_id=user_id, provider_id=candidate.provider_id)
        await self._record_use(
            user_id=user_id,
            key_id=candidate.key_id,
            mark_invalid=False,
            request_id=request_id,
        )
        reason = "timeout" if isinstance(exc, ProviderTimeoutError) else "upstream_error"
        status_code = exc.status_code if isinstance(exc, ProviderUpstreamError) else 504
        return FailoverEvent(
            from_provider_id=candidate.provider_id,
            from_model_id=candidate.model_id,
            reason=reason,
            status_code=status_code,
        )

    @staticmethod
    def _raise_exhausted(failovers: Sequence[FailoverEvent], studio_label: str) -> None:
        if failovers and all(ev.reason == "rate_limited" for ev in failovers):
            retry_vals = [ev.retry_after_seconds or 60 for ev in failovers]
            raise ChatExecutionExhaustedError(
                status_code=429,
                code="ALL_PROVIDERS_RATE_LIMITED",
                message=f"All configured {studio_label} providers are temporarily rate-limited.",
                retry_after_seconds=min(retry_vals),
            )
        if failovers and any(ev.reason == "timeout" for ev in failovers):
            raise ChatExecutionExhaustedError(
                status_code=504,
                code="UPSTREAM_PROVIDER_TIMEOUT",
                message=f"Configured {studio_label} providers timed out.",
            )
        raise ChatExecutionExhaustedError(
            status_code=502,
            code="ALL_PROVIDERS_FAILED",
            message=f"All configured {studio_label} providers failed to complete the request.",
        )

    async def generate_image(
        self,
        *,
        user_id: str,
        prompt: str,
        aspect_ratio: str,
        style_preset: str | None,
        requested_model: str,
        active_keys: Sequence[UserActiveKey],
        request_id: str,
        privacy_shield: bool = False,
        acknowledge_free_quota_terms: bool = False,
        mock_scenarios: dict[str, str] | None = None,
    ) -> BinaryStudioResult:
        """Execute bounded failover across `image_gen` providers via EgressGuard."""
        candidates = await self.select_candidates(
            user_id=user_id,
            capability="image_gen",
            requested_model=requested_model,
            active_keys=active_keys,
            privacy_shield=privacy_shield,
            acknowledge_free_quota_terms=acknowledge_free_quota_terms,
        )
        size = ASPECT_RATIO_TO_SIZE.get(aspect_ratio, "1024x1024")
        styled_prompt = (
            f"{prompt.strip()} (Style: {style_preset.strip()})" if style_preset else prompt.strip()
        )

        failovers: list[FailoverEvent] = []
        for candidate in candidates[: self._max_attempts]:
            url = self._build_provider_endpoint(candidate.provider_id, "images/generations")
            target = self._egress.validate_outbound_url(provider_id=candidate.provider_id, url=url)
            secret = await self._unwrap_secret(
                user_id=user_id,
                candidate=candidate,
                request_id=request_id,
            )
            headers: dict[str, str] = {}
            try:
                headers = {
                    "Authorization": f"Bearer {secret.get_secret_value()}",
                    "X-Request-Id": request_id,
                    "Accept": "application/json",
                }
                scenario = self._resolve_mock_scenario(candidate.provider_id, mock_scenarios)
                if scenario:
                    headers["X-Mock-Scenario"] = scenario
                payload = {
                    "model": candidate.model_id,
                    "prompt": styled_prompt,
                    "size": size,
                    "response_format": "b64_json",
                }
                async with self._egress.build_client(transport=self._transport) as client:
                    resp = await client.post(target.url, json=payload, headers=headers)
                raise_for_provider_status(
                    provider_id=candidate.provider_id,
                    response=resp,
                    egress=self._egress,
                )

                content_type = resp.headers.get("content-type", "").lower()
                revised_prompt: str | None = None
                if content_type.startswith("image/"):
                    image_bytes = resp.content
                    mime = content_type.split(";")[0].strip()
                else:
                    body = resp.json()
                    item = (body.get("data") or [{}])[0]
                    b64_raw = str(item.get("b64_json") or body.get("image") or "")
                    if not b64_raw:
                        raise ProviderUpstreamError(
                            "Provider returned empty image payload",
                            provider_id=candidate.provider_id,
                            status_code=502,
                        )
                    image_bytes = base64.b64decode(b64_raw)
                    revised_prompt = (
                        str(item["revised_prompt"]) if item.get("revised_prompt") else None
                    )
                    mime = "image/png"

                await self._health.record_success(
                    user_id=user_id,
                    provider_id=candidate.provider_id,
                )
                await self._record_use(
                    user_id=user_id,
                    key_id=candidate.key_id,
                    mark_invalid=False,
                    request_id=request_id,
                )
                return BinaryStudioResult(
                    data=image_bytes,
                    mime_type=mime,
                    meta=self._build_meta(
                        candidate=candidate,
                        studio_mode="image_studio",
                        failovers=failovers,
                    ),
                    revised_prompt=revised_prompt,
                )
            except httpx.TimeoutException as exc:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderTimeoutError(
                        f"Provider '{candidate.provider_id}' timed out",
                        provider_id=candidate.provider_id,
                    ),
                    request_id=request_id,
                )
                failovers.append(ev)
                del exc
            except (
                ProviderRateLimitError,
                ProviderAuthError,
                ProviderUpstreamError,
                ProviderTimeoutError,
            ) as exc:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=exc,
                    request_id=request_id,
                )
                failovers.append(ev)
            except EgressViolationError:
                raise
            except httpx.HTTPError:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderUpstreamError(
                        "Upstream transport failure",
                        provider_id=candidate.provider_id,
                        status_code=502,
                    ),
                    request_id=request_id,
                )
                failovers.append(ev)
            finally:
                headers.clear()
                secret.clear()

        self._raise_exhausted(failovers, "Image Studio")
        raise AssertionError("unreachable")

    async def transcribe_audio(
        self,
        *,
        user_id: str,
        audio_bytes: bytes,
        filename: str,
        mime_type: str,
        language: str | None,
        requested_model: str,
        active_keys: Sequence[UserActiveKey],
        request_id: str,
        privacy_shield: bool = False,
        mock_scenarios: dict[str, str] | None = None,
    ) -> SttStudioResult:
        """Execute bounded failover across `stt` providers via EgressGuard."""
        candidates = await self.select_candidates(
            user_id=user_id,
            capability="stt",
            requested_model=requested_model,
            active_keys=active_keys,
            privacy_shield=privacy_shield,
        )
        failovers: list[FailoverEvent] = []
        for candidate in candidates[: self._max_attempts]:
            url = self._build_provider_endpoint(candidate.provider_id, "audio/transcriptions")
            target = self._egress.validate_outbound_url(provider_id=candidate.provider_id, url=url)
            secret = await self._unwrap_secret(
                user_id=user_id,
                candidate=candidate,
                request_id=request_id,
            )
            headers: dict[str, str] = {}
            try:
                headers = {
                    "Authorization": f"Bearer {secret.get_secret_value()}",
                    "X-Request-Id": request_id,
                    "Accept": "application/json",
                }
                scenario = self._resolve_mock_scenario(candidate.provider_id, mock_scenarios)
                if scenario:
                    headers["X-Mock-Scenario"] = scenario

                form_data: dict[str, str] = {"model": candidate.model_id}
                if language:
                    form_data["language"] = language.strip()
                files = {"file": (filename, audio_bytes, mime_type)}

                async with self._egress.build_client(transport=self._transport) as client:
                    resp = await client.post(
                        target.url,
                        data=form_data,
                        files=files,
                        headers=headers,
                    )
                raise_for_provider_status(
                    provider_id=candidate.provider_id,
                    response=resp,
                    egress=self._egress,
                )

                payload = resp.json()
                transcript = str(payload.get("text") or payload.get("transcript") or "").strip()
                if not transcript:
                    raise ProviderUpstreamError(
                        "Provider returned empty transcript",
                        provider_id=candidate.provider_id,
                        status_code=502,
                    )

                await self._health.record_success(
                    user_id=user_id,
                    provider_id=candidate.provider_id,
                )
                await self._record_use(
                    user_id=user_id,
                    key_id=candidate.key_id,
                    mark_invalid=False,
                    request_id=request_id,
                )
                return SttStudioResult(
                    transcript=redact_string(transcript),
                    meta=self._build_meta(
                        candidate=candidate,
                        studio_mode="voice_studio_stt",
                        failovers=failovers,
                    ),
                )
            except httpx.TimeoutException:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderTimeoutError(
                        f"Provider '{candidate.provider_id}' timed out",
                        provider_id=candidate.provider_id,
                    ),
                    request_id=request_id,
                )
                failovers.append(ev)
            except (
                ProviderRateLimitError,
                ProviderAuthError,
                ProviderUpstreamError,
                ProviderTimeoutError,
            ) as exc:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=exc,
                    request_id=request_id,
                )
                failovers.append(ev)
            except EgressViolationError:
                raise
            except httpx.HTTPError:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderUpstreamError(
                        "Upstream transport failure",
                        provider_id=candidate.provider_id,
                        status_code=502,
                    ),
                    request_id=request_id,
                )
                failovers.append(ev)
            finally:
                headers.clear()
                secret.clear()

        self._raise_exhausted(failovers, "Voice STT")
        raise AssertionError("unreachable")

    async def synthesize_speech(
        self,
        *,
        user_id: str,
        text: str,
        voice_id: str,
        output_format: Literal["mp3", "wav"],
        requested_model: str,
        active_keys: Sequence[UserActiveKey],
        request_id: str,
        privacy_shield: bool = False,
        mock_scenarios: dict[str, str] | None = None,
    ) -> BinaryStudioResult:
        """Execute bounded failover across `tts` providers (English & Indic/multilingual)."""
        candidates = await self.select_candidates(
            user_id=user_id,
            capability="tts",
            requested_model=requested_model,
            active_keys=active_keys,
            privacy_shield=privacy_shield,
            prefer_indic_voice=_is_indic_voice(voice_id),
        )
        expected_mime = "audio/wav" if output_format == "wav" else "audio/mpeg"
        failovers: list[FailoverEvent] = []
        for candidate in candidates[: self._max_attempts]:
            url = self._build_provider_endpoint(candidate.provider_id, "audio/speech")
            target = self._egress.validate_outbound_url(provider_id=candidate.provider_id, url=url)
            secret = await self._unwrap_secret(
                user_id=user_id,
                candidate=candidate,
                request_id=request_id,
            )
            headers: dict[str, str] = {}
            try:
                headers = {
                    "Authorization": f"Bearer {secret.get_secret_value()}",
                    "X-Request-Id": request_id,
                }
                scenario = self._resolve_mock_scenario(candidate.provider_id, mock_scenarios)
                if scenario:
                    headers["X-Mock-Scenario"] = scenario

                payload = {
                    "model": candidate.model_id,
                    "input": text,
                    "voice": voice_id,
                    "response_format": output_format,
                }
                async with self._egress.build_client(transport=self._transport) as client:
                    resp = await client.post(target.url, json=payload, headers=headers)
                raise_for_provider_status(
                    provider_id=candidate.provider_id,
                    response=resp,
                    egress=self._egress,
                )

                audio_bytes = resp.content
                if not audio_bytes:
                    raise ProviderUpstreamError(
                        "Provider returned empty TTS audio stream",
                        provider_id=candidate.provider_id,
                        status_code=502,
                    )

                await self._health.record_success(
                    user_id=user_id,
                    provider_id=candidate.provider_id,
                )
                await self._record_use(
                    user_id=user_id,
                    key_id=candidate.key_id,
                    mark_invalid=False,
                    request_id=request_id,
                )
                return BinaryStudioResult(
                    data=audio_bytes,
                    mime_type=expected_mime,
                    meta=self._build_meta(
                        candidate=candidate,
                        studio_mode="voice_studio_tts",
                        failovers=failovers,
                    ),
                )
            except httpx.TimeoutException:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderTimeoutError(
                        f"Provider '{candidate.provider_id}' timed out",
                        provider_id=candidate.provider_id,
                    ),
                    request_id=request_id,
                )
                failovers.append(ev)
            except (
                ProviderRateLimitError,
                ProviderAuthError,
                ProviderUpstreamError,
                ProviderTimeoutError,
            ) as exc:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=exc,
                    request_id=request_id,
                )
                failovers.append(ev)
            except EgressViolationError:
                raise
            except httpx.HTTPError:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderUpstreamError(
                        "Upstream transport failure",
                        provider_id=candidate.provider_id,
                        status_code=502,
                    ),
                    request_id=request_id,
                )
                failovers.append(ev)
            finally:
                headers.clear()
                secret.clear()

        self._raise_exhausted(failovers, "Voice TTS")
        raise AssertionError("unreachable")

    async def generate_video(
        self,
        *,
        user_id: str,
        prompt: str,
        aspect_ratio: str,
        duration_seconds: int,
        requested_model: str,
        active_keys: Sequence[UserActiveKey],
        request_id: str,
        privacy_shield: bool = False,
        allow_paid_escalation: bool = False,
        acknowledge_free_quota_terms: bool = False,
        mock_scenarios: dict[str, str] | None = None,
    ) -> BinaryStudioResult:
        """Execute bounded failover across `video_gen` providers via EgressGuard."""
        candidates = await self.select_candidates(
            user_id=user_id,
            capability="video_gen",
            requested_model=requested_model,
            active_keys=active_keys,
            privacy_shield=privacy_shield,
            allow_paid_escalation=allow_paid_escalation,
            acknowledge_free_quota_terms=acknowledge_free_quota_terms,
        )
        failovers: list[FailoverEvent] = []
        for candidate in candidates[: self._max_attempts]:
            url = self._build_provider_endpoint(candidate.provider_id, "videos/generations")
            target = self._egress.validate_outbound_url(provider_id=candidate.provider_id, url=url)
            secret = await self._unwrap_secret(
                user_id=user_id,
                candidate=candidate,
                request_id=request_id,
            )
            headers: dict[str, str] = {}
            try:
                headers = {
                    "Authorization": f"Bearer {secret.get_secret_value()}",
                    "X-Request-Id": request_id,
                    "Accept": "application/json",
                }
                scenario = self._resolve_mock_scenario(candidate.provider_id, mock_scenarios)
                if scenario:
                    headers["X-Mock-Scenario"] = scenario

                payload = {
                    "model": candidate.model_id,
                    "prompt": prompt.strip(),
                    "aspect_ratio": aspect_ratio,
                    "duration_seconds": duration_seconds,
                }
                async with self._egress.build_client(transport=self._transport) as client:
                    resp = await client.post(target.url, json=payload, headers=headers)
                raise_for_provider_status(
                    provider_id=candidate.provider_id,
                    response=resp,
                    egress=self._egress,
                )

                content_type = resp.headers.get("content-type", "").lower()
                if content_type.startswith("video/"):
                    video_bytes = resp.content
                else:
                    body = resp.json()
                    item = (body.get("data") or [{}])[0]
                    b64_raw = str(item.get("b64_json") or body.get("video") or "")
                    if not b64_raw:
                        raise ProviderUpstreamError(
                            "Provider returned empty video payload",
                            provider_id=candidate.provider_id,
                            status_code=502,
                        )
                    video_bytes = base64.b64decode(b64_raw)

                await self._health.record_success(
                    user_id=user_id,
                    provider_id=candidate.provider_id,
                )
                await self._record_use(
                    user_id=user_id,
                    key_id=candidate.key_id,
                    mark_invalid=False,
                    request_id=request_id,
                )
                return BinaryStudioResult(
                    data=video_bytes,
                    mime_type="video/mp4",
                    meta=self._build_meta(
                        candidate=candidate,
                        studio_mode="video_studio",
                        failovers=failovers,
                    ),
                )
            except httpx.TimeoutException:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderTimeoutError(
                        f"Provider '{candidate.provider_id}' timed out",
                        provider_id=candidate.provider_id,
                    ),
                    request_id=request_id,
                )
                failovers.append(ev)
            except (
                ProviderRateLimitError,
                ProviderAuthError,
                ProviderUpstreamError,
                ProviderTimeoutError,
            ) as exc:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=exc,
                    request_id=request_id,
                )
                failovers.append(ev)
            except EgressViolationError:
                raise
            except httpx.HTTPError:
                ev = await self._handle_attempt_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderUpstreamError(
                        "Upstream transport failure",
                        provider_id=candidate.provider_id,
                        status_code=502,
                    ),
                    request_id=request_id,
                )
                failovers.append(ev)
            finally:
                headers.clear()
                secret.clear()

        self._raise_exhausted(failovers, "Video Studio")
        raise AssertionError("unreachable")
