# Pfosten Tic Tac Toe

Ein mobilfreundliches Fußball-Tic-Tac-Toe als Web-App.

## Spiel starten
Die Web-App liegt in `index.html` und lädt `data/players.json`. Zum lokalen Testen einen kleinen Webserver im Repository-Ordner starten (z. B. `python -m http.server 8000`) und `http://localhost:8000` öffnen. Das direkte Öffnen per `file://` kann den Datenbankabruf blockieren.

## Spielregeln
- 2 bis 6 Mitspieler, Namen frei einstellbar.
- Pro Runde wird abwechselnd ein freies Feld gewählt.
- Für das Feld muss ein Spieler genannt werden, der beide Kriterien der Zeile und Spalte erfüllt.
- Jeder echte Datenbankspieler darf pro Runde nur einmal verwendet werden.
- Ein korrektes Feld bringt dem aktiven Mitspieler einen Punkt.
- Kategorien: Verein, Nationalität, Position und Liga.

## Datenbank und automatische Aktualisierung
Die Datenbank wird aus API-Football v3 aufgebaut. GitHub Actions verarbeitet täglich eine Liga mit bis zu drei Seiten und merkt sich die nächste Liga. Dadurch wird das Tageskontingent nicht mit einem einzigen Lauf für alle Ligen aufgebraucht. Das nächste Update erfolgt über den täglichen Workflow oder per `workflow_dispatch`.

In GitHub unter **Settings → Secrets and variables → Actions** muss ein Repository Secret namens `API_FOOTBALL_KEY` hinterlegt sein. Den API-Schlüssel niemals in den Quellcode schreiben.

Der kostenlose API-Plan ist begrenzt. Die Datenbank wird deshalb schrittweise erweitert und ist nicht vollständig. Die Quelle ist API-Football, nicht Transfermarkt.de. Transfers, Titel/Honours und vollständige Karriereverläufe sind derzeit nicht enthalten.

## Dateien
- `index.html` – spielbare Web-Oberfläche
- `data/players.json` – Spielerdaten
- `scripts/sync_api_football.py` – inkrementeller Datenimport
- `.github/workflows/update-football-data.yml` – täglicher Import
