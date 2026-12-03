const DEFAULT_WORKSPACE = "default";
let pollTimer = null;
let refreshInFlight = false;
let projectHosts = new Map();
let pendingDelete = null;
let pendingLogs = null;

const hostsElement = document.querySelector("#hosts");
const hostsSummaryElement = document.querySelector("#hosts-summary");
const projectsElement = document.querySelector("#projects");
const servicesElement = document.querySelector("#services");
const servicesSummaryElement = document.querySelector("#services-summary");
const pollStatusElement = document.querySelector("#poll-status");
const workspaceDialog = document.querySelector("#workspace-dialog");
const deleteDialog = document.querySelector("#delete-dialog");
const logsDialog = document.querySelector("#logs-dialog");
const imageDialog = document.querySelector("#image-dialog");
const toastElement = document.querySelector("#toast");
const deleteStatusElement = document.querySelector("#delete-status");
const deleteDetailElement = document.querySelector("#delete-detail");
const deleteConfirmButton = document.querySelector("#delete-confirm");
const logsStatusElement = document.querySelector("#logs-status");
const logsOutputElement = document.querySelector("#logs-output");

document.querySelector("#refresh-button").addEventListener("click", () => refresh());
document.querySelector("#workspace-form").addEventListener("submit", createWorkspace);
document.querySelector("#logs-refresh").addEventListener("click", loadLogs);
deleteConfirmButton.addEventListener("click", confirmDelete);
deleteDialog.addEventListener("close", () => {
  pendingDelete = null;
});
logsDialog.addEventListener("close", () => {
  pendingLogs = null;
});
document.querySelectorAll("[data-close]").forEach((button) => {
  button.addEventListener("click", () => document.querySelector(`#${button.dataset.close}`).close());
});

projectsElement.addEventListener("click", async (event) => {
  const target = event.target.closest("[data-action]");
  if (!target) return;
  const { action, project, workspace, host, command } = target.dataset;
  if (action === "new") openWorkspaceDialog(project);
  if (action === "quick") await submitWorkspace(project, host, DEFAULT_WORKSPACE);
  if (action === "delete") {
    await deleteWorkspace(project, host, workspace, false);
  }
  if (action === "purge") {
    await deleteWorkspace(project, host, workspace, true);
  }
  if (action === "rebuild") await rebuildWorkspace(target, project, host, workspace);
  if (action === "logs") openWorkspaceLogsDialog(project, host, workspace);
  if (action === "dismiss-operation") {
    await dismissWorkspaceOperation(target, project, host, workspace);
  }
  if (action === "copy-ssh") await copySshCommand(target, command);
  if (action === "open-t3") await openT3Code(target, project, host, workspace);
  if (action === "open-paseo") await openPaseoConnection(target, project, host, workspace);
  if (action === "image-details") openImageDetails(target.dataset);
});

servicesElement.addEventListener("click", async (event) => {
  const target = event.target.closest("[data-action]");
  if (!target) return;
  const { action, service, host } = target.dataset;
  if (action === "apply") await applyService(target, service, host);
  if (action === "remove") await removeService(service, host, false);
  if (action === "purge") await removeService(service, host, true);
  if (action === "logs") openServiceLogsDialog(service, host);
  if (action === "dismiss-operation") {
    await dismissServiceOperation(target, service, host);
  }
});

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error);
  return body;
}

async function refresh(rescan = true) {
  if (refreshInFlight) {
    if (rescan) await api("/api/dashboard/refresh", { method: "POST" });
    return;
  }
  refreshInFlight = true;
  pollStatusElement.textContent = "Refreshing…";
  try {
    if (rescan) await api("/api/dashboard/refresh", { method: "POST" });
    const dashboard = await api("/api/dashboard");
    const busy = dashboard.operations.some((operation) =>
      ["queued", "running"].includes(operation.status),
    );
    if ((busy || dashboard.refreshing) && !pollTimer) {
      pollTimer = window.setInterval(() => refresh(false), 1500);
    } else if (!busy && !dashboard.refreshing && pollTimer) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
    pollStatusElement.textContent = dashboard.refreshing
      ? "Refreshing Hosts…"
      : busy ? "Operations running" : "";
    if (hasActiveSelection()) return;
    render(dashboard);
  } catch (error) {
    pollStatusElement.textContent = "";
    notify(error.message);
  } finally {
    refreshInFlight = false;
  }
}

