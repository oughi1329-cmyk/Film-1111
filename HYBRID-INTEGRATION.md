# Hybrid content integration — Film 1111

## Current architecture
- TMDB remains the primary catalogue for titles, posters, metadata, ratings, cast, and daily static-site generation.
- GitHub Pages serves static files only; it cannot host the Python/Flask API process.
- EgyBest API credentials must remain server-side. Never expose API_URL, ACCESS_TOKEN, REFRESH_TOKEN, ID, or PASSWORD in browser JavaScript or public files.

## Upstream reviewed
Repository supplied by the site owner: https://github.com/AmineSoukara/EgyBest-API
- Public Python/Flask project; repository default branch is `main`.
- The README documents mandatory configuration: `API_URL`, `ACCESS_TOKEN`, `REFRESH_TOKEN`, `ID`, and `PASSWORD`.
- Documented metadata/catalogue endpoints include `/search`, `/page`, `/pages`, `/info`, `/seasons`, `/episodes`, `/similar`, `/actors`, `/note`, `/trailer`, `/title`, `/thumbnail`, `/story`, `/rating_percent`, and `/quality`.
- The README also documents `/dls` and `/table` for extracting download/stream-related data.
- The upstream author explicitly says personal use only and says not to build a large project without permission; the repository declares GPL-3.0.

## Integration decision
EgyBest is **not enabled** in Film 1111 yet. The public site is a project intended for broad visitor access, which appears to exceed the upstream author's stated personal-use restriction unless permission is obtained. Do not deploy or integrate this provider for the public site until the owner obtains explicit permission from the API author.

If permission is granted, the safe architecture is:
1. Run the API on a compatible Python/Flask host (not GitHub Pages).
2. Store every required credential as server-side environment secrets.
3. Add a small authenticated server-side proxy for permitted metadata endpoints only.
4. Validate inputs, restrict outbound URLs to expected EgyBest hosts, apply timeouts/rate limits/caching, and return normalized JSON.
5. Keep TMDB as the fallback if EgyBest is unavailable.
6. Do not proxy or publish copyrighted stream/download links unless the site operator has the necessary distribution rights.

## Deployment constraints
- GitHub Pages hosts static output only; it cannot run this Python/Flask service.
- A Cloudflare Worker could only act as a proxy if it can securely call a separately deployed compatible API; it does not replace the Python/Flask service automatically.
- No live API base URL or credentials were supplied, so no API request has been made and no provider integration can be tested yet.

## Next step
Obtain written permission from the API author for use in a public website. Do not paste passwords, access tokens, or refresh tokens into chat or commit them to this repository.
