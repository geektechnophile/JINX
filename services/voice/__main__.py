from jinx_runtime.app import run

from voice.api import create_app


if __name__ == "__main__":
    run("voice.__main__:create_app")
