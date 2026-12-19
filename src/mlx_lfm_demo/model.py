"""Default Liquid Foundation Model used by this demo."""

# Official Liquid AI MLX 4-bit build of LFM3-1.7B for Apple Silicon.
# ~0.97 GB weights; fits comfortably in ~8 GB unified memory with context.
# Liquid's on-device MLX docs route LFM3 through mlx-vlm (not mlx-lm).
# Tool calls use XML / qwen3_coder style (<tool_call>/<function=/<parameter=).
DEFAULT_MODEL_NAME = "LiquidAI/LFM3-1.7B-MLX-4bit"

# Liquid-recommended sampling for LFM3 text via mlx_vlm.generate.
DEFAULT_TEMPERATURE = 0.1
DEFAULT_TOP_K = 50
DEFAULT_REPETITION_PENALTY = 1.1
DEFAULT_MAX_TOKENS = 2048
