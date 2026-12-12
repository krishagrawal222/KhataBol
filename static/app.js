"use strict";

/* ===========================================================================
   KhataBol — Capture + Confirm screens

   Two promises this file keeps:
   1. Nothing is written until the shopkeeper presses "Confirm karo".
      /api/parse only guesses; /api/entries is the single write.
   2. Credit-vs-payment is never silently decided by the parser. It is
      pre-selected from the parse, but it stays a visible control the
      shopkeeper can flip before saving.
   =========================================================================== */

const CONFIDENCE_THRESHOLD = 0.7;
const TOAST_MS = 4200;

const el = {
  capture: document.getElementById("screen-capture"),
  confirm: document.getElementById("screen-confirm"),
  sentence: document.getElementById("sentence"),
  examples: document.getElementById("examples"),
  langButtons: Array.from(document.querySelectorAll("[data-lang]")),
  micBtn: document.getElementById("mic-btn"),
  micLabel: document.getElementById("mic-label"),
  parseBtn: document.getElementById("parse-btn"),
  status: document.getElementById("status"),
  backBtn: document.getElementById("back-btn"),
  quoted: document.getElementById("quoted-text"),
  warn: document.getElementById("confidence-warn"),
  warnText: document.getElementById("warn-text"),
  name: document.getElementById("name-input"),
  amount: document.getElementById("amount-input"),
  amountWrap: document.getElementById("amount-wrap"),
  typeButtons: Array.from(document.querySelectorAll("[data-type]")),
  date: document.getElementById("date-input"),
  itemsLine: document.getElementById("items-line"),
  saveBtn: document.getElementById("save-btn"),
  confirmStatus: document.getElementById("confirm-status"),
  toast: document.getElementById("toast"),

  // navigation
  app: document.querySelector(".app"),
  tabbar: document.getElementById("tabbar"),
  tabButtons: Array.from(document.querySelectorAll("[data-screen]")),

  // dues dashboard
  dues: document.getElementById("screen-dues"),
  totalOutstanding: document.getElementById("total-outstanding"),
  totalMeta: document.getElementById("total-meta"),
  duesList: document.getElementById("dues-list"),
  duesEmpty: document.getElementById("dues-empty"),
  duesStatus: document.getElementById("dues-status"),
  duesRefresh: document.getElementById("dues-refresh"),

  // ledger
  ledger: document.getElementById("screen-ledger"),
  ledgerName: document.getElementById("ledger-name"),
  ledgerLabel: document.getElementById("ledger-label"),
  ledgerBalance: document.getElementById("ledger-balance"),
  ledgerMeta: document.getElementById("ledger-meta"),
  ledgerList: document.getElementById("ledger-list"),
  ledgerStatus: document.getElementById("ledger-status"),
  ledgerBack: document.getElementById("ledger-back"),
  ledgerRemind: document.getElementById("ledger-remind"),

  // settings
  shopName: document.getElementById("shop-name-input"),
  upiId: document.getElementById("upi-input"),
  upiHint: document.getElementById("upi-hint"),
  settingsBadge: document.getElementById("settings-badge"),
  demoNames: document.getElementById("settings-demo-note"),
  demoBadge: document.getElementById("settings-demo-badge"),
  settingsSave: document.getElementById("settings-save"),
  settingsStatus: document.getElementById("settings-status"),

  // reminder sheet
  sheet: document.getElementById("reminder-sheet"),
  sheetBackdrop: document.getElementById("sheet-backdrop"),
  reminderTitle: document.getElementById("reminder-title"),
  reminderText: document.getElementById("reminder-text"),
  reminderStatus: document.getElementById("reminder-status"),
  reminderClose: document.getElementById("reminder-close"),
  reminderLangButtons: Array.from(document.querySelectorAll("[data-remlang]")),
  copyBtn: document.getElementById("copy-btn"),
  whatsappBtn: document.getElementById("whatsapp-btn"),
  upiBtn: document.getElementById("upi-btn"),
  upiPlaceholderWarn: document.getElementById("upi-placeholder-warn"),
};

