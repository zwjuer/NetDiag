import json
import unittest
from unittest.mock import patch

from analysis_report import base_report, model_report


class AnalysisReportTest(unittest.TestCase):
    def setUp(self):
        self.run_data = {
            "id":"run", "case":"withheld-case", "strategy":"rules",
            "result":{
                "fault_type":"web_error","location":"h4/http","evidence":[1],
                "seconds":1.2,"baseline_restored":None,
                "model_calls":{"SMALL":0,"LARGE":0},"comparison":{"labels":["withheld-label"]},
                "probes":[{"id":1,"name":"curl","source":"h4","target":"h4","status":"observed",
                           "ok":False,"elapsed_ms":4,"stdout":"Cannot connect"}],
            },
        }

    def test_report_preserves_real_evidence_and_pending_recovery(self):
        report = base_report(self.run_data)
        self.assertIn("[E1]", report["sections"][1]["items"][0])
        self.assertIn("没有包含恢复复测", report["sections"][2]["items"][1])

    def test_model_receives_observations_without_injection_labels(self):
        reply = json.dumps(dict(reasoning=["HTTP 实测失败 [E1]"],alternatives=["DNS 尚未测量"],
                                steps=["在实验主机复测 HTTP"],limitations=["恢复尚未验证"]))
        with patch("analysis_report.complete",return_value=reply) as model:
            report = model_report(self.run_data,"LARGE")
        prompt = json.dumps(model.call_args.args[1])
        self.assertNotIn("withheld-label",prompt)
        self.assertNotIn("withheld-case",prompt)
        self.assertIn("Cannot connect",prompt)
        self.assertEqual(report["source"],"30B")

    def test_model_cannot_cite_an_unknown_probe(self):
        reply = json.dumps(dict(reasoning=["结论 [E42]"],alternatives=["待测"],steps=["复测"],limitations=["待验证"]))
        with patch("analysis_report.complete",return_value=reply):
            with self.assertRaises(ValueError):
                model_report(self.run_data,"LARGE")
