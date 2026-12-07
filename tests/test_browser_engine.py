import unittest
from types import SimpleNamespace

from browser import (
    AutomationBrowserAdapter,
    BrowserLocation,
    BrowserManager,
    BrowserSelector,
    BrowserTab,
    DashboardEmbedAdapter,
    DownloadState,
    DownloadTracker,
    EmbedPolicy,
    PageReader,
    SystemBrowserAdapter,
    TabRegistry,
)
from browser.mocks import MockBrowserAdapter, MockFetchBackend, MockFetchResponse
from browser.models import new_browser_id
from core import ResultStatus
from desktop import WindowInfo


class BrowserPolicyAndNavigationTests(unittest.TestCase):
    def test_embed_policy_keeps_accounts_external_but_allows_youtube_embed(self):
        policy = EmbedPolicy()
        self.assertFalse(policy.allows("https://youtube.com/watch?v=abc"))
        self.assertFalse(policy.allows("https://accounts.google.com/login"))
        self.assertTrue(policy.allows("https://youtube.com/embed/abcdefghijk"))
        self.assertTrue(policy.allows("https://example.com/article"))

    def test_selector_uses_requested_adapter_and_external_fallback(self):
        embedded = MockBrowserAdapter(BrowserLocation.EMBEDDED, available=False)
        automation = MockBrowserAdapter(BrowserLocation.AUTOMATION, available=False)
        external = MockBrowserAdapter(BrowserLocation.EXTERNAL)
        selector = BrowserSelector(
            {"embedded": embedded, "automation": automation, "external": external}
        )
        self.assertIs(selector.select("https://example.com", "embedded"), external)
        self.assertIs(selector.select("https://example.com", "automation"), external)
        self.assertIs(selector.select("https://youtube.com", "auto"), external)

    def test_verified_youtube_navigation_records_where_it_opened(self):
        external = MockBrowserAdapter(BrowserLocation.EXTERNAL, verified=True)
        manager = BrowserManager({"external": external})
        result = manager.navigate("youtube.com", preference="external")
        self.assertEqual(result.status, ResultStatus.SUCCESS)
        self.assertTrue(result.verified)
        self.assertEqual(result.location, BrowserLocation.EXTERNAL)
        self.assertIsNotNone(result.window_handle)
        tab = manager.tabs.get(result.tab_id)
        self.assertEqual(tab.current_url, "https://youtube.com")
        self.assertTrue(tab.verified)

    def test_priority_url_tool_preserves_structured_browser_evidence(self):
        import browser.runtime as runtime
        from tools.priority import priority_registry

        previous = runtime._manager
        external = MockBrowserAdapter(BrowserLocation.EXTERNAL, verified=True)
        runtime.configure_browser_manager(adapters={"external": external})
        try:
            result = priority_registry.execute("url.open", url="https://youtube.com")
            self.assertEqual(result.status, ResultStatus.SUCCESS)
            self.assertEqual(result.data["location"], BrowserLocation.EXTERNAL.value)
            self.assertTrue(result.data["verified"])
            self.assertTrue(result.verification.verified)
        finally:
            runtime._manager = previous

    def test_unobserved_navigation_is_partial_and_never_claimed_open(self):
        external = MockBrowserAdapter(BrowserLocation.EXTERNAL, verified=False)
        manager = BrowserManager({"external": external})
        result = manager.navigate("https://youtube.com", preference="external")
        self.assertEqual(result.status, ResultStatus.PARTIAL)
        self.assertFalse(result.verified)
        self.assertIn("couldn't verify", result.message)

    def test_auto_navigation_falls_back_from_unverified_embed_to_external(self):
        embedded = MockBrowserAdapter(BrowserLocation.EMBEDDED, verified=False)
        external = MockBrowserAdapter(BrowserLocation.EXTERNAL, verified=True)
        manager = BrowserManager({"embedded": embedded, "external": external})
        # the dashboard embed is only tried when asked for; it still falls back if unverified
        result = manager.navigate("https://example.com", preference="embedded")
        self.assertEqual(result.status, ResultStatus.SUCCESS)
        self.assertEqual(result.location, BrowserLocation.EXTERNAL)
        self.assertEqual(result.metadata["fallback_from"], embedded.name)
        self.assertEqual(embedded.urls, ["https://example.com"])
        self.assertEqual(external.urls, ["https://example.com"])

    def test_auto_navigation_uses_the_real_browser(self):
        # 2026-12-03: websites open in the real browser, not inside the dashboard
        embedded = MockBrowserAdapter(BrowserLocation.EMBEDDED, verified=True)
        external = MockBrowserAdapter(BrowserLocation.EXTERNAL, verified=True)
        manager = BrowserManager({"embedded": embedded, "external": external})
        result = manager.navigate("https://example.com", preference="auto")
        self.assertEqual(result.location, BrowserLocation.EXTERNAL)
        self.assertEqual(embedded.urls, [])

    def test_redirect_is_recorded_but_not_exactly_verified(self):
        automated = MockBrowserAdapter(
            BrowserLocation.AUTOMATION,
            verified=True,
            final_url="https://example.com/login",
        )
        manager = BrowserManager({"automation": automated})
        result = manager.navigate("https://example.com/account", preference="automation")
        self.assertEqual(result.status, ResultStatus.PARTIAL)
        self.assertEqual(result.final_url, "https://example.com/login")
        self.assertFalse(result.verified)

    def test_focus_tab_calls_matching_adapter_and_updates_active_tab(self):
        embedded = MockBrowserAdapter(BrowserLocation.EMBEDDED)
        manager = BrowserManager({"embedded": embedded})
        first = manager.navigate("https://example.com", preference="embedded")
        second = manager.navigate("https://example.org", preference="embedded")
        self.assertEqual(manager.tabs.active().tab_id, second.tab_id)
        focused = manager.focus_tab(first.tab_id)
        self.assertEqual(focused.status, ResultStatus.SUCCESS)
        self.assertEqual(manager.tabs.active().tab_id, first.tab_id)
        self.assertEqual(embedded.focused, [first.tab_id])

    def test_system_adapter_verifies_youtube_from_visible_browser_window(self):
        desktop = _MockDesktopForBrowser()
        adapter = SystemBrowserAdapter(desktop)
        result = adapter.navigate("https://youtube.com/watch?v=abc", timeout=0)
        self.assertTrue(result.navigation_requested)
        self.assertTrue(result.verified)
        self.assertEqual(result.window_handle, 77)
        self.assertEqual(result.browser_name, "Google Chrome")
        self.assertEqual(result.metadata["verification_basis"], "window_title")

    def test_dashboard_embed_adapter_uses_load_state(self):
        import dashboard_bridge

        fake = _FakeBrowserUI()
        dashboard_bridge.set_ui(fake)
        try:
            result = DashboardEmbedAdapter().navigate("https://example.com", timeout=0)
            self.assertTrue(result.verified)
            self.assertEqual(result.location, BrowserLocation.EMBEDDED)
            self.assertEqual(fake.url, "https://example.com")
        finally:
            dashboard_bridge.set_ui(None)


