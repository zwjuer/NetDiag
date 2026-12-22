"use strict";
const ui = id => document.getElementById(id);
let replayGraph, replayReport;

function refreshReplayReport() {
  if (workspace.dataset.source !== "replay") return;
  ui("analysis-generate").disabled = !replayReport?.ids.length || replayReport.analyzing ||
    !config?.models.large;
  ui("analysis-export").disabled = !replayReport;
  ui("replay-report-source").textContent = replayReport?.model
    ? replayReport.model + " 分析 · 基于 NIKA 历史观测" : "基于 NIKA 历史观测";
  ui("replay-report-status").textContent = replayReport?.message || "";
  renderReportSections(ui("replay-report-sections"), replayReport?.sections || []);
}

async function generateReplayAnalysis() {
  const report = replayReport;
  if (!report?.ids.length || report.analyzing) return;
  report.analyzing = true;
  report.message = "正在调用 35B，根据已读取的历史观测生成报告…";
  refreshReplayReport();
  try {
    const data = await api("/api/replay/" + encodeURIComponent(report.id) + "/report", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({run_id:report.runId})
    });
    report.model = data.model;
    report.sections = data.sections;
    report.reportId = data.id;
    report.message = "深入分析报告已生成。";
  } catch (error) {
    report.message = error.message;
  } finally {
    report.analyzing = false;
    if (replayReport === report) refreshReplayReport();
  }
}

