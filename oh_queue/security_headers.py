"""Security headers on every response.

- Content-Security-Policy: scripts, styles, fonts and requests come only from
  the site itself, so text that slipped past React's escaping couldn't run a
  script or send data elsewhere. The course page's one inline script carries a
  nonce made for each response. Images may also come from any https address,
  since course staff's markdown (the welcome message and ticket prompt) can
  show them. frame-ancestors 'none' stops other sites from framing the queue.
  In development, Vite's dev server (VITE_DEV_SERVER) may serve scripts,
  styles, fonts and images, and its hot reload connects back to it.
- X-Content-Type-Options: nosniff, so browsers go by each response's type.
- Referrer-Policy: other sites are told only the queue's address, not which
  page (a ticket's, say) a link was followed from.
- Strict-Transport-Security, outside development: browsers that have seen the
  site use https for it from then on.
"""

import secrets

import flask
from flask import current_app, request

from oh_queue.vite import dev_server

HSTS_MAX_AGE = 365 * 24 * 60 * 60
NONCE_KEY = "oh_queue.csp_nonce"


def csp_nonce() -> str:
    """This response's nonce for inline scripts, made the first time it's asked
    for. Kept on the request, not in g, which requests share when an app
    context is already pushed."""
    if NONCE_KEY not in request.environ:
        request.environ[NONCE_KEY] = secrets.token_urlsafe(16)
    return request.environ[NONCE_KEY]


def content_security_policy() -> str:
    server = dev_server()
    extra = f" {server}" if server else ""
    script_src = "'self'" + extra
    if NONCE_KEY in request.environ:
        script_src += f" 'nonce-{request.environ[NONCE_KEY]}'"
    directives = {
        "default-src": "'self'",
        "script-src": script_src,
        # Vite's dev server adds the app's styles as <style> elements.
        "style-src": "'self'" + (f"{extra} 'unsafe-inline'" if server else ""),
        "img-src": "'self' data: https:" + extra,
        "font-src": "'self'" + extra,
        # Its hot reload connects to it by websocket.
        "connect-src": "'self'" + (f"{extra} {server.replace('http', 'ws', 1)}" if server else ""),
        "object-src": "'none'",
        "base-uri": "'none'",
        # No form-action: browsers check it against every redirect after a form
        # is sent, and a form sent after sign-in expires is redirected to
        # bCourses and from there to CalNet.
        "frame-ancestors": "'none'",
    }
    return "; ".join(f"{name} {value}" for name, value in directives.items())


def add_security_headers(app: flask.Flask):
    app.jinja_env.globals["csp_nonce"] = csp_nonce

    @app.after_request
    def security_headers(response):
        response.headers["Content-Security-Policy"] = content_security_policy()
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        # Only production is known to be served over https, and a browser
        # keeps HSTS for a year, so not when ENV is unset.
        if current_app.config["ENV"] == "prod":
            response.headers["Strict-Transport-Security"] = f"max-age={HSTS_MAX_AGE}; includeSubDomains"
        return response
