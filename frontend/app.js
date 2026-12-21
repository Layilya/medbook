// MedBook — веб-интерфейс (frontend-микросервис).
// Обращается к API через тот же адрес (gateway), поэтому CORS не нужен.
"use strict";

const state = {
  token: null,
  user: null,          // {id, role, email} из JWT
  specialtyId: null,
  doctor: null,
  slot: null,
  idemKey: null,       // ключ идемпотентности для текущей попытки записи
  doctors: [],
};

// ---------- утилиты ----------
const $ = (sel) => document.querySelector(sel);
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null) node.setAttribute(k, v);
  }
  for (const c of children) node.append(c instanceof Node ? c : document.createTextNode(String(c ?? "")));
  return node;
}
function uuid() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return "k-" + Date.now() + "-" + Math.random().toString(16).slice(2);
}
function storage(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value);
  } catch (e) { return null; }
}
function toast(text, kind = "") {
  const t = $("#toast");
  t.textContent = text;
  t.className = "toast " + kind;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 4000);
}
const fmtTime = (iso) => iso.slice(11, 16);
const fmtDate = (iso) => `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}`;
function isoDate(d) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
function years(n) {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return n + " год";
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return n + " года";
  return n + " лет";
}
function tomorrow() { const d = new Date(); d.setDate(d.getDate() + 1); return isoDate(d); }

// ---------- API ----------
async function api(method, path, body, extraHeaders = {}) {
  const headers = { "Content-Type": "application/json", ...extraHeaders };
  if (state.token) headers["Authorization"] = "Bearer " + state.token;
  const resp = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  let data = null;
  try { data = await resp.json(); } catch (e) { /* пустой ответ */ }
  const parts = [`${method} ${path.split("?")[0]} → ${resp.status}`];
  const cache = resp.headers.get("X-Cache");
  if (cache) parts.push("X-Cache: " + cache);
  if (resp.headers.get("Idempotent-Replayed")) parts.push("Idempotent-Replayed: true");
  parts.push("X-Request-ID: " + (resp.headers.get("X-Request-ID") || "—"));
  $("#last-request").textContent = parts.join("  ·  ");
  if (resp.status === 401 && state.token && !path.startsWith("/auth/")) {
    logout();
    toast("Сессия истекла, войдите снова", "err");
  }
  if (!resp.ok) {
    const detail = data && data.detail ? (Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail) : "Ошибка " + resp.status;
    const err = new Error(detail);
    err.status = resp.status;
    throw err;
  }
  return data;
}

// ---------- аутентификация ----------
function decodeJwt(token) {
  try {
    const payload = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const json = decodeURIComponent(atob(payload).split("").map((c) => "%" + c.charCodeAt(0).toString(16).padStart(2, "0")).join(""));
    return JSON.parse(json);
  } catch (e) { return null; }
}
function setToken(token) {
  const claims = token ? decodeJwt(token) : null;
  if (!claims || claims.exp * 1000 < Date.now()) { state.token = null; state.user = null; storage("medbook_token", null); }
  else { state.token = token; state.user = { id: +claims.sub, role: claims.role, email: claims.email }; storage("medbook_token", token); }
  renderAccount();
}
function logout() { setToken(null); show("doctors"); }

function renderAccount() {
  const box = $("#account");
  box.replaceChildren();
  if (state.user) {
    box.append(el("span", {}, state.user.email), el("span", { class: "role" }, state.user.role === "admin" ? "администратор" : "пациент"),
      el("button", { class: "ghost small", onclick: logout }, "Выйти"));
  } else {
    box.append(el("button", { class: "ghost small", onclick: () => show("auth") }, "Войти"));
  }
  $("#tab-admin").hidden = !(state.user && state.user.role === "admin");
}

function authTab(which) {
  $("#auth-tab-login").classList.toggle("active", which === "login");
  $("#auth-tab-register").classList.toggle("active", which === "register");
  $("#form-login").hidden = which !== "login";
  $("#form-register").hidden = which !== "register";
}
$("#auth-tab-login").onclick = () => authTab("login");
$("#auth-tab-register").onclick = () => authTab("register");

