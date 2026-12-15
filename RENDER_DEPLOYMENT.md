# HospitalityScaleUp on Render

HospitalityScaleUp stores tenant records as JSONB and uploaded logos/menu images as bytea in PostgreSQL. It creates the tables on first request. The deployment starts with an empty database; the original desktop tenant files are excluded and remain on the desktop.

Import this repository as a Render Blueprint and set `DATABASE_URL` to the connection string for the separate HospitalityScaleUp Neon project. Render generates the session secret. The health check verifies PostgreSQL connectivity at `/healthz`.

## YOUR SaaS LORD connection

The Render service uses `HOSPITALITYSCALEUP_WEBSITE_API_URL` for the YOUR SaaS LORD website base URL, `HOSPITALITYSCALEUP_PRODUCT_SLUG=hospitalityscaleup`, and `HOSPITALITYSCALEUP_WORKSPACE_API_KEY` for server-to-server authentication. The API key value must exactly match `HOSPITALITYSCALEUP_WORKSPACE_API_KEY` on the website service. The website uses `HOSPITALITYSCALEUP_APP_URL` as the app launch URL. Keep these values server-side; never expose the API key to browser code. The old `TRADESCALEUP_*` variable names are supported only as transition fallbacks.

This single deployment supports multiple businesses. Open a storefront at `/<BUSINESS_ID>` (for example, `/ACME`). Customers can browse without signing in; the **Management** button carries that Business ID into the sign-in form and accepts administrator credentials only. The root URL (`/`) remains the general sign-in page.

Administrators can manage departments in the **Departments** sidebar module. Users assigned to multiple departments continue to choose their destination department after signing in.

The free Render service sleeps when idle. PostgreSQL provides persistent app data, but Neon and Render free-plan limits apply; use backups before adding important business records.
