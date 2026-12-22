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
                    link_up=not (self.fault=="link_down" and (source,target)==("s1","s2")))

class DiagnosticsTest(unittest.TestCase):
    def test_rules(self):
        for kind in ("normal","link_down","packet_loss","high_latency","dns_error","web_error"):
            with self.subTest(kind=kind):
                self.assertEqual(diagnose(FakeLab(kind),"rules")["fault_type"],kind)

    def test_switch_retains_observations(self):
        def complete(tier,messages):
            observed=json.loads(messages[-1]["content"])["observations"]
            if tier=="SMALL" and not observed:
                return '{"kind":"probe","plan":"检查路径","tool":"ping","source":"h1","target":"h3"}'
            if tier=="SMALL":
                return '{}'
            self.assertEqual(observed[0]["id"],1)
            if len(observed)==1:
                return '{"kind":"probe","plan":"检查端口状态","tool":"ip_link","source":"s1","target":"s2"}'
            return '{"kind":"conclusion","findings":[{"type":"link_down","location":"s1:s2","evidence":[1,2]}]}'
        with patch("diagnosis.complete",side_effect=complete):
            result=diagnose(FakeLab("link_down"),"adaptive")
        self.assertEqual(result["fault_type"],"link_down")
        self.assertTrue(result["events"])
        self.assertEqual(result["model_calls"]["LARGE"],2)

    def test_agent_rejects_unapproved_targets_and_unsupported_results(self):
        lab = FakeLab("web_error")
        actions = [
            '{"kind":"conclusion","findings":[{"type":"web_error","location":"h4/http","evidence":[1]}]}',
            '{"kind":"probe","tool":"ping","source":"h1","target":"8.8.8.8"}',
            '{"kind":"probe","plan":"查本地服务","tool":"curl","source":"h4","target":"h4"}',
            '{"kind":"conclusion","findings":[{"type":"web_error","location":"h4/http","evidence":[1]}]}',
        ]
        events = []
        with patch("diagnosis.complete",side_effect=actions) as provider, patch.object(lab,"probe",wraps=lab.probe) as probe:
            result=diagnose(lab,"30b_only",lambda kind,**data:events.append(kind),
                            symptom="h1 无法打开网页",feedback={"note":"错误仍存在"})
        self.assertEqual(result["fault_type"],"web_error")
        probe.assert_called_once_with("curl","h4","h4")
        self.assertIn("agent_replan",events)
        self.assertIn("agent_feedback",events)
        last = json.loads(provider.call_args.args[1][-1]["content"])
        self.assertEqual(last["symptom"],"h1 无法打开网页")
        self.assertEqual(last["prior_feedback"],{"note":"错误仍存在"})
        self.assertEqual(last["observations"][0]["id"],1)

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

class EvidenceClosureTest(unittest.TestCase):
    def test_observed_link_down_does_not_need_another_model_response(self):
        action = '{"kind":"probe","tool":"ping","source":"h1","target":"h3"}'
        with patch("diagnosis.complete",return_value=action) as provider:
            result = diagnose(FakeLab("link_down"),"7b_only",fast_verify=True)
        self.assertEqual(result["decision_source"],"verified_observations")
        self.assertEqual(result["location"],"s1:s2")
        self.assertEqual([p["name"] for p in result["probes"] if p["id"] in result["evidence"]],["ping","ip_link"])
        provider.assert_called_once()



    def test_model_run_surveys_for_secondary_faults_after_link_confirmation(self):
        lab = FakeLab("link_down")
        original = lab.probe

        def probe(name, source, target):
            observation = original(name, source, target)
            if (name, source, target) == ("curl", "h4", "h4"):
                observation["ok"] = False
            return observation

        action = '{"kind":"probe","tool":"ping","source":"h1","target":"h3"}'
        with patch("diagnosis.complete", return_value=action), patch.object(lab, "probe", side_effect=probe):
            result = diagnose(lab, "adaptive", multiple=True, fast_verify=True)

        self.assertEqual(result["fault_type"], "multiple")
        findings = {item["location"]: item for item in result["findings"]}
        self.assertEqual({location: item["type"] for location, item in findings.items()},
                         {"s1:s2": "link_down", "h4/http": "web_error"})
        observations = {row["id"]: row for row in result["probes"]}
        evidence = observations[findings["h4/http"]["evidence"][0]]
        self.assertEqual((evidence["name"], evidence["source"], evidence["target"]), ("curl", "h4", "h4"))
        self.assertFalse(evidence["ok"])
        self.assertEqual(len([row for row in observations.values()
                              if row["name"] == "ip_link" and row["source"] == "s1" and row["target"] == "s2"]), 1)



    def test_ping_unreachable_without_loss_checks_interfaces_before_escalating(self):
        lab = FakeLab("normal")
        original = lab.probe

        def probe(name, source, target):
            result = original(name, source, target)
            if (name, source, target) == ("ping", "h1", "h3"):
                result.update(ok=False, loss=None, status="observed", stdout="Network is unreachable")
            if (name, source, target) == ("ip_link", "h1", "s4"):
                result["link_up"] = False
            return result

        action = '{"kind":"probe","tool":"ping","source":"h1","target":"h3"}'
        with patch("diagnosis.complete", return_value=action) as model, patch.object(lab, "probe", side_effect=probe):
            result = diagnose(lab, "adaptive", multiple=True, fast_verify=True)
        model.assert_called_once()
        self.assertEqual(result["model_calls"], {"SMALL":1, "LARGE":0})
        self.assertEqual(result["location"], "h1:s4")
        self.assertFalse(result["probes"][result["evidence"][0]-1]["link_up"])


if __name__ == "__main__":
    unittest.main()
