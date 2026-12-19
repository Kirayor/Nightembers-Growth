"""Best-effort report snapshots, never for gameplay state or receipts."""
import os
from pathlib import Path


def write_snapshot(path, text):
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.tmp-' + str(os.getpid()))
        temporary.write_text(text, encoding='utf8')
        temporary.replace(path)
    except OSError as exc:
        # A Windows reader can temporarily deny replacement. Keep the previous
        # complete report and try the latest sample on the next ordinary tick.
        return str(exc)
    return None
