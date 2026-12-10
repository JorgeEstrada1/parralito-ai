"""Conectores de fuentes de tendencias para Radar AI.

Solo fuentes oficiales y gratuitas, consultadas con URLs construidas por el servidor
(nunca por texto recibido de internet o del usuario), con tiempo límite, tamaño máximo,
reintentos limitados y caché en SQLite.

Fuentes verificadas el 10/11/2026:
- Google Trends «Trending now» RSS (exportación oficial documentada en
  https://support.google.com/trends/answer/3076011), país BO. Sin clave.
- Wikipedia en español: artículos más leídos del día (API de análisis de Wikimedia,
  /metrics/pageviews/top). Sin clave. Datos con ~1 día de retraso.
- YouTube Data API v3 videos.list chart=mostPopular regionCode=BO (1 unidad de cuota por
  llamada). Requiere YOUTUBE_API_KEY gratuita de Google Cloud.
- Calendario local de fechas especiales (lista mantenida en el código; no es una tendencia).
No disponibles de forma automática y autorizada: TikTok Creative Center (sin API pública;
la Research API es solo para investigación sin fines de lucro) e Instagram (la API oficial
no ofrece tendencias). Para esas plataformas se registran enlaces manuales.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlencode, urlparse

import logging

import httpx

logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx no registra URLs en la consola

USER_AGENT = "EL-PARRALITO-AI-Radar/1.0 (herramienta local de tendencias para una tienda en Tarija)"
# Contacto (correo o web) que exige la política de User-Agent de Wikimedia. Lo escribe el usuario en el panel
# de Radar o en RADAR_CONTACT; solo se envía a Wikimedia. Sin él, Wikimedia responde 403.
CONTACT = {"value": os.getenv("RADAR_CONTACT", "").strip()}
CONTACT_RE = re.compile(r"^(https?://[A-Za-z0-9.-]+(?:/[A-Za-z0-9._~/%-]*)?|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})$")


def valid_contact(value: str) -> bool:
    return bool(value) and len(value) <= 120 and bool(CONTACT_RE.match(value))


def contact_user_agent() -> str:
    return f"EL-PARRALITO-AI-Radar/1.0 ({CONTACT['value']}) python-httpx/{httpx.__version__}"


ALLOWED_HOSTS = {"trends.google.com", "wikimedia.org", "www.googleapis.com"}
TIMEOUT = httpx.Timeout(15.0, connect=10.0)
MAX_BYTES = 2 * 1024 * 1024
CACHE_HOURS = 3
RETRY_DELAY = 2.0

SOURCES = [
    {"id": "google_trends_bo", "name": "Google Trends · Bolivia", "platform": "Google Trends", "kind": "auto",
     "docs": "https://support.google.com/trends/answer/3076011",
     "terms": "Exportación RSS oficial de «Trending now». Volumen de búsquedas aproximado por rangos (p. ej. 500+). Se consulta como máximo cada 3 h."},
    {"id": "wikipedia_es", "name": "Wikipedia en español · más leídos", "platform": "Wikipedia", "kind": "auto", "needs_contact": True,
     "docs": "https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/",
     "terms": "API pública de Wikimedia. Visitas reales del día anterior. Interés general hispanohablante, no exclusivo de Bolivia. Su política exige un contacto (correo o web) en el User-Agent."},
    {"id": "youtube_bo", "name": "YouTube · populares y búsquedas temáticas", "platform": "YouTube", "kind": "key", "env": "YOUTUBE_API_KEY",
     "docs": "https://developers.google.com/youtube/v3/determine_quota_cost",
     "terms": "YouTube Data API v3 con la cuota gratuita (10.000 unidades diarias, sin facturación). Cada investigación: lista oficial "
              "de populares en Bolivia (1 unidad) + búsquedas temáticas de videos cortos (100 unidades cada una) + estadísticas (1 unidad "
              "por cada 50 videos). Límite propio diario configurable; resultados guardados 20 h para no repetir búsquedas. Los datos de "
              "YouTube se borran a los 30 días. Sujeto a los Términos de YouTube."},
    {"id": "calendar_bo", "name": "Calendario de fechas especiales", "platform": "Calendario", "kind": "local",
     "docs": None,
     "terms": "Fechas comerciales y feriados de Bolivia y Tarija mantenidos localmente. Son oportunidades, no tendencias. Verifica los feriados oficiales del año."},
    {"id": "tiktok", "name": "TikTok Creative Center", "platform": "TikTok", "kind": "manual",
     "docs": "https://developers.tiktok.com/doc/about-research-api/",
     "terms": "Sin API pública de tendencias. La Research API es solo para investigación sin fines de lucro. Registra enlaces manualmente."},
    {"id": "instagram", "name": "Instagram Reels", "platform": "Instagram", "kind": "manual",
     "docs": "https://developers.facebook.com/docs/instagram-platform",
     "terms": "La API oficial no ofrece tendencias. Registra enlaces manualmente."},
]
SOURCE_BY_ID = {s["id"]: s for s in SOURCES}


class SourceError(Exception):
    """Fallo de una fuente (mensaje sin secretos)."""


def make_client() -> httpx.AsyncClient:
    # Las pruebas reemplazan esta función por un cliente con transporte simulado
    return httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=False)


def _check_url(url: str) -> None:
    u = urlparse(url)
    if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
        raise SourceError("URL de fuente no permitida.")


GOOGLE_REASONS = {
    "quotaExceeded": "Cuota diaria gratuita de YouTube agotada (se renueva a medianoche, hora del Pacífico).",
    "dailyLimitExceeded": "Cuota diaria gratuita de YouTube agotada (se renueva a medianoche, hora del Pacífico).",
    "rateLimitExceeded": "YouTube limitó temporalmente las consultas.",
    "keyInvalid": "La clave de YouTube no es válida.",
    "API_KEY_INVALID": "La clave de YouTube no es válida.",
    "accessNotConfigured": "YouTube Data API v3 no está habilitada en el proyecto de Google Cloud.",
    "SERVICE_DISABLED": "YouTube Data API v3 no está habilitada en el proyecto de Google Cloud.",
    "API_KEY_SERVICE_BLOCKED": "La clave no tiene permiso para YouTube Data API v3 (revisa sus restricciones).",
    "API_KEY_IP_ADDRESS_BLOCKED": "La clave no permite consultas desde esta conexión (restricción de IP).",
    "forbidden": "YouTube rechazó la consulta.",
}


def google_reason(raw: bytes) -> str | None:
    """Motivo legible de un error de una API de Google (sin repetir el mensaje original, que puede traer datos del proyecto)."""
    try:
        err = json.loads(raw.decode("utf-8", "replace")).get("error", {})
    except Exception:
        return None
    codes = [e.get("reason") for e in err.get("errors", []) if isinstance(e, dict)]
    codes += [d.get("reason") for d in err.get("details", []) if isinstance(d, dict)]
    codes.append(err.get("status"))
    for c in codes:
        if c in GOOGLE_REASONS:
            return f"{GOOGLE_REASONS[c]} [{c}]"
    return None


async def fetch_text(url: str, cache, attempts: int = 2, headers: dict | None = None,
                     cache_hours: float = CACHE_HOURS) -> tuple[str, bool]:
    """Devuelve (texto, desde_cache). Usa la caché si es reciente; reintenta fallos de red/5xx."""
    _check_url(url)
    cached = cache.get(url, cache_hours)
    if cached is not None:
        return cached, True
    last = None
    for i in range(attempts):
        retry = True
        try:
            async with make_client() as c:
                async with c.stream("GET", url, headers=headers) as res:
                    if res.status_code != 200:
                        # 429 y 5xx se reintentan; otros 4xx (clave inválida, cuota, 404) no
                        retry = res.status_code == 429 or res.status_code >= 500
                        reason = None
                        if urlparse(url).hostname == "www.googleapis.com":
                            raw = b""
                            async for chunk in res.aiter_bytes():
                                raw += chunk
                                if len(raw) > 16384:
                                    break
                            reason = google_reason(raw)
                            if reason and "agotada" in reason:
                                retry = False
                        raise SourceError(f"La fuente respondió {res.status_code}"
                                          + (f": {reason}" if reason else
                                             " (cuota o clave: revisa la configuración)." if res.status_code in (400, 401, 403) else "."))
                    chunks, size = [], 0
                    async for chunk in res.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_BYTES:
                            retry = False
                            raise SourceError("Respuesta demasiado grande.")
                        chunks.append(chunk)
            text = b"".join(chunks).decode("utf-8", errors="replace")
            cache.put(url, text)
            return text, False
        except SourceError as exc:
            last = exc
        except (httpx.TimeoutException, httpx.TransportError):
            last = SourceError("Sin respuesta de la fuente (tiempo agotado o sin conexión).")
        if not retry:
            break
        if i + 1 < attempts:
            await asyncio.sleep(RETRY_DELAY * (i + 1))
    raise last or SourceError("No se pudo consultar la fuente.")


def clean(text: str | None, limit: int = 300) -> str:
    """Texto plano y corto: sin etiquetas ni caracteres de control (los datos de internet nunca se ejecutan)."""
    t = re.sub(r"<[^>]+>", " ", text or "")
    t = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit]


# ---------------------------------------------------------------- Google Trends
async def google_trends_bo(cache, today: date) -> list[dict]:
    url = "https://trends.google.com/trending/rss?geo=BO"
    body, cached = await fetch_text(url, cache)
    if "<!DOCTYPE" in body[:500] or "<!ENTITY" in body:
        raise SourceError("Respuesta no válida.")
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise SourceError("El RSS de Google Trends no se pudo leer.")
    # Se leen las etiquetas por nombre local (ht:approx_traffic, ht:news_item…) sin depender del espacio de nombres
    local = lambda el: el.tag.rsplit("}", 1)[-1]
    child = lambda el, name: next((x for x in el if local(x) == name), None)
    text = lambda el, name: (child(el, name).text if child(el, name) is not None else None)
    items = []
    for it in root.iter("item"):
        title = clean(text(it, "title"), 120)
        if not title:
            continue
        traffic = clean(text(it, "approx_traffic"), 20)
        pub = None
        try:
            pub = parsedate_to_datetime(text(it, "pubDate")).astimezone(timezone.utc).isoformat()
        except Exception:
            pass
        news = []
        for n in [x for x in it if local(x) == "news_item"][:3]:
            nurl = clean(text(n, "news_item_url"), 500)
            if nurl.startswith("https://") or nurl.startswith("http://"):
                news.append({"title": clean(text(n, "news_item_title"), 200),
                             "url": nurl, "source": clean(text(n, "news_item_source"), 80)})
        items.append({
            "source_id": "google_trends_bo", "platform": "Google Trends", "title": title,
            "url": "https://trends.google.com/trends/explore?" + urlencode({"geo": "BO", "q": title}),
            "published_at": pub, "region": "Bolivia",
            "description": f"Búsqueda en tendencia en Bolivia ({traffic or 'volumen no informado'} búsquedas aprox.)."
                           + (f" Noticia relacionada: {news[0]['title']} ({news[0]['source']})." if news else ""),
            "evidence": [{"label": "Google Trends · Trending now (BO)", "url": "https://trends.google.com/trending?geo=BO"}]
                        + [{"label": f"{n['source']}: {n['title']}", "url": n["url"]} for n in news],
            "metrics": {"busquedas_aprox": traffic} if traffic else {},
            "text_for_rules": " ".join([title] + [n["title"] for n in news]),
            "from_cache": cached,
        })
    return items


# ---------------------------------------------------------------- Wikipedia
SKIP_PREFIX = ("Wikipedia:", "Especial:", "Anexo:", "Portal:", "Categoría:", "Usuario:", "Ayuda:", "Archivo:", "Plantilla:")


async def wikipedia_es(cache, today: date) -> list[dict]:
    if not valid_contact(CONTACT["value"]):
        raise SourceError("Falta el contacto (correo o web) que exige Wikimedia.")
    ua = {"User-Agent": contact_user_agent()}
    day = today - timedelta(days=1)
    url = f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/es.wikipedia/all-access/{day:%Y/%m/%d}"
    try:
        body, cached = await fetch_text(url, cache, headers=ua)
    except SourceError as exc:
        if "404" in str(exc):  # el día anterior aún no está publicado: usar dos días atrás
            day = today - timedelta(days=2)
            url = f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/es.wikipedia/all-access/{day:%Y/%m/%d}"
            body, cached = await fetch_text(url, cache, headers=ua)
        else:
            raise
    try:
        arts = json.loads(body)["items"][0]["articles"]
    except Exception:
        raise SourceError("La respuesta de Wikimedia no tiene el formato esperado.")
    items = []
    for a in arts:
        name = str(a.get("article", ""))
        if not name or name.startswith(SKIP_PREFIX) or name == "Wikipedia":
            continue
        title = clean(name.replace("_", " "), 120)
        views = a.get("views")
        items.append({
            "source_id": "wikipedia_es", "platform": "Wikipedia", "title": title,
            "url": "https://es.wikipedia.org/wiki/" + quote(name),
            "published_at": datetime(day.year, day.month, day.day, tzinfo=timezone.utc).isoformat(),
            "region": "Hispanohablantes (global)",
            "description": f"Artículo entre los más leídos de Wikipedia en español el {day:%d/%m/%Y}.",
            "evidence": [{"label": f"Wikimedia pageviews · top es.wikipedia {day:%Y-%m-%d}", "url": url}],
            "metrics": {"visitas_dia": views} if isinstance(views, int) else {},
            "text_for_rules": title, "from_cache": cached,
        })
        if len(items) >= 40:
            break
    return items


# ---------------------------------------------------------------- YouTube
YT_CATEGORIES = {"1": "entretenimiento", "2": "general", "10": "musica", "15": "mascotas", "17": "deportes", "19": "viajes",
                 "20": "videojuegos", "22": "entretenimiento", "23": "humor", "24": "entretenimiento", "25": "noticias",
                 "26": "educativo", "27": "educativo", "28": "tecnologia"}


def iso_seconds(d: str | None) -> int | None:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or "")
    if not m:
        return None
    dd, h, mi, s = (int(x or 0) for x in m.groups())
    return dd * 86400 + h * 3600 + mi * 60 + s


# Búsquedas temáticas (videos cortos ≤ 4 min, en español, publicados en los últimos 7 días, visibles en Bolivia).
# Cada una cuesta 100 unidades de cuota: 7 búsquedas = 700 de las 10.000 diarias gratuitas.
YT_TOPICS = [
    ("regalos", "ideas de regalos", "regalos"),
    ("emprendimientos", "emprendimiento emprendedores", "emprendimiento"),
    ("moda", "moda outfits", "moda"),
    ("accesorios", "accesorios bisutería", "moda"),
    ("belleza", "maquillaje skincare", "belleza"),
    ("gastronomia", "recetas postres", "gastronomia"),
    ("productos_parralito", "hecho a mano artesanal", "artesania"),
]
YT_SEARCH_COST, YT_LIST_COST = 100, 1
YT_SEARCH_HOURS, YT_CHART_HOURS = 20, 3
YT_API = "https://www.googleapis.com/youtube/v3/"


class QuotaLimit(Exception):
    """Límite diario propio de unidades de YouTube alcanzado (no se hace la llamada)."""


async def _yt_get(cache, path: str, params: dict, cost: int, hours: float, key: str) -> tuple[dict, bool]:
    url = YT_API + path + "?" + urlencode(params)   # la clave va en una cabecera, nunca en la URL
    cached = cache.get(url, hours)
    if cached is not None:
        return json.loads(cached), True
    if hasattr(cache, "units_left") and cache.units_left("youtube") < cost:
        raise QuotaLimit()
    if hasattr(cache, "add_units"):
        cache.add_units("youtube", cost)  # se cuenta antes de llamar: también se cobra si la consulta falla
    body, from_cache = await fetch_text(url, cache, attempts=1, headers={"X-Goog-Api-Key": key}, cache_hours=hours)
    try:
        return json.loads(body), from_cache
    except Exception:
        raise SourceError("La respuesta de YouTube no tiene el formato esperado.")


# Señales claras de otro idioma (inglés o portugués) en el título
NOT_ES = re.compile(r"[ãõç]|\b(the|and|for|with|your|you|how|this|that|gift|makeup|satisfying|aesthetic|easy|best|christmas|recipe|"
                    r"feito|você|não|muito|presente|lindo demais)\b", re.I)
SPANISH_TITLE = re.compile(r"[¿¡ñ]|\b(regalos?|navidad|maquillaje|letra|hicimos|español|espanol|cómo|hecho a mano|los|las)\b", re.I)


def is_spanish(sn: dict) -> bool:
    """Las búsquedas piden español, pero YouTube lo usa solo como preferencia: se descartan videos en otro idioma."""
    title = sn.get("title") or ""
    lang = str(sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "").lower().split("-")[0]
    return bool(lang == "es" or SPANISH_TITLE.search(title) or (lang in ("", "und") and not NOT_ES.search(title)))


def _yt_item(v: dict, source_id: str, cached: bool, now: datetime, topic: tuple | None = None) -> dict | None:
    sn, stt = v.get("snippet", {}), v.get("statistics", {})
    spanish = is_spanish(sn)
    if source_id == "youtube_search" and not spanish:
        return None
    vid = re.sub(r"[^A-Za-z0-9_-]", "", str(v.get("id", "")))[:20]
    title = clean(sn.get("title"), 120)
    if not title or not vid:
        return None
    secs = iso_seconds(v.get("contentDetails", {}).get("duration"))
    metrics = {k: int(stt[k]) for k in ("viewCount", "likeCount", "commentCount") if str(stt.get(k, "")).isdigit()}
    if secs is not None:
        metrics["duracion_s"] = secs
    pub = sn.get("publishedAt")
    try:
        hours = max(1.0, (now - datetime.fromisoformat(str(pub).replace("Z", "+00:00"))).total_seconds() / 3600)
        if "viewCount" in metrics:
            metrics["vistas_por_hora_calculado"] = round(metrics["viewCount"] / hours)
    except ValueError:
        pub = None
    short = secs is not None and secs <= 180
    channel = clean(sn.get("channelTitle"), 60)
    url = f"https://www.youtube.com/watch?v={vid}"
    if source_id == "youtube_bo":
        desc = f"En la lista oficial de populares de YouTube en Bolivia. Canal: {channel}."
        evidence = [{"label": "YouTube · lista oficial de populares (BO)", "url": url}]
        region, query = "Bolivia (lista de populares)", None
    else:
        desc = (f"Resultado de la búsqueda «{topic[1]}» (videos cortos de los últimos 7 días, ordenados por vistas). "
                f"Canal: {channel}. Es un video con vistas reales, no una tendencia verificada por sí solo.")
        evidence = [{"label": f"YouTube · búsqueda «{topic[1]}»", "url": url}]
        region, query = "Visible en Bolivia (búsqueda en español)", topic[1]
    if short:
        desc += " Formato corto (≤ 3 min, posible Short)."
    item = {
        "source_id": source_id, "platform": "YouTube", "title": title, "url": url, "published_at": pub,
        "region": region, "channel": channel, "query": query, "video_id": vid,
        "category_hint": YT_CATEGORIES.get(str(sn.get("categoryId")), "general"),
        "description": desc, "evidence": evidence, "metrics": metrics, "language_ok": spanish,
        "text_for_rules": title + " " + clean(sn.get("description"), 200), "from_cache": cached,
    }
    if topic:
        item["query_category"] = topic[2]
    return item


async def youtube_bo(cache, today: date) -> list[dict]:
    key = os.getenv("YOUTUBE_API_KEY", "").strip()
    if not key:
        raise SourceError("Requiere YOUTUBE_API_KEY (gratuita) en .env.")
    now = datetime.now(timezone.utc)
    note = getattr(cache, "note", lambda msg: None)
    items = []
    # 1) Lista oficial de populares en Bolivia (1 unidad). Si falla (clave, cuota), la fuente falla.
    try:
        data, cached = await _yt_get(cache, "videos", {"part": "snippet,statistics,contentDetails", "chart": "mostPopular",
                                                       "regionCode": "BO", "maxResults": 25}, YT_LIST_COST, YT_CHART_HOURS, key)
    except QuotaLimit:
        raise SourceError("Límite diario propio de unidades de YouTube alcanzado: no se consultó (se reanuda mañana).")
    for v in data.get("items", []):
        it = _yt_item(v, "youtube_bo", cached, now)
        if it:
            items.append(it)
    # 2) Búsquedas temáticas (100 unidades cada una) + estadísticas de los videos encontrados (1 unidad por 50)
    after = (now - timedelta(days=7)).strftime("%Y-%m-%dT00:00:00Z")
    found: dict[str, tuple] = {}
    done = skipped = failed = 0
    for topic in YT_TOPICS:
        try:
            data, _ = await _yt_get(cache, "search", {"part": "snippet", "type": "video", "q": topic[1], "regionCode": "BO",
                                                      "relevanceLanguage": "es", "videoDuration": "short", "order": "viewCount",
                                                      "publishedAfter": after, "maxResults": 10, "safeSearch": "moderate"},
                                    YT_SEARCH_COST, YT_SEARCH_HOURS, key)
        except QuotaLimit:
            skipped += 1
            continue
        except SourceError as exc:
            failed += 1
            note(f"YouTube, búsqueda «{topic[1]}»: {exc}")
            if "agotada" in str(exc):
                break
            continue
        done += 1
        for r in data.get("items", []):
            vid = re.sub(r"[^A-Za-z0-9_-]", "", str((r.get("id") or {}).get("videoId", "")))[:20]
            if vid and vid not in found:
                found[vid] = topic
    if skipped:
        note(f"YouTube: {skipped} búsquedas temáticas omitidas por el límite diario propio de unidades.")
    ids = list(found)
    for k in range(0, len(ids), 50):
        chunk = ids[k:k + 50]
        try:
            data, cached = await _yt_get(cache, "videos", {"part": "snippet,statistics,contentDetails", "id": ",".join(chunk)},
                                         YT_LIST_COST, YT_SEARCH_HOURS, key)
        except (QuotaLimit, SourceError) as exc:
            note(f"YouTube: no se pudieron leer las estadísticas de {len(chunk)} videos ({exc or 'límite diario'}).")
            continue
        for v in data.get("items", []):
            it = _yt_item(v, "youtube_search", cached, now, found.get(str(v.get("id"))))
            if it:
                items.append(it)
    if done or skipped or failed:
        note(f"YouTube: {done} búsquedas temáticas hechas, {skipped} omitidas, {failed} con error.")
    return items


# ---------------------------------------------------------------- Calendario local
def easter(y: int) -> date:
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(y, month, day)


def calendar_dates(y: int) -> list[tuple[date, str, str]]:
    e = easter(y)
    nov1 = date(y, 11, 1)
    black_friday = nov1 + timedelta(days=(3 - nov1.weekday()) % 7 + 22)  # viernes siguiente al 4.º jueves
    return [
        (date(y, 1, 1), "Año Nuevo", "fechas"), (date(y, 2, 14), "San Valentín (Día del Amor y la Amistad)", "regalos"),
        (e - timedelta(days=48), "Lunes de Carnaval", "fechas"), (date(y, 3, 19), "Día del Padre en Bolivia", "regalos"),
        (date(y, 4, 12), "Día del Niño en Bolivia", "regalos"), (date(y, 4, 15), "Día de Tarija", "fechas"),
        (date(y, 5, 27), "Día de la Madre en Bolivia", "regalos"), (date(y, 6, 21), "Año Nuevo Andino Amazónico", "fechas"),
        (date(y, 8, 6), "Día de la Independencia de Bolivia", "fechas"), (date(y, 9, 21), "Día del Estudiante y de la Primavera", "regalos"),
        (date(y, 10, 11), "Día de la Mujer Boliviana", "regalos"), (date(y, 10, 31), "Halloween", "fechas"),
        (date(y, 11, 2), "Todos Santos", "fechas"), (black_friday, "Black Friday", "regalos"),
        (date(y, 12, 25), "Navidad", "regalos"),
    ]


async def calendar_bo(cache, today: date) -> list[dict]:
    items = []
    for d, name, cat in calendar_dates(today.year) + calendar_dates(today.year + 1):
        days = (d - today).days
        if 0 <= days <= 30:
            items.append({
                "source_id": "calendar_bo", "platform": "Calendario", "title": name, "url": None,
                "published_at": None, "event_date": d.isoformat(), "days_until": days, "region": "Bolivia",
                "category_hint": cat,
                "description": f"Fecha especial el {d:%d/%m/%Y} (faltan {days} días). Oportunidad de contenido, no una tendencia medida.",
                "evidence": [{"label": "Calendario local de fechas especiales (verifica feriados oficiales del año)", "url": None}],
                "metrics": {}, "text_for_rules": name, "from_cache": False,
            })
    return items


CONNECTORS = {"google_trends_bo": google_trends_bo, "wikipedia_es": wikipedia_es, "youtube_bo": youtube_bo, "calendar_bo": calendar_bo}


def source_available(src: dict) -> tuple[bool, str]:
    if src["kind"] == "manual":
        return False, "Sin acceso automático autorizado: registra enlaces manualmente."
    if src["kind"] == "key" and not os.getenv(src["env"], "").strip():
        return False, f"Requiere {src['env']} (gratuita) en .env."
    if src.get("needs_contact") and not valid_contact(CONTACT["value"]):
        return False, "Requiere un contacto (correo o web) en «Fuentes verificables»: la política de Wikimedia lo exige en cada consulta."
    return True, "Disponible"
