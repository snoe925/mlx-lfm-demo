"""Default checkpoints and sampling knobs for this demo."""

from __future__ import annotations

# Official Liquid AI MLX 4-bit build of LFM3-1.7B for Apple Silicon.
# ~0.97 GB weights; fits comfortably in ~8 GB unified memory with context.
# Liquid's on-device MLX docs route LFM3 through mlx-vlm (not mlx-lm).
# Tool calls use XML / qwen3_coder style (<tool_call>/<function=/<parameter=).
DEFAULT_MODEL_NAME = "LiquidAI/LFM3-1.7B-MLX-4bit"

# Official OpenBMB MiniCPM5-2B MLX 4-bit (~1.42 GB). Loaded via mlx-lm (>=0.31).
# Tool calls use MiniCPM XML: <function name="..."><param name="...">...</param></function>
# (optional <think>...</think>; CDATA for multi-line / special chars).
MINICPM5_MODEL_NAME = "openbmb/MiniCPM5-2B-MLX"

BACKEND_MLX_VLM = "mlx-vlm"
BACKEND_MLX_LM = "mlx-lm"

MODEL_ALIASES = {
    "lfm3": DEFAULT_MODEL_NAME,
    "lfm3-1.7b": DEFAULT_MODEL_NAME,
    "minicpm5": MINICPM5_MODEL_NAME,
    "minicpm5-2b": MINICPM5_MODEL_NAME,
    "minicpm": MINICPM5_MODEL_NAME,
}

# Liquid-recommended sampling for LFM3 text via mlx_vlm.generate.
# A normal turn ends when the model stops, a complete tool call is ready,
# or the wall-clock limit is hit. Token ceilings stay at the checkpoint
# context so time, not a leftover 2048/16384 cap, is what stops a long answer.
DEFAULT_TEMPERATURE = 0.1
DEFAULT_TOP_K = 50
DEFAULT_REPETITION_PENALTY = 1.1
# Hugging Face config.json max_position_embeddings for LFM3-1.7B-MLX-4bit.
DEFAULT_CONTEXT_TOKENS = 262144
DEFAULT_MAX_TOKENS = DEFAULT_CONTEXT_TOKENS

# OpenBMB-recommended MiniCPM5-2B Think mode (mlx-lm).
MINICPM_TEMPERATURE = 1.0
MINICPM_TOP_P = 0.95
# Hugging Face config.json max_position_embeddings for MiniCPM5-2B-MLX.
MINICPM_CONTEXT_TOKENS = 131072
MINICPM_MAX_TOKENS = MINICPM_CONTEXT_TOKENS

# Generous per-turn wall clock. Both backends share this default.
DEFAULT_TURN_TIMEOUT_SECONDS = 15 * 60


def resolve_model_name(model_name: str | None = None) -> str:
    """Map CLI aliases to HF repo ids; default to LFM3."""
    if not model_name:
        return DEFAULT_MODEL_NAME
    key = model_name.strip()
    return MODEL_ALIASES.get(key.lower(), key)


def resolve_backend(model_name: str, backend: str | None = None) -> str:
    """Pick mlx-vlm (LFM3) or mlx-lm (MiniCPM5) unless overridden."""
    if backend:
        normalized = backend.strip().lower()
        if normalized in (BACKEND_MLX_VLM, BACKEND_MLX_LM):
            return normalized
        raise ValueError(
            f"unknown backend {backend!r}; expected {BACKEND_MLX_VLM!r} or {BACKEND_MLX_LM!r}"
        )
    lowered = model_name.lower()
    if "minicpm" in lowered:
        return BACKEND_MLX_LM
    return BACKEND_MLX_VLM
