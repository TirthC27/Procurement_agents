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
from database import init_db
from vapi_voice import allowed_origins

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

@app.route('/')
def index():
    return jsonify({"message": "Tender Management API is running"}), 200

if __name__ == '__main__':
    # PORT defaults to 8080, matching the Dockerfile and Cloud Run.
    port = int(os.environ.get('PORT', 8080))
    app.run(debug=False, port=port, host='0.0.0.0')