$("#form-login").onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    const res = await api("POST", "/auth/login", { email: f.get("email"), password: f.get("password") });
    setToken(res.access_token);
    toast("Вы вошли", "ok");
    show(state.user.role === "admin" ? "admin" : "doctors");
  } catch (err) { toast(err.message, "err"); }
};
$("#form-register").onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const body = { email: f.get("email"), password: f.get("password"), full_name: f.get("full_name") };
  if (f.get("phone")) body.phone = f.get("phone");
  try {
    await api("POST", "/auth/register", body);
    const res = await api("POST", "/auth/login", { email: body.email, password: body.password });
    setToken(res.access_token);
    toast("Аккаунт создан", "ok");
    show("doctors");
  } catch (err) { toast(err.message, "err"); }
};

// ---------- навигация ----------
const VIEWS = ["auth", "doctors", "mine", "notifications", "admin"];
function show(view) {
  if (["mine", "notifications", "admin"].includes(view) && !state.user) { view = "auth"; toast("Сначала войдите"); }
  for (const v of VIEWS) $("#view-" + v).hidden = v !== view;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  if (view === "doctors") loadDoctors();
  if (view === "mine") loadMine();
  if (view === "notifications") loadNotifications();
  if (view === "admin") loadAdmin();
}
document.querySelectorAll("#tabs button").forEach((b) => (b.onclick = () => show(b.dataset.view)));

// ---------- каталог ----------
async function loadSpecialties() {
  const box = $("#specialties");
  try {
    const list = await api("GET", "/catalog/specialties");
    box.replaceChildren(el("button", { class: state.specialtyId ? "" : "active", onclick: () => { state.specialtyId = null; loadSpecialties(); loadDoctors(); } }, "Все"));
    for (const s of list) {
      box.append(el("button", { class: state.specialtyId === s.id ? "active" : "", onclick: () => { state.specialtyId = s.id; loadSpecialties(); loadDoctors(); } }, s.name));
    }
  } catch (err) { toast(err.message, "err"); }
}
async function loadDoctors() {
  const box = $("#doctors");
  try {
    const q = state.specialtyId ? "?specialty_id=" + state.specialtyId : "";
    const list = await api("GET", "/catalog/doctors" + q);
    state.doctors = list;
    box.replaceChildren();
    if (!list.length) box.append(el("div", { class: "empty" }, "Врачей не найдено"));
    for (const d of list) {
      box.append(el("div", { class: "card" },
        el("div", { class: "spec" }, d.specialty),
        el("h2", {}, d.full_name),
        el("div", { class: "muted" }, d.clinic),
        el("div", { class: "muted" }, "Стаж: " + years(d.experience_years)),
        el("button", { class: "primary", onclick: () => openBooking(d) }, "Выбрать время")));
    }
  } catch (err) { toast(err.message, "err"); }
}

// ---------- запись ----------
function openBooking(doctor) {
  state.doctor = doctor;
  state.slot = null;
  $("#booking").hidden = false;
  $("#booking-doctor").textContent = doctor.full_name + " · " + doctor.specialty;
  $("#booking-clinic").textContent = doctor.clinic + ", " + doctor.clinic_address;
  if (!$("#booking-date").value) $("#booking-date").value = tomorrow();
  $("#booking-date").min = isoDate(new Date());
  loadSlots();
  $("#booking").scrollIntoView({ behavior: "smooth" });
}
$("#booking-close").onclick = () => { $("#booking").hidden = true; };
$("#booking-date").onchange = () => loadSlots();