const SCREENS = {
  capture: el.capture,
  confirm: el.confirm,
  dues: el.dues,
  ledger: el.ledger,
};

const state = {
  language: "hi",       // sent to /api/parse: hi | gu | hinglish
  speechLang: "hi-IN",  // sent to the Speech API: hi-IN | gu-IN | en-IN
  parsed: null,         // last ParsedEntry from /api/parse
  rawText: "",          // the sentence the user actually typed or spoke
  type: null,           // gave_credit | got_payment | null
  busy: false,
  recognition: null,
  listening: false,

  screen: "capture",
  customers: [],            // last dashboard payload
  currentCustomer: null,    // the ledger currently open
  reminderCustomerId: null,
  reminderLang: "hinglish",
  reminder: null,
  settings: null,
};

const inr = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });

/* ---------------------------------------------------------------------------
   Small helpers
--------------------------------------------------------------------------- */
function rupees(value) {
  return "\u20B9" + inr.format(Number(value) || 0);
}

function setStatus(message, kind) {
  el.status.textContent = message || "";
  el.status.className = "status" + (kind ? ` is-${kind}` : "");
}

function setConfirmStatus(message, kind) {
  el.confirmStatus.textContent = message || "";
  el.confirmStatus.className = "status" + (kind ? ` is-${kind}` : "");
}

function showToast(message, isError) {
  el.toast.textContent = message;
  el.toast.className = "toast is-visible" + (isError ? " is-error" : "");
  window.clearTimeout(showToast._timer);
  showToast._timer = window.setTimeout(() => {
    el.toast.className = "toast";
  }, TOAST_MS);
}

function showScreen(name) {
  for (const [key, node] of Object.entries(SCREENS)) {
    node.hidden = key !== name;
  }
  state.screen = name;

  // The tab bar belongs to the two top-level screens only. Confirm and Ledger
  // each carry their own bottom control, and two competing bottoms look broken.
  const onTab = name === "capture" || name === "dues";
  el.tabbar.hidden = !onTab;
  el.app.classList.toggle("has-tabbar", onTab);
  syncTabbarSpace(); // the bar just became visible or hidden — re-measure it

  for (const button of el.tabButtons) {
    const active = button.dataset.screen === name;
    button.classList.toggle("is-active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }

  window.scrollTo(0, 0);
}

/* Keep the page content clear of the fixed bottom bar.

   The bar's height is not a fixed number: it changes with font metrics, the
   phone's safe-area inset and text-size settings. Publishing the measured
   height as --tabbar-h lets styles.css reserve exactly that much space, so the
   last card of the dues list can never end up behind the bar. */
function syncTabbarSpace() {
  const height = Math.ceil(el.tabbar.getBoundingClientRect().height);
  if (height > 0) {
    document.documentElement.style.setProperty("--tabbar-h", `${height}px`);
  }
}

function todayISO() {
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
}

/* ---------------------------------------------------------------------------
   Busy state — one spinner at a time, and the buttons stay honest
--------------------------------------------------------------------------- */
function updateValidity() {
  const hasName = el.name.value.trim().length > 0;
  const amount = Number(el.amount.value);
  const hasAmount = Number.isFinite(amount) && amount > 0;
  const hasType = Boolean(state.type);
  el.saveBtn.disabled = state.busy || !(hasName && hasAmount && hasType);
}

function setBusy(on, target) {
  state.busy = on;
  const button = target === "save" ? el.saveBtn : el.parseBtn;
  button.classList.toggle("is-busy", on);
  button.setAttribute("aria-busy", String(on));

  el.parseBtn.disabled = on;
  el.sentence.disabled = on;
  el.micBtn.disabled = on;
  updateValidity();
}

/* ---------------------------------------------------------------------------
   Language selector
--------------------------------------------------------------------------- */
function selectLanguage(button) {
  state.language = button.dataset.lang === "en" ? "hinglish" : button.dataset.lang;
  state.speechLang = button.dataset.speech;
  for (const other of el.langButtons) {
    const active = other === button;
    other.classList.toggle("is-active", active);
    other.setAttribute("aria-checked", String(active));
  }
  if (state.recognition) state.recognition.lang = state.speechLang;
}

/* ---------------------------------------------------------------------------
   Screen 1 → Screen 2
--------------------------------------------------------------------------- */
async function parseSentence() {
  if (state.busy) return;

  const text = el.sentence.value.trim();
  if (!text) {
    setStatus("Pehle sentence likho ya bolo.", "warn");
    el.sentence.focus();
    return;
  }

  setBusy(true, "parse");
  setStatus("Samajh rahe hain\u2026");

  try {
    const response = await fetch("/api/parse", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, language: state.language }),
    });
    if (!response.ok) throw new Error(`server ne ${response.status} diya`);

    const parsed = await response.json();
    state.parsed = parsed;
    state.rawText = text;
    renderConfirm(parsed);
    setStatus("");
    showScreen("confirm");
  } catch (error) {
    setStatus(`Samajh nahi paye (${error.message}). Dobara koshish karo.`, "error");
  } finally {
    setBusy(false, "parse");
  }
}

