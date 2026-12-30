const T3_PORT = 8040;
let layout;
const live = new Map();
const requests = new Map();
let toastTimer = null;

const hostsEl = document.querySelector("#hosts");
const hostsSummaryEl = document.querySelector("#hosts-summary");
const projectsEl = document.querySelector("#projects");
const servicesEl = document.querySelector("#services");
const servicesSummaryEl = document.querySelector("#services-summary");
const pollStatusEl = document.querySelector("#poll-status");
const toastEl = document.querySelector("#toast");

document.querySelector("#refresh").addEventListener("click", refresh);
projectsEl.addEventListener("click", (event) => handleAction(event, "workspace"));
servicesEl.addEventListener("click", (event) => handleAction(event, "service"));

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
  return body;
}

async function refresh() {
  try {
    layout = await api("/api/dashboard", { cache: "no-store" });
    render();
    await Promise.all(layout.hosts.map(refreshHost));
  } catch (error) {
    notify(error.message);
  }
}

async function refreshHost(host) {
  const request = Symbol();
  requests.set(host, request);
  while (requests.get(host) === request) {
    let result;
    try {
      result = await api(`/api/hosts/${encodeURIComponent(host)}`, {
        cache: "no-store", signal: AbortSignal.timeout(65_000),
      });
    } catch (error) {
      result = { host, status: "error", error: error.message, containers: [], operations: [] };
    }
    if (requests.get(host) !== request) return;
    live.set(host, result);
    render();
    if (result.status !== "loading" && !result.operations.some(op => op.status !== "failed")) {
      requests.delete(host);
      return;
    }
    await new Promise(resolve => window.setTimeout(resolve, 1500));
  }
}

function placement(kind, name, configured) {
  const result = live.get(configured.host);
  const info = result?.containers.find(c => c.kind === kind && c.name === name);
  const operation = result?.operations.find(op => op.kind === kind && op.name === name);
  return { status: null, endpoints: [], ...configured, ...info, operation };
}

function render() {
  const data = layout;
  const hosts = data.hosts.map(host =>
    live.get(host) ?? { host, status: "loading", containers: [], operations: [] }
  );
  const hostMap = new Map(hosts.map(h => [h.host, h]));
  pollStatusEl.textContent = hosts.some(h => h.status === "loading") ? "Refreshing…" : "";
  const online = hosts.filter((h) => h.status === "online").length;
  hostsSummaryEl.textContent = data.hosts.length ? `${online}/${data.hosts.length} online` : "";
  hostsEl.replaceChildren(
    ...hosts.map((host) => {
      const chip = el("div", `host-chip ${host.status}`);
      chip.append(el("span", `dot ${stateClass(host.status)}`), el("strong", "", host.host));
      if (host.status === "online") {
        chip.append(el("span", "muted", `${host.containers.length}`));
      } else {
        chip.append(el("span", "muted", host.status));
      }
      if (host.error) chip.title = host.error;
      return chip;
    }),
  );

  projectsEl.replaceChildren(
    ...data.projects.map((project) => {
      const card = el("article", "card");
      const head = el("div", "card-head");
      head.append(el("h3", "", project.id));
      const sub = project.sources.join(", ") || project.description || "";
      if (sub) {
        const meta = el("span", "card-meta", sub);
        meta.title = project.description ? `${sub} — ${project.description}` : sub;
        head.append(meta);
      }
      card.append(head);
      const list = el("div", "rows");
      project.hosts.forEach((item) =>
        list.append(renderRow("workspace", project.id, item, hostMap.get(item.host))),
      );
      card.append(list);
      return card;
    }),
  );

  const runningServices = data.services.reduce(
    (sum, s) => sum + s.hosts.filter((h) => placement("service", s.id, h).status === "running").length,
    0,
  );
  const totalServices = data.services.reduce((sum, s) => sum + s.hosts.length, 0);
  servicesSummaryEl.textContent = totalServices ? `${runningServices}/${totalServices} running` : "";
  servicesEl.replaceChildren(
    ...data.services.map((service) => {
      const card = el("article", "card");
      const head = el("div", "card-head");
      head.append(el("h3", "", service.id));
      card.append(head);
      const list = el("div", "rows");
      service.hosts.forEach((item) =>
        list.append(renderRow("service", service.id, item, hostMap.get(item.host))),
      );
      card.append(list);
      return card;
    }),
  );
}

