"""Exercise first use with a local plan and an isolated Garmin boundary."""
from datetime import date, timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import runner


class FirstPlanTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.plan = runner.Plan(Path(temporary.name) / "runner.json")
        self.day = date.today() + timedelta(days=7)
        self.plan.profile({
            "availability": "Sunday",
            "races": [{"name": "Fixture", "km": 42.195, "date": str(self.day + timedelta(days=100)), "role": "primary"}],
        })
        self.api = Mock(profile_id=1)
        self.connect = self.enter_patch("runner.connect", return_value=self.api)
        self.send = self.enter_patch("publication_queue.send", return_value={"status": "verified_connect"})

    def enter_patch(self, target, **kwargs):
        mocked = patch(target, **kwargs)
        self.addCleanup(mocked.stop)
        return mocked.start()

    def generate(self, day, local_only=False):
        return runner.dispatch(self.plan, "plan_generate", {
            "version": self.plan.s["version"], "reason": "First week", "local_only": local_only,
            "changes": [{"date": str(day), "name": "Easy run", "steps": [
                {"kind": "run", "unit": "seconds", "value": 600}
            ]}],
        })

    def test_first_generated_plan_publishes_without_confirmation(self):
        result = self.generate(self.day)
        self.assertEqual(result["delivery"]["pending"], 0)
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[5], str(self.day))

    def test_local_only_does_not_flush_other_pending_work(self):
        self.connect.side_effect = OSError("offline")
        self.assertEqual(self.generate(self.day)["delivery"]["status"], "pending_review")
        self.connect.reset_mock()
        pending = list(self.plan.s["queue"])
        result = self.generate(self.day + timedelta(days=1), local_only=True)
        self.assertTrue(result["local_only"])
        self.assertEqual(self.plan.s["queue"], pending)
        self.connect.assert_not_called()

    def test_saved_opt_out_and_reenable_without_device_check(self):
        runner.dispatch(self.plan, "publishing_preference", {"enabled": False})
        self.plan = runner.Plan(self.plan.path)
        self.generate(self.day)
        self.send.assert_not_called()
        with patch.object(runner.subprocess, "run", side_effect=AssertionError("unexpected prompt")):
            runner.dispatch(self.plan, "publishing_preference", {"enabled": True})
        self.connect.assert_not_called()
        self.send.assert_not_called()
        self.generate(self.day + timedelta(days=1))
        self.send.assert_called_once()
