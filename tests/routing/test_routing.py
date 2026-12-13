"""Routing decides what a provider may be asked, and what it may never be asked."""
import unittest

from cadai.routing import decide, summary, RouteContext


def open_path(**overrides):
    values = dict(content_class="public", online_mode="public_demo", provider_configured=True,
                  key_configured=True, host_allowed=True, network_allowed=True)
    values.update(overrides)
    return RouteContext(**values)


class RoutingTests(unittest.TestCase):
    def test_a_local_success_is_never_routed(self):
        decision = decide("local_ok", open_path())
        self.assertEqual(decision["action"], "none")
        self.assertFalse(decision["routable"])

    def test_an_engine_limit_is_never_a_provider_job(self):
        decision = decide("engine_unsupported", open_path())
        self.assertEqual(decision["action"], "stop")
        self.assertFalse(decision["routable"])
        self.assertEqual(decision["blockers"][0]["code"], "engine_unsupported")
        self.assertIn("nothing is sent", decision["blockers"][0]["text"])

    def test_a_connection_failure_is_never_routed_automatically(self):
        decision = decide("local_unavailable", open_path())
        self.assertEqual(decision["action"], "retry_local")
        self.assertFalse(decision["routable"])
        self.assertEqual(decision["blockers"][0]["code"], "local_unavailable")

    def test_missing_dimensions_are_input_not_a_provider_job(self):
        decision = decide("missing_input", open_path())
        self.assertEqual(decision["action"], "needs_input")
        self.assertFalse(decision["routable"])

    def test_company_content_blocks_even_a_fully_configured_path(self):
        decision = decide("local_planning_failure", open_path(content_class="company"))
        self.assertEqual(decision["action"], "stop")
        self.assertFalse(decision["routable"])
        self.assertEqual(decision["blockers"][0]["code"], "content_private")

    def test_an_unlabelled_source_is_company(self):
        decision = decide("local_planning_failure", open_path(content_class=""))
        self.assertEqual(decision["action"], "stop")

    def test_a_public_planning_failure_offers_review_only(self):
        decision = decide("local_planning_failure", open_path())
        self.assertEqual(decision["action"], "offer_online")
        self.assertTrue(decision["routable"])
        self.assertNotEqual(decision["action"], "send")

    def test_company_mode_blocks_the_offer(self):
        decision = decide("local_planning_failure", open_path(online_mode="disabled"))
        self.assertEqual(decision["action"], "stop")
        self.assertEqual(decision["blockers"][0]["code"], "company_mode")

    def test_a_missing_key_blocks_the_offer(self):
        decision = decide("local_planning_failure", open_path(key_configured=False))
        self.assertEqual(decision["action"], "stop")
        self.assertIn("key_missing", [item["code"] for item in decision["blockers"]])

    def test_a_host_outside_the_allow_list_blocks_the_offer(self):
        decision = decide("local_planning_failure", open_path(host_allowed=False))
        self.assertEqual(decision["action"], "stop")
        self.assertIn("host_not_allowed", [item["code"] for item in decision["blockers"]])

    def test_a_blocked_network_blocks_the_offer(self):
        decision = decide("local_planning_failure", open_path(network_allowed=False))
        self.assertIn("network_blocked", [item["code"] for item in decision["blockers"]])

    def test_summary_counts_each_outcome(self):
        rows = [decide("local_ok", open_path()), decide("local_planning_failure", open_path()),
                decide("engine_unsupported", open_path())]
        self.assertEqual(summary(rows), {"sections": 3, "local": 1, "offer_online": 1, "blocked": 1})


if __name__ == "__main__":
    unittest.main()
