"""STEP 17.3: run page lifecycle tests even without a graphical desktop."""
import unittest

from app.gui.navigation import NavigationModel, PAGE_KEYS, PAGES
from app.gui.page_navigator import PageNavigator, PageTransitionError, PageRecoveryError


class FakePage:
    def __init__(self, key, events):
        self.key = key
        self.events = events
        self.visible = False
        self.destroyed = False
        self.fail = set()
        self.show_callback = None

    def record(self, op):
        self.events.append((self.key, op))
        if op in self.fail:
            raise RuntimeError("private test error")

    def grid(self, **kwargs):
        self.record("grid")
        self.visible = True

    def grid_remove(self):
        self.record("remove")
        self.visible = False

    def on_show(self):
        self.record("show")
        if self.show_callback:
            self.show_callback()

    def on_hide(self):
        self.record("hide")

    def on_close(self):
        self.record("close")

    def destroy(self):
        self.record("destroy")
        self.visible = False
        self.destroyed = True


class PageNavigatorTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.created = {}
        self.model = NavigationModel()
        self.selected = None
        self.factory_fail = set()
        self.selection_fail = set()
        self.page_fail = {}
        self.navigator = PageNavigator(self.model, self.factory, self.select)
        self.addCleanup(self.navigator.close)

    def factory(self, spec):
        self.events.append((spec.key, "create"))
        if spec.key in self.factory_fail:
            raise RuntimeError("private factory error")
        page = FakePage(spec.key, self.events)
        page.fail.update(self.page_fail.get(spec.key, ()))
        self.created.setdefault(spec.key, []).append(page)
        return page

    def select(self, spec):
        self.events.append((spec.key, "select"))
        self.selected = spec.key
        if spec.key in self.selection_fail:
            raise RuntimeError("private selection error")

    def assert_active(self, key):
        self.assertEqual(self.navigator.active_key, key)
        self.assertEqual(self.model.current.key, key)
        self.assertEqual(self.selected, key)
        self.assertEqual([k for k, page in self.navigator.pages.items() if page.visible], [key])

    def test_group_and_route_contract(self):
        self.assertEqual(PAGE_KEYS, ("home", "employees", "cards", "attendance", "schedules",
                                    "attendance_review", "payroll_policy", "payroll", "audit", "system"))
        self.assertEqual(tuple(dict.fromkeys(p.section for p in PAGES)), ("업무", "급여", "운영"))

    def test_first_navigation_is_lazy(self):
        self.assertTrue(self.navigator.show("audit"))
        self.assertEqual(self.events, [("audit", op) for op in ("create", "grid", "show", "select")])
        self.assertEqual(list(self.navigator.pages), ["audit"])
        self.assert_active("audit")

    def test_every_route_switches_and_cache_preserves_instances(self):
        for key in (*PAGE_KEYS, *reversed(PAGE_KEYS)):
            self.navigator.show(key)
            self.assert_active(key)
        self.assertEqual(set(self.created), set(PAGE_KEYS))
        self.assertTrue(all(len(values) == 1 for values in self.created.values()))

    def test_successful_lifecycle_order(self):
        self.navigator.show("home")
        self.events.clear()
        self.navigator.show("employees")
        self.assertEqual(self.events, [("employees", "create"), ("home", "hide"),
                                      ("home", "remove"), ("employees", "grid"),
                                      ("employees", "show"), ("employees", "select")])

    def test_same_route_no_lifecycle_calls(self):
        self.navigator.show("home")
        self.events.clear()
        self.assertFalse(self.navigator.show("home"))
        self.assertEqual(self.events, [])

    def test_unknown_route_preserves_old_page(self):
        self.navigator.show("home")
        self.events.clear()
        with self.assertRaises(KeyError):
            self.navigator.show("unknown")
        self.assert_active("home")
        self.assertEqual(self.events, [])

    def test_factory_failure_keeps_visible_page_without_hide(self):
        self.navigator.show("home")
        self.events.clear()
        self.factory_fail.add("employees")
        with self.assertRaises(PageTransitionError) as failure:
            self.navigator.show("employees")
        self.assertNotIn("private", str(failure.exception))
        self.assertEqual(self.events, [("employees", "create")])
        self.assert_active("home")
        self.assertNotIn("employees", self.navigator.pages)

    def test_on_show_failure_discards_target_and_restores_previous(self):
        self.navigator.show("home")
        self.page_fail["employees"] = {"show"}
        with self.assertRaises(PageTransitionError):
            self.navigator.show("employees")
        self.assert_active("home")
        self.assertTrue(self.created["employees"][0].destroyed)
        self.assertNotIn("employees", self.navigator.pages)
        self.page_fail.clear()
        self.assertTrue(self.navigator.show("employees"))
        self.assert_active("employees")
        self.assertEqual(len(self.created["employees"]), 2)

    def test_cached_failed_target_is_recreated_on_retry(self):
        self.navigator.show("home")
        self.navigator.show("employees")
        old_target = self.navigator.pages["home"]
        old_target.fail.add("show")
        with self.assertRaises(PageTransitionError):
            self.navigator.show("home")
        self.assert_active("employees")
        self.assertTrue(old_target.destroyed)
        self.assertTrue(self.navigator.show("home"))
        self.assertIsNot(old_target, self.navigator.pages["home"])

    def test_old_hide_failure_restores_previous(self):
        self.navigator.show("home")
        self.navigator.pages["home"].fail.add("hide")
        with self.assertRaises(PageTransitionError):
            self.navigator.show("cards")
        self.assert_active("home")
        self.assertTrue(self.created["cards"][0].destroyed)
        self.assertNotIn(("cards", "show"), self.events)

    def test_target_grid_failure_restores_previous(self):
        self.navigator.show("home")
        self.page_fail["cards"] = {"grid"}
        with self.assertRaises(PageTransitionError):
            self.navigator.show("cards")
        self.assert_active("home")
        self.assertTrue(self.created["cards"][0].destroyed)
        self.assertNotIn(("cards", "show"), self.events)

    def test_selection_render_failure_restores_header_and_route(self):
        self.navigator.show("home")
        self.selection_fail.add("cards")
        with self.assertRaises(PageTransitionError):
            self.navigator.show("cards")
        self.assert_active("home")
        self.assertTrue(self.created["cards"][0].destroyed)

    def test_rollback_failure_closes_all_pages(self):
        self.navigator.show("home")
        self.navigator.pages["home"].fail.add("show")
        self.page_fail["cards"] = {"show"}
        with self.assertRaises(PageRecoveryError):
            self.navigator.show("cards")
        self.assertTrue(self.navigator.closed)
        self.assertIsNone(self.navigator.active_key)
        self.assertEqual(self.navigator.pages, {})
        self.assertTrue(all(p.destroyed for pages in self.created.values() for p in pages))
        self.assertFalse(self.navigator.show("audit"))

    def test_rollback_failure_when_target_cannot_be_hidden(self):
        self.navigator.show("home")
        self.page_fail["cards"] = {"show", "remove"}
        with self.assertRaises(PageRecoveryError):
            self.navigator.show("cards")
        self.assertTrue(self.navigator.closed)
        self.assertFalse(self.navigator.pages)

    def test_initial_failure_does_not_commit_route(self):
        self.page_fail["audit"] = {"show"}
        with self.assertRaises(PageTransitionError):
            self.navigator.show("audit")
        self.assertIsNone(self.navigator.active_key)
        self.assertEqual(self.model.current.key, "home")
        self.assertEqual(self.navigator.pages, {})

    def test_nested_navigation_during_hook_is_ignored(self):
        self.navigator.show("home")
        self.navigator.show("employees")
        results = []
        self.navigator.pages["home"].show_callback = lambda: results.append(self.navigator.show("audit"))
        self.navigator.show("home")
        self.assertEqual(results, [False])
        self.assertNotIn("audit", self.navigator.pages)
        self.assert_active("home")

    def test_close_is_idempotent_and_calls_hooks_for_cached_pages(self):
        self.navigator.show("home")
        self.navigator.show("employees")
        self.events.clear()
        self.navigator.close()
        self.navigator.close()
        self.assertEqual(self.events, [("employees", "hide"),
                                      ("home", "close"), ("home", "destroy"),
                                      ("employees", "close"), ("employees", "destroy")])
        self.assertEqual(self.navigator.pages, {})
        self.assertIsNone(self.navigator.active_key)
        self.assertFalse(self.navigator.show("home"))

    def test_cleanup_failure_does_not_prevent_remaining_pages_from_closing(self):
        self.navigator.show("home")
        self.navigator.show("employees")
        self.navigator.pages["home"].fail.add("close")
        self.navigator.pages["employees"].fail.add("hide")
        with self.assertLogs("app.gui.page_navigator", level="WARNING") as logs:
            self.navigator.close()
        self.assertEqual(len(logs.output), 2)
        self.assertNotIn("private", "\n".join(logs.output))
        self.assertTrue(all(p.destroyed for pages in self.created.values() for p in pages))

if __name__ == "__main__":
    unittest.main()
