"""Method entry points and the files they use."""
from importlib.util import find_spec

from .core import FRAMEWORKS, ROOT, SOURCE_DIR


_SHARED_IMPLEMENTATION = ("pipeline.py", "model.py")
_INDEX_IMPLEMENTATION = (*_SHARED_IMPLEMENTATION, "docs.py")
_INDEX_PROMPTS = ("base.md", "common.md", "version.md")

MODES = {
    "base": {
        "module": "src.mode_base", "docs": False, "frameworks": FRAMEWORKS,
        "prompts": ("base.md",),
        "implementation": ("mode_base.py", *_SHARED_IMPLEMENTATION),
    },
    "link": {
        "module": "src.mode_link", "docs": False, "frameworks": FRAMEWORKS,
        "prompts": ("link.md",),
        "implementation": ("mode_link.py", *_SHARED_IMPLEMENTATION),
    },
    "index": {
        "module": "src.mode_index", "docs": True, "frameworks": FRAMEWORKS,
        "prompts": ("index.md", *_INDEX_PROMPTS),
        "implementation": ("mode_index.py", *_INDEX_IMPLEMENTATION),
    },
    "mcpfix": {
        "module": "src.mode_mcpfix", "docs": True, "frameworks": FRAMEWORKS,
        "prompts": ("mcpfix.md", *_INDEX_PROMPTS),
        "implementation": ("mode_mcpfix.py", *_INDEX_IMPLEMENTATION),
    },
}


def available_modes() -> tuple[str, ...]:
    return tuple(name for name, spec in MODES.items()
                 if find_spec(spec["module"]) is not None
                 and all((SOURCE_DIR / p).is_file() for p in spec["implementation"])
                 and all((ROOT / "prompts" / p).is_file() for p in spec["prompts"]))


def mode_spec(mode: str) -> dict:
    if mode not in available_modes():
        raise ValueError(f"执行模式不可用或已移除: {mode}")
    return MODES[mode]
