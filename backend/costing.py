"""Published Cloudflare Workers AI rate estimates (USD); refresh rates before release."""
import math

from backend.domain.models import GenerationRequest

# Pricing source checked 2026-12-04. Rates are USD per 512x512 tile.
PRICING_VERSION = "cloudflare-workers-ai-2026-12-04"
FLUX1_TILE_MICROUSD = 53  # $0.0000528, rounded up to whole microdollars
FLUX1_STEP_MICROUSD = 106  # $0.0001056 per configured step
FLUX2_INPUT_TILE_MICROUSD = 59  # $0.000059
FLUX2_OUTPUT_TILE_MICROUSD = 287  # $0.000287
FLUX1_STEPS = 4


def estimate_cloudflare_microusd(request: GenerationRequest, provider: str) -> int:
    """Estimate image inference cost; excludes AWS, taxes, retries, and price changes."""
    if provider != "cloudflare":
        return 0
    tiles = math.ceil(request.width / 512) * math.ceil(request.height / 512)
    if request.model == "flux-1-schnell":
        # Published rate is per output tile plus per image diffusion step.
        return tiles * (FLUX1_TILE_MICROUSD + FLUX1_STEPS * FLUX1_STEP_MICROUSD)
    if request.model == "flux-2-klein-4b":
        # The source upload may be larger than the requested output. Reserve for
        # the configured maximum 2048x2048 input and the requested output size.
        maximum_input_tiles = 16
        return maximum_input_tiles * FLUX2_INPUT_TILE_MICROUSD + tiles * FLUX2_OUTPUT_TILE_MICROUSD
    return 0
