import os
import sys

# Import the agent's `src` package the way AgentCore does: from the package root.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
