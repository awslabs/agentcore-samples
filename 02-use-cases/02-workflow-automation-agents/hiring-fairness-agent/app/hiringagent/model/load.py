"""Strands Bedrock model with the pinned model ID and temperature."""

from config import AGENT_MODEL_ID, INFERENCE_TEMPERATURE, REGION
from strands.models.bedrock import BedrockModel


def load_model() -> BedrockModel:
    """Bedrock model for the orchestrating agent: pinned model ID, greedy decoding."""
    return BedrockModel(model_id=AGENT_MODEL_ID, temperature=INFERENCE_TEMPERATURE, region_name=REGION)
