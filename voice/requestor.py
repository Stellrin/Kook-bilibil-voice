import aiohttp


class VoiceRequestor:
    def __init__(self, token: str, timeout: int = 15):
        self.token = token
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            headers = {"Authorization": f"Bot {self.token}"}
            self._session = aiohttp.ClientSession(headers=headers, timeout=self.timeout)
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    async def request(self, method, api, **kwargs):
        url = f"https://www.kookapp.cn/api/v3/{api}"
        session = await self._get_session()

        async with session.request(method, url, **kwargs) as response:
            text = await response.text()
            if response.status >= 400:
                raise RuntimeError(f"KOOK API HTTP {response.status}: {text}")
            try:
                payload = await response.json()
            except aiohttp.ContentTypeError as exc:
                raise RuntimeError(f"KOOK API returned non-JSON response: {text}") from exc

        if payload.get("code") != 0:
            raise RuntimeError(payload.get("message") or payload)
        return payload.get("data")

    async def join(self, cid):
        return await self.request("POST", "voice/join", json={"channel_id": cid})

    async def leave(self, cid):
        return await self.request("POST", "voice/leave", json={"channel_id": cid})

    async def list(self):
        return await self.request("GET", "voice/list")

    async def keep_alive(self, cid):
        return await self.request("POST", "voice/keep-alive", json={"channel_id": cid})