function exportReplayAnalysis() {
  if (replayReport) downloadReport(replayReport.reportId || replayReport.id,
    ui("replay-report-source").textContent + " · " + replayReport.source, replayReport.sections);
}
const workspace = ui("workspace");
let setupMode = new URLSearchParams(location.search).get("mode")==="replay" ? "replay" : "online";
const modePicker = ui("setup-mode");
modePicker.value = setupMode;
modePicker.onchange = () => {
  setupMode = modePicker.value;
  diagnosisLayout();
  controls();
};
function diagnosisLayout() {
  const result = location.hash === "#diagnosis-result" && !!workspace.dataset.source;
  workspace.dataset.stage = result ? "result" : "setup";
  const archived = result && workspace.dataset.source === "replay";
  workspace.dataset.setup = setupMode;
  ui("diagnosis-heading").textContent = result ? "诊断结果" : setupMode==="online" ? "在线仿真诊断" : "离线回放诊断";
  ui("diagnosis-subtitle").textContent = !result ? (setupMode==="online" ? "在 Mininet 中注入故障后，可直接启动诊断。" : "选择一个 NIKA 历史案例，查看资料或启动诊断。")
    : archived ? "NIKA 历史观测 · 模型逐步读取证据" : "Mininet 在线仿真 · 实时探测";
  if (!result) workspace.dataset.source = "";
}
window.showDiagnosisResult = source => {
  workspace.dataset.source = source;
  if (source === "online" && config) {
    const hosts = Object.keys(config.hosts).length;
    ui("topology-count").textContent = hosts + " 主机 / " + (new Set(config.edges.flat()).size - hosts) + " 交换机";
  }
  location.hash = "diagnosis-result";
  diagnosisLayout();
  for (const id of ["run-stats","run-topology","run-details"]) ui(id).hidden=false;
  ui("diagnosis-grid").classList.remove("collecting");
  window.scrollTo(0,0);
};
addEventListener("hashchange",diagnosisLayout);
diagnosisLayout();
async function getInsight(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error("数据暂不可用");
  return response.json();
}
function drawReplayGraph(edges) {
  const ids = [...new Set(edges.flat())];
  const elements = ids.map(id => ({data: {id}}));
  for (const [source,target] of edges) elements.push({data:{id:source+":"+target,source,target}});
  replayGraph?.destroy();
  replayGraph = cytoscape({container:ui("replay-cy"),elements,layout:{name:"breadthfirst",roots:ids.includes("s1") ? "#s1" : undefined,padding:35},
    style:[
      {selector:"node",style:{"label":"data(id)","background-color":"#55cdb5",color:"#e8f3fb","font-size":13,"text-valign":"bottom","text-margin-y":6}},
      {selector:"edge",style:{"line-color":"#5d829b",width:2,"curve-style":"bezier"}},
      {selector:":selected",style:{"border-width":3,"border-color":"#f4cd74"}}
    ]});
}
(async()=>{
  const select=ui("replay-case");
  const timeline=ui("timeline"), citations=ui("replay-citations");
  const report=ui("replay-report-sections");
  const setPhase=(label, tone="")=>{
    ui("run-phase").textContent=label;
    ui("run-phase").className="pill"+(tone ? " "+tone : "");
  };
  try {
    const cases=await getInsight("/api/replay");
    select.replaceChildren(...cases.map(item=>new Option(item.name,item.id)));
    ui("case-load-status").textContent=cases.length ? "" : "暂无已导入的 NIKA 案例。";
    const showCase=async()=>{
      const current=cases.find(item=>item.id===select.value);
      ui("replay-source").textContent=current ? "NIKA 历史采集 · "+current.observations+" 条观测" : "";
      ui("replay-topology").hidden=!current?.topology?.length;
      ui("topology-count").textContent=current?.topology?.length ? new Set(current.topology.flat()).size+" 节点 / "+current.topology.length+" 链路" : "无拓扑记录";
      if(current?.topology?.length) drawReplayGraph(current.topology);
      const list=ui("replay-observations");
      list.replaceChildren();
      if(!current) return;
      const id=current.id;
      const expectedCase = list.dataset.case = id;
      try {
        const capture=await getInsight("/api/replay/"+encodeURIComponent(id));
        if(list.dataset.case!==expectedCase) return;
        const origin=document.createElement("a");
        origin.href=capture.source;
        origin.textContent="查看原始数据发布页";
        origin.target="_blank";
        origin.rel="noopener noreferrer";
        ui("replay-source").replaceChildren(document.createTextNode("历史采集 · "+capture.observations.length+" 条 · "),origin);
        const entry=document.createElement("p");
        entry.textContent="原始轨迹："+(capture.original_entry || id);
        list.append(entry);
        for(const observation of capture.observations) {
          const row=document.createElement("details");
          const title=document.createElement("summary");
          title.append(node("code", observation.tool || "观测"), node("span", observation.id));
          if (observation.timestamp) title.append(node("small", observation.timestamp));
          const output=document.createElement("pre");
          const target=observation.target;
          output.textContent=(target ? "检测参数 "+(typeof target==="string" ? target : JSON.stringify(target))+"\n\n" : "")+
            (typeof observation.output==="string" ? observation.output : JSON.stringify(observation.output,null,2));
          row.dataset.evidenceId=observation.id;
          row.append(title,output);
          list.append(row);
        }
      } catch(error) { if(list.dataset.case===expectedCase) list.textContent=error.message; }
    };

    select.onchange=controls;
    controls();
    ui("replay-preview").hidden=!cases.length;
    const showReplayView=(running)=>{
      window.showDiagnosisResult("replay");
      showSymptomSummary(ui("symptom").value.trim());
      ui("timeline-scroll").scrollTop=0;
      ui("evidence-scroll").scrollTop=0;
      timeline.replaceChildren(running ? timelineItem("开始分析 NIKA 历史观测", "", new Date().toISOString()) :
        node("li", "启动诊断后显示模型推理与历史观测读取过程。", "empty"));
      citations.replaceChildren();
      replayReport=null;
      refreshReplayReport();
      ui("analysis-panel").hidden=ui("analysis-jump").hidden=!running;
      ui("stat-fault").textContent=running ? "正在诊断" : "案例资料";
      ui("stat-time").textContent="—";
      ui("stat-probes").textContent=running ? "0 条" : "—";
      ui("stat-restore").textContent="历史回放";
      setPhase(running ? "正在诊断" : "未启动");
      ui("evidence-count").textContent="历史观测";
      ui("evidence-note").textContent="NIKA 历史检测输出，可展开查看";
      status(running ? "正在分析历史观测…" : "可启动所选案例的诊断。");
      showCase();
    };
    ui("replay-preview").onclick=event=>{
      event.preventDefault();
      if (workspace.dataset.replayBusy!=="true") showReplayView(false);
    };
    window.startReplay=async()=>{
      if (!select.value || workspace.dataset.replayBusy==="true") return;
      const caseId=select.value;
      workspace.dataset.replayBusy="true";
      showReplayView(true);
      controls();
      const started=performance.now();
      let reads=0, finished=false;
      const append=(message, stage, tone, at=new Date().toISOString())=>{
        timeline.append(timelineItem(message, stage, at, tone));
      };
      const tell=event=>{
        const tier={SMALL:"8B",LARGE:"35B"}[event.tier] || "模型";
        const at=event.at || new Date().toISOString();
        switch(event.status) {
          case "model": append(tier+" 推理请求 #"+event.round, "模型推理", "model", at); break;
          case "archived":
            if (event.purpose) append(event.purpose, "制定计划", "", at);
            append([event.read,event.tool].filter(Boolean).join(" · "), "读取历史观测", "read", at);
            ui("stat-probes").textContent=++reads+" 条";
            break;
          case "already_read": append(event.read+" · 该观测已读取", "调整计划", "adjust", at); break;
          case "not_captured": append(event.read+" · 该观测未采集", "调整计划", "adjust", at); break;
          case "switch": append("切换到 "+tier+"，继承 "+event.observations+" 条已读观测", "切换模型", "model", at); break;
          case "insufficient_evidence": append("当前证据不足", "证据判断", "adjust", at); break;
          case "model_error": append(tier+" 推理服务调用失败", "模型异常", "adjust", at); break;
          case "invalid_model_response": append("模型响应未通过校验", "调整计划", "adjust", at); break;
          default: append(event.message || event.status, "", "", at);
        }
      };
      const fail=message=>{
        finished=true;
        status("分析未完成","error");
        ui("stat-fault").textContent="分析未完成";
        setPhase("失败","error");
        append(message, "诊断异常", "adjust");
        renderReportSections(report, [{title:"分析状态",items:[message]}]);
      };
      const handle=line=>{
        if (!line.trim()) return;
        const frame=JSON.parse(line);
        if (frame.event) tell(frame.event);
        if (frame.error) fail(frame.error);
        if (frame.result) {
          finished=true;
          const result=frame.result.result;
          const references=result.evidence || [];
          const elapsed=((performance.now()-started)/1000).toFixed(2)+" s";
          status("历史观测分析已结束。");
          ui("stat-fault").textContent=result.failure === "model_error" ? "模型调用失败"
            : result.failure ? "分析未完成" : result.insufficient ? "证据不足" : "分析完成";
          ui("stat-time").textContent=elapsed;
          setPhase(result.failure ? "分析未完成" : "分析结束", result.failure ? "error" : "success");
          append("已读取 "+reads+" 条历史观测", "分析完成");
          replayReport = {
            id:caseId, runId:frame.result.run_id,
            source:frame.result.source,
            ids:frame.result.observations.map(item=>item.id),
            sections:[
              {title:"分析结论",items:[result.conclusion]},
              {title:"引用证据",items:references.length ? references : ["未引用历史观测。"]},
              {title:"运行记录",items:["读取 "+reads+" 条历史观测","耗时 "+elapsed]}
            ]
          };
          refreshReplayReport();
          for (const id of references) {
            const button=node("button", "查看证据 "+id, "secondary");
            button.type="button";
            button.onclick=()=>{
              const row=[...ui("replay-observations").querySelectorAll("details")].find(item=>item.dataset.evidenceId===String(id));
              if (row) {row.open=true;row.scrollIntoView({block:"center"});}
            };
            citations.append(button);
          }
        }
      };
      try {
        const path="/api/replay/"+encodeURIComponent(caseId)+"/stream";
        const options={method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({strategy:ui("strategy").value,symptom:ui("symptom").value.trim()})};
        const response=await fetch(path,options);
        if(!response.ok || !response.body) throw new Error("无法启动离线诊断");
        const reader=response.body.getReader(), decoder=new TextDecoder();
        let pending="";
        for(;;){
          const {done,value}=await reader.read();
          pending+=decoder.decode(value,{stream:!done});
          const rows=pending.split("\n");
          pending=rows.pop();
          rows.forEach(handle);
          if(done){handle(pending);break;}
        }
        if (!finished) fail("诊断连接已结束，未收到分析结果。");
      } catch(error) {fail(error.message);}
      finally {delete workspace.dataset.replayBusy;controls();}
    };
    controls();
  } catch(error) {
    status(error.message,"error");
    select.replaceChildren(new Option("案例加载失败",""));
    ui("case-load-status").textContent="案例加载失败，请刷新页面后重试。";
    controls();
  }
})();




