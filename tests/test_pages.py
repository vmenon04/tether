"""The pages that remain after experiments were retired: the public privacy page."""

from __future__ import annotations

import httpx


async def test_privacy_page_has_no_private_links_or_scripts(api: httpx.AsyncClient) -> None:
    page = (await api.get("/privacy")).text
    assert "<script" not in page
    assert "/experiments" not in page
    assert "/today" not in page
