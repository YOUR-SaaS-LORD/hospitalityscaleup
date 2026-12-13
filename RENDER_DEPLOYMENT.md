# HospitalityScaleUp on Render

HospitalityScaleUp stores tenant records as JSONB and uploaded logos/menu images as bytea in PostgreSQL. It creates the tables on first request. The deployment starts with an empty database; the original desktop tenant files are excluded and remain on the desktop.

Import this repository as a Render Blueprint and set `DATABASE_URL` to the connection string for the separate HospitalityScaleUp Neon project. Render generates the session secret. The health check verifies PostgreSQL connectivity at `/healthz`.

This single deployment supports multiple businesses. Open a storefront at `/<BUSINESS_ID>` (for example, `/ACME`). Customers can browse without signing in; the **Management** button carries that Business ID into the sign-in form and accepts administrator credentials only. The root URL (`/`) remains the general sign-in page.

Administrators can manage departments in the **Departments** sidebar module. Users assigned to multiple departments continue to choose their destination department after signing in.

The free Render service sleeps when idle. PostgreSQL provides persistent app data, but Neon and Render free-plan limits apply; use backups before adding important business records.