function render(dashboard) {
  renderHosts(dashboard.hosts);
  renderProjects(dashboard);
  renderServices(dashboard);
  document.querySelector("#tokens-status").textContent = Object.entries(dashboard.tokens)
    .map(([provider, loaded]) => `${provider === "github" ? "GitHub" : "GitLab"} ${loaded ? "loaded" : "not configured"}`)
    .join(" · ");
}

const RUNNING_STATES = new Set(["running", "succeeded"]);
const PENDING_STATES = new Set(["queued", "pending", "created", "paused", "loading"]);

function classifyStatus(status) {
  if (RUNNING_STATES.has(status)) return "running";
  if (PENDING_STATES.has(status)) return "pending";
  return "stopped";
}

function renderHosts(hosts) {
  const online = hosts.filter((host) => host.status === "online").length;
  hostsSummaryElement.textContent = hosts.length ? `${online}/${hosts.length} online` : "";
  hostsElement.replaceChildren(
    ...hosts.map((host) => {
      const item = element("div", `host ${host.status}`);
      const identity = element("div", "host-identity");
      identity.append(element("span", "status-dot"));
      identity.append(element("strong", "", host.id));
      item.append(identity);
      if (host.status !== "online") item.append(element("span", "host-state", host.status));
      if (host.workspace_count !== null) {
        item.append(element("span", "host-count", `${host.workspace_count} workspaces`));
      }
      if (host.error) item.append(element("span", "host-error", host.error));
      return item;
    }),
  );
}

function projectSource(project) {
  if (!project.source.length) return project.open_path;
  return project.source
    .map((source) => (source.type === "git" ? source.url : `${source.type}:${source.repository}`))
    .join(", ");
}

function renderProjects(dashboard) {
  const onlineHosts = new Set(
    dashboard.hosts.filter((host) => host.status === "online").map((host) => host.id),
  );
  const loadingHosts = new Set(
    dashboard.hosts.filter((host) => host.status === "loading").map((host) => host.id),
  );
  projectHosts = new Map(
    dashboard.projects.map((project) => [
      project.id,
      project.hosts.filter((host) => onlineHosts.has(host.name)),
    ]),
  );
  const cards = dashboard.projects.map((project) => {
    const workspaces = dashboard.workspaces.filter((item) => item.project === project.id);
    const operations = dashboard.operations.filter(
      (item) => item.kind === "workspace" && item.project === project.id,
    );
    const occupiedDefaultHosts = new Set([
      ...workspaces
        .filter((workspace) => workspace.workspace === DEFAULT_WORKSPACE)
        .map((workspace) => workspace.host),
      ...operations
        .filter((operation) => operation.resource === DEFAULT_WORKSPACE)
        .map((operation) => operation.host),
    ]);
    const card = element("article", "project-card");
    const header = element("div", "project-header");
    const name = element("h3", "", project.id);
    const source = projectSource(project);
    name.title = project.description ? `${source} - ${project.description}` : source;
    const title = element("div", "project-title");
    const sourceLine = element("span", "project-source", source);
    sourceLine.title = name.title;
    title.append(name, sourceLine);

    const headerActions = element("div", "project-header-actions");
    project.hosts.forEach((host) => {
      if (!onlineHosts.has(host.name) || occupiedDefaultHosts.has(host.name)) return;
      const platformSuffix = host.platform ? ` · ${host.platform}` : "";
      const quickButton = actionButton(`+ ${host.name}${platformSuffix}`, "quick", {
        project: project.id,
        host: host.name,
      });
      quickButton.classList.remove("secondary");
      quickButton.classList.add("compact", "host-action");
      quickButton.title = `Create "${DEFAULT_WORKSPACE}" Workspace on ${host.name}`;
      headerActions.append(quickButton);
    });
    const createButton = actionButton("New…", "new", { project: project.id });
    createButton.classList.remove("secondary");
    createButton.classList.add("compact", "primary");
    createButton.title = "Create a named Workspace on a chosen Host";
    createButton.disabled = projectHosts.get(project.id).length === 0;
    headerActions.append(createButton);
    header.append(title, headerActions);
    card.append(header);

    const list = element("div", "workspace-list");
    operations.forEach((operation) => {
      list.append(
        renderOperation(operation, operation.resource, {
          project: operation.project,
          workspace: operation.resource,
          host: operation.host,
        }),
      );
    });
    workspaces.forEach((workspace) => list.append(renderWorkspace(workspace)));
    if (!operations.length && !workspaces.length) {
      const empty = element("div", "empty");
      const loading = project.hosts.some((host) => loadingHosts.has(host.name));
      const incomplete = project.hosts.some((host) => !onlineHosts.has(host.name));
      empty.append(element("strong", "", loading
        ? "Loading Workspaces…" : incomplete ? "Inventory incomplete" : "No Workspaces"));
      empty.append(element("span", "muted", incomplete
        ? "Waiting for Host inventory; check Host status above." : "Pick a Host above to create one."));
      list.append(empty);
    }
    card.append(list);
    return card;
  });
  projectsElement.replaceChildren(...cards);
}

