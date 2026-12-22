import json
import os
import re
import subprocess
import time

IPS = {f"h{i}": f"10.0.0.{i}" for i in range(1, 5)}
EDGES = [("h1","s4"),("h2","s5"),("h3","s2"),("h4","s6"),("s1","s2"),("s2","s3"),("s1","s4"),("s1","s5"),("s3","s6")]
LINKS = ["s1:s2", "s2:s3"]
LINK_IDS = [f"{source}:{target}" for source,target in EDGES]
TYPES = ("normal","link_down","packet_loss","high_latency","dns_error","web_error")
CASES = {f"{kind}-{i+1}": (kind, i) for kind in TYPES for i in range(5)}
SYMPTOM = "Inspect the lab network and identify any fault."
SERVICES = {"dns_error": "h3/dns", "web_error": "h4/http"}


def path_links(source, target):
    queue = [(source, [])]
    seen = {source}
    for node, route in queue:
        if node == target:
            return route
        for (a,b), edge in zip(EDGES,LINK_IDS):
            if node not in (a,b):
                continue
            peer = b if node==a else a
            if peer not in seen:
                seen.add(peer)
                queue.append((peer,[*route,edge]))
    return []

def fault_plan(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 4:
        raise ValueError("请选择 1 至 4 处故障。")
    plan = []
    locations = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("故障格式无效。")
        kind, location, value = (item.get(key) for key in ("type", "location", "value"))
        if not isinstance(kind, str) or not isinstance(location, str):
            raise ValueError("故障类型或位置无效。")
        if kind in SERVICES:
            allowed = location == SERVICES[kind]
        else:
            allowed = (kind == "link_down" and location in LINK_IDS or
                       kind in ("packet_loss", "high_latency") and location in LINKS)
        if not allowed or location in locations:
            raise ValueError("请选择匹配的仿真位置，每处最多添加一条故障。")
        if kind == "packet_loss" and not (type(value) is int and 1 <= value <= 90):
            raise ValueError("丢包率须为 1 至 90 的整数。")
        if kind == "high_latency" and not (type(value) is int and 10 <= value <= 400):
            raise ValueError("延迟须为 10 至 400 毫秒的整数。")
        plan.append({"type":kind,"location":location,"value":value if kind in ("packet_loss","high_latency") else None})
        locations.add(location)
    return plan

class Lab:
    def __enter__(self):
        from mininet.net import Mininet
        from mininet.node import OVSBridge
        from mininet.link import TCLink
        self.net = Mininet(controller=None, switch=OVSBridge, link=TCLink,
                           build=False, autoStaticArp=True)
        self.services = {}
        self.nodes = {}
        prefix = os.environ.get("NETDIAG_INSTANCE", "")
        if not re.fullmatch(r"[a-z0-9]{0,5}", prefix):
            raise ValueError("Invalid Mininet instance prefix")
        try:
            for h, ip in IPS.items():
                self.nodes[h] = self.net.addHost(prefix+h, ip=ip+"/24")
            for s in ("s1","s2","s3","s4","s5","s6"):
                self.nodes[s] = self.net.addSwitch(prefix+s)
            for a,b in EDGES:
                self.net.addLink(self.nodes[a],self.nodes[b])
            self.net.start()
            self.start_service("h3", ["dnsmasq","--keep-in-foreground","--conf-file=/dev/null","--no-resolv",
                                      "--bind-interfaces","--listen-address="+IPS["h3"],"--address=/lab.test/"+IPS["h4"]])
            self.start_service("h4", ["python3","-m","http.server","8000","--bind",IPS["h4"],"--directory","static"])
            self.start_service("iperf3", ["iperf3", "-s", "-B", IPS["h4"]], host="h4")
            for _ in range(8):
                if self.probe("curl","h1","h4")["ok"] and self.probe("dig","h1","h3")["ok"]:
                    return self
                time.sleep(.2)
            raise RuntimeError("Lab DNS/HTTP baseline failed")
        except BaseException:
            self.__exit__()
            raise

    def start_service(self, key, args, host=None):
        self.services[key] = self.nodes[host or key].popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def __exit__(self,*_):
        try:
            for p in self.services.values():
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
        finally:
            self.net.stop()

    def inject(self, case):
        kind, i = CASES[case]
        if kind == "normal":
            return None
        location = SERVICES.get(kind, LINKS[i%2])
        value = {"packet_loss":35+5*i, "high_latency":50+20*i}.get(kind)
        self.apply_fault(dict(type=kind, location=location, value=value))
        return location

    def apply_fault(self, fault):
        kind, location, value = (fault[key] for key in ("type","location","value"))
        if kind in SERVICES:
            process = self.services[location.split("/")[0]]
            process.terminate()
            process.wait(timeout=3)
            return
        a,b = location.split(":")
        if kind == "link_down":
            self.net.configLinkStatus(self.nodes[a].name,self.nodes[b].name,"down")
            state = self.probe("ip_link", a, b)
            if state.get("link_up") is not False:
                raise RuntimeError("Virtual interface was not disabled")
        else:
            setting = {"loss": value} if kind == "packet_loss" else {"delay": f"{value}ms"}
            for intf in self.nodes[a].connectionsTo(self.nodes[b])[0]:
                intf.config(**setting)
                status = intf.node.pexec(["tc", "qdisc", "show", "dev", intf.name])
                if status[2] != 0 or "netem" not in status[0]:
                    raise RuntimeError("NetEm did not attach to the virtual interface")

    def probe(self, name, source, target):
        if name == "ip_link":
            if f"{source}:{target}" not in LINK_IDS:
                raise ValueError("Invalid emulated link")
            interface, _ = self.nodes[source].connectionsTo(self.nodes[target])[0]
            return self.observe(name, source, target, ["ip", "-j", "link", "show", "dev", interface.name])
        if source not in IPS or target not in IPS or (source == target and name not in ("dig","curl")):
            raise ValueError("Invalid virtual host pair")
        ip = IPS[target]
        commands = {
            "ping":["ping","-n","-c","10","-i","0.2","-W","1",ip],
            "curl":["curl","--noproxy","*","-fsS","--max-time","3","-o","/dev/null","-w","%{http_code}",f"http://{ip}:8000"],
            "dig":["dig","+short","+time=1","+tries=1","@"+ip,"lab.test"],
            "iperf3":["iperf3","-c",ip,"-t","1","-P","1","-b","10M","-J"],
        }
        expected_target = {"curl":"h4", "dig":"h3", "iperf3":"h4"}.get(name, target)
        if name not in commands or target != expected_target:
            raise ValueError("Invalid tool or service")
        return self.observe(name, source, target, commands[name])

    def observe(self, name, source, target, command):
        started=time.monotonic()
        with self.nodes[source].popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, env=os.environ | {"LC_ALL": "C"}) as p:
            try:
                out,_=p.communicate(timeout=6)
                status="observed"
            except subprocess.TimeoutExpired:
                p.kill()
                out,_=p.communicate()
                status="timeout"
        ok=p.returncode==0 and (name!="dig" or IPS["h4"] in out.split())
        loss=re.search(r"(\d+(?:\.\d+)?)% packet loss",out)
        rtt=re.search(r"= [\d.]+/([\d.]+)/",out)
        values = {}
        if ok and name in ("ip_link", "iperf3"):
            try:
                structured = json.loads(out)
                if name == "ip_link":
                    values["link_up"] = "UP" in structured[0]["flags"]
                else:
                    values["bits_per_second"] = structured["end"]["sum_received"]["bits_per_second"]
            except (KeyError, IndexError, TypeError, ValueError):
                ok = False
        return {"name":name,"source":source,"target":target,"ok":ok,"status":status,"command":command,
                "loss":float(loss[1]) if loss else None,"rtt":float(rtt[1]) if rtt else None,
                "elapsed_ms":round(1000*(time.monotonic()-started)),"stdout":out[:1500], **values}


