import os
import threading
from flask import Flask, Response
import proxy

app = Flask(__name__)


@app.route("/form/<token>")
def serve_form(token: str) -> Response:
    html = proxy.retrieve_form(token)
    if html is None:
        return Response(
            "<html><body style='font-family:sans-serif;padding:24px'>"
            "<h2>Link aegunud</h2>"
            "<p>Saada botile /report uuesti, et saada uus link.</p>"
            "</body></html>",
            status=410,
            mimetype="text/html",
        )
    return Response(html, mimetype="text/html")


@app.route("/health")
def health() -> Response:
    return Response("ok", mimetype="text/plain")


def start() -> None:
    port = int(os.environ.get("PORT", 8080))
    # threaded=True so it doesn't block; use_reloader=False for thread safety
    threading.Thread(
        target=lambda: app.run(host="0.0.0.0", port=port, threaded=True, use_reloader=False),
        daemon=True,
    ).start()
