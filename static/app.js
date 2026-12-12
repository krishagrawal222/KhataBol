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
  const onConfirm = name === "confirm";
  el.capture.hidden = onConfirm;
  el.confirm.hidden = !onConfirm;
  window.scrollTo(0, 0);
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
