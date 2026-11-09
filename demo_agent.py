"""Compatibility launcher; all business logic lives in the Flask/CoreAgent path."""
from server import app

if __name__ == '__main__':
    app.run(host='127.0.0.1',port=5002,debug=False,use_reloader=False)
