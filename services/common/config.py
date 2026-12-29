"""Limits come from config/jinx.yaml, so nothing has to be changed in code."""
import functools, os

import yaml


@functools.cache
def config():
    with open(os.environ.get("JINX_CONFIG", "/config/jinx.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)
