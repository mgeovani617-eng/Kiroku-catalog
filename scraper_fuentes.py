import base64
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup


class BaseAnimeScraper:
    def __init__(self, base_url: str, timeout: int = 20) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Linux; Android 14; Mobile) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Mobile Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
                "Referer": self.base_url + "/",
            }
        )

    def fetch_html(self, url: str) -> str:
        full_url = urljoin(self.base_url + "/", url)
        resp = self.session.get(full_url, timeout=self.timeout)
        resp.raise_for_status()
        return resp.text

    @staticmethod
    def _extract_ep_number(text: str, fallback: int) -> int | float:
        match = re.search(r"(?:episodio|episode|ep\.?|cap\.?)\s*[-_:]?\s*(\d+(?:\.\d+)?)", text, re.I)
        if not match:
            match = re.search(r"(?:^|[-_/])(\d+(?:\.\d+)?)(?:$|[-_/?#])", text)
        if not match:
            return fallback
        val = float(match.group(1))
        return int(val) if val.is_integer() else val

    @staticmethod
    def _infer_server_type(url: str) -> str:
        low = url.lower()
        if ".m3u8" in low:
            return "hls"
        if re.search(r"\.(mp4|webm|mkv)(\?|$)", low):
            return "mp4"
        return "embed"

    @staticmethod
    def _infer_lang(text: str, default: str = "sub") -> str:
        low = text.lower()
        if any(k in low for k in ("lat", "latino", "castellano", "dub")):
            return "lat"
        return default


class LatAnimeScraper(BaseAnimeScraper):
    def __init__(self, timeout: int = 20) -> None:
        super().__init__(base_url="https://latanime.org", timeout=timeout)

    def get_episodes(self, anime_url: str) -> list[dict[str, Any]]:
        try:
            html = self.fetch_html(anime_url)
        except Exception as exc:
            print(f"[WARN] LatAnime get_episodes falló en {anime_url}: {exc}")
            return []

        soup = BeautifulSoup(html, "html.parser")
        seen_urls: set[str] = set()
        episodes: list[dict[str, Any]] = []
        anime_path = urlparse(anime_url).path.rstrip("/").lower()

        for link in soup.select("a[href]"):
            href = (link.get("href") or "").strip()
            if not href or href.startswith("#") or href.startswith("javascript:"):
                continue

            abs_url = urljoin(anime_url, href)
            parsed = urlparse(abs_url)
            low_full = abs_url.lower()
            low_path = parsed.path.rstrip("/").lower()

            if abs_url in seen_urls or low_path == anime_path:
                continue

            label = " ".join(link.get_text(" ", strip=True).split())
            low_label = label.lower()

            looks_like_ep = (
                "/ver/" in low_path
                or "episodio" in low_full
                or "episode" in low_full
                or bool(re.search(r"(?:episodio|episode|ep\.?|cap\.?)\s*\d+", low_label, re.I))
                or (anime_path and low_path.startswith(anime_path + "-") and re.search(r"-\d+$", low_path))
            )

            if looks_like_ep:
                seen_urls.add(abs_url)
                ep_num = self._extract_ep_number(f"{label} {low_path}", len(episodes) + 1)
                episodes.append(
                    {
                        "episode": ep_num,
                        "title": label or f"Episodio {ep_num}",
                        "page_url": abs_url,
                        "servers": [],
                    }
                )

        if not episodes:
            sample_hrefs = [
                (a.get("href") or "").strip()
                for a in soup.select("a[href]")
                if (a.get("href") or "").strip().startswith("http")
            ][:15]
            print(f"[DEBUG] LatAnime 0 episodios en {anime_url}. Ejemplos de links: {sample_hrefs}")

        episodes.sort(key=lambda item: float(item["episode"]))
        return episodes

    def _decode_possible_base64(self, value: str) -> str:
        val = (value or "").strip()
        if not val:
            return ""
        if val.startswith(("http://", "https://", "//")):
            return "https:" + val if val.startswith("//") else val
        try:
            padded = val + "=" * (-len(val) % 4)
            decoded = base64.b64decode(padded).decode("utf-8", errors="ignore").strip()
            if decoded.startswith(("http://", "https://", "//")):
                return "https:" + decoded if decoded.startswith("//") else decoded
        except Exception:
            pass
        return ""

    def get_servers(self, episode_url: str) -> list[dict[str, Any]]:
        try:
            html = self.fetch_html(episode_url)
        except Exception as exc:
            print(f"[WARN] LatAnime get_servers falló en {episode_url}: {exc}")
            return []

        soup = BeautifulSoup(html, "html.parser")
        servers: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()

        for iframe in soup.select("iframe[src], iframe[data-src]"):
            raw = (iframe.get("src") or iframe.get("data-src") or "").strip()
            full_src = self._decode_possible_base64(raw) or (urljoin(episode_url, raw) if raw else "")
            if not full_src.startswith("http"):
                continue
            server_name = (
                iframe.get("data-server")
                or iframe.get("title")
                or iframe.get("id")
                or "Servidor"
            ).strip()
            key = (server_name.lower(), full_src)
            if key in seen:
                continue
            seen.add(key)
            servers.append(
                {
                    "server": server_name,
                    "url": full_src,
                    "type": self._infer_server_type(full_src),
                    "lang": self._infer_lang(f"{server_name} {full_src} {episode_url}", default="lat"),
                }
            )

        for el in soup.select("[data-player], [data-embed], [data-video], [data-url], [data-src]"):
            raw = (
                el.get("data-player")
                or el.get("data-embed")
                or el.get("data-video")
                or el.get("data-url")
                or el.get("data-src")
                or ""
            ).strip()
            decoded_url = self._decode_possible_base64(raw)
            if not decoded_url:
                continue
            name = (el.get_text(" ", strip=True) or el.get("data-server") or el.get("title") or "Servidor").strip()
            key = (name.lower(), decoded_url)
            if key in seen:
                continue
            seen.add(key)
            servers.append(
                {
                    "server": name,
                    "url": decoded_url,
                    "type": self._infer_server_type(decoded_url),
                    "lang": self._infer_lang(f"{name} {decoded_url} {episode_url}", default="lat"),
                }
            )

        if not servers:
            data_attrs = []
            for tag in soup.find_all(True):
                for attr, val in tag.attrs.items():
                    if attr.startswith("data-") and isinstance(val, str) and len(val) > 8:
                        data_attrs.append(f"{attr}={val[:40]}")
                if len(data_attrs) >= 12:
                    break
            print(f"[DEBUG] LatAnime 0 servers en {episode_url}. Muestras data-*: {data_attrs[:12]}")

        return servers


