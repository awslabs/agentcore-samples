"""
AgentCore Runtime entry point for direct code deployment.

AgentCore runs this file from the root of the deployment package, so the
agent's `src` package imports the same way it did under `python -m src.main`.
"""

from src.main import app

if __name__ == "__main__":
    app.run()
