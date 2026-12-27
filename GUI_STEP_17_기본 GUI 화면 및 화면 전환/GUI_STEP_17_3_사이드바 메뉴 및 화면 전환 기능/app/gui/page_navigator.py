"""Shared, synchronous page lifecycle. No Tk, database or auth dependencies.

The caller supplies the page factory and the shell's selection renderer.
Only a completed transition commits the route. Pages must not run a nested
event loop inside lifecycle hooks; asynchronous tasks belong to their page.
"""
import logging

logger = logging.getLogger(__name__)


class PageTransitionError(RuntimeError):
    """Target could not be shown; the previous route was restored."""

    def __init__(self):
        super().__init__("화면 전환 실패 · 다시 선택하세요.")


class PageRecoveryError(PageTransitionError):
    """Previous route could not be restored. The navigator is closed."""

    def __init__(self):
        RuntimeError.__init__(self, "화면 복구 실패 · 프로그램을 다시 실행하거나 로그인하세요.")


class PageNavigator:
    def __init__(self, navigation, create_page, show_selection):
        self.navigation = navigation
        self.create_page = create_page
        self.show_selection = show_selection
        self.pages = {}
        self.active_key = None
        self.closed = False
        self._transitioning = False

    @staticmethod
    def _safe_call(method):
        try:
            method()
        except Exception as exc:
            # Keep raw exception messages (possible business data) out of logs.
            logger.warning("Page cleanup failed: %s", type(exc).__name__)

    def _discard(self, key):
        page = self.pages.pop(key, None)
        if page is not None:
            self._safe_call(page.on_close)
            self._safe_call(page.destroy)

    def show(self, key):
        spec = self.navigation.resolve(key)
        if self.closed or self._transitioning or key == self.active_key:
            return False
        self._transitioning = True
        try:
            return self._switch(spec)
        finally:
            self._transitioning = False

    def _switch(self, spec):
        key = spec.key
        old_key = self.active_key
        old = self.pages.get(old_key)
        new = key not in self.pages
        # Factory failures must not hide or alter the active view.
        try:
            if new:
                self.pages[key] = self.create_page(spec)
        except Exception as exc:
            raise PageTransitionError() from exc

        target = self.pages[key]
        old_hide_attempted = False
        target_show_attempted = False
        try:
            if old is not None:
                old_hide_attempted = True
                old.on_hide()
                old.grid_remove()
            target.grid(row=0, column=0, sticky="nsew")
            target_show_attempted = True
            target.on_show()
            self.show_selection(spec)
        except Exception as exc:
            # A partially displayed target must not remain cached. If the
            # failure occurred before touching a cached target, retain it.
            try:
                if target_show_attempted:
                    self._safe_call(target.on_hide)
                target.grid_remove()
                if new or old is None or target_show_attempted:
                    self._discard(key)
                if old_hide_attempted:
                    old.grid(row=0, column=0, sticky="nsew")
                    old.on_show()
                    self.show_selection(self.navigation.resolve(old_key))
            except Exception as rollback_error:
                self.close()
                raise PageRecoveryError() from rollback_error
            raise PageTransitionError() from exc

        self.active_key = key
        self.navigation.select(key)
        return True

    def close(self):
        """Stop the visible page, close all cached pages, and destroy once."""
        if self.closed:
            return
        self.closed = True
        active = self.pages.get(self.active_key)
        self.active_key = None
        if active is not None:
            self._safe_call(active.on_hide)
        for key in tuple(self.pages):
            self._discard(key)
