from pathlib import Path
import importlib.util


def _load_model_module():
    model_path = (
        Path(__file__).resolve().parents[1] / "src" / "mlx_lfm_demo" / "model.py"
    )
    spec = importlib.util.spec_from_file_location("mlx_lfm_demo_model", model_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_default_model_is_lfm3_17b_mlx_4bit():
    """Keep the default on Liquid's LFM3 MLX 4-bit 1.7B build (~0.97 GB)."""
    module = _load_model_module()
    assert module.DEFAULT_MODEL_NAME == "LiquidAI/LFM3-1.7B-MLX-4bit"


def test_minicpm5_alias_and_backend_resolution():
    module = _load_model_module()
    assert module.MINICPM5_MODEL_NAME == "openbmb/MiniCPM5-2B-MLX"
    assert module.resolve_model_name("minicpm5") == module.MINICPM5_MODEL_NAME
    assert module.resolve_model_name("minicpm5-2b") == module.MINICPM5_MODEL_NAME
    assert module.resolve_backend(module.DEFAULT_MODEL_NAME) == "mlx-vlm"
    assert module.resolve_backend(module.MINICPM5_MODEL_NAME) == "mlx-lm"
    assert (
        module.resolve_backend(module.DEFAULT_MODEL_NAME, backend="mlx-lm") == "mlx-lm"
    )
