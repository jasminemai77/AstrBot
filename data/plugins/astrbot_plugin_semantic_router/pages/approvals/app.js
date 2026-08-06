/* WebUI approval panel.  The official plugin bridge supplies dashboard auth. */
(async () => {
  const bridge = window.AstrBotPluginPage;
  const status = document.getElementById("status");
  const items = document.getElementById("items");
  const jobs = document.getElementById("jobs");
  if (!bridge) { status.textContent = "AstrBot 插件页面桥接不可用。"; return; }
  const api = (path, method = "GET", body = {}) => method === "GET"
    ? bridge.apiGet(path, {})
    : bridge.apiPost(path, body);
  const escapeHtml = (value) => String(value ?? "").replace(/[&<>\"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;"
  }[c]));
  const terminalStates = new Set(["succeeded", "failed", "cancelled", "expired", "interrupted"]);
  async function loadApprovals() {
    status.textContent = "正在读取…";
    try {
      const result = await api("approvals");
      if (!result?.success) throw new Error(result?.message || "读取失败");
      const list = result.items || [];
      items.innerHTML = list.length ? list.map((item) => `
        <article class="card" data-id="${escapeHtml(item.approval_id)}">
          <div class="row"><strong>${escapeHtml(item.tool_name)}</strong>
            <span class="meta">${escapeHtml(item.risk)} · ${escapeHtml(item.approval_id)}</span></div>
          <div class="summary">${escapeHtml(item.args_summary || "（无参数摘要）")}</div>
          <div class="meta">参数名：${escapeHtml((item.argument_names || []).join(", ") || "无")}</div>
          <div class="row" style="margin-top:12px"><button class="approve">批准</button><button class="reject">拒绝</button></div>
        </article>`).join("") : "<div class='card'>当前没有待审批操作。</div>";
      items.querySelectorAll("article").forEach((card) => {
        const id = card.dataset.id;
        card.querySelector(".approve").onclick = () => decide(id, "approve");
        card.querySelector(".reject").onclick = () => decide(id, "reject");
      });
      status.textContent = `共 ${list.length} 条待审批操作`;
    } catch (error) { status.textContent = `读取失败：${error.message || error}`; }
  }
  async function loadJobs() {
    try {
      const result = await api("jobs");
      if (!result?.success) throw new Error(result?.message || "读取失败");
      const list = result.items || [];
      jobs.innerHTML = list.length ? list.map((job) => `
        <article class="card" data-job-id="${escapeHtml(job.job_id)}">
          <div class="row"><strong>${escapeHtml(job.tool_name)}</strong>
            <span class="meta">${escapeHtml(job.status)} · ${escapeHtml(job.job_id)}</span></div>
          <div class="summary">${escapeHtml(job.error_summary || job.result_preview || "等待结果")}</div>
          <div class="meta">创建：${escapeHtml(job.created_at || "未知")} · 耗时：${escapeHtml(job.elapsed_ms ?? 0)} ms</div>
          ${job.cancellable && !terminalStates.has(job.status) ? "<button class='reject cancel-job'>取消任务</button>" : ""}
        </article>`).join("") : "<div class='card'>当前没有长任务。</div>";
      jobs.querySelectorAll(".cancel-job").forEach((button) => {
        button.onclick = () => cancelJob(button.closest("article").dataset.jobId);
      });
    } catch (error) { jobs.innerHTML = `<div class='card'>任务读取失败：${escapeHtml(error.message || error)}</div>`; }
  }
  async function load() {
    await Promise.all([loadApprovals(), loadJobs()]);
  }
  async function decide(id, action) {
    try {
      const result = await api(`approvals/${encodeURIComponent(id)}`, "POST", { action });
      status.textContent = result?.message || (result?.success ? "已处理" : "处理失败");
      await loadApprovals();
    } catch (error) { status.textContent = `处理失败：${error.message || error}`; }
  }
  async function cancelJob(id) {
    try {
      const result = await api(`jobs/${encodeURIComponent(id)}/cancel`, "POST", {});
      status.textContent = result?.message || (result?.success ? "任务已取消" : "取消失败");
      await loadJobs();
    } catch (error) { status.textContent = `取消失败：${error.message || error}`; }
  }
  document.getElementById("refresh").onclick = load;
  await bridge.ready();
  await load();
})();