/* ---------------------------------------------------------------------------
   Screen 2 rendering
--------------------------------------------------------------------------- */
function renderConfirm(parsed) {
  el.quoted.textContent = state.rawText;
  el.name.value = parsed.customer_name || "";
  el.amount.value = parsed.amount ? String(parsed.amount) : "";
  el.date.value = parsed.entry_date || todayISO();

  const items = Array.isArray(parsed.items) ? parsed.items : [];
  if (items.length) {
    el.itemsLine.textContent =
      "Saman: " +
      items
        .map((item) => {
          const bits = [item.qty ? `${item.qty} x` : "", item.name || ""]
            .filter(Boolean)
            .join(" ");
          return item.amount ? `${bits.trim()} (${rupees(item.amount)})` : bits.trim();
        })
        .filter(Boolean)
        .join(", ");
    el.itemsLine.hidden = false;
  } else {
    el.itemsLine.hidden = true;
    el.itemsLine.textContent = "";
  }

  setType(parsed.type || null);

  // Low confidence, or a field the parser admits it could not fill.
  const unsure = Number(parsed.confidence) < CONFIDENCE_THRESHOLD;
  el.amountWrap.classList.toggle("is-uncertain", unsure);
  el.warn.hidden = !(unsure || parsed.needs_clarification);
  if (parsed.needs_clarification && !parsed.customer_name) {
    el.warnText.textContent = "Naam nahi mila — neeche bhar do.";
  } else if (parsed.needs_clarification && !parsed.amount) {
    el.warnText.textContent = "Amount nahi mila — neeche bhar do.";
  } else if (!parsed.type) {
    el.warnText.textContent = "Udhaar hai ya payment? Neeche se chuno.";
  } else {
    el.warnText.textContent =
      "Parser ko poora yakeen nahi hai — amount aur naam check kar lo.";
  }

  setConfirmStatus("");
  updateValidity();

  // Focus the first field that still needs the shopkeeper.
  if (!el.name.value) el.name.focus();
  else if (!el.amount.value) el.amount.focus();
}

function setType(type) {
  state.type = type;
  for (const button of el.typeButtons) {
    const active = button.dataset.type === type;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-checked", String(active));
  }
  updateValidity();
}

