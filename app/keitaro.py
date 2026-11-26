import os
import re
from uuid import uuid4

import httpx

API_URL = "https://keitaro-for-tests.etolegko.com/admin_api/v1/"
DEMO_CATALOG = {
    "offers": [{"id": i, "name": name} for i, name in enumerate(
        ("Atlas", "Boreal", "Cascade", "Delta", "Ember", "Fjord"), start=1
    )],
    "domains": [{"id": 1, "name": "tracker.example.test"}],
    "groups": [{"id": 1, "name": "Тестовые кампании"}],
    "sources": [{"id": 1, "name": "Демонстрационный источник"}],
}


class TrackerError(Exception):
    pass


def read_config():
    from pathlib import Path

    config = {}
    path = Path(".env")
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() in {"ADROBOT_API_KEY", "ADROBOT_CAMPAIGN_PREFIX"}:
                config[key.strip()] = value.strip().strip("\"'")
    return (
        os.getenv("ADROBOT_API_KEY", config.get("ADROBOT_API_KEY", "")),
        os.getenv("ADROBOT_CAMPAIGN_PREFIX", config.get("ADROBOT_CAMPAIGN_PREFIX", "test_example_")),
    )


class Keitaro:
    def __init__(self, key, prefix, *, transport=None):
        if not re.fullmatch(r"test_[a-z0-9-]+_", prefix):
            raise ValueError("ADROBOT_CAMPAIGN_PREFIX должен быть в формате test_фамилия_ латиницей.")
        self.prefix = prefix
        self.client = httpx.Client(
            base_url=API_URL, headers={"Api-Key": key}, timeout=10,
            follow_redirects=False, trust_env=False, transport=transport,
        )

    def request(self, method, path, **kwargs):
        try:
            response = self.client.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json() if response.content else None
        except httpx.HTTPStatusError as error:
            raise TrackerError(f"Эмулятор вернул HTTP {error.response.status_code}.") from None
        except (httpx.HTTPError, ValueError):
            raise TrackerError("Не удалось получить ответ от эмулятора.") from None

    def catalog(self):
        catalog = {}
        for name, endpoint, params in (
            ("offers", "offers", {}), ("domains", "domains", {}),
            ("groups", "groups", {"type": "campaigns"}), ("sources", "traffic_sources", {}),
        ):
            rows = self.request("GET", endpoint, params=params)
            catalog[name] = [
                {"id": row["id"], "name": row.get("name") or row.get("domain") or str(row["id"])}
                for row in rows if row.get("state") not in {"deleted", "archived"}
            ]
        return catalog

    def campaigns(self):
        rows = self.request("GET", "campaigns")
        return [{"id": row["id"], "name": row["name"]} for row in rows if row["name"].startswith(self.prefix)]

    def campaign(self, remote_id):
        row = self.request("GET", f"campaigns/{remote_id}")
        if not row["name"].startswith(self.prefix):
            raise TrackerError("Кампания не совпадает с настроенным тестовым префиксом.")
        return row

    def streams(self, remote_id):
        self.campaign(remote_id)
        return self.request("GET", f"campaigns/{remote_id}/streams")

    def create(self, name, countries, offer_id, settings):
        if not name.startswith(self.prefix) or name == self.prefix:
            raise TrackerError(f"Укажите название, начинающееся с {self.prefix}.")
        row = self.request("POST", "campaigns", json={
            "name": name, "alias": f"{self.prefix}{uuid4().hex[:12]}", "type": "position",
            "state": "disabled", "domain_id": settings["domains"], "group_id": str(settings["groups"]),
            "traffic_source_id": settings["sources"],
        })
        remote_id = row["id"]
        try:
            self.request("POST", "streams", json={
                "campaign_id": remote_id, "name": "Гео", "type": "regular", "position": 1,
                "schema": "action", "action_type": "http", "action_payload": "https://www.google.com/",
                "filters": [{"name": "country", "mode": "accept", "payload": countries}],
            })
            self.request("POST", "streams", json={
                "campaign_id": remote_id, "name": "Офферы", "type": "default", "position": 2,
                "schema": "landings", "action_type": "show_html", "collect_clicks": True,
                "offers": [{"offer_id": offer_id, "share": 100, "state": "active"}],
            })
        except TrackerError as error:
            raise TrackerError(f"Эмулятор создал отключённую кампанию #{remote_id}, но настройка потоков прервалась. {error}") from None
        return remote_id

    def update_offers(self, stream_id, offers):
        self.request("PUT", f"streams/{stream_id}", json={"offers": offers})
