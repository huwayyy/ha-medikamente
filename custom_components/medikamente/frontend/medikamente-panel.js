/* Oberfläche der Medikamente-Integration. Ohne Build-Schritt und Abhängigkeiten. */

const WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
const TABS = [
  ["today", "Heute"],
  ["plans", "Pläne"],
  ["medications", "Bestand"],
  ["patients", "Personen & Tiere"],
  ["history", "Verlauf"],
];
const STATUS = {
  upcoming: "Geplant",
  pending: "Offen",
  taken: "Genommen",
  skipped: "Ausgelassen",
  missed: "Nicht bestätigt",
};

/** Element erzeugen. Texte landen immer als Textknoten im DOM, nie als HTML. */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (["value", "checked", "selected", "disabled"].includes(key)) el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child);
  }
  return el;
}

const icon = (name) => h("ha-icon", { icon: `mdi:${name}`, "aria-hidden": "true" });
const num = (v) => Number(v).toLocaleString("de-DE", { maximumFractionDigits: 3 });
const isoDate = (s) => {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d);
};
const formatDate = (s) =>
  isoDate(s).toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });
const SINGULAR = { Tabletten: "Tablette", Kapseln: "Kapsel", "Hübe": "Hub", Einheiten: "Einheit", Ampullen: "Ampulle" };
const amountText = (amount, unit) => [num(amount), (amount === 1 && SINGULAR[unit]) || unit].filter(Boolean).join(" ");
const medTitle = (name, strength) => [name, strength].filter(Boolean).join(" ");

const STYLE = `
:host { display: block; min-height: 100vh; background: var(--primary-background-color);
  color: var(--primary-text-color); font-family: var(--ha-font-family-body, Roboto, sans-serif);
  --danger: var(--error-color, #db4437); --ok: var(--success-color, #43a047);
  --warn: var(--warning-color, #ffa600); --line: var(--divider-color, #e0e0e0); }
* { box-sizing: border-box; }
header { position: sticky; top: 0; z-index: 2; background: var(--app-header-background-color, var(--primary-color));
  color: var(--app-header-text-color, #fff); }
.bar { display: flex; align-items: center; height: 56px; padding: 0 12px; gap: 8px; }
.bar h1 { font-size: 20px; font-weight: 400; margin: 0; flex: 1; }
nav { display: flex; overflow-x: auto; padding: 0 8px; scrollbar-width: none; }
nav button { background: none; color: inherit; border: 0; border-bottom: 3px solid transparent; border-radius: 0;
  padding: 10px 12px; white-space: nowrap; opacity: .8; min-height: 44px; }
nav button[aria-selected=true] { opacity: 1; border-color: currentColor; font-weight: 500; }
main { max-width: 860px; margin: 0 auto; padding: 16px 16px 48px; }
h2 { font-size: 16px; font-weight: 500; margin: 24px 0 8px; }
main > h2:first-child { margin-top: 4px; }
.card { background: var(--ha-card-background, var(--card-background-color, #fff)); border: 1px solid var(--line);
  border-radius: var(--ha-card-border-radius, 12px); padding: 14px 16px; margin-bottom: 12px; }
.card.open { border-left: 4px solid var(--warn); }
.card.alert { border-left: 4px solid var(--danger); }
.row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.grow { flex: 1 1 200px; min-width: 0; overflow-wrap: anywhere; }
.title { font-weight: 500; }
.sub { color: var(--secondary-text-color); font-size: 14px; line-height: 1.45; }
.time { font-size: 18px; font-weight: 500; min-width: 52px; font-variant-numeric: tabular-nums; }
.toolbar { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; }
.toolbar h2 { margin: 0; flex: 1; }
button { font: inherit; font-size: 14px; cursor: pointer; border-radius: 8px; border: 1px solid var(--line);
  background: transparent; color: var(--primary-text-color); padding: 8px 14px; min-height: 40px;
  display: inline-flex; align-items: center; justify-content: center; gap: 6px; }
button:hover { background: color-mix(in srgb, currentColor 8%, transparent); }
button:focus-visible, input:focus-visible, select:focus-visible, textarea:focus-visible {
  outline: 2px solid var(--primary-color); outline-offset: 2px; }
button:disabled { opacity: .5; cursor: default; }
button.primary { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color, #fff); }
button.primary:hover { filter: brightness(1.08); }
button.danger { color: var(--danger); }
button.icon { border: 0; padding: 8px; min-width: 40px; color: inherit; }
.chip { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; border-radius: 10px; padding: 2px 8px;
  border: 1px solid var(--line); color: var(--secondary-text-color); white-space: nowrap; --mdc-icon-size: 14px; }
.chip.taken { color: var(--ok); border-color: var(--ok); }
.chip.missed, .chip.bad { color: var(--danger); border-color: var(--danger); }
.stock { font-size: 20px; font-weight: 500; }
.empty { text-align: center; padding: 40px 16px; color: var(--secondary-text-color); }
.empty button { margin-top: 16px; }
.avatar { width: 40px; height: 40px; border-radius: 50%; object-fit: cover; display: flex; align-items: center;
  justify-content: center; background: color-mix(in srgb, var(--primary-color) 18%, transparent); }
.message { border: 1px solid var(--danger); color: var(--danger); border-radius: 8px; padding: 10px 12px; margin-bottom: 12px; }
.hint { border: 1px solid var(--warn); border-radius: 8px; padding: 10px 12px; font-size: 14px; }
dialog { border: 0; border-radius: 16px; padding: 0; width: min(640px, calc(100vw - 24px)); max-height: calc(100dvh - 24px);
  background: var(--ha-card-background, var(--card-background-color, #fff)); color: var(--primary-text-color); }
dialog::backdrop { background: rgba(0,0,0,.5); }
dialog form { display: flex; flex-direction: column; max-height: calc(100dvh - 24px); }
dialog h3 { margin: 0; padding: 18px 20px 8px; font-size: 20px; font-weight: 500; }
.body { overflow-y: auto; padding: 8px 20px; display: grid; gap: 14px; }
.actions { display: flex; gap: 8px; padding: 12px 20px 16px; border-top: 1px solid var(--line); }
.actions .spacer { flex: 1; }
label.field { display: grid; gap: 4px; font-size: 13px; color: var(--secondary-text-color); min-width: 0; }
input, select, textarea { font: inherit; font-size: 16px; color: var(--primary-text-color); min-width: 0;
  background: var(--primary-background-color); border: 1px solid var(--line); border-radius: 8px; padding: 9px 10px; width: 100%; }
input[type=checkbox] { width: 20px; height: 20px; margin: 0; flex: none; accent-color: var(--primary-color); }
.check { display: flex; gap: 10px; align-items: flex-start; font-size: 15px; }
.check small { display: block; color: var(--secondary-text-color); font-size: 13px; }
.cols { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px; }
fieldset { border: 1px solid var(--line); border-radius: 12px; padding: 12px; margin: 0; display: grid; gap: 12px; min-width: 0; }
legend { font-weight: 500; padding: 0 6px; }
.days { display: flex; gap: 6px; flex-wrap: wrap; }
.days label { display: flex; align-items: center; gap: 4px; border: 1px solid var(--line); border-radius: 8px; padding: 6px 8px; }
.slot { display: flex; gap: 8px; align-items: center; }
/* Die Systemleiste des Smartphones liegt sonst über den Knöpfen. Nicht jede App-Version
   meldet ihre Höhe, deshalb auf schmalen Bildschirmen immer einen Mindestabstand lassen. */
@media (max-width: 600px) {
  main { padding-bottom: calc(64px + var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px))); }
  dialog { width: 100vw; max-width: 100vw; margin: auto 0 0; border-radius: 16px 16px 0 0; }
  dialog, dialog form { max-height: calc(100dvh - max(32px, var(--safe-area-inset-top, env(safe-area-inset-top, 0px)))); }
  .actions { padding-bottom: calc(16px + max(48px, var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px)))); }
}
`;

