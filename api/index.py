import os
import sys
import traceback

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

try:
    from app import app  # noqa: E402, F401
except Exception as startup_err:
    traceback.print_exc(file=sys.stderr)
    from flask import Flask, jsonify

    _err_msg = f"{type(startup_err).__name__}: {startup_err}"
    app = Flask(__name__)

    @app.route("/", defaults={"path": ""})
    @app.route("/<path:path>")
    def startup_error(path):
        return jsonify({
            "error": "Application startup failed on Vercel.",
            "details": _err_msg,
        }), 500