function renderServices(dashboard) {
  const services = dashboard.services;
  const hosts = new Map(dashboard.hosts.map((host) => [host.id, host]));
  const running = services.reduce(
    (total, service) =>
      total + service.hosts.filter((host) => host.container?.status === "running").length,
    0,
  );
  const placements = services.reduce((total, service) => total + service.hosts.length, 0);
  servicesSummaryElement.textContent = placements ? `${running}/${placements} running` : "";

  const cards = services.map((service) => {
    const card = element("article", "project-card");
    const header = element("div", "project-header");
    const title = element("div", "project-title");
    title.append(element("h3", "", service.id));
    header.append(title);
    card.append(header);

    const list = element("div", "workspace-list");
    if (service.hosts.length) {
      service.hosts.forEach((host) => {
        const operation = dashboard.operations.find(
          (item) =>
            item.kind === "service" && item.resource === service.id && item.host === host.host,
        );
        list.append(
          operation
            ? renderOperation(operation, host.host, { service: service.id, host: host.host })
            : renderServiceHost(service, host, hosts.get(host.host)),
        );
      });
    } else {
      const empty = element("div", "empty");
      empty.append(element("strong", "", "No Hosts"));
      list.append(empty);
    }
    card.append(list);
    return card;
  });
  servicesElement.replaceChildren(...cards);
}

function renderServiceHost(service, host, hostStatus) {
  const actual = host.container;
  const status = hostStatus.status !== "online" ? hostStatus.status : actual?.status ?? "missing";
  const state = classifyStatus(status);
  const row = element("div", "workspace");
  const info = element("div", "workspace-info");
  info.append(element("span", `workspace-status-dot ${state}`));
  info.append(element("span", "workspace-title", host.host));
  info.append(element("span", `status-badge ${state}`, status));
  if (actual !== null) {
    const image = element("span", "workspace-image", actual.image);
    image.title = actual.image;
    info.append(image);
  }
  if (hostStatus.error) info.append(element("span", "host-error", hostStatus.error));
  row.append(info);

  const target = { service: service.id, host: host.host };
  const actions = element("div", "workspace-actions");
  const applyButton = actionButton(actual === null ? "Apply" : "Reapply", "apply", target);
  applyButton.title = host.desired_image;
  applyButton.classList.remove("secondary");
  applyButton.classList.add("primary");
  actions.append(applyButton);
  appendTunnelActions(actions, host.tunnels);
  if (actual !== null) appendPortBindings(info, actual.published_ports, host.host);
  if (actual !== null) {
    actions.append(actionButton("Logs", "logs", target));
    actions.append(actionButton("Remove", "remove", target));
  }
  const purgeButton = actionButton("Purge", "purge", target);
  purgeButton.classList.add("danger");
  actions.append(purgeButton);
  row.append(actions);
  return row;
}

