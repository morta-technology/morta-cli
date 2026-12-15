import importlib.resources
import json

_DEV_VERSION = "0.0.0.dev0"


def _read_version() -> str:
    build_info = importlib.resources.files(__package__) / "_build_info.json"
    if not build_info.is_file():
        return _DEV_VERSION
    return str(json.loads(build_info.read_text(encoding="utf-8"))["version"])


__version__ = _read_version()
USER_AGENT = f"morta-cli/{__version__}"
