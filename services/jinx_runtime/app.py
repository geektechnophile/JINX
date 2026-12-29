"""Start-up shared by the five Python services: guard first, then the self-scan, then listen."""
import contextlib, importlib, json, logging, os, sys, time

from jinx_runtime.netguard import install_network_guard

log = logging.getLogger("jinx")


def run(target):
    """target is "module:function". Used by every `python -m <service>`."""
    install_network_guard()                       # before any other import, so nothing slips past it
    from jinx_runtime import config, modules, secretscan, settings
    if hits := secretscan.scan(["/app", "/config"]):
        sys.exit("Refusing to start. FOUND: " + ", ".join(hits))
    # The manifests are the shape of the stack: a provider that is missing is a message here,
    # at startup, not a 500 in the middle of an answer.
    if problems := modules.check():
        sys.exit("Refusing to start:\n  " + "\n  ".join(problems))
    # The environment and the config file are checked before anything listens. Every problem is
    # printed at once, in the words of the file that has to change, and the exit code is 1, so
    # compose restarts it instead of leaving a half-configured service answering questions.
    if problems := [f"env: {p}" for p in settings.problems()] + [f"config: {p}" for p in config.problems()]:
        sys.exit("Refusing to start:\n  " + "\n  ".join(problems))
    import uvicorn
    from jinx_runtime import logs

    module, function = target.split(":")
    logs.setup(module.split(".")[0])              # every line says which service wrote it
    app = getattr(importlib.import_module(module), function)()
    # Plain asyncio, because uvloop bypasses the guard. No access log, because search words are in the URLs.
    uvicorn.run(app, host="0.0.0.0", port=8000, loop="asyncio", access_log=False, log_level="warning",
                server_header=False, timeout_graceful_shutdown=5)


async def _probe_deps(spec, timeout=1.0):
    """{"url": true|false} for each URL in HEALTH_DEPS, each with a one second limit."""
    import asyncio, urllib.request

    def one(url):
        try:
            return url, urllib.request.urlopen(url, timeout=timeout).status == 200
        except OSError:
            return url, False

    urls = [u.strip() for u in spec.split(",") if u.strip()]
    return dict(await asyncio.gather(*(asyncio.to_thread(one, u) for u in urls)))


class RequestLog:
    """One JSON line per request, with an id that crosses services, wrapped around the app.

    Written as a plain ASGI middleware on purpose: Starlette's `@app.middleware("http")` runs the
    app in a task of its own, and a streaming answer (the brain's answers arrive token by token)
    then waits on it. This sits in front of the app and only watches the messages go by, so a
    stream is still a stream.
    """

    def __init__(self, app, name):
        self.app, self.name = app, name

    def __getattr__(self, item):                          # .state, .routes, .add_api_route, and the rest
        return getattr(self.app, item)

    async def __call__(self, scope, receive, send):
        from jinx_runtime import logs
        if scope["type"] != "http":                       # websockets and the lifespan pass through
            return await self.app(scope, receive, send)
        rid = ""
        for key, value in scope.get("headers") or ():
            if key == b"x-request-id":
                rid = value.decode("latin-1").strip()[:64]
        rid = rid or logs.new_id()
        token = logs.request_id.set(rid)
        started_at = time.monotonic()
        status = 500

        started = False

        async def watch(message):
            nonlocal status, started
            if message["type"] == "http.response.start":
                status, started = message["status"], True
                message.setdefault("headers", [])
                message["headers"] = [(k, v) for k, v in message["headers"] if k.lower() != b"x-request-id"]
                message["headers"].append((b"x-request-id", rid.encode("latin-1")))
            await send(message)

        try:
            await self.app(scope, receive, watch)
        except Exception as e:
            # Starlette answers a crash that its own middleware caught (our handler wrote the
            # problem document) and then re-raises so the server logs it. The log line is ours, so
            # the re-raise is swallowed here instead of printed twice as a bare traceback.
            if not started:
                from jinx_runtime.errors import Fault
                body = Fault("E_INTERNAL", f"{self.name} hit an unexpected error. "
                                           f"See: docker compose logs {self.name}").body(request_id=rid)
                status, started = 500, True
                await send({"type": "http.response.start", "status": 500, "headers": [
                    (b"content-type", b"application/problem+json"),
                    (b"x-request-id", rid.encode("latin-1"))]})
                await send({"type": "http.response.body", "body": json.dumps(body).encode()})
                log.error("unhandled", exc_info=e, extra={"fields": {"path": scope.get("path", "")}})
            else:
                log.error("unhandled after the answer started", exc_info=e,
                          extra={"fields": {"path": scope.get("path", "")}})
        finally:
            path = scope.get("path", "")
            if path not in ("/healthz", "/readyz"):       # probed every 15 s; it would be all log
                log.info("request", extra={"fields": {"method": scope.get("method", ""), "path": path,
                                                      "status": status, "ms": int((time.monotonic() - started_at) * 1000)}})
            logs.request_id.reset(token)