const CATEGORIES = ["Nüchtern", "Vor dem Essen", "Zum Essen", "Nach dem Essen", "Vor dem Schlafen"];

class MedikamentePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._tab = "today";
    this._data = null;
    this._error = null;
    this._history = null;
    this._historyDays = 14;
    this._openLink = this._openLink.bind(this);
  }

  set hass(hass) {
    const reconnect = this._hass && this._hass.connection !== hass.connection;
    this._hass = hass;
    this.style.colorScheme = hass.themes?.darkMode ? "dark" : "light";
    if (reconnect) this._unsubscribe();
    if (this.isConnected) this._subscribe();
  }

  set narrow(narrow) {
    if (this._narrow === narrow) return;
    this._narrow = narrow;
    this._render();
  }

  connectedCallback() {
    // Neuer Aufruf des Direktlinks, während die Seite bereits offen ist
    window.addEventListener("location-changed", this._openLink);
    window.addEventListener("popstate", this._openLink);
    this._render();
    if (this._hass) this._subscribe();
  }

  disconnectedCallback() {
    window.removeEventListener("location-changed", this._openLink);
    window.removeEventListener("popstate", this._openLink);
    this._unsubscribe();
  }

  _subscribe() {
    if (this._subscription) return;
    const subscription = this._hass.connection.subscribeMessage(
      (data) => {
        if (this._subscription !== subscription) return;
        this._data = data;
        this._error = null;
        this._render();
        if (this._tab === "history") this._loadHistory();
        this._openLink();
      },
      { type: "medikamente/subscribe" }
    );
    this._subscription = subscription;
    subscription.catch((err) => {
      if (this._subscription !== subscription) return;
      this._subscription = null;
      this._error = err.message || "Verbindung fehlgeschlagen.";
      this._render();
      // z. B. während die Integration neu geladen wird
      clearTimeout(this._retry);
      this._retry = setTimeout(() => this.isConnected && this._subscribe(), 5000);
    });
  }

  _unsubscribe() {
    clearTimeout(this._retry);
    const subscription = this._subscription;
    this._subscription = null;
    subscription?.then((unsub) => unsub()).catch(() => {});
  }

  _call(type, payload = {}) {
    return this._hass.connection.sendMessagePromise({ type: `medikamente/${type}`, ...payload });
  }

  /** Aktion ausführen; Fehler oben auf der Seite anzeigen. */
  async _do(event, type, payload) {
    const button = event?.currentTarget;
    if (button) button.disabled = true;
    try {
      await this._call(type, payload);
      this._error = null;
    } catch (err) {
      this._error = err.message || "Die Aktion ist fehlgeschlagen.";
      this._render();
    } finally {
      if (button) button.disabled = false;
    }
  }

  async _loadHistory() {
    const request = (this._historyRequest = {});
    try {
      const history = await this._call("history", { days: this._historyDays });
      if (this._historyRequest !== request) return;
      this._history = history;
    } catch (err) {
      this._error = err.message;
    }
    this._render();
  }

  // ------------------------------------------------------------------ Seite

  _render() {
    if (!this.isConnected) return;
    if (!this._main) {
      this._header = h("header");
      this._main = h("main");
      this.shadowRoot.append(h("style", {}, STYLE), this._header, this._main);
    }
    const scroll = this._header.querySelector("nav")?.scrollLeft || 0;
    this._header.replaceChildren(
      h("div", { class: "bar" },
        this._narrow && h("button", {
          class: "icon", "aria-label": "Menü",
          onclick: () => this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true })),
        }, icon("menu")),
        h("h1", {}, "Medikamente")),
      h("nav", { role: "tablist" }, TABS.map(([id, label]) =>
        h("button", {
          role: "tab", "aria-selected": String(this._tab === id),
          onclick: () => {
            this._tab = id;
            this._render();
            if (id === "history") this._loadHistory();
          },
        }, label))));
    this._header.querySelector("nav").scrollLeft = scroll;

    const content = this._data ? this[`_view_${this._tab}`]() : this._error ? [] : [h("div", { class: "empty" }, "Wird geladen …")];
    this._main.replaceChildren(
      ...[this._error && h("div", { class: "message", role: "alert" }, this._error), ...content].flat(Infinity).filter(Boolean));
  }

  _plan(id) { return this._data.plans.find((p) => p.id === id); }
  _med(id) { return this._data.medications.find((m) => m.id === id); }
  _private(obj) { return obj.private && h("span", { class: "chip", title: "Nur für dich sichtbar" }, icon("lock"), "Privat"); }

  _empty(text, label, action) {
    return h("div", { class: "card empty" }, h("div", {}, text),
      label && h("button", { class: "primary", onclick: action }, label));
  }

  // ------------------------------------------------------------------ Heute

  _view_today() {
    const { doses, plans, today } = this._data;
    if (!plans.length) {
      return [this._data.medications.length
        ? this._empty("Noch kein Medikamentenplan vorhanden.", "Plan anlegen", () => this._editPlan())
        : this._empty("Lege zuerst ein Medikament an, danach einen Plan.", "Medikament anlegen", () => this._editMedication())];
    }
    const open = doses.filter((d) => d.status === "pending");
    const missed = doses.filter((d) => d.status === "missed");
    const upcoming = doses.filter((d) => d.status === "upcoming");
    const done = doses.filter((d) => ["taken", "skipped"].includes(d.status) && d.date === today);
    const asNeeded = plans.filter((p) => p.active).flatMap((p) =>
      p.items.filter((i) => i.schedule === "as_needed").map((i) => [p, i]));
    const low = this._data.medications.filter((m) => m.low);

    const section = (title, list) => list.length ? [h("h2", {}, title), list.map((d) => this._dose(d))] : [];
    return [
      section("Jetzt fällig", open),
      !open.length && h("div", { class: "card row" }, icon("check-circle-outline"), h("div", { class: "grow" }, "Gerade ist nichts offen.")),
      section("Nicht bestätigt", missed),
      section("Heute geplant", upcoming),
      asNeeded.length ? [h("h2", {}, "Bei Bedarf"), asNeeded.map(([p, i]) => this._asNeeded(p, i))] : [],
      low.length ? [h("h2", {}, "Nachbestellen"), low.map((m) => this._medication(m))] : [],
      section("Erledigt", done),
    ];
  }

  _dose(d, history = false) {
    const plan = this._plan(d.plan_id);
    const act = (action) => (e) => this._do(e, "dose", { dose_id: d.id, action });
    const buttons = [];
    if (["pending", "missed"].includes(d.status) || (d.status === "upcoming" && !history)) {
      buttons.push(h("button", { class: d.status === "pending" ? "primary" : "", onclick: act("taken") }, icon("check"), "Genommen"));
      if (d.status === "pending") {
        buttons.push(h("button", { onclick: act("snooze"), title: `In ${plan.snooze_minutes} Minuten erneut erinnern` }, "Später"));
      }
      buttons.push(h("button", { onclick: act("skipped") }, "Auslassen"));
    } else {
      buttons.push(h("button", { onclick: act("reset") }, "Rückgängig"));
    }
    const confirmed = d.confirmed_at && new Date(d.confirmed_at).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
    const snoozed = d.status === "pending" && d.next_reminder && new Date(d.next_reminder) > new Date()
      && `nächste Erinnerung ${new Date(d.next_reminder).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })}`;
    const item = plan.items.find((i) => i.id === d.item_id);
    const note = item?.note;
    // Wartet auf die Bestätigung einer anderen Einnahme, Uhrzeit daher nur geschätzt
    const waiting = d.status === "upcoming" && d.after_dose && !d.after_base;
    return h("div", { class: `card row ${d.status === "pending" ? "open" : d.status === "missed" ? "alert" : ""}` },
      h("div", { class: "time" }, waiting ? `ca. ${d.time}` : d.time),
      h("div", { class: "grow" },
        h("div", { class: "title" }, `${amountText(d.amount, d.unit)} · ${medTitle(d.medication_name, d.strength)}`),
        h("div", { class: "sub" }, [plan.patient_name, plan.name, d.date !== this._data.today && !history && formatDate(d.date), snoozed]
          .filter(Boolean).join(" · ")),
        waiting && item && h("div", { class: "sub" }, this._afterText(plan, item)),
        note && h("div", { class: "sub" }, note),
        h("div", { class: "row", style: "gap:6px;margin-top:4px" },
          (history || ["taken", "skipped"].includes(d.status)) && h("span", { class: `chip ${d.status}` },
            [STATUS[d.status], confirmed && `${confirmed} Uhr`, d.confirmed_by].filter(Boolean).join(" · ")),
          d.category && h("span", { class: "chip" }, d.category),
          d.as_needed && h("span", { class: "chip" }, "Bedarf"),
          this._private(plan))),
      h("div", { class: "row", style: "gap:8px" }, buttons));
  }

  _afterText(plan, item) {
    const ref = plan.items.find((i) => i.id === item.after_item);
    const med = ref && this._med(ref.medication_id);
    return [`${duration(item.after_minutes)} nach ${med ? medTitle(med.name, med.strength) : "einem anderen Medikament"}`,
      item.after_time && `(${item.after_time} Uhr)`].filter(Boolean).join(" ");
  }

  _asNeeded(plan, item) {
    const med = this._med(item.medication_id);
    const count = this._data.doses.filter((d) => d.item_id === item.id && d.status === "taken" && d.date === this._data.today);
    return h("div", { class: "card row" },
      h("div", { class: "grow" },
        h("div", { class: "title" }, medTitle(med.name, med.strength)),
        h("div", { class: "sub" }, [plan.patient_name, plan.name,
          count.length ? `heute ${count.length}×, zuletzt ${count[count.length - 1].time} Uhr` : "heute noch nicht"].join(" · ")),
        item.note && h("div", { class: "sub" }, item.note),
        this._private(plan)),
      h("button", { onclick: () => this._takeAsNeeded(plan, item, med) }, icon("plus"), "Einnahme erfassen"));
  }

  /** Direktlink vom Startbildschirm: /medikamente?erfassen=<ID> öffnet die Erfassung. */
  _openLink() {
    if (!this._data || !this.isConnected) return;
    const url = new URL(window.location.href);
    const id = url.searchParams.get("erfassen");
    if (!id) return;
    // Nur einmal öffnen, nicht erneut beim Neuladen
    url.searchParams.delete("erfassen");
    window.history.replaceState(window.history.state, "", url);
    this.shadowRoot.querySelectorAll("dialog").forEach((d) => d.close());
    this._tab = "today";
    for (const plan of this._data.plans) {
      const item = plan.items.find((i) => i.id === id && i.schedule === "as_needed");
      if (item && plan.active) {
        this._error = null;
        this._render();
        this._takeAsNeeded(plan, item, this._med(item.medication_id));
        return;
      }
    }
    this._error = "Die Verknüpfung passt zu keinem aktiven Bedarfsmedikament mehr.";
    this._render();
  }

  /** Kopiervorlagen für Widgets und Verknüpfung der Android-App. */
  _homescreenHelp(plan, item, med) {
    const copy = (value, rows) => h(rows ? "textarea" : "input",
      { readonly: true, rows, value, onfocus: (e) => e.target.select() });
    const text = (...content) => h("div", { class: "sub" }, ...content);
    const title = (content) => h("div", { class: "title" }, content);
    const ambiguous = this._data.plans.filter((p) => p.active)
      .flatMap((p) => p.items.filter((i) => i.schedule === "as_needed" && this._med(i.medication_id).name.toLowerCase() === med.name.toLowerCase())).length > 1;
    const template = !plan.private && !med.private && this._widgetTemplate(med);
    return h("details", {}, h("summary", { class: "sub" }, "Auf den Startbildschirm legen"),
      h("div", { style: "display:grid;gap:8px;margin-top:12px" },
        title("Widget zum Erfassen"),
        text("Aktions-Widget der Home-Assistant-App hinzufügen. Ein Tipp fragt per Benachrichtigung nach der Menge. Aktion:"),
        copy("medikamente.ask"),
        text("Feld „medication“:"),
        copy(ambiguous ? item.medication_id : med.name),
        ambiguous && text("Feld „plan“:"),
        ambiguous && copy(plan.id),
        title("Widget zur Anzeige"),
        template
          ? [text("Template-Widget der Home-Assistant-App hinzufügen und diese Vorlage einfügen:"), copy(template, 6)]
          : text(plan.private || med.private
            ? "Bei privaten Plänen und Medikamenten nicht möglich, da Widgets Sensoren lesen, die alle Nutzer sehen können."
            : "Der Sensor „Letzte Einnahme“ wurde nicht gefunden. Ist er deaktiviert?"),
        title("Verknüpfung"),
        text("Öffnet direkt diese Eingabe. In der App unter Einstellungen → Companion App → Verknüpfungen verwalten mit diesem Pfad anheften:"),
        copy(`/medikamente?erfassen=${item.id}`)));
  }

  _widgetTemplate(med) {
    const { entities = {}, devices = {} } = this._hass;
    const find = (key) => Object.values(entities).find((e) => e.platform === "medikamente" && e.translation_key === key
      && devices[e.device_id]?.identifiers?.some((i) => i[1] === med.id))?.entity_id;
    const last = find("last_taken");
    const stock = find("stock");
    if (!last || !stock) return null;
    // Namen sind freie Eingaben und dürfen die Vorlage nicht verändern.
    const plain = (value) => value.replace(/[{}<>&%#]/g, "");
    const unit = med.unit ? ` ${plain(med.unit)}` : "";
    return [
      `{% set l = '${last}' %}{% set b = '${stock}' %}`,
      `<b>💊 ${plain(med.name)}</b><br>`,
      `{% if has_value(l) %}Zuletzt: {{ states(l) | as_timestamp | timestamp_custom('%d.%m. %H:%M') }} Uhr, {{ '%g' | format(state_attr(l, 'amount')) | replace('.', ',') }}${unit}{% else %}Noch nichts erfasst{% endif %}<br>`,
      `Heute: {{ state_attr(l, 'count_today') }}×{% if has_value(b) %} · Bestand: {{ '%g' | format(states(b) | float) | replace('.', ',') }}{% endif %}`,
    ].join("\n");
  }

  _takeAsNeeded(plan, item, med) {
    const amount = h("input", { type: "number", inputmode: "decimal", min: "0.001", step: "any", required: true, value: item.amount });
    const last = this._data.doses.filter((d) => d.item_id === item.id && d.status === "taken" && d.date === this._data.today).pop();
    this._dialog(`${medTitle(med.name, med.strength)} erfassen`, [
      h("div", { class: "sub" }, [plan.patient_name, last
        ? `heute zuletzt ${last.time} Uhr: ${amountText(last.amount, last.unit)}` : "heute noch nicht erfasst"].join(" · ")),
      field(`Menge${med.unit ? ` (${med.unit})` : ""}`, amount),
      this._homescreenHelp(plan, item, med),
    ], () => this._call("take_as_needed", { plan_id: plan.id, item_id: item.id, amount: Number(amount.value) }),
    { save: "Genommen" });
    // Vorbelegte Menge lässt sich so direkt überschreiben
    amount.focus();
    amount.select();
  }

  // ------------------------------------------------------------------ Pläne

  _view_plans() {
    const { plans, medications } = this._data;
    return [
      h("div", { class: "toolbar" }, h("h2", {}, "Medikamentenpläne"),
        h("button", { class: "primary", disabled: !medications.length, onclick: () => this._editPlan() }, icon("plus"), "Neuer Plan")),
      !medications.length && this._empty("Für einen Plan brauchst du mindestens ein Medikament.", "Medikament anlegen", () => this._editMedication()),
      medications.length && !plans.length ? this._empty("Noch kein Plan vorhanden.") : null,
      plans.map((p) => h("div", { class: "card" },
        h("div", { class: "row" },
          h("div", { class: "grow" },
            h("div", { class: "title" }, p.name),
            h("div", { class: "sub" }, p.patient_name)),
          !p.active && h("span", { class: "chip" }, "Pausiert"),
          this._private(p),
          h("button", { onclick: () => this._editPlan(p) }, icon("pencil"), "Bearbeiten")),
        p.items.map((i) => {
          const med = this._med(i.medication_id);
          return h("div", { style: "margin-top:10px" },
            h("div", {}, medTitle(med.name, med.strength)),
            h("div", { class: "sub" }, describeItem(i, med.unit, i.after_item && this._afterText(p, i))));
        }))),
    ];
  }

  /** Auswählbare Personen und Tiere als [ID, Name, Gruppe]. */
  _patientOptions(obj) {
    const data = this._data;
    const options = [
      ...data.persons.map((p) => [p.id, p.name, "Personen aus Home Assistant"]),
      ...data.patients.map((p) => [p.id, p.name + (p.private ? " (privat)" : ""), p.type === "animal" ? "Tiere" : "Weitere Personen"]),
    ];
    if (obj?.patient_id && !options.some(([id]) => id === obj.patient_id)) {
      options.push([obj.patient_id, obj.patient_name, "Nicht mehr vorhanden"]);
    }
    return options;
  }

  _editPlan(plan) {
    const data = this._data;
    const ownPerson = data.persons.find((p) => p.me);
    const patients = this._patientOptions(plan);
    if (!patients.length) {
      this._editPatient();
      return;
    }
    const name = h("input", { required: true, maxlength: 100, value: plan?.name || "", placeholder: "z. B. Blutdruck" });
    const patient = patientSelect(patients);
    patient.value = plan?.patient_id || ownPerson?.id || patients[0][0];

    const isPrivate = checkbox(plan?.private, { disabled: plan && !plan.mine });
    const active = checkbox(plan ? plan.active : true);
    const discreet = checkbox(plan?.discreet);
    const repeat = h("input", { type: "number", min: 0, max: 1440, required: true, value: plan?.repeat_minutes ?? 15 });
    const snooze = h("input", { type: "number", min: 1, max: 1440, required: true, value: plan?.snooze_minutes ?? 30 });
    const missed = h("input", { type: "number", min: 0, max: 168, required: true, value: plan?.missed_after ?? 12 });

    // Nicht mehr vorhandene Empfänger weiter anzeigen, damit sie abwählbar sind.
    const targets = [...data.notify_targets];
    for (const service of plan?.notify || []) {
      if (!targets.some((t) => t.service === service)) targets.push({ service, name: `${service} (nicht verfügbar)` });
    }
    const notify = targets.map((t) => ({
      ...t, box: checkbox(plan ? plan.notify.includes(t.service) : t.mine),
    }));

    const list = h("div", { style: "display:grid;gap:12px" });
    const editors = [];
    const addItem = (item) => {
      const editor = this._itemEditor(item, {
        patientId: () => patient.value,
        others: () => editors.filter((e) => e !== editor),
        onRemove: () => {
          editors.splice(editors.indexOf(editor), 1);
          editor.element.remove();
          update();
        },
        onChange: () => update(),
      });
      editors.push(editor);
      list.append(editor.element);
    };

    const hint = h("div", { class: "hint" });
    const update = () => {
      const notes = [];
      if (isPrivate.checked) {
        const shared = [...new Set(editors.map((e) => this._med(e.medicationId())).filter((m) => m && !m.private).map((m) => m.name))];
        if (shared.length) notes.push(`${shared.join(", ")}: Medikament und Bestand sind für alle sichtbar. Markiere auch das Medikament als privat, wenn das nicht gewünscht ist.`);
        if (notify.some((t) => t.box.checked && !t.mine)) notes.push("Ausgewählte fremde Geräte zeigen die Erinnerungen dieses privaten Plans an.");
        if (!notify.some((t) => t.box.checked)) notes.push("Ohne ausgewähltes Gerät gibt es für private Pläne keine Benachrichtigung, sondern nur die Anzeige unter „Heute“.");
      }
      hint.hidden = !notes.length;
      hint.style.display = notes.length ? "" : "none";
      hint.replaceChildren(...notes.map((n) => h("div", {}, n)));
      editors.forEach((e) => { e.setRemovable(editors.length > 1); e.refreshAfter(); });
    };
    isPrivate.addEventListener("change", () => {
      if (isPrivate.checked && !plan) discreet.checked = true;
      update();
    });
    notify.forEach((t) => t.box.addEventListener("change", update));
    patient.addEventListener("change", () => { editors.forEach((e) => e.refreshMedications()); update(); });
    (plan?.items || [null]).forEach(addItem);
    update();

    const categories = new Set([...CATEGORIES, ...data.plans.flatMap((p) => p.items.map((i) => i.category)).filter(Boolean)]);
    this._dialog(plan ? "Plan bearbeiten" : "Neuer Plan", [
      h("datalist", { id: "categories" }, [...categories].map((c) => h("option", { value: c }))),
      h("div", { class: "cols" }, field("Name des Plans", name), field("Für", patient)),
      check(isPrivate, "Privat", plan && !plan.mine ? "Nur der Ersteller kann das ändern." : "Nur du siehst diesen Plan und seine Einnahmen."),
      plan && check(active, "Aktiv", "Pausierte Pläne erinnern nicht."),
      list,
      h("button", { type: "button", onclick: () => { addItem(null); update(); } }, icon("plus"), "Weiteres Medikament"),
      h("fieldset", {}, h("legend", {}, "Erinnerung"),
        notify.length
          ? notify.map((t) => check(t.box, t.name, t.mine ? "Dein Gerät" : null))
          : h("div", { class: "sub" }, "Keine Geräte gefunden. Installiere die Home-Assistant-App, um Erinnerungen direkt auf dem Handy zu bestätigen."),
        h("div", { class: "sub" }, "Ohne Auswahl erscheinen Erinnerungen nicht privater Pläne als Benachrichtigung in Home Assistant."),
        h("div", { class: "sub" }, "Medikamente mit gleicher Uhrzeit und Kategorie kommen zusammen in einer Nachricht, auch aus verschiedenen Plänen. Jede Person und jedes Tier bekommt eine eigene."),
        h("div", { class: "cols" },
          field("Wiederholen alle (Min., 0 = nie)", repeat),
          field("„Später“ verschiebt um (Min.)", snooze),
          field("„Nicht bestätigt“ nach (Std., 0 = nie)", missed)),
        check(discreet, "Diskret", "Name und Medikamente nicht in der Benachrichtigung nennen.")),
      hint,
    ], () => this._call("plan/save", {
      data: {
        ...(plan && { id: plan.id }),
        name: name.value, patient_id: patient.value, private: isPrivate.checked, active: active.checked,
        items: editors.map((e) => e.value()),
        notify: notify.filter((t) => t.box.checked).map((t) => t.service),
        discreet: discreet.checked, repeat_minutes: Number(repeat.value),
        snooze_minutes: Number(snooze.value), missed_after: Number(missed.value),
      },
    }), {
      remove: plan && (() => this._call("delete", { kind: "plans", object_id: plan.id })),
      removeText: "Plan samt Verlauf löschen? Zum vorübergehenden Aussetzen genügt es, ihn zu pausieren.",
    });
  }

  /** Editor für ein Medikament innerhalb eines Plans. */
  _itemEditor(item, { patientId, others, onRemove, onChange }) {
    // Vorläufige ID, auf die sich andere Medikamente vor dem Speichern beziehen können
    const id = item?.id || `neu-${Math.random().toString(36).slice(2)}`;
    const med = h("select", { required: true });
    const refreshMedications = () => {
      const current = med.value || item?.medication_id;
      // Jemand anderem zugeordnete Medikamente nicht anbieten, eigene zuerst
      const list = this._data.medications.filter((m) => !m.patient_id || m.patient_id === patientId())
        .sort((a, b) => Boolean(b.patient_id) - Boolean(a.patient_id));
      med.replaceChildren(...list.map((m) =>
        h("option", { value: m.id }, medTitle(m.name, m.strength) + (m.private ? " (privat)" : ""))));
      if (!list.length) med.append(h("option", { value: "" }, "Kein passendes Medikament"));
      if (list.some((m) => m.id === current)) med.value = current;
    };
    refreshMedications();
    const category = h("input", { maxlength: 100, value: item?.category || "", list: "categories", placeholder: "z. B. Zum Essen" });
    const after = h("select", { required: true });
    let afterValue = item?.after_item;
    const afterTime = h("select");
    let afterTimeValue = item?.after_time || "";
    const afterTimeField = field("Nach welcher Einnahme", afterTime);
    const everyDays = h("input", { type: "number", min: 1, max: 365, required: true, value: item?.after_every_days ?? 1 });
    after.addEventListener("change", () => { afterValue = after.value; refreshAfter(); });
    afterTime.addEventListener("change", () => { afterTimeValue = afterTime.value; });
    const refreshAfter = () => {
      const list = others();
      after.replaceChildren(h("option", { value: "" }, list.length ? "Bitte wählen" : "Zuerst ein weiteres Medikament hinzufügen"),
        ...list.map((e) => h("option", { value: e.id }, e.label())));
      if (list.length === 1 && !afterValue) afterValue = list[0].id;
      const ref = list.find((e) => e.id === afterValue);
      after.value = ref ? afterValue : "";
      // Nur wählbar, wenn das andere Medikament mehrmals täglich genommen wird
      const times = ref?.times() || [];
      if (!times.includes(afterTimeValue)) afterTimeValue = "";
      afterTime.replaceChildren(h("option", { value: "" }, "Nach jeder"),
        ...times.map((t) => h("option", { value: t }, `Nur nach ${t} Uhr`)));
      afterTime.value = afterTimeValue;
      afterTimeField.style.display = times.length > 1 ? "" : "none";
    };
    const wait = (value, max) => h("input", { type: "number", min: 0, max, required: true, value });
    const hours = wait(Math.floor((item?.after_minutes ?? 60) / 60), 48);
    const minutes = wait((item?.after_minutes ?? 60) % 60, 59);
    const schedule = h("select", {}, [["daily", "Täglich"], ["weekdays", "An Wochentagen"], ["interval", "Alle X Tage"],
      ["cycle", "Zyklus mit Pause"], ["after", "Nach einem anderen"], ["as_needed", "Bei Bedarf"]].map(([v, l]) => h("option", { value: v }, l)));
    schedule.value = item?.schedule || "daily";
    const days = WEEKDAYS.map((_, i) => checkbox(item?.weekdays.includes(i)));
    const input = (value, min = 1) => h("input", { type: "number", min, max: 365, required: true, value });
    const interval = input(item?.interval_days ?? 2);
    const on = input(item?.days_on ?? 21);
    const off = input(item?.days_off ?? 7, 0);
    const start = h("input", { type: "date", required: true, value: item?.start || this._data.today });
    const end = h("input", { type: "date", value: item?.end || "" });
    const amount = h("input", { type: "number", min: "0.001", step: "any", required: true, value: item?.amount ?? 1 });
    const note = h("input", { maxlength: 1000, value: item?.note || "", placeholder: "z. B. vor dem Essen" });

    const slots = [];
    const slotList = h("div", { style: "display:grid;gap:8px" });
    const addSlot = (time, value) => {
      const slot = {
        time: h("input", { type: "time", required: true, value: time, "aria-label": "Uhrzeit" }),
        amount: h("input", { type: "number", min: "0.001", step: "any", required: true, value, "aria-label": "Menge" }),
        unit: h("span", { class: "sub" }),
      };
      slot.element = h("div", { class: "slot" }, slot.time, slot.amount, slot.unit,
        h("button", { type: "button", class: "icon", "aria-label": "Uhrzeit entfernen", onclick: () => {
          if (slots.length < 2) return;
          slots.splice(slots.indexOf(slot), 1);
          slot.element.remove();
          onChange();
        } }, icon("close")));
      slots.push(slot);
      slotList.append(slot.element);
    };
    (item?.times.length ? item.times : [{ time: "08:00", amount: 1 }]).forEach((t) => addSlot(t.time, t.amount));

    const details = h("div", { style: "display:grid;gap:12px" });
    const refresh = () => {
      const unit = this._med(med.value)?.unit || "";
      slots.forEach((s) => { s.unit.textContent = unit; });
      const type = schedule.value;
      details.replaceChildren(...[
        type === "weekdays" && h("div", { class: "days" }, days.map((d, i) => h("label", {}, d, WEEKDAYS[i]))),
        type === "interval" && field("Abstand in Tagen", interval),
        type === "cycle" && h("div", { class: "cols" }, field("Tage Einnahme", on), field("Tage Pause", off)),
        type === "after" && h("div", { class: "cols" }, field("Nach", after), afterTimeField),
        type === "after" && h("div", { class: "cols" }, field("Stunden danach", hours), field("Minuten", minutes)),
        type === "after" && h("div", { class: "sub" }, "Die Zeit läuft ab dem Moment, in dem das andere Medikament bestätigt oder ausgelassen wird."),
        ["as_needed", "after"].includes(type)
          ? field(`${type === "after" ? "Menge" : "Übliche Menge"}${unit ? ` (${unit})` : ""}`, amount)
          : h("div", { style: "display:grid;gap:8px" }, h("div", { class: "sub" }, "Uhrzeit und Menge"), slotList,
              h("button", { type: "button", onclick: () => { addSlot("20:00", Number(slots[slots.length - 1].amount.value) || 1); refresh(); onChange(); } }, icon("plus"), "Uhrzeit")),
        type === "after" && field("Nur alle X Tage (1 = an jedem Tag)", everyDays),
        type !== "as_needed" && h("div", { class: "cols" }, field("Beginn", start), field("Ende (optional)", end)),
      ].filter(Boolean));
    };
    schedule.addEventListener("change", () => { refresh(); onChange(); });
    slotList.addEventListener("change", onChange);
    med.addEventListener("change", () => { refresh(); onChange(); });
    refresh();

    const remove = h("button", { type: "button", class: "danger", onclick: onRemove }, icon("delete"), "Entfernen");
    return {
      element: h("fieldset", {}, h("legend", {}, "Medikament"),
        h("div", { class: "cols" }, field("Medikament", med), field("Einnahme", schedule)),
        details,
        h("div", { class: "cols" }, field("Kategorie (optional)", category), field("Hinweis (optional)", note)), remove),
      id,
      label: () => {
        const m = this._med(med.value);
        const time = ["as_needed", "after"].includes(schedule.value) ? "" : ` (${slots.map((s) => s.time.value).join(", ")})`;
        return m ? medTitle(m.name, m.strength) + time : "Medikament";
      },
      times: () => ["as_needed", "after"].includes(schedule.value) ? [] : slots.map((s) => s.time.value).filter(Boolean).sort(),
      refreshMedications: () => { refreshMedications(); refresh(); },
      refreshAfter,
      medicationId: () => med.value,
      setRemovable: (v) => { remove.style.display = v ? "" : "none"; },
      value: () => {
        const timeless = ["as_needed", "after"].includes(schedule.value);
        return {
          id, category: category.value,
          after_item: schedule.value === "after" ? after.value : null,
          after_time: (schedule.value === "after" && afterTime.value) || null,
          after_every_days: schedule.value === "after" ? Number(everyDays.value) : 1,
          after_minutes: schedule.value === "after" ? Number(hours.value) * 60 + Number(minutes.value) : 60,
          medication_id: med.value, schedule: schedule.value,
          weekdays: days.flatMap((d, i) => (d.checked ? [i] : [])),
          interval_days: Number(interval.value), days_on: Number(on.value), days_off: Number(off.value),
          start: start.value, end: (schedule.value !== "as_needed" && end.value) || null,
          times: timeless ? [] : slots.map((s) => ({ time: s.time.value, amount: Number(s.amount.value) })),
          amount: Number(amount.value) || 1, note: note.value,
        };
      },
    };
  }

  // ------------------------------------------------------------------ Bestand

  _view_medications() {
    const { medications } = this._data;
    return [
      h("div", { class: "toolbar" }, h("h2", {}, "Medikamente und Bestand"),
        h("button", { class: "primary", onclick: () => this._editMedication() }, icon("plus"), "Neues Medikament")),
      !medications.length && this._empty("Noch kein Medikament angelegt."),
      medications.map((m) => this._medication(m)),
    ];
  }

  _medication(m) {
    const expiresIn = m.expires && Math.round((isoDate(m.expires) - isoDate(this._data.today)) / 864e5);
    return h("div", { class: `card row ${m.low ? "alert" : ""}` },
      h("div", { class: "grow" },
        h("div", { class: "title" }, medTitle(m.name, m.strength)),
        m.patient_name && h("div", { class: "sub" }, `Nur für ${m.patient_name}`),
        m.note && h("div", { class: "sub" }, m.note),
        h("div", { class: "row", style: "gap:6px;margin-top:4px" },
          m.low && h("span", { class: "chip bad" }, "Nachbestellen"),
          m.expires && h("span", { class: `chip ${expiresIn <= 30 ? "bad" : ""}` },
            expiresIn < 0 ? `Abgelaufen am ${formatDate(m.expires)}` : `Haltbar bis ${formatDate(m.expires)}`),
          this._private(m))),
      h("div", {},
        m.stock === null ? h("div", { class: "sub" }, "Bestand nicht erfasst") : h("div", { class: "stock" }, amountText(m.stock, m.unit)),
        m.days_left !== null && h("div", { class: "sub" }, m.days_left >= 365 ? "reicht über ein Jahr" : `reicht ${m.days_left} ${m.days_left === 1 ? "Tag" : "Tage"}`)),
      h("div", { class: "row", style: "gap:8px" },
        m.package_size && h("button", { title: "Eine Packung hinzufügen", onclick: (e) => this._do(e, "stock", { medication_id: m.id, delta: m.package_size }) },
          icon("package-variant-plus"), `+${num(m.package_size)}`),
        h("button", { onclick: () => this._editStock(m) }, "Bestand"),
        h("button", { class: "icon", "aria-label": `${m.name} bearbeiten`, onclick: () => this._editMedication(m) }, icon("pencil"))));
  }

  _editStock(m) {
    const value = h("input", { type: "number", min: 0, step: "any", value: m.stock ?? "" });
    this._dialog(`Bestand: ${medTitle(m.name, m.strength)}`, [
      field(`Gezählter Bestand${m.unit ? ` (${m.unit})` : ""}`, value),
      h("div", { class: "sub" }, "Leer lassen, um den Bestand nicht zu erfassen."),
    ], () => this._call("stock", { medication_id: m.id, value: optional(value) }));
  }

  _editMedication(m) {
    const text = (value, placeholder) => h("input", { maxlength: 100, value: value || "", placeholder });
    const number = (value, props) => h("input", { type: "number", min: 0, step: "any", value: value ?? "", ...props });
    const name = h("input", { required: true, maxlength: 100, value: m?.name || "" });
    const strength = text(m?.strength, "z. B. 400 mg");
    const unit = h("input", { maxlength: 100, value: m ? m.unit : "Tabletten", list: "units" });
    const stock = number(null);
    const pack = number(m?.package_size, { min: "0.001" });
    const min = number(m?.min_stock);
    const warn = number(m ? m.warn_days : 7, { step: 1, max: 364 });
    const expires = h("input", { type: "date", value: m?.expires || "" });
    const note = h("textarea", { maxlength: 1000, rows: 2, value: m?.note || "" });
    const patient = patientSelect(this._patientOptions(m), "Alle");
    patient.value = m?.patient_id || "";
    const isPrivate = checkbox(m?.private, { disabled: m && !m.mine });
    this._dialog(m ? "Medikament bearbeiten" : "Neues Medikament", [
      h("datalist", { id: "units" }, ["Tabletten", "Kapseln", "Tropfen", "ml", "Hübe", "Ampullen", "Pflaster", "Einheiten", "IE", "g"].map((u) => h("option", { value: u }))),
      h("div", { class: "cols" }, field("Name", name), field("Gehört zu", patient)),
      h("div", { class: "cols" }, field("Wirkstärke", strength), field("Einheit", unit)),
      h("div", { class: "cols" }, !m && field("Bestand (leer = nicht erfassen)", stock), field("Packungsgröße", pack), field("Haltbar bis", expires)),
      h("div", { class: "cols" }, field("Warnen bei Bestand bis", min), field("Warnen bei Reichweite bis (Tage)", warn)),
      field("Notiz", note),
      check(isPrivate, "Privat", m && !m.mine ? "Nur der Ersteller kann das ändern." : "Nur du siehst dieses Medikament. Es kann dann nur in deinen privaten Plänen verwendet werden."),
    ], () => this._call("medication/save", {
      data: {
        ...(m ? { id: m.id } : { stock: optional(stock) }),
        name: name.value, patient_id: patient.value || null, strength: strength.value, unit: unit.value, note: note.value,
        package_size: optional(pack), min_stock: optional(min), warn_days: optional(warn),
        expires: expires.value || null, private: isPrivate.checked,
      },
    }), { remove: m && (() => this._call("delete", { kind: "medications", object_id: m.id })), removeText: "Medikament löschen?" });
  }

  // ------------------------------------------------------------------ Personen und Tiere

  _view_patients() {
    const { persons, patients } = this._data;
    const avatar = (p, name) => p.picture
      ? h("img", { class: "avatar", src: p.picture, alt: "" })
      : h("div", { class: "avatar" }, icon(name));
    return [
      h("div", { class: "toolbar" }, h("h2", {}, "Personen und Tiere"),
        h("button", { class: "primary", onclick: () => this._editPatient() }, icon("plus"), "Hinzufügen")),
      patients.map((p) => h("div", { class: "card row" },
        avatar(p, p.type === "animal" ? "paw" : "account"),
        h("div", { class: "grow" }, h("div", { class: "title" }, p.name),
          h("div", { class: "sub" }, [p.type === "animal" ? p.species || "Tier" : "Person", p.note].filter(Boolean).join(" · "))),
        this._private(p),
        h("button", { class: "icon", "aria-label": `${p.name} bearbeiten`, onclick: () => this._editPatient(p) }, icon("pencil")))),
      persons.length ? h("h2", {}, "Aus Home Assistant") : null,
      persons.map((p) => h("div", { class: "card row" }, avatar(p, "account"), h("div", { class: "grow title" }, p.name))),
    ];
  }

  _editPatient(p) {
    const name = h("input", { required: true, maxlength: 100, value: p?.name || "" });
    const type = h("select", {}, h("option", { value: "person" }, "Person"), h("option", { value: "animal" }, "Tier"));
    type.value = p?.type || "person";
    const species = h("input", { maxlength: 100, value: p?.species || "", placeholder: "z. B. Hund" });
    const speciesField = field("Tierart", species);
    const refresh = () => { speciesField.style.display = type.value === "animal" ? "" : "none"; };
    type.addEventListener("change", refresh);
    refresh();
    const note = h("textarea", { maxlength: 1000, rows: 2, value: p?.note || "" });
    const isPrivate = checkbox(p?.private, { disabled: p && !p.mine });
    this._dialog(p ? "Bearbeiten" : "Person oder Tier hinzufügen", [
      h("div", { class: "cols" }, field("Name", name), field("Art", type), speciesField),
      field("Notiz", note),
      check(isPrivate, "Privat", p && !p.mine ? "Nur der Ersteller kann das ändern." : "Nur du siehst diesen Eintrag. Er kann dann nur in deinen privaten Plänen verwendet werden."),
    ], () => this._call("patient/save", {
      data: {
        ...(p && { id: p.id }), name: name.value, type: type.value,
        species: type.value === "animal" ? species.value : "", note: note.value, private: isPrivate.checked,
      },
    }), { remove: p && (() => this._call("delete", { kind: "patients", object_id: p.id })), removeText: "Eintrag löschen?" });
  }

  // ------------------------------------------------------------------ Verlauf

  _view_history() {
    if (!this._history) return [h("div", { class: "empty" }, "Wird geladen …")];
    const select = h("select", { style: "width:auto", "aria-label": "Zeitraum", onchange: (e) => {
      this._historyDays = Number(e.target.value);
      this._loadHistory();
    } }, [[7, "7 Tage"], [14, "14 Tage"], [30, "30 Tage"], [90, "90 Tage"], [365, "1 Jahr"]].map(([v, l]) => h("option", { value: v }, l)));
    select.value = String(this._historyDays);
    // Der Plan kann zwischen zwei Abfragen gelöscht worden sein.
    const doses = this._history.filter((d) => this._plan(d.plan_id));
    const groups = new Map();
    for (const d of doses) groups.set(d.date, [...(groups.get(d.date) || []), d]);
    return [
      h("div", { class: "toolbar" }, h("h2", {}, "Verlauf"), select),
      !doses.length && this._empty("In diesem Zeitraum gibt es keine Einnahmen."),
      [...groups].map(([date, list]) => [h("h2", {}, formatDate(date)), list.map((d) => this._dose(d, true))]),
    ];
  }

  // ------------------------------------------------------------------ Dialog

  _dialog(title, body, onSave, { remove, removeText, save = "Speichern" } = {}) {
    const error = h("div", { class: "message", role: "alert", style: "display:none" });
    const buttons = [];
    const run = async (action) => {
      buttons.forEach((b) => { b.disabled = true; });
      try {
        await action();
        dialog.close();
      } catch (err) {
        error.textContent = err.message || "Speichern fehlgeschlagen.";
        error.style.display = "";
        error.scrollIntoView({ block: "nearest" });
      } finally {
        buttons.forEach((b) => { b.disabled = false; });
      }
    };
    const saveButton = h("button", { class: "primary", type: "submit" }, save);
    const removeButton = remove && h("button", { type: "button", class: "danger", onclick: () => confirm(removeText) && run(remove) }, "Löschen");
    buttons.push(...[saveButton, removeButton].filter(Boolean));
    const dialog = h("dialog", { "aria-label": title, onclose: () => dialog.remove() },
      h("form", { onsubmit: (e) => { e.preventDefault(); run(onSave); } },
        h("h3", {}, title),
        h("div", { class: "body" }, body, error),
        h("div", { class: "actions" }, removeButton, h("span", { class: "spacer" }),
          h("button", { type: "button", onclick: () => dialog.close() }, "Abbrechen"), saveButton)));
    this.shadowRoot.append(dialog);
    dialog.showModal();
  }
}

const field = (label, control) => h("label", { class: "field" }, label, control);
const checkbox = (checked, props = {}) => h("input", { type: "checkbox", checked: Boolean(checked), ...props });
const check = (box, label, hint) => h("label", { class: "check" }, box, h("span", {}, label, hint && h("small", {}, hint)));
const patientSelect = (options, none) => h("select", { required: !none },
  none && h("option", { value: "" }, none),
  [...new Set(options.map((p) => p[2]))].map((group) =>
    h("optgroup", { label: group }, options.filter((p) => p[2] === group).map(([id, label]) => h("option", { value: id }, label)))));
const optional = (input) => (input.value === "" ? null : Number(input.value));

function duration(minutes) {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return [hours && `${hours} Std.`, rest && `${rest} Min.`].filter(Boolean).join(" ");
}

function describeItem(item, unit, after) {
  if (item.schedule === "after") return [item.after_every_days > 1 && `Alle ${item.after_every_days} Tage`,
    after, amountText(item.amount, unit), item.category, item.end && `bis ${formatDate(item.end)}`, item.note].filter(Boolean).join(" · ");
  if (item.schedule === "as_needed") return ["Bei Bedarf", amountText(item.amount, unit), item.note].filter(Boolean).join(" · ");
  const when = {
    daily: () => "Täglich",
    weekdays: () => [...item.weekdays].sort().map((d) => WEEKDAYS[d]).join(", "),
    interval: () => `Alle ${item.interval_days} Tage`,
    cycle: () => `${item.days_on} Tage Einnahme, ${item.days_off} Tage Pause`,
  }[item.schedule]();
  const times = item.times.map((t) => `${t.time} Uhr: ${amountText(t.amount, unit)}`).join(", ");
  return [when, times, item.category, item.end && `bis ${formatDate(item.end)}`, item.note].filter(Boolean).join(" · ");
}

if (!customElements.get("medikamente-panel")) customElements.define("medikamente-panel", MedikamentePanel);
