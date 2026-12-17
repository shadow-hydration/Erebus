"""Optional binding for the native ``wizlaunch`` extension (Rust/PyO3).

If the compiled module is installed it is used as-is. If not, read-only calls
degrade to empty results and every mutating/launching call raises a clear
RuntimeError (shown in the UI) instead of crashing the whole tool at import.
"""
try:
    import wizlaunch as _native
except ImportError:  # extension not built/installed in this environment
    _native = None

AVAILABLE = _native is not None
_EMPTY = {
    "list_accounts": [],
    "get_window_config": None,
    "get_account_steam": None,
    "validate_account": None,
    "get_nickname_by_gid": None,
}


def __getattr__(name: str):
    if _native is not None:
        return getattr(_native, name)
    if name.startswith("__"):
        raise AttributeError(name)
    if name in _EMPTY:
        return lambda *a, **k: _EMPTY[name]

    def _unavailable(*a, **k):
        raise RuntimeError(
            f"wizlaunch.{name}: native module 'wizlaunch' is not installed "
            "(build it with maturin from libs/wizlaunch)"
        )
    return _unavailable
