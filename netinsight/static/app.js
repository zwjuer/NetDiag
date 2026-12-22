"use strict";

const $ = id => document.getElementById(id);
const faultNames = {
  normal: "正常对照", link_down: "链路中断", packet_loss: "链路丢包",
  high_latency: "链路高延迟", dns_error: "DNS 服务异常", web_error: "Web 服务异常",
  unknown: "证据不足", multiple:"多处故障"
};
const strategies = {
  rules: ["规则引擎", "用实际探测结果按规则判断故障类型和位置。", []],
  "7b_only": ["仅 8B", "由 8B 选择下一步检测并生成结论。", ["small"]],
  "30b_only": ["仅 35B", "由 35B 独立分析工具观测。", ["large"]],
  adaptive: ["8B → 35B 协同", "先由 8B 诊断，证据不足时把已有观测交给 35B。", ["small", "large"]]
};
const phases = {
  queued: "已排队", baseline: "建立基线", injected: "注入完成",
  diagnosing: "正在诊断", restoring: "恢复并复测", completed: "实验完成", failed: "实验失败"
};
const stages = {
  agent_plan:"制定计划", agent_feedback:"反馈", agent_replan:"调整计划",
  probe_started:"调用工具", probe:"探测结果", agent_assessment:"证据判断",
  agent_action:"处置建议", restoring:"恢复复测", completed:"反馈", diagnosed:"反馈"
};
const services = {h1:"探测主机", h2:"虚拟主机", h3:"DNS", h4:"HTTP"};
const layout = {s1:[.23,.43],s2:[.50,.43],s3:[.78,.43],s4:[.11,.65],s5:[.32,.65],s6:[.85,.65],h1:[.11,.85],h2:[.32,.85],h3:[.50,.16],h4:[.85,.85]};
const suggestions = {
  normal:"本次检测未发现异常。", link_down:"检查被定位链路及两端接口的启用状态。",
  packet_loss:"核对被定位链路的丢包配置与接口计数。",
  high_latency:"检查被定位链路的延迟配置，并与正常基线对比。",
  dns_error:"确认 DNS 服务监听正常，再查询 lab.test。",
  web_error:"确认 HTTP 服务监听正常，再用 curl 复测。",
  unknown:"检查工具观测和模型调用事件，确认还缺少哪些证据。"
};
let config, record, busy = false, polling;
let draft = [], injection, editing = false;
let currentAnalysis, analysisRun;
const topologyViews = {};

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || "服务暂时无法访问。");
    error.status = response.status;
    throw error;
  }
  return data;
}

function connect(online) {
  $("connection").className = "connection " + (online ? "online" : "offline");
  $("connection").replaceChildren(node("span", "", online ? "dot ready" : "dot"),
                                  node("span", online ? "本地服务在线" : "连接失败"));
}

function time(value) {
  return value ? new Date(value).toLocaleTimeString("zh-CN", {hour12:false}) : "—";
}

function fault(value) {
  return faultNames[value] || value || "—";
}

function sceneType(caseId) {
  return caseId.split("-")[0];
}

function caseLabel(caseId) {
  if (!caseId) return "—";
  if (caseId === "custom") return "当前仿真网络";
  if (caseId === "normal-1") return "正常基线";
  return fault(sceneType(caseId)) + " " + caseId.split("-")[1];
}

function liveCase() {
  return config.custom ? "custom" : "normal-1";
}

function isReplayMode() {
  const {stage, source, setup} = $("workspace").dataset;
  return stage === "result" ? source === "replay" : setup === "replay";
}

