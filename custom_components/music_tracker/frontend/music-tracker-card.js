const CARD_TAG = "music-tracker-card";
const EDITOR_TAG = "music-tracker-card-editor";

function parseDurationToSeconds(raw) {
  if (raw === null || raw === undefined) return null;
  const text = String(raw).trim();
  if (!text) return null;

  if (text.includes(":")) {
    const parts = text.split(":").map((p) => p.trim());
    if (parts.length === 2) {
      const mins = Number(parts[0]);
      const secs = Number(parts[1]);
      if (Number.isFinite(mins) && Number.isFinite(secs) && mins >= 0 && secs >= 0) {
        return Math.round(mins * 60 + secs);
      }
    }
    return null;
  }

  const num = Number(text);
  return Number.isFinite(num) && num > 0 ? Math.round(num) : null;
}

function formatSeconds(sec) {
  if (!Number.isFinite(sec) || sec <= 0) return "";
  const total = Math.round(sec);
  const mins = Math.floor(total / 60);
  const rem = total % 60;
  return `${mins}:${String(rem).padStart(2, "0")}`;
}

class MusicTrackerCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {
      title: "Musik erfassen",
      default_source: "Plattenspieler",
      keep_artist: true,
    };
    this._hass = null;
    this._catalog = { artists: [], albums: [], tracks: [] };
    this._artistCatalog = null;
    this._loadedOnce = false;
    this._saving = false;
    this._status = null;
    this._rendered = false;
  }

  static getStubConfig() {
    return {
      title: "Musik erfassen",
      default_source: "Plattenspieler",
      keep_artist: true,
    };
  }

  static getConfigElement() {
    return document.createElement(EDITOR_TAG);
  }

  setConfig(config) {
    this._config = {
      title: config?.title ?? "Musik erfassen",
      default_source: config?.default_source ?? "Plattenspieler",
      keep_artist: config?.keep_artist !== false,
    };
    this._render();
    this._applyConfigToInputs();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._loadedOnce && hass) {
      this._loadedOnce = true;
      this._loadCatalog();
    }
  }

  getCardSize() {
    return 4;
  }

  async _loadCatalog(artist = null) {
    if (!this._hass) return;
    try {
      const payload = { type: "music_tracker/catalog" };
      if (artist) {
        payload.artist = artist;
      }
      const res = await this._hass.callWS(payload);
      if (artist) {
        this._artistCatalog = res;
      } else {
        this._catalog = res || { artists: [], albums: [], tracks: [] };
      }
      this._updateDatalists();
    } catch (err) {
      console.warn("Music Tracker catalog fetch failed:", err);
    }
  }

  _getEl(id) {
    return this.shadowRoot?.getElementById(id) || null;
  }

  _applyConfigToInputs() {
    const titleHeader = this._getEl("card-title");
    if (titleHeader) {
      titleHeader.textContent = this._config.title;
    }
    const sourceInput = this._getEl("source");
    if (sourceInput && !sourceInput.value) {
      sourceInput.value = this._config.default_source;
    }
  }

  _updateDatalists() {
    const artistList = this._getEl("artist-options");
    const albumList = this._getEl("album-options");
    const titleList = this._getEl("title-options");
    if (!artistList || !albumList || !titleList) return;

    artistList.replaceChildren(
      ...(this._catalog.artists || []).map((artist) => {
        const opt = document.createElement("option");
        opt.value = artist;
        return opt;
      })
    );

    const activeData = this._artistCatalog || this._catalog;

    albumList.replaceChildren(
      ...(activeData.albums || []).map((album) => {
        const opt = document.createElement("option");
        opt.value = album;
        return opt;
      })
    );

    titleList.replaceChildren(
      ...(activeData.tracks || []).map((track) => {
        const opt = document.createElement("option");
        opt.value = track.title;
        if (track.artist && !this._artistCatalog) {
          opt.label = `${track.artist}${track.album ? ` · ${track.album}` : ""}`;
        } else if (track.album) {
          opt.label = track.album;
        }
        return opt;
      })
    );
  }

  _onArtistInput() {
    const artistInput = this._getEl("artist");
    if (!artistInput) return;
    const val = artistInput.value.trim();
    const match = (this._catalog.artists || []).find(
      (a) => a.toLowerCase() === val.toLowerCase()
    );
    if (match) {
      this._loadCatalog(match);
    } else if (this._artistCatalog !== null) {
      this._artistCatalog = null;
      this._updateDatalists();
    }
  }

  _onTitleInput() {
    const titleInput = this._getEl("title");
    const artistInput = this._getEl("artist");
    const albumInput = this._getEl("album");
    const durationInput = this._getEl("duration");
    if (!titleInput) return;

    const titleVal = titleInput.value.trim().toLowerCase();
    if (!titleVal) return;

    const artistVal = artistInput ? artistInput.value.trim().toLowerCase() : "";
    const pool = (this._artistCatalog || this._catalog).tracks || [];
    const match = pool.find((t) => {
      if ((t.title || "").toLowerCase() !== titleVal) return false;
      if (artistVal && (t.artist || "").toLowerCase() !== artistVal) return false;
      return true;
    });

    if (match) {
      if (artistInput && !artistInput.value.trim() && match.artist) {
        artistInput.value = match.artist;
      }
      if (albumInput && !albumInput.value.trim() && match.album) {
        albumInput.value = match.album;
      }
      if (durationInput && !durationInput.value.trim() && match.duration_sec) {
        durationInput.value = formatSeconds(match.duration_sec);
      }
    }
  }

  _setStatus(message, isError = false) {
    const statusEl = this._getEl("status");
    if (!statusEl) return;
    statusEl.textContent = message || "";
    statusEl.className = isError ? "status error" : "status success";
    if (message) {
      window.setTimeout(() => {
        if (statusEl.textContent === message) {
          statusEl.textContent = "";
          statusEl.className = "status";
        }
      }, 3500);
    }
  }

  async _handleSubmit(event) {
    event.preventDefault();
    if (!this._hass || this._saving) return;

    const artistInput = this._getEl("artist");
    const titleInput = this._getEl("title");
    const albumInput = this._getEl("album");
    const durationInput = this._getEl("duration");
    const sourceInput = this._getEl("source");
    const submitBtn = this._getEl("submit-btn");

    const title = titleInput?.value.trim() || "";
    if (!title) {
      this._setStatus("Bitte einen Titel eingeben.", true);
      titleInput?.focus();
      return;
    }

    const serviceData = {
      title,
      source_name: sourceInput?.value.trim() || this._config.default_source || "Manuell",
    };

    const artist = artistInput?.value.trim();
    if (artist) serviceData.artist = artist;

    const album = albumInput?.value.trim();
    if (album) serviceData.album = album;

    const durationSec = parseDurationToSeconds(durationInput?.value);
    if (durationSec) serviceData.duration_sec = durationSec;

    this._saving = true;
    if (submitBtn) submitBtn.disabled = true;

    try {
      await this._hass.callService("music_tracker", "log_play", serviceData);
      this._setStatus("Wiedergabe gespeichert!");

      if (titleInput) titleInput.value = "";
      if (durationInput) durationInput.value = "";
      if (!this._config.keep_artist) {
        if (artistInput) artistInput.value = "";
        if (albumInput) albumInput.value = "";
        this._artistCatalog = null;
      }

      await this._loadCatalog();
      if (this._config.keep_artist && artist) {
        await this._loadCatalog(artist);
      }
      titleInput?.focus();
    } catch (err) {
      this._setStatus(err?.message || "Fehler beim Speichern.", true);
    } finally {
      this._saving = false;
      if (submitBtn) submitBtn.disabled = false;
    }
  }

  _render() {
    if (this._rendered) return;
    this._rendered = true;

    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
        }
        ha-card {
          padding: 16px;
        }
        .header {
          display: flex;
          align-items: center;
          justify-content: space-between;
          margin-bottom: 12px;
        }
        .title {
          font-size: 1.15rem;
          font-weight: 600;
          color: var(--primary-text-color);
          margin: 0;
        }
        form {
          display: grid;
          gap: 10px;
        }
        .row-2 {
          display: grid;
          grid-template-columns: 1fr 1fr;
          gap: 10px;
        }
        @media (max-width: 480px) {
          .row-2 {
            grid-template-columns: 1fr;
          }
        }
        label {
          display: flex;
          flex-direction: column;
          gap: 4px;
          font-size: 0.82rem;
          color: var(--secondary-text-color);
        }
        input {
          box-sizing: border-box;
          width: 100%;
          padding: 8px 10px;
          border-radius: 8px;
          border: 1px solid var(--divider-color, rgba(127, 127, 127, 0.35));
          background: var(--card-background-color, transparent);
          color: var(--primary-text-color);
          font-size: 0.95rem;
          font-family: inherit;
        }
        input:focus {
          outline: 2px solid var(--primary-color);
          outline-offset: -1px;
        }
        .actions {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 12px;
          margin-top: 4px;
        }
        .status {
          font-size: 0.85rem;
          min-height: 1.2em;
        }
        .status.success {
          color: var(--success-color, #4caf50);
        }
        .status.error {
          color: var(--error-color, #f44336);
        }
        button {
          padding: 9px 18px;
          border: none;
          border-radius: 8px;
          background: var(--primary-color);
          color: var(--text-primary-color, #fff);
          font-size: 0.92rem;
          font-weight: 600;
          cursor: pointer;
          font-family: inherit;
        }
        button:disabled {
          opacity: 0.6;
          cursor: wait;
        }
      </style>
      <ha-card>
        <div class="header">
          <h2 id="card-title" class="title"></h2>
        </div>
        <form id="log-form" autocomplete="off">
          <label>
            Interpret
            <input id="artist" type="text" list="artist-options" placeholder="z. B. Pink Floyd" />
          </label>
          <label>
            Titel *
            <input id="title" type="text" list="title-options" placeholder="Songtitel oder Album komplett" required />
          </label>
          <div class="row-2">
            <label>
              Album
              <input id="album" type="text" list="album-options" placeholder="Optional" />
            </label>
            <label>
              Dauer (mm:ss oder Sek.)
              <input id="duration" type="text" placeholder="z. B. 4:15" />
            </label>
          </div>
          <label>
            Quelle
            <input id="source" type="text" placeholder="Plattenspieler" />
          </label>
          <div class="actions">
            <span id="status" class="status" role="status" aria-live="polite"></span>
            <button id="submit-btn" type="submit">Erfassen</button>
          </div>
          <datalist id="artist-options"></datalist>
          <datalist id="album-options"></datalist>
          <datalist id="title-options"></datalist>
        </form>
      </ha-card>
    `;

    this._getEl("log-form")?.addEventListener("submit", (e) => this._handleSubmit(e));
    this._getEl("artist")?.addEventListener("input", () => this._onArtistInput());
    this._getEl("title")?.addEventListener("input", () => this._onTitleInput());

    this._applyConfigToInputs();
    this._updateDatalists();
  }
}

class MusicTrackerCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._rendered = false;
  }

  setConfig(config) {
    this._config = { ...config };
    this._render();
    this._syncInputs();
  }

  _syncInputs() {
    const titleEl = this.shadowRoot?.getElementById("ed-title");
    const sourceEl = this.shadowRoot?.getElementById("ed-source");
    const keepEl = this.shadowRoot?.getElementById("ed-keep");
    if (titleEl) titleEl.value = this._config.title ?? "Musik erfassen";
    if (sourceEl) sourceEl.value = this._config.default_source ?? "Plattenspieler";
    if (keepEl) keepEl.checked = this._config.keep_artist !== false;
  }

  _emitChange() {
    const titleEl = this.shadowRoot?.getElementById("ed-title");
    const sourceEl = this.shadowRoot?.getElementById("ed-source");
    const keepEl = this.shadowRoot?.getElementById("ed-keep");

    const newConfig = {
      ...this._config,
      title: titleEl?.value ?? "Musik erfassen",
      default_source: sourceEl?.value ?? "Plattenspieler",
      keep_artist: Boolean(keepEl?.checked),
    };
    this.dispatchEvent(
      new CustomEvent("config-changed", {
        detail: { config: newConfig },
        bubbles: true,
        composed: true,
      })
    );
  }

  _render() {
    if (this._rendered) return;
    this._rendered = true;
    this.shadowRoot.innerHTML = `
      <style>
        .editor {
          display: grid;
          gap: 12px;
          padding: 8px 0;
        }
        label {
          display: flex;
          flex-direction: column;
          gap: 4px;
          font-size: 0.85rem;
        }
        label.inline {
          flex-direction: row;
          align-items: center;
          gap: 8px;
        }
        input[type="text"] {
          padding: 8px;
          border-radius: 6px;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--card-background-color, transparent);
          color: var(--primary-text-color);
        }
      </style>
      <div class="editor">
        <label>
          Kartentitel
          <input id="ed-title" type="text" />
        </label>
        <label>
          Standard-Quelle
          <input id="ed-source" type="text" />
        </label>
        <label class="inline">
          <input id="ed-keep" type="checkbox" />
          Interpret &amp; Album nach Speichern behalten
        </label>
      </div>
    `;
    this.shadowRoot.getElementById("ed-title")?.addEventListener("input", () => this._emitChange());
    this.shadowRoot.getElementById("ed-source")?.addEventListener("input", () => this._emitChange());
    this.shadowRoot.getElementById("ed-keep")?.addEventListener("change", () => this._emitChange());
  }
}

if (!customElements.get(CARD_TAG)) {
  customElements.define(CARD_TAG, MusicTrackerCard);
}
if (!customElements.get(EDITOR_TAG)) {
  customElements.define(EDITOR_TAG, MusicTrackerCardEditor);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === CARD_TAG)) {
  window.customCards.push({
    type: CARD_TAG,
    name: "Music Tracker",
    description: "Manuelle Song- und Album-Erfassung mit Autocomplete (z. B. für Plattenspieler).",
  });
}


const STATS_CARD_TAG = "music-tracker-stats-card";
const STATS_EDITOR_TAG = "music-tracker-stats-card-editor";

const PERIOD_LABELS = {
  today: "Heute",
  week: "Woche",
  month: "Monat",
  year: "Jahr",
  all: "Gesamt",
};

function formatMinutes(totalMinutes) {
  const mins = Math.round(Number(totalMinutes) || 0);
  if (mins < 60) return `${mins} min`;
  const hours = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem > 0 ? `${hours} h ${rem} min` : `${hours} h`;
}

class MusicTrackerStatsCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {
      title: "Musik-Statistiken",
      period: "month",
      limit: 5,
      show_period_selector: true,
      show_artists: true,
      show_tracks: true,
      show_albums: true,
      show_devices: true,
      show_areas: true,
    };
    this._activePeriod = "month";
    this._hass = null;
    this._stats = null;
    this._loading = false;
    this._lastTriggerKey = null;
    this._rendered = false;
  }

  static getStubConfig() {
    return {
      title: "Musik-Statistiken",
      period: "month",
      limit: 5,
      show_period_selector: true,
      show_artists: true,
      show_tracks: true,
      show_albums: true,
      show_devices: true,
      show_areas: true,
    };
  }

  static getConfigElement() {
    return document.createElement(STATS_EDITOR_TAG);
  }

  setConfig(config) {
    const validPeriods = Object.keys(PERIOD_LABELS);
    const period = validPeriods.includes(config?.period) ? config.period : "month";
    const rawLimit = Number(config?.limit);
    const limit = Number.isFinite(rawLimit) ? Math.min(25, Math.max(1, Math.round(rawLimit))) : 5;

    this._config = {
      title: config?.title ?? "Musik-Statistiken",
      period,
      limit,
      show_period_selector: config?.show_period_selector !== false,
      show_artists: config?.show_artists !== false,
      show_tracks: config?.show_tracks !== false,
      show_albums: config?.show_albums !== false,
      show_devices: config?.show_devices !== false,
      show_areas: config?.show_areas !== false,
    };
    this._activePeriod = period;
    this._render();
    this._updateHeader();
    if (this._hass) {
      this._fetchStats();
    }
  }

  set hass(hass) {
    this._hass = hass;
    if (!hass) return;

    const todayState = hass.states["sensor.music_tracker_plays_today"]?.state ?? "";
    const lastState = hass.states["sensor.music_tracker_last_played"]?.state ?? "";
    const triggerKey = `${todayState}|${lastState}`;

    if (this._lastTriggerKey !== triggerKey) {
      this._lastTriggerKey = triggerKey;
      this._fetchStats();
    }
  }

  getCardSize() {
    return 6;
  }

  async _fetchStats() {
    if (!this._hass || this._loading) return;
    this._loading = true;
    try {
      const res = await this._hass.callWS({
        type: "music_tracker/statistics",
        period: this._activePeriod,
        limit: this._config.limit,
      });
      this._stats = res;
      this._renderStats();
    } catch (err) {
      console.warn("Music Tracker stats fetch failed:", err);
    } finally {
      this._loading = false;
    }
  }

  _updateHeader() {
    const titleEl = this.shadowRoot?.getElementById("stats-title");
    if (titleEl) {
      titleEl.textContent = this._config.title;
    }

    const tabsEl = this.shadowRoot?.getElementById("period-tabs");
    if (tabsEl) {
      tabsEl.style.display = this._config.show_period_selector ? "flex" : "none";
      for (const btn of tabsEl.querySelectorAll("button")) {
        btn.classList.toggle("active", btn.dataset.period === this._activePeriod);
      }
    }
  }

  _buildRankedSection(title, items, labelFn, subLabelFn) {
    if (!items || items.length === 0) return null;
    const maxPlays = Math.max(...items.map((item) => item.plays || 0), 1);

    const section = document.createElement("div");
    section.className = "section";

    const heading = document.createElement("h3");
    heading.className = "section-title";
    heading.textContent = title;
    section.appendChild(heading);

    const list = document.createElement("div");
    list.className = "ranked-list";

    items.forEach((item, index) => {
      const row = document.createElement("div");
      row.className = "ranked-item";

      const rowTop = document.createElement("div");
      rowTop.className = "ranked-top";

      const labelWrap = document.createElement("span");
      labelWrap.className = "ranked-label";
      const rankSpan = document.createElement("span");
      rankSpan.className = "rank";
      rankSpan.textContent = `${index + 1}.`;
      const nameSpan = document.createElement("span");
      nameSpan.className = "name";
      nameSpan.textContent = labelFn(item);
      labelWrap.appendChild(rankSpan);
      labelWrap.appendChild(nameSpan);

      if (subLabelFn) {
        const subText = subLabelFn(item);
        if (subText) {
          const subSpan = document.createElement("span");
          subSpan.className = "sub";
          subSpan.textContent = subText;
          labelWrap.appendChild(subSpan);
        }
      }

      const countSpan = document.createElement("span");
      countSpan.className = "count";
      countSpan.textContent = `${item.plays}`;

      rowTop.appendChild(labelWrap);
      rowTop.appendChild(countSpan);

      const barBg = document.createElement("div");
      barBg.className = "bar-bg";
      const barFill = document.createElement("div");
      barFill.className = "bar-fill";
      barFill.style.width = `${Math.max(4, Math.round(((item.plays || 0) / maxPlays) * 100))}%`;
      barBg.appendChild(barFill);

      row.appendChild(rowTop);
      row.appendChild(barBg);
      list.appendChild(row);
    });

    section.appendChild(list);
    return section;
  }

  _renderStats() {
    this._updateHeader();
    const body = this.shadowRoot?.getElementById("stats-body");
    if (!body || !this._stats) return;

    const fragment = document.createDocumentFragment();

    const kpis = document.createElement("div");
    kpis.className = "kpis";

    const playsBox = document.createElement("div");
    playsBox.className = "kpi";
    const playsVal = document.createElement("div");
    playsVal.className = "kpi-value";
    playsVal.textContent = String(this._stats.play_count ?? 0);
    const playsLbl = document.createElement("div");
    playsLbl.className = "kpi-label";
    playsLbl.textContent = `Songs (${PERIOD_LABELS[this._activePeriod] || this._activePeriod})`;
    playsBox.appendChild(playsVal);
    playsBox.appendChild(playsLbl);

    const minsBox = document.createElement("div");
    minsBox.className = "kpi";
    const minsVal = document.createElement("div");
    minsVal.className = "kpi-value";
    minsVal.textContent = formatMinutes(this._stats.total_minutes);
    const minsLbl = document.createElement("div");
    minsLbl.className = "kpi-label";
    minsLbl.textContent = "Hörzeit";
    minsBox.appendChild(minsVal);
    minsBox.appendChild(minsLbl);

    kpis.appendChild(playsBox);
    kpis.appendChild(minsBox);
    fragment.appendChild(kpis);

    if ((this._stats.play_count ?? 0) === 0) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "Für diesen Zeitraum liegen noch keine Einträge vor.";
      fragment.appendChild(empty);
      body.replaceChildren(fragment);
      return;
    }

    const sections = [];
    if (this._config.show_artists) {
      sections.push(
        this._buildRankedSection(
          "Top-Künstler",
          this._stats.top_artists,
          (i) => i.artist,
          (i) => (i.minutes ? `(${formatMinutes(i.minutes)})` : null)
        )
      );
    }
    if (this._config.show_tracks) {
      sections.push(
        this._buildRankedSection(
          "Top-Songs",
          this._stats.top_tracks,
          (i) => i.title,
          (i) => (i.artist ? `· ${i.artist}` : null)
        )
      );
    }
    if (this._config.show_albums) {
      sections.push(
        this._buildRankedSection(
          "Top-Alben",
          this._stats.top_albums,
          (i) => i.album,
          (i) => (i.artist ? `· ${i.artist}` : null)
        )
      );
    }
    if (this._config.show_devices) {
      sections.push(
        this._buildRankedSection(
          "Top-Geräte",
          this._stats.top_devices,
          (i) => i.device || i.entity_id,
          null
        )
      );
    }
    if (this._config.show_areas) {
      sections.push(
        this._buildRankedSection(
          "Top-Räume",
          this._stats.top_areas,
          (i) => i.area,
          null
        )
      );
    }

    const grid = document.createElement("div");
    grid.className = "sections-grid";
    for (const sec of sections) {
      if (sec) grid.appendChild(sec);
    }
    fragment.appendChild(grid);
    body.replaceChildren(fragment);
  }

  _render() {
    if (this._rendered) return;
    this._rendered = true;

    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
        }
        ha-card {
          padding: 16px;
        }
        .header {
          display: flex;
          flex-wrap: wrap;
          align-items: center;
          justify-content: space-between;
          gap: 10px;
          margin-bottom: 14px;
        }
        .title {
          font-size: 1.15rem;
          font-weight: 600;
          color: var(--primary-text-color);
          margin: 0;
        }
        .tabs {
          display: flex;
          flex-wrap: wrap;
          gap: 6px;
        }
        .tabs button {
          padding: 4px 10px;
          border-radius: 999px;
          border: 1px solid var(--divider-color, rgba(127, 127, 127, 0.35));
          background: transparent;
          color: var(--secondary-text-color);
          font-size: 0.78rem;
          font-family: inherit;
          cursor: pointer;
        }
        .tabs button.active {
          background: var(--primary-color);
          border-color: var(--primary-color);
          color: var(--text-primary-color, #fff);
          font-weight: 600;
        }
        .kpis {
          display: grid;
          grid-template-columns: 1fr 1fr;
          gap: 10px;
          margin-bottom: 14px;
        }
        .kpi {
          padding: 10px 12px;
          border-radius: 10px;
          background: var(--secondary-background-color, rgba(127, 127, 127, 0.08));
        }
        .kpi-value {
          font-size: 1.35rem;
          font-weight: 700;
          color: var(--primary-text-color);
        }
        .kpi-label {
          font-size: 0.78rem;
          color: var(--secondary-text-color);
          margin-top: 2px;
        }
        .sections-grid {
          display: grid;
          gap: 14px;
        }
        .section-title {
          margin: 0 0 8px 0;
          font-size: 0.85rem;
          font-weight: 600;
          text-transform: uppercase;
          letter-spacing: 0.04em;
          color: var(--secondary-text-color);
        }
        .ranked-list {
          display: grid;
          gap: 7px;
        }
        .ranked-top {
          display: flex;
          align-items: baseline;
          justify-content: space-between;
          gap: 8px;
          font-size: 0.88rem;
          margin-bottom: 3px;
        }
        .ranked-label {
          display: flex;
          align-items: baseline;
          gap: 5px;
          min-width: 0;
          overflow: hidden;
        }
        .rank {
          color: var(--secondary-text-color);
          font-size: 0.8rem;
          flex-shrink: 0;
        }
        .name {
          color: var(--primary-text-color);
          font-weight: 500;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .sub {
          color: var(--secondary-text-color);
          font-size: 0.8rem;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .count {
          color: var(--primary-text-color);
          font-weight: 600;
          font-size: 0.85rem;
          flex-shrink: 0;
        }
        .bar-bg {
          height: 5px;
          border-radius: 999px;
          background: var(--divider-color, rgba(127, 127, 127, 0.2));
          overflow: hidden;
        }
        .bar-fill {
          height: 100%;
          border-radius: 999px;
          background: var(--primary-color);
        }
        .empty {
          margin: 8px 0 0 0;
          font-size: 0.88rem;
          color: var(--secondary-text-color);
        }
      </style>
      <ha-card>
        <div class="header">
          <h2 id="stats-title" class="title"></h2>
          <div id="period-tabs" class="tabs">
            ${Object.entries(PERIOD_LABELS)
              .map(
                ([key, label]) =>
                  `<button type="button" data-period="${key}">${label}</button>`
              )
              .join("")}
          </div>
        </div>
        <div id="stats-body"></div>
      </ha-card>
    `;

    this.shadowRoot.getElementById("period-tabs")?.addEventListener("click", (e) => {
      const btn = e.target?.closest?.("button[data-period]");
      if (!btn) return;
      const period = btn.dataset.period;
      if (period && period !== this._activePeriod) {
        this._activePeriod = period;
        this._updateHeader();
        this._fetchStats();
      }
    });

    this._updateHeader();
  }
}

class MusicTrackerStatsCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._rendered = false;
  }

  setConfig(config) {
    this._config = { ...config };
    this._render();
    this._syncInputs();
  }

  _syncInputs() {
    const get = (id) => this.shadowRoot?.getElementById(id);
    if (get("ed-title")) get("ed-title").value = this._config.title ?? "Musik-Statistiken";
    if (get("ed-period")) get("ed-period").value = this._config.period ?? "month";
    if (get("ed-limit")) get("ed-limit").value = String(this._config.limit ?? 5);
    if (get("ed-selector")) get("ed-selector").checked = this._config.show_period_selector !== false;
    if (get("ed-artists")) get("ed-artists").checked = this._config.show_artists !== false;
    if (get("ed-tracks")) get("ed-tracks").checked = this._config.show_tracks !== false;
    if (get("ed-albums")) get("ed-albums").checked = this._config.show_albums !== false;
    if (get("ed-devices")) get("ed-devices").checked = this._config.show_devices !== false;
    if (get("ed-areas")) get("ed-areas").checked = this._config.show_areas !== false;
  }

  _emitChange() {
    const get = (id) => this.shadowRoot?.getElementById(id);
    const rawLimit = Number(get("ed-limit")?.value);
    const limit = Number.isFinite(rawLimit) ? Math.min(25, Math.max(1, Math.round(rawLimit))) : 5;

    const newConfig = {
      ...this._config,
      title: get("ed-title")?.value ?? "Musik-Statistiken",
      period: get("ed-period")?.value ?? "month",
      limit,
      show_period_selector: Boolean(get("ed-selector")?.checked),
      show_artists: Boolean(get("ed-artists")?.checked),
      show_tracks: Boolean(get("ed-tracks")?.checked),
      show_albums: Boolean(get("ed-albums")?.checked),
      show_devices: Boolean(get("ed-devices")?.checked),
      show_areas: Boolean(get("ed-areas")?.checked),
    };
    this.dispatchEvent(
      new CustomEvent("config-changed", {
        detail: { config: newConfig },
        bubbles: true,
        composed: true,
      })
    );
  }

  _render() {
    if (this._rendered) return;
    this._rendered = true;
    this.shadowRoot.innerHTML = `
      <style>
        .editor {
          display: grid;
          gap: 10px;
          padding: 8px 0;
        }
        label {
          display: flex;
          flex-direction: column;
          gap: 4px;
          font-size: 0.85rem;
        }
        label.inline {
          flex-direction: row;
          align-items: center;
          gap: 8px;
        }
        input[type="text"],
        input[type="number"],
        select {
          padding: 8px;
          border-radius: 6px;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--card-background-color, transparent);
          color: var(--primary-text-color);
        }
      </style>
      <div class="editor">
        <label>
          Kartentitel
          <input id="ed-title" type="text" />
        </label>
        <label>
          Standard-Zeitraum
          <select id="ed-period">
            <option value="today">Heute</option>
            <option value="week">Woche</option>
            <option value="month">Monat</option>
            <option value="year">Jahr</option>
            <option value="all">Gesamt</option>
          </select>
        </label>
        <label>
          Einträge pro Top-Liste (1–25)
          <input id="ed-limit" type="number" min="1" max="25" />
        </label>
        <label class="inline"><input id="ed-selector" type="checkbox" /> Zeitraum-Umschalter anzeigen</label>
        <label class="inline"><input id="ed-artists" type="checkbox" /> Top-Künstler anzeigen</label>
        <label class="inline"><input id="ed-tracks" type="checkbox" /> Top-Songs anzeigen</label>
        <label class="inline"><input id="ed-albums" type="checkbox" /> Top-Alben anzeigen</label>
        <label class="inline"><input id="ed-devices" type="checkbox" /> Top-Geräte anzeigen</label>
        <label class="inline"><input id="ed-areas" type="checkbox" /> Top-Räume anzeigen</label>
      </div>
    `;
    this.shadowRoot.querySelectorAll("input, select").forEach((el) => {
      const eventName = el.type === "checkbox" || el.tagName === "SELECT" ? "change" : "input";
      el.addEventListener(eventName, () => this._emitChange());
    });
  }
}

if (!customElements.get(STATS_CARD_TAG)) {
  customElements.define(STATS_CARD_TAG, MusicTrackerStatsCard);
}
if (!customElements.get(STATS_EDITOR_TAG)) {
  customElements.define(STATS_EDITOR_TAG, MusicTrackerStatsCardEditor);
}

if (!window.customCards.some((card) => card.type === STATS_CARD_TAG)) {
  window.customCards.push({
    type: STATS_CARD_TAG,
    name: "Music Tracker Statistiken",
    description: "Konfigurierbare Statistik-Karte für verschiedene Zeiträume (Top-Künstler, Songs, Alben, Geräte & Räume).",
  });
}
