import socket
import unittest

from cadai import netguard
from cadai.planner.base import PlanRequest
from cadai.planner.ollama import OllamaPlanner


class NetguardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        netguard.install_guard(allow_outbound=False)

    def test_loopback_is_recognised(self):
        for host in ("127.0.0.1", "localhost", "::1", "127.0.0.2"):
            self.assertTrue(netguard.is_loopback(host), host)
        for host in ("example.com", "8.8.8.8", "0.0.0.0", ""):
            self.assertFalse(netguard.is_loopback(host), host)

    def test_outbound_connection_is_blocked(self):
        with self.assertRaises(netguard.OfflineViolation):
            socket.create_connection(("example.com", 443), timeout=2)

    def test_loopback_connection_is_allowed(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                pass

    def test_remote_model_endpoints_are_refused(self):
        with self.assertRaises(netguard.OfflineViolation):
            netguard.require_loopback("https://api.openai.com/v1/chat/completions", purpose="model")
        self.assertEqual(netguard.require_loopback("http://127.0.0.1:11434/api/chat"), "127.0.0.1")

    def test_cloud_model_tags_are_refused(self):
        planner = OllamaPlanner(host="127.0.0.1", port=11434, model="llama3:cloud")
        with self.assertRaises(Exception):
            planner.plan(PlanRequest(prompt="rectangle 10x10"))

    def test_guard_status_reports_policy(self):
        status = netguard.guard_status()
        self.assertTrue(status["installed"])
        self.assertEqual(status["policy"], "loopback-only")


if __name__ == "__main__":
    unittest.main()
