"""Tk input tracking scoped to a single authenticated admin session.

A private leading bindtag observes input before widget/class handlers. It
neither steals focus nor replaces existing shortcuts. Map notifications attach
the tag to dynamically created pages/dialogs, without counting as activity.
"""
from tkinter import TclError
from uuid import uuid4


class SessionActivityTracker:
    INPUT_EVENTS = ("<KeyPress>", "<ButtonPress>", "<MouseWheel>")

    def __init__(self, root, on_activity):
        self.root = root
        self.on_activity = on_activity
        self._access = None
        self._tag = None
        self._commands = {}
        # One root-lifetime Map binding; inert outside an authenticated login.
        self.root.bind_all("<Map>", self._on_map, add="+")

    def _walk(self, widget):
        yield widget
        for child in widget.winfo_children():
            yield from self._walk(child)

    def _attach(self, widget):
        tags = widget.bindtags()
        if self._tag not in tags:
            widget.bindtags((self._tag, *tags))

    def _on_map(self, event):
        if self._access is None:
            return
        widget = event.widget
        try:
            if widget._root() is self.root:
                self._attach(widget)
        except (AttributeError, TclError):
            # A widget may have been destroyed or may belong to Tk internals.
            pass

    def _input(self, access, tag, event):
        if self._access is not access or self._tag != tag:
            return "break"
        return self.on_activity(access)

    def start(self, access):
        self.stop()
        self._access = access
        self._tag = tag = "AdminActivity_" + uuid4().hex
        try:
            for sequence in self.INPUT_EVENTS:
                self._commands[sequence] = self.root.bind_class(
                    tag, sequence,
                    lambda event, bound=access, current_tag=tag: self._input(
                        bound, current_tag, event))
            for widget in self._walk(self.root):
                self._attach(widget)
        except Exception:
            self.stop()
            raise

    def stop(self):
        tag, self._tag = self._tag, None
        self._access = None
        if tag is None:
            return
        # Clear Tcl bindings and their registered Python callbacks. Do not
        # remove unrelated application-wide bindings.
        for sequence, command in self._commands.items():
            try:
                self.root.unbind_class(tag, sequence)
                if command:
                    self.root.deletecommand(command)
            except TclError:
                pass
        self._commands.clear()
        try:
            for widget in self._walk(self.root):
                tags = widget.bindtags()
                if tag in tags:
                    widget.bindtags(tuple(value for value in tags if value != tag))
        except TclError:
            pass
