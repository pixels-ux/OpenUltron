"""Built-in login steps for common sites.

The browser tools use these hints to find the right fields. The Settings page
also shows the steps with each saved login. They are plain data: update this
file to add a site or change a selector label.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

RECIPES: list[dict[str, Any]] = [
    {
        "id": "google",
        "label": "Google / Gmail",
        "domains": ("accounts.google.com", "google.com", "mail.google.com"),
        "words": ("gmail", "google"),
        "username_labels": ("Email or phone", "Email"),
        "password_labels": ("Enter your password", "Password"),
        "manual_only": True,
        "steps": (
            "Open the Google sign-in page.",
            "Google blocks passwords typed by an automated browser. If it shows "
            "'This browser or app may not be secure', use browser_sign_in.",
            "In the normal Chrome window, enter the email, then the password. "
            "Ultron can type them with desktop_type and saved_password.",
            "Finish any code, passkey or captcha by hand.",
            "Close the window, then call browser_check_login to confirm the login.",
        ),
    },
    {
        "id": "google_classroom",
        "label": "Google Classroom",
        "domains": ("classroom.google.com",),
        "words": ("classroom",),
        "username_labels": ("Email or phone", "Email"),
        "password_labels": ("Enter your password", "Password"),
        "manual_only": True,
        "steps": (
            "Sign in with the Google account first.",
            "If Google blocks the login, use browser_sign_in and finish in the "
            "normal Chrome window.",
            "After sign-in, open classroom.google.com.",
            "Close the sign-in window and call browser_check_login with "
            "https://classroom.google.com to confirm.",
        ),
    },
    {
        "id": "microsoft",
        "label": "Microsoft / Outlook",
        "domains": (
            "login.live.com",
            "login.microsoftonline.com",
            "outlook.live.com",
            "outlook.office.com",
            "office.com",
            "microsoft.com",
        ),
        "words": ("outlook", "hotmail", "microsoft", "office"),
        "username_labels": ("Email, phone, or Skype", "Email"),
        "password_labels": ("Password",),
        "manual_only": False,
        "steps": (
            "Enter the Microsoft email or phone.",
            "Click Next, then enter the password.",
            "Finish any code, passkey or captcha by hand.",
            "If Microsoft blocks the browser, finish the sign-in by hand in a "
            "normal Chrome window.",
        ),
    },
    {
        "id": "github",
        "label": "GitHub",
        "domains": ("github.com",),
        "words": ("github",),
        "username_labels": ("Username or email address", "Username"),
        "password_labels": ("Password",),
        "manual_only": False,
        "steps": (
            "Enter the GitHub username or email.",
            "Enter the password.",
            "Finish two-factor codes or passkeys by hand.",
        ),
    },
    {
        "id": "apple",
        "label": "Apple ID / iCloud",
        "domains": ("appleid.apple.com", "icloud.com", "apple.com"),
        "words": ("apple", "icloud"),
        "username_labels": ("Apple ID", "Email or Phone Number"),
        "password_labels": ("Password",),
        "manual_only": False,
        "steps": (
            "Enter the Apple ID email.",
            "Enter the password.",
            "Approve the sign-in on a trusted device or finish the code by hand.",
        ),
    },
    {
        "id": "bank",
        "label": "Bank portal",
        "domains": (),
        "words": (
            "bank",
            "netbanking",
            "net banking",
            "internet banking",
            "hdfc",
            "icici",
            "sbi",
            "axis",
            "kotak",
        ),
        "username_labels": (
            "Customer ID",
            "User ID",
            "Username",
            "Net banking",
            "Login ID",
        ),
        "password_labels": ("Password", "Net banking password", "IPIN"),
        "manual_only": False,
        "steps": (
            "Check the site address before you type anything.",
            "Enter the customer or user ID, then the password.",
            "Never type an OTP, PIN or card number automatically. Ask the user "
            "to finish those steps.",
            "Stop and ask the user if the page looks different from the bank's "
            "normal sign-in page.",
        ),
    },
]


def for_site(*values: str) -> dict[str, Any] | None:
    """Find a recipe from a site URL, saved name or list of those values."""
    text = " ".join(str(v or "").strip().lower() for v in values if v)
    if not text:
        return None
    hosts: list[str] = []
    for value in values:
        raw = str(value or "").strip()
        if not raw:
            continue
        url = raw if "://" in raw else f"https://{raw}"
        host = (urlparse(url).hostname or "").lower()
        if host:
            hosts.append(host)
    for recipe in RECIPES:
        for host in hosts:
            for domain in recipe["domains"]:
                if host == domain or host.endswith("." + domain):
                    return recipe
    for recipe in RECIPES:
        for word in recipe["words"]:
            if word in text:
                return recipe
    return None


def all_recipes() -> list[dict[str, str]]:
    """Simple list for API responses."""
    return [
        {
            "id": r["id"],
            "label": r["label"],
            "manual_only": bool(r["manual_only"]),
            "steps": list(r["steps"]),
        }
        for r in RECIPES
    ]