/* ---------------------------------------------------------------------------
   Screen 2 → the one write
--------------------------------------------------------------------------- */
async function saveEntry() {
  if (state.busy) return;

  const name = el.name.value.trim();
  const amount = Number(el.amount.value);

  if (!name) {
    setConfirmStatus("Customer ka naam likho.", "error");
    el.name.focus();
    return;
  }
  if (!Number.isFinite(amount) || amount <= 0) {
    setConfirmStatus("Amount 0 se bada hona chahiye.", "error");
    el.amount.focus();
    return;
  }
  if (!state.type) {
    setConfirmStatus("Udhaar diya ya paisa mila? Ek chuno.", "error");
    return;
  }

  setBusy(true, "save");
  setConfirmStatus("Save kar rahe hain\u2026");

  try {
    const response = await fetch("/api/entries", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        customer_name: name,
        type: state.type,
        amount: Math.round(amount * 100) / 100,
        items: (state.parsed && state.parsed.items) || [],
        raw_text: state.rawText,
        entry_date: el.date.value || todayISO(),
        language: (state.parsed && state.parsed.language) || state.language,
      }),
    });

    if (!response.ok) {
      const problem = await response.json().catch(() => null);
      const detail = problem && problem.detail;
      const message = Array.isArray(detail)
        ? detail.map((item) => item.msg).join(", ")
        : detail || `server ne ${response.status} diya`;
      throw new Error(message);
    }

    const saved = await response.json();
    showToast(describeBalance(saved));
    resetCapture();
    showScreen("capture");
  } catch (error) {
    setConfirmStatus(`Save nahi hua: ${error.message}`, "error");
  } finally {
    setBusy(false, "save");
  }
}

function describeBalance(saved) {
  const balance = Number(saved.balance) || 0;
  const who = saved.customer_name;
  if (balance > 0) return `${who}: ${rupees(balance)} baaki`;
  if (balance < 0) return `${who}: ${rupees(-balance)} advance jama`;
  return `${who}: hisaab barabar \u2713`;
}

function resetCapture() {
  state.parsed = null;
  state.rawText = "";
  el.sentence.value = "";
  el.name.value = "";
  el.amount.value = "";
  el.date.value = "";
  el.quoted.textContent = "";
  el.amountWrap.classList.remove("is-uncertain");
  el.warn.hidden = true;
  el.itemsLine.hidden = true;
  setConfirmStatus("");
  setStatus("");
  setType(null); // also re-disables "Confirm karo"
}

/* ---------------------------------------------------------------------------
   Voice input — Web Speech API, with the text box as the fallback
--------------------------------------------------------------------------- */
const SpeechRecognitionCtor =
  window.SpeechRecognition || window.webkitSpeechRecognition;

function initSpeech() {
  if (!SpeechRecognitionCtor) {
    el.micBtn.disabled = true;
    el.micLabel.textContent = "Awaaz support nahi";
    el.micBtn.title = "Is browser mein voice nahi chalta — likh do";
    return;
  }

  const recognition = new SpeechRecognitionCtor();
  recognition.lang = state.speechLang;
  recognition.interimResults = false;
  recognition.maxAlternatives = 1;
  recognition.continuous = false;

  recognition.onstart = () => {
    state.listening = true;
    el.micBtn.classList.add("is-listening");
    el.micLabel.textContent = "Sun rahe hain\u2026";
    setStatus("Bolo\u2026");
  };

  recognition.onend = () => {
    state.listening = false;
    el.micBtn.classList.remove("is-listening");
    el.micLabel.textContent = "Bolke bolo";
  };

  recognition.onerror = (event) => {
    const messages = {
      "not-allowed": "Mic ki permission chahiye. Browser settings se allow karo.",
      "service-not-allowed": "Mic ki permission chahiye. Browser settings se allow karo.",
      "no-speech": "Kuch suna nahi. Phir se bolo.",
      "audio-capture": "Mic nahi mila.",
      network: "Awaaz ke liye internet chahiye.",
    };
    if (event.error === "aborted") return;
    setStatus(messages[event.error] || `Awaaz mein dikkat: ${event.error}`, "error");
  };

  recognition.onresult = (event) => {
    const transcript =
      (event.results && event.results[0] && event.results[0][0].transcript) || "";
    if (!transcript.trim()) {
      setStatus("Kuch suna nahi. Phir se bolo.", "warn");
      return;
    }
    el.sentence.value = transcript.trim();
    setStatus("");
    parseSentence(); // safe: parsing never saves
  };

  state.recognition = recognition;
}

