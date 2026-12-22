import unittest
from unittest.mock import patch

import replay


class ReplayConclusionTest(unittest.TestCase):
    def test_placeholder_with_valid_citation_is_rejected_and_retried(self):
        case = {"source":"test", "observations":[
            {"id":"E1", "tool":"ping", "output":"100% packet loss"}
        ]}
        reply = "历史探测显示目标完全丢包，仍需接口状态才能定位根因。"
        responses = [
            '{"read":"E1"}',
            '{"conclusion":"结论","evidence":["E1"],"insufficient":false}',
            '{"conclusion":"' + reply + '","evidence":["E1"],"insufficient":false}',
        ]
        with patch("replay.load", return_value={"test":case}), patch(
            "replay.settings", return_value={"SMALL_MODEL_BASE_URL":"test", "SMALL_MODEL_ID":"test"}
        ), patch("replay.complete", side_effect=responses):
            run = replay.diagnose_case("test", {"strategy":"7b_only"})
        self.assertEqual(run["result"]["conclusion"], reply)
        self.assertEqual(run["result"]["evidence"], ["E1"])
        self.assertIn("invalid_model_response", [event["status"] for event in run["events"]])
