"""`python -m trippilot` starts the local web app."""
import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run("trippilot.server:app", host="127.0.0.1", port=int(os.getenv("TRIPPILOT_PORT", "8000")), log_level="warning")
