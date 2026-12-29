from agent.api import create_app
from jinx_runtime.app import run


if __name__ == "__main__":
    run("agent.api:create_app")
