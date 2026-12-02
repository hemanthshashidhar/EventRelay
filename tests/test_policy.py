import hashlib
import hmac
import unittest
from datetime import UTC, datetime
from uuid import UUID, uuid4

from eventrelay.policy import (
    approved,
    classify,
    encode,
    endpoint_key,
    retry_delay,
    signature,
    verified,
)


class SafetyPolicy(unittest.TestCase):
    def test_approved_destinations(self) -> None:
        for url in (
            "http://169.254.169.254/latest",
            "https://127.0.0.1/",
            "https://10.1.2.3/",
            "https://example.com/",
            "https://8.8.8.8@127.0.0.1/",
            "https://224.0.0.1/",
            "https://8.8.8.8:8443/h",
            "https://8.8.8.8/h?key=private",
        ):
            with self.subTest(url=url):
                self.assertFalse(approved(url, frozenset([url]), True))
        safe = "https://8.8.8.8/hooks"
        local = "http://receiver:8001/success"
        self.assertTrue(approved(safe, frozenset([safe]), False))
        self.assertFalse(approved(safe, frozenset(), False))
        self.assertFalse(approved(local, frozenset([local]), False))
        self.assertTrue(approved(local, frozenset([local]), True))

    def test_retry(self) -> None:
        now = datetime(2025, 1, 1, tzinfo=UTC)
        self.assertEqual(retry_delay(1, "", now, 0), 1)
        self.assertEqual(retry_delay(99, "bad", now, 1), 60)
        self.assertEqual(retry_delay(1, "99999", now), 120)
        self.assertEqual(retry_delay(1, "Wed, 01 Jan 2025 00:01:00 GMT", now), 60)
        self.assertEqual(retry_delay(1, "-9", now, 0), 1)

    def test_http_classes(self) -> None:
        for code in (200, 201, 204, 299):
            self.assertEqual(classify(code), "success")
        for code in (408, 429, 500, 503, 599):
            self.assertEqual(classify(code), "transient")
        for code in (301, 400, 401, 404, 410):
            self.assertEqual(classify(code), "permanent")

    def test_signing_contract(self) -> None:
        event = UUID(int=1)
        key = endpoint_key(bytes(32), uuid4())
        body = encode({"b": "café", "a": True})
        self.assertEqual(body, b'{"a":true,"b":"caf\\u00e9"}')
        mac = signature(key, event, "1000", body)
        self.assertEqual(
            mac, hmac.new(key, f"{event}.1000.".encode() + body, hashlib.sha256).hexdigest()
        )
        self.assertTrue(verified(key, event, "1000", body, mac, 1300))
        self.assertFalse(verified(key, event, "1000", body, mac, 1301))
        self.assertFalse(verified(key, event, "1000", body + b" ", mac, 1000))
        self.assertFalse(verified(key, uuid4(), "1000", body, mac, 1000))
        self.assertFalse(verified(key, event, "x", body, mac, 1000))
        self.assertFalse(verified(key, event, "1000", body, "é", 1000))
