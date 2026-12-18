"""Default Liquid Foundation Model used by this demo."""

# Official Liquid AI MLX 4-bit build of LFM2.5-2.6B for Apple Silicon.
# ~1.47 GB weights; fits comfortably in ~8 GB unified memory with context.
# Same LFM2.5 tool-call tokens (<|tool_call_start|>/end) as the previous
# LFM2.5-1.2B-Instruct default. LFM3-1.7B is newer and similar-size but is
# not used here yet: stock mlx-lm releases do not load it, and LFM3 defaults
# to a different (XML) tool-call format.
DEFAULT_MODEL_NAME = "LiquidAI/LFM2.5-2.6B-MLX-4bit"