function strategyNote() {
  const replay = isReplayMode();
  const ruleOption = $("strategy").querySelector('option[value="rules"]');
  if (ruleOption) ruleOption.disabled = replay;
  if (replay && $("strategy").value === "rules") {
    const available = [...$("strategy").options].find(option =>
      !option.disabled && strategies[option.value][2].every(tier => config.models[tier]));
    if (available) $("strategy").value = available.value;
  }
  const current = strategies[$("strategy").value];
  const missing = current[2].filter(tier => !config.models[tier]).map(tier => tier === "small" ? "8B" : "35B");
  $("strategy-selection").textContent = "诊断策略 · " + current[0];
  $("strategy-detail").textContent = missing.length ? "待配置 " + missing.join("、") + " 的 vLLM 接口。" : current[1];
  const replayUnavailable = replay && (!$("replay-case").value || current[2].length === 0 || !window.startReplay);
  $("start").disabled = busy || $("workspace").dataset.replayBusy === "true" || Boolean(missing.length) || replayUnavailable;
  if (replay && current[2].length === 0) $("strategy-detail").textContent = "离线回放需要已配置的模型策略。";
  const modelStrategy = current[2].length && !missing.length;
  const sameEnvironment = record?.case === liveCase();
  $("retry").disabled = busy || !modelStrategy || !sameEnvironment ||
    !record?.id || record.phase !== "completed" || !$("retry-feedback").value.trim();
  $("retry-hint").textContent = !sameEnvironment ? "当前实验环境已切换，可以发起新的诊断。"
    : !modelStrategy ? "选择一个已配置的模型策略，才能让智能体根据反馈调整探测。"
      : "现象仍存在时，描述新的情况，再发起一轮探测。";
}

function controls() {
  for (const id of ["strategy", "symptom", "retry-feedback", "replay-case", "setup-mode"]) $(id).disabled = !config || busy || $("workspace").dataset.replayBusy === "true";
  $("download").disabled = !record?.result;
  if (config) {
    const replay = isReplayMode();
    $("control-heading").textContent = replay ? "离线回放诊断" : "配置故障后诊断";
    $("manual-notice").hidden = replay && $("workspace").dataset.stage === "result";
    $("manual-notice").textContent = replay ? "使用所选 NIKA 案例的历史观测。"
      : config.custom ? "已连接有故障注入的实验网络。" : "当前没有注入故障，将检测正常基线。";
  }
  $("restore-link").hidden = !config?.custom || record?.case !== "custom";
  if (config) strategyNote();
}

function status(message, type="") {
  $("control-status").className = "control-status " + type;
  $("control-status").replaceChildren(node("span", "", type === "error" ? "dot" : "dot ready"), " " + message);
}

function buildGraph(id, count, detail, redraw) {
  const container = $(id);
  const buttons = new Map();
  const ids = [...new Set(config.edges.flat())];
  const hosts = Object.keys(config.hosts).length;
  $(count).textContent = hosts + " 主机 / " + (ids.length - hosts) + " 交换机";
  for (const id of ids) {
    const point = layout[id];
    if (!point) continue;
    const label = services[id] || "交换机";
    const button = node("button", undefined, "graph-node" + (config.hosts[id] ? "" : " switch"));
    button.type = "button";
    button.style.left = point[0]*100 + "%";
    button.style.top = point[1]*100 + "%";
    button.append(node("b", id), node("small", label));
    button.setAttribute("aria-label", id + " " + label);
    button.setAttribute("aria-pressed", "false");
    button.onclick = () => {
      for (const [key, peerButton] of buttons) {
        peerButton.classList.toggle("selected", key === id);
        peerButton.setAttribute("aria-pressed", String(key === id));
      }
      const peers = config.edges.filter(edge => edge.includes(id)).map(edge => edge.find(peer => peer !== id));
      $(detail).textContent = id + (config.hosts[id] ? "  ·  " + config.hosts[id] : "") + "  ·  邻接 " + peers.join("、");
    };
    buttons.set(id, button);
    container.querySelector(".graph-nodes").append(button);
  }
  topologyViews[id] = {container, buttons};
  new ResizeObserver(redraw).observe(container);
}

function routeBetween(source, target) {
  if (!source || !target) return [];
  const pending = [{node:source, path:[]}];
  const visited = new Set([source]);
  for (const item of pending) {
    if (item.node === target) return item.path;
    for (const edge of config.edges.filter(pair => pair.includes(item.node))) {
      const peer = edge.find(id => id !== item.node);
      if (visited.has(peer)) continue;
      visited.add(peer);
      pending.push({node:peer, path:[...item.path, edge.join(":")]});
    }
  }
  return [];
}

