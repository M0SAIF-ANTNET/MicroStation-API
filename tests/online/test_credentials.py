"""The provider key lives in memory, is never echoed, and never reaches a file."""
import json
import unittest

from cadai.online.credentials import ProviderSession
from cadai.online.policy import OnlinePolicy, OnlineRefused

KEY = "sk-test-0123456789abcdef"


class ProviderSessionTests(unittest.TestCase):
    def test_configure_then_describe_without_the_key(self):
        session = ProviderSession()
        described = session.configure(provider="openai", model="gpt-4.1-mini", key=KEY)
        self.assertTrue(described["key_configured"])
        self.assertEqual(described["host"], "api.openai.com")
        self.assertNotIn(KEY, json.dumps(described))
        self.assertNotIn(KEY[:8], json.dumps(described))

    def test_clear_forgets_the_key(self):
        session = ProviderSession()
        session.configure(provider="openai", model="m", key=KEY)
        session.clear()
        self.assertFalse(session.describe()["key_configured"])
        with self.assertRaises(OnlineRefused):
            session.key()

    def test_an_unknown_provider_is_refused(self):
        with self.assertRaises(OnlineRefused) as caught:
            ProviderSession().configure(provider="custom", model="m", key=KEY)
        self.assertIn("catalog", str(caught.exception))

    def test_a_model_id_is_validated(self):
        with self.assertRaises(OnlineRefused):
            ProviderSession().configure(provider="openai", model="bad model with spaces", key=KEY)

    def test_a_key_with_spaces_is_refused_without_echoing_it(self):
        secret = "sk with spaces and words"
        with self.assertRaises(OnlineRefused) as caught:
            ProviderSession().configure(provider="openai", model="m", key=secret)
        self.assertNotIn(secret, str(caught.exception))
        self.assertNotIn("spaces and words", str(caught.exception))

    def test_an_empty_key_is_refused(self):
        with self.assertRaises(OnlineRefused):
            ProviderSession().configure(provider="openai", model="m", key="   ")

    def test_policy_uses_the_catalog_url_and_no_env_var(self):
        session = ProviderSession()
        session.configure(provider="openrouter", model="openai/gpt-4.1-mini", key=KEY)
        policy = session.policy(OnlinePolicy(mode="public_demo", allowed_hosts=("openrouter.ai",)))
        self.assertEqual(policy.base_url, "https://openrouter.ai/api")
        self.assertEqual(policy.model, "openai/gpt-4.1-mini")
        self.assertEqual(policy.api_key_env, "")
        self.assertEqual(policy.require_host("https://openrouter.ai/api/v1/chat/completions"), "openrouter.ai")

    def test_two_sessions_do_not_share_a_key(self):
        first, second = ProviderSession(), ProviderSession()
        first.configure(provider="openai", model="m", key=KEY)
        self.assertFalse(second.describe()["key_configured"])


if __name__ == "__main__":
    unittest.main()
