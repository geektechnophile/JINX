"""Start-up shared by the five Python services: guard first, then the self-scan, then listen."""
import contextlib, importlib, logging, os, sys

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
    logging.basicConfig(level="INFO", format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel("WARNING")
    module, function = target.split(":")
    app = getattr(importlib.import_module(module), function)()
    # Plain asyncio, because uvloop bypasses the guard. No access log, because search words are in the URLs.
    uvicorn.run(app, host="0.0.0.0", port=8000, loop="asyncio", access_log=False, log_level="warning",
                server_header=False, timeout_graceful_shutdown=5)


async def _probe_deps(spec):
    """{"url": true|false} for each URL in HEALTH_DEPS, each with a one second limit."""
    import asyncio, urllib.request

    def one(url):
        try:
            return url, urllib.request.urlopen(url, timeout=1).status == 200
        except OSError:
            return url, False

    urls = [u.strip() for u in spec.split(",") if u.strip()]
    return dict(await asyncio.gather(*(asyncio.to_thread(one, u) for u in urls)))


def make_app(name, health=dict, lifespan=None):
    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse
    from jinx_runtime.errors import Fault

    # No /docs page: it loads scripts from a website. No telemetry: FastAPI can send requests and errors to a server.
    app = FastAPI(title=name, docs_url=None, redoc_url=None, openapi_url=None,
                  telemetry=dict.fromkeys(("auto_configure", "tracing", "metrics", "logs", "operation_spans"), False),
                  lifespan=lifespan or (lambda _: contextlib.nullcontext()))

    def answer(fault):
        return JSONResponse(fault.body(), fault.status)

    @app.exception_handler(Fault)
    async def on_fault(_, e):
        return answer(e)

    @app.exception_handler(RequestValidationError)
    async def on_invalid(_, e):                   # says which field is wrong, never repeats its content
        return answer(Fault("E_VALIDATION", "; ".join(
            f"{'.'.join(str(p) for p in x['loc'][1:]) or 'body'}: {x['msg']}" for x in e.errors())))

    @app.exception_handler(Exception)
    async def on_crash(_, e):
        log.error("%s crashed: %s", name, type(e).__name__)
        return answer(Fault("E_INTERNAL", f"{name} hit an unexpected error. See: docker compose logs {name}"))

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

    return app


def not_built_app(name, sprint):
    """A sealed, healthy container whose features come in a later sprint."""
    from jinx_runtime.errors import Fault
    app = make_app(name)

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def not_yet(path: str):
        raise Fault("E_NOT_BUILT", f"The {name} service is built in Sprint {sprint}.")

    return app