function paintGraph(view, findings, pending = [], probe) {
  if (!view) return;
  const {container, buttons} = view;
  const {width, height} = container.getBoundingClientRect();
  if (!width || !height) return;
  const canvas = container.querySelector("canvas");
  const ratio = devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const pen = canvas.getContext("2d");
  pen.scale(ratio, ratio);
  const highlighted = routeBetween(probe?.source, probe?.target);
  for (const [id, button] of buttons) {
    const failed = findings.some(location => location.split("/")[0] === id);
    button.classList.toggle("observed", [probe?.source, probe?.target].includes(id));
    button.classList.toggle("problem", failed);
    button.classList.toggle("pending", !failed && pending.some(location => location.split("/")[0] === id));
  }
  for (const edge of config.edges) {
    const [a,b] = edge;
    if (!layout[a] || !layout[b]) continue;
    const [x1,y1] = [layout[a][0]*width,layout[a][1]*height];
    const [x2,y2] = [layout[b][0]*width,layout[b][1]*height];
    const key = edge.join(":");
    const reversed = [b,a].join(":");
    const failed = findings.includes(key) || findings.includes(reversed);
    const planned = pending.includes(key) || pending.includes(reversed);
    const observed = highlighted.includes(key);
    pen.beginPath();
    pen.strokeStyle = failed ? "#fc987a" : planned ? "#ffb454" : observed ? "#67e0ba" : "#607d92";
    pen.lineWidth = failed || planned || observed ? 2.5 : 1.3;
    pen.setLineDash(failed || planned ? [6,4] : []);
    pen.moveTo(x1,y1);
    pen.lineTo(x1,(y1+y2)/2);
    pen.lineTo(x2,(y1+y2)/2);
    pen.lineTo(x2,y2);
    pen.stroke();
  }
}

function drawGraph() {
  const lastProbe = record?.events?.filter(event => event.kind === "probe_started").at(-1);
  const findings = record?.result?.findings?.map(item => item.location) ||
    [record?.result?.location || record?.events?.find(event => event.kind === "restoring")?.location].filter(Boolean);
  paintGraph(topologyViews.graph, findings, [], lastProbe);
}

function drawInjectionGraph() {
  const injected = injection?.active ? injection.faults : [];
  const pending = injection?.active ? [] : [...new Set([...draft.map(item => item.location),
    ...(previewLocation ? [previewLocation] : [])])];
  paintGraph(topologyViews["injection-graph"], injected.map(item => item.location), pending);
  if (!injection) return;
  $("injection-graph-status").textContent = injected.length
    ? "已生效 · " + injected.map(formatFault).join("、")
    : pending.length ? "待注入 · " + pending.map(place => place.replace(":", " ↔ ")).join("、")
    : "选择故障位置后即可预览。";
}

function eventText(event) {
  const tier = {SMALL:"8B",LARGE:"35B"}[event.tier] || "模型";
  if (event.kind.startsWith("agent_") && typeof event.message === "string") {
    return event.kind === "agent_plan" && event.tier ? tier + " · " + event.message : event.message;
  }
  const probe = event.probe;
  const observed = probe && [
    probe.id != null ? "[E" + probe.id + "] " + probe.name : probe.name,
    probe.status === "timeout" ? "超时" : probe.ok ? "有响应" : "异常",
    probe.loss != null ? probe.loss + "% 丢包" : "",
    probe.rtt != null ? Number(probe.rtt).toFixed(2) + " ms RTT" : ""
  ].filter(Boolean).join(" · ");
  const messages = {
    baseline: "启动虚拟拓扑，检查 DNS 和 HTTP 基线",
    injected: "已加载仿真场景" + (event.location ? " · " + event.location : ""),
    diagnosing: "诊断引擎开始分析",
    probe_started: event.name + " 探测 " + event.source + " → " + event.target,
    probe: observed || "工具已返回观测",
    model: tier + " 推理请求 #" + event.attempt,
    small_conclusion: "8B 已给出初步诊断结论",
    model_switch: "切换到 35B，携带 " + event.evidence_count + " 项观测",
    model_error: tier + " 调用异常 · " + event.error,
    restoring: "诊断结论已生成，重建网络并复测",
    completed: "已验证 DNS 与 HTTP 恢复",
    diagnosed: "诊断完成，仿真现场保持",
    failed: "实验中止"
  };
  return messages[event.kind] || event.kind;
}