function renderOperation(operation, title, dismissTarget) {
  const row = element("div", `operation ${operation.status}`);
  const heading = element("div", "operation-heading");
  heading.append(element("div", "workspace-title", title));
  const actions = element("div", "operation-heading-actions");
  actions.append(element("span", `status-badge ${operation.status}`, operation.status));
  if (operation.status === "failed") {
    const dismissButton = actionButton("×", "dismiss-operation", dismissTarget);
    dismissButton.classList.add("icon", "operation-dismiss");
    dismissButton.setAttribute("aria-label", "Dismiss failed operation");
    actions.append(dismissButton);
  }
  heading.append(actions);
  row.append(heading);
  row.append(element("div", "workspace-subtitle", operation.stage));
  if (operation.error) row.append(element("p", "host-error", operation.error));
  return row;
}

function appendPortBindings(info, ports, host) {
  for (const port of ports) {
    const address = port.host_ip.includes(":") ? `[${port.host_ip}]` : port.host_ip;
    const binding = element(
      "span", "badge", `${address}:${port.published} → ${port.target}/${port.protocol}`,
    );
    binding.title = port.protocol === "udp"
      ? "UDP publication: OpenSSH cannot forward UDP"
      : `Host ${host} port mapping`;
    info.append(binding);
  }
}

function appendTunnelActions(actions, tunnels) {
  for (const tunnel of tunnels) {
    if (tunnel.local_port !== null) {
      const address = `127.0.0.1:${tunnel.local_port}`;
      const portLink = link(String(tunnel.target), `http://${address}/`);
      portLink.target = "_blank";
      portLink.rel = "noopener noreferrer";
      portLink.title = tunnel.published === null
        ? `Workspace SSH tunnel: ${address} → ${tunnel.target}/tcp (not published)`
        : `Host SSH tunnel: ${address} → ${tunnel.host_ip}:${tunnel.published} → ${tunnel.target}/tcp`;
      actions.append(portLink);
    } else {
      const button = element("button", "secondary", String(tunnel.target));
      button.type = "button";
      button.disabled = true;
      button.title = `SSH tunnel failed: ${tunnel.error}`;
      actions.append(button);
    }
  }
}

function renderWorkspace(workspace) {
  const row = element("div", "workspace");
  const info = element("div", "workspace-info");
  info.append(element("span", `workspace-status-dot ${classifyStatus(workspace.status)}`));
  info.append(element("span", "workspace-title", workspace.workspace));
  if (workspace.encrypted) info.append(encryptedWorkspaceIcon());
  info.append(
    element("span", `status-badge ${workspace.status}`, workspace.status),
  );
  info.append(element("span", "badge badge-host", workspace.host));
  if (workspace.platform !== "native") {
    info.append(element("span", "badge badge-platform", workspace.platform));
  }
  if (workspace.image_update.outdated) {
    info.append(imageUpdateIndicator(workspace));
  }
  const image = element("span", "workspace-image", workspace.image);
  image.title = workspace.image;
  info.append(image);
  appendPortBindings(info, workspace.published_ports, workspace.host);
  row.append(info);

  const target = {
    project: workspace.project,
    workspace: workspace.workspace,
    host: workspace.host,
  };
  const actions = element("div", "workspace-actions");
  const traeLink = link("Open in Trae", workspace.trae_url);
  traeLink.classList.add("editor-action");
  actions.append(traeLink);
  actions.append(link("Trae CN", workspace.trae_cn_url));
  actions.append(link("VSCode", workspace.vscode_url));
  const t3Button = actionButton("T3 Code", "open-t3", target);
  t3Button.disabled = !workspace.tunnels.some(
    (tunnel) => tunnel.target === 8040 && tunnel.local_port !== null,
  );
  t3Button.title = "Pair this Workspace with the T3 Code app";
  actions.append(t3Button);
  const paseoButton = actionButton("Paseo", "open-paseo", target);
  paseoButton.disabled = !workspace.tunnels.some(
    (tunnel) => tunnel.target === 8030 && tunnel.local_port !== null,
  );
  paseoButton.title = "Copy this Workspace's SSH-tunneled connection URI for Paseo";
  actions.append(paseoButton);
  const sshButton = actionButton("SSH", "copy-ssh", target);
  sshButton.classList.add("ssh-command");
  sshButton.dataset.command = workspace.ssh_command;
  sshButton.title = `Copy ${workspace.ssh_command}`;
  actions.append(sshButton);
  appendTunnelActions(actions, workspace.tunnels);
  actions.append(actionButton("Logs", "logs", target));
  const rebuildButton = actionButton("Rebuild", "rebuild", target);
  rebuildButton.title = "Pull the image and rebuild this Workspace container";
  actions.append(rebuildButton);
  actions.append(actionButton("Delete", "delete", target));
  const purgeButton = actionButton("Purge", "purge", target);
  purgeButton.classList.add("danger");
  actions.append(purgeButton);
  row.append(actions);
  return row;
}

