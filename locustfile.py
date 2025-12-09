"""
Locust load-test scenario for password reset endpoints.

Run with:
    locust -f backend/locustfile.py --host=http://localhost:8000 --users 100 --spawn-rate 10
"""

import os
import random
from typing import List

from locust import HttpUser, between, task


TEST_EMAILS: List[str] = [
    "loadtest-1@example.com",
    "loadtest-2@example.com",
    "loadtest-3@example.com",
    "loadtest-4@example.com",
]


class PasswordResetUser(HttpUser):
    """
    Simulates a user requesting password reset links repeatedly.
    """

    wait_time = between(1, 5)

    def _fake_token(self) -> str:
        return os.getenv("LOCUST_FAKE_TOKEN", "bogus-token")

    @task(5)
    def request_password_reset(self):
        payload = {"email": random.choice(TEST_EMAILS)}
        with self.client.post(
            "/api/auth/password-reset/request/",
            json=payload,
            name="password-reset-request",
            catch_response=True,
        ) as response:
            if response.status_code not in (200, 202):
                response.failure(f"Unexpected status {response.status_code}")

    @task(1)
    def confirm_password_reset(self):
        payload = {
            "token": self._fake_token(),
            "new_password": "DummyPass123!",
        }
        with self.client.post(
            "/api/auth/password-reset/confirm/",
            json=payload,
            name="password-reset-confirm",
            catch_response=True,
        ) as response:
            # Invalid token is expected, so we only care about latency.
            if response.status_code not in (400, 404):
                response.failure(f"Unexpected status {response.status_code}")
