import threading
import unittest
from unittest.mock import Mock

from engine import Destination


class MetadataThreadGuardTests(unittest.TestCase):
    def make_destination(self):
        destination = Destination.__new__(Destination)
        destination.id = "station-1"
        destination._meta_push_lock = threading.Lock()
        destination._meta_push_pending = False
        destination._meta_push_last_attempt = 0.0
        return destination

    def test_only_one_metadata_update_can_be_in_flight(self):
        destination = self.make_destination()
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def blocked_push(delay=0.0):
            calls.append(delay)
            entered.set()
            release.wait(2.0)

        destination.push_meta = blocked_push
        self.assertTrue(destination.schedule_meta_push())
        self.assertTrue(entered.wait(1.0))
        self.assertFalse(destination.schedule_meta_push())
        self.assertEqual(len(calls), 1)

        release.set()
        for _ in range(100):
            if not destination._meta_push_pending:
                break
            release.wait(0.01)
        self.assertFalse(destination._meta_push_pending)

    def test_failed_or_completed_attempt_is_rate_limited(self):
        destination = self.make_destination()
        destination.push_meta = Mock()
        self.assertTrue(destination.schedule_meta_push())
        for _ in range(100):
            if not destination._meta_push_pending:
                break
            threading.Event().wait(0.01)
        self.assertFalse(destination.schedule_meta_push())
        destination.push_meta.assert_called_once_with(0.0)


if __name__ == "__main__":
    unittest.main()
