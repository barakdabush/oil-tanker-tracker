"""The repository is public: a key written in the code can be used by anyone."""

import re
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[2]
_KEY = re.compile(r"""["'][0-9a-fA-F]{40}["']""")  # aisstream keys look like this


def test_no_key_is_written_in_the_code():
    files = [path for path in _BACKEND.rglob("*.py") if not {"venv", ".venv", "node_modules"} & set(path.parts)]
    assert files
    assert [str(path.relative_to(_BACKEND)) for path in files if _KEY.search(path.read_text(encoding="utf-8"))] == []
