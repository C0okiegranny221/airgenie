"""A tiny publish/subscribe bus, so code running in worker threads (tool calls during a turn) can tell the live
console about a change without knowing about asyncio or sockets. The server subscribes once at start-up."""
import threading

_listeners: list = []
_lock = threading.Lock()


def subscribe(fn) -> None:
    with _lock:
        if fn not in _listeners:
            _listeners.append(fn)


def unsubscribe(fn) -> None:
    with _lock:
        if fn in _listeners:
            _listeners.remove(fn)


def emit(kind: str, payload: dict) -> None:
    """Call every listener with (kind, payload). A failing listener never breaks the caller's turn."""
    with _lock:
        listeners = list(_listeners)
    for fn in listeners:
        try:
            fn(kind, payload)
        except Exception as e:  # noqa: BLE001
            print(f"[ops event listener failed: {type(e).__name__}: {e}]")
