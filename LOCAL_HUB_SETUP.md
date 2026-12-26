# Sellence Local Hub

The Local Hub is a tenant-isolated LAN order relay for one business. The
business uses one always-on Windows computer as the hub. Customer orders can
be accepted over the local network while the cloud connection is unavailable;
department devices receive only the orders assigned to their department.

## Admin installation

1. Sign in as the business administrator and open **Local Hub**.
2. Download the private Windows installer ZIP.
3. On the always-on Windows computer, extract the ZIP and double-click
   `Install-Local-Hub.bat`. Approve the Windows administrator prompt.
4. The installer installs Python and Caddy when required, configures the
   tenant-specific Local Hub credentials, installs the hub dependencies,
   configures local HTTPS, adds the local CA to the Windows computer's trusted
   root store, opens only the required private-network ports, and creates
   automatic-start tasks for the hub and HTTPS proxy.
5. Keep the Windows computer connected to the business Wi-Fi/LAN and powered
   on. The hub is advertised on the LAN as `sellence-hub.local`.

The ZIP contains business-specific credentials. Only the business
administrator should download and handle it. Do not email it to staff or
customers, upload it to a public location, or commit it to source control.

## One-time setup on each phone or other device

Browsers require a trusted HTTPS certificate before a website can safely
connect to a private LAN service. A website cannot silently install a
certificate or bypass the device's security controls.

1. Connect the device to the same Wi-Fi/LAN as the Windows hub.
2. Install the certificate once. On a desktop/laptop, click the certificate
   download link on the admin Local Hub page; on a phone/tablet, scan the
   certificate QR. Install it as a CA certificate and approve the operating
   system security prompt.
3. On desktops/laptops, click **Pair this computer** for the customer or
   matching department on the admin Local Hub page in the browser used for
   Sellence. No camera or QR scan is required.
4. On phones/tablets, scan the **Customer** QR for customer ordering or the
   QR for the matching department. If the staff member is not signed in yet,
   sign in to that department after scanning; pairing is held until the
   matching department session is active.

Pairing credentials are carried in the QR link fragment, not sent to the cloud
server as URL query parameters. Customer and department credentials are
different. Each department has its own token; never share it with another
department or with customers.

## What the hub does

- Downloads the business menu snapshot from the cloud while internet is
  available and checks local orders against the last synchronized menu.
- Stores accepted orders in the hub's local SQLite database.
- Gives each department a filtered inbox containing only its own items.
- Saves department status changes locally and retries cloud synchronization
  when internet access returns.
- Keeps cloud-rejected orders queued for business reconciliation.

## Network and security requirements

- The Windows computer, Wi-Fi access point/router, and client devices must be
  on the same reachable LAN. The computer must not be on a guest Wi-Fi network
  that isolates clients.
- Keep the Windows network profile set to **Private**. The installer opens
  TCP ports 80 and 443 and UDP 5353, restricted to local-subnet traffic. The
  Python hub itself listens on loopback; Caddy provides HTTPS on the LAN.
- Do not forward these ports from the public internet.
- The local certificate must be installed once on every client device. This
  manual trust approval is imposed by the operating system/browser and cannot
  safely be automated by the website.
- The mDNS name `sellence-hub.local` is used for local discovery. Some
  managed networks disable multicast/mDNS; those networks need mDNS enabled
  on the router/access point.

## Important behavior

- The hub does not replace electricity, the Wi-Fi router, or the LAN.
- Each device must have loaded the Sellence app while online at
  least once so its service worker can cache the required app pages and assets.
- An order accepted by the Local Hub is locally stored, not yet cloud-confirmed.
  Cloud synchronization revalidates current menu, price, quantity and stock.
- If no hub is paired or the hub is unreachable, the app's device-only IndexedDB
  order queue remains a separate fallback. It is not visible to departments
  until synchronized.
- Each Windows installation is configured for one Business ID. Different
  businesses must use separate hub computers/instances and credentials.

## Local Hub endpoints

- `GET /health` — hub health and tenant identity.
- `GET /setup/root.crt` — public local CA certificate for device trust setup.
- `POST /api/v1/orders` — customer-token order intake.
- `GET /api/v1/orders?department=<name>` — department-token inbox.
- `PATCH /api/v1/orders/<id>/status` — department-token status update.
- Cloud relay — authenticated server-to-server call to the Sellence
  cloud workspace.