function renderRow(kind, name, configured, hostState) {
  const item = placement(kind, name, configured);
  const row = el("div", "row");
  const hostStatus = hostState?.status ?? "offline";
  const op = item.operation;
  const status = op ? op.status : hostStatus !== "online" ? hostStatus : item.status ?? "missing";

  const info = el("div", "row-info");
  const tone = op ? (op.status === "failed" ? "err" : "warn") : stateClass(status);
  info.append(
    el("span", `dot ${tone}`),
    el("span", "host-name", item.host),
    el("span", `badge ${tone}`, status),
  );
  if (op) {
    info.append(el("span", "muted", op.stage));
  } else if (item.image) {
    const img = el("span", "image-name", item.image);
    img.title = item.image;
    info.append(img);
    for (const p of item.published_ports || []) {
      const addr = p.host_ip.includes(":") ? `[${p.host_ip}]` : p.host_ip;
      info.append(el("span", "badge", `${addr}:${p.published} → ${p.target}/${p.protocol}`));
    }
  } else if (hostState?.error) {
    const err = el("span", "error-text", hostState.error);
    err.title = hostState.error;
    info.append(err);
  }
  row.append(info);

  const actions = el("div", "row-actions");
  const dataset = { name, host: item.host };
  const hasLogs = hostStatus === "online" && item.status !== null;
  if (op) {
    if (op.status === "failed") {
      if (op.error) {
        const err = el("p", "error-line", op.error);
        row.append(err);
      }
      if (hasLogs) actions.append(btn("Logs", "logs", dataset));
      actions.append(btn("Dismiss", "dismiss", dataset));
    }
    row.append(actions);
    return row;
  }

  if (hostStatus !== "online") return row;
  if (kind === "workspace") {
    if (item.status === null) {
      const createBtn = btn("Create", "create", dataset, "primary");
      createBtn.title = item.desired_image;
      actions.append(createBtn);
    } else {
      if (item.status === "running" && item.ssh_ready) {
        actions.append(link("VSCode", item.vscode_url, "primary"));
        const sshBtn = btn("SSH", "copy-ssh", { ...dataset, command: item.ssh_command });
        sshBtn.title = `Copy ${item.ssh_command}`;
        actions.append(sshBtn);
      }
      if (item.status === "running") appendEndpoints(actions, item.endpoints, dataset, kind);
      if (hasLogs) actions.append(btn("Logs", "logs", dataset));
      actions.append(btn("Rebuild", "rebuild", dataset));
    }
    actions.append(btn("Delete", "delete", dataset));
    actions.append(btn("Purge", "purge", dataset, "danger"));
  } else {
    const applyBtn = btn(item.status === null ? "Apply" : "Reapply", "apply", dataset, "primary");
    applyBtn.title = item.desired_image;
    actions.append(applyBtn);
    if (item.status === "running") appendEndpoints(actions, item.endpoints, dataset, kind);
    if (hasLogs) actions.append(btn("Logs", "logs", dataset));
    if (item.status !== null) {
      actions.append(btn("Remove", "delete", dataset));
    }
    actions.append(btn("Purge", "purge", dataset, "danger"));
  }
  row.append(actions);
  return row;
}

function appendEndpoints(container, endpoints, dataset, kind) {
  for (const entry of endpoints) {
    if (kind === "workspace" && entry.target === 22) continue;
    const isT3 = kind === "workspace" && entry.target === T3_PORT;
    const caption = isT3 ? "T3" : String(entry.target);
    if (!entry.ready) {
      const failed = el("button", "btn", caption);
      failed.type = "button";
      failed.disabled = true;
      failed.title = `Expected Host publication ${entry.host_ip || "*"}:${entry.published} → ${entry.target}/tcp`;
      container.append(failed);
    } else if (isT3) {
      const pairBtn = btn(caption, "pair-t3", dataset);
      const via = `${entry.host_ip || "*"}:${entry.published} → `;
      pairBtn.title = `Pair T3 Code on 127.0.0.1:${entry.local_port} → ${via}:${entry.target}`;
      container.append(pairBtn);
    } else {
      const href = `http://127.0.0.1:${entry.local_port}/`;
      const a = link(caption, href);
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      const via = `${entry.host_ip || "*"}:${entry.published} → `;
      a.title = `127.0.0.1:${entry.local_port} → ${via}:${entry.target}`;
      container.append(a);
    }
  }
}