function evidence(probe, cited, opened) {
  const detail = node("details", undefined, cited ? "picked" : "");
  detail.dataset.probe = probe.id;
  detail.open = opened;
  const summary = node("summary");
  const status = probe.status === "timeout" ? "超时" : probe.ok ? "有响应" : "异常";
  const values = [status];
  if (probe.loss !== undefined && probe.loss !== null) values.push(probe.loss + "% 丢包");
  if (probe.rtt !== undefined && probe.rtt !== null) values.push(Number(probe.rtt).toFixed(2) + " ms RTT");
  if (probe.link_up !== undefined) values.push(probe.link_up ? "接口启用" : "接口停用");
  if (probe.bits_per_second !== undefined) values.push((probe.bits_per_second / 1e6).toFixed(2) + " Mbps");
  if (values.length === 1) values.push(probe.elapsed_ms + " ms");
  const path = probe.source + " → " + probe.target;
  summary.append(node("code", probe.name), node("span", path), node("small", values.join(" · ")));
  detail.append(summary, node("pre", probe.stdout || "无命令输出。"));
  return detail;
}

function timelineItem(message, stage, at, tone = "") {
  const item = node("li", undefined, "timeline-item");
  const slug = tone ? " " + tone : "";
  const content = node("div", undefined, "timeline-event");
  if (stage) content.append(node("span", stage, "timeline-stage" + slug));
  content.append(node("b", message));
  const timestamp = node("time", time(at));
  if (at) timestamp.dateTime = at;
  item.append(node("span", "", "dot" + slug), content, timestamp);
  return item;
}

function showSymptomSummary(symptom, feedback) {
  const summary = $("symptom-summary");
  summary.hidden = !symptom && !feedback;
  summary.replaceChildren();
  if (symptom) summary.append(node("strong", "故障现象"), node("span", symptom));
  if (feedback) summary.append(node("strong", "复测反馈"), node("span", feedback));
}

function render() {
  if (!record || $("workspace").dataset.source === "replay") return;
  $("run-topology").hidden = $("run-stats").hidden = $("run-details").hidden = false;
  $("diagnosis-grid").classList.remove("collecting");
  const result = record.result;
  $("analysis-panel").hidden = !result;
  $("analysis-jump").hidden = !result;
  if (result && record.id !== analysisRun) loadAnalysis(record.id);
  const events = record.events || [];
  const timelineScroll = $("timeline-scroll").scrollTop;
  const evidenceScroll = $("evidence-scroll").scrollTop;
  showSymptomSummary(record.symptom, record.prior_feedback?.note || record.feedback);
  const probes = result?.probes || events.filter(event => event.kind === "probe").map(event => event.probe);
  const modelFailed = Boolean(result && !probes.length && events.some(event => event.kind === "model_error"));
  $("stat-fault").textContent = modelFailed ? "模型接口调用失败" : result?.decision_source === "symptom_not_reproduced" ? "未复现访问故障" : result ? fault(result.fault_type) : phases[record.phase];
  $("stat-time").textContent = result ? Number(result.seconds).toFixed(2) + " s" : "—";
  $("stat-probes").textContent = probes.length + " 次";
  $("stat-restore").textContent = result?.baseline_restored ? "已通过" : result?.comparison ? "手动恢复" : "—";
  $("run-phase").textContent = modelFailed ? "模型调用失败" : phases[record.phase];
  $("run-phase").className = "pill " + (modelFailed || record.phase === "failed" ? "error" : result ? "success" : "");
  $("evidence-count").textContent = probes.length + " 项";
  const findings = result?.findings || [];
  $("evidence-note").textContent = findings.length > 1
    ? "已确认 " + findings.length + " 处 · " + findings.map(formatFault).join("、")
    : result?.location ? "故障位置 · " + result.location : "支持展开命令的实际输出";

  const opened = new Set([...$("evidence").querySelectorAll("details[open]")].map(detail => detail.dataset.probe));
  const cited = new Set(result?.evidence || []);
  $("evidence").replaceChildren(...(probes.length ? probes.map(probe => evidence(probe,cited.has(probe.id),opened.has(String(probe.id)))) :
    [node("p",modelFailed ? "模型接口调用失败，本次未执行探测。" : result ? "本次没有采集到探测数据。" : "等待第一条探测结果。","empty")]));
  $("timeline").replaceChildren(...(events.length ? events.map(event => {
    const adjustment = ["agent_replan","model_switch","model_error","failed"].includes(event.kind);
    return timelineItem(eventText(event), stages[event.kind], event.at, adjustment ? "adjust" : "");
  }) : [node("li","已提交仿真实验。","empty")]));
  $("recommendation").hidden = !result;
  if (result) $("recommendation").textContent = modelFailed ? "请检查模型服务的网络连接或 SSH 转发，然后重新诊断。" : result.suggestion || suggestions[result.fault_type] || "";
  $("feedback-panel").hidden = !(result && record.phase === "completed" && record.id);
  const comparison = $("comparison");
  comparison.hidden = modelFailed || !result?.comparison;
  if (result?.comparison) {
    const details = node("details");
    const current = result.comparison;
    const list = node("ul");
    for (const finding of result.findings) list.append(node("li","检测结论 · " + formatFault(finding)));
    for (const label of current.labels) list.append(node("li","注入标签 · " + formatFault(label)));
    details.append(node("summary","标签对照 · 命中 " + current.matches + " / " + current.total + " 处"),list);
    comparison.replaceChildren(details);
  }
  $("timeline-scroll").scrollTop = timelineScroll;
  $("evidence-scroll").scrollTop = evidenceScroll;
  const failure = record.error || record.save_error;
  status(failure || (caseLabel(record.case) + " · " + phases[record.phase]), failure ? "error" : "");
  controls();
  drawGraph();
}

