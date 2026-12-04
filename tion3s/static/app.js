"use strict";

const INTAKE_LABELS = { room: "Комната", mixed: "Смешанный", outdoor: "Улица" };
const POLL_MS = 2000;

let devices = [];
const pending = new Set();
const cardCache = new Map();

const $ = (id) => document.getElementById(id);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function api(path, options) {
  const res = await fetch(path, options);
  let body = null;
  try { body = await res.json(); } catch { /* non-JSON */ }
  if (!res.ok) {
    throw new Error((body && body.error) || `HTTP ${res.status}`);
  }
  return body;
}

const post = (path, data) => api(path, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(data),
});

let toastTimer = null;
function toast(message, isError) {
  const node = $("toast");
  node.textContent = message;
  node.className = "toast" + (isError ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.add("hidden"), 4000);
}

async function refresh() {
  try {
    devices = (await api("/api/devices")).devices;
    render();
  } catch (err) {
    toast(`Нет связи с сервером: ${err.message}`, true);
  }
}

const deviceByAddress = (address) => devices.find((d) => d.address === address);

async function sendSet(address, patch) {
  pending.add(address);
  render();
  try {
    const state = await post("/api/set", { address, ...patch });
    const dev = deviceByAddress(address);
    if (dev) dev.state = state;
  } catch (err) {
    toast(`Ошибка команды: ${err.message}`, true);
  } finally {
    pending.delete(address);
    render();
  }
}

function switchButton(field) {
  const sw = el("button", "switch");
  sw.dataset.field = field;
  return sw;
}