function toggleVoice() {
  if (!state.recognition || state.busy) return;

  if (state.listening) {
    state.recognition.stop();
    return;
  }

  state.recognition.lang = state.speechLang;
  try {
    state.recognition.start();
  } catch (error) {
    // start() throws if a previous session is still winding down.
    setStatus("Mic abhi busy hai — ek second baad try karo.", "warn");
  }
}

/* ---------------------------------------------------------------------------
   Wiring
--------------------------------------------------------------------------- */
el.langButtons.forEach((button) => {
  button.addEventListener("click", () => selectLanguage(button));
});

el.examples.addEventListener("click", (event) => {
  const chip = event.target.closest(".chip");
  if (!chip || state.busy) return;
  el.sentence.value = chip.dataset.text || "";
  parseSentence();
});

el.parseBtn.addEventListener("click", parseSentence);

el.sentence.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    parseSentence();
  }
});

el.micBtn.addEventListener("click", toggleVoice);

el.backBtn.addEventListener("click", () => {
  setStatus("");
  showScreen("capture");
});

el.typeButtons.forEach((button) => {
  button.addEventListener("click", () => setType(button.dataset.type));
});

el.name.addEventListener("input", updateValidity);
el.amount.addEventListener("input", () => {
  el.amountWrap.classList.remove("is-uncertain");
  updateValidity();
});

el.amount.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    saveEntry();
  }
});

el.name.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    el.amount.focus();
  }
});

el.saveBtn.addEventListener("click", saveEntry);

initSpeech();
el.date.value = todayISO();
updateValidity();

/* ===========================================================================
   DUES DASHBOARD
   =========================================================================== */

const OLD_DEBT_DAYS = 30; // past this, the age turns amber

function ageLabel(days) {
  const value = Number(days) || 0;
  if (value <= 0) return "aaj";
  return `${value} din se`;
}