def make_app(name, health=dict, lifespan=None):
    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse
    from jinx_runtime import logs
    from jinx_runtime.errors import Fault

    # No /docs page: it loads scripts from a website. No telemetry: FastAPI can send requests and errors to a server.
    # Typed as Any for mypy: this build of FastAPI accepts the dict, but its stub declares a
    # TelemetryConfig. The dict is what turns every outbound telemetry switch off.
    app = FastAPI(title=name, docs_url=None, redoc_url=None, openapi_url=None,
                  telemetry=dict.fromkeys(("auto_configure", "tracing", "metrics", "logs", "operation_spans"),
                                          False),  # type: ignore[arg-type]
                  lifespan=lifespan or (lambda _: contextlib.nullcontext()))

    def answer(fault, request=None):
        """The problem document, as application/problem+json, with the id of the line that has the details."""
        rid = logs.request_id.get()
        return JSONResponse(fault.body(instance=request.url.path if request else None, request_id=rid),
                            fault.status, media_type="application/problem+json")

    @app.exception_handler(Fault)
    async def on_fault(request, e):
        return answer(e, request)

    @app.exception_handler(RequestValidationError)
    async def on_invalid(request, e):              # says which field is wrong, never repeats its content
        return answer(Fault("E_VALIDATION", "; ".join(
            f"{'.'.join(str(p) for p in x['loc'][1:]) or 'body'}: {x['msg']}" for x in e.errors())), request)

    @app.exception_handler(Exception)
    async def on_crash(request, e):
        # The traceback goes to the log, with the request id that the client was given. The client
        # gets a sentence: no paths, no versions, no stack.
        log.error("%s crashed", name, exc_info=e)
        return answer(Fault("E_INTERNAL", f"{name} hit an unexpected error. See: docker compose logs {name}"), request)

    @app.get("/healthz")
    async def healthz():
        """Own health is what decides the exit code; the neighbours are reported, never enforced.

        A container that goes unhealthy because a dependency restarted would be restarted too, and
        the whole stack would flap. HEALTH_DEPS therefore informs the reader (doctor, a person,
        scripts) and nothing else.
        """
        body = {"service": name, "ok": True, **health()}
        if deps := os.environ.get("HEALTH_DEPS"):
            body["deps"] = await _probe_deps(deps)
        return body

    @app.get("/readyz")
    async def readyz():
        """Ready means: this process can answer *and* the things it cannot work without answer.

        The difference from /healthz is on purpose. /healthz is what Docker restarts on, so it must
        stay true when a neighbour blinks, or the stack flaps. /readyz is what a person or a
        scheduler reads before sending work: 200 when every dependency answered, 503 with the list
        of which did not, so a failed check says where to look.
        """
        body = {"service": name, "ok": True, "deps": {}}
        if deps := os.environ.get("HEALTH_DEPS"):
            body["deps"] = await _probe_deps(deps)
            body["ok"] = all(body["deps"].values())
        if not body["ok"]:
            body["problem"] = Fault("E_BUSY", f"{name} is up, but "
                                              f"{', '.join(u for u, ok in body['deps'].items() if not ok)} "
                                              "did not answer").body()
        return JSONResponse(body, 200 if body["ok"] else 503)

    # Around the app, not inside it: adding a Starlette middleware to this FastAPI build costs the
    # streaming routes their first byte (measured: /v1/chat stopped answering). The wrapper delegates
    # every attribute, so the object a service exports still behaves like the app it wraps.
    return RequestLog(app, name)


def not_built_app(name, sprint):
    """A sealed, healthy container whose features come in a later sprint."""
    from jinx_runtime.errors import Fault
    app = make_app(name)

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def not_yet(path: str):
        raise Fault("E_NOT_BUILT", f"The {name} service is built in Sprint {sprint}.")

    return app
