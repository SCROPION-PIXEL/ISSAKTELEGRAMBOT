const tg = window.Telegram?.WebApp;
const state = { initData: tg?.initData || "", groups: [], dashboard: null, category: "points" };
const labels = { points: "Rich list", chatters: "Top chatters", gamblers: "Top gamblers" };
const metrics = { points: "🪙", chatters: "messages", gamblers: "🪙" };

const $ = (selector) => document.querySelector(selector);
const number = (value) => new Intl.NumberFormat().format(value || 0);

function currencyText(element, text) {
  element.replaceChildren();
  String(text).replace(/\bpoints?\b/gi, "🪙").split("🪙").forEach((part, index) => {
    if (index) {
      const coin = document.createElement("img");
      coin.src = "/assets/ban-coin.svg";
      coin.alt = "BAN coin";
      coin.className = "currency-coin";
      element.append(coin);
    }
    element.append(document.createTextNode(part));
  });
}

function toast(message) {
  const element = $("#toast");
  currencyText(element, message);
  element.classList.add("show");
  window.clearTimeout(toast.timeout);
  toast.timeout = window.setTimeout(() => element.classList.remove("show"), 3500);
}

async function api(path, payload = {}) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ init_data: state.initData, ...payload }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || "Something went wrong. Please try again.");
  return data;
}

function initials(name) {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase() || "?";
}

function renderLeaderboard() {
  const board = $("#leaderboard");
  board.replaceChildren();
  const entries = state.dashboard?.leaderboards?.[state.category] || [];
  $("#leaderboard-title").textContent = labels[state.category];
  if (!entries.length) {
    const row = document.createElement("li");
    row.className = "empty-state";
    row.textContent = "No activity yet — be the first on the board.";
    board.append(row);
    return;
  }
  const valueKey = state.category === "chatters" ? "message_count" : state.category === "gamblers" ? "total_wagered" : "points";
  entries.forEach((entry, index) => {
    const row = document.createElement("li");
    row.className = "leader-row";
    const rank = document.createElement("span"); rank.className = "rank"; rank.textContent = index + 1;
    const avatar = document.createElement("span"); avatar.className = "avatar"; avatar.textContent = initials(entry.display_name);
    const person = document.createElement("div");
    const name = document.createElement("div"); name.className = "member-name"; name.textContent = entry.display_name + (entry.supporter ? " ★" : "");
    const handle = document.createElement("div"); handle.className = "member-handle"; handle.textContent = entry.username ? `@${entry.username}` : `ID ${entry.user_id}`;
    person.append(name, handle);
    const score = document.createElement("span"); score.className = "score"; currencyText(score, `${number(entry[valueKey])} ${metrics[state.category]}`);
    row.append(rank, avatar, person, score);
    board.append(row);
  });
}

function renderDashboard() {
  const data = state.dashboard;
  $("#group-title").textContent = data.group.title;
  currencyText($("#my-points"), `${number(data.me.points)} 🪙`);
  $("#my-messages").textContent = number(data.me.message_count);
  currencyText($("#my-wagered"), `${number(data.me.total_wagered)} 🪙`);
  currencyText($("#daily-reward"), `+${number(data.daily_reward)} 🪙`);
  $("#role-badge").textContent = data.is_admin ? "ADMIN" : "MEMBER";
  $("#admin-panel").hidden = !data.can_grant;
  $("#daily-button").hidden = !data.can_claim;
  renderLeaderboard();
}

async function loadDashboard(chatId) {
  $("#empty-state").hidden = true;
  try {
    state.dashboard = await api("/api/dashboard", { chat_id: Number(chatId) });
    renderDashboard();
  } catch (error) {
    $("#empty-state").textContent = error.message;
    $("#empty-state").hidden = false;
  }
}

async function claimDaily() {
  const button = $("#daily-button");
  button.disabled = true;
  try {
    const data = await api("/api/daily", { chat_id: state.dashboard.group.id });
    state.dashboard.me.points = data.points;
    currencyText($("#my-points"), `${number(data.points)} 🪙`);
    toast(data.claimed ? `Daily reward claimed: +${number(data.reward)} points` : "You already claimed today’s reward.");
    await loadDashboard(state.dashboard.group.id);
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
  }
}

async function transfer(event) {
  event.preventDefault();
  const recipient = Number($("#recipient-id").value);
  const amount = Number($("#transfer-amount").value);
  if (!Number.isSafeInteger(recipient) || !Number.isSafeInteger(amount) || amount < 1) {
    toast("Enter a valid member ID and a positive point amount.");
    return;
  }
  try {
    const data = await api("/api/transfer", { chat_id: state.dashboard.group.id, recipient_id: recipient, amount });
    $("#transfer-form").reset();
    toast(`${number(data.amount)} points granted to ${data.recipient}.`);
    await loadDashboard(state.dashboard.group.id);
  } catch (error) {
    toast(error.message);
  }
}

async function initialise() {
  if (tg) {
    tg.ready();
    tg.expand();
    document.documentElement.style.setProperty("--tg-button", tg.themeParams.button_color || "#24d4ee");
  }
  if (!state.initData) {
    $("#group-title").textContent = "Open inside Telegram";
    $("#empty-state").textContent = "This dashboard must be opened as a Telegram Mini App.";
    $("#empty-state").hidden = false;
    return;
  }
  try {
    const data = await api("/api/groups");
    $("#welcome-name").textContent = data.user.name;
    state.groups = data.groups;
    const select = $("#group-select");
    select.replaceChildren();
    if (!data.groups.length) {
      $("#group-title").textContent = "No groups found";
      $("#empty-state").textContent = "Open /panel in a group first, then reopen this Mini App.";
      $("#empty-state").hidden = false;
      return;
    }
    data.groups.forEach((group) => {
      const option = document.createElement("option");
      option.value = group.id; option.textContent = group.title;
      select.append(option);
    });
    select.addEventListener("change", () => loadDashboard(select.value));
    await loadDashboard(data.groups[0].id);
  } catch (error) {
    $("#group-title").textContent = "Access unavailable";
    $("#empty-state").textContent = error.message;
    $("#empty-state").hidden = false;
  }
}

document.querySelectorAll(".tab").forEach((button) => button.addEventListener("click", () => {
  document.querySelector(".tab.active")?.classList.remove("active");
  button.classList.add("active");
  state.category = button.dataset.tab;
  renderLeaderboard();
}));
$("#daily-button").addEventListener("click", claimDaily);
$("#transfer-form").addEventListener("submit", transfer);
initialise();