class _MockDesktopForBrowser:
    def __init__(self):
        self.browser = SimpleNamespace(
            open=lambda url: SimpleNamespace(
                navigation_requested=True,
                error_code=None,
                message="sent",
            )
        )
        self.windows = SimpleNamespace(
            list_windows=lambda: (
                WindowInfo(77, 700, "YouTube - Google Chrome", active=True),
            ),
            focus_and_verify=lambda handle: SimpleNamespace(verified=handle == 77),
        )


class _FakeBrowserUI:
    def __init__(self):
        self.url = ""
        self.title = ""
        self.status = "closed"

    def show_website(self, url, title):
        self.url = url
        self.title = title
        self.status = "loaded"

    def get_website_state(self):
        return {"url": self.url, "title": self.title, "status": self.status}


class BrowserModelsAndReadingTests(unittest.TestCase):
    def test_tab_registry_has_one_active_tab_and_promotes_after_close(self):
        tabs = TabRegistry()
        session = new_browser_id("session")
        first = BrowserTab("one", session, "https://one", "https://one", "One", BrowserLocation.EXTERNAL)
        second = BrowserTab("two", session, "https://two", "https://two", "Two", BrowserLocation.EXTERNAL)
        tabs.upsert(first)
        tabs.upsert(second)
        self.assertEqual(tabs.active().tab_id, "two")
        self.assertFalse(tabs.get("one").active)
        tabs.close("two")
        self.assertEqual(tabs.active().tab_id, "one")

    def test_page_reader_tracks_redirect_title_bounds_and_untrusted_label(self):
        html = "<html><head><title> Test &amp; Page </title><script>bad()</script></head><body>Hello <b>world</b> " + ("x" * 500) + "</body></html>"
        fetch = MockFetchBackend(
            MockFetchResponse(html, url="https://example.com/final")
        )
        page = PageReader(fetch, max_chars=100).read("example.com/start")
        self.assertEqual(page.requested_url, "https://example.com/start")
        self.assertEqual(page.final_url, "https://example.com/final")
        self.assertEqual(page.title, "Test & Page")
        self.assertTrue(page.truncated)
        self.assertTrue(page.untrusted)
        self.assertNotIn("bad()", page.text)

    def test_page_reader_blocks_local_and_private_address_literals(self):
        fetch = MockFetchBackend(MockFetchResponse("<p>private</p>"))
        reader = PageReader(fetch)
        for url in ("http://localhost/admin", "http://127.0.0.1", "http://169.254.169.254/latest"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                reader.read(url)
        self.assertEqual(fetch.requests, [])

    def test_download_tracker_reports_progress_completion_and_failure(self):
        tracker = DownloadTracker()
        first = tracker.start("https://example.com/file", filename="file.zip")
        progress = tracker.update(first.download_id, bytes_received=50, total_bytes=100)
        self.assertEqual(progress.state, DownloadState.IN_PROGRESS)
        completed = tracker.complete(first.download_id, target_path="C:/Downloads/file.zip")
        self.assertEqual(completed.state, DownloadState.COMPLETED)
        self.assertIsNotNone(completed.completed_at)

        second = tracker.start("https://example.com/bad")
        failed = tracker.fail(second.download_id, "network")
        self.assertEqual(failed.state, DownloadState.FAILED)
        self.assertEqual(failed.error, "network")

        third = tracker.start("https://example.com/cancel")
        self.assertEqual(tracker.cancel(third.download_id).state, DownloadState.CANCELLED)

    def test_automation_adapter_exposes_controller_final_state(self):
        controller = _MockAutomationController()
        adapter = AutomationBrowserAdapter(controller)
        result = adapter.navigate("https://example.com", timeout=1)
        self.assertTrue(adapter.available)
        self.assertTrue(result.verified)
        self.assertEqual(result.final_url, "https://example.com")
        self.assertTrue(adapter.focus(result.tab_id, None))


class _MockAutomationController:
    def available(self):
        return True

    def navigate(self, url, timeout):
        return {
            "final_url": url,
            "tab_id": "automation_tab",
            "title": "Example",
            "verified": True,
        }

    def focus(self, tab_id):
        return tab_id == "automation_tab"


if __name__ == "__main__":
    unittest.main()
