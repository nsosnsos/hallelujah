# Read-only browser

Flask serves the logged-in `/proxy` address form. The browser posts a signed, 30-second launch ticket to a separate HTTPS site. That service issues a host-only, HttpOnly, Secure cookie with a fixed 10-minute lifetime and redirects to `/live/…`. Browsing is top-level, not embedded. Returning to the main site and signing out stops new launches; an already issued replay session expires independently. The service removes incoming cookies and authorization headers before replay, and discards upstream Set-Cookie. Forms, uploads and upstream login are unsupported.

## Install

Use Python 3.12, two separate virtual environments and two different sites. Keep Flask's existing `requirements.txt` installation. From the repository root:

```sh
python3 -m venv /opt/hallelujah-replay
/opt/hallelujah-replay/bin/python -m pip install -r proxy_service/requirements.txt
/opt/hallelujah-replay/bin/python -m pip check
/opt/hallelujah-replay/bin/python -m gevent.monkey --module unittest proxy_service.checks
```

Set both services' environment variables in `/etc/hallelujah/proxy.env`:

- `PROXY_ORIGIN`: root HTTPS origin, e.g. `https://browser.example.net` for a main site at `https://www.example.org`. Use a separate registrable domain, not a path on the main site.
- `PROXY_SIGNING_KEY`: dedicated random signing key of at least 32 characters, shared between these two processes. Keep the file outside the repository and restrict read access. Do not use Flask's `SECRET_KEY`.

`service.conf` loads this file optionally. Without configuration the main application runs and `/proxy` returns 503. For manual startup export the two variables before starting each process. Run `/opt/hallelujah-replay/bin/python -m gevent.monkey --module proxy_service.app` from the repository root, or install `proxy.service` after substituting `USER_NAME`, `PROJECT_PATH` and `PROXY_VENV` (the venv root). Reload systemd and restart both services after changing the environment.

## Gateway

Serve the replay origin through an HTTPS virtual host. Use the original request URI, without a replacement path, and preserve the public host. Example nginx location:

```nginx
location / {
    access_log off;
    client_max_body_size 32k;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-For "";
    proxy_set_header X-Real-IP "";
    proxy_pass http://127.0.0.1:6601;
    proxy_read_timeout 25s;
}
```

Keep the listener private. Limit the replay process's outbound network access to public web destinations using deployment-level network controls; the pywb `live_url_filter` checks DNS answers before loading, but does not pin the socket address. Avoid logging target URLs on either site. The service accepts 24 concurrent connections, uses a 10-second pywb collection timeout and a 20-second replay budget, and buffers up to 8 MiB of rewritten output per request. Large media and some dynamic pages will not work. This is not a general HTTP forward proxy.

## Acceptance check

Run `python -m unittest test.test_pywb_proxy` in the main environment plus the separate integration command above. After deployment, sign in and open a controlled page with a relative stylesheet and a link. Check that the address changes to the replay site, styling loads and the link stays on that site. Verify the main site still responds with the replay service stopped. Verify gateway error pages for an unavailable replay service and review memory and latency under expected concurrency.
