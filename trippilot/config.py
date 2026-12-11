"""Configuration. Resource names come from SSM, never hardcoded."""
from __future__ import annotations

import functools
import os
from pathlib import Path

import boto3
from botocore.config import Config

REGION = "us-west-2"
SSM_PREFIX = "/app/workshop/trippilot"
MODEL_ID = os.getenv("TRIPPILOT_MODEL_ID", "global.anthropic.claude-sonnet-5-5")
DEMO_TRAVELER_ID = "TRV-03"
APP_TAG = "trippilot-gitex"
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(__file__).resolve().parent / "data"
STATE_FILE = Path(os.getenv("TRIPPILOT_STATE_FILE", str(ROOT / ".state" / "state.json")))
BOTO_CONFIG = Config(region_name=REGION, retries={"max_attempts": 8, "mode": "adaptive"})


def client(service: str):
    return boto3.client(service, region_name=REGION, config=BOTO_CONFIG)


def resource(service: str):
    return boto3.resource(service, region_name=REGION, config=BOTO_CONFIG)


@functools.lru_cache(maxsize=None)
def ssm_param(name: str) -> str:
    """Read /app/workshop/trippilot/<name>. An env var TRIPPILOT_<NAME> overrides it."""
    env = os.getenv("TRIPPILOT_" + name.upper().replace("-", "_"))
    if env:
        return env
    return client("ssm").get_parameter(Name=f"{SSM_PREFIX}/{name}")["Parameter"]["Value"]
