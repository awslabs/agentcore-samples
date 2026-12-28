import os
import sys

import pytest

# Import the agent's `src` package the way AgentCore does: from the package root.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cryptography.hazmat.primitives.asymmetric import rsa

POOL_ID = "us-east-1_TestPool"
CLIENT_ID = "test-client"
ISSUER = f"https://cognito-idp.us-east-1.amazonaws.com/{POOL_ID}"
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def user_pool(monkeypatch):
    """A test user pool: tokens signed with SIGNING_KEY verify."""
    from src import identity

    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("MODEL_ID", "us.anthropic.claude-sonnet-5-5")
    monkeypatch.setenv("COGNITO_USER_POOL_ID", POOL_ID)
    monkeypatch.setenv("COGNITO_CLIENT_ID", CLIENT_ID)
    monkeypatch.setattr(identity, "_signing_key", lambda token, issuer: SIGNING_KEY.public_key())
