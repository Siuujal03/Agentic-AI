import asyncio
from typing import Any

from app.main import app
from httpx import ASGITransport, AsyncClient, Response


class HTTPXTestClient:
    def __init__(self) -> None:
        self.transport = ASGITransport(app=app)

    def request(self, method: str, url: str, **kwargs: Any) -> Response:
        async def send() -> Response:
            async with AsyncClient(
                transport=self.transport,
                base_url="http://testserver",
            ) as client:
                return await client.request(method, url, **kwargs)

        return asyncio.run(send())

    def get(self, url: str, **kwargs: Any) -> Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Response:
        return self.request("POST", url, **kwargs)

    def put(self, url: str, **kwargs: Any) -> Response:
        return self.request("PUT", url, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> Response:
        return self.request("DELETE", url, **kwargs)
