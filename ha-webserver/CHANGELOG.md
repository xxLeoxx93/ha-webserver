# Changelog

## 1.4.1

- ZIP-Import bis 64 MiB, gerenderte Website bis 128 MiB; Git-Quellarchiv weiterhin bis 64 MiB.
- Renderer-Freigabe mit konkretem Git-Commit, kopierbarer SHA-256-Prüfsumme und Anleitung in der App. Die bisherige Website bleibt bei fehlender Freigabe aktiv.

## 1.4.0

- Optionaler Git-Markdown-Modus mit freizugebendem Renderer und automatischem Abgleich.
- Lokale Quellstände, Commit-Anzeige, RAM-Cache und Offline-Wiederherstellung.
- Wiederherstellung und ZIP-Upload pausieren die Automatik im Git-Modus.
- ZIP-Betrieb bleibt Standard. Vorhandene Archive bleiben erhalten.

## 1.3.0

- Optionaler, manueller Import aus einem GitHub-Release mit schreibgeschütztem Repository-Token.
- Größen-, Prüfsummen- und ZIP-Prüfung vor Aktivierung; identische aktive ZIPs werden nicht erneut gespeichert.
- Bestehendes Versionsarchiv, Wiederherstellung und manueller Upload bleiben erhalten.
- Automatisierte Tests für Download-, Fehler- und Zugriffsprüfungen.

## 1.2.0

- Installation und Updates über das GitHub-Repository