async function loadSlots() {
  const box = $("#slots");
  $("#confirm").hidden = true;
  state.slot = null;
  box.replaceChildren(el("span", { class: "muted" }, "Загрузка…"));
  try {
    const list = await api("GET", `/appointments/slots?doctor_id=${state.doctor.id}&date=${$("#booking-date").value}`);
    box.replaceChildren();
    if (!list.length) box.append(el("div", { class: "empty" }, "Нет свободного времени на эту дату. Расписание создаёт администратор."));
    for (const s of list) {
      const b = el("button", { onclick: () => selectSlot(s, b) }, fmtTime(s.starts_at));
      box.append(b);
    }
  } catch (err) { box.replaceChildren(); toast(err.message, "err"); }
}
function selectSlot(slot, btn) {
  document.querySelectorAll("#slots button").forEach((b) => b.classList.remove("selected"));
  btn.classList.add("selected");
  state.slot = slot;
  state.idemKey = uuid();   // новый ключ для новой попытки; повторное нажатие отправит тот же ключ
  $("#confirm").hidden = false;
  $("#confirm-time").textContent = fmtDate(slot.starts_at) + " в " + fmtTime(slot.starts_at);
}
$("#confirm-btn").onclick = async () => {
  if (!state.user) { show("auth"); toast("Войдите, чтобы записаться"); return; }
  if (!state.slot) return;
  try {
    const appt = await api("POST", "/appointments",
      { slot_id: state.slot.id, comment: $("#confirm-comment").value || null },
      { "Idempotency-Key": state.idemKey });
    toast(`Вы записаны: ${fmtDate(appt.starts_at)} в ${fmtTime(appt.starts_at)}. Номер записи ${appt.id}`, "ok");
    $("#confirm-comment").value = "";
    loadSlots();
  } catch (err) {
    toast(err.message, "err");
    if (err.status === 409) loadSlots();
  }
};

// ---------- мои записи ----------
async function loadMine() {
  const box = $("#mine");
  try {
    const list = await api("GET", "/appointments/me");
    box.replaceChildren();
    if (!list.length) box.append(el("div", { class: "empty" }, "Записей пока нет"));
    for (const a of list) {
      const right = el("div", {}, el("span", { class: "badge " + a.status }, a.status === "active" ? "активна" : "отменена"));
      if (a.status === "active") right.append(" ", el("button", { class: "danger", onclick: () => cancel(a.id) }, "Отменить"));
      box.append(el("div", { class: "item" },
        el("div", {},
          el("b", {}, `${fmtDate(a.starts_at)} в ${fmtTime(a.starts_at)} — ${a.doctor_name}`),
          el("div", { class: "meta" }, `${a.clinic || ""} · запись №${a.id}${a.comment ? " · " + a.comment : ""}`)),
        right));
    }
  } catch (err) { toast(err.message, "err"); }
}
async function cancel(id) {
  try {
    await api("POST", `/appointments/${id}/cancel`);
    toast("Запись отменена, слот снова свободен", "ok");
    loadMine();
  } catch (err) { toast(err.message, "err"); }
}
$("#mine-refresh").onclick = loadMine;

// ---------- уведомления ----------
async function loadNotifications() {
  const box = $("#notifications");
  try {
    const list = await api("GET", "/notifications/me");
    box.replaceChildren();
    if (!list.length) box.append(el("div", { class: "empty" }, "Уведомлений пока нет"));
    for (const n of list) {
      box.append(el("div", { class: "item" },
        el("div", {}, el("div", {}, n.message),
          el("div", { class: "meta" }, `${n.channel} · ${n.event_type} · ${fmtDate(n.created_at)} ${fmtTime(n.created_at)} UTC`))));
    }
  } catch (err) { toast(err.message, "err"); }
}
$("#notif-refresh").onclick = loadNotifications;