async function handleAction(event, kind) {
  const target = event.target.closest("[data-action]");
  if (!target) return;
  const { action, name, host, command } = target.dataset;
  const base = kind === "workspace"
    ? `/api/workspaces/${encodeURIComponent(name)}/${encodeURIComponent(host)}`
    : `/api/services/${encodeURIComponent(name)}/${encodeURIComponent(host)}`;

  if (action === "copy-ssh") {
    try {
      await navigator.clipboard.writeText(command);
      target.textContent = "Copied";
      window.setTimeout(() => {
        if (target.isConnected) target.textContent = "SSH";
      }, 1500);
    } catch (error) {
      notify(`Copy failed: ${error.message}`);
    }
    return;
  }

  if (action === "pair-t3") {
    await openT3Pairing(target, `${base}/pair-t3`);
    return;
  }

  if (action === "logs") {
    await openLogs(`${name} @ ${host}`, `${base}/logs`);
    return;
  }

  if ((action === "delete" || action === "purge") && !window.confirm(
    `${action === "purge" ? "Purge container AND data" : "Delete container"} for ${name} on ${host}?`,
  )) {
    return;
  }

  target.disabled = true;
  try {
    if (action === "create") await api(`${base}/create`, { method: "POST" });
    if (action === "rebuild") await api(`${base}/rebuild`, { method: "POST" });
    if (action === "apply") await api(`${base}/apply`, { method: "POST" });
    if (action === "delete") await api(`${base}?purge=false`, { method: "DELETE" });
    if (action === "purge") await api(`${base}?purge=true`, { method: "DELETE" });
    if (action === "dismiss") await api(`${base}/operation`, { method: "DELETE" });
  } catch (error) {
    notify(error.message);
  } finally {
    await refreshHost(host);
  }
}

async function openLogs(title, path) {
  const dialog = el("dialog", "logs-dialog");
  const heading = el("h2", "", `Logs · ${title}`);
  heading.id = "logs-title";
  dialog.setAttribute("aria-labelledby", heading.id);
  const status = el("p", "muted");
  status.setAttribute("role", "status");
  const output = el("pre", "logs-output");
  output.tabIndex = 0;
  const refreshBtn = el("button", "btn", "Refresh");
  refreshBtn.type = "button";
  const closeBtn = el("button", "btn", "Close");
  closeBtn.type = "button";
  closeBtn.autofocus = true;
  closeBtn.addEventListener("click", () => dialog.close());
  const actions = el("div", "dialog-actions");
  actions.append(refreshBtn, closeBtn);
  dialog.append(heading, status, output, actions);

  const controller = new AbortController();
  dialog.addEventListener("close", () => {
    controller.abort();
    dialog.remove();
  }, { once: true });

  async function loadLogs() {
    refreshBtn.disabled = true;
    output.hidden = true;
    status.hidden = false;
    status.className = "muted";
    status.textContent = "Loading logs…";
    try {
      const { logs } = await api(path, { signal: controller.signal, cache: "no-store" });
      if (!dialog.open) return;
      if (logs.trim()) {
        output.textContent = logs;
        output.hidden = false;
        output.scrollTop = output.scrollHeight;
        status.hidden = true;
      } else {
        status.textContent = "No logs available.";
      }
    } catch (error) {
      if (!dialog.open) return;
      status.className = "error-text";
      status.textContent = error.message;
    } finally {
      refreshBtn.disabled = false;
    }
  }

  refreshBtn.addEventListener("click", loadLogs);
  document.body.append(dialog);
  dialog.showModal();
  await loadLogs();
}

async function openT3Pairing(button, pairPath) {
  button.disabled = true;
  try {
    const { address, port, credential } = await api(pairPath, { method: "POST" });
    const pairingUrl = new URL(`http://${address}:${port}/pair`);
    pairingUrl.hash = new URLSearchParams({ token: credential }).toString();
    const appUrl = `t3code://pair?${new URLSearchParams({ pairingUrl: pairingUrl.href })}`;

    const dialog = el("dialog", "pairing-dialog");
    const copyBtn = el("button", "pairing-code", "");
    copyBtn.type = "button";
    copyBtn.append(el("code", "", credential));
    const status = el("p", "muted", "Valid for 5 minutes. Click code to copy.");
    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(credential);
        status.textContent = "Copied pairing code.";
      } catch {
        status.textContent = "Copy failed; use Open T3 Code.";
      }
    });
    const closeBtn = el("button", "btn", "Close");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => dialog.close());
    const actions = el("div", "dialog-actions");
    actions.append(link("Open T3 Code", appUrl, "primary"), closeBtn);
    dialog.append(el("h2", "", "T3 Code Pairing"), copyBtn, status, actions);
    dialog.addEventListener("close", () => dialog.remove(), { once: true });
    document.body.append(dialog);
    dialog.showModal();
  } catch (error) {
    notify(error.message);
  } finally {
    button.disabled = false;
  }
}

function stateClass(status) {
  if (status === "running" || status === "online") return "ok";
  if (status === "queued" || status === "loading") return "warn";
  if (status === "failed" || status === "offline" || status === "error") return "err";
  return "idle";
}

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function btn(label, action, dataset = {}, variant = "") {
  const node = el("button", variant ? `btn ${variant}` : "btn", label);
  node.type = "button";
  Object.assign(node.dataset, { action, ...dataset });
  return node;
}

function link(label, href, variant = "") {
  const node = el("a", variant ? `btn ${variant}` : "btn", label);
  node.href = href;
  return node;
}

function notify(message) {
  toastEl.textContent = message;
  toastEl.classList.add("visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toastEl.classList.remove("visible"), 3500);
}

refresh();
