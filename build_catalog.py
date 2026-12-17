Import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from scraper_fuentes import GogoAnimeScraper, LatAnimeScraper

BASE_DIR = Path(__file__).resolve().parent
TARGETS_FILE = BASE_DIR / "animes_objetivo.json"
OUTPUT_FILE = BASE_DIR / "catalogo.json"

ANILIST_URL = "https://graphql.anilist.co"
ANILIST_QUERY = """
query ($id: Int) {
  Media(id: $id, type: ANIME) {
    id
    title {
      romaji
      english
      native
    }
    synonyms
    coverImage {
      large
      extraLarge
    }
    bannerImage
    description(asHtml: false)
    genres
    format
    status
    startDate {
      year
    }
  }
}
"""

AYUDA_TEXTO = (
    "Catálogo de la app: lo genera el scraper (animes_objetivo.json + metadatos de AniList + "
    "episodios/servidores extraídos). Por anime: id (único) · anilistId (opcional) · title · "
    "altTitles[] · cover · banner · synopsis · genres[] (en inglés, como AniList) · "
    "format (TV, MOVIE, OVA…) · status (FINISHED, RELEASING…) · source (latanime | gogoanime) · "
    "url (página del anime en la fuente) · active (false = oculto) · updatedAt (fecha ISO). "
    "Por episodio: episode (número) · title · pageUrl (página del episodio) · "
    "servers[] -> { server, url, type (embed | mp4 | hls), lang (sub | lat) }."
)


def fetch_anilist(anilist_id: int | None) -> dict[str, Any]:
    if not anilist_id:
        return {}
    try:
        resp = requests.post(
            ANILIST_URL,
            json={"query": ANILIST_QUERY, "variables": {"id": int(anilist_id)}},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("data", {}).get("Media") or {}
    except Exception as exc:
        print(f"[WARN] AniList falló para id={anilist_id}: {exc}")
        return {}


def load_targets(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        print(f"[WARN] No encontré {path}, creando plantilla vacía.")
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict) and isinstance(raw.get("animes"), list):
        return raw["animes"]
    return []


def pick_scraper(source: str, lat_scraper: LatAnimeScraper, gogo_scraper: GogoAnimeScraper):
    src = (source or "latanime").strip().lower()
    if src == "gogoanime":
        return "gogoanime", gogo_scraper
    return "latanime", lat_scraper


def build_catalog() -> None:
    targets = load_targets(TARGETS_FILE)
    lat_scraper = LatAnimeScraper()
    gogo_scraper = GogoAnimeScraper()

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    animes_out: list[dict[str, Any]] = []

    for item in targets:
        active = item.get("active", True) is not False
        raw_title = (item.get("title") or "").strip()
        slug_id = (item.get("id") or "").strip()
        if not slug_id and raw_title:
            slug_id = raw_title.lower().replace(" ", "-")
        if not slug_id:
            continue

        anilist_id = item.get("anilistId")
        media = fetch_anilist(anilist_id)

        titles_obj = media.get("title") or {}
        title = (
            raw_title
            or titles_obj.get("english")
            or titles_obj.get("romaji")
            or titles_obj.get("native")
            or slug_id
        )

        alt_titles = [
            t
            for t in [
                titles_obj.get("romaji"),
                titles_obj.get("english"),
                titles_obj.get("native"),
                *(media.get("synonyms") or [])[:3],
            ]
            if isinstance(t, str) and t.strip() and t.strip() != title
        ]

        cover_obj = media.get("coverImage") or {}
        cover = cover_obj.get("extraLarge") or cover_obj.get("large") or item.get("cover") or ""
        banner = media.get("bannerImage") or item.get("banner") or ""
        synopsis = (media.get("description") or item.get("synopsis") or "").strip()
        genres = media.get("genres") or item.get("genres") or []
        fmt = media.get("format") or item.get("format") or "TV"
        status = media.get("status") or item.get("status") or ""

        source_name, scraper = pick_scraper(item.get("source") or "latanime", lat_scraper, gogo_scraper)
        anime_url = (item.get("url") or "").strip()

        episodes_out: list[dict[str, Any]] = []
        if active and anime_url:
            raw_eps = scraper.get_episodes(anime_url)
            for ep in raw_eps:
                ep_num = ep.get("episode")
                page_url = ep.get("page_url") or ep.get("pageUrl") or ""
                servers = ep.get("servers") or []
                if not servers and page_url:
                    servers = scraper.get_servers(page_url)
                episodes_out.append(
                    {
                        "episode": ep_num,
                        "title": ep.get("title") or f"Episodio {ep_num}",
                        "pageUrl": page_url,
                        "servers": servers,
                    }
                )

        animes_out.append(
            {
                "id": slug_id,
                "anilistId": anilist_id,
                "title": title,
                "altTitles": alt_titles,
                "cover": cover,
                "banner": banner,
                "synopsis": synopsis,
                "genres": genres,
                "format": fmt,
                "status": status,
                "source": source_name,
                "url": anime_url,
                "active": active,
                "updatedAt": now_iso,
                "episodes": episodes_out,
            }
        )

    payload = {
        "_ayuda": AYUDA_TEXTO,
        "animes": animes_out,
    }

    OUTPUT_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Generado {OUTPUT_FILE} con {len(animes_out)} animes.")


if __name__ == "__main__":
    build_catalog()
