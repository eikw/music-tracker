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

      const labelText = labelFn(item) ?? "";
      const subText = subLabelFn ? subLabelFn(item) : null;

      const labelWrap = document.createElement("span");
      labelWrap.className = "ranked-label";
      labelWrap.title = subText ? `${labelText} ${subText}` : labelText;
      const rankSpan = document.createElement("span");
      rankSpan.className = "rank";
      rankSpan.textContent = `${index + 1}.`;
      const nameSpan = document.createElement("span");
      nameSpan.className = "name";
      nameSpan.textContent = labelText;
      labelWrap.appendChild(rankSpan);
      labelWrap.appendChild(nameSpan);

      let subSpan = null;
      if (subText) {
        subSpan = document.createElement("span");
        subSpan.className = "sub";
        subSpan.textContent = subText;
        labelWrap.appendChild(subSpan);
      }

      labelWrap.addEventListener("click", () => {
        const isTruncated =
          nameSpan.scrollWidth > nameSpan.clientWidth ||
          (subSpan !== null && subSpan.scrollWidth > subSpan.clientWidth);
        if (isTruncated || labelWrap.classList.contains("expanded")) {
          labelWrap.classList.toggle("expanded");
        }
      });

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
          grid-template-columns: minmax(0, 1fr);
          gap: 14px;
        }
        .section {
          min-width: 0;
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
          grid-template-columns: minmax(0, 1fr);
          gap: 7px;
        }
        .ranked-item {
          min-width: 0;
        }
        .ranked-top {
          display: flex;
          align-items: baseline;
          justify-content: space-between;
          gap: 8px;
          min-width: 0;
          font-size: 0.88rem;
          margin-bottom: 3px;
        }
        .ranked-label {
          display: flex;
          align-items: baseline;
          gap: 5px;
          min-width: 0;
          overflow: hidden;
          cursor: pointer;
        }
        .ranked-label.expanded {
          flex-wrap: wrap;
        }
        .ranked-label.expanded .name,
        .ranked-label.expanded .sub {
          white-space: normal;
          overflow: visible;
          text-overflow: clip;
          word-break: break-word;
        }
        .rank {
          color: var(--secondary-text-color);
          font-size: 0.8rem;
          flex-shrink: 0;
        }
        .name {
          color: var(--primary-text-color);
          font-weight: 500;
          min-width: 0;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .sub {
          color: var(--secondary-text-color);
          font-size: 0.8rem;
          min-width: 0;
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

const LOG_CARD_TAG = "music-tracker-log-card";
const LOG_EDITOR_TAG = "music-tracker-log-card-editor";

function formatLocalDateTime(isoStr) {
  if (!isoStr) return "";
  const dt = new Date(isoStr);
  if (Number.isNaN(dt.getTime())) return isoStr;
  return dt.toLocaleString("de-DE", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function toLocalDateTimeInput(isoStr) {
  if (!isoStr) return "";
  const dt = new Date(isoStr);
  if (Number.isNaN(dt.getTime())) return "";
  const pad = (n) => String(n).padStart(2, "0");
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

class MusicTrackerLogCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {
      title: "Wiedergabe-Verlauf",
      limit: 15,
    };
    this._hass = null;
    this._plays = [];
    this._total = 0;
    this._offset = 0;
    this._search = "";
    this._onlyReview = false;
    this._reviewCount = 0;
    this._musicbrainzEnabled = false;
    this._searchTimer = null;
    this._editingId = null;
    this._confirmDeleteId = null;
    this._confirmDeleteFlagged = false;
    this._loading = false;
    this._busy = false;
    this._lastTriggerKey = null;
    this._rendered = false;
  }

  static getStubConfig() {
    return {
      title: "Wiedergabe-Verlauf",
      limit: 15,
    };
  }

  static getConfigElement() {
    return document.createElement(LOG_EDITOR_TAG);
  }

  setConfig(config) {
    const rawLimit = Number(config?.limit);
    const limit = Number.isFinite(rawLimit)
      ? Math.min(100, Math.max(5, Math.round(rawLimit)))
      : 15;
    this._config = {
      title: config?.title ?? "Wiedergabe-Verlauf",
      limit,
    };
    this._offset = 0;
    this._render();
    this._updateHeader();
    if (this._hass) {
      this._fetchPlays();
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
      this._fetchPlays();
    }
  }

  getCardSize() {
    return 6;
  }

  _getEl(id) {
    return this.shadowRoot?.getElementById(id) || null;
  }

  _setStatus(message, isError = false) {
    const el = this._getEl("log-status");
    if (!el) return;
    el.textContent = message || "";
    el.className = isError ? "status error" : "status success";
    if (message) {
      window.setTimeout(() => {
        if (el.textContent === message) {
          el.textContent = "";
          el.className = "status";
        }
      }, 3500);
    }
  }

  _updateHeader() {
    const titleEl = this._getEl("log-title");
    if (titleEl) {
      titleEl.textContent = this._config.title;
    }
    this._updateFilterButton();
  }

  _updateFilterButton() {
    const btn = this._getEl("log-review-filter");
    if (!btn) return;
    btn.classList.toggle("active", this._onlyReview);
    btn.setAttribute("aria-pressed", this._onlyReview ? "true" : "false");
    btn.textContent =
      this._reviewCount > 0 ? `⚠ Prüfen (${this._reviewCount})` : "⚠ Prüfen";
  }

  async _fetchPlays() {
    if (!this._hass || this._loading) return;
    this._loading = true;
    try {
      const payload = {
        type: "music_tracker/plays",
        limit: this._config.limit,
        offset: this._offset,
      };
      if (this._search.trim()) {
        payload.search = this._search.trim();
      }
      if (this._onlyReview) {
        payload.needs_review_only = true;
      }
      const res = await this._hass.callWS(payload);
      this._plays = res?.plays || [];
      this._total = Number(res?.total || 0);
      this._reviewCount = Number(res?.review_count ?? 0);
      this._musicbrainzEnabled = Boolean(res?.musicbrainz_enabled);
      this._updateFilterButton();
      this._renderList();
    } catch (err) {
      console.warn("Music Tracker plays fetch failed:", err);
      this._setStatus(err?.message || "Fehler beim Laden des Verlaufs.", true);
    } finally {
      this._loading = false;
    }
  }

  async _saveEdit(playId, formEl) {
    if (!this._hass || this._busy) return;
    const titleVal = formEl.querySelector('[data-field="title"]')?.value.trim() || "";
    if (!titleVal) {
      this._setStatus("Bitte einen Titel eingeben.", true);
      return;
    }

    const artistVal = formEl.querySelector('[data-field="artist"]')?.value.trim() || null;
    const featuredVal = formEl.querySelector('[data-field="featured"]')?.value.trim() || null;
    const albumVal = formEl.querySelector('[data-field="album"]')?.value.trim() || null;
    const durationRaw = formEl.querySelector('[data-field="duration"]')?.value.trim() || "";
    const durationSec = durationRaw ? parseDurationToSeconds(durationRaw) : null;
    if (durationRaw && durationSec === null) {
      this._setStatus("Ungültige Dauer (z. B. 3:45 oder 225).", true);
      return;
    }
    const sourceVal = formEl.querySelector('[data-field="source"]')?.value.trim() || null;
    const unsplitArtist = Boolean(
      formEl.querySelector('[data-field="unsplit_artist"]')?.checked
    );
    const playedAtRaw = formEl.querySelector('[data-field="played_at"]')?.value || "";
    let playedAtIso = null;
    if (playedAtRaw) {
      const dt = new Date(playedAtRaw);
      if (Number.isNaN(dt.getTime())) {
        this._setStatus("Ungültiges Datum/Uhrzeit.", true);
        return;
      }
      playedAtIso = dt.toISOString();
    }

    this._busy = true;
    try {
      await this._hass.callWS({
        type: "music_tracker/update_play",
        play_id: playId,
        title: titleVal,
        artist: artistVal,
        featured: featuredVal,
        album: albumVal,
        duration_sec: durationSec,
        source_app: sourceVal,
        played_at: playedAtIso,
        unsplit_artist: unsplitArtist,
      });
      this._editingId = null;
      this._setStatus("Eintrag aktualisiert.");
      await this._fetchPlays();
    } catch (err) {
      this._setStatus(err?.message || "Fehler beim Aktualisieren.", true);
    } finally {
      this._busy = false;
    }
  }

  async _verifyPlay(playId) {
    if (!this._hass || this._busy) return;
    this._busy = true;
    try {
      await this._hass.callWS({
        type: "music_tracker/verify_play",
        play_id: playId,
      });
      if (this._editingId === playId) {
        this._editingId = null;
      }
      this._setStatus("Eintrag bestätigt.");
      await this._fetchPlays();
    } catch (err) {
      this._setStatus(err?.message || "Fehler beim Bestätigen.", true);
    } finally {
      this._busy = false;
    }
  }

  async _deleteFlaggedPlays() {
    if (!this._hass || this._busy) return;
    this._busy = true;
    try {
      const res = await this._hass.callWS({
        type: "music_tracker/delete_flagged_plays",
      });
      this._confirmDeleteFlagged = false;
      this._editingId = null;
      this._confirmDeleteId = null;
      this._offset = 0;
      const count = Number(res?.deleted_count ?? 0);
      this._setStatus(`${count} geflaggte Einträge gelöscht.`);
      await this._fetchPlays();
    } catch (err) {
      this._setStatus(err?.message || "Fehler beim Löschen.", true);
    } finally {
      this._busy = false;
    }
  }

  async _exportPlays(format) {
    if (!this._hass || this._busy) return;
    this._busy = true;
    try {
      const payload = {
        type: "music_tracker/export_plays",
        format,
        needs_review_only: this._onlyReview,
      };
      if (this._search.trim()) {
        payload.search = this._search.trim();
      }
      const res = await this._hass.callWS(payload);
      const content = res?.content ?? "";
      const filename = res?.filename || `music-tracker-export.${format}`;
      const mime = format === "json" ? "application/json;charset=utf-8" : "text/csv;charset=utf-8";
      const blob = new Blob([content], { type: mime });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      this._setStatus(`${Number(res?.count ?? 0)} Einträge als ${format.toUpperCase()} exportiert.`);
    } catch (err) {
      this._setStatus(err?.message || "Fehler beim Export.", true);
    } finally {
      this._busy = false;
    }
  }

  async _backfillMusicBrainz() {
    if (!this._hass || this._busy) return;
    this._busy = true;
    try {
      const res = await this._hass.callWS({
        type: "music_tracker/backfill_musicbrainz",
        limit: 50,
      });
      const queued = Number(res?.queued ?? 0);
      if (queued > 0) {
        this._setStatus(`${queued} Songs für MusicBrainz-Abgleich eingereiht.`);
        window.setTimeout(() => this._fetchPlays(), 2500);
      } else {
        this._setStatus("Alle vorhandenen Songs sind bereits abgeglichen.");
        await this._fetchPlays();
      }
    } catch (err) {
      this._setStatus(err?.message || "Fehler beim MusicBrainz-Backfill.", true);
    } finally {
      this._busy = false;
    }
  }

  async _deletePlay(playId, { ignoreSource = false, ignoreArtist = false } = {}) {
    if (!this._hass || this._busy) return;
    this._busy = true;
    try {
      const res = await this._hass.callWS({
        type: "music_tracker/delete_play",
        play_id: playId,
        ignore_source: ignoreSource,
        ignore_artist: ignoreArtist,
      });
      this._confirmDeleteId = null;
      if (this._editingId === playId) {
        this._editingId = null;
      }
      if (this._plays.length === 1 && this._offset > 0) {
        this._offset = Math.max(0, this._offset - this._config.limit);
      }
      const ignored = [res?.ignored_source, res?.ignored_artist].filter(Boolean);
      this._setStatus(
        ignored.length
          ? `Eintrag gelöscht (ignoriert: ${ignored.join(", ")}).`
          : "Eintrag gelöscht."
      );
      await this._fetchPlays();
    } catch (err) {
      this._setStatus(err?.message || "Fehler beim Löschen.", true);
    } finally {
      this._busy = false;
    }
  }

  _buildDeleteConfirm(entry) {
    const box = document.createElement("div");
    box.className = "delete-confirm-box";

    const checks = document.createElement("div");
    checks.className = "delete-confirm-checks";

    let sourceCb = null;
    if (entry.source_app) {
      const lbl = document.createElement("label");
      lbl.className = "edit-checkbox";
      sourceCb = document.createElement("input");
      sourceCb.type = "checkbox";
      const txt = document.createElement("span");
      txt.textContent = `App „${entry.source_app}“ zukünftig ignorieren`;
      lbl.append(sourceCb, txt);
      checks.appendChild(lbl);
    }

    let artistCb = null;
    if (entry.artist) {
      const lbl = document.createElement("label");
      lbl.className = "edit-checkbox";
      artistCb = document.createElement("input");
      artistCb.type = "checkbox";
      const txt = document.createElement("span");
      txt.textContent = `Kanal/Artist „${entry.artist}“ zukünftig ignorieren`;
      lbl.append(artistCb, txt);
      checks.appendChild(lbl);
    }

    if (checks.childElementCount > 0) {
      box.appendChild(checks);
    }

    const actions = document.createElement("div");
    actions.className = "delete-confirm-actions";

    const confirmBtn = document.createElement("button");
    confirmBtn.type = "button";
    confirmBtn.className = "btn btn-danger";
    confirmBtn.textContent = "Löschen?";
    confirmBtn.addEventListener("click", () =>
      this._deletePlay(entry.id, {
        ignoreSource: Boolean(sourceCb?.checked),
        ignoreArtist: Boolean(artistCb?.checked),
      })
    );

    const cancelDelBtn = document.createElement("button");
    cancelDelBtn.type = "button";
    cancelDelBtn.className = "btn";
    cancelDelBtn.textContent = "Nein";
    cancelDelBtn.addEventListener("click", () => {
      this._confirmDeleteId = null;
      this._renderList();
    });

    actions.append(confirmBtn, cancelDelBtn);
    box.appendChild(actions);
    return box;
  }

  _buildEditForm(entry) {
    const form = document.createElement("div");
    form.className = "edit-form";

    const mkInput = (labelText, field, value, type = "text", placeholder = "") => {
      const wrap = document.createElement("label");
      wrap.className = "edit-field";
      const lbl = document.createElement("span");
      lbl.textContent = labelText;
      const inp = document.createElement("input");
      inp.type = type;
      inp.dataset.field = field;
      inp.value = value ?? "";
      if (placeholder) inp.placeholder = placeholder;
      wrap.appendChild(lbl);
      wrap.appendChild(inp);
      return wrap;
    };

    const grid = document.createElement("div");
    grid.className = "edit-grid";
    const initialArtist =
      entry.needs_review && entry.artist && entry.artist !== entry.primary_artist
        ? entry.artist
        : (entry.primary_artist ?? entry.artist ?? "");
    grid.appendChild(mkInput("Titel *", "title", entry.title));
    const artistWrap = mkInput("Interpret", "artist", initialArtist);
    grid.appendChild(artistWrap);
    grid.appendChild(mkInput("Feature / Gast", "featured", entry.featured || "", "text", "z. B. Apache 207"));
    grid.appendChild(mkInput("Album", "album", entry.album || ""));
    grid.appendChild(
      mkInput("Dauer (mm:ss oder s)", "duration", formatSeconds(entry.duration_sec), "text", "z. B. 3:45")
    );
    grid.appendChild(mkInput("Quelle", "source", entry.source_app || ""));
    grid.appendChild(
      mkInput("Gespielt am", "played_at", toLocalDateTimeInput(entry.played_at), "datetime-local")
    );
    form.appendChild(grid);

    const unsplitWrap = document.createElement("label");
    unsplitWrap.className = "edit-checkbox";
    const unsplitInput = document.createElement("input");
    unsplitInput.type = "checkbox";
    unsplitInput.dataset.field = "unsplit_artist";
    unsplitInput.checked = Boolean(
      entry.needs_review && entry.artist && entry.artist !== entry.primary_artist
    );
    const unsplitText = document.createElement("span");
    unsplitText.textContent = "Interpret nicht aufteilen (als einzelnen Künstler speichern)";
    unsplitWrap.appendChild(unsplitInput);
    unsplitWrap.appendChild(unsplitText);
    form.appendChild(unsplitWrap);

    let unsplitTouched = false;
    unsplitInput.addEventListener("change", () => {
      unsplitTouched = true;
    });
    const artistInput = artistWrap.querySelector("input");
    if (artistInput) {
      artistInput.addEventListener("input", () => {
        if (unsplitTouched) return;
        const val = artistInput.value.trim();
        if (val !== initialArtist && /(?:\s&\s|\sand\s|\sund\s)/i.test(val)) {
          unsplitInput.checked = true;
        }
      });
    }

    const actions = document.createElement("div");
    actions.className = "edit-actions";

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-primary";
    saveBtn.textContent = "Speichern";
    saveBtn.addEventListener("click", () => this._saveEdit(entry.id, form));

    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn";
    cancelBtn.textContent = "Abbrechen";
    cancelBtn.addEventListener("click", () => {
      this._editingId = null;
      this._renderList();
    });

    actions.appendChild(saveBtn);
    actions.appendChild(cancelBtn);
    form.appendChild(actions);
    return form;
  }

  _renderReviewBar() {
    const barEl = this._getEl("log-review-bar");
    if (!barEl) return;
    if (!this._onlyReview || this._reviewCount <= 0) {
      barEl.replaceChildren();
      barEl.style.display = "none";
      this._confirmDeleteFlagged = false;
      return;
    }

    barEl.style.display = "flex";
    const info = document.createElement("span");
    info.className = "review-bar-info";
    info.textContent = `${this._reviewCount} Einträge warten auf Prüfung`;

    const actions = document.createElement("div");
    actions.className = "review-bar-actions";

    if (this._confirmDeleteFlagged) {
      const confirmBtn = document.createElement("button");
      confirmBtn.type = "button";
      confirmBtn.className = "btn btn-danger";
      confirmBtn.textContent = `Wirklich alle ${this._reviewCount} löschen?`;
      confirmBtn.addEventListener("click", () => this._deleteFlaggedPlays());

      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn";
      cancelBtn.textContent = "Abbrechen";
      cancelBtn.addEventListener("click", () => {
        this._confirmDeleteFlagged = false;
        this._renderReviewBar();
      });
      actions.append(confirmBtn, cancelBtn);
    } else {
      const delAllBtn = document.createElement("button");
      delAllBtn.type = "button";
      delAllBtn.className = "btn btn-danger";
      delAllBtn.textContent = "Alle geflaggten löschen";
      delAllBtn.addEventListener("click", () => {
        this._confirmDeleteFlagged = true;
        this._renderReviewBar();
      });
      actions.appendChild(delAllBtn);
    }

    barEl.replaceChildren(info, actions);
  }

  _renderList() {
    const listEl = this._getEl("log-list");
    const pagerEl = this._getEl("log-pager");
    if (!listEl || !pagerEl) return;

    this._renderReviewBar();

    if (this._plays.length === 0) {
      const empty = document.createElement("p");
      empty.className = "empty";
      if (this._onlyReview && !this._search.trim()) {
        empty.textContent = "Keine prüfwürdigen Einträge vorhanden.";
      } else if (this._search.trim()) {
        empty.textContent = "Keine passenden Einträge gefunden.";
      } else {
        empty.textContent = "Noch keine Einträge im Verlauf.";
      }
      listEl.replaceChildren(empty);
      pagerEl.replaceChildren();
      return;
    }

    const frag = document.createDocumentFragment();
    for (const entry of this._plays) {
      const card = document.createElement("div");
      card.className = entry.needs_review ? "log-item needs-review" : "log-item";

      const mainRow = document.createElement("div");
      mainRow.className = "log-main";

      const info = document.createElement("div");
      info.className = "log-info";

      const titleLine = document.createElement("div");
      titleLine.className = "log-title-line";
      const titleSpan = document.createElement("span");
      titleSpan.className = "track-title";
      titleSpan.textContent = entry.title;
      titleLine.appendChild(titleSpan);
      if (entry.artist) {
        const artistSpan = document.createElement("span");
        artistSpan.className = "track-artist";
        artistSpan.textContent = ` · ${entry.artist}`;
        titleLine.appendChild(artistSpan);
      }
      if (entry.needs_review) {
        const badge = document.createElement("span");
        badge.className = "review-badge";
        const pct = Math.round((entry.parse_confidence ?? 0) * 100);
        badge.textContent = `⚠ Prüfen (${pct}%)`;
        badge.title =
          "Geringe Parsing-Wahrscheinlichkeit – Eintrag wird in Statistiken ignoriert, bis er bearbeitet wurde.";
        titleLine.appendChild(badge);
      }
      info.appendChild(titleLine);

      const metaParts = [formatLocalDateTime(entry.played_at)];
      if (entry.album) metaParts.push(entry.album);
      if (entry.duration_sec) metaParts.push(formatSeconds(entry.duration_sec));
      const sourceLabel = entry.source_app || entry.device_name || entry.entity_id;
      if (sourceLabel) metaParts.push(sourceLabel);

      const metaLine = document.createElement("div");
      metaLine.className = "log-meta";
      metaLine.textContent = metaParts.join(" · ");
      info.appendChild(metaLine);

      const mb = entry.musicbrainz;
      if (mb && mb.status === "matched") {
        const mbRow = document.createElement("div");
        mbRow.className = "log-mb-row";
        const addChip = (text, extraClass = "") => {
          const chip = document.createElement("span");
          chip.className = extraClass ? `mb-chip ${extraClass}` : "mb-chip";
          chip.textContent = text;
          mbRow.appendChild(chip);
        };
        if (mb.release_year || mb.release_type) {
          const relParts = [];
          if (mb.release_year) relParts.push(String(mb.release_year));
          if (mb.release_type) relParts.push(mb.release_type);
          addChip(relParts.join(" · "));
        }
        if (mb.artist_country || mb.artist_type) {
          const artParts = [];
          if (mb.artist_country) artParts.push(mb.artist_country);
          if (mb.artist_type) artParts.push(mb.artist_type);
          addChip(artParts.join(" · "));
        }
        if (Array.isArray(mb.genres) && mb.genres.length > 0) {
          for (const g of mb.genres.slice(0, 3)) {
            addChip(g, "mb-genre");
          }
        }
        if (mb.recording_mbid) {
          const link = document.createElement("a");
          link.className = "mb-chip mb-chip-link";
          link.href = `https://musicbrainz.org/recording/${encodeURIComponent(mb.recording_mbid)}`;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = mb.match_score ? `MB (${mb.match_score}%)` : "MB";
          link.title = mb.mb_album
            ? `MusicBrainz: ${mb.mb_artist || ""} – ${mb.mb_title || ""} (${mb.mb_album})`
            : "Auf MusicBrainz öffnen";
          mbRow.appendChild(link);
        }
        if (mbRow.childElementCount > 0) {
          info.appendChild(mbRow);
        }
      } else if (mb && mb.status === "ambiguous") {
        const mbRow = document.createElement("div");
        mbRow.className = "log-mb-row";
        const chip = document.createElement("span");
        chip.className = "mb-chip mb-muted";
        chip.textContent = "MB: uneindeutig";
        mbRow.appendChild(chip);
        info.appendChild(mbRow);
      }

      const btns = document.createElement("div");
      btns.className = "log-actions";

      if (entry.needs_review) {
        const verifyBtn = document.createElement("button");
        verifyBtn.type = "button";
        verifyBtn.className = "icon-btn verify-btn";
        verifyBtn.title = "Als geprüft bestätigen";
        verifyBtn.textContent = "✓";
        verifyBtn.addEventListener("click", () => this._verifyPlay(entry.id));
        btns.appendChild(verifyBtn);
      }

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "icon-btn";
      editBtn.title = "Bearbeiten";
      editBtn.textContent = "✏️";
      editBtn.addEventListener("click", () => {
        this._confirmDeleteId = null;
        this._editingId = this._editingId === entry.id ? null : entry.id;
        this._renderList();
      });
      btns.appendChild(editBtn);

      if (this._confirmDeleteId !== entry.id) {
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "icon-btn";
        delBtn.title = "Löschen";
        delBtn.textContent = "🗑️";
        delBtn.addEventListener("click", () => {
          this._editingId = null;
          this._confirmDeleteId = entry.id;
          this._renderList();
        });
        btns.appendChild(delBtn);
      }

      mainRow.appendChild(info);
      mainRow.appendChild(btns);
      card.appendChild(mainRow);

      if (this._confirmDeleteId === entry.id) {
        card.appendChild(this._buildDeleteConfirm(entry));
      }

      if (this._editingId === entry.id) {
        card.appendChild(this._buildEditForm(entry));
      }

      frag.appendChild(card);
    }

    listEl.replaceChildren(frag);

    const totalPages = Math.max(1, Math.ceil(this._total / this._config.limit));
    const currentPage = Math.floor(this._offset / this._config.limit) + 1;
    const pagerLeft = document.createElement("div");
    pagerLeft.className = "pager-nav";
    if (totalPages > 1) {
      const prevBtn = document.createElement("button");
      prevBtn.type = "button";
      prevBtn.className = "btn";
      prevBtn.textContent = "Zurück";
      prevBtn.disabled = this._offset <= 0;
      prevBtn.addEventListener("click", () => {
        this._offset = Math.max(0, this._offset - this._config.limit);
        this._fetchPlays();
      });

      const pageInfo = document.createElement("span");
      pageInfo.className = "page-info";
      pageInfo.textContent = `Seite ${currentPage} / ${totalPages} (${this._total})`;

      const nextBtn = document.createElement("button");
      nextBtn.type = "button";
      nextBtn.className = "btn";
      nextBtn.textContent = "Weiter";
      nextBtn.disabled = this._offset + this._config.limit >= this._total;
      nextBtn.addEventListener("click", () => {
        this._offset += this._config.limit;
        this._fetchPlays();
      });

      pagerLeft.append(prevBtn, pageInfo, nextBtn);
    } else {
      const countInfo = document.createElement("span");
      countInfo.className = "page-info";
      countInfo.textContent = `${this._total} Einträge`;
      pagerLeft.appendChild(countInfo);
    }

    const exportWrap = document.createElement("div");
    exportWrap.className = "export-actions";
    if (this._musicbrainzEnabled) {
      const mbBtn = document.createElement("button");
      mbBtn.type = "button";
      mbBtn.className = "btn";
      mbBtn.textContent = "MB Backfill";
      mbBtn.title = "Fehlende MusicBrainz-Metadaten für bestehende Einträge nachladen";
      mbBtn.addEventListener("click", () => this._backfillMusicBrainz());
      exportWrap.appendChild(mbBtn);
    }
    const csvBtn = document.createElement("button");
    csvBtn.type = "button";
    csvBtn.className = "btn";
    csvBtn.textContent = "CSV";
    csvBtn.title = "Verlauf als CSV exportieren";
    csvBtn.addEventListener("click", () => this._exportPlays("csv"));
    const jsonBtn = document.createElement("button");
    jsonBtn.type = "button";
    jsonBtn.className = "btn";
    jsonBtn.textContent = "JSON";
    jsonBtn.title = "Verlauf als JSON exportieren";
    jsonBtn.addEventListener("click", () => this._exportPlays("json"));
    exportWrap.append(csvBtn, jsonBtn);

    pagerEl.replaceChildren(pagerLeft, exportWrap);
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
          margin-bottom: 12px;
        }
        .title {
          font-size: 1.15rem;
          font-weight: 600;
          color: var(--primary-text-color);
          margin: 0;
        }
        .header-controls {
          display: flex;
          flex-wrap: wrap;
          align-items: center;
          gap: 8px;
        }
        .filter-btn {
          padding: 6px 10px;
          border-radius: 8px;
          border: 1px solid var(--divider-color, rgba(127, 127, 127, 0.35));
          background: var(--card-background-color, transparent);
          color: var(--primary-text-color);
          font-size: 0.82rem;
          font-weight: 500;
          font-family: inherit;
          cursor: pointer;
          white-space: nowrap;
        }
        .filter-btn.active {
          border-color: var(--warning-color, #ed6c02);
          background: rgba(237, 108, 2, 0.16);
          color: var(--warning-color, #ed6c02);
          font-weight: 600;
        }
        .search-input {
          padding: 6px 10px;
          border-radius: 8px;
          border: 1px solid var(--divider-color, rgba(127, 127, 127, 0.35));
          background: var(--card-background-color, transparent);
          color: var(--primary-text-color);
          font-size: 0.85rem;
          font-family: inherit;
          min-width: 180px;
        }
        .status {
          min-height: 18px;
          font-size: 0.82rem;
          margin-bottom: 8px;
        }
        .status.success {
          color: var(--success-color, #2e7d32);
        }
        .status.error {
          color: var(--error-color, #c62828);
        }
        .log-list {
          display: flex;
          flex-direction: column;
          gap: 8px;
        }
        .log-item {
          padding: 10px 12px;
          border-radius: 10px;
          background: var(--secondary-background-color, rgba(127, 127, 127, 0.08));
        }
        .log-item.needs-review {
          border-left: 4px solid var(--warning-color, #ed6c02);
          background: rgba(237, 108, 2, 0.12);
        }
        .review-badge {
          display: inline-block;
          margin-left: 8px;
          padding: 1px 6px;
          border-radius: 999px;
          font-size: 0.72rem;
          font-weight: 600;
          background: rgba(237, 108, 2, 0.2);
          color: var(--warning-color, #ed6c02);
          vertical-align: middle;
        }
        .edit-checkbox {
          display: flex;
          align-items: center;
          gap: 6px;
          margin-top: 8px;
          font-size: 0.8rem;
          color: var(--primary-text-color);
          cursor: pointer;
        }
        .log-main {
          display: flex;
          align-items: flex-start;
          justify-content: space-between;
          gap: 10px;
        }
        .log-info {
          min-width: 0;
          flex: 1;
        }
        .log-title-line {
          font-size: 0.92rem;
          color: var(--primary-text-color);
          word-break: break-word;
        }
        .track-title {
          font-weight: 600;
        }
        .track-artist {
          color: var(--secondary-text-color);
        }
        .log-meta {
          margin-top: 3px;
          font-size: 0.78rem;
          color: var(--secondary-text-color);
          word-break: break-word;
        }
        .log-mb-row {
          display: flex;
          flex-wrap: wrap;
          gap: 5px;
          margin-top: 5px;
        }
        .mb-chip {
          display: inline-flex;
          align-items: center;
          padding: 1px 7px;
          border-radius: 999px;
          font-size: 0.72rem;
          background: rgba(127, 127, 127, 0.14);
          color: var(--primary-text-color);
          text-decoration: none;
        }
        .mb-chip.mb-genre {
          background: rgba(var(--rgb-primary-color, 3, 169, 244), 0.14);
          color: var(--primary-color);
        }
        .mb-chip.mb-muted {
          color: var(--secondary-text-color);
        }
        .mb-chip-link:hover {
          text-decoration: underline;
        }
        .log-actions {
          display: flex;
          align-items: center;
          gap: 4px;
          flex-shrink: 0;
        }
        .icon-btn {
          border: none;
          background: transparent;
          cursor: pointer;
          padding: 4px 6px;
          border-radius: 6px;
          font-size: 0.95rem;
          line-height: 1;
        }
        .verify-btn {
          color: var(--success-color, #2e7d32);
          font-weight: 700;
        }
        .review-bar {
          display: none;
          flex-wrap: wrap;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
          margin-bottom: 10px;
          padding: 8px 10px;
          border-radius: 8px;
          background: rgba(237, 108, 2, 0.12);
        }
        .review-bar-info {
          font-size: 0.82rem;
          color: var(--primary-text-color);
          font-weight: 500;
        }
        .review-bar-actions {
          display: flex;
          gap: 6px;
        }
        .delete-confirm-box {
          margin-top: 8px;
          padding-top: 8px;
          border-top: 1px solid var(--divider-color, rgba(127, 127, 127, 0.25));
          display: flex;
          flex-wrap: wrap;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
        }
        .delete-confirm-checks {
          display: flex;
          flex-direction: column;
          gap: 4px;
        }
        .delete-confirm-checks .edit-checkbox {
          margin-top: 0;
        }
        .delete-confirm-actions {
          display: flex;
          gap: 6px;
        }
        .pager-nav,
        .export-actions {
          display: flex;
          align-items: center;
          gap: 6px;
        }
        .icon-btn:hover {
          background: rgba(127, 127, 127, 0.15);
        }
        .btn {
          padding: 5px 10px;
          border-radius: 6px;
          border: 1px solid var(--divider-color, rgba(127, 127, 127, 0.35));
          background: transparent;
          color: var(--primary-text-color);
          font-size: 0.8rem;
          font-family: inherit;
          cursor: pointer;
        }
        .btn:disabled {
          opacity: 0.45;
          cursor: default;
        }
        .btn-primary {
          background: var(--primary-color);
          border-color: var(--primary-color);
          color: var(--text-primary-color, #fff);
          font-weight: 600;
        }
        .btn-danger {
          background: var(--error-color, #c62828);
          border-color: var(--error-color, #c62828);
          color: #fff;
          font-weight: 600;
        }
        .edit-form {
          margin-top: 10px;
          padding-top: 10px;
          border-top: 1px solid var(--divider-color, rgba(127, 127, 127, 0.25));
        }
        .edit-grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
          gap: 8px;
        }
        .edit-field {
          display: flex;
          flex-direction: column;
          gap: 3px;
          font-size: 0.76rem;
          color: var(--secondary-text-color);
        }
        .edit-field input {
          padding: 6px 8px;
          border-radius: 6px;
          border: 1px solid var(--divider-color, rgba(127, 127, 127, 0.35));
          background: var(--card-background-color, transparent);
          color: var(--primary-text-color);
          font-size: 0.85rem;
          font-family: inherit;
        }
        .edit-actions {
          display: flex;
          gap: 8px;
          margin-top: 10px;
        }
        .pager {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
          margin-top: 12px;
        }
        .page-info {
          font-size: 0.8rem;
          color: var(--secondary-text-color);
        }
        .empty {
          margin: 8px 0;
          color: var(--secondary-text-color);
          font-size: 0.9rem;
        }
      </style>
      <ha-card>
        <div class="header">
          <h2 id="log-title" class="title"></h2>
          <div class="header-controls">
            <button
              id="log-review-filter"
              class="filter-btn"
              type="button"
              aria-pressed="false"
              title="Nur Einträge mit Prüfen-Markierung anzeigen"
            >⚠ Prüfen</button>
            <input id="log-search" class="search-input" type="search" placeholder="Suchen…" />
          </div>
        </div>
        <div id="log-status" class="status"></div>
        <div id="log-review-bar" class="review-bar"></div>
        <div id="log-list" class="log-list"></div>
        <div id="log-pager" class="pager"></div>
      </ha-card>
    `;

    const filterBtn = this._getEl("log-review-filter");
    if (filterBtn) {
      filterBtn.addEventListener("click", () => {
        this._onlyReview = !this._onlyReview;
        this._offset = 0;
        this._updateFilterButton();
        this._fetchPlays();
      });
    }

    const searchInput = this._getEl("log-search");
    if (searchInput) {
      searchInput.addEventListener("input", () => {
        window.clearTimeout(this._searchTimer);
        this._searchTimer = window.setTimeout(() => {
          this._search = searchInput.value;
          this._offset = 0;
          this._fetchPlays();
        }, 250);
      });
    }
  }
}

class MusicTrackerLogCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = { title: "Wiedergabe-Verlauf", limit: 15 };
    this._rendered = false;
  }

  setConfig(config) {
    this._config = {
      title: config?.title ?? "Wiedergabe-Verlauf",
      limit: config?.limit ?? 15,
    };
    this._render();
    const titleEl = this.shadowRoot.getElementById("ed-title");
    const limitEl = this.shadowRoot.getElementById("ed-limit");
    if (titleEl) titleEl.value = this._config.title;
    if (limitEl) limitEl.value = String(this._config.limit);
  }

  _emitChange() {
    const titleEl = this.shadowRoot.getElementById("ed-title");
    const limitEl = this.shadowRoot.getElementById("ed-limit");
    const limitNum = Number(limitEl?.value);
    const detail = {
      config: {
        ...this._config,
        title: titleEl?.value ?? "Wiedergabe-Verlauf",
        limit: Number.isFinite(limitNum) ? Math.min(100, Math.max(5, Math.round(limitNum))) : 15,
      },
    };
    this.dispatchEvent(new CustomEvent("config-changed", { detail, bubbles: true, composed: true }));
  }

  _render() {
    if (this._rendered) return;
    this._rendered = true;
    this.shadowRoot.innerHTML = `
      <style>
        .editor { display: flex; flex-direction: column; gap: 12px; padding: 8px 0; }
        label { display: flex; flex-direction: column; gap: 4px; font-size: 0.9rem; color: var(--primary-text-color); }
        input { padding: 8px; border-radius: 6px; border: 1px solid var(--divider-color, #ccc); background: var(--card-background-color, transparent); color: var(--primary-text-color); }
      </style>
      <div class="editor">
        <label>Kartentitel<input id="ed-title" type="text" /></label>
        <label>Einträge pro Seite (5–100)<input id="ed-limit" type="number" min="5" max="100" /></label>
      </div>
    `;
    this.shadowRoot.querySelectorAll("input").forEach((el) => {
      el.addEventListener("input", () => this._emitChange());
    });
  }
}

if (!customElements.get(LOG_CARD_TAG)) {
  customElements.define(LOG_CARD_TAG, MusicTrackerLogCard);
}
if (!customElements.get(LOG_EDITOR_TAG)) {
  customElements.define(LOG_EDITOR_TAG, MusicTrackerLogCardEditor);
}

if (!window.customCards.some((card) => card.type === LOG_CARD_TAG)) {
  window.customCards.push({
    type: LOG_CARD_TAG,
    name: "Music Tracker Verlauf",
    description: "Zeigt das Wiedergabe-Log mit Suchfunktion sowie Bearbeiten- und Lösch-Möglichkeit.",
  });
}
