"""A small local login site for repeatable browser tests.

It runs on 127.0.0.1 with a random port. Pages:
  /login         same-page email and password form
  /two-step      email first, Continue, then password on /two-step/password
  /custom        unusual field labels (Work email / Secret code)
  /               dashboard when signed in, login form when signed out
  /dashboard     signed in only
  /logout        clears the session

Use it as a context manager:

    with LocalLoginSite() as site:
        browser_control.run(
            "browser_open", {"url": site.base_url + "/login"}, site.base_url
        )
"""

from __future__ import annotations

import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlparse

USERNAME = "demo@example.test"
PASSWORD = "Right-pass-123!"
COOKIE = "ultron_session=ok"


def _page(title: str, body: str) -> bytes:
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title></head>"
        f"<body>{body}</body></html>"
    ).encode("utf-8")


def _login_form(
    error: str = "",
    email_label: str = "Email address",
    password_label: str = "Password",
    action: str = "/login",
    button: str = "Sign in",
) -> bytes:
    err = f"<p class='error'>{html.escape(error)}</p>" if error else ""
    body = (
        f"{err}<form method='post' action='{html.escape(action)}'>"
        f"<label for='email'>{html.escape(email_label)}</label>"
        "<input id='email' name='email' type='email' autocomplete='username'>"
        f"<label for='password'>{html.escape(password_label)}</label>"
        "<input id='password' name='password' type='password' "
        "autocomplete='current-password'>"
        f"<button type='submit'>{html.escape(button)}</button></form>"
    )
    return _page("Example Login", body)


def _email_step(error: str = "") -> bytes:
    err = f"<p class='error'>{html.escape(error)}</p>" if error else ""
    body = (
        f"{err}<form method='post' action='/two-step'>"
        "<label for='email'>Email address</label>"
        "<input id='email' name='email' type='email' autocomplete='username'>"
        "<button type='submit'>Continue</button></form>"
    )
    return _page("Example Two Step", body)


def _password_step(error: str = "") -> bytes:
    err = f"<p class='error'>{html.escape(error)}</p>" if error else ""
    body = (
        f"{err}<form method='post' action='/two-step/password'>"
        "<label for='password'>Passphrase</label>"
        "<input id='password' name='password' type='password' "
        "autocomplete='current-password'>"
        "<button type='submit'>Sign in</button></form>"
    )
    return _page("Example Two Step Password", body)


def _dashboard() -> bytes:
    return _page(
        "Dashboard",
        "<h1>Dashboard</h1><p>Signed in</p><a href='/logout'>Sign out</a>",
    )


class _Handler(BaseHTTPRequestHandler):
    server_version = "UltronLocalLogin/1.0"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return None

    def _signed_in(self) -> bool:
        return COOKIE in (self.headers.get("Cookie") or "")

    def _send(
        self,
        body: bytes,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location: str, clear_cookie: bool = False) -> None:
        headers = {"Location": location}
        if clear_cookie:
            headers["Set-Cookie"] = "ultron_session=; Max-Age=0; Path=/"
        self._send(b"", status=303, headers=headers)

    def _form(self) -> dict[str, str]:
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 10000)
        except ValueError:
            length = 0
        raw = self.rfile.read(length).decode("utf-8", "replace")
        parsed = parse_qs(raw)
        return {key: values[0] for key, values in parsed.items() if values}

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/logout":
            self._redirect("/login", clear_cookie=True)
            return
        if path == "/dashboard":
            if self._signed_in():
                self._send(_dashboard())
            else:
                self._redirect("/login")
            return
        if path == "/two-step":
            self._send(_email_step())
            return
        if path == "/two-step/password":
            self._send(_password_step())
            return
        if path == "/custom":
            self._send(
                _login_form(
                    email_label="Work email",
                    password_label="Secret code",
                    action="/custom",
                    button="Sign in",
                )
            )
            return
        if path == "/":
            self._send(_dashboard() if self._signed_in() else _login_form())
            return
        if path == "/login":
            self._send(_login_form())
            return
        self._send(_page("Not Found", "<p>Not found</p>"), status=404)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        form = self._form()
        email = form.get("email", "")
        password = form.get("password", "")
        if path in ("/login", "/custom"):
            if email != USERNAME:
                self._send(_login_form("Couldn't find your account."))
                return
            if password != PASSWORD:
                self._send(_login_form("Wrong password. Try again."))
                return
            self._send(
                b"",
                status=303,
                headers={"Location": "/dashboard", "Set-Cookie": f"{COOKIE}; Path=/"},
            )
            return
        if path == "/two-step":
            if email != USERNAME:
                self._send(_email_step("Couldn't find your account."))
                return
            self._redirect("/two-step/password")
            return
        if path == "/two-step/password":
            if password != PASSWORD:
                self._send(_password_step("Incorrect password."))
                return
            self._send(
                b"",
                status=303,
                headers={"Location": "/dashboard", "Set-Cookie": f"{COOKIE}; Path=/"},
            )
            return
        self._send(_page("Not Found", "<p>Not found</p>"), status=404)


class LocalLoginSite:
    """Start the local site on a random loopback port."""

    def __init__(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self) -> LocalLoginSite:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
