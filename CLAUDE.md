# snappix

## Cross-platform (Linux + Windows)

Snappix must keep working on **Linux** and **Windows**. macOS is out of scope.

### Rules

- Put OS path/capability logic in `src/paths.py` (or a dedicated backend module). Do not hardcode `~/.config`, `/tmp`, or `.venv/bin` in shared app code.
- New capture, install, autostart, or video features need a Linux branch **and** a Windows branch, or an explicit unsupported UX on the missing OS.
- Prefer mocks so Linux CI can verify Windows contracts and Windows CI can verify Linux contracts (`tests/test_cross_platform_contract.py`).
- Keep `win32_window.py` import-safe on Linux (`is_win32_available()` false; no crash on import).
- Do not assume CI is Linux-only: `current_os_family()` may be `linux` or `windows`.

### Verification after relevant changes

Run:

```bash
./scripts/check_cross_platform.sh
## or on Windows: scripts\check_cross_platform.bat
```

That runs the cross-platform contract tests, then the full suite. Fix failures before treating the change as done.

## Wissen aus Cursor-Chats

### Arbeitsweise
- Nur ändern, was für die Aufgabe unbedingt nötig ist.
- "teste" / "testen" heißt: reproduzierbare Testsuite laufen lassen, Software auch starten, Fehler beheben, erneut prüfen. Vor jedem GitHub-Upload ist die Suite grün. Live-Läufe auf X11 sind wacklig und kein Release-Kriterium.
- "github title" heißt: nur eine englische Commit-Titelzeile zu den offenen Änderungen liefern.
- Kein anderes Screenshot-Programm als Vorbild oder Inspiration nennen, nirgends im Repository.
- Behobene oder wiederholt kaputtgegangene Funktionen mit Regressionstests absichern (README, "Regression guards").
- Bei "Doku aktualisieren": README (Installation weit oben), docs/TECHNICAL.md und Screenshots per `scripts/generate_readme_screenshots.py`, inklusive der annotierten Übersichten.

### Vorgaben zur Oberfläche
- UI-Texte im Code auf Englisch, jedes Werkzeug und jede Toolbar mit kurzem Tooltip (Name, Wirkung, Kürzel). Neue statische Texte brauchen einen deutschen Eintrag in `src/i18n.py`.
- Capture ist rot, Editor blau (Logo, Akzente, Taskleiste). Wurde mehrfach versehentlich vertauscht: `assets/snappix-red.svg` gehört zu Capture, `assets/snappix.svg` zum Editor.
  Der Editor hat in der Taskleiste das **blaue** Icon, das Bedienfeld (Capture-Panel) das **rote**. Das darf nie wieder vertauscht werden (zehnmal passiert). Letzte Ursache (2026-12-21): Qt schrieb die zuletzt gesetzte `desktopFileName` als `_GTK_APPLICATION_ID` in alle Fenster, das Panel gruppierte beide Fenster unter `snappix-editor` (blau). `src/platform.py::apply_x11_application_id` setzt die Kennung jetzt je Fenster (`snappix` = rot, `snappix-editor` = blau). Prüfen am laufenden Programm: `wmctrl -lx`, dann `xprop -id <id> _GTK_APPLICATION_ID WM_CLASS` je Fenster, und ein Bild der Taskleiste muss zwei getrennte Einträge zeigen (rot, blau).
- Video-Editor verhält sich und sieht aus wie der Bild-Editor (Zeichenobjekte, Toolbar, History, Löschen, Vorschau). Änderungen immer in beiden umsetzen.
- Werkzeug-Eigenschaften (Breite, Linienart, Härte, Radius, Text) gehören ins Popup des Werkzeugs, nicht in die Palette, ohne px-Vorgabelisten. Ohne Auswahl ändert man den gespeicherten Standard, mit Auswahl nur das Objekt. Breite 0 = kein Rand.
- Farbfelder nur zeigen, wenn Werkzeug oder ausgewähltes Objekt sie nutzt.
- Werkzeug gilt für eine Aktion, dann zurück zu Select. Doppelklick sperrt es, angezeigt nur durch Schloss und schmalen Rahmen, keine blaue Fläche.
- Toolbar: beschriftete Kategorie-Container, innen eine feste Reihe, nur die Container brechen um. Das Fenster muss verkleinerbar bleiben und nie größer als der Monitor sein.
- Highlight und Rounded Rectangle wurden als überflüssig entfernt (Rectangle mit Radius reicht), nicht wieder einführen.
- Tray-Klick öffnet nur das Capture-Panel, nie den Editor. Das Schließen des einen Fensters schließt das andere nicht.
- Programm darf anderen Anwendungen nicht ständig den Fokus nehmen.
- Ungespeicherte Bilder, Videos und Objekte müssen nach Neustart ohne Rückfrage vollständig wieder da sein (sofort speichern, danach alle 30 s bei Änderungen).
- Installation und Erststart dürfen nicht scheitern (optionale Systempakete blockieren nie). Wenn doch, verständliche Ursache und Abhilfe anzeigen.

### Fallen
- Pinsel/Radierer haben schon das ganze System eingefroren: nie das ganze Bild je Mausbewegung kopieren. Ein Puffer pro Strich, gedrosselte Vorschau, Maus-Grab sicher freigeben.
- One-Shot hängt an den Action-Labels des Canvas. Ein überschriebenes Label (z. B. durch Canvas-Auto-Resize) lässt das Werkzeug aktiv bleiben.
- "Capture Window" ging durch Umbauten an der Trefferprüfung mehrfach kaputt (Titelleiste, minimierte Fenster, eigenes Overlay). Danach am echten Desktop mit überlappenden Fenstern prüfen.
- CI hat weniger Systempakete als der Entwicklungsrechner: `libpulse0` ist für QtMultimedia nötig, Prüfungen auf xdotool, grim usw. in Tests mocken.
