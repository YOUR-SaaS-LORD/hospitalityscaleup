# TradeScaleUp on Render

TradeScaleUp stores tenant records as JSONB and uploaded logos/menu images as bytea in PostgreSQL. It creates the tables on first request. The deployment starts with an empty database; the original desktop tenant files are excluded and remain on the desktop.

Import this repository as a Render Blueprint and set `DATABASE_URL` to the connection string for the separate TradeScaleUp Neon project. Render generates the session secret. The health check verifies PostgreSQL connectivity at `/healthz`.

The free Render service sleeps when idle. PostgreSQL provides persistent app data, but Neon and Render free-plan limits apply; use backups before adding important business records.