function buildCard(dev) {
  const address = dev.address;
  const card = el("section", "card");
  card.dataset.address = address;

  const head = el("div", "card-head");
  head.appendChild(el("span", "name", dev.name));
  if (dev.demo) head.appendChild(el("span", "badge", "демо"));
  head.appendChild(el("span", "addr", address));
  head.appendChild(el("span", "spacer"));
  const remove = el("button", "icon", "✕");
  remove.title = "Отключить устройство";
  remove.addEventListener("click", async () => {
    try {
      await post("/api/disconnect", { address });
      await refresh();
    } catch (err) { toast(err.message, true); }
  });
  head.appendChild(remove);
  card.appendChild(head);

  const banner = el("div", "error-banner hidden");
  banner.dataset.field = "error";
  card.appendChild(banner);

  const waiting = el("p", "hint", "Ожидание данных от устройства…");
  waiting.dataset.field = "waiting";
  card.appendChild(waiting);

  const controls = el("div");
  controls.dataset.field = "controls";

  const powerRow = el("div", "row");
  powerRow.appendChild(el("span", "label", "Питание"));
  const powerSw = switchButton("power");
  powerSw.addEventListener("click", () => {
    const s = deviceByAddress(address)?.state;
    if (s) sendSet(address, { power: !s.power });
  });
  powerRow.appendChild(powerSw);
  powerRow.appendChild(el("span", "hint"));
  powerRow.lastChild.dataset.field = "power-hint";
  controls.appendChild(powerRow);

  const speedRow = el("div", "row");
  speedRow.appendChild(el("span", "label", "Скорость"));
  const speedSeg = el("div", "seg");
  speedSeg.dataset.field = "speed";
  for (let n = 1; n <= 6; n++) {
    const btn = el("button", "", String(n));
    btn.dataset.value = String(n);
    btn.addEventListener("click", () => sendSet(address, { speed: n }));
    speedSeg.appendChild(btn);
  }
  speedRow.appendChild(speedSeg);
  controls.appendChild(speedRow);

  const intakeRow = el("div", "row");
  intakeRow.appendChild(el("span", "label", "Забор воздуха"));
  const intakeSeg = el("div", "seg");
  intakeSeg.dataset.field = "intake";
  for (const [value, label] of Object.entries(INTAKE_LABELS)) {
    const btn = el("button", "", label);
    btn.dataset.value = value;
    btn.addEventListener("click", () => sendSet(address, { intake: value }));
    intakeSeg.appendChild(btn);
  }
  intakeRow.appendChild(intakeSeg);
  controls.appendChild(intakeRow);

  const heatRow = el("div", "row");
  heatRow.appendChild(el("span", "label", "Подогрев"));
  const heatSw = switchButton("heater");
  heatSw.addEventListener("click", () => {
    const s = deviceByAddress(address)?.state;
    if (s) sendSet(address, { heater: !s.heater_on });
  });
  heatRow.appendChild(heatSw);
  const tempCtl = el("div", "temp-ctl");
  const minus = el("button", "", "−");
  minus.dataset.field = "temp-minus";
  minus.addEventListener("click", () => {
    const s = deviceByAddress(address)?.state;
    if (s) sendSet(address, { temp: Math.max(0, s.heater_temp - 1) });
  });
  const tempValue = el("span", "value");
  tempValue.dataset.field = "temp";
  const plus = el("button", "", "+");
  plus.dataset.field = "temp-plus";
  plus.addEventListener("click", () => {
    const s = deviceByAddress(address)?.state;
    if (s) sendSet(address, { temp: Math.min(30, s.heater_temp + 1) });
  });
  tempCtl.appendChild(minus);
  tempCtl.appendChild(tempValue);
  tempCtl.appendChild(plus);
  heatRow.appendChild(tempCtl);
  controls.appendChild(heatRow);

  const soundRow = el("div", "row");
  soundRow.appendChild(el("span", "label", "Звук"));
  const soundSw = switchButton("sound");
  soundSw.addEventListener("click", () => {
    const s = deviceByAddress(address)?.state;
    if (s) sendSet(address, { sound: !s.sound });
  });
  soundRow.appendChild(soundSw);
  soundRow.appendChild(el("span", "hint"));
  soundRow.lastChild.dataset.field = "sound-hint";
  controls.appendChild(soundRow);

  const timeRow = el("div", "row");
  timeRow.appendChild(el("span", "label", "Время"));
  const timeBtn = el("button", "", "Синхронизировать с ПК");
  timeBtn.dataset.field = "sync-time";
  timeBtn.addEventListener("click", async () => {
    try {
      await post("/api/time", { address });
      toast("Время прибора обновлено");
      await refresh();
    } catch (err) { toast(err.message, true); }
  });
  timeRow.appendChild(timeBtn);
  controls.appendChild(timeRow);

  const info = el("div", "info");
  const fields = [
    ["t-in", "Вход (улица)"], ["t-out", "Выход"],
    ["filter", "Ресурс фильтра"], ["dev-time", "Время прибора"],
    ["fw", "Прошивка"], ["timer", "Расписание"],
    ["magicair", "MagicAir"], ["error-code", "Ошибка"],
  ];
  for (const [field, label] of fields) {
    const wrap = el("div");
    wrap.appendChild(el("div", "k", label));
    const v = el("div", "v");
    v.dataset.field = field;
    wrap.appendChild(v);
    if (field === "filter") {
      const bar = el("div", "filter-bar");
      const fill = el("div");
      fill.dataset.field = "filter-bar";
      bar.appendChild(fill);
      wrap.appendChild(bar);
    }
    info.appendChild(wrap);
  }
  controls.appendChild(info);
  card.appendChild(controls);
  return card;
}

function setSwitch(card, field, isOn, disabled) {
  const sw = card.querySelector(`[data-field="${field}"]`);
  sw.classList.toggle("on", isOn);
  sw.setAttribute("aria-pressed", String(isOn));
  sw.disabled = disabled;
}

