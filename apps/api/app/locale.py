from contextvars import ContextVar

current_locale: ContextVar[str] = ContextVar("current_locale", default="zh-CN")


def ui_language_name() -> str:
    locale = current_locale.get().lower()
    if locale.startswith("zh"):
        return "简体中文"
    if locale.startswith("en"):
        return "English"
    return current_locale.get()