function formatEntryDate(iso) {
  if (!iso) return "";
  const parsed = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

function balanceLabel(balance) {
  const value = Number(balance) || 0;
  if (value > 0) return `${rupees(value)} baaki`;
  if (value < 0) return `${rupees(-value)} advance`;
  return "barabar";
}

function setDuesStatus(message, kind) {
  el.duesStatus.textContent = message || "";
  el.duesStatus.className = "status" + (kind ? ` is-${kind}` : "");
}

async function loadDues() {
  setDuesStatus("Hisaab la rahe hain\u2026");
  try {
    const response = await fetch("/api/customers");
    if (!response.ok) throw new Error(`server ne ${response.status} diya`);
    const customers = await response.json();
    state.customers = customers;
    renderDues(customers);
    setDuesStatus("");
  } catch (error) {
    setDuesStatus(`Hisaab nahi aaya: ${error.message}`, "error");
  }
}

function renderDues(customers) {
  // The total is the sum of the cards rendered right below it, rounded the
  // same way the server rounds each balance, so the two can never disagree.
  const total = customers.reduce((sum, c) => sum + (Number(c.balance) || 0), 0);
  el.totalOutstanding.textContent = rupees(Math.round(total * 100) / 100);
  el.totalMeta.textContent = customers.length
    ? `${customers.length} customer${customers.length === 1 ? "" : "s"}`
    : "koi baaki nahi";

  el.duesList.textContent = "";
  for (const customer of customers) {
    el.duesList.appendChild(cardFor(customer));
  }
  el.duesEmpty.hidden = customers.length > 0;
}

function cardFor(customer) {
  const old = Number(customer.days_old) >= OLD_DEBT_DAYS;

  const card = document.createElement("article");
  card.className = "card" + (old ? " is-old" : "");

  const main = document.createElement("button");
  main.type = "button";
  main.className = "card__main";
  main.dataset.open = String(customer.id);
  main.setAttribute("aria-label", `${customer.name}, ${rupees(customer.balance)}, ${ageLabel(customer.days_old)}`);

  const name = document.createElement("span");
  name.className = "card__name";
  name.textContent = customer.name;

  const amount = document.createElement("span");
  amount.className = "card__amount";
  amount.textContent = rupees(customer.balance);

  const age = document.createElement("span");
  age.className = "card__age";
  age.textContent = ageLabel(customer.days_old);

  main.append(name, amount, age);

  const remind = document.createElement("button");
  remind.type = "button";
  remind.className = "card__remind";
  remind.dataset.remind = String(customer.id);
  remind.textContent = "Reminder bhejo";

  card.append(main, remind);
  return card;
}

/* ===========================================================================
   ONE CUSTOMER'S LEDGER
   =========================================================================== */

async function openLedger(customerId) {
  showScreen("ledger");
  el.ledgerName.textContent = "\u2026";
  el.ledgerLabel.textContent = "Baaki";
  el.ledgerBalance.textContent = rupees(0);
  el.ledgerMeta.textContent = "";
  el.ledgerList.textContent = "";
  el.ledgerStatus.textContent = "";
  el.ledgerStatus.className = "status";
  el.ledgerRemind.disabled = true;

  try {
    const response = await fetch(`/api/customers/${encodeURIComponent(customerId)}`);
    if (response.status === 404) throw new Error("yeh customer nahi mila");
    if (!response.ok) throw new Error(`server ne ${response.status} diya`);
    const detail = await response.json();
    state.currentCustomer = detail;
    renderLedger(detail);
  } catch (error) {
    el.ledgerStatus.className = "status is-error";
    el.ledgerStatus.textContent = `Ledger nahi khula: ${error.message}`;
  }
}

function renderLedger(detail) {
  el.ledgerName.textContent = detail.name;
  el.ledgerBalance.textContent = rupees(detail.balance);
  el.ledgerLabel.textContent = detail.balance > 0 ? "Baaki" : "Hisaab barabar";
  el.ledgerMeta.textContent = detail.balance > 0
    ? `${ageLabel(detail.days_old)} \u00b7 ${detail.entry_count} entry`
    : `${detail.entry_count} entry \u00b7 kuch baaki nahi`;
  el.ledgerRemind.disabled = !(detail.balance > 0);

  el.ledgerList.textContent = "";
  for (const entry of detail.entries) {
    el.ledgerList.appendChild(ledgerRow(entry));
  }
}

function ledgerRow(entry) {
  const isCredit = entry.type === "gave_credit";

  const row = document.createElement("li");
  row.className = "ledger__row";

  const body = document.createElement("div");

  const title = document.createElement("span");
  title.className = "ledger__title";
  const dot = document.createElement("span");
  dot.className = "ledger__dot " + (isCredit ? "is-credit" : "is-paid");
  const titleText = document.createElement("span");
  titleText.textContent = isCredit ? "Udhaar diya" : "Paisa mila";
  title.append(dot, titleText);

  const date = document.createElement("span");
  date.className = "ledger__date";
  date.textContent = formatEntryDate(entry.entry_date);

  body.append(title, date);

  const nums = document.createElement("div");
  nums.className = "ledger__nums";

  const delta = document.createElement("span");
  delta.className = "ledger__delta " + (isCredit ? "is-credit" : "is-paid");
  delta.textContent = (isCredit ? "+" : "\u2212") + rupees(entry.amount);

  const after = document.createElement("span");
  after.className = "ledger__after";
  after.textContent = balanceLabel(entry.balance_after);

  nums.append(delta, after);
  row.append(body, nums);
  return row;
}

/* ===========================================================================
   REMINDER SHEET
   =========================================================================== */

function setReminderStatus(message, kind) {
  el.reminderStatus.textContent = message || "";
  el.reminderStatus.className = "status" + (kind ? ` is-${kind}` : "");
}

function selectReminderLang(language) {
  state.reminderLang = language;
  for (const button of el.reminderLangButtons) {
    const active = button.dataset.remlang === language;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-checked", String(active));
  }
}

async function openReminder(customerId, language) {
  state.reminderCustomerId = customerId;
  selectReminderLang(language || state.reminderLang);

  el.sheet.hidden = false;
  document.body.classList.add("no-scroll");
  el.reminderTitle.textContent = "Reminder";
  el.reminderText.value = "Reminder ban raha hai\u2026";
  el.whatsappBtn.href = "#";
  el.upiBtn.hidden = true;
  el.upiPlaceholderWarn.hidden = true;
  setReminderStatus("");

  await loadReminder();
  el.copyBtn.focus();
}

async function loadReminder() {
  const id = state.reminderCustomerId;
  if (!id) return;

  setReminderStatus("Ban raha hai\u2026");
  try {
    const url = `/api/customers/${encodeURIComponent(id)}/reminder`
      + `?language=${encodeURIComponent(state.reminderLang)}`;
    const response = await fetch(url);

    if (!response.ok) {
      const problem = await response.json().catch(() => null);
      const detail = problem && problem.detail;
      const message = Array.isArray(detail)
        ? detail.map((item) => item.msg).join(", ")
        : detail || `server ne ${response.status} diya`;
      throw new Error(message);
    }

    const data = await response.json();
    state.reminder = data;

    el.reminderTitle.textContent = `Reminder \u2014 ${data.customer_name}`;
    el.reminderText.value = data.message;

    el.whatsappBtn.href = data.whatsapp_link || "#";
    el.whatsappBtn.hidden = !data.whatsapp_link;

    if (data.upi_link) {
      el.upiBtn.href = data.upi_link;
      el.upiBtn.textContent = `UPI se ${rupees(data.amount)} maango`;
      el.upiBtn.hidden = false;
    } else {
      el.upiBtn.hidden = true;
    }

    el.upiPlaceholderWarn.hidden = !data.upi_is_placeholder;
    setReminderStatus("");
  } catch (error) {
    el.reminderText.value = "";
    el.whatsappBtn.hidden = true;
    el.upiBtn.hidden = true;
    setReminderStatus(`Reminder nahi bana: ${error.message}`, "error");
  }
}

function closeReminder() {
  el.sheet.hidden = true;
  document.body.classList.remove("no-scroll");
  state.reminder = null;
  state.reminderCustomerId = null;
}

/* Copy with a fallback for plain-HTTP LAN demos.

   navigator.clipboard only exists in a secure context (HTTPS or localhost).
   The demo runs on http://192.168.x.x:8000 from a phone, which is NOT secure,
   so the modern API is simply absent there and execCommand is the only way. */
async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (_) {
    // fall through to the older path
  }

  const scratch = document.createElement("textarea");
  scratch.value = text;
  scratch.setAttribute("readonly", "");
  scratch.style.position = "fixed";
  scratch.style.top = "-1000px";
  scratch.style.opacity = "0";
  document.body.appendChild(scratch);
  scratch.select();
  scratch.setSelectionRange(0, text.length);

  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch (_) {
    ok = false;
  }
  document.body.removeChild(scratch);
  return ok;
}

