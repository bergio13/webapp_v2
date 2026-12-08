# Kineto

Kineto is a Flask web app to track watched movies and TV shows, browse stats, and explore recommendations.

Live app: [https://lista-film-v2.onrender.com](https://lista-film-v2.onrender.com)

## What It Does

- Track watched titles with rating, date, genre, and cinema/rewatch flags
- Home shows watches logged in the last 30 days
- Aggregated views by directors, genres, years, and ratings
- Personal and friend profile stats with charts
- Personalized Discover map and ranked grid based on viewing history and watchlist

## Tech Stack

- Flask
- Supabase
- TMDB API
- Jinja templates
- Vanilla JavaScript and CSS

## License

Kineto's own code in this version is available under the [PolyForm Noncommercial License 1.0.0](LICENSE). Commercial use outside the license's permitted purposes requires separate permission from the copyright holder.

Versions already released under MIT retain their original terms. See [Third-party notices](THIRD_PARTY_NOTICES.md) for the prior MIT notice that accompanies separately licensed material.

## Run Locally (Optional)

If you want to try it locally:

1. Create a virtual environment and activate it

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

1. Install dependencies

```powershell
pip install -r requirements.txt
```

1. Create a `.env` file (you can copy from `.env.example`) and add your own keys/secrets

```powershell
Copy-Item .env.example .env
```

At minimum you will need values for Supabase, TMDB, the Flask secret key, and email. The legacy prompt-based recommendation endpoints require OPENROUTER_API_KEY.
Set `SUPABASEKEY` to the server-only secret key for your Supabase project.

1. Run the app

```powershell
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000)

## Discover recommendations

Discover uses a curated catalog until a recommendation snapshot is available.
The server reads the active snapshot from the private `recommendation-snapshots`
Supabase Storage bucket. [The snapshot schema](scripts/create_recommendation_state.sql)
creates the bucket and the `recommendation_state` table. Row `1` in that table
points to a JSON or gzipped JSON snapshot through its `active_path` field. The
server uses `SUPABASEKEY` for access unless `SUPABASE_SERVICE_ROLE_KEY` is set.

For local development, Discover also checks
`instance/recommendation_snapshot.json`. A snapshot contains a `version`, an
embedding dimension of 256 or 384 in `dimensions`, and an `items` array of
catalog entries. The default `weight_space` ranker uses the model bundled in
`services/weight_space_model.json`.

## Quality Checks

GitHub Actions runs the checks on pull requests and pushes to `main`. CI and Render use the Python version in `.python-version`.
The tests use fake credentials, fake services, and synthetic data. The Python suite fails on unexpected network access. The Chromium smoke test signs in,
adds a movie, and verifies that it appears in the library using a local Flask server. Both
suites run without a local `.env`.

Run the same checks from the repository root with Python and Node.js 24 installed:

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pip check
python -m ruff check .
python -m pytest
Get-ChildItem static/js/*.js | ForEach-Object {
    node --check $_.FullName
    if ($LASTEXITCODE -ne 0) { throw "JavaScript syntax check failed for $_" }
}
node --test tests/*.test.cjs
python -m playwright install chromium
python -m pytest browser_tests
```

## Repository layout

- `app.py` creates the Flask app and registers extensions and blueprints.
- `routes/` contains page and API handlers. `auth/` contains sign-in, registration, and password reset.
- `database.py` contains Supabase data access. `services/` contains the TMDB and Discover integrations.
- `templates/` groups account, analytics, library, and social templates by feature. `templates/components/` holds shared UI components.
- `static/` serves browser assets and the PWA files.
- `tests/` contains the Python and JavaScript suites. `browser_tests/` runs Chromium against a local Flask app with fake services.
- `scripts/` contains manual tools. From the repository root, `python -m scripts.check_email address@example.com` sends a test message through the configured email provider.

## Credits

- [TMDB](https://www.themoviedb.org/?language=it-IT)
- [Frankslaboratory](https://www.youtube.com/@Frankslaboratory)
- [Fireship](https://www.youtube.com/@Fireship)
- [CSS - Tricks](https://css-tricks.com/)
