# Hybrid content integration — Film 1111

## Current architecture
- TMDB remains the primary catalogue for titles, posters, metadata, ratings, cast, and daily static-site generation.
- GitHub Pages serves static files only; it cannot host the Python/Flask API process.
- Any EgyBest integration must go through a separately hosted server-side proxy. Never expose API_URL credentials, ACCESS_TOKEN, REFRESH_TOKEN, ID, or PASSWORD in browser JavaScript or public settings files.

## Required before enabling the optional provider
1. Confirm the exact upstream EgyBest API repository/version and its permission terms.
2. Obtain a working API deployment URL and verify its documented endpoints.
3. Deploy a small backend proxy (for example, a suitable serverless worker only if the upstream API can be called compatibly; otherwise use a Python-capable host).
4. Store all upstream credentials as server-side secrets.
5. Expose only a narrow, read-only catalogue/search/details interface to the static site.
6. Add timeouts, rate limits, response validation, caching, and a graceful TMDB-only fallback.
7. Do not proxy or publish copyrighted streams/download links unless the operator has the required rights and permissions.

## Provider status
EgyBest is **not enabled yet**. No API endpoint or credentials were supplied to this repository, and no live requests are made. The current branch contains only the visual/accessibility refresh and the build hooks for those static assets.

## Important upstream restriction
The publicly documented unofficial EgyBest-API project states that it is for personal use and warns against building a large project without permission. Obtain permission before integrating it into a public film catalogue.

## Next input needed
Provide the exact API repository/documentation URL and confirm that you have permission to use it. Do not paste passwords, access tokens, or refresh tokens into chat or commit them to this repository.
