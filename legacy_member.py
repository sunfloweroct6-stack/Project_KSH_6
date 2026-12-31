"""T06 regression fixtures: real login, protected POSTs and per-thread request contexts."""
import re
import secrets
from contextlib import contextmanager
from unittest.mock import patch

from flask_login import current_user

from app import app
from auth_store import create_user
import storage


def csrf(client, path):
    response = client.get(path)
    token = re.search(r'name="csrf_token"\s+value="([^"]+)"', response.get_data(as_text=True))
    if response.status_code != 200 or token is None:
        raise AssertionError(f"CSRF form unavailable: {path} ({response.status_code})")
    return token.group(1)


class Member:
    def __init__(self, case, temp_root):
        if not storage.DB.resolve().is_relative_to(temp_root.resolve()) or not storage.DB.is_file():
            raise RuntimeError("Expected an initialized temporary DB")
        settings = patch.dict(app.config, TESTING=True, SESSION_COOKIE_SECURE=False,
                              WTF_CSRF_ENABLED=True, SECRET_KEY=secrets.token_hex(32))
        settings.start()
        case.addCleanup(settings.stop)
        self.password = secrets.token_urlsafe(24)
        self.name = "legacy_member"
        self.uid = create_user(self.name, self.password).id
        self.client = self.login()
        self.token = csrf(self.client, "/account")
        key = app.config["SESSION_COOKIE_NAME"]
        self.cookie = key + "=" + self.client.get_cookie(key).value

    def login(self):
        client = app.test_client()
        response = client.post("/login", data=dict(username=self.name, password=self.password,
                                                    csrf_token=csrf(client, "/login")))
        if response.status_code != 303 or response.location != "/":
            raise AssertionError("Temporary member login failed")
        return client

    @contextmanager
    def fresh_client(self):
        with self.login() as client:
            yield client

    def get(self, *args, **kwargs):
        return self.client.get(*args, **kwargs)

    def post(self, url, *, data=None, **kwargs):
        fields = dict(data or {})
        fields.setdefault("csrf_token", self.token)
        return self.client.post(url, data=fields, **kwargs)

    def call(self, func, *args, **kwargs):
        # Workers receive separate Flask contexts. No shared request or global user patch.
        with app.test_request_context("/", headers={"Cookie": self.cookie}):
            if not current_user.is_authenticated or current_user.id != self.uid:
                raise AssertionError("Store operation requires the fixture owner's session")
            return func(*args, **kwargs)
