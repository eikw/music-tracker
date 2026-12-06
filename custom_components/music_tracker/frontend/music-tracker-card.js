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