async function openT3Code(button, project, host, workspace) {
  button.disabled = true;
  try {
    const { address, port, credential } = await api(
      `${workspacePath(project, host, workspace)}/t3code/pair`, { method: "POST" },
    );
    const authority = address.includes(":") ? `[${address}]` : address;
    const pairingUrl = new URL(`http://${authority}:${port}/pair`);
    pairingUrl.hash = new URLSearchParams({ token: credential }).toString();
    const url = `t3code://pair?${new URLSearchParams({ pairingUrl: pairingUrl.href })}`;
    // Keep a user-clickable link when the browser blocks automatic app activation.
    const dialog = element("dialog");
    dialog.setAttribute("aria-label", "T3 Code Pairing");
    const body = element("div", "dialog-body");
    const copy = element("button", "secondary pairing-code");
    copy.type = "button";
    copy.setAttribute("aria-label", "Copy pairing code");
    copy.append(element("code", "", credential));
    const copyStatus = element("p", "muted", "Click the pairing code to copy it.");
    copyStatus.setAttribute("role", "status");
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(credential);
        copyStatus.textContent = "Pairing code copied.";
      } catch {
        copyStatus.textContent = "Could not copy the pairing code. Use Open T3 Code instead.";
      }
    });
    const actions = element("div", "dialog-actions");
    const close = element("button", "secondary", "Close");
    close.addEventListener("click", () => dialog.close());
    actions.append(link("Open T3 Code", url), close);
    body.append(
      element("h2", "", "T3 Code Pairing"),
      element("p", "muted", "Opening T3 Code. This pairing code is valid for five minutes."),
      copy, copyStatus, actions,
    );
    dialog.append(body);
    dialog.addEventListener("close", () => dialog.remove(), { once: true });
    document.body.append(dialog);
    dialog.showModal();
    window.location.assign(url);
  } catch (error) {
    notify(error.message);
  } finally {
    button.disabled = false;
  }
}

