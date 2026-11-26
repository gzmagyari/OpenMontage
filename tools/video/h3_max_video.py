"""fal's post-trained H3 Max and H3 Max Turbo; deliberately distinct from MiniMax H3.

In local GPU mode (OPENMONTAGE_LOCAL_FAL_URL) these clips are made on our own GPU instead, by the
open MiniMax H3 behind a fal-compatible gateway, free (tools/fal_gateway.py)."""

from tools import fal_gateway
from tools.fal_media import FalMedia


class H3MaxVideo(FalMedia):
    name = "h3_max_video"
    capability = "video_generation"
    capabilities = ["text_to_video", "image_to_video", "reference_to_video"]
    supports = dict.fromkeys(
        ["text_to_video", "image_to_video", "reference_to_video", "native_audio"], True
    )
    best_for = ["Fast H3 Max drafts and final clips with reference control"]
    # The first model is the default. Turbo since 2026-11-10: the same inputs and clip lengths as
    # H3 Max at half the price (a talking take and a cutaway clip made on both, billing events).
    # It has no reference route worth using: fal lists Turbo's at H3 Max's price with fewer
    # inputs, so a reference clip asked of the default goes to H3 Max (see FalMedia._route).
    routes = {
        "h3-max-turbo": {op: f"minimax/h3-max-turbo/{op.replace('_', '-')}"
                         for op in ("text_to_video", "image_to_video")},
        "h3-max": {op: f"minimax/h3-max/{op.replace('_', '-')}" for op in capabilities},
    }
    # fal pricing API, 2026-11-07 and 11-10 - BASE (480P) rates. Real billing events showed
    # 768P bills 1.6x the base ($0.056/s for H3 Max image-to-video, $0.028/s for Turbo), which
    # the pricing API does not surface; _billed_rate applies it, and settlement reconciles
    # against billing events regardless (lib/fal_billing.py).
    # fal's November promotion ended 2026-11-15: standard page rates from 2026-11-16
    # (480P base; 768P bills 1.6x). Settlement still reconciles to billing events.
    unit_prices = {
        "minimax/h3-max-turbo/image-to-video": 0.025,
        "minimax/h3-max-turbo/text-to-video": 0.025,
        "minimax/h3-max/image-to-video": 0.05,
        "minimax/h3-max/text-to-video": 0.05,
        # The reference route's post-promo rate is not published on the model page; kept at the
        # last known figure until a billing event shows it.
        "minimax/h3-max/reference-to-video": 0.05,
    }
    _HI_RES_MULTIPLIER = 1.6

    def _billed_rate(self, endpoint, inputs):
        rate = self.unit_prices.get(endpoint)
        if rate is None:
            return None
        resolution = str((inputs or {}).get("resolution") or "768P").upper()
        return round(rate * (1.0 if resolution == "480P" else self._HI_RES_MULTIPLIER), 4)

    def _billed_seconds(self, inputs, endpoint):
        """fal bills an H3 Max clip for the length it was asked for, in whole seconds, not for
        the file it delivers: all four 5-second clips of videos 713 and 714 were billed 5
        seconds, though each file runs 5.18 s. Counting the file (or the overrun a file may
        have) priced them at 6."""
        import math

        return math.ceil(float(self._requested_seconds(inputs, endpoint)))

    def execute(self, inputs):
        from tools.job_options import with_job_tier

        return super().execute(with_job_tier(inputs))

    def estimate_cost(self, inputs):
        from tools.job_options import with_job_tier

        inputs = with_job_tier(inputs)
        endpoint = self._route(inputs)[2]
        if fal_gateway.local_route(endpoint):
            return 0.0  # made on the local GPU gateway (tools/fal_gateway.py)
        rate = self._billed_rate(endpoint, inputs)
        if rate is None:
            return super().estimate_cost(inputs)  # keeps the quote-required refusal
        return round(rate * self._billed_seconds(inputs, endpoint), 4)

    def _output_cost(self, endpoint, output, inputs):
        rate = self._billed_rate(endpoint, inputs)
        if rate is None:
            return None
        return round(rate * self._billed_seconds(inputs, endpoint), 4)
