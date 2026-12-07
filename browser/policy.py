"""Browser selection and dashboard embed policy."""

from __future__ import annotations

from urllib.parse import urlparse


class EmbedPolicy:
    # 2026-07-15 bug fix: google.com, microsoft/office/live, and the bank
    # patterns from the original actions._BROWSER_ONLY_HOSTS list were dropped
    # when policy moved here -- those sites send X-Frame-Options/CSP and
    # rendered as a blank iframe widget. Restored. (youtube.com/embed/* is
    # still allowed by the explicit exception in allows().)
    DEFAULT_EXTERNAL_HOSTS = (
        "google.com",
        "accounts.google.com",
        "gmail.com",
        "mail.google.com",
        "youtube.com",
        "youtu.be",
        "facebook.com",
        "instagram.com",
        "x.com",
        "twitter.com",
        "netflix.com",
        "amazon.",
        "paypal.com",
        "github.com",
        "reddit.com",
        "linkedin.com",
        "outlook.com",
        "office.com",
        "live.com",
        "microsoft.com",
        "bank",
        "chase.com",
        "wellsfargo.com",
    )

    def __init__(self, external_hosts: tuple[str, ...] | None = None) -> None:
        self.external_hosts = tuple(external_hosts or self.DEFAULT_EXTERNAL_HOSTS)

    def allows(self, url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in {"http", "https"} or not host:
            return False
        if "youtube.com" in host and parsed.path.startswith("/embed"):
            return True
        return not any(blocked in host for blocked in self.external_hosts)


class BrowserSelector:
    def __init__(self, adapters: dict[str, object], embed_policy: EmbedPolicy | None = None) -> None:
        self.adapters = dict(adapters)
        self.embed_policy = embed_policy or EmbedPolicy()

    @staticmethod
    def _available(adapter: object | None) -> bool:
        if adapter is None:
            return False
        available = getattr(adapter, "available", True)
        return bool(available() if callable(available) else available)

    def select(self, url: str, preference: str = "auto"):
        normalized = preference.strip().lower()
        if normalized not in {"auto", "embedded", "external", "automation"}:
            raise ValueError(f"Unknown browser preference: {preference}")
        if normalized == "embedded":
            if not self.embed_policy.allows(url):
                return self.adapters.get("external")
            preferred = self.adapters.get("embedded")
            return preferred if self._available(preferred) else self.adapters.get("external")
        if normalized == "automation":
            preferred = self.adapters.get("automation")
            return preferred if self._available(preferred) else self.adapters.get("external")
        if normalized == "external":
            return self.adapters.get("external")
        # 2026-12-03 (live log): "Open jbssecurites.com on chrome" opened inside
        # the dashboard, and the owner had to ask for the dashboard to go away
        # again. Websites open in the real browser unless the dashboard is asked for.
        external = self.adapters.get("external")
        if self._available(external):
            return external
        if self.embed_policy.allows(url):
            embedded = self.adapters.get("embedded")
            if self._available(embedded):
                return embedded
        automation = self.adapters.get("automation")
        if self._available(automation):
            return automation
        return self.adapters.get("external")