async function openPaseoConnection(button, project, host, workspace) {
  button.disabled = true;
  try {
    const { address, port, password } = await api(
      `${workspacePath(project, host, workspace)}/paseo/connection`, { method: "POST" },
    );
    const authority = address.includes(":") ? `[${address}]` : address;
    const uri = new URL(`tcp://${authority}:${port}`);
    uri.searchParams.set("password", password);

    const dialog = element("dialog");
    dialog.setAttribute("aria-label", "Paseo Direct Connection");
    const body = element("div", "dialog-body");
    body.append(element("h2", "", "Paseo Direct Connection"));
    body.append(element("p", "muted", `Local SSH tunnel: ${authority}:${port}. Keep the Codespace control plane running.`));
    body.append(element("p", "muted", "In Paseo, add a Direct Connection, expand Advanced, and paste this URI. Relay remains disabled."));
    const label = element("label", "", "Connection URI (contains the daemon password)");
    const input = element("input");
    input.type = "password";
    input.readOnly = true;
    input.autocomplete = "off";
    input.spellcheck = false;
    input.value = uri.href;
    label.append(input);
    body.append(label);
    body.append(element("p", "muted", "This is a reusable password, not a temporary pairing code. Treat the URI as a secret."));

    const actions = element("div", "dialog-actions");
    const copy = element("button", "secondary", "Copy URI");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try {
        if (!navigator.clipboard) throw new Error("Clipboard API is unavailable; show and copy the URI manually.");
        await navigator.clipboard.writeText(input.value);
        copy.textContent = "Copied";
      } catch (error) {
        notify(`Copy failed: ${error.message}`);
      }
    });
    const show = element("button", "secondary", "Show URI");
    show.type = "button";
    show.addEventListener("click", () => {
      input.type = input.type === "password" ? "text" : "password";
      show.textContent = input.type === "password" ? "Show URI" : "Hide URI";
    });
    const close = element("button", "secondary", "Close");
    close.type = "button";
    close.addEventListener("click", () => dialog.close());
    actions.append(copy, show, close);
    body.append(actions);
    dialog.append(body);
    dialog.addEventListener("close", () => {
      input.value = "";
      dialog.remove();
    }, { once: true });
    document.body.append(dialog);
    dialog.showModal();
  } catch (error) {
    notify(error.message);
  } finally {
    button.disabled = false;
  }
}

function imageUpdateIndicator(workspace) {
  const update = workspace.image_update;
  const button = actionButton("", "image-details", {
    title: `${workspace.host}/${workspace.project}/${workspace.workspace}`,
    image: update.image,
    currentImageId: update.current_image_id,
    latestImageId: update.latest_image_id,
    checkedAt: update.checked_at,
  });
  button.classList.add("image-update-indicator");
  button.setAttribute("aria-label", "Workspace image update available");
  button.title = "Workspace image update available";
  return button;
}

function openImageDetails(details) {
  document.querySelector("#image-title").textContent = details.title;
  document.querySelector("#image-name").textContent = details.image;
  document.querySelector("#image-current-id").textContent = details.currentImageId;
  document.querySelector("#image-latest-id").textContent = details.latestImageId;
  document.querySelector("#image-checked-at").textContent = new Date(
    details.checkedAt,
  ).toLocaleString();
  imageDialog.showModal();
}

function encryptedWorkspaceIcon() {
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  icon.classList.add("workspace-encryption-icon");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("role", "img");
  icon.setAttribute("aria-label", "Encrypted Workspace");

  const title = document.createElementNS(namespace, "title");
  title.textContent = "Encrypted Workspace";
  const body = document.createElementNS(namespace, "rect");
  body.setAttribute("width", "18");
  body.setAttribute("height", "12");
  body.setAttribute("x", "3");
  body.setAttribute("y", "10");
  body.setAttribute("rx", "2");
  const shackle = document.createElementNS(namespace, "path");
  shackle.setAttribute("d", "M7 10V7a5 5 0 0 1 10 0v3");
  const keyhole = document.createElementNS(namespace, "circle");
  keyhole.setAttribute("cx", "12");
  keyhole.setAttribute("cy", "16");
  keyhole.setAttribute("r", "1");
  icon.append(title, body, shackle, keyhole);
  return icon;
}

function openWorkspaceDialog(project) {
  document.querySelector("#workspace-project").value = project;
  document.querySelector("#workspace-title").textContent = `New ${project} Workspace`;
  const hostSelect = document.querySelector("#workspace-host");
  const hosts = projectHosts.get(project);
  hostSelect.replaceChildren(
    ...hosts.map((host) => {
      const label = host.platform ? `${host.name} · ${host.platform}` : host.name;
      const option = element("option", "", label);
      option.value = host.name;
      return option;
    }),
  );
  document.querySelector("#workspace-name").value = "";
  workspaceDialog.showModal();
  document.querySelector("#workspace-name").focus();
}

