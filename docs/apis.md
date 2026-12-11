# APIs and services

The app needs **2 API keys** (Gemini, SerpApi). eBay is an optional third source. Everything else is free and keyless.
All keys go in `.env` (never committed; see `.env.example`).

| # | Service | Used for | Key needed | Cost | `.env` variables |
|---|---|---|---|---|---|
| 1 | Google Gemini API | Live voice agent; reading spines and items from frames | Yes | Pay per token (billing must be on) | `GOOGLE_API_KEY`, `LIVE_MODEL`, `VISION_MODEL`, `VISION_MODEL_FALLBACK` |
| 2 | SerpApi – Google Shopping | New and used prices for books and items | Yes | Free plan: 250 searches/month | `SERPAPI_KEY`, `SERPAPI_MAX_SEARCHES` |
| 3 | eBay Browse API | Used prices from live listings (tried first when configured) | Yes (optional) | Free | `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` |
| 4 | Google Books API | Matching spine text to real books; catalogue heights | Optional (higher limits) | Free | `GOOGLE_BOOKS_API_KEY` |
| 5 | Open Library | Second catalogue for matching; publisher lists | No | Free | – |
| 6 | Frankfurter (ECB rates) | Currency conversion, labelled on converted prices | No | Free | – |
| 7 | Cloudflare quick tunnel | HTTPS link so a phone can reach the server | No | Free | – (run `cloudflared`) |

## 1. Google Gemini

- **Get it:** https://aistudio.google.com → *API keys* → *Create API key*.
- **Turn on billing:** on the *API keys* page the key's row must show a paid plan, not **Free**. Click *Set up billing* on that row.
  The free tier allows 20 vision requests per model per day and 5 per minute. That is not enough for one sweep.
- **Models used:**
  - `gemini-3.8-live` (voice agent, via the `v1beta` Live endpoint)
  - `gemini-3.6-flash` (vision), falling back to `gemini-3.5-flash` on a 503 or 429 error
- **Usage per sweep (measured):**
  - Vision: about 1,400 input and 5,000 output tokens per keyframe, up to about 150 keyframes for a 3-minute sweep.
  - Live: 3 minutes of audio, plus video at 1 frame per second.
- **Cost reporting:** set `PRICE_<MODEL>_IN` and `PRICE_<MODEL>_OUT` (USD per million tokens, from https://ai.google.dev/gemini-api/docs/pricing). The packet then shows cost per sweep. Without them, the packet lists the model under `price_not_configured`.
- **Tip:** set a budget alert on the *Spend* page.

## 2. SerpApi (Google Shopping)

- **Get it:** https://serpapi.com → sign up → *Your Account* → API key.
- **Searches:** results are cached on disk under `sweeps/_http_cache`, so re-runs are free.
  `SERPAPI_MAX_SEARCHES` (default 90) caps the searches one run may spend.
- **Countries:** US (google.com, USD) and UK (google.co.uk, GBP), among others.

## 3. eBay Browse API (optional)

- **Get it:** https://developer.ebay.com → register. Approval takes at least one business day.
  Then go to *Application Keys* → *Production* keyset and copy the App ID (client ID) and Cert ID (client secret).
- **Auth:** the client-credentials OAuth token is fetched automatically.
- **Without it:** pricing uses Google Shopping only.

## 4–7. Keyless services

- **Google Books:** works without a key at low volume. Add `GOOGLE_BOOKS_API_KEY` (Google Cloud console → enable *Books API*) for higher limits.
- **Open Library:** https://openlibrary.org/developers/api.
- **Frankfurter:** https://www.frankfurter.app, euro reference rates from the European Central Bank.
- **Cloudflare tunnel:** `cloudflared tunnel --url http://localhost:8443` prints a public `https://….trycloudflare.com` link.
  The link is public while the tunnel runs and changes on every restart. Stop it when you are not sweeping.

## Checking keys

Run a sweep from saved frames. A key or quota problem appears in the review queue, and in the phone UI during a live sweep, as one readable line,
e.g. "Gemini daily request quota used up (429)". Never paste keys into chat or screenshots; rotate any that were exposed.
