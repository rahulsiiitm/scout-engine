from pathlib import Path

from scout_engine.config import load_yaml

ROOT = Path(__file__).parents[1]


def _leaf_names(node):
    for key, value in node.items():
        if isinstance(value, dict):
            yield from _leaf_names(value)
        else:
            yield key


def test_every_source_setting_is_read_by_the_code():
    """A setting nobody reads looks like a control and does nothing."""
    code = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "src").rglob("*.py"))
    unread = [name for name in _leaf_names(load_yaml(ROOT / "config" / "sources.yaml"))
              if name != "version" and f'"{name}"' not in code]
    assert unread == []