function showAnalysis(data) {
  currentAnalysis = data;
  const isModel = data.source !== "observations";
  $("analysis-source").textContent = isModel ? (data.model || data.source) + " 深入分析 · 基于本次实测证据" : "由真实检测记录整理";
  if ($("workspace").dataset.source !== "replay") {
    $("analysis-generate").disabled = !data.model_available;
    $("analysis-export").disabled = false;
  }
  $("analysis-status").textContent = isModel ? "深入分析报告已生成。" : data.model_available ? "" : "35B 接口待配置，或本次没有可供分析的探测结果。";
  renderReportSections($("analysis-sections"), data.sections);
}

function renderReportSections(container, sections) {
  container.replaceChildren(...sections.map(section => {
    const card = node("section", undefined, "analysis-section");
    const list = node("ul");
    if (section.title === "检测证据") card.classList.add("report-evidence");
    for (const item of section.items) list.append(node("li",item));
    card.append(node("h3",section.title),list);
    return card;
  }));
}

async function loadAnalysis(id) {
  analysisRun = id;
  currentAnalysis = null;
  $("analysis-sections").replaceChildren();
  $("analysis-export").disabled = true;
  $("analysis-generate").disabled = true;
  $("analysis-status").textContent = "正在读取实测报告。";
  try {
    const data = await api("/api/runs/" + id + "/report");
    if (record?.id === id) showAnalysis(data);
  } catch (error) {
    if (record?.id === id) $("analysis-status").textContent = error.message;
  }
}

async function generateAnalysis() {
  if (isReplayMode()) return generateReplayAnalysis();
  const id = record?.id;
  if (!id) return;
  $("analysis-generate").disabled = true;
  $("analysis-status").textContent = "正在调用 35B，根据已有检测证据生成报告…";
  try {
    const data = await api("/api/runs/" + id + "/report", {
      method:"POST",headers:{"Content-Type":"application/json"}
    });
    if (record?.id === id) showAnalysis(data);
  } catch (error) {
    if (record?.id !== id) return;
    $("analysis-status").textContent = error.message;
    $("analysis-generate").disabled = false;
  }
}

function exportAnalysis() {
  if (isReplayMode()) return exportReplayAnalysis();
  if (currentAnalysis) downloadReport(currentAnalysis.id, $("analysis-source").textContent, currentAnalysis.sections);
}

function downloadReport(id, source, sections) {
  const text = ["# 故障诊断报告", "", "来源：" + source, "",
    ...sections.flatMap(section =>
      ["## " + section.title,"",...section.items.map(item => "- " + item),""])
  ].join("\n");
  const url = URL.createObjectURL(new Blob([text],{type:"text/markdown;charset=utf-8"}));
  const link = node("a");
  link.href = url;
  link.download = "故障诊断报告-" + id + ".md";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url),1000);
}