function updateCard(card, dev) {
  const busy = pending.has(dev.address);
  const s = dev.state;
  const q = (field) => card.querySelector(`[data-field="${field}"]`);

  const banner = q("error");
  banner.classList.toggle("hidden", !dev.error);
  if (dev.error) banner.textContent = `Нет связи: ${dev.error}`;

  q("waiting").classList.toggle("hidden", Boolean(s));
  q("controls").classList.toggle("hidden", !s);
  if (!s) return;

  const off = !s.power;
  setSwitch(card, "power", s.power, busy);
  q("power-hint").textContent = s.power ? "вкл" : "выкл";

  for (const btn of q("speed").children) {
    btn.classList.toggle("active", Number(btn.dataset.value) === s.speed);
    btn.disabled = busy || off;
  }
  for (const btn of q("intake").children) {
    btn.classList.toggle("active", btn.dataset.value === s.intake);
    btn.disabled = busy || off;
  }

  setSwitch(card, "heater", s.heater_on, busy || off);
  q("temp").textContent = `${s.heater_temp} °C`;
  q("temp-minus").disabled = busy || off || !s.heater_on;
  q("temp-plus").disabled = busy || off || !s.heater_on;

  setSwitch(card, "sound", s.sound, busy);
  q("sound-hint").textContent = s.sound ? "вкл" : "выкл";
  q("sync-time").disabled = busy;

  q("t-in").textContent = `${s.input_temp} °C`;
  q("t-out").textContent = `${s.output_temp} °C`;
  q("filter").textContent = `${s.filter_days} дн. (${s.filter_percent}%)`;
  q("filter-bar").style.width = `${s.filter_percent}%`;
  q("dev-time").textContent =
    `${String(s.hours).padStart(2, "0")}:${String(s.minutes).padStart(2, "0")}`;
  q("fw").textContent = s.firmware_hex;
  q("timer").textContent = s.timer_active ? "активно" : "неактивно";
  q("magicair").textContent = s.magicair_connected ? "подключён" : "нет";
  const errNode = q("error-code");
  errNode.textContent = s.error || "нет";
  errNode.className = "v " + (s.error ? "bad" : "good");
}

function render() {
  // Cards are built once per device and updated in place: rebuilding nodes
  // on every poll detached elements mid-click during live QA.
  const main = $("devices");
  const seen = new Set();
  for (const dev of devices) {
    seen.add(dev.address);
    let card = cardCache.get(dev.address);
    if (!card) {
      card = buildCard(dev);
      cardCache.set(dev.address, card);
      main.appendChild(card);
    }
    updateCard(card, dev);
  }
  for (const [address, card] of cardCache) {
    if (!seen.has(address)) {
      card.remove();
      cardCache.delete(address);
    }
  }
  $("empty").classList.toggle("hidden", devices.length > 0);
}

async function doScan() {
  const status = $("scan-status");
  const list = $("scan-list");
  status.textContent = "Сканирование… (до 6 секунд)";
  list.replaceChildren();
  $("scan-rescan").disabled = true;
  try {
    const found = (await api("/api/scan?timeout=6")).devices;
    status.textContent = found.length
      ? `Найдено: ${found.length}`
      : "Устройства Tion не найдены. Переведите бризер в режим сопряжения и повторите поиск.";
    for (const d of found) {
      const li = el("li");
      const text = el("div");
      text.appendChild(el("div", "", d.name));
      text.appendChild(el("div", "meta",
        `${d.address} · RSSI ${d.rssi}` + (d.discoverable ? " · режим сопряжения" : "")));
      li.appendChild(text);
      li.appendChild(el("span", "spacer"));
      const btn = el("button", "primary", "Подключить");
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          await post("/api/connect", { address: d.address, name: d.name });
          $("scan-modal").classList.add("hidden");
          await refresh();
          toast("Устройство подключено");
        } catch (err) {
          toast(`Не удалось подключиться: ${err.message}`, true);
          btn.disabled = false;
        }
      });
      li.appendChild(btn);
      list.appendChild(li);
    }
  } catch (err) {
    status.textContent = `${err.message}. Подключите BLE-адаптер или используйте деморежим.`;
  } finally {
    $("scan-rescan").disabled = false;
  }
}

function init() {
  $("btn-scan").addEventListener("click", () => {
    $("scan-modal").classList.remove("hidden");
    doScan();
  });
  $("scan-close").addEventListener("click", () => $("scan-modal").classList.add("hidden"));
  $("scan-rescan").addEventListener("click", doScan);
  $("btn-demo").addEventListener("click", async () => {
    try {
      await post("/api/demo", {});
      await refresh();
      toast("Демо-устройство добавлено");
    } catch (err) { toast(err.message, true); }
  });
  refresh();
  setInterval(refresh, POLL_MS);
}

init();