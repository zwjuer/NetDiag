import json
import unittest
from unittest.mock import patch
from diagnosis import diagnose

class FakeLab:
    def __init__(self, fault):
        self.fault=fault

    def probe(self,name,source,target):
        effect = (source,target)==("h1","h3")
        return dict(name=name,source=source,target=target,
                    ok=not ((name=="dig" and self.fault=="dns_error") or
                            (name=="curl" and self.fault=="web_error")),
                    loss={"link_down":100,"packet_loss":40}.get(self.fault,0) if effect else 0,
                    rtt=70 if effect and self.fault=="high_latency" else 1,
                    link_up=self.fault!="link_down")

class DiagnosticsTest(unittest.TestCase):
    def test_rules(self):
        for kind in ("normal","link_down","packet_loss","high_latency","dns_error","web_error"):
            with self.subTest(kind=kind):
                self.assertEqual(diagnose(FakeLab(kind),"rules")["fault_type"],kind)

    def test_switch_retains_observations(self):
        def complete(tier,messages):
            observed=json.loads(messages[-1]["content"])["observations"]
            if tier=="SMALL" and not observed:
                return '{"tool":"ping","source":"h1","target":"h3"}'
            if tier=="SMALL":
                return '{}'
            self.assertEqual(observed[0]["id"],1)
            return '{"fault_type":"link_down","location":"s1:s2","evidence":[1]}'
        with patch("diagnosis.complete",side_effect=complete):
            result=diagnose(FakeLab("link_down"),"adaptive")
        self.assertEqual(result["fault_type"],"link_down")
        self.assertTrue(result["events"])
        self.assertEqual(result["model_calls"]["LARGE"],1)

    def test_multiple_faults_report_independent_service_and_path(self):
        lab = FakeLab("high_latency")
        original = lab.probe
        def probe(name, source, target):
            observation = original(name, source, target)
            if (name, source, target) == ("curl", "h4", "h4"):
                observation["ok"] = False
            return observation
        with patch.object(lab, "probe", side_effect=probe):
            result = diagnose(lab, "rules", multiple=True)
        self.assertEqual(result["fault_type"], "multiple")
        self.assertEqual([(item["type"],item["location"]) for item in result["findings"]],
                         [("high_latency","s1:s2"),("web_error","h4/http")])

if __name__=="__main__":
    unittest.main()
