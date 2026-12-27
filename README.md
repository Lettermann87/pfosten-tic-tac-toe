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

## Datenbank und Datenquellen
API-Football wird nicht mehr verwendet. Der bisherige Spielerdatenbestand bleibt als vorhandener Altbestand erhalten; es werden keine weiteren API-Football-Anfragen gestellt und kein API-Schlüssel benötigt.

Die Datenbank soll künftig über unabhängige, öffentlich verfügbare Quellen erweitert werden:
- **OpenFootballBase-Data** für historische Spieler- und Vereinszugehörigkeiten.
- **Wikidata** für ergänzende Spieler-, Vereins- und Karriereinformationen.

Der OpenFootballBase-Import ist vorbereitet, konnte aber noch nicht erfolgreich ausgeführt werden, weil das öffentliche Release-Archiv beim bisherigen Downloadversuch nicht erreichbar war. Wikidata ist noch nicht integriert. Bis ein Import erfolgreich durchgelaufen ist, gilt der vorhandene Datenbestand als unverändert.

## Dateien
- `index.html` – Web-Oberfläche
- `data/players.json` – vorhandener Spielerdatenbestand
- `scripts/sync_openfootballbase.py` – OpenFootballBase-Importer
- `.github/workflows/update-openfootballbase.yml` – manueller OpenFootballBase-Import

## Quellen und Lizenzhinweise
- OpenFootballBase-Data: https://github.com/florentfougeres/OpenFootballBase-Data
- Wikidata: https://www.wikidata.org/ (CC0)
- Wikipedia-Inhalte: CC BY-SA 4.0, https://creativecommons.org/licenses/by-sa/4.0/

Historische Vereinszugehörigkeit ist nicht automatisch ein Nachweis für einen Pflichtspieleinsatz. Die Daten werden deshalb als Karriere-/Vereinsinformation gekennzeichnet.