// ---------- администратор ----------
async function loadAdmin() {
  try {
    const [doctors, specs, clinics] = await Promise.all([
      api("GET", "/catalog/doctors"), api("GET", "/catalog/specialties"), api("GET", "/catalog/clinics")]);
    const fill = (sel, items, label) => sel.replaceChildren(...items.map((i) => el("option", { value: i.id }, label(i))));
    fill($("#admin-doctor"), doctors, (d) => `${d.full_name} (${d.specialty})`);
    fill($("#admin-specialty"), specs, (s) => s.name);
    fill($("#admin-clinic"), clinics, (c) => c.name);
    if (!$("#admin-date").value) $("#admin-date").value = tomorrow();
    loadUsers();
  } catch (err) { toast(err.message, "err"); }
}
$("#form-slots").onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    const res = await api("POST", "/appointments/slots", {
      doctor_id: +f.get("doctor_id"), date: f.get("date"),
      start_time: f.get("start_time"), end_time: f.get("end_time"), duration_min: +f.get("duration_min"),
    });
    toast(`Создано слотов: ${res.created} из ${res.requested}`, "ok");
    loadAdminSlots();
  } catch (err) { toast(err.message, "err"); }
};
$("#form-doctor").onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    const d = await api("POST", "/catalog/doctors", {
      full_name: f.get("full_name"), specialty_id: +f.get("specialty_id"),
      clinic_id: +f.get("clinic_id"), experience_years: +f.get("experience_years"),
    });
    toast("Врач добавлен: " + d.full_name, "ok");
    e.target.reset();
    loadAdmin();
  } catch (err) { toast(err.message, "err"); }
};
async function loadAdminSlots() {
  const box = $("#admin-slots");
  const doctorId = $("#admin-doctor").value, date = $("#admin-date").value;
  if (!doctorId || !date) return;
  try {
    const list = await api("GET", `/appointments/slots?doctor_id=${doctorId}&date=${date}`);
    box.replaceChildren();
    if (!list.length) box.append(el("div", { class: "empty" }, "Свободных слотов нет"));
    for (const s of list) {
      box.append(el("div", { class: "item" },
        el("div", {}, el("b", {}, `${fmtDate(s.starts_at)} в ${fmtTime(s.starts_at)}`), el("div", { class: "meta" }, `слот №${s.id} · ${s.doctor_name}`)),
        el("button", { class: "danger", onclick: () => deleteSlot(s.id) }, "Удалить")));
    }
  } catch (err) { toast(err.message, "err"); }
}
async function deleteSlot(id) {
  try {
    await api("DELETE", `/appointments/slots/${id}`);
    toast("Слот удалён (SQL DELETE)", "ok");
    loadAdminSlots();
  } catch (err) { toast(err.message, "err"); }
}
$("#admin-load-slots").onclick = loadAdminSlots;

async function loadUsers() {
  const box = $("#admin-users");
  try {
    const users = await api("GET", "/auth/admin/users");
    box.replaceChildren();
    for (const u of users) {
      const role = el("select", {}, el("option", {value:"patient"}, "Пациент"), el("option", {value:"admin"}, "Администратор"));
      role.value = u.role;
      role.disabled = Number(u.id) === state.user.id;
      const save = el("button", {class:"ghost", onclick: async () => {
        try {
          await api("PATCH", "/auth/admin/users/" + u.id + "/role", {role:role.value});
          toast("Роль сохранена", "ok"); loadUsers();
        } catch (e) { toast(e.message, "err"); }
      }}, "Сохранить");
      save.disabled = role.disabled;
      box.append(el("div",{class:"item"},el("div",{},el("b",{},u.full_name),el("div",{class:"meta"},u.email)),role,save));
    }
  } catch(e) { box.textContent = e.message; }
}
$("#users-refresh").onclick = loadUsers;
$("#form-user").onsubmit = async e => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  try {
    await api("POST","/auth/admin/users",data); e.target.reset(); toast("Пользователь создан","ok"); loadUsers();
  } catch(e) { toast(e.message,"err"); }
};

// ---------- hello-world ----------
$("#hello-btn").onclick = async () => {
  try {
    const res = await api("GET", "/hello");
    toast(`${res.message} (${res.service})`, "ok");
  } catch (err) { toast(err.message, "err"); }
};

// ---------- старт ----------
setToken(storage("medbook_token"));
loadSpecialties();
show("doctors");