async function follow(id) {
  clearTimeout(polling);
  busy = true;
  controls();
  try {
    record = await api("/api/runs/" + id);
    busy = !["completed","failed"].includes(record.phase);
    render();
    if (busy) polling = setTimeout(() => follow(id), 650);
    else if (!$("history").hidden) loadHistory();
    else if (!$("injection").hidden) loadInjection();
  } catch (error) {
    if (error.status === 404) {
      busy = false;
      record = {...record, phase:"failed", error:"运行记录已不可用，服务可能已经重启。"};
      render();
      return;
    }
    status("暂时无法读取进度，正在重试。", "error");
    polling = setTimeout(() => follow(id), 2500);
  }
}

async function start(retry=false) {
  if (busy || !config) return;
  const previous = record;
  const symptom = $("symptom").value.trim();
  const data = {strategy:$("strategy").value, symptom};
  if (retry) {
    const feedback = $("retry-feedback").value.trim();
    if (!feedback || previous?.phase !== "completed" || !previous.id) return;
    data.prior_run_id = previous.id;
    data.feedback = feedback;
    data.symptom ||= previous.symptom || "";
  }
  busy = true;
  controls();
  try {
    const network = await api("/api/config");
    config.custom = network.custom;
    config.models = network.models;
    data.case = liveCase();
    if (retry && previous.case !== data.case) throw new Error("当前实验网络已更换，请发起新的诊断。");
    record = {...data, phase:"queued", events:[]};
    window.showDiagnosisResult?.("online");
    render();
    const started = await api("/api/runs", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
    $("retry-feedback").value = "";
    follow(started.id);
  } catch (error) {
    busy = false;
    if (record !== previous && !retry) {
      record = {...record,phase:"failed",error:error.message};
      render();
    } else {
      record = previous;
      controls();
      status(error.message,"error");
    }
  }
}

function table(headers, rows) {
  const result = node("table");
  const columns = result.createTHead().insertRow();
  headers.forEach(title => columns.append(node("th", title)));
  const body = result.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) {
      const cell = row.insertCell();
      if (value instanceof HTMLElement) cell.append(value);
      else cell.textContent = value ?? "—";
    }
  }
  return result;
}

async function loadHistory() {
  const target = $("history-data");
  target.replaceChildren(node("p","正在读取运行记录。","empty"));
  try {
    const rows = await api("/api/runs");
    if (!rows.length) return target.replaceChildren(node("p","暂无运行记录。完成一次诊断后会自动保存。","empty"));
    target.replaceChildren(table(["场景","策略","时间","结果","位置","恢复","详情"], rows.map(row => {
      const button = node("button", "查看", "table-action");
      button.type = "button";
      button.onclick = async () => {
        if (busy) {
          location.hash = "workspace";
          status("当前诊断运行中，结束后可打开历史记录。");
          return;
        }
        try {
          record = await api("/api/runs/" + row.id);
          $("symptom").value = record.symptom || "";
          $("retry-feedback").value = "";
          window.showDiagnosisResult?.("online");
          render();
        } catch (error) {
          target.prepend(node("p", error.message, "empty"));
        }
      };
      const started = row.started ? new Date(row.started).toLocaleString("zh-CN",{hour12:false}) : "—";
      return [caseLabel(row.case), strategies[row.strategy]?.[0],started,
              row.phase === "failed" ? "失败" : fault(row.result.fault_type),row.result.location,
              row.result.baseline_restored ? "已通过" : "—",button];
    })));
  } catch (error) {
    target.replaceChildren(node("p",error.message,"empty"));
  }
}

function percentage(n, d) {
  if (!(Number(d) > 0)) return "—";
  const value = 100 * Number(n) / Number(d);
  if (!Number.isFinite(value)) return "—";
  const result = node("span", undefined, "ratio");
  const meter = node("meter");
  meter.min = 0;
  meter.max = 100;
  meter.value = value;
  meter.setAttribute("aria-hidden", "true");
  result.append(meter, node("span", value.toFixed(1) + "%"));
  return result;
}