async function createWorkspace(event) {
  event.preventDefault();
  const project = document.querySelector("#workspace-project").value;
  const host = document.querySelector("#workspace-host").value;
  const workspace = document.querySelector("#workspace-name").value;
  if (await submitWorkspace(project, host, workspace)) workspaceDialog.close();
}

async function submitWorkspace(project, host, workspace) {
  try {
    await api(`/api/projects/${encodeURIComponent(project)}/workspaces`, {
      method: "POST",
      body: JSON.stringify({ host, workspace }),
    });
    notify(`Queued ${project}/${workspace} on ${host}`);
    await refresh(false);
    return true;
  } catch (error) {
    notify(error.message);
    return false;
  }
}

async function rebuildWorkspace(button, project, host, workspace) {
  button.disabled = true;
  try {
    await api(`${workspacePath(project, host, workspace)}/rebuild`, {
      method: "POST",
    });
    notify(`Queued rebuild for ${project}/${workspace} on ${host}`);
    await refresh(false);
  } catch (error) {
    button.disabled = false;
    notify(error.message);
  }
}

async function dismissWorkspaceOperation(button, project, host, workspace) {
  button.disabled = true;
  try {
    await api(
      `/api/projects/${encodeURIComponent(project)}/hosts/${encodeURIComponent(host)}/operations/${encodeURIComponent(workspace)}`,
      { method: "DELETE" },
    );
    await refresh(false);
  } catch (error) {
    button.disabled = false;
    notify(error.message);
  }
}

async function applyService(button, service, host) {
  button.disabled = true;
  try {
    await api(
      `/api/services/${encodeURIComponent(service)}/hosts/${encodeURIComponent(host)}/apply`,
      { method: "POST" },
    );
    notify(`Queued ${service} on ${host}`);
    await refresh(false);
  } catch (error) {
    button.disabled = false;
    notify(error.message);
  }
}

async function removeService(service, host, purge) {
  const scope = purge ? "container and managed data" : "container";
  if (!window.confirm(`Remove ${service} ${scope} on ${host}?`)) return;
  try {
    await api(
      `/api/services/${encodeURIComponent(service)}/hosts/${encodeURIComponent(host)}?purge=${purge}`,
      { method: "DELETE" },
    );
    notify(`Removed ${service} on ${host}`);
    await refresh(false);
  } catch (error) {
    notify(error.message);
  }
}

async function dismissServiceOperation(button, service, host) {
  button.disabled = true;
  try {
    await api(
      `/api/services/${encodeURIComponent(service)}/hosts/${encodeURIComponent(host)}/operation`,
      { method: "DELETE" },
    );
    await refresh(false);
  } catch (error) {
    button.disabled = false;
    notify(error.message);
  }
}

async function deleteWorkspace(project, host, workspace, purge) {
  const request = { project, host, workspace, purge };
  pendingDelete = request;
  const scope = purge ? "container and Workspace data" : "container";
  document.querySelector("#delete-eyebrow").textContent = `Delete ${scope}`;
  document.querySelector("#delete-title").textContent = `${host}/${project}/${workspace}`;
  deleteStatusElement.className = "muted";
  deleteStatusElement.textContent = "Checking repository state…";
  deleteDetailElement.hidden = true;
  deleteDetailElement.textContent = "";
  deleteConfirmButton.disabled = true;
  deleteDialog.showModal();

  try {
    const state = await api(`${workspacePath(project, host, workspace)}/deletion-check`);
    if (!deleteDialog.open || pendingDelete !== request) return;
    const reasons = [];
    if (state.unpushed) reasons.push("unpushed commits");
    if (state.uncommitted) reasons.push("uncommitted changes");
    if (reasons.length) {
      deleteStatusElement.className = "delete-warning";
      deleteStatusElement.textContent = `This repository has ${reasons.join(" and ")}.`;
      deleteDetailElement.textContent = state.detail.join("\n");
      deleteDetailElement.hidden = false;
    } else {
      deleteStatusElement.textContent = "No unpushed or uncommitted work detected.";
    }
    deleteConfirmButton.disabled = false;
  } catch (error) {
    if (!deleteDialog.open || pendingDelete !== request) return;
    deleteStatusElement.className = "delete-warning";
    deleteStatusElement.textContent = `Could not inspect repository state: ${error.message}. Deleting may lose work.`;
    deleteConfirmButton.disabled = false;
  }
}

