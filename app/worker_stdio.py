"""Unicode-safe diagnostics for packaged Windows worker processes."""
import sys


def configure_worker_text_streams():
    # Frozen interpreters can retain a legacy code page despite PYTHONUTF8 /
    # PYTHONIOENCODING in the child environment. Match the UTF-8 pipe reader.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="backslashreplace")
        except (OSError, ValueError, TypeError):
            try:
                reconfigure(errors="backslashreplace")
            except (OSError, ValueError, TypeError):
                pass
