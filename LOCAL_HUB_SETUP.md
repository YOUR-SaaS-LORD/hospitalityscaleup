# HospitalityScaleUp Local Hub

The Local Hub is the on-premises order relay for a business. It runs on an
always-on Windows or Linux computer connected to the business LAN. It is
tenant-pinned, stores orders in SQLite, exposes a customer-only intake API and
a separate staff-only department inbox, and relays accepted orders/statuses to
the HospitalityScaleUp cloud when internet access returns.

## What it does

- Customer storefronts can submit orders to the Local Hub when the cloud cannot
  be reached, provided the storefront was previously opened and cached on that
  device and the device can still reach the business LAN.
- The hub periodically downloads a tenant-specific menu snapshot from the cloud.
  Offline orders are checked against that last synchronized menu, including
  item names, prices and department assignment.
- The hub persists the order locally and department devices poll their own
  department inbox over the LAN.
- Department status changes are stored locally and queued for cloud sync.
- A background worker retries cloud synchronization every 12 seconds.
- Cloud synchronization calls the existing order-processing route. The cloud
  revalidates the menu, prices, quantities and stock; a rejected order remains
  queued on the hub for reconciliation.
- Customer tokens can submit orders only. Department tokens can read/update
  department orders only. Do not share staff tokens with customers.

## 1. Create the cloud pairing key

1. Sign in to the business management dashboard.
2. Open **Local Hub** in the management sidebar, or visit
   `/admin/YOUR_BUSINESS_ID/local-hub`.
3. Generate the cloud-sync key and copy it. This key is tenant-specific and is
   stored in that business's managed database.
4. Keep the key private. If rotated, update the hub computer's configuration.

## 2. Prepare the Windows hub computer

1. Install Python 3.11 or newer.
2. Download/clone this repository onto the hub computer.
3. Copy `local_hub.env.example` to `local_hub.env`.
4. Set `HS_HUB_TENANT_ID` to the exact Business ID.
5. Generate two different random secrets in PowerShell:
   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(40))"
   ```
   Run it once for the customer token and once for every department. Put the
   first result in `HS_HUB_CUSTOMER_TOKEN`; set `HS_HUB_DEPARTMENT_TOKENS` to
   a JSON object mapping each exact lowercase department name to its own
   unique secret, for example `{"kitchen":"...","bar":"..."}`. Each
   department device uses only its department's token.
6. Put the key from the admin pairing page in `HS_HUB_CLOUD_SYNC_TOKEN`.
7. Keep `HS_HUB_CLOUD_URL` set to the deployed HospitalityScaleUp URL and
   add that same HTTPS origin to `HS_HUB_ALLOWED_ORIGINS`.
8. Run `run_local_hub.bat`. The hub listens on 127.0.0.1:8765 using Waitress.

## 3. Provide trusted HTTPS on the LAN

Browsers block an ordinary HTTP Local Hub connection from the HTTPS
HospitalityScaleUp storefront. Put Caddy in front of Waitress and use a
business-local DNS name, for example `hospitality-hub.business.lan`.

Copy `Caddyfile.example` to `Caddyfile` in the repository folder and replace
the example hostname. Configure the business router/local DNS so that hostname
resolves to the hub computer's LAN IP. Install Caddy on Windows and run
`run_caddy.bat` in a second terminal; keep both the Local Hub launcher and
Caddy running. Caddy's `tls internal` creates a local certificate authority.
On Windows, its root certificate is normally under
`%AppData%\\Caddy\\pki\\authorities\\local\\root.crt`. Export/copy that
root certificate and install it as a trusted CA on each customer/staff device
that must use the hub. Then browse to
`https://hospitality-hub.business.lan` from those devices.

Do not expose port 8765 or the Caddy HTTPS listener to the public internet.
Allow the HTTPS port only on the private business network. Use a strong
computer login, keep the hub computer powered, and back up the SQLite data
folder.

## 4. Pair customer and department devices

On each device, open the business storefront or department dashboard while
online. Press **Local Hub**:

- Customer device: enter the HTTPS hub address and the customer intake token.
- Department device: enter the same address and the department access token.

The pairing is saved in that browser's local storage and tested against the
tenant ID. Repeat on each device. Department devices must use the correct
department login before pairing.

## 5. Operating behavior and limitations

- The hub computer and Wi-Fi/router must remain powered. If the LAN itself
  fails, customer devices cannot reach the hub.
- Devices must have loaded the web app while online at least once so its
  service worker can cache the storefront/dashboard and Local Hub client code.
- An offline order is locally accepted by the hub, not yet cloud-confirmed.
  Inventory and price are checked again by the cloud during synchronization.
  If the cloud rejects it (for example, stock has become insufficient), it
  stays queued and requires business reconciliation.
- The customer can still use device-only IndexedDB queueing if no Local Hub is
  paired or the hub cannot be reached. That queue is on that device and cannot
  be seen by departments until it synchronizes.
- The hub does not make the business network independent of electricity.
- This is a single-business installation: one hub process is configured for
  one Business ID. Separate businesses should use separate hub instances and
  separate credentials.

## API summary

- `GET /health` — non-sensitive health and tenant identity.
- `POST /api/v1/orders` — customer-token order intake.
- `GET /api/v1/orders?department=<name>` — department-token inbox.
- `PATCH /api/v1/orders/<id>/status` — department-token status update.
- Cloud relay: authenticated server-to-server call to
  `/api/local-hub/sync/<tenant>`.

The Local Hub is a LAN service, not a replacement for the cloud application.
