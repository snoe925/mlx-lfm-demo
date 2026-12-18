from pathlib import Path
import importlib.util


def test_default_model_is_lfm25_26b_mlx_4bit():
    """Keep the default on the official Liquid MLX 4-bit 2.6B build (~1.47 GB)."""
    model_path = (
        Path(__file__).resolve().parents[1] / "src" / "mlx_lfm_demo" / "model.py"
    )
    spec = importlib.util.spec_from_file_location("mlx_lfm_demo_model", model_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.DEFAULT_MODEL_NAME == "LiquidAI/LFM2.5-2.6B-MLX-4bit"
