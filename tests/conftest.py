"""Suite-wide defaults.

``FORGE_AUTH`` defaults to ``required`` in the product — a deployment that
upgrades into having authentication gets it rather than silently continuing
without. The suite turns it **off** here so that the several hundred tests
written before authentication existed keep exercising what they were written
to exercise, rather than every one of them growing a login.

Authentication itself is tested where it should be: ``test_auth.py`` sets
``FORGE_AUTH=required`` explicitly and drives the real gate, including that
the exemption list is exactly what it claims to be.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _auth_off_by_default(monkeypatch, request):
    if request.node.get_closest_marker("auth"):
        return                      # the test sets FORGE_AUTH itself
    monkeypatch.setenv("FORGE_AUTH", "off")
