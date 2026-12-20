"""mlx-lfm-demo package.

Keep this module light so ``import mlx_lfm_demo.tools`` / golden scripts do not
eagerly load the chat CLI (and MLX).
"""

__all__ = ["main"]


def __getattr__(name: str):
    if name == "main":
        from .main import main

        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
