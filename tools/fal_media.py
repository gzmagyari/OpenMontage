"""Schema-backed fal media jobs with explicit endpoint selection and resume."""

from __future__ import annotations

import json
import os
from abc import abstractmethod
from pathlib import Path
from urllib.parse import urlparse

from jsonschema import Draft202012Validator

from tools import fal_gateway
from tools.provider_pricing import PriceQuoteRequired

from tools.base_tool import (
    BaseTool,
    ToolTier,
    ToolRuntime,
    ToolStability,
    ToolStatus,
    Determinism,
    ResourceProfile,
    ResumeSupport,
    ToolResult,
)
from tools.provider_jobs import request_json, download, poll, save_job

CONTRACTS = json.loads(
    (Path(__file__).parent / "provider_contracts/fal_models.json").read_text(
        encoding="utf-8"
    )
)


class FalMedia(BaseTool):
    provider = "fal.ai"
    runtime = ToolRuntime.API
    tier = ToolTier.GENERATE
    stability = ToolStability.BETA
    determinism = Determinism.STOCHASTIC
    dependencies = ["env:FAL_KEY"]
    install_instructions = "Configure FAL_KEY using https://fal.ai/dashboard/keys."
    resource_profile = ResourceProfile(network_required=True)
    resume_support = ResumeSupport.FROM_CHECKPOINT
    agent_skills = ["provider-model-refresh"]
    side_effects = [
        "submits a paid fal job",
        "writes media and optional job checkpoint",
    ]
    user_visible_verification = ["Inspect generated media and provider provenance"]
    idempotency_key_fields = [
        "model",
        "operation",
        "generation_mode",
        "prompt",
        "image_urls",
        "mask_url",
        "seed",
        "duration",
        "resolution",
        "provider_params",
    ]

    # Video endpoint -> USD per output second, from fal's pricing API, for the routes a subclass
    # has priced. Any other route still needs a quote, and a paid job refuses it.
    unit_prices: dict[str, float] = {}
    # fal: an output can run up to about this much longer than the requested duration.
    DURATION_OVERRUN_SECONDS = 0.7

    @property
    @abstractmethod
    def routes(self):
        """Map public model names to operation -> exact fal endpoint."""

    def __init__(self):
        models = list(self.routes)
        props = {}
        for routes in self.routes.values():
            for endpoint in routes.values():
                props.update(CONTRACTS[endpoint]["input_schema"]["properties"])
        # Full endpoint-specific validation happens before submitting a job.
        props = {
            key: {"description": value.get("description", key)}
            for key, value in props.items()
        }
        props.update(
            {
                "model": {"type": "string", "enum": models, "default": models[0]},
                "operation": {"type": "string"},
                "generation_mode": {"type": "string"},
                "image_url": {"type": "string"},
                "image_path": {"type": "string"},
                "mask_path": {"type": "string"},
                "image_paths": {"type": "array", "items": {"type": "string"}},
                "provider_params": {"type": "object"},
                "resume_job": {"type": "object"},
                "job_path": {"type": "string"},
                "output_path": {"type": "string"},
                "poll_timeout": {"type": "number", "exclusiveMinimum": 0},
                "poll_interval": {"type": "number", "exclusiveMinimum": 0},
            }
        )
        self.input_schema = {"type": "object", "properties": props}
        self.idempotency_key_fields = sorted(
            set(props)
            - {"resume_job", "job_path", "output_path", "poll_timeout", "poll_interval"}
        )

    def get_status(self):
        return (
            ToolStatus.AVAILABLE
            if os.getenv("FAL_KEY") or os.getenv("FAL_AI_API_KEY")
            else ToolStatus.UNAVAILABLE
        )

    def get_info(self):
        info = super().get_info()
        info["hosting_provider"] = "fal.ai"
        info["model_catalog"] = {
            m: {
                "routes": r,
                "verified_on": max(
                    CONTRACTS[e].get("verified_on", "2026-10-03") for e in r.values()
                ),
                **self._pricing(r),
            }
            for m, r in self.routes.items()
        }
        return info

    def _pricing(self, routes):
        # A route the local GPU gateway makes (tools/fal_gateway.py) is free there.
        prices = {op: 0.0 if fal_gateway.local_route(e) else self.unit_prices[e]
                  for op, e in routes.items() if e in self.unit_prices}
        if len(prices) == len(routes):
            return {"pricing_status": "priced", "usd_per_output_second": prices}
        return {"pricing_status": "quote_required"}

    def _requested_seconds(self, inputs, endpoint):
        native = inputs.get("provider_params")
        native = native if isinstance(native, dict) else {}
        default = CONTRACTS[endpoint]["input_schema"]["properties"].get("duration", {}).get("default", 5)
        return float(native.get("duration") or inputs.get("duration") or default)

    def uses_local_gpu(self, inputs):
        """Whether this call is made on the local GPU gateway (tools/fal_gateway.py), and so waits
        for a place on the GPU: a route it makes, or the resume of a job sent there."""
        if not fal_gateway.enabled():
            return False
        job = inputs.get("resume_job")
        if isinstance(job, dict) and job:
            return job.get("gateway") == fal_gateway.GATEWAY
        try:
            return fal_gateway.local_route(self._route(inputs)[2]) is not None
        except Exception:
            return False

    def estimate_cost(self, inputs):
        endpoint = self._route(inputs)[2]
        if fal_gateway.local_route(endpoint):
            return 0.0  # made on the local GPU gateway
        rate = self.unit_prices.get(endpoint)
        if rate is None:
            # No fabricated per-image/per-second rates. Callers must obtain a quote.
            raise PriceQuoteRequired(
                "A current fal price quote is required for this model/operation"
            )
        seconds = self._requested_seconds(inputs, endpoint) + self.DURATION_OVERRUN_SECONDS
        return round(rate * seconds, 4)

    def _output_cost(self, endpoint, output, inputs):
        """What fal bills for a priced route: its rate times the delivered clip's length.
        Billing events show fal rounds UP to whole seconds (2026-11-09), so the estimate
        does too - never under a real charge by a fraction."""
        import math

        rate = self.unit_prices.get(endpoint)
        if rate is None:
            return None
        from tools.analysis.audio_probe import probe_duration

        seconds = probe_duration(output) or self._requested_seconds(inputs, endpoint)
        return round(rate * math.ceil(float(seconds)), 4)

    def _route(self, inputs):
        model = inputs.get("model", next(iter(self.routes)))
        references = any(
            inputs.get(k)
            for k in ("image_path", "image_paths", "image_url", "image_urls")
        )
        operation = (
            inputs.get("generation_mode")
            or inputs.get("operation")
            or (
                "edit"
                if references and self.capability == "image_generation"
                else (
                    "image_to_video"
                    if references
                    else next(iter(self.routes.get(model, {})), "")
                )
            )
        )
        if operation == "generate":
            operation = (
                "generate"
                if "generate" in self.routes.get(model, {})
                else "text_to_video"
            )
        endpoint = self.routes.get(model, {}).get(operation)
        if not endpoint and "model" not in inputs:
            # No model was named and the default one cannot do this operation: the first model
            # that can takes it (H3 Max for a reference clip, while Turbo is the default).
            for other, operations in self.routes.items():
                if operation in operations:
                    model, endpoint = other, operations[operation]
                    break
        if not endpoint:
            able = [name for name, operations in self.routes.items() if operation in operations]
            hint = f" ({operation} is on: {', '.join(able)})" if able else ""
            raise ValueError(f"Unsupported model/operation: {model}/{operation}{hint}")
        return model, operation, endpoint

    def build_request(self, inputs):
        model, operation, endpoint = self._route(inputs)
        schema = CONTRACTS[endpoint]["input_schema"]
        props = schema["properties"]
        payload = {k: v for k, v in inputs.items() if k in props}
        native = inputs.get("provider_params", {})
        if not isinstance(native, dict):
            raise ValueError("provider_params must be an object")
        payload.update(native)
        if "prompt_expansion_mode" in props:
            payload.setdefault("prompt_expansion_mode", "balanced")
        if inputs.get("image_url") and "start_image_url" in props:
            payload["start_image_url"] = inputs["image_url"]
        if inputs.get("image_url") and "image_urls" in props:
            payload["image_urls"] = [
                inputs["image_url"],
                *payload.get("image_urls", []),
            ]
        if inputs.get("mask_path"):
            if "mask_url" not in props:
                raise ValueError(f"{endpoint} does not accept a mask")
            from tools.schema_media import local_image

            payload["mask_url"] = local_image(inputs["mask_path"])
        paths = list(inputs.get("image_paths") or [])
        if inputs.get("image_path"):
            paths.insert(0, inputs["image_path"])
        if paths:
            import mimetypes, base64

            from tools.media_inputs import model_ready_image

            # A picture enlarged by the realism pass goes reduced: the request carries it inline.
            paths = [str(model_ready_image(p)) for p in paths]
            refs = [
                "data:"
                + (mimetypes.guess_type(p)[0] or "image/png")
                + ";base64,"
                + base64.b64encode(Path(p).read_bytes()).decode()
                for p in paths
            ]
            if "image_urls" in props:
                payload["image_urls"] = list(payload.get("image_urls") or []) + refs
            elif len(refs) == 1 and (
                "image_url" in props or "start_image_url" in props
            ):
                if payload.get("image_url") or payload.get("start_image_url"):
                    raise ValueError(
                        "This route accepts one source image; do not combine URL and local path"
                    )
                payload[
                    "start_image_url" if "start_image_url" in props else "image_url"
                ] = refs[0]
            else:
                raise ValueError("This route does not support the supplied image paths")
        if inputs.get("generate_audio") is not None and "audio" in props:
            payload["audio"] = inputs["generate_audio"]
        if inputs.get("n") is not None and "num_images" in props:
            payload["num_images"] = inputs["n"]
        if operation == "precise_edit":
            payload["edit_precision"] = "high"
        for key in (
            "image_url",
            "image_urls",
            "mask_url",
            "reference_image_urls",
            "reference_video_urls",
            "reference_audio_urls",
            "target_audio_url",
        ):
            if (
                inputs.get(key)
                and key not in props
                and not (
                    key == "image_url"
                    and ("start_image_url" in props or "image_urls" in props)
                )
            ):
                raise ValueError(f"{endpoint} does not accept {key}")
        Draft202012Validator(schema).validate(payload)
        if payload.get("mask_url") and len(payload.get("reference_image_urls", [])) > 3:
            raise ValueError(
                "Masked Ideogram edits allow at most three reference images"
            )
        if (payload.get("web_url") or payload.get("file_url")) and not payload.get(
            "enable_thinking"
        ):
            raise ValueError("web_url/file_url requires enable_thinking")
        return model, operation, endpoint, payload

    def execute(self, inputs):
        job = dict(inputs.get("resume_job") or {})
        try:
            key = os.getenv("FAL_KEY") or os.getenv("FAL_AI_API_KEY")
            if not key:
                raise ValueError("FAL_KEY is not configured")
            headers = {"Authorization": f"Key {key}"}
            if not job:
                model, operation, endpoint, payload = self.build_request(inputs)
                if fal_gateway.local_route(endpoint):
                    # Local GPU mode: the gateway makes it, at its own route and in its own fields.
                    job = fal_gateway.submit(endpoint, payload)
                else:
                    submitted = request_json(
                        "POST",
                        f"https://queue.fal.run/{endpoint}",
                        headers=headers,
                        json=payload,
                    )
                    job = {
                        k: submitted[k]
                        for k in ("request_id", "status_url", "response_url")
                    }
                job.update(
                    model=model, operation=operation, endpoint=endpoint, tool=self.name
                )
                save_job(inputs.get("job_path"), job)
            if job.get("tool") != self.name or self.routes.get(
                job.get("model"), {}
            ).get(job.get("operation")) != job.get("endpoint"):
                raise ValueError("Resume job belongs to a different tool or endpoint")
            local = job.get("gateway") == fal_gateway.GATEWAY
            if local:
                # Followed at the gateway for as long as one generation may take there; the
                # director's poll_timeout is fal's and does not shorten it.
                result = fal_gateway.wait_for(
                    job, interval=float(inputs.get("poll_interval") or fal_gateway.POLL_SECONDS)
                )
            else:
                for field in ("status_url", "response_url"):
                    parsed = urlparse(job[field])
                    if parsed.scheme != "https" or parsed.netloc != "queue.fal.run":
                        raise ValueError("Invalid fal job URL")
                poll(
                    lambda: request_json("GET", job["status_url"], headers=headers),
                    timeout=float(inputs.get("poll_timeout", 600)),
                    interval=float(inputs.get("poll_interval", 2)),
                )
                result = request_json("GET", job["response_url"], headers=headers)
            values = result.get("images") or (
                [result["video"]]
                if result.get("video")
                else [result["audio"]] if result.get("audio") else []
            )
            if not values:
                raise ValueError("Completed job returned no media")
            ext = (
                ".mp4"
                if self.capability == "video_generation"
                else "." + inputs.get("output_format", "png")
            )
            path = Path(inputs.get("output_path") or self.name + ext)
            outputs = [
                download(
                    v["url"],
                    (
                        path
                        if i == 0
                        else path.with_name(f"{path.stem}_{i + 1}{path.suffix}")
                    ),
                )
                for i, v in enumerate(values)
            ]
            cost = 0.0 if local else self._output_cost(job["endpoint"], outputs[0], inputs)
            data = {
                "provider": self.provider,
                "hosting_provider": "fal.ai",
                "model": job["model"],
                "operation": job["operation"],
                "output": outputs[0],
                "outputs": outputs,
                "resume_job": job,
                "request_ids": [job["request_id"]] if job.get("request_id") else [],
                "cost_status": "priced" if cost is not None else "unquoted",
                "provider_result": result,
            }
            if local:
                # Free, and its id is the gateway's, not fal's to bill.
                data.update(provider=fal_gateway.PROVIDER, hosting_provider=fal_gateway.PROVIDER,
                            gateway=fal_gateway.describe(), cost_status="free", request_ids=[],
                            local_request_ids=[job["request_id"]] if job.get("request_id") else [])
            return ToolResult(
                success=True,
                data=data,
                artifacts=outputs,
                cost_usd=cost,
                model=job["model"],
            )
        except Exception as exc:
            return ToolResult(
                success=False, error=str(exc), data={"resume_job": job} if job else {}
            )
