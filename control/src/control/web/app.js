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
  const response = await fetch(path, options);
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
      result = { host, status: "error", error: error.message };
    }
    if (requests.get(host) !== request) return;
    live.set(host, result);
    render();
    if (!result.busy) {
      requests.delete(host);
      return;
    }
    await new Promise(resolve => window.setTimeout(resolve, 1500));
  }
}

function render() {
  const hosts = layout.hosts.map(host =>
    live.get(host) ?? { host, status: "loading" }
  );
  const hostMap = new Map(hosts.map(h => [h.host, h]));
  pollStatusEl.textContent = hosts.some(h => h.status === "loading") ? "Refreshing…" : "";
  const online = hosts.filter((h) => h.status === "online").length;
  hostsSummaryEl.textContent = hosts.length ? `${online}/${hosts.length} online` : "";
  hostsEl.replaceChildren(
    ...hosts.map((host) => {
      const chip = el("div", `host-chip ${host.status}`);
      chip.append(el("span", `dot ${stateClass(host.status)}`), el("strong", "", host.host));
      if (host.status === "online") {
        chip.append(el("span", "muted", String(host.container_count)));
      } else {
        chip.append(el("span", "muted", host.status));
      }
      if (host.error) chip.title = host.error;
      return chip;
    }),
  );

  const services = layout.services.flatMap(service =>
    service.hosts.map(host => live.get(host)?.placements?.service[service.id])
  );
  const runningServices = services.filter(item => item?.status === "running").length;
  const totalServices = services.length;
  servicesSummaryEl.textContent = totalServices ? `${runningServices}/${totalServices} running` : "";
  servicesEl.replaceChildren(
    ...layout.services.map(service => renderCard("service", service, hostMap)),
  );
  projectsEl.replaceChildren(
    ...layout.projects.map(project => renderCard("workspace", project, hostMap)),
  );
}

function renderCard(kind, resource, hosts) {
  const card = el("article", "card");
  const head = el("div", "card-head");
  head.append(el("h3", "", resource.id));
  const sources = resource.sources?.join(", ");
  if (sources || resource.description) {
    const meta = el("span", "card-meta", sources || resource.description);
    meta.title = sources && resource.description ? `${sources} — ${resource.description}` : meta.textContent;
    head.append(meta);
  }
  const list = el("div", "rows");
  list.append(...resource.hosts.map(host => renderRow(kind, resource.id, hosts.get(host))));
  card.append(head, list);
  return card;
}

function renderRow(kind, name, hostState) {
  const { host, status: hostStatus, error, placements } = hostState;
  const item = placements?.[kind][name];
  const row = el("div", "row");
  const op = item?.operation;
  const status = op ? op.status : hostStatus !== "online" ? hostStatus : item.status ?? "missing";

  const content = el("div", "row-content");
  const info = el("div", "row-info");
  const tone = op ? (op.status === "failed" ? "err" : "warn") : stateClass(status);
  info.append(
    el("span", `dot ${tone}`),
    el("span", "host-name", host),
    el("span", `badge ${tone}`, status),
  );
  content.append(info);
  row.append(content);
  if (op) {
    info.append(el("span", "muted", op.stage));
  } else if (item?.image) {
    info.append(el("span", "image-name", item.image));
    if (item.published_ports.length) {
      const ports = el("div", "published-ports");
      for (const p of item.published_ports) {
        const addr = p.host_ip.includes(":") ? `[${p.host_ip}]` : p.host_ip;
        ports.append(el("span", "badge", `${addr}:${p.published} → ${p.target}/${p.protocol}`));
      }
      content.append(ports);
    }
  } else if (error) {
    const err = el("span", "error-text", error);
    err.title = error;
    info.append(err);
  }

  const actions = el("div", "row-actions");
  const dataset = { name, host };
  const hasLogs = hostStatus === "online" && item.status !== null;
  if (op) {
    if (op.status === "failed") {
      if (op.error) {
        const err = el("p", "error-line", op.error);
        content.append(err);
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
  } else {
    const applyBtn = btn(item.status === null ? "Apply" : "Reapply", "apply", dataset, "primary");
    applyBtn.title = item.desired_image;
    actions.append(applyBtn);
    if (item.status === "running") appendEndpoints(actions, item.endpoints, dataset, kind);
    if (hasLogs) actions.append(btn("Logs", "logs", dataset));
    if (item.status !== null) {
      actions.append(btn("Remove", "delete", dataset));
    }
  }
  row.append(actions);
  return row;
}

function appendEndpoints(container, endpoints, dataset, kind) {
  for (const entry of endpoints) {
    if (kind === "workspace" && entry.target === 22) continue;
    const isT3 = kind === "workspace" && entry.target === T3_PORT;
    const caption = isT3 ? "T3" : String(entry.target);
    const address = hostPort(entry.address, entry.port);
    const published = hostPort(entry.host_ip || "*", entry.published);
    if (!entry.ready) {
      const failed = el("button", "btn", caption);
      failed.type = "button";
      failed.disabled = true;
      failed.title = `Expected Host publication ${published} → ${entry.target}/tcp`;
      container.append(failed);
    } else if (isT3) {
      const pairBtn = btn(caption, "pair-t3", dataset);
      pairBtn.title = `Pair T3 Code at ${address}`;
      container.append(pairBtn);
    } else {
      const href = `http://${address}/`;
      const a = link(caption, href);
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.title = `${address} → ${published} → ${entry.target}`;
      container.append(a);
    }
  }
}

function hostPort(address, port) {
  const host = address.includes(":") ? `[${address}]` : address;
  return `${host}:${port}`;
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

  if (action === "delete" && !window.confirm(`Delete container for ${name} on ${host}?`)) {
    return;
  }

  target.disabled = true;
  try {
    if (action === "create") await api(`${base}/create`, { method: "POST" });
    if (action === "rebuild") await api(`${base}/rebuild`, { method: "POST" });
    if (action === "apply") await api(`${base}/apply`, { method: "POST" });
    if (action === "delete") await api(base, { method: "DELETE" });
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
    const pairingUrl = new URL(`http://${hostPort(address, port)}/pair`);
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
