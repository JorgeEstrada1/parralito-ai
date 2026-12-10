"""Capa de voz de EL PARRALITO AI — proveedor Voznelya.

Solo usa endpoints documentados en https://voznelya.site/docs (verificados el 10/11/2026):

    POST /v1/text-to-speech/{voice_id}   -> 202 {"id", "status": "pending"}
         body: text (req.), language_code (req.), model_id, provider, voice_settings
         export_transcript: true añade result.srt_url (verificado con una tarea real)
    GET  /v1/history/{id}                -> status pending|processing|completed|failed,
                                            progress, result.audio_url, result.srt_url, error,
                                            characters_used, credits_deducted
    GET  /v1/auth/me                     -> credit_balance
    GET  /v1/default-voices              -> voices[] (query: page_size, search)

Autenticación: cabecera `xi-api-key`. La clave se lee solo en el servidor desde
.env (VOZNELYA_API_KEY) y nunca se envía al navegador.

Nota: la herramienta "voznelya" conectada a Claude Desktop es un servidor MCP local;
el backend FastAPI no puede usarla, por eso este módulo llama a la API REST directamente.
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

import httpx  # incluido como dependencia de anthropic

DEFAULT_BASE_URL = "https://api.voznelya.site"
# Liam (voz premade de la biblioteca de Voznelya, verificada con /v1/default-voices)
DEFAULT_VOICE_ID = "TX3LPaxmHKxFdv7VOQHJ"
DEFAULT_MODEL = "eleven_multilingual_v2"
FINAL_STATUSES = {"completed", "failed"}


class VoznelyaError(Exception):
    """Error devuelto por Voznelya (mensaje apto para mostrar en la oficina)."""


def _error_message(res: httpx.Response) -> str:
    try:
        data = res.json()
    except ValueError:
        data = None
    detail = None
    if isinstance(data, dict):
        detail = data.get("detail") or data.get("error") or data.get("message")
        if isinstance(detail, (dict, list)):
            detail = str(detail)
    return f"Voznelya respondió {res.status_code}" + (f": {detail}" if detail else "")


@dataclass
class VoznelyaClient:
    api_key: str
    base_url: str = DEFAULT_BASE_URL
    voice_id: str = DEFAULT_VOICE_ID
    model_id: str = DEFAULT_MODEL
    language_code: str = "es"
    provider: str = "elevenlabs"
    export_transcript: bool = True  # SRT con marcas de tiempo reales para los subtítulos de Nico
    timeout: float = 60.0
    name: str = "voznelya"

    def _headers(self) -> dict:
        return {"xi-api-key": self.api_key}

    async def _get(self, path: str, **params) -> dict:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout) as c:
            res = await c.get(path, headers=self._headers(), params=params or None)
        if res.status_code >= 400:
            raise VoznelyaError(_error_message(res))
        return res.json()

    async def me(self) -> dict:
        return await self._get("/v1/auth/me")

    async def default_voices(self, search: str | None = None, page_size: int = 30) -> list[dict]:
        params = {"page_size": page_size}
        if search:
            params["search"] = search
        data = await self._get("/v1/default-voices", **params)
        return data.get("voices", [])

    async def create_tts(self, text: str, voice_id: str | None = None) -> dict:
        body = {
            "text": text,
            "language_code": self.language_code,
            "model_id": self.model_id,
            "provider": self.provider,
            "export_transcript": self.export_transcript,
        }
        async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout) as c:
            res = await c.post(
                f"/v1/text-to-speech/{voice_id or self.voice_id}",
                headers={**self._headers(), "Content-Type": "application/json"},
                json=body,
            )
        if res.status_code >= 400:
            raise VoznelyaError(_error_message(res))
        data = res.json()
        if not data.get("id"):
            raise VoznelyaError("Voznelya no devolvió el id de la tarea.")
        return data

    async def task(self, task_id: str) -> dict:
        return await self._get(f"/v1/history/{task_id}")

    async def wait(
        self,
        task_id: str,
        on_update: Callable[[dict], Awaitable[None]] | None = None,
        interval: float = 2.0,
        max_wait: float = 600.0,
    ) -> dict:
        """Consulta /v1/history/{id} hasta completed o failed. Llama a on_update con cada respuesta."""
        waited = 0.0
        while True:
            data = await self.task(task_id)
            if on_update:
                await on_update(data)
            if data.get("status") in FINAL_STATUSES:
                return data
            if waited >= max_wait:
                raise VoznelyaError(f"Voznelya no terminó en {int(max_wait)} s (tarea {task_id}).")
            await asyncio.sleep(interval)
            waited += interval

    async def download(self, url: str, dest: Path) -> int:
        dest.parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as c:
            # Se envía la clave solo si el audio está en el mismo dominio de la API
            headers = self._headers() if url.startswith(self.base_url) else {}
            res = await c.get(url, headers=headers)
        if res.status_code >= 400:
            raise VoznelyaError(f"No se pudo descargar el audio ({res.status_code}).")
        dest.write_bytes(res.content)
        return len(res.content)


def get_voice_provider() -> VoznelyaClient | None:
    key = os.getenv("VOZNELYA_API_KEY", "").strip()
    if not key or key.startswith("pon_tu"):
        return None
    return VoznelyaClient(
        api_key=key,
        base_url=os.getenv("VOZNELYA_BASE_URL", DEFAULT_BASE_URL).rstrip("/"),
        voice_id=os.getenv("VOZNELYA_VOICE_ID", DEFAULT_VOICE_ID) or DEFAULT_VOICE_ID,
        model_id=os.getenv("VOZNELYA_MODEL", DEFAULT_MODEL) or DEFAULT_MODEL,
        language_code=os.getenv("VOZNELYA_LANGUAGE", "es") or "es",
        export_transcript=os.getenv("VOZNELYA_EXPORT_TRANSCRIPT", "1").strip().lower() not in ("0", "false", "no"),
    )


def voice_status() -> dict:
    """Estado público (sin secretos) que la oficina muestra en el panel de Voz."""
    client = get_voice_provider()
    return {
        "provider": "voznelya",
        "configured": client is not None,
        "enabled": True,
        "wake_word": os.getenv("VOZ_WAKE_WORD", "p1p1"),
        "default_voice_id": client.voice_id if client else DEFAULT_VOICE_ID,
        "model_id": client.model_id if client else DEFAULT_MODEL,
    }
