import json
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.db import Base, make_engine
from app.keitaro import Keitaro
from app.main import create_app

CAMPAIGN = {"name": "test_sample_demo", "countries": ["au", "MX", "AU"], "offer_id": 1,
            "domains": 1, "groups": 1, "sources": 1}


class CampaignTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.sqlite3"
        engine = make_engine(self.path)
        Base.metadata.create_all(engine)
        engine.dispose()

    def test_demo_editor(self):
        with TestClient(create_app(self.path)) as client:
            self.assertEqual(client.get("/api/catalog").json()["mode"], "demo")
            created = client.post("/api/campaigns", json=CAMPAIGN)
            self.assertEqual(created.status_code, 201, created.text)
            self.assertEqual(created.json()["countries"], ["AU", "MX"])
            directory = f"/api/campaigns/{created.json()['id']}/streams"
            geo, offer = client.get(directory).json()
            self.assertFalse(geo["editable"])
            path = f"{directory}/{offer['id']}"

            def edit(action, offer_id):
                response = client.post(path + "/edit", json={"action": action, "offer_id": offer_id})
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()

            edit("add", 2)
            edit("add", 3)
            self.assertEqual([o["share"] for o in edit("add", 4)["offers"]], [25] * 4)
            edit("pin", 1)
            self.assertEqual([o["share"] for o in edit("remove", 4)["offers"]], [25, 38, 37, 0])
            self.assertTrue(client.get(directory).json()[1]["dirty"])
            self.assertFalse(client.post(path + "/publish").json()["dirty"])
            self.assertFalse(client.get(directory).json()[1]["offers"][3]["active"])
            self.assertEqual([o["share"] for o in edit("restore", 4)["offers"]], [25] * 4)
            self.assertFalse(client.post(path + "/cancel").json()["offers"][3]["active"])

        with TestClient(create_app(self.path)) as client:
            self.assertEqual([o["share"] for o in client.get(directory).json()[1]["offers"]], [25, 38, 37, 0])

    def test_invalid_input_and_cross_site_request(self):
        with TestClient(create_app(self.path)) as client:
            self.assertEqual(client.post("/api/campaigns", json={**CAMPAIGN, "countries": ["AUS"]}).status_code, 422)
            self.assertEqual(client.post("/api/campaigns", json={**CAMPAIGN, "offer_id": 999}).status_code, 422)
            self.assertEqual(client.post("/api/campaigns", json=CAMPAIGN, headers={"Origin": "https://example.test"}).status_code, 403)
            self.assertEqual(client.get("/", headers={"Host": "example.test"}).status_code, 400)
            self.assertEqual(client.get("/api/campaigns").json(), [])

    def test_emulator_contract_and_external_conflict(self):
        campaign = {"id": 20, "name": CAMPAIGN["name"], "state": "disabled"}
        streams = []
        requests = []

        def emulator(request):
            self.assertEqual(request.url.host, "keitaro-for-tests.etolegko.com")
            self.assertEqual(request.headers["Api-Key"], "test-fixture")
            method, path = request.method, request.url.path.removeprefix("/admin_api/v1")
            data = json.loads(request.content) if request.content else None
            requests.append((method, path, data))
            if method == "GET" and path == "/campaigns/20/streams":
                return httpx.Response(200, json=streams)
            if method == "GET" and path == "/campaigns/20":
                return httpx.Response(200, json=campaign)
            if method == "GET":
                return httpx.Response(200, json=[{"id": 1, "name": "One"}, {"id": 2, "name": "Two"}])
            if path == "/campaigns":
                self.assertEqual(data["state"], "disabled")
                self.assertEqual(data["domain_id"], 1)
                self.assertEqual(data["group_id"], "1")
                self.assertEqual(data["traffic_source_id"], 1)
                return httpx.Response(200, json=campaign)
            if method == "POST" and path == "/streams":
                stream = {**data, "id": len(streams) + 30}
                streams.append(stream)
                return httpx.Response(200, json=stream)
            if method == "PUT" and path == "/streams/31":
                streams[1].update(data)
                return httpx.Response(200, json=streams[1])
            return httpx.Response(404)

        tracker = Keitaro("test-fixture", "test_sample_", transport=httpx.MockTransport(emulator))
        with TestClient(create_app(self.path, tracker=tracker)) as client:
            response = client.post("/api/campaigns", json=CAMPAIGN)
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(streams[0]["filters"][0]["payload"], ["AU", "MX"])
            path = f"/api/campaigns/{response.json()['id']}/streams"
            _, offer = client.get(path).json()
            flow_path = f"{path}/{offer['id']}"
            client.post(flow_path + "/edit", json={"action": "add", "offer_id": 2})
            self.assertFalse(any(method == "PUT" for method, _, _ in requests))
            self.assertEqual(client.post(flow_path + "/publish").status_code, 200)
            self.assertEqual([o["share"] for o in streams[1]["offers"]], [50, 50])
            client.post(flow_path + "/edit", json={"action": "remove", "offer_id": 2})
            streams[1]["offers"][0]["share"] = 40
            self.assertEqual(client.post(flow_path + "/publish").status_code, 409)
            self.assertTrue(client.get(path).json()[1]["dirty"])
            client.post(flow_path + "/cancel")
            streams[1]["offers"] = [{"offer_id": 1, "share": 100, "state": "active"}]
            self.assertEqual(client.post("/api/remote-campaigns/20").status_code, 200)
            self.assertFalse(client.get(path).json()[1]["offers"][1]["active"])


if __name__ == "__main__":
    unittest.main()
