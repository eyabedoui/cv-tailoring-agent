"""Provide the agent handlers with the active workspace transport."""

from contextvars import ContextVar

import chainlit as native


active_workspace = ContextVar("active_career_workspace", default=None)


class WorkflowUI:
    Action = native.Action
    User = native.User
    password_auth_callback = staticmethod(native.password_auth_callback)
    _adapted = {"Message", "AskActionMessage", "Step", "user_session"}

    def __getattr__(self, name):
        if name in self._adapted:
            run = active_workspace.get()
            if run is None:
                raise RuntimeError("A workspace operation is required.")
            return getattr(run, name)
        raise AttributeError(name)


cl = WorkflowUI()


def publish(kind, **data):
    active_workspace.get().publish(kind, **data)