class GogoAnimeScraper(BaseAnimeScraper):
    def __init__(self, timeout: int = 20) -> None:
        super().__init__(base_url="https://anitaku.io", timeout=timeout)

    def get_episodes(self, anime_url: str) -> list[dict[str, Any]]:
        try:
            html = self.fetch_html(anime_url)
        except Exception as exc:
            print(f"[WARN] GogoAnime get_episodes falló en {anime_url}: {exc}")
            return []

        soup = BeautifulSoup(html, "html.parser")
        seen_urls: set[str] = set()
        episodes: list[dict[str, Any]] = []

        for link in soup.select("#episode_page a[href], ul#episode_related a[href], a[href*='episode']"):
            href = (link.get("href") or "").strip()
            if not href or href.startswith("#") or href.startswith("javascript:"):
                continue

            abs_url = urljoin(anime_url, href)
            if abs_url in seen_urls or abs_url.rstrip("/") == anime_url.rstrip("/"):
                continue

            seen_urls.add(abs_url)
            label = " ".join(link.get_text(" ", strip=True).split())
            ep_num = self._extract_ep_number(label or abs_url, len(episodes) + 1)
            episodes.append(
                {
                    "episode": ep_num,
                    "title": f"Episodio {ep_num}",
                    "page_url": abs_url,
                    "servers": [],
                }
            )

        episodes.sort(key=lambda item: float(item["episode"]))
        return episodes

    def get_servers(self, episode_url: str) -> list[dict[str, Any]]:
        try:
            html = self.fetch_html(episode_url)
        except Exception as exc:
            print(f"[WARN] GogoAnime get_servers falló en {episode_url}: {exc}")
            return []

        soup = BeautifulSoup(html, "html.parser")
        servers: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()

        for item in soup.select(".anime_muti_link ul li a[data-video], .anime_muti_link ul li a[href]"):
            data_vid = (item.get("data-video") or item.get("href") or "").strip()
            if not data_vid or data_vid == "#":
                continue
            full_url = urljoin(episode_url, data_vid)
            raw_name = item.get_text(" ", strip=True) or "Server"
            clean_name = re.sub(r"choose this server", "", raw_name, flags=re.I).strip() or "Server"
            key = (clean_name.lower(), full_url)
            if key in seen:
                continue
            seen.add(key)
            servers.append(
                {
                    "server": clean_name,
                    "url": full_url,
                    "type": self._infer_server_type(full_url),
                    "lang": self._infer_lang(f"{clean_name} {full_url}", default="sub"),
                }
            )

        if not servers:
            for iframe in soup.select("iframe[src]"):
                src = (iframe.get("src") or "").strip()
                if not src:
                    continue
                full_src = urljoin(episode_url, src)
                servers.append(
                    {
                        "server": "Embed",
                        "url": full_src,
                        "type": self._infer_server_type(full_src),
                        "lang": "sub",
                    }
                )

        return servers
