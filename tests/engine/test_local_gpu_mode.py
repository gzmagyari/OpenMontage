"""Local GPU mode in the engine: the one private address a tool call may name, the GPU line that
makes one thing at a time across every job, the drop of a stopped video's waiting calls, and the
director's limits. tools/fal_gateway.py is tested in tests/tools/test_fal_gateway.py."""

from __future__ import annotations

import asyncio

import pytest

from engine.sandbox import netcheck
from tools import fal_gateway

# An address literal, so that no test needs a name lookup: host.docker.internal is this from
# inside the engine's container.
GATEWAY = "http://192.168.65.254:8765"


@pytest.fixture()
def local(monkeypatch):
    monkeypatch.setenv(fal_gateway.URL_ENV, GATEWAY)
    return GATEWAY


# -- the address rule -------------------------------------------------------------------------------
def test_the_gateway_is_the_one_private_address_a_tool_call_may_name(local):
    asyncio.run(netcheck.check_public_urls({"resume_job": {
        "status_url": f"{GATEWAY}/minimax/h3/image-to-video/requests/r1/status",
        "response_url": f"{GATEWAY}/minimax/h3/image-to-video/requests/r1"}}))
    for refused in ("http://192.168.65.254:8766/x", "https://192.168.65.254:8765/x", "http://192.168.65.254/x",
                    "http://127.0.0.1:8765/x", "http://127.0.0.1:8080/v1/jobs", "http://10.0.0.1/x.png"):
        with pytest.raises(netcheck.AddressRefused):
            asyncio.run(netcheck.check_public_urls({"image_url": refused}))


def test_unset_the_gateways_address_is_refused_like_any_private_one():
    with pytest.raises(netcheck.AddressRefused):
        asyncio.run(netcheck.check_public_urls({"video_url": f"{GATEWAY}/files/outputs/r1/clip.mp4"}))