async function confirmDelete() {
  if (pendingDelete === null) return;
  const { project, host, workspace, purge } = pendingDelete;
  deleteConfirmButton.disabled = true;
  try {
    await api(`${workspacePath(project, host, workspace)}?purge=${purge}`, { method: "DELETE" });
    deleteDialog.close();
    notify(`Deleted ${project}/${workspace} on ${host}`);
    await refresh(false);
  } catch (error) {
    deleteStatusElement.className = "delete-warning";
    deleteStatusElement.textContent = error.message;
    deleteConfirmButton.disabled = false;
  }
}

function workspacePath(project, host, workspace) {
  return `/api/projects/${encodeURIComponent(project)}/hosts/${encodeURIComponent(host)}/workspaces/${encodeURIComponent(workspace)}`;
}

function openWorkspaceLogsDialog(project, host, workspace) {
  showLogsDialog(
    `${host}/${project}/${workspace}`,
    `/api/projects/${encodeURIComponent(project)}/hosts/${encodeURIComponent(host)}/workspaces/${encodeURIComponent(workspace)}/logs`,
  );
}

function openServiceLogsDialog(service, host) {
  showLogsDialog(
    `${host}/${service}`,
    `/api/services/${encodeURIComponent(service)}/hosts/${encodeURIComponent(host)}/logs`,
  );
}

function showLogsDialog(title, path) {
  pendingLogs = { path };
  document.querySelector("#logs-title").textContent = title;
  logsDialog.showModal();
  loadLogs();
}

async function loadLogs() {
  if (pendingLogs === null) return;
  const request = pendingLogs;
  logsStatusElement.className = "muted";
  logsStatusElement.textContent = "Loading logs…";
  logsStatusElement.hidden = false;
  logsOutputElement.hidden = true;
  try {
    const result = await api(request.path);
    if (pendingLogs !== request || !logsDialog.open) return;
    const logs = result.logs;
    if (logs.trim()) {
      logsStatusElement.hidden = true;
      logsOutputElement.textContent = logs;
      logsOutputElement.hidden = false;
      logsOutputElement.scrollTop = logsOutputElement.scrollHeight;
    } else {
      logsStatusElement.textContent = "No logs available.";
    }
  } catch (error) {
    if (pendingLogs !== request || !logsDialog.open) return;
    logsStatusElement.className = "delete-warning";
    logsStatusElement.textContent = error.message;
  }
}

function hasActiveSelection() {
  const selection = window.getSelection();
  return Boolean(selection && !selection.isCollapsed && selection.toString().trim());
}

async function copySshCommand(button, command) {
  if (!navigator.clipboard) {
    notify("Clipboard API is unavailable.");
    return;
  }
  try {
    await navigator.clipboard.writeText(command);
    button.classList.add("copied");
    button.textContent = "Copied";
    window.setTimeout(() => {
      if (!button.isConnected) return;
      button.classList.remove("copied");
      button.textContent = "SSH";
    }, 2000);
  } catch (error) {
    notify(`Copy failed: ${error.message}`);
  }
}

function element(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function actionButton(label, action, dataset = {}) {
  const button = element("button", "secondary", label);
  button.type = "button";
  Object.assign(button.dataset, { action, ...dataset });
  return button;
}

function link(label, href) {
  const anchor = element("a", "button-link secondary", label);
  anchor.href = href;
  return anchor;
}

let toastTimer;
function notify(message) {
  toastElement.textContent = message;
  toastElement.classList.add("visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toastElement.classList.remove("visible"), 3500);
}

refresh(false);
