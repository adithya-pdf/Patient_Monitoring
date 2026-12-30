import ipaddress
import unittest
from unittest.mock import patch

from client_rate_limit import ClientRateLimiter, client_address


class ClientAddressTests(unittest.TestCase):
    def setUp(self):
        self.trusted = (ipaddress.ip_network("127.0.0.1/32"),
                        ipaddress.ip_network("::1/128"))

    def test_untrusted_peer_cannot_spoof_forwarded_address(self):
        self.assertEqual(client_address("192.0.2.1", ["198.51.100.1"], self.trusted),
                         "192.0.2.1")

    def test_trusted_caddy_peer_uses_single_forwarded_address(self):
        self.assertEqual(client_address("127.0.0.1", ["198.51.100.1"], self.trusted),
                         "198.51.100.1")
        self.assertEqual(client_address("::1", ["2001:db8::1"], self.trusted),
                         "2001:db8::1")
        self.assertEqual(client_address("::ffff:127.0.0.1", [], self.trusted),
                         "127.0.0.1")

    def test_ambiguous_or_invalid_forwarding_is_rejected(self):
        for headers in (["198.51.100.1, 192.0.2.1"], ["192.0.2.1", "198.51.100.1"],
                        ["unknown"], ["fe80::1%eth0"], [""]):
            with self.subTest(headers=headers), self.assertRaises(ValueError):
                client_address("127.0.0.1", headers, self.trusted)
        with self.assertRaises(ValueError):
            client_address(None, [], self.trusted)


class LimiterTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.limiter = ClientRateLimiter(2, 60, 2, [], clock=lambda: self.now)

    def test_separate_buckets_and_sliding_window(self):
        self.assertIsNone(self.limiter.check("a"))
        self.now += 10
        self.assertIsNone(self.limiter.check("a"))
        self.assertEqual(self.limiter.check("a"), 50)
        self.assertIsNone(self.limiter.check("b"))
        self.now += 50
        self.assertIsNone(self.limiter.check("a"))
        self.assertEqual(self.limiter.check("a"), 10)

    def test_full_table_keeps_active_buckets_and_reclaims_expired(self):
        self.limiter.check("a")
        self.limiter.check("b")
        self.assertEqual(self.limiter.check("c"), 60)
        self.assertEqual(set(self.limiter.clients), {"a", "b"})
        self.now += 60
        self.assertIsNone(self.limiter.check("c"))
        self.assertEqual(set(self.limiter.clients), {"c"})

    def test_environment_configuration(self):
        with patch.dict("os.environ", {"CLIENT_RATE_LIMIT": "4",
                                       "CLIENT_RATE_WINDOW_SECONDS": "15",
                                       "CLIENT_RATE_MAX_CLIENTS": "8",
                                       "TRUSTED_PROXY_CIDRS": "127.0.0.1/32"}):
            limiter = ClientRateLimiter.from_environment()
            self.assertEqual((limiter.limit, limiter.window, limiter.max_clients), (4, 15, 8))
        with patch.dict("os.environ", {"CLIENT_RATE_LIMIT": "0"}):
            with self.assertRaises(ValueError):
                ClientRateLimiter.from_environment()


class ApiTests(unittest.TestCase):
    def test_all_post_routes_share_client_limit(self):
        import live_api
        from fastapi.testclient import TestClient

        limiter = ClientRateLimiter(2, 60, 20, ["127.0.0.1/32"])
        with patch.object(live_api, "client_limiter", limiter):
            with TestClient(live_api.app, client=("127.0.0.1", 12345)) as client:
                headers = {"X-Forwarded-For": "198.51.100.10"}
                # Invalid event and unknown review return before generation.
                self.assertEqual(client.post("/investigate", headers=headers,
                    json={"event": 999999, "question": "Test"}).status_code, 404)
                self.assertEqual(client.post("/decision", headers=headers,
                    json={"thread": "0" * 32, "status": "Approved", "text": "Test"}).status_code, 404)
                response = client.post("/handoff", headers=headers, json={"time": 0})
                self.assertEqual(response.status_code, 429)
                self.assertIn("Retry-After", response.headers)

    def test_baseline_cors_and_routes(self):
        import live_api
        from fastapi.testclient import TestClient

        with TestClient(live_api.app) as client:
            for origin in ("https://patient-monitoring-demo.pages.dev",
                           "https://adithya-pdf.github.io", "http://localhost:8000"):
                response = client.options("/investigate", headers={
                    "Origin": origin, "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Content-Type"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["access-control-allow-origin"], origin)
            response = client.options("/investigate", headers={
                "Origin": "https://example.com", "Access-Control-Request-Method": "POST"})
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("access-control-allow-origin", response.headers)
        routes = {(route.path, method) for route in live_api.app.routes for method in route.methods}
        self.assertEqual(routes, {("/health", "GET"), ("/investigate", "POST"),
                                  ("/handoff", "POST"), ("/decision", "POST")})

    def test_shared_generation_slot_still_applies(self):
        import live_api

        with patch.object(live_api, "requests", live_api.deque()):
            live_api.acquire()
            try:
                with self.assertRaises(live_api.HTTPException) as caught:
                    live_api.acquire()
                self.assertEqual(caught.exception.status_code, 429)
                self.assertEqual(len(live_api.requests), 1)
            finally:
                live_api.slots.release()

    def test_post_limit_returns_retry_after_and_health_stays_available(self):
        import live_api
        from fastapi.testclient import TestClient

        limiter = ClientRateLimiter(2, 60, 20, ["127.0.0.1/32"])
        with patch.object(live_api, "client_limiter", limiter):
            with TestClient(live_api.app, client=("127.0.0.1", 12345)) as client:
                payload = {"thread": "0" * 32, "status": "Approved", "text": "draft"}
                headers = {"X-Forwarded-For": "198.51.100.2"}
                self.assertEqual(client.post("/decision", json=payload, headers=headers).status_code, 404)
                self.assertEqual(client.post("/decision", json=payload, headers=headers).status_code, 404)
                response = client.post("/decision", json=payload, headers=headers)
                self.assertEqual(response.status_code, 429)
                self.assertGreater(int(response.headers["Retry-After"]), 0)
                self.assertEqual(client.get("/health").status_code, 200)
                self.assertEqual(client.post("/decision", json=payload,
                    headers={"X-Forwarded-For": "198.51.100.3"}).status_code, 404)
                self.assertEqual(client.post("/decision", json=payload,
                    headers={"X-Forwarded-For": "a,b"}).status_code, 400)

    def test_shared_generation_quota_still_applies(self):
        import live_api

        with patch.object(live_api, "requests", live_api.deque()):
            for _ in range(30):
                live_api.acquire()
                live_api.slots.release()
            with self.assertRaises(live_api.HTTPException) as caught:
                live_api.acquire()
            self.assertEqual(caught.exception.status_code, 429)


if __name__ == "__main__":
    unittest.main()