/* ===========================================================================
   SETTINGS
   =========================================================================== */

function setSettingsStatus(message, kind) {
  el.settingsStatus.textContent = message || "";
  el.settingsStatus.className = "status" + (kind ? ` is-${kind}` : "");
}

function renderSettings(settings) {
  state.settings = settings;
  el.shopName.value = settings.shop_name || "";
  el.upiId.value = settings.upi_id || "";
  el.settingsBadge.hidden = !settings.upi_is_placeholder;
  el.demoNames.hidden = !settings.demo_data;
  el.demoBadge.hidden = !settings.demo_data;

  if (settings.upi_is_placeholder) {
    el.upiHint.className = "hint hint--warn";
    el.upiHint.textContent =
      "Abhi placeholder UPI ID (demo@upi) lagi hai. Apna asli UPI ID daalo, "
      + "warna customer ka paisa kisi aur ke paas jayega.";
  } else {
    el.upiHint.className = "hint";
    el.upiHint.textContent = "Yahi UPI ID reminder message mein jayegi.";
  }
}

async function loadSettings() {
  try {
    const response = await fetch("/api/settings");
    if (!response.ok) throw new Error(`server ne ${response.status} diya`);
    renderSettings(await response.json());
  } catch (error) {
    setSettingsStatus(`Settings nahi aayi: ${error.message}`, "error");
  }
}

