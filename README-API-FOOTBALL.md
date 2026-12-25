# API-Football integration

This starter package adds a GitHub Actions workflow that can be run manually and is scheduled daily.

## Setup
1. Add the repository secret `API_FOOTBALL_KEY` in GitHub:
   Settings → Secrets and variables → Actions → New repository secret.
2. Upload the files in this package to the root of your repository, preserving folder names.
3. In the repository, open Actions → Update football database → Run workflow.

## Important
- The script uses API-Football's v3 API and stores imported players in `data/players.json`.
- The free plan's available seasons, leagues, endpoints, and daily request quota can change. Check your API-Football dashboard before running.
- The script intentionally limits each run to 80 API requests and waits between requests. Adjust `LEAGUES` and `SEASONS` to match your subscription.
- This is an initial player-data import, not a complete Transfermarkt replacement. Transfers, honours, and historical club records need separate data mapping and validation.
- Do not put your API key in source files. Keep it only in the GitHub Actions secret.
