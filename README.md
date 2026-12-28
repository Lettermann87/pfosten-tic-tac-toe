# Pfosten Tic Tac Toe

Ein mobilfreundliches Fußball-Tic-Tac-Toe als Web-App.

## Spiel starten
Die Web-App liegt in `index.html` und lädt `data/players.json`. Zum lokalen Testen einen kleinen Webserver starten; die veröffentlichte Version liegt auf GitHub Pages.

## Datenbank

Der bestehende Legacy-Datenbestand wird nicht überschrieben. Neue 11footy-Spieler erhalten IDs im Namensraum `11footy:<id>`, damit es keine ID-Kollisionen mit dem Altbestand gibt.

Der Import trennt zwei Dinge:
- `league_stats` und `appearance_evidence`: positive Einsätze aus `player_season_totals`; nur diese Einträge können als Verein-Antworten gelten.
- `squad_memberships`: Kader-/Vertragszugehörigkeit ohne daraus einen Einsatz abzuleiten.

Der Import nimmt nur Teams mit `kind=club` auf. Nationalmannschaften werden dadurch nicht als Vereine behandelt. Die Datenquelle deckt laut Anbieter die fünf großen europäischen Ligen, deren zweite Ligen und UEFA-Klubwettbewerbe seit 2001 sowie Nationalmannschaftsfußball seit 1872 ab. Sie ersetzt daher keine historische deutsche Kaderquelle für die Zeit vor 2001.

## Datenquelle und Lizenz

11footy-Dataset: https://github.com/fm-devlab/11footy-dataset

Lizenz: CC BY-NC 4.0. Nutzung nur für nicht-kommerzielle Zwecke; Namensnennung „11footy“ und Kennzeichnung von Änderungen erforderlich. Vor einer kommerziellen Nutzung muss eine separate Erlaubnis eingeholt werden.

## Automatischer Import

Workflow: `.github/workflows/import-11footy.yml`. Er kann manuell gestartet werden und prüft monatlich auf eine neuere Veröffentlichung.