async function loadEvaluation() {
  const smoke = $("smoke-data"), benchmark = $("benchmark-data");
  for (const target of [smoke, benchmark]) target.replaceChildren(node("p","正在读取实测记录。","empty"));
  try {
    const data = await api("/api/evaluation");
    smoke.replaceChildren(data.smoke.length ? table(["场景","诊断结论","位置","耗时","检测次数","恢复"], data.smoke.map(row =>
      [caseLabel(row.case),fault(row.fault_type),row.location,Number(row.seconds).toFixed(2) + " s",
       row.probes.length,row.baseline_restored ? "已通过" : "—"])) : node("p","暂无代表场景验收记录。","empty"));
    benchmark.replaceChildren(data.benchmark.length ? table(["策略","完成 / 总计","类型准确率","位置准确率","平均耗时","35B 调用比例"], data.benchmark.map(row =>
      [strategies[row.strategy]?.[0] || row.strategy,row.completed + " / " + row.attempted,
       percentage(row.type_correct,row.completed),percentage(row.fault_location_correct,row.fault_location_trials),
       row.mean_seconds ? Number(row.mean_seconds).toFixed(2) + " s" : "—",percentage(row.large_calls_runs,row.completed)])) :
       node("p","暂无四策略评测数据。配置两个 vLLM 服务、运行批量评测后可在这里查看。","empty"));
  } catch (error) {
    for (const target of [smoke,benchmark]) target.replaceChildren(node("p",error.message,"empty"));
  }
}

function navigate() {
  const route = location.hash.slice(1);
  const name = route === "diagnosis-result" ? "workspace" : route;
  const view = ["workspace","injection","history","evaluation"].includes(name) ? name : "workspace";
  for (const pane of document.querySelectorAll("[data-view]")) pane.hidden = pane.dataset.view !== view;
  for (const link of document.querySelectorAll("[data-route]")) {
    const current = link.dataset.route === view;
    link.classList.toggle("active",current);
    if (current) {
      link.setAttribute("aria-current","page");
      $("breadcrumb").textContent = link.lastChild.textContent.trim();
    } else link.removeAttribute("aria-current");
  }
  if (view === "history") loadHistory();
  else if (view === "evaluation") loadEvaluation();
  else if (view === "injection") loadInjection();
  else drawGraph();
}

const faultOptions = {
  link_down: [["s1:s2","s2:s3"]],
  packet_loss: [["s1:s2","s2:s3"],"每向丢包率 (%)",1,90,35],
  high_latency: [["s1:s2","s2:s3"],"每向延迟 (ms)",10,400,50],
  dns_error: [["h3/dns"]],
  web_error: [["h4/http"]]
};

function formatFault(item) {
  const parameter = item.value == null ? "" : " · " + item.value + (item.type === "packet_loss" ? "%" : " ms");
  return fault(item.type) + " · " + item.location.replace(":", " ↔ ") + parameter;
}

function faultFields() {
  const [targets,label,min,max,initial] = faultOptions[$("fault-type").value];
  const locations = $("fault-type").value === "link_down" && config ? config.edges.map(edge=>edge.join(":")) : targets;
  $("fault-location").replaceChildren(...locations.map(target => new Option(target.replace(":", " ↔ "),target)));
  $("fault-param").hidden = !label;
  if (label) {
    $("fault-label").textContent = label;
    Object.assign($("fault-value"),{min,max,value:initial});
  }
}

let previewLocation = null;
function injectionControls() {
  drawInjectionGraph();
  const locked = editing || !injection || injection.busy || busy;
  const rows = injection?.active ? injection.faults : draft;
  $("injection-phase").textContent = injection?.active ? "故障生效中" : "待配置";
  for (const id of ["fault-type","fault-location","fault-value","add-fault"]) $(id).disabled = locked || injection?.active;
  $("apply-injection").disabled = locked || injection?.active || !draft.length;
  $("reset-injection").disabled = locked || !injection?.active;
  $("fault-list").replaceChildren(rows.length ? table(["故障","操作"],rows.map((item,index) => {
    const remove = node("button","移除","table-action");
    remove.disabled = locked;
    remove.onclick = () => { draft.splice(index,1); injectionControls(); };
    return [formatFault(item), injection?.active ? "已注入" : remove];
  })) : node("p","还没有添加故障。","empty"));
}