async function saveSettings() {
  el.settingsSave.classList.add("is-busy");
  el.settingsSave.disabled = true;
  setSettingsStatus("Save kar rahe hain\u2026");

  try {
    const response = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        shop_name: el.shopName.value.trim(),
        upi_id: el.upiId.value.trim(),
      }),
    });

    if (!response.ok) {
      const problem = await response.json().catch(() => null);
      const detail = problem && problem.detail;
      const message = Array.isArray(detail)
        ? detail.map((item) => String(item.msg).replace(/^Value error, /, "")).join(", ")
        : detail || `server ne ${response.status} diya`;
      throw new Error(message);
    }

    renderSettings(await response.json());
    setSettingsStatus("Save ho gaya \u2713", "ok");
    showToast("Settings save ho gayi");
  } catch (error) {
    setSettingsStatus(`Save nahi hua: ${error.message}`, "error");
  } finally {
    el.settingsSave.classList.remove("is-busy");
    el.settingsSave.disabled = false;
  }
}

/* ===========================================================================
   Wiring for the dashboard, ledger, sheet and settings
   =========================================================================== */

el.tabButtons.forEach((button) => {
  button.addEventListener("click", () => {
    if (button.dataset.screen === "dues") {
      showScreen("dues");
      loadDues(); // always fresh: an entry may have been saved since last time
    } else {
      showScreen("capture");
    }
  });
});

el.duesRefresh.addEventListener("click", loadDues);

// One delegated listener for both buttons on a card.
el.duesList.addEventListener("click", (event) => {
  const remind = event.target.closest("[data-remind]");
  if (remind) {
    openReminder(Number(remind.dataset.remind));
    return;
  }
  const open = event.target.closest("[data-open]");
  if (open) openLedger(Number(open.dataset.open));
});

el.ledgerBack.addEventListener("click", () => {
  showScreen("dues");
  loadDues();
});

el.ledgerRemind.addEventListener("click", () => {
  if (state.currentCustomer) openReminder(state.currentCustomer.id);
});

el.reminderLangButtons.forEach((button) => {
  button.addEventListener("click", () => {
    selectReminderLang(button.dataset.remlang);
    loadReminder();
  });
});

el.copyBtn.addEventListener("click", async () => {
  const text = el.reminderText.value;
  if (!text) return;
  const ok = await copyText(text);
  if (ok) showToast("Message copy ho gaya \u2713");
  else showToast("Copy nahi hua — message select karke copy karo", true);
});

el.reminderClose.addEventListener("click", closeReminder);
el.sheetBackdrop.addEventListener("click", closeReminder);

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !el.sheet.hidden) closeReminder();
});

el.settingsSave.addEventListener("click", saveSettings);

// The bottom bar changes height when the phone is rotated or the browser's
// toolbar slides away; re-measure so the reserved space stays correct.
window.addEventListener("resize", syncTabbarSpace);
window.addEventListener("orientationchange", syncTabbarSpace);

// Start on the capture screen with the shop settings already loaded, so the
// placeholder warning is visible before anyone sends a reminder.
showScreen("capture");
loadSettings();
