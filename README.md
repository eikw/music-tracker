# Music Tracker for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

**Music Tracker** ist eine HACS-kompatible Home-Assistant-Integration, die Musikwiedergabe über verschiedene Geräte hinweg erfasst, dedupliziert, dauerhaft in einer lokalen SQLite-Datenbank speichert und Statistiken direkt in Home Assistant bereitstellt.

## Funktionen

- **Einheitliche Erfassung (`media_player`, Android `sensor.*_media_session` & `sensor.*_last_notification`):**
  - Unterstützt klassische `media_player`-Entitäten (Chromecast, Music Assistant, Desktop-Player) sowie Android-Companion-App-Sensoren (`sensor.*_media_session` und `sensor.*_last_notification`).
  - `last_notification` liefert sofortige Songwechsel vom Smartphone (gefiltert auf Musik-Apps bzw. `transport`-Kategorie, damit z. B. WhatsApp-Nachrichten ignoriert werden) und wird automatisch mit dem verzögerten `media_session`-Sensor dedupliziert.
- **Intelligentes Scrobbling & Deduplizierung:**
  - Konfigurierbare Mindestspielzeit (Standard: `30 s`, bei kurzen Tracks automatisch 50 % der Dauer, mindestens `5 s`).
  - Pause/Resume wird abgefangen, ohne denselben Song doppelt zu zählen.
  - Geräteübergreifender Cooldown verhindert Doppelzählungen beim Casting oder durch Aggregator-Player.
  - Desktop-Player ohne `media_content_type` bleiben standardmäßig erlaubt, während bekannte Nicht-Musik-Typen (`video`, `movie`, `tvshow`, `episode`, `channel`) ausgefiltert werden.
- **Lokale SQLite-Persistenz (`music_tracker.db`):**
  - Vollständig asynchron über `aiosqlite` im Home-Assistant-Konfigurationsverzeichnis.
- **Kalendarische Statistik-Sensoren (HA-Lokalzeit):**
  - `sensor.music_tracker_plays_today`
  - `sensor.music_tracker_plays_this_week` (ab Montag 00:00)
  - `sensor.music_tracker_plays_this_month` (ab 1. des Monats)
  - `sensor.music_tracker_last_played`
- **Manuelle Erfassung (z. B. Plattenspieler) & Lovelace-Karte:**
  - Action `music_tracker.log_play` und gebündelte Karte `custom:music-tracker-card` mit Autocomplete für Interpreten, Alben und Titel über WebSocket (`music_tracker/catalog`).

---

## Installation

### Über HACS (empfohlen)

1. Öffne **HACS** → **Integrationen** → Menü (oben rechts) → **Benutzerdefinierte Repositories**.
2. Füge die Repository-URL `https://github.com/eikw/music-tracker` mit Kategorie **Integration** hinzu.
3. Suche nach **Music Tracker**, installiere die Integration und starte Home Assistant neu.
4. Gehe zu **Einstellungen** → **Geräte & Dienste** → **Integration hinzufügen** → **Music Tracker**.

### Manuelle Installation

1. Kopiere den Ordner `custom_components/music_tracker` in das Verzeichnis `<config>/custom_components/music_tracker` deiner Home-Assistant-Instanz.
2. Starte Home Assistant neu und füge die Integration über die UI hinzu.

### Deinstallation

1. Entferne den Eintrag unter **Einstellungen** → **Geräte & Dienste** → **Music Tracker**.
2. Lösche die Integration über HACS (oder entferne `<config>/custom_components/music_tracker`).
3. Optional: Lösche `<config>/music_tracker.db`, falls gespeicherte Wiedergabedaten entfernt werden sollen.

---

## Konfiguration

Alle Parameter lassen sich während der Einrichtung, über **Konfigurieren** (OptionsFlow) oder **Neu konfigurieren** in der UI anpassen:

| Parameter | Standard | Beschreibung |
| --- | --- | --- |
| Überwachte Entitäten | – | `media_player.*` und/oder `sensor.*_media_session` |
| Mindestspielzeit | `30` s | Mindestdauer, bevor ein Track gezählt wird |
| Duplikat-Cooldown | `120` s | Zeitfenster für geräteübergreifende Deduplizierung |
| Nur Musik | `true` | Blockiert bekannte Nicht-Musik-Typen (`video`, `movie`, …), lässt fehlendes `media_content_type` zu |
| Strikter Musik-Filter | `false` | Erzwingt `media_content_type == "music"` bei `media_player`-Entitäten |
| Künstler erforderlich | `true` | Ignoriert Wiedergaben ohne `artist`-Metadaten |
| Ignorierte Apps / Quellen | `[]` | Liste von App-Namen, Sources oder Android-Package-IDs (z. B. `com.google.android.youtube`) |

---

## Actions (Services)

### `music_tracker.log_play`

Erfasst manuell eine Wiedergabe (umgeht Timer und Deduplizierung):

```yaml
action: music_tracker.log_play
data:
  artist: Pink Floyd
  title: Wish You Were Here
  album: Wish You Were Here
  duration_sec: 334
  source_name: Plattenspieler
```

### `music_tracker.get_statistics`

Fragt Statistiken mit Action Response ab (`period`: `today`, `week`, `month`, `year`, `all`):

```yaml
action: music_tracker.get_statistics
data:
  period: month
  limit: 10
```

---

## Dashboard-Beispiele

### Manuelle Erfassung (`custom:music-tracker-card`)

Die Karte wird automatisch beim Start registriert und steht direkt unter **Karte hinzufügen** zur Verfügung:

```yaml
type: custom:music-tracker-card
title: Plattenspieler erfassen
default_source: Plattenspieler
keep_artist: true
```

### Statistik-Karte (`custom:music-tracker-stats-card`)

Zeigt Songs, Hörzeit und Top-Listen (Künstler, Songs, Alben, Geräte & Räume) mit optionalem Zeitraum-Umschalter (`today`, `week`, `month`, `year`, `all`):

```yaml
type: custom:music-tracker-stats-card
title: Musik-Statistiken
period: month
limit: 5
show_period_selector: true
show_artists: true
show_tracks: true
show_albums: true
show_devices: true
show_areas: true
```

### Top-Listen (Markdown-Karte)

```yaml
type: markdown
title: Top-Künstler (Monat)
content: |
  {% set artists = state_attr('sensor.music_tracker_plays_this_month', 'top_artists') or [] %}
  {% for item in artists %}
  - **{{ item.artist }}**: {{ item.plays }} Plays ({{ item.minutes }} min)
  {% endfor %}
```

---

## Troubleshooting

- **Keine oder verzögerte Daten vom Smartphone:** Aktiviere in der Android Companion App sowohl **Media Session** (`sensor.<gerät>_media_session`) als auch **Last Notification** (`sensor.<gerät>_last_notification`, idealerweise mit Allow-List für deine Musik-Apps) und wähle beide Entitäten in Music Tracker aus. `last_notification` erfasst Songwechsel sofort, während `media_session` Pause/Stop abfängt und über die Deduplizierung zusammengeführt wird.
- **Desktop-Player fehlt in Statistiken:** Stelle sicher, dass *Strikter Musik-Filter* deaktiviert ist (`false`), da viele Desktop-Player kein `media_content_type` setzen.
- **Diagnose-Export:** Über **Geräte & Dienste** → **Music Tracker** → **Diagnose herunterladen** erhältst du eine Übersicht zu Konfiguration, Datenbankgröße und Play-Anzahl.