async function loadInjection() {
  try {
    injection = await api("/api/injection");

    if (config) {
      config.custom = injection.active;
      controls();
    }
    injectionControls();
  } catch (error) {
    $("injection-status").textContent = error.message;
    $("injection-graph-status").textContent = "当前故障状态读取失败。";
  }
}

async function changeInjection(reset) {
  if (editing) return;
  editing = true;
  injectionControls();
  const endpoint = "/api/injection" + (reset ? "/reset" : "");
  $("injection-status").textContent = reset ? "正在恢复网络并检查基线…" : "正在启动拓扑并注入故障…";
  try {
    const result = await api(endpoint,{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify(reset ? {} : {faults:draft})});
    if (!reset) draft = [];
    previewLocation = null;
    $("injection-status").textContent = reset ? (result.restored ? "DNS 和 HTTP 基线已通过。" : "当前没有待恢复的故障。")
                                             : "故障已生效，可以进入诊断工作台。";
  } catch (error) {
    $("injection-status").textContent = error.message;
  } finally {
    editing = false;
    await loadInjection();
  }
}

function connectInjection() {
  for (const type of Object.keys(faultOptions)) $("fault-type").add(new Option(fault(type),type));
  faultFields();
  const previewSelection=()=>{
    previewLocation=$("fault-location").value;
    injectionControls();
  };
  $("fault-type").onchange = () => {faultFields();previewSelection();};
  $("fault-location").onchange = previewSelection;
  $("add-fault").onclick = () => {
    const type = $("fault-type").value, location = $("fault-location").value;
    const hasParameter = Boolean(faultOptions[type][1]);
    if (draft.some(item => item.location === location)) {
      $("injection-status").textContent = "这个位置已有故障，请先移除再修改。";
      return;
    }
    if (hasParameter && (!$("fault-value").value || !$("fault-value").checkValidity())) {
      $("fault-value").reportValidity();
      return;
    }
    draft.push({type,location,value:hasParameter ? Number($("fault-value").value) : null});
    previewLocation = null;
    $("injection-status").textContent = "已加入清单，待注入。";
    injectionControls();
  };
  $("apply-injection").onclick = () => changeInjection(false);
  $("reset-injection").onclick = () => changeInjection(true);
}

async function init() {
  $("analysis-jump").onclick = () => $("analysis-panel").scrollIntoView({behavior:"smooth",block:"start"});
  $("analysis-generate").onclick = generateAnalysis;
  $("analysis-export").onclick = exportAnalysis;
  connectInjection();
  $("start").onclick = () => {
    if (isReplayMode()) window.startReplay?.();
    else start();
  };
  $("retry").onclick = () => start(true);
  $("retry-feedback").oninput = controls;
  $("strategy").onchange = strategyNote;
  $("download").onclick = () => {
    if (!record?.result) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(record,null,2)],{type:"application/json"}));
    const link = node("a");
    link.href = url;
    link.download = "netdiag-" + record.id + ".json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  addEventListener("hashchange", navigate);
  navigate();
  try {
    config = await api("/api/config");
    connect(true);
    for (const tier of ["small","large"]) {
      $(tier+"-dot").classList.toggle("ready",config.models[tier]);
      $(tier+"-state").textContent = config.models[tier] ? "已配置" : "待配置";
    }
    for (const strategy of config.strategies) $("strategy").add(new Option(strategies[strategy][0],strategy));
    $("strategy").value = config.models.small && config.models.large ? "adaptive"
      : config.models.small ? "7b_only" : config.models.large ? "30b_only" : "rules";
    buildGraph("graph", "topology-count", "node-detail", drawGraph);
    buildGraph("injection-graph", "injection-graph-count", "injection-node-detail", drawInjectionGraph);
    faultFields();
    drawGraph();
    drawInjectionGraph();

    controls();
    if (config.active) {
      window.showDiagnosisResult?.("online");
      follow(config.active);
    }
  } catch (error) {
    connect(false);
    status("连接工作台失败。请检查服务并刷新页面。","error");
  }
}
init();



