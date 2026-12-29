"""One error format for every service: {"error": {"code", "message", "retry"}}."""
CODES = {                             # code: (HTTP status, is it worth trying again?)
    "E_LOCKED": (423, True),          # the database waits for its key
    "E_AUTH": (401, False),
    "E_VALIDATION": (422, False),
    "E_CLOCK_SKEW": (409, True),
    "E_TOO_LARGE": (413, False),
    "E_BUSY": (503, True),
    "E_MODEL": (502, True),
    "E_BLOCKED": (403, False),
    "E_NOT_FOUND": (404, False),
    "E_NOT_BUILT": (501, False),      # belongs to a later sprint
    "E_DAMAGED": (500, False),        # the database failed its check
    "E_DISK": (507, False),           # the disk is full; nothing was written
    "E_CONFIG": (500, False),         # config/jinx.yaml names something this build does not have
    "E_INTERNAL": (500, False),
}


class Fault(Exception):
    """Raise this anywhere. jinx_runtime.app turns it into the right answer."""
    def __init__(self, code, message):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message
        self.status, self.retry = CODES[code]

    def body(self, instance=None, request_id=None):
        """The problem document. Additive: `error` is unchanged, the standard members come beside it."""
        problem = {
            "type": "about:blank",                 # no public registry of these codes exists yet
            "title": self.code,
            "status": self.status,
            "detail": self.message,
            "error": {"code": self.code, "message": self.message, "retry": self.retry},
        }
        if instance:
            problem["instance"] = instance
        if request_id:
            problem["request_id"] = request_id     # the line in the log that has the traceback
        return problem


    def event(self, kind="error"):
        """The same fault as a stream or websocket event: `{"type": "error", "error": {...}}`.

        A problem document has a member called `type`, and a JINX stream event uses `type` for the
        name of the event. Splatting the one into the other silently renamed every error to
        "about:blank", which the reader then waited on forever. So streams go through here.
        """
        return {"type": kind, "error": {"code": self.code, "message": self.message, "retry": self.retry}}


def fault_from(response):
    """Turns another service's error answer back into the same Fault."""
    try:
        e = response.json()["error"]
        return Fault(e["code"], e["message"])
    except (ValueError, KeyError, TypeError):
        return Fault("E_INTERNAL", f"{response.request.url.host} answered {response.status_code}")
