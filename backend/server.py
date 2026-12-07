import os

from flask import Flask, jsonify
from flask_cors import CORS
from routes.tenders import tenders_bp
from routes.submissions import submissions_bp
from routes.vendors import vendors_bp
from routes.files import files_bp
from routes.demo import demo_bp
from routes.voice import voice_bp
from routes.operations import operations_bp
from routes.negotiation_voice import negotiation_bp
import routes.negotiation_stream  # noqa: F401  (adds the Deepgram streaming WebSocket route to negotiation_bp)
from database import init_db
from vapi_voice import allowed_origins
import agent

# Initialize the Flask application
app = Flask(__name__, static_folder='static', static_url_path='/static')

# Browser access is limited to the configured app origins (APP_ORIGINS).
CORS(app, origins=sorted(allowed_origins()))

# Initialize Database
init_db(app)

# Register Blueprints
app.register_blueprint(tenders_bp)
app.register_blueprint(submissions_bp)
app.register_blueprint(vendors_bp)
app.register_blueprint(files_bp)
app.register_blueprint(demo_bp)
app.register_blueprint(voice_bp)
app.register_blueprint(operations_bp)
app.register_blueprint(negotiation_bp)

# Agent Mode supervisor: drives autonomous stage transitions in the backend (never in the browser). It resumes all
# Agent Mode tenders on start-up. Disabled under test runners or with BIDTRUST_AGENT_SUPERVISOR=0.
agent.start_supervisor(app)

@app.errorhandler(413)
def too_large(_error):
    # Oversized uploads are cut off before the route runs; return the configured limits as JSON for the UI.
    from routes.demo import limit_text
    return jsonify(error=f"The upload is larger than the allowed size ({limit_text()})."), 413


@app.route('/')
def index():
    return jsonify({"message": "Tender Management API is running"}), 200

if __name__ == '__main__':
    # PORT defaults to 8080, matching the Dockerfile and Cloud Run.
    port = int(os.environ.get('PORT', 8080))
    app.run(debug=False, port=port, host='0.0.0.0')
