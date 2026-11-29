# Hybrid content integration — Film 1111

## Current architecture
- TMDB remains the primary catalogue for titles, posters, metadata, ratings, cast, and daily static-site generation.
- GitHub Pages serves static files only; it cannot run a Python/Flask service.
- EgyBest credentials must remain server-side. Never expose API_URL, ACCESS_TOKEN, REFRESH_TOKEN, ID, or PASSWORD in browser JavaScript or public files.

## Upstream reviewed
Repository supplied by the site owner: https://github.com/AmineSoukara/EgyBest-API
- Default branch: `main`; language: Python; declared license: GPL-3.0.
- The README states the API requires five values: `API_URL`, `ACCESS_TOKEN`, `REFRESH_TOKEN`, `ID`, and `PASSWORD`.
- Documented endpoints include catalogue/search/details and series endpoints such as `/search`, `/page`, `/pages`, `/info`, `/seasons`, `/episodes`, `/similar`, `/actors`, `/note`, `/trailer`, `/title`, `/thumbnail`, `/story`, `/rating_percent`, and `/quality`.
- The README also documents `/dls` and `/table` for download/stream-related extraction.
- The README says personal use only and warns against building a large project without permission. The site owner reports having permission; that permission has not been independently verified in this repository.

## Important implementation finding
The public repository root currently exposes README, LICENSE, .gitignore, and an `api/static` directory, but no visible Flask application entry point, dependency manifest, or deployment Procfile. The README requires a separately provided `API_URL` and credentials. Therefore this repository alone is not sufficient to deploy a fresh EgyBest API server.

## Integration status
EgyBest is **not live-connected yet**. No API base URL or credentials were supplied, and no live API request has been made. TMDB remains the active source and fallback.

## Safe architecture once the API endpoint is available
1. Keep the EgyBest service separate from GitHub Pages.
2. Add a small server-side proxy on a compatible host; store all five upstream values as server-side secrets.
3. Expose only permitted catalogue/metadata endpoints to the public frontend.
4. Validate inputs, restrict outbound URLs to expected hosts, apply timeouts/rate limits/cache, and normalize responses.
5. Keep TMDB as fallback when EgyBest is unavailable.
6. Do not proxy or publish copyrighted stream/download links unless distribution rights are confirmed.

## Required to proceed with live integration
- The API base URL (`API_URL`) from the provider.
- Confirmation that the account/credentials are authorized for the intended public site.
- Do not send passwords, access tokens, or refresh tokens in chat or commit them to Git. Add them only as server-side deployment secrets.
